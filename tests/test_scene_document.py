"""The Rhino document is the source of truth for the scene ledger (docs/scene-sync.md)."""
import json
import re
import sqlite3
from pathlib import Path

import pytest

from almond_mcp import scene_document as sd
from almond_mcp import server
from almond_mcp.retrieval_store import AlmondStore
from fake_rhino import FakeRhino, main_class, new_id, strings

CHAIR, TABLE = [-300, -250, 0, 300, 250, 900], [-800, -450, 0, 800, 450, 750]
CHAIR_TAG, TABLE_TAG = {"almond:asset_id": "chair"}, {"almond:asset_id": "table"}


def asset(asset_id, box):
    size = {"width": box[3] - box[0], "depth": box[4] - box[1], "height": box[5]}
    return {"asset_id": asset_id, "category": asset_id, "series": "", "product": asset_id, "variant": "", "dimensions_mm": size,
            "spatial": {"local_aabb": {"min": box[:3], "max": box[3:]}}}


ASSETS = [asset("chair", CHAIR), asset("table", TABLE)]


def new_store(path):
    store = AlmondStore(path)
    store.sync_assets(ASSETS, library_id="generated_assets")
    return store


def use(monkeypatch, rhino):
    monkeypatch.setattr(server, "_send_and_receive", rhino.send)
    monkeypatch.setattr(server, "_rhino_answers", lambda: rhino.answers)


@pytest.fixture
def rhino():
    return FakeRhino()


@pytest.fixture
def store(tmp_path, monkeypatch, rhino):
    store = new_store(tmp_path / "state.sqlite3")
    monkeypatch.setattr(server, "retrieval_store", store)
    use(monkeypatch, rhino)
    return store


def other_computer(tmp_path, monkeypatch):
    store = new_store(tmp_path / "other.sqlite3")
    monkeypatch.setattr(server, "retrieval_store", store)
    return store


def call(tool, *args, **kwargs):
    result = tool(*args, **kwargs)
    return json.loads(result) if isinstance(result, str) else result


def ok(tool, *args, **kwargs):
    result = call(tool, *args, **kwargs)
    assert result["status"] == "success", result
    return result


def flat(rhino, chairs=((1000, 1000),)):
    """A scene with a 5 x 4 m living room, a 3 x 4 m bedroom beside it, and registered chairs."""
    scene_id = ok(server.create_design_scene, "Flat")["scene"]["scene_id"]
    living = ok(server.upsert_design_room, scene_id, "Living", [0, 0, 0, 5000, 4000, 2700])["room_id"]
    bedroom = ok(server.upsert_design_room, scene_id, "Bedroom", [5000, 0, 0, 8000, 4000, 2700])["room_id"]
    placed = []
    for x, y in chairs:
        guid = rhino.block(CHAIR, x, y, tags=CHAIR_TAG)
        row = ok(server.register_scene_instance, scene_id, "chair", x, y, room_id=living, rhino_guid=guid)
        placed.append((row["instance_id"], guid))
    return scene_id, living, bedroom, placed


def changes(report):
    return [d["change"] for d in report["differences"]]


def rows(store, scene_id):
    return store.scene_state(scene_id)["instances"]


def in_step(scene_id, rhino):
    """One more sync finds nothing and writes nothing."""
    writes = rhino.writes
    report = ok(server.sync_scene, scene_id)
    assert report["in_sync"] and "saved_to_document" not in report and rhino.writes == writes, report


# -- state travels with the file ---------------------------------------------------------------------

def test_registering_tags_the_object_and_records_the_rooms(store, rhino):
    scene_id, living, _, [(instance_id, guid)] = flat(rhino)
    assert rhino.tags(guid) == {"almond:asset_id": "chair", "almond:scene_id": scene_id, "almond:instance_id": instance_id,
                                "almond:instance_guid": guid, "almond:room_id": living, "almond:locked": "false"}
    record = {k.partition("\\")[2]: json.loads(v) for k, v in rhino.strings.items()}
    assert record["scene"] == {"schema": 1, "name": "Flat", "units": "mm"}
    assert record[f"room:{living}"] == {"name": "Living", "bounds_mm": [0, 0, 0, 5000, 4000, 2700]}
    assert store.scene_state(scene_id)["pending"] == {"rooms": {}, "instances": {}}
    in_step(scene_id, rhino)


