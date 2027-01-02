"""3D-print preparation: slicing, shells, infill, supports, estimates, the files, the Rhino scripts
and the prepare_3d_print tool against a fake bridge (no Rhino)."""
from __future__ import annotations

import importlib.util
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from almond_mcp.manufacture import print_3d as pr  # noqa: E402


def box(x0, y0, z0, x1, y1, z1) -> np.ndarray:
    """Triangles (12, 3, 3) of a closed box, outward normals."""
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], dtype=float)
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v[np.array(f)]


def tube(r_out: float, r_in: float, height: float, sides: int = 48) -> np.ndarray:
    """A closed round tube standing on z = 0: an outer and an inner wall with ring-shaped ends."""
    a = np.linspace(0, 2 * math.pi, sides, endpoint=False)
    tri = []
    for i in range(sides):
        j = (i + 1) % sides
        def p(r, k, z): return (r * math.cos(a[k]), r * math.sin(a[k]), z)
        o0, o1, O0, O1 = p(r_out, i, 0), p(r_out, j, 0), p(r_out, i, height), p(r_out, j, height)
        n0, n1, N0, N1 = p(r_in, i, 0), p(r_in, j, 0), p(r_in, i, height), p(r_in, j, height)
        tri += [(o0, o1, O1), (o0, O1, O0), (n1, n0, N0), (n1, N0, N1),      # walls
                (O0, O1, N1), (O0, N1, N0), (o1, o0, n0), (o1, n0, n1)]      # top and bottom rings
    return np.array(tri, dtype=float)


def job_of(*triangles, **options) -> pr.Job:
    objects = [pr.make_object(t, id=f"{i:08d}-0000-4000-8000-000000000000", name=f"part {i}")
               for i, t in enumerate(triangles)]
    return pr.slice_job(objects, pr.settings(**options))


def lengths(job: pr.Job) -> dict:
    return {row["line_type"]: row["length_m"] for row in pr.summary(job)["line_types"]}


def test_settings_follow_the_stock_profiles_and_refuse_nonsense():
    st = pr.settings()
    assert (st.printer, st.filament, st.layer_height_mm, st.wall_loops) == ("a1", "pla", 0.2, 2)
    assert (st.top_layers, st.bottom_layers) == (5, 3) and st.bed == (256.0, 256.0, 256.0)
    fine = pr.settings(layer_height_mm=0.08, printer="A1 mini", filament="petg", supports="BuildPlate")
    assert (fine.top_layers, fine.bottom_layers) == (13, 7), "1 mm of top shell; 7 bottom layers at 0.08 mm"
    assert fine.bed == (180.0, 180.0, 180.0) and fine.supports == "buildplate" and fine.density == 1.27
    assert pr.settings(layer_height_mm=0.12).bottom_layers == 5 and pr.settings(layer_height_mm=0.16).bottom_layers == 4
    assert pr.settings(nozzle_mm=0.6).width("outer_wall") == pytest.approx(0.63)
    for bad in ({"printer": "Ender"}, {"filament": "wood"}, {"layer_height_mm": 0.5}, {"layer_height_mm": True},
                {"wall_loops": 0}, {"wall_loops": 2.5}, {"infill_percent": 101}, {"infill_pattern": "stars"},
                {"supports": "forest"}, {"support_angle": 90}, {"scale": 0}, {"brim": "maybe"}):
        with pytest.raises(ValueError):
            pr.settings(**bad)


def test_a_mesh_is_welded_and_checked_for_holes():
    closed = pr.make_object(box(0, 0, 0, 10, 20, 30))
    assert len(closed.vertices) == 8 and len(closed.faces) == 12
    assert (closed.open_edges, closed.odd_edges) == (0, 0) and closed.volume == pytest.approx(6000.0)
    lidless = pr.make_object(box(0, 0, 0, 10, 20, 30)[[0, 1] + list(range(4, 12))])
    assert lidless.open_edges == 4


def test_slices_are_the_sections_of_the_solid():
    job = job_of(box(0, 0, 0, 20, 10, 5))
    assert len(job.layers) == 25 and job.layers[0].z == pytest.approx(0.2) and job.layers[-1].z == pytest.approx(5.0)
    assert all(layer.outline.area == pytest.approx(200.0, abs=1e-6) for layer in job.layers)
    assert job.size == pytest.approx((20.0, 10.0, 5.0))
    x0, y0, x1, y1 = job.layers[0].outline.bounds          # centred on the 256 mm bed, lowest point on it
    assert (x0 + x1) / 2 == pytest.approx(128.0) and (y0 + y1) / 2 == pytest.approx(128.0)

    ring = job_of(tube(10, 6, 4))                            # a hole stays a hole
    area = math.pi * (10 ** 2 - 6 ** 2)
    assert all(len(layer.outline.interiors) == 1 for layer in ring.layers)
    assert ring.layers[3].outline.area == pytest.approx(area, rel=0.01)

    two = job_of(box(0, 0, 0, 10, 10, 4), box(5, 5, 0, 15, 15, 4))    # overlapping solids print as one
    assert two.layers[2].outline.area == pytest.approx(175.0, abs=1e-6)

    odd = job_of(box(0, 0, 0, 10, 10, 4)[:, ::-1])           # inside out: still the same sections
    assert odd.layers[2].outline.area == pytest.approx(100.0, abs=1e-6)


