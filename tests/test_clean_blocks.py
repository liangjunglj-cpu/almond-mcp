"""Native clean-block plans: welding, part splitting, box fitting, roles, the
built plan file, the Rhino placement script, and the server tools (no Rhino)."""
import importlib.util
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
LIBRARY = REPO / "GeneratedAssetfiles"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from almond_mcp import clean_blocks as cb  # noqa: E402

CUBE_FACES = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
              (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]


def _worst(distances):
    """Largest distance over both directions of a _two_sided result."""
    return max(float(d.max()) for d in distances)


def box_triangles(center, size, yaw_deg=0.0):
    """Triangle soup (n, 3, 3) of a box, every triangle with its own vertex copies (like UV seams)."""
    corners = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]) * size
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    corners = corners @ rot.T + center
    return np.array([[corners[i] for i in face] for face in CUBE_FACES], dtype=float)


def test_weld_merges_seam_copies_only():
    vertices, faces = cb.weld(box_triangles([0, 0, 0], np.array([10, 20, 30])))
    assert len(vertices) == 8 and len(faces) == 12


def test_parts_touching_at_a_corner_stay_separate():
    a = box_triangles([0, 0, 0], np.array([10, 10, 10]))
    b = box_triangles([10, 10, 10], np.array([10, 10, 10]))  # shares exactly one corner
    vertices, faces = cb.weld(np.concatenate([a, b]))
    assert len(vertices) == 15
    assert len(np.unique(cb.components(faces))) == 2


def test_fit_box_recovers_a_rotated_box():
    size = np.array([400.0, 60.0, 30.0])
    tris = box_triangles([100, 50, 700], size, yaw_deg=27)
    points, _ = cb.weld(tris)
    box = cb.fit_box(points)
    assert np.allclose(sorted(box["size"]), sorted(size), atol=1.0)
    assert np.allclose(box["center"], [100, 50, 700], atol=0.5)
    assert cb.box_distance(points, box).max() < 1.0
    axes = box["axes"]
    assert np.allclose(axes @ axes.T, np.eye(3), atol=1e-9)
    assert np.isclose(np.linalg.det(axes), 1.0)


def test_fit_box_prefers_the_unrotated_frame():
    points, _ = cb.weld(box_triangles([0, 0, 0], np.array([50.0, 50.0, 700.0])))
    box = cb.fit_box(points)
    assert np.allclose(np.abs(box["axes"]), np.eye(3)[[2, 0, 1]], atol=1e-9)


def test_box_distance_inside_and_outside():
    box = {"center": np.zeros(3), "axes": np.eye(3), "size": np.array([10.0, 10.0, 10.0])}
    d = cb.box_distance(np.array([[0, 0, 0], [5, 0, 0], [8, 0, 0], [8, 9, 0]], dtype=float), box)
    assert np.allclose(d, [5, 0, 3, 5])


def _table_boxes():
    parts = [([0, 0, 730], [1600, 900, 40])]
    parts += [([sx * 760, sy * 410, 355], [50, 50, 710]) for sx in (-1, 1) for sy in (-1, 1)]
    parts += [([0, sy * 410, 650], [1470, 20, 100]) for sy in (-1, 1)]
    tris = np.concatenate([box_triangles(c, np.array(s, float)) for c, s in parts])
    return [cb.fit_box(cb.weld(box_triangles(c, np.array(s, float)))[0]) for c, s in parts], tris


def test_classify_and_group_a_table():
    boxes, _ = _table_boxes()
    roles = cb.classify(boxes, 750)
    assert roles == ["TOP", "LEG", "LEG", "LEG", "LEG", "RAIL", "RAIL"]
    groups = cb.group_repeats(boxes, roles)
    assert sorted(len(g) for g in groups) == [1, 2, 4]
    assert cb.classify(boxes, 750, furniture=False)[:2] == ["PLATE", "POST"]


def test_plan_of_a_synthetic_table(tmp_path, monkeypatch):
    _, tris = _table_boxes()
    monkeypatch.setattr(cb.drafting, "load_triangles", lambda *a, **k: tris)
    glb = tmp_path / "table.glb"
    glb.write_bytes(b"stand-in")
    plan = cb.plan_asset(glb, "test-table", category="table")
    assert plan["eligible"], plan["reason"]
    assert plan["roles"] == {"TOP": 1, "LEG": 4, "RAIL": 2}
    assert plan["deviation"]["max_mm"] < 1.0
    assert len(plan["plan_sha256"]) == 64


def test_ineligible_plan_keeps_its_verdict_but_no_geometry(tmp_path, monkeypatch):
    # an ellipsoid with three different axes: no box, cylinder or revolve stands in for it
    # (a sphere would rightly become a revolve)
    phi, theta = np.meshgrid(np.linspace(0, np.pi, 20), np.linspace(0, 2 * np.pi, 40))
    pts = np.stack([np.sin(phi) * np.cos(theta), np.sin(phi) * np.sin(theta), np.cos(phi)], -1) * [300, 180, 120]
    quads = [(pts[i, j], pts[i + 1, j], pts[i + 1, j + 1]) for i in range(39) for j in range(19)]
    quads += [(pts[i, j], pts[i + 1, j + 1], pts[i, j + 1]) for i in range(39) for j in range(19)]
    monkeypatch.setattr(cb.drafting, "load_triangles", lambda *a, **k: np.array(quads))
    glb = tmp_path / "blob.glb"
    glb.write_bytes(b"blob")
    plan = cb.plan_asset(glb, "test-blob")
    assert not plan["eligible"] and "deviation" in plan["reason"]
    assert "groups" not in plan


