"""Which faces bound a room: a closed room volume is its own envelope unless the elements around it form one.

Carried over from the 0.8.0 captures: a shading device within 0.35 m of a room volume made the room
'not self-enclosed', so the daylight study dropped the volume and ran without walls (sDA silently wrong)."""
from __future__ import annotations

import numpy as np
import pytest

from almond_mcp.environment import rooms as rm, studies
from tests.test_rooms_constructions import _add, _box, _model


@pytest.fixture(autouse=True)
def _runs_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


def _empty() -> dict:
    return {"units_to_m": 1.0, "rhino_north_deg": 90.0, "objects": [], "missing": [], "skipped": []}


def _zone(m: dict, name: str = "Office", x0: float = 0.0, **tags) -> None:
    """A 6 x 5 x 3 m room volume with a 4 x 1.6 m window on its south face (y = 0)."""
    _add(m, name, "Rooms", _box(x0, 0, 0, x0 + 6, 5, 3), room=name, room_use="office", **tags)
    _add(m, f"{name} window", "Glazing",
         ([x0 + 1, -0.01, 0.8, x0 + 5, -0.01, 0.8, x0 + 5, -0.01, 2.4, x0 + 1, -0.01, 2.4], [0, 1, 2, 0, 2, 3]),
         construction="win_double_lowe_ar_alu_tb")


def _by_name(data: dict):
    rooms, encs, scene, notes = studies.prepare_rooms(data)
    return {r.name: e for r, e in zip(rooms, encs)}, notes


def test_shading_screen_in_front_of_a_zone_does_not_remove_its_walls():
    m = _empty()
    _zone(m)
    # a brise-soleil screen 0.2 m in front of the glazed facade, and two fins beside the window
    _add(m, "Screen", "Shading", _box(0.5, -0.3, 0.6, 5.5, -0.2, 2.6))
    for i, x in enumerate((0.6, 5.3)):
        _add(m, f"Fin {i}", "Shading", _box(x, -0.6, 0, x + 0.1, -0.1, 3))
    enc, notes = _by_name(m)
    office = enc["Office"]
    assert office.self_enclosed and office.state == "enclosed"
    assert not office.envelope_ambiguous
    # the reply says which elements were taken as shading rather than walls
    assert any("Office" in n and "Screen" in n and "shading" in n for n in notes)


def test_daylight_keeps_the_zone_walls_next_to_a_shading_device():
    m = _empty()
    _zone(m)
    _add(m, "Screen", "Shading", _box(0.5, -0.3, 0.6, 5.5, -0.2, 2.6))
    rooms, encs, scene, _ = studies.prepare_rooms(m)
    dscene, _ = studies._daylight_shells(m, rooms, encs, scene, None)
    assert any(o.get("room_shell") == "Office" for o in dscene.objects)
    res = studies.run_rooms_daylight(m, None, "daylight_factor", "draft", spacing=1.0)
    # with walls and a roof a side-lit 6 x 5 m office is far from the open-sky ~100 % DF it got without them
    assert res["rooms"][0]["average_df_pct"] < 20


def test_open_rooms_drawn_as_volumes_are_still_recognised():
    m = _empty()
    # a loggia: walls on three sides and a roof around a room volume, open to the south
    _add(m, "Loggia", "Rooms", _box(0, 0, 0, 3, 3, 3), room="Loggia", room_use="living")
    for name, geo in (("N", _box(0, 3, 0, 3, 3.2, 3)), ("E", _box(3, 0, 0, 3.2, 3.2, 3)), ("W", _box(-0.2, 0, 0, 0, 3.2, 3))):
        _add(m, f"Loggia wall {name}", "Walls", geo)
    _add(m, "Loggia roof", "Roof", _box(-0.2, 0, 3, 3.2, 3.2, 3.2))
    # a pavilion: a room volume under a roof on four posts
    P = 10
    _add(m, "Pavilion", "Rooms", _box(P, 0, 0, P + 4, 4, 3), room="Pavilion", room_use="outdoor")
    _add(m, "Pavilion roof", "Roof", _box(P - 0.3, -0.3, 3, P + 4.3, 4.3, 3.15))
    for i, (x, y) in enumerate([(0, 0), (3.8, 0), (0, 3.8), (3.8, 3.8)]):
        _add(m, f"Post {i}", "Posts", _box(P + x, y, 0, P + x + 0.2, y + 0.2, 3))
    enc, notes = _by_name(m)
    assert enc["Loggia"].state == "semi_open" and not enc["Loggia"].self_enclosed
    assert not enc["Loggia"].envelope_ambiguous
    pav = enc["Pavilion"]
    assert pav.state == "open" and not pav.self_enclosed
    # a roof alone could also be a slab over a closed room: say so, and how to settle it
    assert pav.envelope_ambiguous and pav.to_json()["envelope"]["ambiguous"]
    assert any("Pavilion" in n and "almond:room_enclosure" in n for n in notes)


def test_walls_on_two_sides_without_a_roof_are_ambiguous_and_keep_the_volume():
    m = _empty()
    _zone(m)
    # deep screens on the east and west sides (could be walls), no roof
    _add(m, "Screen E", "Shading", _box(6.1, -0.2, 0, 6.3, 5.2, 3))
    _add(m, "Screen W", "Shading", _box(-0.3, -0.2, 0, -0.1, 5.2, 3))
    enc, notes = _by_name(m)
    office = enc["Office"]
    assert office.self_enclosed and office.state == "enclosed" and office.envelope_ambiguous
    assert any("Office" in n and "ambiguous" in n for n in notes)