def test_walls_shells_and_infill_fill_the_layers():
    job = job_of(box(0, 0, 0, 30, 30, 10))
    assert len(job.layers) == 50
    kinds = [set(layer.paths) for layer in job.layers]
    assert kinds[0] == {pr.OUTER, pr.INNER, pr.BOTTOM}, "the first layer is solid"
    assert all(k == {pr.OUTER, pr.INNER, pr.SOLID} for k in kinds[1:3]), "three bottom layers"
    assert all(k == {pr.OUTER, pr.INNER, pr.SPARSE} for k in kinds[3:45]), "sparse in the middle"
    assert all(k == {pr.OUTER, pr.INNER, pr.SOLID} for k in kinds[45:49]), "five top layers, four of them inside"
    assert kinds[49] == {pr.OUTER, pr.INNER, pr.TOP}
    outer = job.layers[10].paths[pr.OUTER][0]
    assert np.ptp(outer[:, 0]) == pytest.approx(30 - 0.42, abs=1e-6), "the outer wall runs half a line inside"

    # the filament is the paths times their cross-section: a solid print weighs nearly what the solid does
    solid = job_of(box(0, 0, 0, 30, 30, 10), infill_percent=100)
    grams = pr.summary(solid)["filament_use"]["grams"]
    assert 0.9 * 9 * 1.24 < grams <= 9 * 1.24 * 1.03
    light = pr.summary(job)["filament_use"]["grams"]
    assert 0.3 * grams < light < 0.6 * grams

    # density is what the sparse infill is drawn at, whatever the pattern
    def sparse_share(**options):
        j = job_of(box(0, 0, 0, 60, 60, 10), top_layers=0, bottom_layers=0, **options)
        inner = 60 - 2 * (0.42 + 0.45)
        metres = lengths(j)["Sparse infill"]
        return metres * 1000 * 0.45 / (inner * inner * 49)     # 49 layers above the first
    for pattern in pr.infill.UNIFORM:
        # rectilinear joins its lines along the walls: those joins are printed too
        joined = pattern in ("rectilinear", "aligned_rectilinear")
        assert sparse_share(infill_pattern=pattern) == pytest.approx(0.165 if joined else 0.15, rel=0.12), pattern
    assert sparse_share(infill_percent=40) == pytest.approx(0.40, rel=0.08)
    assert "Sparse infill" not in lengths(job_of(box(0, 0, 0, 30, 30, 10), infill_percent=0))


def test_a_lid_over_a_void_is_bridged_and_given_a_top():
    # a box with a cavity: the ceiling of the cavity starts on air, and the floor below the cavity is a top surface
    walls = [box(0, 0, 0, 30, 30, 2), box(0, 0, 2, 30, 3, 8), box(0, 27, 2, 30, 30, 8),
             box(0, 3, 2, 3, 27, 8), box(27, 3, 2, 30, 27, 8), box(0, 0, 8, 30, 30, 10)]
    job = job_of(*walls, supports="off")
    ceiling = next(layer for layer in job.layers if layer.z == pytest.approx(8.2))
    assert pr.BRIDGE in ceiling.paths and pr.BRIDGE not in job.layers[5].paths
    floor = next(layer for layer in job.layers if layer.z == pytest.approx(2.0))
    assert pr.TOP in floor.paths, "the floor of the cavity is seen from above"
    assert any("overhang" in f["fix"] for f in job.flags), "a 24 mm ceiling with supports off is flagged"