@pytest.mark.parametrize("asset_id, category", [("gen-dining-table-rect-1", "table"),
                                                ("gen-shelving-cube-2x4-1", "storage")])
def test_refit_matches_the_stored_plan(asset_id, category):
    """The stored plans are what the current fitter produces (a fitter change that forgets
    to bump PLAN_VERSION, or a stale rebuild, shows here)."""
    plan = cb.plan_asset(LIBRARY / "models" / f"{asset_id}.glb", asset_id, category=category)
    stored = cb.load_library_plans(LIBRARY)["assets"][asset_id]
    assert plan["eligible"], plan["reason"]
    assert plan["plan_sha256"] == stored["plan_sha256"] and plan["fitter"] == stored["fitter"]
    assert plan["deviation"] == stored["deviation"]
    if asset_id == "gen-dining-table-rect-1":
        assert plan["roles"] == {"TOP": 1, "LEG": 4, "RAIL": 4}


def test_built_plan_file_matches_the_library():
    plans = cb.load_library_plans(LIBRARY)
    assert plans["plan_version"] == cb.PLAN_VERSION
    assert cb.stale_plans(LIBRARY, plans) == [], "run python tools/build_clean_blocks.py"
    assert plans["eligible"] == sorted(a for a, p in plans["assets"].items() if p["eligible"])
    for asset_id in plans["eligible"]:
        plan = plans["assets"][asset_id]
        assert plan["deviation"]["p95_mm"] <= cb.MAX_P95_MM
        # the max gate, or a recorded exception to it that says why and who approved it
        exception = plan.get("gate_exception")
        assert plan["deviation"]["max_mm"] <= (exception["max_deviation_mm"] if exception else cb.MAX_DEVIATION_MM)
        assert not exception or (exception["reason"] and exception["approved"]
                                 and exception["max_deviation_mm"] <= 1.25 * cb.MAX_DEVIATION_MM)
        assert all(g["role"] in cb.ROLE_STYLE for g in plan["groups"])


def _eligible_plan():
    plans = cb.load_library_plans(LIBRARY)
    return plans["assets"]["gen-dining-chair-1"]


def test_placement_script_builds_nested_role_layered_block():
    plan = _eligible_plan()
    script = cb.placement_script(plan, x_mm=1000, y_mm=-250.5, z_mm=0, rotation_degrees=90,
                                 layer='My "quoted" layer', report_path=r"C:\tmp\r.json",
                                 material={"base_color": [150, 110, 70], "metallic": 0, "roughness": .6, "opacity": 1},
                                 material_name="ALMOND::wood-oak", passport={"note": 'say "hi"'})
    assert '"almond_gen-dining-chair-1"' in script
    assert plan["plan_sha256"] in script
    assert "ALMOND-PARTS" in script and "InstanceReferenceGeometry" in script
    assert 'My ""quoted"" layer' in script and 'say \\""hi\\""' in script
    assert "@@" not in script
    assert script.count("new object[] {") == len(plan["groups"])


def test_placement_script_rejects_bad_input():
    plan = _eligible_plan()
    with pytest.raises(ValueError):
        cb.placement_script(plan, x_mm=float("nan"), y_mm=0, z_mm=0, rotation_degrees=0,
                            layer="L", report_path="r.json")
    with pytest.raises(ValueError):
        cb.placement_script({**plan, "eligible": False}, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0,
                            layer="L", report_path="r.json")


