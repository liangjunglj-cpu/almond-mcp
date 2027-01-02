"""Scene edits: proposed and checked first, then done as one undo step or not at all (docs/scene-sync.md)."""
import asyncio
import json
import re
from datetime import timedelta

import pytest
from fastmcp import Client

from almond_mcp import clean_blocks, retrieval_store, scene_document as sd, scene_edit, server
from fake_rhino import FakeRhino
from test_scene_document import CHAIR, CHAIR_TAG, TABLE, call, flat, in_step, new_store, ok, rhino, rows, store, use  # noqa: F401

BLOCK = "gen-dining-table-rect-1"           # has a clean block


@pytest.fixture
def library(store, rhino):
    """The real library beside the test assets, so that blocks can be placed."""
    store.sync_assets([*server.generated_asset_indexer.assets.values(), *(store.get_asset(a) for a in ("chair", "table"))],
                      library_id="generated_assets")
    rhino.boxes[BLOCK] = sd._local_box(store.get_asset(BLOCK))
    return store


def propose(scene_id, *edits, **kwargs):
    return ok(server.propose_scene_edit, scene_id, list(edits), **kwargs)


def refused(tool, *args, **kwargs):
    result = call(tool, *args, **kwargs)
    assert result["status"] == "error", result
    return result


def move(instance_id, **where):
    return {"action": "move", "instance_id": instance_id, **where}


def place(x, y, **more):
    return {"action": "place", "asset_id": BLOCK, "x_mm": x, "y_mm": y, **more}


def revisions(store, scene_id):
    with store._connect() as connection:
        return [(r["operation"], json.loads(r["patch_json"])) for r in connection.execute(
            "SELECT operation, patch_json FROM scene_revisions WHERE scene_id = ? ORDER BY revision", (scene_id,))]


# -- proposing ---------------------------------------------------------------------------------------