def test_supports_stand_under_overhangs_only():
    column, cap = box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24)
    job = job_of(column, cap)
    report = pr.summary(job)
    assert report["filament_use"]["support_grams"] > 0.5 and not job.flags
    under = [layer for layer in job.layers if not layer.support.is_empty]
    assert under[0].index == 0 and under[-1].z == pytest.approx(19.8), "from the bed to one layer under the cap"
    assert under[5].support.area == pytest.approx(2 * 15 * 10, rel=0.25)
    assert under[5].support.intersection(under[5].outline.buffer(0.3)).area == pytest.approx(0, abs=1e-6), "clear of the column"
    assert pr.INTERFACE in under[-1].paths and pr.INTERFACE not in under[0].paths

    off = job_of(column, cap, supports="off")
    assert pr.summary(off)["filament_use"]["support_grams"] == 0
    assert [f for f in off.flags if "overhang" in f["fix"] and "supports on" in f["fix"]]

    # a 45 degree slope needs none at the 30 degree threshold, a flat one does
    steps = [box(i * 0.2, 0, i * 0.2, 10 + i * 0.2, 10, (i + 1) * 0.2) for i in range(50)]
    assert pr.summary(job_of(*steps))["filament_use"]["support_grams"] == 0

    # an overhang above the model itself: build-plate supports cannot reach it, and that is said
    table = [box(0, 0, 0, 40, 40, 2), box(15, 15, 2, 25, 25, 12), box(5, 5, 12, 35, 35, 14)]
    everywhere, bed_only = job_of(*table), job_of(*table, supports="buildplate")
    assert pr.summary(everywhere)["filament_use"]["support_grams"] > 0.3
    assert pr.summary(bed_only)["filament_use"]["support_grams"] == 0
    assert any("cannot reach" in f["fix"] for f in bed_only.flags)

    floating = job_of(box(0, 0, 0, 10, 10, 5), box(30, 0, 8, 40, 10, 12))
    assert [f for f in floating.flags if f["object"] == "part 1" and "nothing under it" in f["fix"]]
    roof = job_of(box(0, 0, 0, 4, 4, 10), box(26, 0, 0, 30, 4, 10), box(-10, -10, 10, 40, 14, 12))
    assert not [f for f in roof.flags if "nothing under it" in f["fix"]], "a wide roof on thin columns rests on them"


def test_tree_supports_branch_from_the_bed_to_the_overhang():
    column, cap = box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24)
    job, normal = job_of(column, cap, supports="tree"), job_of(column, cap)
    grown = job.tree
    assert grown["contact_points"] >= 12 and grown["on_model"] == 0
    assert 1 <= grown["trunks_on_bed"] <= grown["contact_points"] // 4, "the tips join into a few trunks"
    report = pr.summary(job)
    assert report["tree_supports"] == grown and report["settings"]["supports"] == "tree"
    assert any(d.startswith("supports: tree") and "trunk" in d for d in report["decisions"]) and not job.flags
    grams = report["filament_use"]["support_grams"]
    assert 0.2 < grams < pr.summary(normal)["filament_use"]["support_grams"], "lighter than a block of normal support"

    under = [layer for layer in job.layers if not layer.support.is_empty]
    assert under[0].index == 0 and under[-1].z == pytest.approx(19.8), "from the bed to one layer under the cap"
    assert pr.INTERFACE in under[-1].paths and pr.INTERFACE not in under[40].paths
    assert pr.SUPPORT in under[40].paths and pr.SUPPORT in under[0].paths
    for layer in under:
        assert layer.support.intersection(layer.outline.buffer(0.3)).area == pytest.approx(0, abs=1e-6), "clear of the column"
    # nothing hangs in the air: every part of a layer stands on the layer below it
    for lower, upper in zip(under, under[1:]):
        reach = lower.support.buffer(0.3)
        assert all(part.intersects(reach) for part in pr._polys(upper.support)), upper.index
    # a branch leans no more than 40 degrees: a layer never reaches further out than a step beyond the one above
    step = 0.2 * math.tan(math.radians(40)) + 0.05
    for lower, upper in zip(under[8:], under[9:-4]):          # above the foot, below the pads
        assert lower.support.difference(upper.support.buffer(step)).area < 0.02 * lower.support.area, lower.index
    parts = [len(pr._polys(layer.support)) for layer in under]
    assert parts[-6] > parts[40] >= parts[5] >= 1, "many branches under the cap, few trunks at the bed"
    assert under[0].support.area > 1.5 * under[10].support.area, "a trunk widens where it stands on the bed"
    assert pr.summary(job)["line_types"] and "Support" in lengths(job)

    # an overhang above the model: a tree leans out to the bed where it can, and rests on the model where it cannot,
    # one layer clear of it
    table = [box(0, 0, 0, 40, 40, 2), box(15, 15, 2, 25, 25, 12), box(5, 5, 12, 35, 35, 14)]
    over = job_of(*table, supports="tree")
    assert over.tree["trunks_on_bed"] >= 1 and over.tree["on_model"] >= 1
    slab = over.layers[9].outline
    assert over.layers[10].support.intersection(slab).area == pytest.approx(0, abs=1e-6), "the gap above the slab"
    assert over.layers[12].support.intersection(slab).area > 1.0, "the branches that rest on it"
    assert over.layers[3].support.area > 1.0 and over.layers[3].support.intersection(slab.buffer(0.3)).area == pytest.approx(0, abs=1e-6)

    # nothing to hold up: no tree
    steps = [box(i * 0.2, 0, i * 0.2, 10 + i * 0.2, 10, (i + 1) * 0.2) for i in range(50)]
    none = job_of(*steps, supports="tree")
    assert pr.summary(none)["filament_use"]["support_grams"] == 0 and none.tree["contact_points"] == 0

    # contact points: along the edge and on a grid, never closer than 0.6 of the spacing
    points = pr._contact_points(pr.Polygon([(0, 0), (40, 0), (40, 30), (0, 30)]), 4.0)
    gaps = np.hypot(*(points[:, None] - points[None]).transpose(2, 0, 1)) + np.eye(len(points)) * 99
    assert 60 <= len(points) <= 110 and gaps.min() >= 2.4 - 1e-9
    assert gaps.min(axis=0).max() < 6.0, "no point is left far from the others"
    assert len(pr._contact_points(pr.Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]), 4.0)) == 1, "a small patch gets one"