def load_server_module():
    os.environ["RHINO_MCP_GENERATED_ASSET_DIR"] = str(LIBRARY)
    os.environ["RHINO_MCP_STATE_DB"] = tempfile.mktemp(suffix=".sqlite3")
    spec = importlib.util.spec_from_file_location("almond_server_clean_block_test",
                                                  REPO / "almond_mcp" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_place_clean_block_refuses_without_touching_rhino():
    server = load_server_module()
    sent = []
    server._send_and_receive = lambda *a, **k: sent.append(a) or "{}"
    sofa = json.loads(server.place_clean_block("gen-weathered-boulder-1"))  # organic: never a clean block
    assert sofa["status"] == "error" and "gen-dining-chair-1" in sofa["eligible_asset_ids"]
    assert "place_generated_asset" in sofa["fallback"]
    assert json.loads(server.place_clean_block("gen-nope"))["status"] == "error"
    assert json.loads(server.place_clean_block("gen-dining-chair-1", x_mm=float("inf")))["status"] == "error"
    assert sent == []


def test_place_clean_block_gets_its_model_from_the_store(monkeypatch):
    """A PyPI install has no model files: they are downloaded, and a failed download is reported."""
    server = load_server_module()

    def offline(asset, root):
        raise server.model_store.ModelUnavailable(f"no network for {asset['asset_id']}")

    monkeypatch.setattr(server.model_store, "ensure_generated_files", offline)
    reply = json.loads(server.place_clean_block("gen-dining-chair-1"))
    assert reply == {"status": "error", "message": "no network for gen-dining-chair-1"}


def test_weld_step_is_in_the_restore_script_only_when_asked():
    server = load_server_module()
    contract = exchange_contract()
    contract["_imported_guids"] = ["00000000-0000-0000-0000-000000000001"]
    welded = server._restore_and_place_script(contract, {}, 0, 0, 0, 0, "L", weld_mesh=True)
    plain = server._restore_and_place_script(contract, {}, 0, 0, 0, 0, "L")
    assert "if (true)" in welded and "w.Weld(RhinoMath.ToRadians(30))" in welded
    assert "if (false)" in plain
    assert "vertices_after" in welded


def exchange_contract():
    from almond_mcp import exchange
    return exchange.load_contract(LIBRARY / "models" / "gen-dining-chair-1.almond.json")


def test_bent_slender_part_splits_at_its_kink():
    upright = box_triangles([0, 0, 225], np.array([30.0, 30.0, 450.0]))
    # second segment leans 12 degrees back from the top of the first
    lean = box_triangles([0, 0, 225], np.array([30.0, 30.0, 450.0]))
    a = math.radians(12)
    rot = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    lean = lean @ rot.T + [0, 0, 450]
    tris = np.concatenate([upright, lean])
    points = np.unique(tris.reshape(-1, 3), axis=0)
    single = cb.fit_box(points)
    bulge = cb.point_triangle_distance(cb.box_surface_samples(single), tris).max()
    assert bulge > cb.MAX_DEVIATION_MM  # one box cannot follow the bend
    pieces = cb.fit_part(points, tris)
    assert len(pieces) == 2
    for box, pts, t in pieces:
        assert cb.box_distance(pts, box).max() < 2.0
        # the joint's end cap has no mesh behind it; it stays well inside the gate
        assert cb.point_triangle_distance(cb.box_surface_samples(box), t).max() < cb.MAX_P95_MM
    # the coarse bars have vertices only at their ends: the halves must still meet at
    # the cut, so every point of the surface lies on or inside some piece (no gap)
    surface = cb.surface_samples(tris)
    gap = np.min(np.stack([cb.primitive_distance(surface, box) for box, _, _ in pieces]), axis=0)
    assert gap.max() < 3.0


def test_clip_triangles_cuts_at_the_plane():
    tris = box_triangles([0, 0, 0], np.array([100.0, 10.0, 10.0]))
    below, above = cb.clip_triangles(tris, np.array([20.0, 0, 0]), np.array([1.0, 0, 0]))
    assert np.isclose(below.reshape(-1, 3)[:, 0].max(), 20) and np.isclose(above.reshape(-1, 3)[:, 0].min(), 20)
    assert np.isclose(below.reshape(-1, 3)[:, 0].min(), -50) and np.isclose(above.reshape(-1, 3)[:, 0].max(), 50)


def test_point_triangle_distance_regions():
    tri = np.array([[[0, 0, 0], [10, 0, 0], [0, 10, 0]]], float)
    pts = np.array([[2, 2, 5], [-3, -4, 0], [20, 0, 0], [5, 5, 0], [0, 5, -1], [6, 6, 0]], float)
    assert np.allclose(cb.point_triangle_distance(pts, tri), [5, 5, 10, 0, 1, math.sqrt(2)])


def cylinder_triangles(center, radius, height, segments=32):
    """Closed faceted cylinder along Z (triangle soup)."""
    angles = np.linspace(0, 2 * math.pi, segments, endpoint=False)
    ring = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), np.zeros(segments)])
    bottom, top = ring - [0, 0, height / 2], ring + [0, 0, height / 2]
    tris = []
    for i in range(segments):
        j = (i + 1) % segments
        tris += [[bottom[i], bottom[j], top[j]], [bottom[i], top[j], top[i]],
                 [[0, 0, -height / 2], bottom[j], bottom[i]], [[0, 0, height / 2], top[i], top[j]]]
    return np.array(tris) + center


def test_round_part_becomes_a_cylinder():
    tris = cylinder_triangles([0, 0, 1500], 225.0, 3000.0)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    (primitive, _, _), = cb.fit_part(points, tris)
    assert primitive["shape"] == "cylinder"
    assert np.allclose(np.abs(primitive["axes"][0]), [0, 0, 1], atol=1e-6)
    assert abs(primitive["size"][0] - 3000) < 1 and abs(primitive["size"][1] - 450) < 3
    assert cb.primitive_distance(points, primitive).max() < 3
    # a square post of the same size stays a box
    box_tris = box_triangles([0, 0, 1500], np.array([450.0, 450.0, 3000.0]))
    (box, _, _), = cb.fit_part(np.unique(box_tris.reshape(-1, 3), axis=0), box_tris)
    assert box.get("shape", "box") == "box"