def test_proposing_changes_nothing(library, rhino):
    scene_id, _, bedroom, [(a, _), (b, _)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    ledger, document, writes, rhino.requests = library.scene_state(scene_id), rhino.state(), rhino.writes, []
    reply = propose(scene_id, move(a, dx_mm=500, turn_degrees=90), move(b, x_mm=6500, y_mm=2000), place(2500, 3000),
                    {"action": "assign", "instance_id": b, "locked": True})
    assert library.scene_state(scene_id) == ledger and str(rhino.state()) == str(document)
    assert rhino.writes == writes and rhino.requests == ["scene_state"]
    first, second, placed = reply["items"]
    assert first["from"]["x_mm"] == 1000 and first["to"] == {"x_mm": 1500, "y_mm": 1000, "z_mm": 0, "rotation_degrees": 90, "scale": 1}
    assert first["bounds_mm"] == [1250, 700, 0, 1750, 1300, 900]
    assert (second["actions"], second["room_id"], second["locked"]) == (["move", "assign"], bedroom, True)
    assert placed["actions"] == ["place"] and "from" not in placed and placed["to"]["y_mm"] == 3000
    assert reply["passed"] and reply["collision_count"] == 0 and "Nothing has changed yet" in reply["next_step"]


def test_new_and_existing_findings_are_told_apart(store, rhino):
    scene_id, living, _, [(a, _), (b, _), (c, _), (d, _)] = flat(rhino, [(1000, 1000), (1300, 1000), (3000, 1000), (3000, 3900)])
    reply = propose(scene_id, move(c, x_mm=1600), move(b, dy_mm=10))
    pairs = {tuple(x["instances"]): x["new"] for x in reply["collisions"]}
    assert pairs == {tuple(sorted((a, b))): False, tuple(sorted((b, c))): True}
    assert reply["new_collision_count"] == 1 and reply["collisions"][0]["new"]
    assert [(o["instance_id"], o["new"]) for o in reply["outside_room"]] == [(d, False)]
    apart = propose(scene_id, move(a, y_mm=3000), move(c, x_mm=4900))
    assert apart["collision_count"] == 0 and apart["resolved_collisions"] == [sorted((a, b))]
    assert [(o["instance_id"], o["room_id"], o["new"]) for o in apart["outside_room"]] == [(c, living, True), (d, living, False)]
    assert (apart["outside_room_count"], apart["new_outside_room_count"]) == (2, 1)


def test_locked_items_need_permission(store, rhino):
    scene_id, _, _, [(a, guid)] = flat(rhino)
    call(server.register_scene_instance, scene_id, "chair", 1000, 1000, instance_id=a, locked=True)
    for edit in (move(a, dx_mm=100), {"action": "remove", "instance_id": a}, {"action": "assign", "instance_id": a, "locked": False}):
        reply = refused(server.propose_scene_edit, scene_id, [edit])
        assert reply["locked_items"] == [a] and "proposal_id" not in reply
    reply = propose(scene_id, move(a, dx_mm=100), allow_locked=True)
    assert reply["locked_items"] == [a]
    ok(server.commit_scene_edit, reply["proposal_id"])
    assert rhino.tags(guid)["almond:locked"] == "true" and rows(store, scene_id)[a]["pose"]["x_mm"] == 1100


@pytest.mark.parametrize("edit, part", [
    ({"action": "move", "instance_id": "instance_x", "dx_mm": 1}, "Unknown instance_id"),
    ({"action": "move", "instance_id": "A"}, "nothing to change"),
    ({"action": "move", "dx_mm": 1}, "needs instance_id"),
    ({"action": "move", "instance_id": "A", "x_mm": 1, "dx_mm": 1}, "not both"),
    ({"action": "move", "instance_id": "A", "asset_id": "chair"}, "takes no asset_id"),
    ({"action": "remove", "instance_id": "A", "x_mm": 1}, "takes no x_mm"),
    ({"action": "assign", "instance_id": "A", "room_id": "room_x"}, "Unknown room_id"),
    ({"action": "place", "asset_id": BLOCK, "x_mm": 1}, "needs y_mm"),
    ({"action": "place", "asset_id": "gen-nothing-1", "x_mm": 1, "y_mm": 1}, "Unknown generated asset_id"),
    ({"action": "move", "instance_id": "A", "x_mm": float("nan")}, "finite"),
    ({"action": "jump", "instance_id": "A"}, "place"),
])
def test_edits_that_cannot_be_done(library, rhino, edit, part):
    scene_id, _, _, [(a, _)] = flat(rhino)
    edit = {k: a if v == "A" else v for k, v in edit.items()}
    assert part in refused(server.propose_scene_edit, scene_id, [edit])["message"]


def test_an_asset_without_a_block_is_refused_with_the_other_way(library, rhino):
    scene_id, *_ = flat(rhino)
    plans = clean_blocks.load_library_plans(server.Path(server.GENERATED_LIBRARY_DIR))
    mesh_only = next(a for a in server.generated_asset_indexer.assets if a not in plans["eligible"])
    message = refused(server.propose_scene_edit, scene_id, [{**place(1, 1), "asset_id": mesh_only}])["message"]
    assert "place_generated_asset" in message


def test_the_client_sees_typed_edits():
    async def go():
        async with Client(server.mcp) as client:
            [tool] = [t for t in await client.list_tools() if t.name == "propose_scene_edit"]
            bad = await client.call_tool("propose_scene_edit", {"scene_id": "s", "edits": [{"action": "move", "hop": 1}]},
                                         raise_on_error=False)
            return tool, bad
    tool, bad = asyncio.run(go())
    text = json.dumps(getattr(tool, "inputSchema", None) or tool.input_schema)
    assert '"enum": ["place", "move", "remove", "assign"]' in text and bad.is_error and "hop" in bad.content[0].text
    assert tool.annotations.readOnlyHint


# -- committing --------------------------------------------------------------------------------------

def test_commit_is_one_request_and_one_revision(library, rhino):
    scene_id, living, bedroom, [(a, ga), (b, gb), (c, gc)] = flat(rhino, [(1000, 1000), (3000, 1000), (4000, 3000)])
    planned = ok(server.register_scene_instance, scene_id, "table", 6500, 3000, room_id=bedroom)["instance_id"]
    gone = ok(server.register_scene_instance, scene_id, "table", 6500, 800, room_id=bedroom)["instance_id"]
    before, count = rhino.state(), len(revisions(library, scene_id))
    reply = propose(scene_id, move(a, dx_mm=5500, rotation_degrees=90), {"action": "remove", "instance_id": b},
                    {"action": "assign", "instance_id": c, "room_id": "none", "locked": True}, place(2500, 2000, rotation_degrees=90),
                    move(planned, x_mm=2000, y_mm=3400), {"action": "remove", "instance_id": gone})
    rhino.requests, steps = [], len(rhino.undo_steps)
    done = ok(server.commit_scene_edit, reply["proposal_id"])
    assert rhino.requests.count("execute") == 1 and len(rhino.undo_steps) == steps + 1
    assert done["items"] == reply["items"] and done["collisions"] == reply["collisions"]

    after = rows(library, scene_id)
    new = reply["items"][3]["instance_id"]
    assert set(after) == {a, c, planned, new}
    assert (after[a]["pose"]["x_mm"], after[a]["pose"]["rotation_degrees"], after[a]["room_id"]) == (6500, 90, bedroom)
    assert (after[c]["locked"], after[c]["room_id"]) == (True, None) and rhino.tags(gc)["almond:room_id"] == "none"
    assert after[planned]["guids"] == [] and (after[planned]["pose"]["x_mm"], after[planned]["room_id"]) == (2000, living)
    assert after[new]["room_id"] == living and rhino.tags(after[new]["guids"][0])["almond:instance_id"] == new
    assert ga in rhino.objects and gb not in rhino.objects
    log = revisions(library, scene_id)
    assert len(log) == count + 1 and log[-1][0] == "edit_scene" and log[-1][1]["proposal_id"] == reply["proposal_id"]
    assert log[-1][1]["before"][b]["pose"]["x_mm"] == 3000
    in_step(scene_id, rhino)

    rhino.undo()                                    # one step takes all of it back, and a sync follows
    assert str(rhino.state()) == str(before)
    ok(server.sync_scene, scene_id)
    assert set(rows(library, scene_id)) >= {a, b, c} and rows(library, scene_id)[a]["pose"]["x_mm"] == 1000


def test_a_placed_item_can_be_moved_by_a_later_proposal(library, rhino):
    """Into a scene that was never saved to a document."""
    scene_id = ok(server.create_design_scene, "New")["scene"]["scene_id"]
    reply = propose(scene_id, place(1000, 1000), place(4000, 1000, locked=False))
    ok(server.commit_scene_edit, reply["proposal_id"])
    first = reply["items"][0]["instance_id"]
    listed = ok(server.get_design_scene, scene_id, list_items=True)
    assert listed["listed_from"] == "open_document" and {i["instance_id"] for i in listed["items"]} == {
        i["instance_id"] for i in reply["items"]}
    again = propose(scene_id, move(first, dy_mm=2000, turn_degrees=-30))
    ok(server.commit_scene_edit, again["proposal_id"])
    pose = rows(library, scene_id)[first]["pose"]
    assert (pose["y_mm"], pose["rotation_degrees"]) == (3000, 330)
    in_step(scene_id, rhino)


def test_new_collisions_need_the_flag(store, rhino):
    scene_id, _, _, [(a, _), (b, _), (c, _)] = flat(rhino, [(1000, 1000), (3000, 1000), (3100, 1000)])
    ledger, document = store.scene_state(scene_id), rhino.state()
    reply = propose(scene_id, move(a, x_mm=2600))
    assert "allow_new_collisions" in reply["next_step"]
    no = refused(server.commit_scene_edit, reply["proposal_id"])
    assert no["new_collision_count"] == 2 and not no["document_changed"]
    assert store.scene_state(scene_id) == ledger and str(rhino.state()) == str(document)
    done = ok(server.commit_scene_edit, reply["proposal_id"], allow_new_collisions=True)
    assert done["new_collision_count"] == 2 and done["collision_count"] == 3
    # a collision that was there before does not stand in the way
    ok(server.commit_scene_edit, propose(scene_id, move(c, dy_mm=20))["proposal_id"])


def test_second_commit_and_unknown_or_expired_proposals(store, rhino, monkeypatch):
    scene_id, _, _, [(a, _)] = flat(rhino)
    reply, kept = propose(scene_id, move(a, dx_mm=100)), propose(scene_id, move(a, dx_mm=100))
    ok(server.commit_scene_edit, reply["proposal_id"])
    document = rhino.state()
    assert "already carried out" in refused(server.commit_scene_edit, reply["proposal_id"])["message"]
    assert refused(server.commit_scene_edit, kept["proposal_id"])["changed_items"] == [a]
    assert "Unknown or expired" in refused(server.commit_scene_edit, "edit_x")["message"]
    monkeypatch.setattr(retrieval_store, "PROPOSAL_LIFE", timedelta(seconds=-1))
    assert "Unknown or expired" in refused(server.commit_scene_edit, kept["proposal_id"])["message"]
    assert str(rhino.state()) == str(document)


def test_a_proposal_survives_a_server_restart(store, rhino, monkeypatch):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal = propose(scene_id, move(a, dx_mm=100))["proposal_id"]
    monkeypatch.setattr(server, "retrieval_store", new_store(store.database_path))
    ok(server.commit_scene_edit, proposal)


# -- the document is not what was proposed for -------------------------------------------------------

def test_an_edited_item_changed_in_between(store, rhino):
    scene_id, living, bedroom, [(a, ga), (b, gb)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    for change in (lambda: rhino.transform(ga, shift=(50, 0, 0)), lambda: rhino.tag(ga, ["room_id", bedroom]),
                   lambda: rhino.transform(ga, [[1.1, 0, 0], [0, 1, 0], [0, 0, 1]]), lambda: rhino.objects.pop(ga)):
        ok(server.sync_scene, scene_id)
        proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]
        change()
        document, ledger = rhino.state(), store.scene_state(scene_id)
        reply = refused(server.commit_scene_edit, proposal)
        assert reply["changed_items"] == [a] if ga in rhino.objects else "Unknown instance_id" in reply["message"]
        assert str(rhino.state()) == str(document) and store.scene_state(scene_id) == ledger


def test_another_item_matters_only_when_it_changes_the_check(store, rhino):
    scene_id, _, _, [(a, _), (b, gb)] = flat(rhino, [(1000, 1000), (4000, 1000)])
    proposal = propose(scene_id, move(a, x_mm=2000))["proposal_id"]
    rhino.transform(gb, shift=(-1900, 0, 0))                # now where the chair is to go
    reply = refused(server.commit_scene_edit, proposal, allow_new_collisions=True)
    assert "The scene changed since the proposal" in reply["message"] and reply["new_collision_count"] == 1
    rhino.transform(gb, shift=(1700, 100, 0))               # elsewhere than before, but in nobody's way
    ok(server.commit_scene_edit, proposal)
    assert rows(store, scene_id)[b]["pose"]["x_mm"] == 3800  # and the ledger has that too
    in_step(scene_id, rhino)


def test_moved_between_the_check_and_the_script(store, rhino, monkeypatch):
    scene_id, _, _, [(a, guid)] = flat(rhino)
    proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]

    def send(payload, timeout=60.0):
        if json.loads(payload)["type"] == "execute":
            rhino.transform(guid, shift=(10, 0, 0))
        return rhino.send(payload, timeout)

    monkeypatch.setattr(server, "_send_and_receive", send)
    reply = refused(server.commit_scene_edit, proposal)
    assert not reply["document_changed"] and "a moment ago" in reply["message"]
    assert sd.pose_of(rhino.objects[guid]["matrix"])[0]["x_mm"] == 1010