def test_a_tree_is_previewed_as_tubes_along_its_branches(tmp_path):
    job = job_of(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24), supports="tree")
    rings, pairs, tips = job.tubes
    assert len(tips) == job.tree["contact_points"] and "tubes" not in pr.summary(job)["tree_supports"]
    upper, lower = rings[pairs[:, 0]], rings[pairs[:, 1]]
    assert (upper[:, 2] > lower[:, 2]).all(), "every tube runs down"
    assert rings[tips, 2] == pytest.approx(19.8) and rings[:, 2].min() == 0.0, "from under the cap to the bed"
    assert (rings[tips, 3] > 2.0).all() and rings[rings[:, 2] == 0.0, 3].min() > 1.5, "pads on top, feet on the bed"
    # every ring but a tip hangs from one above it
    assert set(pairs[:, 1].tolist()) | set(tips.tolist()) == set(range(len(rings)))
    assert not set(pairs[:, 1].tolist()) & set(tips.tolist())
    vertices, faces = pr.tube_mesh(rings, pairs, tips)
    assert len(faces) == 8 * (len(pairs) + len(tips)) and faces.max() == len(vertices) - 1
    walls = faces[faces[:, 3] >= 0]
    a, b, c = (vertices[walls[:, i]].astype(float) for i in range(3))
    normal = np.cross(b - a, c - a)
    axis = (upper[:, :2] + lower[:, :2]).repeat(8, axis=0) / 2
    out = vertices[walls].astype(float).mean(axis=1)[:, :2] - axis
    assert ((normal[:, :2] * out).sum(axis=1) > 0).all(), "the tubes face outwards"

    placed = pr.write_bake_file(tmp_path / "tree.bin", job)
    assert placed["support_faces"] == len(faces) < 4000, "a few hundred tubes, not a ring of faces per branch per layer"
    block = pr.write_bake_file(tmp_path / "block.bin", job_of(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24)))
    assert 0 < block["support_faces"] < 400, "normal supports stay slabs"


def test_what_a_printer_would_not_make_is_flagged():
    thin = job_of(box(0, 0, 0, 30, 0.3, 10), box(0, 0, 0, 20, 20, 1))
    assert any("thinner than one line" in f["fix"] for f in thin.flags)
    scaled = job_of(box(0, 0, 0, 30, 0.3, 10), scale=100)
    assert any("84 mm in the model" in f["fix"] for f in scaled.flags), "the fix is given at model size"

    big = job_of(box(0, 0, 0, 300, 100, 20), printer="A1mini", scale=50)
    fix = next(f["fix"] for f in big.flags if "build volume" in f["fix"])
    assert "X by 120 mm" in fix and "1:84" in fix

    lidless = pr.make_object(box(0, 0, 0, 20, 20, 10)[[0, 1] + list(range(4, 12))], name="open box")
    job = pr.slice_job([lidless], pr.settings())
    assert [f for f in job.flags if f["object"] == "open box" and "not closed" in f["fix"]]
    assert job.layers[5].outline.area == pytest.approx(400.0, abs=1e-6), "its walls still close every slice"

    with pytest.raises(ValueError, match="scale=100"):
        job_of(box(0, 0, 0, 5000, 5000, 3000))
    with pytest.raises(ValueError):
        pr.slice_job([], pr.settings())