def test_hollow_carcass_splits_into_boards():
    t = 18.0
    boards = [([-291, 0, 400], [t, 300, 800]), ([291, 0, 400], [t, 300, 800]),
              ([0, 0, 9], [564, 300, t]), ([0, 0, 791], [564, 300, t])]
    # one connected shell: union of the four boards' outer surfaces as a single part
    tris = np.concatenate([box_triangles(c, np.array(s, float)) for c, s in boards])
    points = np.unique(tris.reshape(-1, 3), axis=0)
    single = cb.fit_box(points)
    assert _worst(cb._two_sided(points, tris, single)) > cb.MAX_DEVIATION_MM  # a solid box fills the void
    found = cb.extract_boards(tris, single)
    sizes = sorted(tuple(np.round(sorted(b["size"])).astype(int)) for b in found)
    assert sizes == sorted([(18, 300, 564)] * 2 + [(18, 300, 800)] * 2)


def test_surface_to_mesh_is_exact_below_the_cap_and_clamped_above():
    tri = np.array([[[0, 0, 0], [10, 0, 0], [0, 10, 0]]], float)
    near = cb.surface_to_mesh(np.array([[2, 2, 5.0]]), tri)
    far = cb.surface_to_mesh(np.array([[2, 2, 5000.0]]), tri)
    assert np.isclose(near[0], 5.0) and far[0] == cb.DISTANCE_CAP_MM


def test_placement_script_builds_cylinders():
    plan = {"asset_id": "t", "eligible": True, "strategy": "box", "plan_sha256": "x" * 64,
            "source_sha256": "y" * 64, "deviation": {"p95_mm": 1},
            "groups": [{"role": "POST", "shape": "cylinder", "size_mm": [3000, 450, 450],
                        "members": [{"center": [0, 0, 1500], "x_axis": [0, 0, 1], "y_axis": [1, 0, 0]}]}]}
    script = cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L", report_path="r.json")
    assert '"POST", "cylinder"' in script and "new Cylinder(" in script
    with pytest.raises(ValueError):
        cb.placement_script({**plan, "groups": [{**plan["groups"][0], "shape": "cone"}]}, x_mm=0, y_mm=0,
                            z_mm=0, rotation_degrees=0, layer="L", report_path="r.json")


def test_largest_rectangle():
    mask = np.zeros((6, 8), dtype=bool)
    mask[1:4, 2:7] = True  # 3 x 5
    mask[5, :] = True      # 1 x 8
    assert cb._largest_rectangle(mask) == (15, 1, 3, 2, 6)


def _frame(angle_deg=0.0):
    """A flat rectangular frame of 40 mm bars, 800 x 500, 40 thick; one leg can lean."""
    bars = [([0, 0, 20], [800, 40, 40], 0.0), ([0, 460, 20], [800, 40, 40], 0.0),
            ([-380, 230, 20], [40, 500, 40], 0.0), ([380, 230, 20], [40, 500, 40], angle_deg)]
    tris = []
    for centre, size, yaw in bars:
        tris.append(box_triangles([0, 0, 0], np.array(size, float), yaw_deg=yaw) + centre)
    return np.concatenate(tris)


def test_flat_ring_frame_becomes_bars():
    tris = _frame()
    points = np.unique(tris.reshape(-1, 3), axis=0)
    box = cb.fit_box(points)
    assert _worst(cb._two_sided(points, tris, box)) > cb.MAX_DEVIATION_MM  # one slab fills the hole
    bars = cb.plate_rectangles(tris, box)
    assert 4 <= len(bars) <= 6
    accepted = cb._try_set(points, tris, tris, bars)
    assert accepted is not None and len(accepted) == 4  # pruning leaves one bar per member
    for primitive, _, _ in accepted:
        assert np.isclose(min(primitive["size"]), 40, atol=4)


def test_angled_bar_is_one_oriented_bar_not_a_staircase():
    tris = _frame(angle_deg=6.0)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    bars = cb.plate_rectangles(tris, cb.fit_box(points))
    accepted = cb._try_set(points, tris, tris, bars)
    assert accepted is not None and len(accepted) <= 5


def test_round_tube_frame_is_not_turned_into_square_bars():
    """A U of round tube lies flat too, but has no flat faces: plate bars would misdraw it."""
    left = cylinder_triangles([-380, 0, 400], 18.0, 800.0, segments=16)
    right = cylinder_triangles([380, 0, 400], 18.0, 800.0, segments=16)
    top = cylinder_triangles([0, 0, 0], 18.0, 760.0, segments=16)
    top = top[:, :, [2, 1, 0]] + [0, 0, 800]  # lay along X at the top
    tris = np.concatenate([left, right, top])
    box = cb.fit_box(np.unique(tris.reshape(-1, 3), axis=0))
    assert cb.plate_rectangles(tris, box) == []


def _subd_result_text(offset=0.0, to=(1.0, 2.0), back=(1.5, 2.5)):
    """A Rhino fit result for one cube cage (as subd_fit_script writes it)."""
    verts = np.array([[x, y, z] for x in (-200, 200) for y in (-150, 150) for z in (0, 400)], float) + offset
    faces = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    lines = [f"P part 1 1 8 6 1.0 2.0 1.5 2.5"]
    lines += [f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in verts]
    lines += [" ".join(map(str, f)) for f in faces]
    lines.append(f"D {len(to)} {len(back)}")
    lines += [f"{v:.2f}" for v in list(to) + list(back)]
    return "\n".join(lines) + "\n"