def test_the_wrong_document(store, rhino, monkeypatch):
    scene_id, _, _, [(a, guid)] = flat(rhino)
    proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]
    other = FakeRhino(key="file:c:\\work\\other.3dm")
    use(monkeypatch, other)
    assert "other.3dm" in refused(server.commit_scene_edit, proposal)["message"]
    assert "other.3dm" in refused(server.propose_scene_edit, scene_id, [move(a, x_mm=1)])["message"]
    # a copy of the file holds the scene too, but it is not the one that was looked at
    variant = FakeRhino(key="file:c:\\work\\variant.3dm")
    variant.strings = dict(rhino.strings)
    variant.block(CHAIR, 1000, 1000, tags=rhino.tags(guid), guid=guid)
    use(monkeypatch, variant)
    assert "variant.3dm" in refused(server.commit_scene_edit, proposal)["message"]
    assert "execute" not in other.requests + variant.requests


def test_rhino_closed_or_too_old(store, rhino):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]
    rhino.answers = False
    assert "not running" in refused(server.commit_scene_edit, proposal)["message"]
    rhino.answers, rhino.older = True, True
    assert "0.9" in refused(server.propose_scene_edit, scene_id, [move(a, x_mm=1)])["message"]


def test_ledger_edits_made_offline_go_first(store, rhino):
    scene_id, _, _, [(a, _)] = flat(rhino)
    rhino.answers = False
    ok(server.upsert_design_room, scene_id, "Hall", [0, 4000, 0, 5000, 6000, 2700])
    rhino.answers = True
    assert "sync_scene" in refused(server.propose_scene_edit, scene_id, [move(a, x_mm=1)])["message"]
    ok(server.sync_scene, scene_id)
    propose(scene_id, move(a, x_mm=1500))