def test_time_follows_speed_acceleration_and_the_flow_limit():
    # one straight line: accelerate, cruise, brake
    seconds, length = pr.paths_time([np.array([[0.0, 0.0], [100.0, 0.0]])], 200.0, 5000.0)
    ramp = (200 - pr.CORNER_SPEED) / 5000
    travelled = 2 * (200 ** 2 - pr.CORNER_SPEED ** 2) / (2 * 5000)
    assert length == pytest.approx(100.0) and seconds == pytest.approx(2 * ramp + (100 - travelled) / 200)
    short, _ = pr.paths_time([np.array([[0.0, 0.0], [1.0, 0.0]])], 200.0, 5000.0)
    assert 1 / 200 < short < 1 / pr.CORNER_SPEED, "a short move never reaches its speed"
    square = np.array([[0.0, 0], [50, 0], [50, 50], [0, 50], [0, 0]])
    straight = np.array([[0.0, 0], [200, 0]])
    assert pr.paths_time([square], 200.0, 5000.0)[0] > pr.paths_time([straight], 200.0, 5000.0)[0], "corners cost time"

    st = pr.settings()
    speed, _accel, width, section = pr._speed(st, pr.SPARSE, False, 0.2)
    assert section == pytest.approx(0.2 * (0.45 - 0.2) + math.pi * 0.01) and speed == pytest.approx(21.0 / section)
    assert speed < 270, "PLA's 21 mm3/s holds the sparse infill below its 270 mm/s"
    assert pr._speed(st, pr.OUTER, True, 0.2)[0] == 50.0, "the first layer is slow"

    cube = pr.summary(job_of(box(0, 0, 0, 20, 20, 20)))
    assert cube["time"]["prepare_s"] == 390 and cube["time"]["total_s"] == cube["time"]["printing_s"] + 390
    assert 300 < cube["time"]["printing_s"] < 1500 and 2.5 < cube["filament_use"]["grams"] < 5.0
    assert cube["time"]["cooling_s"] > 0, "small layers are slowed to the minimum layer time"
    fine = pr.summary(job_of(box(0, 0, 0, 20, 20, 20), layer_height_mm=0.1))
    assert fine["time"]["printing_s"] > 1.5 * cube["time"]["printing_s"]
    priced = pr.summary(job_of(box(0, 0, 0, 20, 20, 20), cost_per_kg=20))
    assert priced["filament_use"]["cost"] == pytest.approx(priced["filament_use"]["grams"] * 0.02, abs=0.01)
    assert pr.duration(59) == "1m" and pr.duration(3725) == "1h 02m"


def test_files_are_a_binary_stl_and_a_core_3mf(tmp_path):
    job = job_of(box(0, 0, 0, 20, 10, 5), tube(8, 5, 6))
    stl, model, report = (Path(p) for p in pr.write_files(job, tmp_path / "out", timeline=False))
    raw = stl.read_bytes()
    count = struct.unpack_from("<I", raw, 80)[0]
    assert count == 12 + 48 * 8 and len(raw) == 84 + 50 * count
    first = np.frombuffer(raw, dtype="<f4", count=12, offset=84)
    assert np.linalg.norm(first[:3]) == pytest.approx(1.0, abs=1e-5) and first[5] >= 0, "a unit normal; on the bed"
    with zipfile.ZipFile(model) as package:
        assert set(package.namelist()) == {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"}
        xml = package.read("3D/3dmodel.model").decode("utf-8")
    assert 'unit="millimeter"' in xml and xml.count("<object ") == 2 and xml.count("<item ") == 2
    assert xml.count("<triangle ") == count and 'name="part 1"' in xml
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["layers"] == len(job.layers) and data["objects"][0]["closed"] is True


def test_preview_file_holds_the_paths_and_the_stepped_body(tmp_path):
    job = job_of(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24))
    placed = pr.write_bake_file(tmp_path / "bake.bin", job)
    raw = (tmp_path / "bake.bin").read_bytes()
    assert raw[:4] == b"ALMP" and struct.unpack_from("<i", raw, 4)[0] == placed["polylines"] > 100
    at, seen = 8, set()
    for _ in range(placed["polylines"]):
        feature, layer, z, n = struct.unpack_from("<iifi", raw, at)
        assert 0 <= feature < len(pr.FEATURES) and 0 <= layer < len(job.layers) and n >= 2
        seen.add(feature)
        at += 16 + 8 * n
    assert {pr.OUTER, pr.SUPPORT, pr.INTERFACE, pr.BRIDGE} <= seen
    lines = struct.unpack_from("<i", raw, at)[0]
    assert lines == placed["layer_lines"] == len(job.layers) and placed["layer_lines_every"] == 1, "one outline a layer"
    at += 4
    for _ in range(lines):
        layer, z, n = struct.unpack_from("<ifi", raw, at)
        ring = np.frombuffer(raw, dtype="<f4", count=2 * n, offset=at + 12).reshape(-1, 2)
        assert z == pytest.approx(job.layers[layer].z) and (ring[0] == ring[-1]).all(), "closed, at the top of its layer"
        at += 12 + 8 * n
    meshes = struct.unpack_from("<i", raw, at)[0]
    assert meshes == 2 and placed["body_faces"] > 0 and placed["support_faces"] > 0
    kind, vertices, faces = struct.unpack_from("<iii", raw, at + 4)
    assert kind == 0 and faces == placed["body_faces"]
    assert len(raw) > at + 16 + 12 * vertices + 16 * faces
    corners = np.frombuffer(raw, dtype="<i4", count=4 * faces, offset=at + 16 + 12 * vertices).reshape(-1, 4)
    assert corners.max() < vertices and (corners[:, :3] >= 0).all() and (corners[:, 3] >= 0).any() and (corners[:, 3] == -1).any()
    # a column and a cap are two vertical stretches: two slabs, not one per layer
    assert faces < 60, "layers with the same outline are one slab"
    assert placed["skin_layers_every"] == 1 and placed["path_layers_every"] == 1

    # the body is the slices stacked: its volume is theirs, its faces point outward
    v, f = pr.stepped_mesh([layer.outline for layer in job.layers], [layer.z - layer.height for layer in job.layers],
                           [layer.z for layer in job.layers])
    a, b, c = (v[f[:, i]].astype(float) for i in range(3))
    volume = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6
    assert volume == pytest.approx(10 * 10 * 20 + 40 * 10 * 4, rel=1e-3)

    merged = pr.stepped_mesh([layer.outline for layer in job.layers], [layer.z - layer.height for layer in job.layers],
                             [layer.z for layer in job.layers], merge=True)
    a, b, c = (merged[0][merged[1][:, i]].astype(float) for i in range(3))
    assert np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6 == pytest.approx(volume, rel=1e-6)
    assert len(merged[1]) < len(f) / 20

    assert pr.write_bake_file(tmp_path / "none.bin", job, "none")["polylines"] == 0