def _split_with_a_table_leg():
    """A split as split_parts returns it: one leg fitted by a box, nothing else."""
    leg = box_triangles([300, 0, 200], np.array([40.0, 40.0, 400.0]))
    points = np.unique(leg.reshape(-1, 3), axis=0)
    box = cb.fit_box(points)
    return {"data": b"glb", "triangles": leg, "vertices": points, "labels": np.arange(2), "fragments": 0,
            "span": np.array([700.0, 300.0, 400.0]), "height": 400.0, "kept_share": 1.0,
            "kept": [(points, leg)], "every": leg,
            "passing": [{"pieces": [box], "tris": leg}],
            "failing": [box_triangles([-100, 0, 200], np.array([400.0, 300.0, 400.0]))]}


def test_subd_result_parses_and_makes_a_mixed_plan():
    parts, to_mesh, from_mesh, failed = cb.parse_subd_result(_subd_result_text())
    assert failed == 0 and len(parts) == 1 and parts[0]["vertices"].shape == (8, 3) and len(parts[0]["faces"]) == 6
    plan, cage = cb.plan_with_subd(_split_with_a_table_leg(), "t-sofa", "seating", parts, to_mesh, from_mesh,
                                   failed, edge_mm=30.0, hard_edges=False)
    assert plan["eligible"] and plan["strategy"] == "mixed"
    assert len(plan["groups"]) == 1 and plan["subd_parts"][0]["quads"] == 6
    assert plan["cage_file"] == "clean_blocks/t-sofa.cage"
    assert cage.count("\nP ") == 1 and len(cage.splitlines()) == 1 + 1 + 8 + 6


def test_subd_plan_fails_the_gates_on_large_deviation():
    parts, to_mesh, from_mesh, failed = cb.parse_subd_result(_subd_result_text(to=(1.0, 40.0)))
    plan, _ = cb.plan_with_subd(_split_with_a_table_leg(), "t", "seating", parts, to_mesh, from_mesh, failed,
                                edge_mm=30.0, hard_edges=False)
    assert not plan["eligible"] and "max deviation" in plan["reason"]
    parts, to_mesh, from_mesh, _ = cb.parse_subd_result(_subd_result_text())
    plan, _ = cb.plan_with_subd(_split_with_a_table_leg(), "t", "seating", parts, to_mesh, from_mesh, 1,
                                edge_mm=30.0, hard_edges=False)
    assert not plan["eligible"] and "could not be remeshed" in plan["reason"]


def test_subd_placement_needs_the_matching_cage(tmp_path):
    parts, to_mesh, from_mesh, failed = cb.parse_subd_result(_subd_result_text())
    plan, cage = cb.plan_with_subd(_split_with_a_table_leg(), "t", "seating", parts, to_mesh, from_mesh, failed,
                                   edge_mm=30.0, hard_edges=True)
    cage_path = tmp_path / "t.cage"
    cage_path.write_bytes(cage.encode("utf-8"))
    script = cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L",
                                 report_path="r.json", cage_path=str(cage_path))
    assert "SubD.CreateFromMesh(mesh, opts)" in script and "InteriorCreases" in script
    assert str(cage_path) in script and "native_polysurface_and_subd_block" in script and "@@" not in script
    assert script.count("new object[] {") == 1  # the box leg still comes from the groups
    with pytest.raises(ValueError):
        cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L", report_path="r.json")
    cage_path.write_bytes(cage.encode("utf-8") + b"# edited\n")
    with pytest.raises(ValueError):
        cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L",
                            report_path="r.json", cage_path=str(cage_path))


def test_subd_plan_is_stale_without_its_cage(tmp_path):
    parts, to_mesh, from_mesh, failed = cb.parse_subd_result(_subd_result_text())
    plan, cage = cb.plan_with_subd(_split_with_a_table_leg(), "t", "seating", parts, to_mesh, from_mesh, failed,
                                   edge_mm=30.0, hard_edges=False)
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "t.glb").write_bytes(b"glb")
    assert cb._plan_is_stale(tmp_path, "t", plan)
    (tmp_path / "clean_blocks").mkdir()
    (tmp_path / "clean_blocks" / "t.cage").write_bytes(cage.encode("utf-8"))
    assert not cb._plan_is_stale(tmp_path, "t", plan)


def test_subd_input_and_fit_script(tmp_path):
    part = box_triangles([0, 0, 0], np.array([10.0, 10.0, 10.0]))
    cb.write_subd_input(tmp_path / "in.txt", [part], np.concatenate([part, part]))
    lines = (tmp_path / "in.txt").read_text().splitlines()
    assert lines[0] == "M 12" and lines[13] == "A 24" and len(lines[1].split()) == 9
    script = cb.subd_fit_script(r"C:\work\in.txt", 30, True, r"C:\work\o.txt")
    assert "@@" not in script and "InterpolateMeshVertices = true" in script and "DetectHardEdges = true" in script
    with pytest.raises(ValueError):
        cb.subd_fit_script("in.txt", float("nan"), False, "o.txt")