def test_room_enclosure_tag_settles_an_ambiguous_envelope():
    m = _empty()
    _add(m, "Kiosk", "Rooms", _box(0, 0, 0, 4, 4, 3), room="Kiosk", room_use="office", room_enclosure="closed")
    _add(m, "Canopy", "Roof", _box(-0.3, -0.3, 3, 4.3, 4.3, 3.15))
    _add(m, "Arcade", "Rooms", _box(10, 0, 0, 14, 4, 3), room="Arcade", room_use="outdoor", room_enclosure="open")
    _add(m, "Arcade screen", "Shading", _box(9.5, -0.3, 0.5, 14.5, -0.2, 2.5))
    enc, notes = _by_name(m)
    assert enc["Kiosk"].self_enclosed and enc["Kiosk"].state == "enclosed" and not enc["Kiosk"].envelope_ambiguous
    assert enc["Kiosk"].to_json()["envelope"]["basis"] == "room faces (almond:room_enclosure=closed)"
    arcade = enc["Arcade"]
    assert not arcade.self_enclosed and arcade.state == "open" and not arcade.envelope_ambiguous
    with pytest.raises(ValueError, match="room_enclosure"):
        rm.rooms_from_export({"objects": [{"guid": "a", "room": "X", "room_enclosure": "sometimes",
                                           "vertices": _box(0, 0, 0, 1, 1, 2)[0], "faces": _box(0, 0, 0, 1, 1, 2)[1]}]})


def test_reference_model_rooms_keep_their_states():
    enc, _ = _by_name(_model())
    assert enc["Living"].self_enclosed and not enc["Living"].envelope_ambiguous
    assert enc["Loggia"].state == "semi_open" and not enc["Loggia"].envelope_ambiguous
    assert enc["Pavilion"].state == "open"           # drawn as surfaces: never self-enclosed


def test_room_enclosure_is_an_exported_and_taggable_key():
    from almond_mcp.environment import rhino
    assert "room_enclosure" in rhino.TAG_KEYS
    assert '"room_enclosure"' in rhino._CS_EXPORT
    assert "almond:room_enclosure" in rhino.tag_script({"0b6e3f1e-1111-2222-3333-444455556666": {"room_enclosure": "open"}}) \
        or '"room_enclosure"' in rhino.tag_script({"0b6e3f1e-1111-2222-3333-444455556666": {"room_enclosure": "open"}})


WINDOWS = [(1.0, 5.0, 0.8, 2.4, -0.01), (1.3, 4.1, 0.9, 2.2, 0.0), (0.7, 2.9, 1.1, 2.7, 0.05)]


def _zone_with(window) -> dict:
    x0, x1, z0, z1, y = window
    m = _empty()
    _add(m, "Office", "Rooms", _box(0, 0, 0, 6, 5, 3), room="Office", room_use="office")
    _add(m, "Office window", "Glazing", ([x0, y, z0, x1, y, z0, x1, y, z1, x0, y, z1], [0, 1, 2, 0, 2, 3]),
         construction="win_double_lowe_ar_alu_tb")
    return m


@pytest.mark.parametrize("window", WINDOWS)
def test_room_shell_is_cut_at_the_window_outline(window):
    """The shell round a self-enclosed volume is cut at the window outline, not at the 0.5 m sampling cells:
    it neither covers the glass (the false 'window on an opaque surface' of the 0.8.0 captures, for a window
    drawn on the room's face) nor leaves the wall beside it open."""
    from almond_mcp.environment.raytrace import BVH
    m = _zone_with(window)
    x0, x1, z0, z1, y = window
    rooms, encs, scene, _ = studies.prepare_rooms(m)
    dscene, _ = studies._daylight_shells(m, rooms, encs, scene, None)
    shell = dscene.tri_object == next(i for i, o in enumerate(dscene.objects) if o.get("room_shell") == "Office")
    _, area = dscene.normals()
    win = (x1 - x0) * (z1 - z0)
    assert float(area[shell].sum()) == pytest.approx(2 * (6 * 5 + 6 * 3 + 5 * 3) - win, abs=0.25 * win)
    # rays straight through the glass, away from its edge, find no shell
    a, b, c = (dscene.vertices[dscene.triangles[shell][:, i]] for i in range(3))
    gx, gz = np.meshgrid(np.linspace(x0 + 0.15, x1 - 0.15, 12), np.linspace(z0 + 0.15, z1 - 0.15, 8))
    o = np.column_stack([gx.ravel(), np.full(gx.size, -1.0), gz.ravel()])
    _, tri = BVH(a, b, c).intersect(o, np.tile([0.0, 1.0, 0.0], (len(o), 1)), t_max=1.5)
    assert (tri < 0).all()


def test_self_enclosed_room_window_is_not_reported_as_covered():
    m = _zone_with(WINDOWS[1])
    rooms, encs, scene, _ = studies.prepare_rooms(m)
    dscene, _ = studies._daylight_shells(m, rooms, encs, scene, None)
    assert studies.covered_glazing(dscene) == []
    res = studies.run_rooms_daylight(m, None, "daylight_factor", "draft", spacing=1.0)
    assert not any("opaque surface" in n for n in res["notes"])
