"""Hand-modelled blocks: the builder's geometry, the plans it writes, and the library's copies."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from almond_mcp import clean_blocks as cb, drafting  # noqa: E402
from authored_blocks import chairs, core as c, fixtures, furniture  # noqa: E402

LIBRARY = ROOT / "GeneratedAssetfiles"
PLANS = json.loads((LIBRARY / "clean_blocks.json").read_text(encoding="utf-8"))["assets"]


def volume(t):
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)


def test_fillets_are_true_arcs_and_strips_keep_their_thickness():
    from shapely.geometry import Polygon

    square = Polygon(c.fillet_points(c.rect(100, 60, 10), 0.001))
    assert square.area == pytest.approx(100 * 60 - (4 - np.pi) * 100, abs=0.5)
    outer, inner = c.strip(c.rect(200, 120, 40), 20, closed=True)
    ring = Polygon(c.fillet_points(outer)).area - Polygon(c.fillet_points(inner)).area
    centre = Polygon(c.fillet_points(c.rect(200, 120, 40), 0.01)).length
    assert ring == pytest.approx(20 * centre, rel=0.002)  # Pappus: thickness x centre line


def test_every_shape_is_closed_and_faces_outward():
    b = c.Block("t")
    b.box("TOP", (100, 60, 20), (0, 0, 50))
    b.cylinder("LEG", 80, 30, (0, 0, 0), axis=(1, 2, 3))
    b.revolve("POST", [(0, 0), (0, 20), (50, 10), (50, 0)], (5, 5, 5))
    b.extrude("RAIL", [c.rect(80, 80, 20), c.rect(40, 40, 10)], 15, (0, 0, 0), along="x")
    b.turned("POST", [(0, 0), (0, 30, 5), (40, 30, 5), (40, 0)], (9, 9, 9))
    b.pipe("POST", [(0, 0, 0), (0, 0, 100), (0, 40, 140)], 20)
    b.subd("SEAT", c.soft_box((300, 200, 80), 25, (0, 0, 8), (3, 2, 1)), (0, 0, 200))
    b.mirror_x(0)
    volumes = [volume(b.part_triangles(p, fine=True)) for p in b.parts]
    assert all(v > 0 for v in volumes), volumes
    assert volumes[0] == pytest.approx(120000) and volumes[1] == pytest.approx(np.pi * 225 * 80, rel=0.002)
    half = len(volumes) // 2
    assert volumes[half:] == pytest.approx(volumes[:half], rel=1e-6)


def test_soft_box_reaches_its_full_size_and_a_cage_must_be_closed():
    v, f = c.soft_box((300, 200, 80), 25, divisions=(3, 2, 1))
    limit, _ = c.catmull_clark(v, f, 3)
    assert np.ptp(limit, axis=0) == pytest.approx([300, 200, 80], abs=0.01)
    with pytest.raises(ValueError):
        c.catmull_clark(v, f[:-1], 1)


def test_faces_buried_in_another_part_are_not_measured():
    b = c.Block("t")
    b.box("SEAT", (100, 100, 100), (0, 0, 50))
    b.box("BODY", (40, 40, 40), (0, 0, 50))
    _, owner = c.visible_samples(b)
    assert (owner == 0).any() and not (owner == 1).any()


def test_extrusion_plan_becomes_a_placement_script():
    b = c.Block("gen-t-1", "table")
    b.extrude("TOP", [c.rect(400, 200, 30), c.rect(100, 80)], 20, (0, 0, 10))
    model = LIBRARY / "models" / "gen-desk-1.glb"
    plan = b.plan(model, {"p95_mm": 0}, [], "test")
    script = cb.placement_script(plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L", report_path="r.json")
    assert '"extrude", 400.0, 200.0, 20.0' in script and "new double[] { 2.0, 4.0, -200.0, -100.0, 30.0" in script
    with pytest.raises(ValueError):
        b.extrude("NOT-A-ROLE", c.rect(1, 1), 1, (0, 0, 0))


def test_a_hollow_mesh_is_measured_on_the_faces_a_drawing_shows():
    inner, b = c.Block("t"), c.Block("t")
    inner.box("POST", (60, 60, 160), (0, 0, 100))
    b.box("POST", (100, 100, 200), (0, 0, 100))
    skin = inner.triangles()[:, ::-1]  # the second skin of a hollow mesh
    shell = np.concatenate([b.triangles(), skin])
    assert "max deviation" in " ".join(c.measure(b, np.concatenate([b.triangles(), skin * [0.4, 0.4, 0.5] + [0, 0, 50]]))[1])
    hidden = c.samples(skin)
    assert not c.seen(hidden, shell).any()
    top = np.ptp(shell[:, :, 2], axis=1) + abs(shell[:, :, 2].mean(axis=1) - 200) < 1e-6
    torn = shell[~top]  # the lid is missing: the patch hides the inside again
    assert c.seen(hidden, torn).any() and not c.seen(hidden, c.patched(torn)).any()
    b.hollow_mesh = True
    assert c.measure(b, shell)[0]["max_mm"] < 0.1
    far = shell + [40, 0, 0]  # the exemption is for hidden faces only
    assert c.measure(b, far)[1]


@pytest.mark.parametrize("entry", furniture.CATALOGUE, ids=lambda e: e["build"].__name__)
def test_furniture_in_the_library_is_what_its_script_models(entry):
    block = entry["build"]()
    plan = PLANS[block.asset_id]
    assert plan["eligible"] and plan["authored"] and plan["groups"] == block.groups(), "run python tools/author_blocks.py"
    if block.cage():
        assert (LIBRARY / plan["cage_file"]).read_text(encoding="utf-8") == block.cage()
    p = block.triangles().reshape(-1, 3)
    mesh = drafting.load_triangles(LIBRARY / "models" / f"{block.asset_id}.glb", "mm", "y").reshape(-1, 3)
    assert mesh.min(axis=0) == pytest.approx(p.min(axis=0), abs=0.2) and mesh.max(axis=0) == pytest.approx(p.max(axis=0), abs=0.2)
    assert abs(p.min(axis=0)[2]) < 0.2 and np.abs(p.min(axis=0) + p.max(axis=0))[:2].max() < 0.5  # bottom centre


@pytest.mark.parametrize("build", [chairs.webbed_armchair, chairs.leather_lounge_chair, chairs.cantilever_armchair, chairs.bollard,
                                   chairs.birch_stool, fixtures.square_column, fixtures.kitchen_range])
def test_rebuilds_are_simple_and_pass_the_ordinary_gates(build):
    block = build()
    plan = PLANS[block.asset_id]
    assert plan["eligible"] and "gate_exception" not in plan and plan["groups"] == block.groups()
    assert plan["deviation"]["p95_mm"] <= cb.MAX_P95_MM and plan["deviation"]["max_mm"] <= cb.MAX_DEVIATION_MM
    assert sum(p["quads"] for p in plan.get("subd_parts", [])) < 2500  # the fitted cages had 45,000-53,000


def test_a_library_rebuild_keeps_authored_plans(tmp_path):
    plan = dict(PLANS["gen-bookcase-tall-1"], fitter="an older fitter")
    assert not cb._plan_is_stale(LIBRARY, "gen-bookcase-tall-1", plan)
    assert cb._plan_is_stale(LIBRARY, "gen-bookcase-tall-1", {k: v for k, v in plan.items() if k != "authored"})
    assert cb._plan_is_stale(LIBRARY, "gen-bookcase-tall-1", dict(plan, source_sha256="0" * 64))