def test_subd_input_labels_a_part_that_is_also_the_context(tmp_path):
    tris = box_triangles([0, 0, 0], np.array([10.0, 10.0, 10.0]))
    cb.write_subd_input(tmp_path / "in.txt", [tris], tris)  # --wrap sends the whole asset as its own part
    lines = (tmp_path / "in.txt").read_text().splitlines()
    assert lines[0] == "M 12" and lines[13] == "A 12"


def _lathe(profile, segments=36):
    """Triangles of a surface of revolution about Z; profile = [(radius, z), ...]."""
    angles = np.linspace(0, 2 * math.pi, segments, endpoint=False)
    rings = [np.column_stack([r * np.cos(angles), r * np.sin(angles), np.full(segments, z)]) for r, z in profile]
    tris = []
    for lo, hi in zip(rings[:-1], rings[1:]):
        for i in range(segments):
            j = (i + 1) % segments
            tris += [[lo[i], lo[j], hi[j]], [lo[i], hi[j], hi[i]]]
    return np.array(tris)


def test_turned_part_becomes_a_revolve():
    vase = [(0.1, 0), (120, 0), (150, 100), (90, 250), (110, 400), (0.1, 400)]
    tris = _lathe(vase)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    box = cb.fit_box(points)
    assert _worst(cb._two_sided(points, tris, box)) > cb.MAX_DEVIATION_MM
    revolve = cb.fit_revolve(points, box)
    assert revolve is not None and not revolve["hollow"]
    assert cb._passes(*cb._two_sided(points, tris, revolve))


def test_flat_ring_becomes_a_hollow_revolve():
    ring = [(200, 0), (230, 0), (230, 6), (200, 6), (200, 0)]
    tris = _lathe(ring, segments=72)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    revolve = cb.fit_revolve(points, cb.fit_box(points))
    assert revolve["hollow"] and cb._passes(*cb._two_sided(points, tris, revolve))


def _tube(path, radius, segments=16):
    """Triangles of a round tube along a polyline (sections perpendicular to each segment)."""
    path = np.asarray(path, float)
    tris = []
    for a, b in zip(path[:-1], path[1:]):
        d = (b - a) / np.linalg.norm(b - a)
        u = np.cross(d, [0, 1, 0]); u /= np.linalg.norm(u); v = np.cross(d, u)
        ring = lambda c: [c + radius * (math.cos(t) * u + math.sin(t) * v) for t in np.linspace(0, 2 * math.pi, segments, endpoint=False)]
        lo, hi = ring(a), ring(b)
        for i in range(segments):
            j = (i + 1) % segments
            tris += [[lo[i], lo[j], hi[j]], [lo[i], hi[j], hi[i]]]
    return np.array(tris)


def test_bent_round_tube_becomes_pipes_along_it():
    bend = [(-300 + 80 * (1 - math.cos(t)), 0, 620 + 80 * math.sin(t)) for t in np.linspace(0, math.pi / 2, 16)]
    path = [(-300, 0, 0), *bend, *[(-x, 0, z) for x, _, z in reversed(bend)], (300, 0, 0)]
    tris = _tube(path, 18.0)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    box = cb.fit_box(points)
    assert _worst(cb._two_sided(points, tris, box)) > cb.MAX_DEVIATION_MM  # a slab fills the U
    assert cb.plate_rectangles(tris, box) == []  # round: no flat faces in the plane
    pipes = cb.fit_pipes(tris, box)
    accepted = cb._try_set(points, tris, tris, pipes, minimum=1)
    assert accepted is not None and len(accepted) <= 2
    assert all(abs(p["radius"] - 18.0) < 1.5 for p, _, _ in accepted)
    centre_length = np.linalg.norm(np.diff(np.asarray(path, float), axis=0), axis=1).sum()
    pipe_length = sum(np.linalg.norm(np.diff(p["path"], axis=0), axis=1).sum() for p, _, _ in accepted)
    assert pipe_length > 0.85 * centre_length


def test_placement_script_builds_revolves_and_pipes():
    base = {"asset_id": "t", "eligible": True, "strategy": "box", "plan_sha256": "x" * 64,
            "source_sha256": "y" * 64, "deviation": {"p95_mm": 1}}
    frame = {"center": [0, 0, 200], "x_axis": [0, 0, 1], "y_axis": [1, 0, 0]}
    plan = {**base, "groups": [
        {"role": "BODY", "shape": "revolve", "size_mm": [400, 300, 300], "profile": [[-200, 0], [-200, 150], [200, 90], [200, 0]],
         "members": [frame]},
        {"role": "RAIL", "shape": "pipe", "size_mm": [600, 36, 700], "radius": 18.0,
         "path": [[-300, 0, 0], [-300, 0, 700], [300, 0, 700], [300, 0, 0]],
         "members": [{"center": [0, 0, 350], "x_axis": [1, 0, 0], "y_axis": [0, 1, 0]}]}]}
    script = cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L", report_path="r.json")
    assert '"revolve"' in script and "RevSurface.Create" in script
    assert '"pipe"' in script and "Brep.CreatePipe" in script and "@@" not in script