def test_a_heavy_preview_keeps_the_skin_and_thins_the_lines_inside(tmp_path, monkeypatch):
    job = job_of(box(0, 0, 0, 30, 30, 10))
    everything = pr.write_bake_file(tmp_path / "all.bin", job, "all")
    monkeypatch.setattr(pr, "PREVIEW_CURVES", 400)
    thinned = pr.write_bake_file(tmp_path / "auto.bin", job)
    assert thinned["skin_layers_every"] == 1 and thinned["path_layers_every"] > 1
    assert thinned["polylines"] <= 450 < everything["polylines"]
    raw = (tmp_path / "auto.bin").read_bytes()
    at, outer = 8, set()
    for _ in range(thinned["polylines"]):
        feature, layer, z, n = struct.unpack_from("<iifi", raw, at)
        if feature == pr.OUTER:
            outer.add(layer)
        else:
            assert feature in pr.SKIN or layer % thinned["path_layers_every"] == 0
        at += 16 + 8 * n
    assert outer == set(range(len(job.layers))), "the outer wall of every layer: the layer lines"
    assert pr.write_bake_file(tmp_path / "all2.bin", job, "all")["polylines"] == everything["polylines"]


def test_scripts_are_filled_in_and_refuse_bad_input(tmp_path):
    job = job_of(box(0, 0, 0, 10, 10, 2))
    extract = pr.extract_script(r"C:\t\m.json", r"C:\t\m.bin", ["0" * 8 + "-0000-4000-8000-" + "0" * 12], scale=50)
    assert "@@" not in extract and "double scale = 50.0;" in extract and r'@"C:\t\m.bin"' in extract
    bake = pr.bake_script(r"C:\t\b.bin", r"C:\t\r.json", "run-1", job, (1.0, 2.0, 3.0), 50.0, ['say "hi"'])
    assert "@@" not in bake and '"Outer wall", "Inner wall"' in bake and '@"say ""hi"""' in bake
    assert bake.count("if (true)") == 2 and "new int[] { 255, 125, 56 }" in bake
    # beside the model, then further right until clear of other objects (not of the model's own furniture)
    assert "ClearOf(doc, BoundingBox.Empty, foot, 1, 0.0 * u)" in bake and '@"3D print preview"' not in bake
    placed = pr.bake_script("a", "b", "run-1", job, (0, 0, 0), 50.0, ["3D print preview"],
                            model_mm=[0, 0, 0, 5000, 4000, 2900], gap_mm=900)
    assert "new BoundingBox(new Point3d(0.0 * u" in placed and "900.0 * u" in placed and "@@" not in placed
    with pytest.raises(ValueError):
        pr.extract_script("a", "b", ["not-a-guid"])
    with pytest.raises(ValueError):
        pr.bake_script("a", "b", 'bad"id', job, (0, 0, 0), 1.0, [])


def export_of(*triangles) -> tuple:
    """What extract_script writes for these solids: the JSON and the binary triangles."""
    rows = [{"id": f"{i:08d}-0000-4000-8000-000000000000", "name": f"part {i}", "layer": "Default", "kind": "brep",
             "triangles": len(t)} for i, t in enumerate(triangles)]
    blob = b"ALMM" + struct.pack("<i", len(triangles)) + b"".join(
        struct.pack("<i", len(t)) + np.asarray(t, dtype="<f4").tobytes() for t in triangles)
    meta = {"unit_mm": 1, "document_units": "Millimeters", "bbox_mm": [0, 0, 0, 40, 10, 24], "objects": rows,
            "skipped": [{"id": "9" * 8 + "-0000-4000-8000-" + "0" * 12, "name": "axis", "kind": "curve",
                         "why": "not a surface, solid, SubD or mesh"}]}
    return meta, blob