# -- failures ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("step", range(5))
def test_failure_part_way_changes_nothing(library, rhino, step):
    scene_id, _, _, [(a, _), (b, _)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    reply = propose(scene_id, {"action": "remove", "instance_id": a}, move(b, x_mm=6500), place(1500, 1500),
                    {"action": "assign", "instance_id": b, "locked": True})
    ledger, document, steps = library.scene_state(scene_id), rhino.state(), len(rhino.undo_steps)
    rhino.fail_at = step
    if step == 4:                                           # remove, move, place, tags: no fifth step
        ok(server.commit_scene_edit, reply["proposal_id"])
        return
    failed = refused(server.commit_scene_edit, reply["proposal_id"])
    assert "expected failure" in failed["message"] and "Nothing was changed" in failed["message"]
    assert (failed["document_changed"], failed["ledger_changed"]) == (False, False)
    assert str(rhino.state()) == str(document) and len(rhino.undo_steps) == steps and library.scene_state(scene_id) == ledger
    rhino.fail_at = None
    ok(server.commit_scene_edit, reply["proposal_id"])      # the proposal still stands
    in_step(scene_id, rhino)


def test_a_rollback_that_did_not_work_is_reported(store, rhino):
    scene_id, _, _, [(a, _), (b, gb)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    reply, ledger = propose(scene_id, move(a, x_mm=1500), move(b, x_mm=3500)), store.scene_state(scene_id)
    rhino.layer_locked, rhino.rolls_back = {gb}, False
    failed = refused(server.commit_scene_edit, reply["proposal_id"])
    assert failed["document_changed"] and "sync_scene" in failed["message"] and store.scene_state(scene_id) == ledger


def test_a_running_command_is_not_disturbed(store, rhino):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]
    rhino.busy = True
    assert "command is running" in refused(server.commit_scene_edit, proposal)["message"]
    rhino.busy = False
    ok(server.commit_scene_edit, proposal)


@pytest.mark.parametrize("done", [True, False])
def test_a_lost_reply(store, rhino, monkeypatch, done):
    """What Rhino's report and the document say counts, not the reply."""
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal = propose(scene_id, move(a, x_mm=1500))["proposal_id"]

    def send(payload, timeout=60.0):
        if json.loads(payload)["type"] != "execute":
            return rhino.send(payload, timeout)
        if done:
            rhino.send(payload, timeout)
        raise TimeoutError

    monkeypatch.setattr(server, "_send_and_receive", send)
    reply = call(server.commit_scene_edit, proposal)
    assert (reply["status"], reply["document_changed"]) == (("success", True) if done else ("error", False))
    assert rows(store, scene_id)[a]["pose"]["x_mm"] == (1500 if done else 1000)


def test_a_script_that_finishes_after_the_timeout_counts_as_done(store, rhino, monkeypatch):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal, waiting = propose(scene_id, move(a, x_mm=1500))["proposal_id"], []

    def send(payload, timeout=60.0):
        if json.loads(payload)["type"] == "execute":
            waiting.append(payload)
            return json.dumps({"status": "error", "message": "Execution timed out"})
        while waiting:
            rhino.send(waiting.pop(), timeout)
        return rhino.send(payload, timeout)

    monkeypatch.setattr(server, "_send_and_receive", send)
    ok(server.commit_scene_edit, proposal)
    in_step(scene_id, rhino)


def test_rhino_gone_after_the_script_was_sent(store, rhino, monkeypatch):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal, ledger = propose(scene_id, move(a, x_mm=1500))["proposal_id"], store.scene_state(scene_id)

    def send(payload, timeout=60.0):
        if json.loads(payload)["type"] == "execute":
            rhino.answers = False
        return rhino.send(payload, timeout)

    monkeypatch.setattr(server, "_send_and_receive", send)
    reply = refused(server.commit_scene_edit, proposal)
    assert reply["document_changed"] is None and "not known" in reply["message"] and store.scene_state(scene_id) == ledger


def test_ledger_failure_after_rhino_is_done(store, rhino, monkeypatch):
    scene_id, _, _, [(a, _)] = flat(rhino)
    proposal, ledger = propose(scene_id, move(a, x_mm=1500))["proposal_id"], store.scene_state(scene_id)

    def locked(plan):
        raise server.sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(store, "apply_document_plan", locked)
        reply = refused(server.commit_scene_edit, proposal)
    assert (reply["document_changed"], reply["ledger_changed"]) == (True, False)
    assert "sync_scene" in reply["message"] and store.scene_state(scene_id) == ledger
    assert "already" in refused(server.commit_scene_edit, proposal)["message"]
    ok(server.sync_scene, scene_id)
    assert rows(store, scene_id)[a]["pose"]["x_mm"] == 1500


# -- shapes ------------------------------------------------------------------------------------------

def test_mirrored_scaled_and_tilted_items_keep_their_shape(store, rhino):
    scene_id, _, _, placed = flat(rhino, [(1000, 1000), (3000, 1000), (1000, 3000)])
    shapes = ([[-1, 0, 0], [0, 1, 0], [0, 0, 1]], [[1.4, 0, 0], [0, 1, 0], [0, 0, 0.8]], [[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    shifts = ((2000, 0, 0), (-1200, 0, 0), (0, 3000, 250))
    for (_, guid), linear, shift in zip(placed, shapes, shifts):
        rhino.transform(guid, linear, shift)
    ok(server.sync_scene, scene_id)
    before = rows(store, scene_id)
    matrices = {i: rhino.objects[g]["matrix"].copy() for i, g in placed}
    reply = propose(scene_id, *(move(i, dx_mm=200, turn_degrees=30) for i, _ in placed[:2]), move(placed[2][0], dy_mm=-300))
    assert [list(item["shape"]) for item in reply["items"]] == [["mirrored"], ["scale_xyz"], ["tilted"]]
    ok(server.commit_scene_edit, reply["proposal_id"], allow_new_collisions=True)
    after = rows(store, scene_id)
    for i, guid in placed:
        old, new = (m[:, :3] for m in (matrices[i], rhino.objects[guid]["matrix"]))
        assert new.T @ new == pytest.approx(old.T @ old) and sd.np.linalg.det(new) == pytest.approx(sd.np.linalg.det(old))
        assert sd._shape(after[i]) == sd._shape(before[i]) and after[i]["pose"]["scale"] == before[i]["pose"]["scale"]
    assert after[placed[0][0]]["pose"]["rotation_degrees"] == 30
    in_step(scene_id, rhino)


def test_turning_a_turned_item_does_not_grow_its_box(store, rhino):
    scene_id, _, _, [(a, guid)] = flat(rhino)
    rhino.transform(guid, sd.matrix_of({"x_mm": 0, "y_mm": 0, "z_mm": 0, "rotation_degrees": 45, "scale": 1})[:, :3], (2000, 0, 0))
    [item] = propose(scene_id, move(a, rotation_degrees=90))["items"]
    assert item["bounds_mm"][3] - item["bounds_mm"][0] == 500 and "shape" not in item


def test_loose_meshes(store, rhino):
    parts = [rhino.mesh([-300, -250, 0, 300, 250, 450], 1000, 1000, tags=CHAIR_TAG),
             rhino.mesh([-300, 200, 450, 300, 250, 900], 1000, 1000, tags=CHAIR_TAG)]
    scene_id = ok(server.sync_scene)["scene_id"]
    [a] = rows(store, scene_id)
    reply = propose(scene_id, move(a, x_mm=2000, turn_degrees=90))
    assert reply["items"][0]["to"]["rotation_degrees"] == 90
    ok(server.commit_scene_edit, reply["proposal_id"])
    assert rows(store, scene_id)[a]["pose"] == {"x_mm": 2000, "y_mm": 1000, "z_mm": 0, "rotation_degrees": 90, "scale": 1}
    in_step(scene_id, rhino)
    for guid in parts:
        rhino.tag(guid, ["pose_ref", "flat"])               # a rug: it has no volume to read a rotation from
    assert "not turned" in refused(server.propose_scene_edit, scene_id, [move(a, turn_degrees=10)])["message"]


def test_items_rhino_will_not_let_go(store, rhino):
    scene_id, _, _, [(a, ga), (b, gb)] = flat(rhino, [(1000, 1000), (3000, 1000)])
    rhino.objects[ga]["locked"] = True
    assert "locked in Rhino" in refused(server.propose_scene_edit, scene_id, [move(a, dx_mm=1)])["message"]
    del rhino.objects[gb]
    rhino.nested = [b]
    assert "inside a block" in refused(server.propose_scene_edit, scene_id, [move(b, dx_mm=1)])["message"]


def test_the_explicit_room_wins_over_the_one_it_stands_in(store, rhino):
    scene_id, living, bedroom, [(a, guid)] = flat(rhino)
    reply = propose(scene_id, move(a, x_mm=6500, room_id=living))
    assert reply["items"][0]["room_id"] == living and reply["outside_room"][0]["stands_in_room"] == bedroom
    ok(server.commit_scene_edit, reply["proposal_id"])
    assert rhino.tags(guid)["almond:room_id"] == living and rows(store, scene_id)[a]["room_id"] == living
    in_step(scene_id, rhino)


def test_unsynced_changes_in_rhino_are_the_starting_point(store, rhino):
    scene_id, _, _, [(a, guid)] = flat(rhino)
    copy = rhino.copy(guid, (2000, 0, 0))
    listed = {i["instance_id"]: i for i in ok(server.get_design_scene, scene_id, list_items=True)["items"]}
    [b] = set(listed) - {a}
    assert listed[b]["x_mm"] == 3000
    reply = propose(scene_id, move(b, dx_mm=500))
    assert reply["unsynced_changes"] == {"copied": 1}
    ok(server.commit_scene_edit, reply["proposal_id"])
    assert rows(store, scene_id)[b]["guids"] == [copy] and rhino.tags(copy)["almond:instance_id"] == b
    in_step(scene_id, rhino)


# -- the script --------------------------------------------------------------------------------------

def test_the_bridge_finds_one_entry_point_and_the_record_comes_last(library, rhino, monkeypatch):
    scene_id, *_ = flat(rhino)
    scripts = []

    def send(payload, timeout=60.0):
        scripts.append(json.loads(payload).get("script", ""))
        return rhino.send(payload, timeout)

    monkeypatch.setattr(server, "_send_and_receive", send)
    ok(server.commit_scene_edit, propose(scene_id, place(1500, 3000), place(3500, 3000))["proposal_id"])
    [script] = filter(None, scripts)
    assert len(re.findall(r"\bRun\(", script)) == 1 and script.count("public static class AlmondScene") == 1
    assert script.index("Placement1.Place(doc);") < script.index('Report(doc, "done"')


def test_block_templates_are_unchanged_by_the_class_form():
    plans = clean_blocks.load_library_plans(server.Path(server.GENERATED_LIBRARY_DIR))["assets"]
    where = {"x_mm": 1, "y_mm": 2, "z_mm": 0, "rotation_degrees": 0, "layer": "L", "report_path": "r"}
    whole = clean_blocks.placement_script(plans[BLOCK], **where)
    part = clean_blocks.placement_class("Placement0", plans[BLOCK], **where)
    assert whole.partition("public class Script")[2].replace(" Run(", " Place(") == part.partition("Placement0")[2]


def test_limits(store, rhino):
    scene_id, _, _, [(a, _)] = flat(rhino)
    for edits in ([], [move(a, dx_mm=1)] * (scene_edit.MAX_EDITS + 1)):
        assert "1 to 100" in refused(server.propose_scene_edit, scene_id, edits)["message"]


def test_more_collisions_than_a_reply_lists(store, rhino):
    """The check behind a proposal is complete; only the list in the reply is short."""
    scene_id, _, _, placed = flat(rhino, [(1000 + n, 1000) for n in range(35)] + [(4000, 3000)])
    reply = propose(scene_id, move(placed[-1][0], x_mm=4100))
    assert reply["collision_count"] == 35 * 34 // 2 and reply["new_collision_count"] == 0 and len(reply["collisions"]) == 50