def test_each_direction_is_gated_on_its_own():
    """Many close samples one way must not hide a failing p95 the other way."""
    close, far = np.zeros(5000), np.full(200, 16.0)
    assert not cb._passes(close, far) and not cb._passes(far, close)
    assert cb._passes(close, np.full(300, 9.0))
    assert cb._passes(np.concatenate([close, far]), np.zeros(1))  # pooled, the miss would hide


def test_a_hole_in_a_top_is_not_missed_by_the_box_samples():
    """1800 x 900 x 30 top with a 150 mm square hole: one solid box is not a stand-in."""
    outer = [([-475, 0, 0], [850, 900, 30]), ([475, 0, 0], [850, 900, 30]),
             ([0, -262.5, 0], [100, 375, 30]), ([0, 262.5, 0], [100, 375, 30])]
    tris = np.concatenate([box_triangles(c, np.array(s, float)) for c, s in outer])
    hole = [t for t in tris if not (np.abs(t[:, 0]).max() < 76 and np.abs(t[:, 1]).max() < 76)]
    box = cb.fit_box(np.unique(tris.reshape(-1, 3), axis=0))
    assert np.allclose(sorted(box["size"]), [30, 900, 1800], atol=1)
    samples = cb.box_surface_samples(box)
    assert len(samples) > 6 * 49  # spaced, not a fixed 7 x 7 per face
    # samples over the hole are far from any face of the mesh
    assert cb.surface_to_mesh(samples, np.array(hole)).max() > cb.MAX_DEVIATION_MM


def test_surface_to_mesh_cells_match_a_full_search():
    rng = np.random.default_rng(3)
    tris = rng.uniform(-800, 800, (400, 3, 3))
    samples = rng.uniform(-900, 900, (500, 3))
    full = np.minimum(cb.point_triangle_distance(samples, tris), cb.DISTANCE_CAP_MM)
    assert np.allclose(cb.surface_to_mesh(samples, tris), full)


def test_coincident_shells_are_drawn_once():
    """Front and back shells of one glass pane, 4.5 mm apart: one box. A tray on a top: kept."""
    pane_a = cb.fit_box(cb.weld(box_triangles([0, -2.3, 500], np.array([960.0, 4.95, 840.0])))[0])
    pane_b = cb.fit_box(cb.weld(box_triangles([1.5, 2.2, 501], np.array([959.0, 4.95, 838.0])))[0])
    top = cb.fit_box(cb.weld(box_triangles([0, 0, 15], np.array([1600.0, 900.0, 30.0])))[0])
    tray = cb.fit_box(cb.weld(box_triangles([0, 0, 33], np.array([400.0, 300.0, 6.0])))[0])
    assert cb.drop_duplicates([pane_a, pane_b]) == [0]
    assert cb.drop_duplicates([top, tray]) == [0, 1]


def test_repeats_are_gated_at_their_placed_size():
    """Legs of 700 and 707.9 mm form one group placed at the mean: the gate sees the 4 mm shift."""
    legs = [box_triangles([x, 0, h / 2], np.array([40.0, 40.0, h])) for x, h in ((0, 700.0), (500, 707.9))]
    boxes = [cb.fit_box(cb.weld(t)[0]) for t in legs]
    groups, order = cb._primitive_groups(boxes, ["LEG", "LEG"])
    assert len(groups) == 1 and order == [0, 1]
    placed = cb.as_placed(groups)
    assert np.isclose(placed[0]["size"][0], 703.95, atol=0.01)
    every = np.concatenate(legs)
    deviation, reasons, _, _ = cb._gate_primitives(legs, every, placed, [0, 1])
    assert not reasons and deviation["max_mm"] > 1.9  # half the 3.95 mm difference at each end


def test_a_curved_outline_is_not_a_staircase_of_sliver_bars():
    """A flat quarter-ring plate (a toilet seat, a bent stool rail) has no bar decomposition."""
    angles = np.linspace(0, math.pi / 2, 24)
    inner, outer = 300.0, 340.0
    pts = lambda r, z: [np.array([r * math.cos(a), r * math.sin(a), z]) for a in angles]
    tris = []
    for z0, z1 in ((0, 0), (23, 23)):
        i, o = pts(inner, z0), pts(outer, z0)
        for k in range(len(angles) - 1):
            tris += [[i[k], o[k], o[k + 1]], [i[k], o[k + 1], i[k + 1]]]
    for r in (inner, outer):
        lo, hi = pts(r, 0), pts(r, 23)
        for k in range(len(angles) - 1):
            tris += [[lo[k], lo[k + 1], hi[k + 1]], [lo[k], hi[k + 1], hi[k]]]
    tris = np.array(tris)
    box = cb.fit_box(np.unique(tris.reshape(-1, 3), axis=0))
    bars = cb.plate_rectangles(tris, box)
    assert all(min(b["size"][:2]) >= min(cb.MIN_BAR_MM, 0.5 * box["size"][2]) - 1e-6 for b in bars)