class FakeRhino:
    """Stands in for Rhino: writes what the export script would, counts what the bake is handed."""
    def __init__(self, *triangles):
        self.export, self.scripts, self.polylines = export_of(*triangles), [], None

    def run(self, script: str) -> dict:
        self.scripts.append(script)
        out = re.search(r'File\.WriteAllText\(@"([^"]+)"', script).group(1)
        if "Almond 3D print, step 1" in script:
            Path(out).write_text(json.dumps(self.export[0]), encoding="utf-8")
            Path(re.search(r'FileStream\(@"([^"]+)"', script).group(1)).write_bytes(self.export[1])
        else:
            raw = Path(re.search(r'File\.OpenRead\(@"([^"]+)"', script).group(1)).read_bytes()
            self.polylines = struct.unpack_from("<i", raw, 4)[0]
            Path(out).write_text(json.dumps({"curves": self.polylines, "meshes": 2, "replaced": 0,
                                             "preview_bbox": None}), encoding="utf-8")
        return {"status": "success"}

    def __call__(self, payload, timeout=60.0):      # as the bridge
        return json.dumps(self.run(json.loads(payload)["script"]))


def load_server_module():
    os.environ["RHINO_MCP_STATE_DB"] = tempfile.mktemp(suffix=".sqlite3")
    spec = importlib.util.spec_from_file_location("almond_server_print_3d_test", REPO / "almond_mcp" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prepare_3d_print_meshes_slices_writes_and_bakes(tmp_path):
    server = load_server_module()
    rhino = FakeRhino(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24))
    server._send_and_receive = rhino
    reply = json.loads(server.prepare_3d_print(output_dir=str(tmp_path), cost_per_kg=20))
    assert reply["status"] == "success", reply
    assert reply["layers"] == 120 and reply["printer"] == "Bambu Lab A1" and reply["filament"] == "PLA"
    assert reply["time"]["total_s"] > 390 and reply["filament_use"]["support_grams"] > 0 and reply["filament_use"]["cost"] > 0
    assert {row["line_type"] for row in reply["line_types"]} >= {"Outer wall", "Sparse infill", "Support", "Bridge"}
    assert reply["rhino"]["path_curves"] == rhino.polylines > 100 and reply["rhino"]["meshes"] == 2
    assert [f["object"] for f in reply["flags"]] == ["axis"] and "left out" in reply["flags"][0]["fix"]
    assert len(rhino.scripts) == 2 and "estimates" in reply["next_step"]
    assert sorted(Path(f).name for f in reply["files"]) == ["almond_print.3mf", "almond_print.stl", "print_report.json",
                                                            "print_timeline.bin"]
    assert reply["timeline"]["file"] == "print_timeline.bin" and reply["timeline"]["points"] > 1000 and "gcode" not in reply
    assert all(Path(f).exists() for f in reply["files"])
    assert not list(Path(tempfile.gettempdir()).glob("almond_print_*.bin")), "the hand-over files are removed"

    files_only = json.loads(server.prepare_3d_print(output_dir=str(tmp_path), add_to_rhino=False))
    assert files_only["status"] == "success" and "rhino" not in files_only and len(rhino.scripts) == 3
    bad = json.loads(server.prepare_3d_print(layer_height_mm=2))
    assert bad["status"] == "error" and "layer_height_mm" in bad["message"] and len(rhino.scripts) == 3

    def refused(_payload, timeout=60.0):
        raise ConnectionRefusedError()
    server._send_and_receive = refused
    assert "unavailable" in json.loads(server.prepare_3d_print())["message"]


def test_default_folder_is_in_the_almond_data_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(pr.paths, "user_data_dir", lambda: tmp_path)
    rhino = FakeRhino(box(0, 0, 0, 10, 10, 2))
    reply = pr.run(lambda script, what: rhino.run(script))
    assert reply["status"] == "success" and Path(reply["folder"]).parent == tmp_path / "print"


def test_the_rhino_command_gets_scripts_to_run_and_then_the_reply(tmp_path):
    """`almond-mcp print`: one request line in; each script handed back is answered; then the reply."""
    rhino = FakeRhino(box(0, 0, 0, 10, 10, 4))

    class Command(io.StringIO):
        """stdin of the engine: the request, then one answer per script the engine asks for."""
        def __init__(self, request, out):
            super().__init__(json.dumps(request) + "\n")
            self.out, self.answered = out, 0

        def readline(self):
            line = super().readline()
            if line:
                return line
            asked = [json.loads(row) for row in self.out.getvalue().splitlines()]
            runs = [row for row in asked if row["step"] == "run"]
            if self.answered >= len(runs):
                return ""
            self.answered += 1
            return json.dumps(rhino.run(runs[self.answered - 1]["script"])) + "\n"

    out = io.StringIO()
    code = pr.main(Command({"output_dir": str(tmp_path), "infill_pattern": "Gyroid", "printer": "X1C"}, out), out)
    rows = [json.loads(row) for row in out.getvalue().splitlines()]
    assert code == 0 and [r["step"] for r in rows] == ["run", "run", "done"]
    assert [r["what"] for r in rows[:2]] == ["Meshing the objects", "Adding the preview"]
    assert all(r["protocol"] == pr.PROTOCOL for r in rows)
    assert rows[-1]["status"] == "success" and rows[-1]["printer"] == "Bambu Lab X1 Carbon"

    out = io.StringIO()
    assert pr.main(io.StringIO(json.dumps({"ping": True}) + "\n"), out) == 0
    assert json.loads(out.getvalue())["status"] == "ok"
    out = io.StringIO()
    assert pr.main(io.StringIO(json.dumps({"scale": 0}) + "\n"), out) == 1
    assert "scale" in json.loads(out.getvalue())["message"]


HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_command_engine_process_boundary(tmp_path):
    """The bridge's ManufactureEngine (as AlmondPrint3D uses it) against a real `almond-mcp print` process."""
    import subprocess
    meta, blob = export_of(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24))
    (tmp_path / "meshes.json").write_text(json.dumps(meta), encoding="utf-8")
    (tmp_path / "meshes.bin").write_bytes(blob)

    def host(request, with_meshes=True, command=None):
        (tmp_path / "request.json").write_text(json.dumps(request), encoding="utf-8")
        args = [HOST, "--print", str(tmp_path / "request.json")]
        if with_meshes:
            args += [str(tmp_path / "meshes.json"), str(tmp_path / "meshes.bin")]
        env = dict(os.environ, ALMOND_SOLVER_COMMAND=command or f'"{sys.executable}" -m almond_mcp')
        run_ = subprocess.run(args, capture_output=True, timeout=180, env=env, cwd=REPO)
        return json.loads(run_.stdout.decode("utf-8"))

    out = host({"output_dir": str(tmp_path / "Druck · 印"), "filament": "PETG"})
    assert out["status"] == "success" and out["step"] == "done", out
    assert out["ran"] == ["Meshing the objects", "Adding the preview"] and out["engine"].endswith("almond_mcp print")
    assert out["layers"] == 120 and out["filament"] == "PETG" and out["rhino"]["path_curves"] > 100
    assert Path(out["folder"]).name == "Druck · 印" and all(Path(f).exists() for f in out["files"])

    nothing = host({}, with_meshes=False)                  # the script fails in Rhino: its message comes back
    assert nothing["status"] == "error" and "sélection vide" in nothing["message"] and len(nothing["ran"]) == 1
    bad = host({"wall_loops": 0})
    assert bad["status"] == "error" and "wall_loops" in bad["message"] and bad["ran"] == []
    missing = host({}, command='"C:/nowhere/python.exe" -m almond_mcp')
    assert missing["status"] == "error" and "Could not start the 3D-print engine" in missing["message"]


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_the_scripts_compile_against_the_rhinocommon_the_bridge_pins(tmp_path):
    """almondbridge supports every Rhino 8 service release, so the scripts may only use RhinoCommon 8.0 API."""
    import shutil
    import subprocess
    csproj = (REPO / "RhinoAlmondBridge" / "RhinoAlmondBridge.csproj").read_text(encoding="utf-8")
    version = re.search(r'PackageReference Include="RhinoCommon" Version="([^"]+)"', csproj).group(1)
    job = job_of(box(0, 0, 0, 10, 10, 2))
    scripts = [pr.extract_script(r"C:\tmp\m.json", r"C:\tmp\m.bin", ["0" * 8 + "-0000-4000-8000-" + "0" * 12], scale=100),
               pr.bake_script(r"C:\tmp\in.bin", r"C:\tmp\r.json", "run-1", job, (1.0, 2.0, 3.0), 100.0,
                              ["A1  |  PLA", 'say "hi"'], replace=True, model_mm=[0, 0, 0, 10, 10, 2], gap_mm=5)]
    for i, source in enumerate(scripts):   # each declares `public class Script`: give each its own namespace
        head, sep, body = source.partition("public class Script")
        assert sep
        (tmp_path / f"s{i}.cs").write_text(f"{head}namespace Check{i} {{\n{sep}{body}\n}}\n", encoding="utf-8")
    (tmp_path / "Check.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net48</TargetFramework><LangVersion>latest</LangVersion><OutputType>Library</OutputType></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="RhinoCommon" Version="{version}" ExcludeAssets="runtime" />
    <Reference Include="System.Drawing" />
  </ItemGroup>
</Project>
""", encoding="utf-8")
    build = subprocess.run([shutil.which("dotnet") or "dotnet", "build", str(tmp_path / "Check.csproj"), "-nologo",
                            "-v", "q", "-clp:NoSummary;ErrorsOnly"], capture_output=True, text=True, timeout=600)
    assert build.returncode == 0, build.stdout + build.stderr