def test_scene_unknown_to_this_computer_is_rebuilt(store, rhino, tmp_path, monkeypatch):
    scene_id, living, bedroom, [(a, _), (b, guid)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    ok(server.register_scene_instance, scene_id, "table", 6500, 2000, room_id=bedroom, locked=True)
    before = store.scene_state(scene_id)
    rhino.transform(guid, shift=(250, 0, 0))

    there = other_computer(tmp_path, monkeypatch)
    missing = call(server.validate_scene_layout, scene_id)
    assert missing["status"] == "error" and "sync_scene" in missing["message"]
    preview = ok(server.sync_scene, dry_run=True)
    assert preview["scene_id"] == scene_id and preview["would_create_scene"] == "Flat"
    assert not there.scene_state(scene_id)["exists"]

    report = ok(server.sync_scene)
    after = there.scene_state(scene_id)
    assert report["scene_id"] == scene_id and after["name"] == "Flat" and after["rooms"] == before["rooms"]
    assert set(after["instances"]) == set(before["instances"])
    assert after["instances"][b]["pose"]["x_mm"] == 3250 and after["instances"][a]["pose"] == before["instances"][a]["pose"]
    table = next(r for r in after["instances"].values() if r["asset_id"] == "table")
    assert table["locked"] and table["guids"] == [] and table["room_id"] == bedroom
    in_step(scene_id, rhino)


def test_an_unknown_id_is_not_created(store, rhino):
    flat(rhino)
    result = call(server.sync_scene, "scene_nope")
    assert result["status"] == "error" and "Unknown scene_id" in result["message"]
    assert not store.scene_state("scene_nope")["exists"]


# -- each kind of edit in Rhino ----------------------------------------------------------------------

def test_moved_turned_and_scaled(store, rhino):
    scene_id, living, _, [(instance_id, guid)] = flat(rhino)
    rhino.transform(guid, [[0, -1.5, 0], [1.5, 0, 0], [0, 0, 1.5]], shift=(4000, 500, 0))   # 90 degrees, 1.5x
    assert changes(ok(server.sync_scene, scene_id)) == ["moved"]
    row = rows(store, scene_id)[instance_id]
    assert row["pose"] == {"x_mm": 2500, "y_mm": 2000, "z_mm": 0, "rotation_degrees": 90, "scale": 1.5}
    assert row["bounds_mm"] == pytest.approx([2125, 1550, 0, 2875, 2450, 1350])
    assert row["room_id"] == living
    in_step(scene_id, rhino)


def test_moved_into_another_room(store, rhino):
    scene_id, living, bedroom, [(_, guid)] = flat(rhino)
    rhino.transform(guid, shift=(5500, 0, 0))
    [moved] = ok(server.sync_scene, scene_id)["differences"]
    assert (moved["room_before"], moved["room_id"]) == (living, bedroom)
    assert rhino.tags(guid)["almond:room_id"] == bedroom


def test_deleted_goes_from_the_ledger_with_a_record(store, rhino):
    scene_id, _, _, [(instance_id, guid), _] = flat(rhino, [(1000, 1000), (3000, 1000)])
    row = rows(store, scene_id)[instance_id]
    del rhino.objects[guid]
    report = ok(server.sync_scene, scene_id)
    assert changes(report) == ["removed"] and instance_id not in rows(store, scene_id)
    with store._connect() as connection:
        patch = json.loads(connection.execute(
            "SELECT patch_json FROM scene_revisions WHERE scene_id = ? AND revision = ? AND operation = 'sync_document'",
            (scene_id, report["revision"])).fetchone()[0])
    assert patch["before"][instance_id]["pose"] == row["pose"] and patch["document"]["name"] == "flat.3dm"


def test_copied_object_gets_its_own_id(store, rhino):
    scene_id, _, bedroom, [(instance_id, guid)] = flat(rhino)
    copy = rhino.copy(guid, (5500, 0, 0))
    preview = ok(server.sync_scene, scene_id, dry_run=True)
    [found] = ok(server.sync_scene, scene_id)["differences"]
    assert found == preview["differences"][0]
    assert found["change"] == "copied" and found["copy_of"] == instance_id and found["rhino_guid"] == copy
    assert found["room_id"] == bedroom and found["instance_id"] != instance_id
    assert rows(store, scene_id)[instance_id]["guids"] == [guid]
    assert rhino.tags(copy)["almond:instance_id"] == found["instance_id"] and rhino.tags(copy)["almond:instance_guid"] == copy
    assert rhino.tags(guid)["almond:instance_id"] == instance_id
    in_step(scene_id, rhino)


def test_original_moved_away_from_its_copy_keeps_its_id(store, rhino, tmp_path, monkeypatch):
    """The copy stands where the original was, and this computer never saw the scene."""
    _, _, _, [(instance_id, guid)] = flat(rhino)
    copy = rhino.copy(guid)
    rhino.transform(guid, shift=(2000, 0, 0))
    other_computer(tmp_path, monkeypatch)
    ok(server.sync_scene)
    assert rhino.tags(guid)["almond:instance_id"] == instance_id != rhino.tags(copy)["almond:instance_id"]


def test_original_deleted_and_copy_kept(store, rhino):
    scene_id, _, _, [(instance_id, guid)] = flat(rhino)
    copy = rhino.copy(guid, (1000, 0, 0))
    del rhino.objects[guid]
    assert changes(ok(server.sync_scene, scene_id)) == ["moved"]
    assert rows(store, scene_id)[instance_id]["guids"] == [copy]
    in_step(scene_id, rhino)


def test_mirrored_and_unevenly_scaled_blocks(store, rhino):
    scene_id, _, _, [(a, mirrored), (b, stretched)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    rhino.transform(mirrored, [[-1, 0, 0], [0, 1, 0], [0, 0, 1]], shift=(2000, 0, 0))
    rhino.transform(stretched, [[1.2, 0, 0], [0, 1, 0], [0, 0, 1]], shift=(-600, 0, 0))
    report = ok(server.sync_scene, scene_id)
    assert {d["instance_id"]: d["shape"] for d in report["differences"]} == {
        a: {"mirrored": True}, b: {"scale_xyz": [1.2, 1.0, 1.0]}}
    after = rows(store, scene_id)
    assert after[a]["pose"]["rotation_degrees"] == 0 and after[a]["pose"]["scale"] == 1
    assert after[b]["bounds_mm"] == pytest.approx([2640, 750, 0, 3360, 1250, 900])      # the stretched size
    in_step(scene_id, rhino)


def test_tilted_block_uses_its_real_bounds(store, rhino):
    scene_id, _, _, [(instance_id, guid)] = flat(rhino)
    rhino.transform(guid, [[1, 0, 0], [0, 0, -1], [0, 1, 0]], shift=(0, 2000, 0))       # on its back
    [moved] = ok(server.sync_scene, scene_id)["differences"]
    assert moved["shape"] == {"tilted": True}
    assert rows(store, scene_id)[instance_id]["bounds_mm"] == pytest.approx([700, 1100, 750, 1300, 2000, 1250])


def test_hidden_and_locked_objects_stay_in_the_scene(store, rhino):
    scene_id, _, _, [(a, hidden), (_, locked)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    rhino.objects[hidden]["visible"], rhino.objects[locked]["locked"] = False, True
    report = ok(server.sync_scene, scene_id)
    assert report["in_sync"] and report["hidden_instances"] == [a]


def test_planned_items_are_never_dropped(store, rhino):
    scene_id, living, _, _ = flat(rhino)
    planned = ok(server.register_scene_instance, scene_id, "table", 3000, 2500, room_id=living)["instance_id"]
    report = ok(server.sync_scene, scene_id)
    assert report["in_sync"] and report["planned_instances"] == [planned]
    # drawn later where it was planned: the same item, no longer planned
    guid = rhino.block(TABLE, 3000, 2500, tags=TABLE_TAG)
    assert changes(ok(server.sync_scene, scene_id)) == ["linked"]
    assert rhino.tags(guid)["almond:instance_id"] == planned and not any("planned:" in k for k in rhino.strings)
    in_step(scene_id, rhino)


def test_a_planned_item_is_not_mistaken_for_another_of_its_kind(store, rhino):
    scene_id, living, _, _ = flat(rhino)
    planned = ok(server.register_scene_instance, scene_id, "table", 3000, 2500, room_id=living)["instance_id"]
    rhino.block(TABLE, 1500, 3000, tags=TABLE_TAG)
    report = ok(server.sync_scene, scene_id)
    assert changes(report) == ["added"] and report["planned_instances"] == [planned]


def test_documents_in_other_units(store, monkeypatch):
    """The bridge reports physical mm for any unit system; nothing here may scale a second time."""
    metres = FakeRhino(units="Meters", scale=1000.0)
    use(monkeypatch, metres)
    scene_id, _, _, [(_, guid)] = flat(metres)
    metres.transform(guid, shift=(100, 0, 0))
    report = ok(server.sync_scene, scene_id)
    assert report["document_units"] == "Meters" and report["differences"][0]["to"]["x_mm"] == 1100


def test_a_document_without_units_is_refused(store, rhino, monkeypatch):
    scene_id, *_ = flat(rhino)
    message = "Set a standard Rhino unit system (mm, cm, m, inches, feet) first: the document has none."
    monkeypatch.setattr(server, "_send_and_receive", lambda payload, timeout=60.0: json.dumps(
        {"status": "error", "code": "scene_state", "message": message}))
    assert call(server.sync_scene, scene_id)["message"] == message
    checked = ok(server.validate_scene_layout, scene_id)
    assert checked["checked"] == "ledger_only" and "unit system" in checked["reason"]


# -- objects from older versions and other places ----------------------------------------------------

def test_furniture_placed_by_older_versions_becomes_a_scene(store, rhino):
    """It carries only an asset id, in either key style."""
    a = rhino.block(CHAIR, 1000, 1000, rotation=30, tags=CHAIR_TAG)
    b = rhino.block(TABLE, 3000, 1000, tags={"Almond.AssetId": "table"})
    report = ok(server.sync_scene)
    assert changes(report) == ["added", "added"]
    state = store.scene_state(report["scene_id"])
    assert state["name"] == "Scene from flat" and {r["rhino_guid"] for r in state["instances"].values()} == {a, b}
    assert sorted(r["pose"]["rotation_degrees"] for r in state["instances"].values()) == [0, 30]
    in_step(report["scene_id"], rhino)


def test_loose_mesh_keeps_its_transform_once_tagged(store, rhino):
    guid = rhino.mesh(CHAIR, 1000, 1000, tags=CHAIR_TAG)
    scene_id = ok(server.sync_scene)["scene_id"]
    rhino.transform(guid, [[0, -1, 0], [1, 0, 0], [0, 0, 1]], shift=(4000, 500, 0))
    [moved] = ok(server.sync_scene, scene_id)["differences"]
    assert moved["to"] == {"x_mm": 3000, "y_mm": 1500, "z_mm": 0, "rotation_degrees": 90, "scale": 1}
    copy = rhino.copy(guid, (1000, 0, 0))
    assert changes(ok(server.sync_scene, scene_id)) == ["copied"]
    assert rhino.tags(copy)["almond:instance_guid"] == copy
    in_step(scene_id, rhino)


def test_meshes_of_one_asset_are_one_item(store, rhino):
    """An asset imported as two meshes, then copied as a whole."""
    parts = [rhino.mesh([-300, -250, 0, 300, 250, 450], 1000, 1000, tags=CHAIR_TAG),
             rhino.mesh([-300, 200, 450, 300, 250, 900], 1000, 1000, tags=CHAIR_TAG)]
    scene_id = ok(server.sync_scene)["scene_id"]
    [row] = rows(store, scene_id).values()
    assert sorted(row["guids"]) == sorted(parts)
    copies = [rhino.copy(g, (2000, 0, 0)) for g in parts]
    assert changes(ok(server.sync_scene, scene_id)) == ["copied"]
    assert len({rhino.tags(g)["almond:instance_id"] for g in copies}) == 1
    in_step(scene_id, rhino)


def test_pasted_from_another_document(store, rhino, monkeypatch):
    scene_id, _, _, [(_, guid)] = flat(rhino)
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    second, *_ = flat(other)
    pasted = rhino.copy(guid, (2000, 0, 0), to=other)
    report = ok(server.sync_scene, second)
    assert [(d["change"], d["pasted_from"]) for d in report["differences"]] == [("added", scene_id)]
    assert other.tags(pasted)["almond:scene_id"] == second
    assert len(rows(store, scene_id)) == 1                              # the scene it came from is untouched
    in_step(second, other)


@pytest.mark.parametrize("own_scene", [True, False])
def test_a_document_with_pasted_furniture_is_not_the_scenes_document(store, rhino, monkeypatch, own_scene):
    """A pasted object keeps its Rhino id and its tags, so neither says whose document this is."""
    scene_id, _, _, [(a, guid), _] = flat(rhino, [(1000, 1000), (3000, 1000)])
    ok(server.sync_scene, scene_id)
    proposal = ok(server.propose_scene_edit, scene_id, [{"action": "move", "instance_id": a, "x_mm": 1500}])["proposal_id"]
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    if own_scene:
        flat(other, [])
    before = store.scene_state(scene_id)
    assert rhino.copy(guid, to=other) == guid
    there, writes = other.state()[1], other.writes
    refusal = call(server.sync_scene, scene_id)
    assert refusal["status"] == "error" and "flat.3dm" in refusal["message"]
    assert ok(server.validate_scene_layout, scene_id)["checked"] == "ledger_only"
    assert call(server.commit_scene_edit, proposal)["status"] == "error"
    assert store.scene_state(scene_id) == before
    edit = ok(server.upsert_design_room, scene_id, "Hall", [0, 4000, 0, 5000, 6000, 2700])
    assert not edit["document"]["saved"]
    assert other.strings == there and other.writes == writes


def test_furniture_pasted_into_an_empty_document_starts_a_new_scene(store, rhino, monkeypatch):
    scene_id, _, _, [(_, guid)] = flat(rhino)
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    rhino.copy(guid, to=other)
    report = ok(server.sync_scene)
    assert report["scene_id"] != scene_id
    assert [(d["change"], d["pasted_from"]) for d in report["differences"]] == [("added", scene_id)]
    assert len(rows(store, scene_id)) == len(rows(store, report["scene_id"])) == 1
    in_step(report["scene_id"], other)


def test_a_pasted_copy_does_not_take_over_the_row_it_came_from(store, rhino, monkeypatch):
    """Ids of found objects derive from the Rhino id, which the pasted object shares with the original."""
    scene_id, _, _, [(_, guid)] = flat(rhino)
    copied = rhino.copy(guid, (2000, 0, 0))
    ok(server.sync_scene, scene_id)
    before = rows(store, scene_id)
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    second, *_ = flat(other, [])
    rhino.copy(copied, to=other)
    assert changes(ok(server.sync_scene, second)) == ["added"]
    assert rows(store, scene_id) == before and not set(rows(store, second)) & set(before)
    use(monkeypatch, rhino)
    in_step(scene_id, rhino)


def test_unknown_assets_drawings_and_block_parts_are_not_furniture(store, rhino):
    scene_id, *_ = flat(rhino)
    foreign = rhino.block(CHAIR, 3000, 1000, tags={"almond:asset_id": "gen-from-the-future"})
    rhino.block(CHAIR, 3000, 3000, tags={**CHAIR_TAG, "almond:drawing_of": new_id()})
    rhino.mesh(CHAIR, 4000, 3000, tags={**CHAIR_TAG, "almond:part_role": "LEG"})
    report = ok(server.sync_scene, scene_id)
    assert report["in_sync"] and report["not_tracked_guids"] == [foreign]
    assert "gen-from-the-future" in " ".join(report["notes"]) and "exploded" in " ".join(report["notes"])


def test_grouped_into_a_block_is_not_deleted(store, rhino):
    scene_id, _, _, [(instance_id, guid)] = flat(rhino)
    del rhino.objects[guid]
    rhino.nested = [instance_id]
    report = ok(server.sync_scene, scene_id)
    assert report["in_sync"] and instance_id in rows(store, scene_id) and instance_id in " ".join(report["notes"])


def test_rooms_drawn_in_rhino(store, rhino):
    """define_room objects set the bounds of a scene room of that name, and add the others."""
    scene_id, living, _, _ = flat(rhino)
    rhino.rooms = [{"id": new_id(), "name": "living", "bounds_mm": [0, 0, 0, 6000, 4000, 2700], "is_curve": False, "height_m": ""},
                   {"id": new_id(), "name": "Hall", "bounds_mm": [0, 4000, 0, 5000, 6000, 0], "is_curve": True, "height_m": "2.6"}]
    assert changes(ok(server.sync_scene, scene_id)) == ["room_changed", "room_added"]
    rooms = {r["name"]: r for r in store.scene_state(scene_id)["rooms"].values()}
    assert rooms["Living"]["room_id"] == living and rooms["Living"]["bounds_mm"][3] == 6000
    assert rooms["Hall"]["bounds_mm"] == [0, 4000, 0, 5000, 6000, 2600]
    assert not any("Hall" in v for v in rhino.strings.values())         # the objects are its record
    in_step(scene_id, rhino)
    rhino.rooms.pop()
    assert changes(ok(server.sync_scene, scene_id)) == ["room_removed"]


# -- validation never reports on stale data without saying so ----------------------------------------

def test_validation_checks_the_open_document_without_writing(store, rhino):
    scene_id, _, _, [_, (_, guid)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    result = ok(server.validate_scene_layout, scene_id)
    assert result["passed"] and result["checked"] == "open_document" and result["ledger_matches_document"]
    before, tags, writes = store.scene_state(scene_id), dict(rhino.tags(guid)), rhino.writes
    rhino.transform(guid, shift=(-1800, 0, 0))
    result = ok(server.validate_scene_layout, scene_id)
    assert result["collision_count"] == 1 and not result["ledger_matches_document"]
    assert result["ledger_differences"] == {"moved": 1} and result["document"] == "flat.3dm"
    assert store.scene_state(scene_id) == before and rhino.tags(guid) == tags and rhino.writes == writes


def test_validation_without_rhino_says_so(store, rhino):
    scene_id, *_ = flat(rhino)
    rhino.answers = False
    result = ok(server.validate_scene_layout, scene_id)
    assert result["checked"] == "ledger_only" and result["ledger_matches_document"] is None
    assert "not running" in result["reason"] and "not as drawn" in result["warning"] and result["document"] == "flat.3dm"
    assert call(server.sync_scene, scene_id)["status"] == "error"


def test_the_wrong_document_is_neither_checked_nor_written(store, rhino, monkeypatch):
    scene_id, *_ = flat(rhino)
    before = store.scene_state(scene_id)
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    result = ok(server.validate_scene_layout, scene_id)
    assert result["checked"] == "ledger_only" and "other.3dm" in result["reason"]
    assert call(server.sync_scene, scene_id)["status"] == "error"
    assert store.scene_state(scene_id) == before
    edit = ok(server.upsert_design_room, scene_id, "Hall", [0, 4000, 0, 5000, 6000, 2700])
    assert not edit["document"]["saved"] and "flat.3dm" in edit["document"]["reason"]
    assert other.strings == {} and other.writes == 0


def test_outside_room_names_the_room_it_stands_in(store, rhino):
    scene_id, living, bedroom, _ = flat(rhino, [])
    ok(server.register_scene_instance, scene_id, "chair", 6500, 1000, room_id=living)
    [outside] = ok(server.validate_scene_layout, scene_id)["outside_room"]
    assert outside["room_id"] == living and outside["stands_in_room"] == bedroom


def test_saved_as_a_variant(store, rhino, monkeypatch):
    """Two files hold the same scene; each is checked as it is, and the ledger says which one it was read from."""
    scene_id, _, _, [(_, guid)] = flat(rhino)
    variant = FakeRhino(key="file:c:\\work\\variant.3dm")
    variant.strings = dict(rhino.strings)
    variant.block(CHAIR, 2000, 2000, tags=rhino.tags(guid), guid=guid)
    use(monkeypatch, variant)
    assert ok(server.validate_scene_layout, scene_id)["document"] == "variant.3dm"
    assert changes(ok(server.sync_scene, scene_id)) == ["moved"]
    assert store.scene_state(scene_id)["document_name"] == "variant.3dm"


# -- ledger edits made while the document is out of reach --------------------------------------------

def test_offline_edits_win_once_and_go_out_with_the_next_sync(store, rhino):
    scene_id, living, bedroom, [(a, guid), (b, removed)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    rhino.answers = False
    edit = ok(server.upsert_design_room, scene_id, "Living", [0, 0, 0, 4800, 4000, 2700])
    assert not edit["document"]["saved"]
    ok(server.remove_design_room, scene_id, bedroom)
    ok(server.remove_scene_instance, scene_id, b)
    ok(server.register_scene_instance, scene_id, "chair", 1000, 1000, room_id=living, instance_id=a, locked=True)
    planned = ok(server.register_scene_instance, scene_id, "table", 3000, 3000, room_id=living)["instance_id"]
    rhino.answers = True
    assert ok(server.sync_scene, scene_id)["saved_to_document"]["saved"]
    state = store.scene_state(scene_id)
    assert set(state["instances"]) == {a, planned} and state["instances"][a]["locked"]
    assert set(state["rooms"]) == {living} and state["rooms"][living]["bounds_mm"][3] == 4800
    assert state["pending"] == {"rooms": {}, "instances": {}}
    assert removed in rhino.objects and rhino.tags(removed)["almond:scene_id"] == "none"
    assert rhino.tags(guid)["almond:locked"] == "true"
    in_step(scene_id, rhino)


def test_a_copy_of_an_item_taken_out_meanwhile_is_kept(store, rhino):
    scene_id, _, _, [(instance_id, guid)] = flat(rhino)
    rhino.answers = False
    ok(server.remove_scene_instance, scene_id, instance_id)
    rhino.answers = True
    copy = rhino.copy(guid, (1500, 0, 0))
    assert changes(ok(server.sync_scene, scene_id)) == ["copied"]
    [row] = rows(store, scene_id).values()
    assert row["guids"] == [copy] and row["instance_id"] != instance_id
    in_step(scene_id, rhino)


def test_sync_is_retried_when_rhino_did_not_take_the_tags(store, rhino, monkeypatch):
    scene_id, _, _, [(_, guid)] = flat(rhino)
    copy = rhino.copy(guid, (1500, 0, 0))

    def refuse(payload, timeout=60.0):
        if json.loads(payload)["type"] == "execute":
            raise TimeoutError("busy")
        return rhino.send(payload, timeout)

    monkeypatch.setattr(server, "_send_and_receive", refuse)
    report = ok(server.sync_scene, scene_id)
    assert not report["saved_to_document"]["saved"]
    saved = rows(store, scene_id)
    monkeypatch.setattr(server, "_send_and_receive", rhino.send)
    again = ok(server.sync_scene, scene_id)
    assert again["in_sync"] and again["saved_to_document"]["saved"] and rows(store, scene_id) == saved
    assert rhino.tags(copy)["almond:instance_id"] == report["differences"][0]["instance_id"]
    in_step(scene_id, rhino)


def test_a_ledger_changed_meanwhile_is_not_overwritten(store, rhino):
    scene_id, _, _, [(_, guid)] = flat(rhino)
    rhino.transform(guid, shift=(100, 0, 0))
    plan = sd.plan_sync(store.scene_state(scene_id), sd.read_document(rhino.send, [guid]), store.get_asset)
    store.upsert_room(scene_id=scene_id, name="Hall", bounds_mm=[0, 4000, 0, 5000, 6000, 2700])
    with pytest.raises(ValueError, match="run sync_scene again"):
        store.apply_document_plan(plan)


# -- an older almondbridge ---------------------------------------------------------------------------

def test_older_bridge_still_follows_the_objects(store, rhino):
    scene_id, living, _, [(_, moved), (_, deleted)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    rhino.older = True
    rhino.transform(moved, shift=(500, 0, 0))
    copy = rhino.copy(moved, (1500, 0, 0))
    del rhino.objects[deleted]
    writes, rhino.requests = rhino.writes, []
    result = ok(server.validate_scene_layout, scene_id)
    assert result["checked"] == "open_document" and result["ledger_differences"] == {"moved": 1, "copied": 1, "removed": 1}
    assert rhino.writes == writes and "execute" not in rhino.requests
    report = ok(server.sync_scene, scene_id)
    assert "Update almondbridge" in " ".join(report["notes"]) and report["saved_to_document"]["saved"]
    assert rhino.tags(copy)["almond:instance_guid"] == copy and living in store.scene_state(scene_id)["rooms"]
    in_step(scene_id, rhino)


def test_a_bridge_that_cannot_list_objects_gets_a_plain_message():
    with pytest.raises(sd.DocumentUnavailable, match="update almondbridge"):
        sd.read_document(lambda payload, timeout: json.dumps({"status": "error", "message": "Unknown request type"}))


def test_more_objects_than_one_inventory_reply_holds(rhino):
    rhino.older = True
    for n in range(620):
        rhino.block(CHAIR, 1000 * n, 0, tags=CHAIR_TAG)
    document = sd.read_document(rhino.send)
    assert len(document["objects"]) == 620 and not document["reads_scene_record"]


# -- databases made by 0.8.1 -------------------------------------------------------------------------

def old_database(path, chair_guid=None):
    """Rows as 0.8.1 wrote them: no link to Rhino unless one was passed, and no document table."""
    connection = sqlite3.connect(path)
    connection.executescript((Path(__file__).parent / "data" / "state_db_0_8_1.sql").read_text(encoding="utf-8"))
    for row in ASSETS:
        connection.execute("INSERT INTO assets(asset_id, library_id, category, series, product, variant, width_mm, depth_mm, "
                           "height_mm, match_status, geometry_source_type, search_text, metadata_json, updated_at) "
                           "VALUES (?, 'generated_assets', '', '', '', '', 1, 1, 1, '', '', '', ?, 't')",
                           (row["asset_id"], json.dumps({**row, "library_id": "generated_assets"})))
    connection.execute("INSERT INTO scenes VALUES ('scene_old', 'Old flat', 'mm', 4, 't0', 't1')")
    connection.execute("INSERT INTO rooms VALUES ('room_old', 'scene_old', 'Living', 0, 5000, 0, 4000, 0, 2700, '{}', 't', 't')")
    for n, (asset_id, guid, x, box) in enumerate((("chair", chair_guid, 1000, CHAIR), ("table", None, 3000, TABLE)), 1):
        bounds = (x + box[0], x + box[3], 1000 + box[1], 1000 + box[4], box[2], box[5])
        connection.execute("INSERT INTO instances VALUES (?, ?, 'scene_old', 'room_old', ?, ?, ?, 1000, 0, 0, 1, 0, "
                           "?, ?, ?, ?, ?, ?, '{}', 't', 't')", (n, f"instance_{asset_id}", asset_id, guid, x, *bounds))
        connection.execute("INSERT INTO instance_rtree VALUES (?, ?, ?, ?, ?, ?, ?)", (n, *bounds))
    connection.execute("INSERT INTO scene_revisions VALUES ('scene_old', 4, 'upsert_instance', '{}', 't')")
    connection.execute("INSERT INTO metadata_snapshots VALUES ('metadata-1', 'Baseline', '{\"schema\": 1}', 't')")
    connection.commit()
    connection.close()


def dump(path):
    connection = sqlite3.connect(path)
    tables = ("scenes", "rooms", "instances", "instance_rtree", "scene_revisions", "metadata_snapshots")
    found = {table: connection.execute(f"SELECT * FROM {table}").fetchall() for table in tables}
    connection.close()
    return found


def open_old(path, monkeypatch, rhino, **kwargs):
    old_database(path, **kwargs)
    before = dump(path)
    store = AlmondStore(path)
    assert dump(path) == before
    monkeypatch.setattr(server, "retrieval_store", store)
    use(monkeypatch, rhino)
    return store


def test_old_database_opens_without_loss(tmp_path, monkeypatch, rhino):
    path = tmp_path / "old.sqlite3"
    store = open_old(path, monkeypatch, rhino)
    before = dump(path)
    assert len(store.scene_state("scene_old")["instances"]) == 2 and store.validate_scene("scene_old")["passed"]
    result = ok(server.validate_scene_layout, "scene_old")              # some other document is open
    assert result["checked"] == "ledger_only" and "yet" in result["reason"] and "warning" in result
    assert dump(path) == before


def test_old_scene_is_matched_to_its_objects(tmp_path, monkeypatch, rhino):
    """One chair was linked and has moved; the table never had a link and stands where it was registered."""
    chair = rhino.block(CHAIR, 1500, 2500, tags=CHAIR_TAG)
    table = rhino.mesh(TABLE, 3000, 1000, tags={"almond.asset_id": "table"})
    path = tmp_path / "old.sqlite3"
    store = open_old(path, monkeypatch, rhino, chair_guid=chair.upper())
    assert ok(server.validate_scene_layout, "scene_old")["checked"] == "open_document"
    assert sorted(changes(ok(server.sync_scene, "scene_old"))) == ["linked", "moved"]
    after = rows(store, "scene_old")
    assert after["instance_chair"]["pose"]["y_mm"] == 2500 and after["instance_table"]["guids"] == [table]
    assert dump(path)["metadata_snapshots"] == [("metadata-1", "Baseline", '{"schema": 1}', "t")]
    assert dump(path)["scene_revisions"][0] == ("scene_old", 4, "upsert_instance", "{}", "t")
    in_step("scene_old", rhino)


def test_old_scene_without_objects_keeps_its_rows(tmp_path, monkeypatch, rhino):
    store = open_old(tmp_path / "old.sqlite3", monkeypatch, rhino)
    edit = ok(server.upsert_design_room, "scene_old", "Living", [0, 0, 0, 5100, 4000, 2700])
    assert not edit["document"]["saved"] and rhino.writes == 0          # which file is this scene's is not known yet
    report = ok(server.sync_scene, "scene_old")
    assert report["in_sync"] and report["planned_instances"] == ["instance_chair", "instance_table"]
    assert store.scene_state("scene_old")["rooms"]["room_old"]["bounds_mm"][3] == 5100
    in_step("scene_old", rhino)


# -- the generated scripts ---------------------------------------------------------------------------

def test_script_text_cannot_break_out_of_its_string():
    name = 'A "quoted" \\ name\n"); System.IO.File.Delete("x'
    script = main_class(sd.stamp_script("scene_1", sd.scene_entry(name, "mm"), [], "C:\\tmp\\r.txt", bind=True))
    fake = FakeRhino()
    fake.record(script)
    assert json.loads(fake.strings["almond:scene:scene_1\\scene"])["name"] == name
    assert 'File.Delete("x' not in script


def test_nothing_in_the_helper_is_called_run():
    """almondbridge runs the first type with a public static Run."""
    assert " Run(" not in sd.HELPER_CS


def test_placement_into_a_scene_is_refused_before_rhino_changes(store, rhino, monkeypatch):
    scene_id, *_ = flat(rhino)
    for kwargs, part in (({"room_id": "room_x"}, "needs the scene_id"), ({"scene_id": "scene_x"}, "Unknown scene_id"),
                         ({"scene_id": scene_id, "room_id": "room_x"}, "does not belong")):
        result = call(server.place_clean_block, "gen-dining-table-rect-1", **kwargs)
        assert result["status"] == "error" and part in result["message"]
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    result = call(server.place_clean_block, "gen-dining-table-rect-1", scene_id=scene_id)
    assert result["status"] == "error" and "other.3dm" in result["message"] and "execute" not in other.requests


@pytest.mark.parametrize("tool", ["place_clean_block", "place_generated_asset"])
def test_placing_into_a_scene_registers_it(store, rhino, monkeypatch, tool):
    """The placement script tags what it placed in its own undo step; the ledger row follows its report."""
    name = "gen-dining-table-rect-1"
    store.sync_assets([*server.generated_asset_indexer.assets.values(), *ASSETS], library_id="generated_assets")
    scene_id, living, _, _ = flat(rhino)
    box = sd._local_box(store.get_asset(name))
    placed_guid = []

    def send(payload, timeout=60.0):
        request = json.loads(payload)
        if request["type"] != "execute" or "bool right" in request["script"]:
            return rhino.send(payload, timeout)
        script = main_class(request["script"])
        if not placed_guid:
            placed_guid.append((rhino.block if tool == "place_clean_block" else rhino.mesh)(
                box, 2500, 2500, rotation=90, tags={"almond:asset_id": name}))
        guid = placed_guid[0]
        for pairs in re.findall(r"AlmondScene\.Tag\(doc, placed, (.*)\);", script):
            if "Reference(" in pairs:
                rhino.tag(guid, ["pose_ref", rhino.reference(guid, [2500, 2500, 0, 90, 1])])
            else:
                rhino.tag(guid, strings(pairs))
        rhino.record(script)
        for path in re.findall(r'File\.WriteAllText\(@"([^"]+)"', script):
            Path(path).write_text(json.dumps({"instance": guid, "definition": "d", "reused": False, "nested_definitions": 0,
                                              "width": 1, "depth": 1, "height": 1}), encoding="utf-8")
        for path in re.findall(r'File\.WriteAllLines\(@"([^"]+)"', script):
            Path(path).write_text(guid + "\n" if "objects" in path else "", encoding="utf-8")
        return json.dumps({"status": "success", "guids": []})

    monkeypatch.setattr(server, "_send_and_receive", send)
    placed = ok(getattr(server, tool), name, x_mm=2500, y_mm=2500, rotation_degrees=90, scene_id=scene_id, room_id=living,
                locked=True)
    row = rows(store, scene_id)[placed["instance_id"]]
    assert row["guids"] == placed_guid and row["locked"] and row["room_id"] == living
    monkeypatch.setattr(server, "_send_and_receive", rhino.send)
    in_step(scene_id, rhino)


def test_baselines_do_not_report_ledger_tags_as_edits():
    from almond_mcp import scene_audit
    from test_scene_audit import inventory
    before, after = inventory(), inventory()
    after["objects"][0]["metadata"].update({"almond:scene_id": "s", "almond:instance_id": "i", "almond:room_id": "none",
                                            "almond:locked": "false", "almond:instance_guid": "g", "almond:pose_ref": "flat"})
    assert scene_audit.compare(before, after)["reason_counts"] == {}
    moved = json.loads(json.dumps(after))
    moved["objects"][0]["metadata"]["almond:room_id"] = "room_2"
    assert scene_audit.compare(after, moved)["reason_counts"] == {"metadata_changed": 1}


def test_furniture_rhino_cannot_read_is_not_taken_for_deleted(store, rhino):
    scene_id, _, _, [(instance_id, guid), (other_id, other_guid)] = flat(rhino, ((1000, 1000), (3000, 1000)))
    ok(server.sync_scene, scene_id)
    before = rows(store, scene_id)
    rhino.unreadable = {guid}
    report = ok(server.sync_scene, scene_id)
    assert "removed" not in changes(report) and any(instance_id in note for note in report["notes"])
    assert rows(store, scene_id) == before
    del rhino.objects[other_guid]                           # a real deletion beside it still counts
    report = ok(server.sync_scene, scene_id)
    assert changes(report) == ["removed"] and set(rows(store, scene_id)) == {instance_id}


def test_the_counts_are_complete_when_the_lists_are_shortened(store, rhino):
    scene_id, *_ = flat(rhino, ((1000, 1000), (1050, 1000), (1100, 1000), (9000, 1000), (9100, 1000)))
    report = ok(server.validate_scene_layout, scene_id, detail_limit=1)
    assert (report["collision_count"], report["outside_room_count"]) == (4, 2)
    assert len(report["collisions"]) == len(report["outside_room"]) == 1