def test_small_round_leg_is_a_cylinder_not_a_box():
    """A 30 mm round leg passes the absolute gates as a box; the cylinder fits closer and wins."""
    tris = cylinder_triangles([0, 0, 350], 15.0, 700.0)
    points = np.unique(tris.reshape(-1, 3), axis=0)
    box = cb.fit_box(points)
    assert cb._passes(*cb._two_sided(points, tris, box))
    (primitive, _, _), = cb.fit_part(points, tris)
    assert primitive["shape"] == "cylinder"


def test_rounding_never_writes_negative_zero():
    assert json.dumps(cb._r([-0.0001, -0.0, 1e-9])) == "[0.0, 0.0, 0.0]"


def test_plans_go_stale_when_the_fitter_changes(tmp_path, monkeypatch):
    (tmp_path / "models").mkdir()
    glb = tmp_path / "models" / "t.glb"
    glb.write_bytes(b"glb")
    import hashlib
    plan = {"plan_version": cb.PLAN_VERSION, "fitter": cb.fitter_fingerprint(),
            "source_sha256": hashlib.sha256(b"glb").hexdigest()}
    assert not cb._plan_is_stale(tmp_path, "t", plan)
    assert cb._plan_is_stale(tmp_path, "t", {**plan, "fitter": "0" * 16})
    monkeypatch.setattr(cb, "_FINGERPRINT", ["changed"])
    assert cb._plan_is_stale(tmp_path, "t", plan)


def test_placement_script_uses_only_rhino_8_0_api_for_its_build_key():
    """Definition user strings are Rhino 8.9+; the key lives in the document string table."""
    script = cb.placement_script(_eligible_plan(), x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0,
                                 layer="L", report_path="r.json")
    assert "existing.GetUserString" not in script and "def.SetUserString" not in script
    assert "doc.Strings.GetValue" in script and "doc.Strings.SetString" in script
    assert cb.build_key(_eligible_plan()) in script
    assert "InflateVerticesAndPoints =" not in cb.subd_fit_script("i.txt", 30, False, "o.txt", wrap_mm=5)


def test_regularize_squares_up_and_aligns_members():
    """A rail tilted 2 degrees is squared up; two legs 2 mm out of line share one face plane."""
    rail = box_triangles([0, 0, 400], np.array([800.0, 40.0, 20.0]))
    a = math.radians(2)
    rot = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rail = (rail - [0, 0, 400]) @ rot.T + [0, 0, 400]
    legs = [box_triangles([x, y, 200], np.array([40.0, 40.0, 400.0])) for x, y in ((-380, 0), (380, 2.0))]
    parts = [rail] + legs
    prims = [cb.fit_box(cb.weld(t)[0]) for t in parts]
    points = [cb.weld(t)[0] for t in parts]
    out, moved = cb.regularize(prims, points)
    assert moved >= 2
    assert max(abs(float(v)) for v in (out[0]["axes"] @ [0, 0, 1])) == pytest.approx(1.0, abs=1e-9)  # square to world
    y_faces = sorted(round(float(p["center"][1] + s * p["size"][list(np.abs(p["axes"][:, 1]).round()).index(1.0)] / 2), 2)
                     for p in out[1:] for s in (-1, 1))
    assert y_faces[0] == y_faces[1] and y_faces[2] == y_faces[3]  # the two legs now line up


def test_regularize_never_collapses_a_member():
    """Few points near a big box must not shrink it to a sliver: it is only turned."""
    box = cb.fit_box(cb.weld(box_triangles([0, 0, 0], np.array([300.0, 200.0, 30.0])))[0])
    a = math.radians(2)
    box = {**box, "axes": box["axes"] @ np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]]).T}
    few = np.array([[140.0, 90.0, 10.0], [141.0, 92.0, 12.0], [139.0, 91.0, 14.0], [140.0, 93.0, 15.0]])
    out, _ = cb.regularize([box], [few])
    assert np.allclose(sorted(out[0]["size"]), sorted(box["size"]), atol=1e-6)


def test_pipe_paths_never_double_back():
    """A skeleton that doubles back would pipe into a self-intersecting spike in Rhino."""
    tris = _tube([(0, 0, 0), (0, 0, 400), (3, 0, 410), (6, 0, 400), (6, 0, 0)], 18.0)  # nearly folded flat
    points = np.unique(tris.reshape(-1, 3), axis=0)
    for pipe in cb.fit_pipes(tris, cb.fit_box(points)):
        d = np.diff(pipe["path"], axis=0)
        n = np.linalg.norm(d, axis=1)
        turn = np.arccos(np.clip((d[:-1] * d[1:]).sum(1) / (n[:-1] * n[1:]), -1, 1))
        bend = np.minimum(n[:-1], n[1:]) / (2 * np.tan(np.maximum(turn, 1e-9) / 2))
        assert bend.min() >= cb.MIN_PIPE_BEND * pipe["radius"] - 1e-9


def test_placement_script_checks_smoothed_curves_against_the_polyline():
    """Curve.Fit alone wandered 300 mm off a bike-rack rail; the template now verifies smoothing."""
    script = cb.placement_script(_eligible_plan(), x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0,
                                 layer="L", report_path="r.json")
    assert "GetDistancesBetweenCurves" in script and ".Fit(3" not in script
    assert "Explode(true, out parts" in script  # the report measures the parts, not the instance box
