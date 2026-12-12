"""Laser-cut preparation: boards from solids, joints, laminating, unrolled curved walls, nesting,
the sheet files, the Rhino scripts and the prepare_laser_cut tool against a fake bridge (no Rhino)."""
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from almond_mcp.manufacture import laser_cut as lc  # noqa: E402

Z = np.array(((1.0, 0, 0), (0, 1.0, 0), (0, 0, 1.0)))            # plan: extrude up
XZ = np.array(((1.0, 0, 0), (0, 0, 1.0), (0, -1.0, 0)))          # elevation facing -y: extrude along -y
YZ = np.array(((0, 1.0, 0), (0, 0, 1.0), (1.0, 0, 0)))           # elevation facing +x: extrude along +x
_ids = iter(range(1, 10_000))


def _area(ring):
    xy = np.asarray(ring, dtype=float)
    return 0.5 * float(np.dot(xy[:, 0], np.roll(xy[:, 1], -1)) - np.dot(xy[:, 1], np.roll(xy[:, 0], -1)))


def prism(outline, w0, w1, frame=Z, holes=(), name="", layer="Default", kind="Brep", closed=True):
    """A solid as Rhino would export it: ``outline`` (and ``holes``) drawn in ``frame``'s plane,
    extruded from w0 to w1 along the frame's normal."""
    u, v, n = frame
    rings = [np.asarray(outline, dtype=float)] + [np.asarray(h, dtype=float) for h in holes]
    rings = [r if (_area(r) > 0) == (k == 0) else r[::-1] for k, r in enumerate(rings)]

    def lift(ring, w):
        return [(x * u + y * v + w * n).tolist() for x, y in ring]

    def flat(points):
        return [c for p in points for c in p]

    faces = [{"planar": True, "n": n.tolist(), "loops": [flat(lift(r, w1)) for r in rings]},
             {"planar": True, "n": (-n).tolist(), "loops": [flat(lift(r, w0)) for r in rings]}]
    for ring in rings:   # outline anticlockwise, holes clockwise: material is on the left
        for p, q in zip(ring, np.roll(ring, -1, axis=0)):
            out = (q - p)[1] * u - (q - p)[0] * v
            faces.append({"planar": True, "n": (out / np.linalg.norm(out)).tolist(),
                          "loops": [flat(lift([p, q], w0) + lift([q, p], w1))]})
    area = abs(_area(rings[0])) - sum(abs(_area(r)) for r in rings[1:])
    return {"id": f"00000000-0000-4000-8000-{next(_ids):012d}", "name": name, "layer": layer, "kind": kind,
            "closed": closed, "volume_mm3": area * (w1 - w0), "faces": faces}


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def box(x0, y0, z0, x1, y1, z1, **kw):
    return prism(rect(x0, y0, x1, y1), z0, z1, **kw)


def arc_wall(radius, thickness, degrees, height, name="curved"):
    """A wall curved in plan (centre line ``radius``), as two ruled faces and four flat ones."""
    angles = np.radians(np.linspace(0, degrees, 121))
    faces = []
    for r, sign in ((radius + thickness / 2, 1.0), (radius - thickness / 2, -1.0)):
        ring = [(r * math.cos(a), r * math.sin(a), 0.0) for a in angles] \
            + [(r * math.cos(a), r * math.sin(a), height) for a in angles[::-1]]
        grid = np.radians(np.linspace(0, degrees, 9)[1:-1])
        faces.append({
            "planar": False,
            "normals": [c for a in grid for _ in range(7) for c in (sign * math.cos(a), sign * math.sin(a), 0.0)],
            "iso_u": [c for a in angles for c in (r * math.cos(a), r * math.sin(a), height / 2)],
            "iso_v": [c for z in np.linspace(0, height, 21) for c in (r * math.cos(angles[60]), r * math.sin(angles[60]), z)],
            "loops": [[c for p in ring for c in p]]})
    r0, r1 = radius - thickness / 2, radius + thickness / 2
    plan = [(r1 * math.cos(a), r1 * math.sin(a)) for a in angles] + [(r0 * math.cos(a), r0 * math.sin(a)) for a in angles[::-1]]
    for z, nz in ((height, 1.0), (0.0, -1.0)):
        faces.append({"planar": True, "n": [0, 0, nz], "loops": [[c for x, y in plan for c in (x, y, z)]]})
    for a, sign in ((angles[0], -1.0), (angles[-1], 1.0)):
        c, s = math.cos(a), math.sin(a)
        quad = [(r0 * c, r0 * s, 0), (r1 * c, r1 * s, 0), (r1 * c, r1 * s, height), (r0 * c, r0 * s, height)]
        faces.append({"planar": True, "n": [-sign * s, sign * c, 0], "loops": [[v for p in quad for v in p]]})
    volume = math.radians(degrees) * radius * thickness * height
    return {"id": f"00000000-0000-4000-8000-{next(_ids):012d}", "name": name, "layer": "Default", "kind": "Brep",
            "closed": True, "volume_mm3": volume, "faces": faces}


def run(*objects, **kw):
    opts = lc.options(**kw)
    return lc.prepare({"objects": list(objects), "bbox_mm": [0, 0, 0, 100, 100, 50]}, opts)


def sizes(job):
    return {p.label: tuple(sorted(round(v, 2) for v in p.size)) for p in job.parts}


# --- boards from solids ----------------------------------------------------------------------

def test_a_box_is_one_board_cut_from_its_large_faces():
    job = run(box(0, 0, 0, 80, 50, 3))
    assert sizes(job) == {"S1": (50.0, 80.0)}
    assert job.parts[0].quantity == 1 and not job.flags()
    assert job.parts[0].label_strokes, "every part carries its label as strokes"


def test_a_board_works_in_any_orientation():
    upright = run(prism(rect(0, 0, 80, 30), 0, 3, frame=XZ))
    assert sizes(upright) == {"W1": (30.0, 80.0)}
    tilt = math.radians(30)
    frame = np.array(((1.0, 0, 0), (0, math.cos(tilt), math.sin(tilt)), (0, -math.sin(tilt), math.cos(tilt))))
    roof = run(prism(rect(0, 0, 80, 40), 5, 8, frame=frame))
    assert sizes(roof) == {"R1": (40.0, 80.0)}


def test_a_thick_board_is_laminated_and_a_block_is_flagged():
    job = run(box(0, 0, 0, 80, 50, 6))
    assert job.parts[0].quantity == 2 and job.parts[0].board.thickness == 6.0
    assert any("laminated from 2 layers" in line for line in job.decisions())
    assert sum(len(s.placed) for s in job.sheets) == 2, "both layers are nested"
    block = run(box(0, 0, 0, 40, 40, 40))
    assert not block.parts
    assert "solid block" in block.flags()[0]["fix"] and "max_layers" in block.flags()[0]["fix"]
    stacked = run(box(0, 0, 0, 40, 40, 12), max_layers=4)
    assert stacked.parts[0].quantity == 4 and stacked.parts[0].label == "S1", "stacked flat, not on edge"


def test_a_square_post_is_one_strip_not_two():
    job = run(box(0, 0, 0, 3, 3, 40))
    assert len(job.parts) == 1 and sizes(job)[job.parts[0].label] == (3.0, 40.0)


def test_openings_come_through_as_holes():
    wall = prism(rect(0, 0, 80, 30), 0, 3, frame=XZ, holes=[rect(20, 10, 35, 22), rect(50, 0.0001, 60, 20)])
    job = run(wall)
    assert len(job.parts) == 1 and len(job.parts[0].shape.interiors) == 2
    assert job.parts[0].shape.area == pytest.approx(80 * 30 - 15 * 12 - 10 * 20, abs=0.5)


def test_what_is_not_a_closed_solid_is_flagged_with_the_fix():
    mesh = {"id": "m", "name": "terrain", "layer": "Site", "kind": "Mesh", "closed": False, "faces": []}
    open_box = box(0, 0, 0, 50, 50, 3, closed=False, name="lid")
    job = run(mesh, open_box, box(100, 0, 0, 150, 50, 3))
    fixes = {f["object"]: f["fix"] for f in job.flags()}
    assert "Mesh" in fixes["terrain"] and "closed" in fixes["lid"]
    assert len(job.parts) == 1


def test_scale_takes_a_full_size_model_down_and_hints_when_it_is_missing():
    wall = prism(rect(0, 0, 8000, 3000), 0, 300, frame=XZ)
    job = run(wall, scale=100)
    assert sizes(job) == {"W1": (30.0, 80.0)}
    missing = run(wall)
    assert not missing.parts and "scale=100" in missing.scale_hint()


# --- joints ----------------------------------------------------------------------------------

def test_joined_walls_in_one_polysurface_become_boards_that_butt():
    ell = prism([(0, 0), (60, 0), (60, 3), (3, 3), (3, 40), (0, 40)], 0, 30)
    job = run(ell)
    assert sorted(sizes(job).values()) == [(30.0, 37.0), (30.0, 60.0)], "the longer wall runs through"
    assert len(job.joints) == 1 and not job.flags()


def test_a_room_in_one_polysurface_is_four_walls():
    room = prism(rect(0, 0, 80, 50), 0, 30, holes=[rect(3, 3, 77, 47)])
    job = run(room)
    assert sorted(sizes(job).values()) == [(30.0, 44.0), (30.0, 44.0), (30.0, 80.0), (30.0, 80.0)]


def test_a_tee_in_one_polysurface_keeps_the_bar_whole():
    tee = prism([(0, 0), (80, 0), (80, 3), (41.5, 3), (41.5, 40), (38.5, 40), (38.5, 3), (0, 3)], 0, 30)
    job = run(tee)
    assert sorted(sizes(job).values()) == [(30.0, 37.0), (30.0, 80.0)]


def test_a_butt_joint_follows_the_real_sheet_thickness():
    # modelled 4 mm thick, cut from 3 mm: the wall that stops is extended to reach the thinner one
    through = prism(rect(0, 0, 60, 30), -4, 0, frame=XZ, name="through")     # y 0..4
    stops = prism(rect(4, 0, 44, 30), 0, 4, frame=YZ, name="stops")          # x 0..4, y 4..44
    job = run(through, stops)
    by_object = {p.board.solid.name: p for p in job.parts}
    assert by_object["through"].size == pytest.approx((60.0, 30.0), abs=0.01)
    assert sorted(by_object["stops"].size) == pytest.approx([30.0, 40.5], abs=0.01)
    assert any("as modelled" in how for _, _, how in job.joints)
    assert any("extended" in line for line in job.decisions())


def test_overlapping_solids_are_trimmed_where_they_cross():
    a = prism(rect(0, 0, 60, 30), -3, 0, frame=XZ, name="a")      # y 0..3, x 0..60
    b = prism(rect(0, 0, 40, 30), 0, 3, frame=YZ, name="b")       # x 0..3, y 0..40: shares the corner
    job = run(a, b)
    assert sorted(sizes(job).values()) == [(30.0, 37.0), (30.0, 60.0)]


def test_a_wall_on_a_slab_is_marked_on_the_slab():
    slab = box(0, 0, 0, 100, 80, 3, name="slab")
    wall = prism(rect(10, 3, 90, 33), -43, -40, frame=XZ, name="wall")   # y 40..43, standing on the slab
    job = run(slab, wall)
    parts = {p.board.solid.name: p for p in job.parts}
    assert sorted(parts["wall"].size) == pytest.approx([30.0, 80.0], abs=0.01)
    marks = parts["slab"].engrave
    assert marks, "the slab shows where the wall stands"
    length = sum(line.length for line in marks)
    assert length == pytest.approx(2 * (80 + 3), abs=0.5)
    off = run(slab, wall, engrave_marks=False)
    assert not any(p.engrave for p in off.parts)


def test_a_door_leaves_a_gap_in_the_mark():
    slab = box(0, 0, 0, 100, 80, 3, name="slab")
    wall = prism([(10, 3), (40, 3), (40, 25), (55, 25), (55, 3), (90, 3), (90, 33), (10, 33)], -43, -40,
                 frame=XZ, name="wall")
    job = run(slab, wall)
    slab_part = next(p for p in job.parts if p.board.solid.name == "slab")
    from shapely.ops import unary_union
    marked = unary_union([line.buffer(0.01) for line in slab_part.engrave])
    assert len(marked.geoms) == 2, "one mark each side of the door"


def test_a_slab_between_walls_stays_between_them():
    wall_a = prism(rect(0, 0, 80, 30), -3, 0, frame=XZ, name="a")        # y 0..3
    wall_b = prism(rect(0, 0, 80, 30), -53, -50, frame=XZ, name="b")     # y 50..53
    slab = box(0, 3, 10, 80, 50, 13, name="slab")                        # between them, above the ground
    job = run(wall_a, wall_b, slab)
    parts = {p.board.solid.name: p for p in job.parts}
    assert sorted(parts["slab"].size) == pytest.approx([47.0, 80.0], abs=0.01)
    assert sorted(parts["a"].size) == pytest.approx([30.0, 80.0], abs=0.01)
    assert parts["a"].engrave and parts["b"].engrave, "each wall shows where the slab meets it"


# --- curved walls ------------------------------------------------------------------------------

def test_a_curved_wall_is_unrolled_with_a_living_hinge():
    job = run(arc_wall(radius=50, thickness=3, degrees=90, height=40))
    assert [p.label for p in job.parts] == ["C1"], job.decisions()
    part = job.parts[0]
    assert sorted(part.size) == pytest.approx([40.0, math.pi / 2 * 50], abs=0.3)
    assert part.slits and all(line.length >= 3.0 for line in part.slits)
    assert any("tightest bend radius 50" in line or "tightest bend radius 49" in line for line in job.decisions())
    assert not job.flags()
    xs = sorted({round(line.coords[0][0], 3) for line in part.slits})
    assert np.diff(xs).min() == pytest.approx(math.radians(6) * 50, rel=0.15), "one column per 6 degrees of bend"
    plain = run(arc_wall(radius=50, thickness=3, degrees=90, height=40), living_hinges=False)
    assert not plain.parts[0].slits


def test_a_tighter_bend_gets_closer_cuts_and_too_tight_is_flagged():
    wide = run(arc_wall(radius=80, thickness=3, degrees=90, height=40)).parts[0]
    tight = run(arc_wall(radius=25, thickness=3, degrees=90, height=40)).parts[0]

    def pitch(part):
        xs = sorted({round(line.coords[0][0], 3) for line in part.slits})
        return float(np.median(np.diff(xs)))

    assert pitch(tight) < pitch(wide)
    flagged = run(arc_wall(radius=8, thickness=3, degrees=90, height=40))
    assert any("tighter than" in f["fix"] for f in flagged.flags())


def test_a_curved_wall_marks_the_slab_it_stands_on():
    slab = box(-10, -10, -3, 70, 70, 0, name="slab")
    job = run(slab, arc_wall(radius=50, thickness=3, degrees=90, height=40))
    slab_part = next(p for p in job.parts if p.board.solid.name == "slab")
    assert sum(line.length for line in slab_part.engrave) > 2 * math.pi / 2 * 48


# --- sheets ------------------------------------------------------------------------------------

def test_parts_are_nested_inside_the_margins_without_overlap():
    walls = [prism(rect(0, 0, 60 + 5 * k, 30), -3 - 10 * k, -10 * k, frame=XZ) for k in range(12)]
    job = run(*walls, sheet_width_mm=200, sheet_height_mm=150, spacing_mm=2)
    assert len(job.sheets) > 1
    from shapely.geometry import Polygon
    for sheet in job.sheets:
        outlines = [Polygon(pts) for kind, label, closed, pts in lc.sheet_curves(sheet, job.opts)
                    if kind == "CUT" and closed]
        for k, a in enumerate(outlines):
            x0, y0, x1, y1 = a.bounds
            assert x0 >= 5 - 1e-6 and y0 >= 5 - 1e-6 and x1 <= 195 + 1e-6 and y1 <= 145 + 1e-6
            for b in outlines[k + 1:]:
                assert a.distance(b) >= 2 - 1e-6
    assert sum(len(s.placed) for s in job.sheets) == 12


def test_a_part_larger_than_the_sheet_is_flagged_on_its_own_sheet():
    job = run(box(0, 0, 0, 900, 50, 3))
    assert job.sheets[0].oversize and "does not fit" in job.flags()[0]["fix"]


def test_materials_get_their_own_sheets():
    roof = box(0, 0, 30, 80, 50, 31, layer="Model::Roof", name="roof")
    floor = box(0, 0, 0, 80, 50, 3, layer="Model::Floor", name="floor")
    job = run(roof, floor, materials=[{"name": "1mm card", "thickness_mm": 1, "layers": ["roof"]}])
    assert {s.material.name for s in job.sheets} == {"3mm board", "1mm card"}
    assert next(p for p in job.parts if p.board.solid.name == "roof").board.material.thickness_mm == 1
    with pytest.raises(ValueError, match="layers or guids"):
        lc.options(materials=[{"name": "x", "thickness_mm": 1}])
    with pytest.raises(ValueError, match="thickness_mm"):
        lc.options(thickness_mm=0)


def test_the_material_type_names_the_sheets_and_brings_what_is_known_about_it():
    job = run(box(0, 0, 0, 80, 50, 3), material="Plywood")
    assert {s.material.name for s in job.sheets} == {"3mm plywood"}
    row = job.summary()["materials"][0]
    assert row["type"] == "plywood" and row["typical_kerf_mm"] == 0.15 and row["kerf_mm"] == 0 and row["sheets"] == 1
    assert any("kerf not compensated" in line and "0.15 mm" in line for line in job.decisions())
    assert not job.flags()
    assert lc.material_kind("Foam board") == lc.material_kind("foamboard") == "foamboard" and lc.material_kind("MDF") == "mdf"
    with pytest.raises(ValueError, match="plywood"):
        lc.options(material="granite")
    assert {s.material.name for s in run(box(0, 0, 0, 80, 50, 3)).sheets} == {"3mm board"}, "the default is unchanged"
    thick = run(box(0, 0, 0, 80, 50, 12), material="acrylic", thickness_mm=12)
    assert any("thicker than a laser usually cuts" in f["fix"] and "10 mm" in f["fix"] for f in thick.flags())
    measured = run(box(0, 0, 0, 80, 50, 3), material="mdf", kerf_mm=0.18)
    assert not any("kerf not compensated" in line for line in measured.decisions())


def test_a_curved_wall_follows_what_the_material_can_do():
    wall = dict(radius=50, thickness=3, degrees=90, height=40)
    assert run(arc_wall(**wall), material="plywood").parts[0].slits
    acrylic = run(arc_wall(**wall), material="acrylic")
    assert not acrylic.parts[0].slits
    assert any("does not bend" in f["fix"] and "acrylic" in f["fix"] for f in acrylic.flags())
    card = run(arc_wall(radius=50, thickness=1, degrees=90, height=40), material="card", thickness_mm=1)
    assert not card.parts[0].slits and not card.flags()
    assert any("card bends as it is" in line for line in card.decisions())


def test_each_material_row_has_its_own_type_sheet_and_kerf():
    roof = prism(rect(0, 0, 80, 30), 0, 1, frame=XZ, holes=[rect(20, 10, 40, 20)], layer="Model::Roof", name="roof")
    floor = box(0, 0, 0, 80, 50, 3, layer="Model::Floor", name="floor")
    job = run(roof, floor, material="mdf", kerf_mm=0.1, materials=[
        {"type": "card", "thickness_mm": 1, "kerf_mm": 0.3, "layers": ["roof"], "sheet_width_mm": 210, "sheet_height_mm": 297}])
    by_name = {s.material.name: s.material for s in job.sheets}
    assert set(by_name) == {"3mm MDF", "1mm card"}, "a row without a name is named after its type"
    assert by_name["1mm card"].sheet_mm == (210.0, 297.0) and by_name["3mm MDF"].sheet_mm == (600.0, 300.0)
    parts = {p.board.solid.name: p for p in job.parts}
    assert sorted(parts["roof"].size) == pytest.approx([30.3, 80.3], abs=2e-3), "the card's own kerf"
    assert sorted(parts["floor"].size) == pytest.approx([50.1, 80.1], abs=2e-3), "the job's kerf"
    rows = {m["name"]: m for m in job.summary()["materials"]}
    assert rows["1mm card"]["type"] == "card" and rows["1mm card"]["kerf_mm"] == 0.3 and rows["3mm MDF"]["kerf_mm"] == 0.1
    with pytest.raises(ValueError, match="Unknown material field"):
        lc.options(materials=[{"type": "card", "thickness_mm": 1, "layers": ["roof"], "colour": "red"}])


def test_kerf_grows_outlines_and_shrinks_openings():
    wall = prism(rect(0, 0, 80, 30), 0, 3, frame=XZ, holes=[rect(20, 10, 40, 20)])
    part = run(wall, kerf_mm=0.2).parts[0]
    assert sorted(part.size) == pytest.approx([30.2, 80.2], abs=1e-6)
    x0, y0, x1, y1 = part.shape.interiors[0].bounds
    assert (x1 - x0, y1 - y0) == pytest.approx((19.8, 9.8), abs=1e-6)


def test_sheet_files_are_millimetre_dxf_and_svg(tmp_path):
    job = run(box(0, 0, 0, 80, 50, 3), prism(rect(0, 0, 80, 30), -43, -40, frame=XZ))
    files = lc.write_files(job, tmp_path)
    assert [Path(f).name for f in files] == ["3mm-board_sheet01.dxf", "3mm-board_sheet01.svg"]
    import ezdxf
    doc = ezdxf.readfile(files[0])
    assert doc.units == ezdxf.units.MM
    layers = [e.dxf.layer for e in doc.modelspace()]
    assert layers.count("CUT") == 2 and "LABEL" in layers and "SHEET" in layers and "SCORE" in layers
    assert layers.index("SCORE") < layers.index("LABEL") < layers.index("CUT"), "scoring and labels before cutting"
    # LightBurn's palette as true colours on every curve: it makes one layer per colour
    colours = {e.dxf.layer: e.rgb for e in doc.modelspace()}
    assert colours == {"CUT": (255, 0, 0), "SCORE": (0, 0, 255), "LABEL": (0, 0, 0), "SHEET": (180, 180, 180)}
    svg = Path(files[1]).read_text(encoding="utf-8")
    assert 'width="600.000mm"' in svg and 'id="CUT"' in svg and "rgb(255,0,0)" in svg and "rgb(0,0,255)" in svg
    assert "<text" not in svg and "fill=\"none\"" in svg, "the cut file is strokes only"


def test_labels_are_single_strokes():
    strokes = lc.text_strokes("W12", 10, 5, 6)
    assert len(strokes) == 4 and all(s.shape[1] == 2 for s in strokes)
    assert lc.text_width("W12", 6) == pytest.approx(16.0)
    assert min(s[:, 0].min() for s in strokes) == pytest.approx(10) and max(s[:, 1].max() for s in strokes) == pytest.approx(11)


# --- Rhino scripts and the tool ----------------------------------------------------------------

def test_scripts_are_filled_in_and_refuse_bad_input(tmp_path):
    guid = "6f1c2a7e-0000-4000-8000-000000000001"
    extract = lc.extract_script(str(tmp_path / 'so"lids.json'), [guid], scale=100)
    assert "@@" not in extract and guid in extract and 'so""lids.json' in extract
    assert "double tol = 2.0 / k" in extract, "polyline tolerance follows the scale"
    # BrepFace.NormalAt already allows for reversed faces (every face of a boolean result is
    # reversed), so the script asks the solid which way a face points instead of flipping by the flag
    assert "IsPointInside" in extract and "OrientationIsReversed" not in extract
    with pytest.raises(ValueError):
        lc.extract_script("x", ["not-a-guid"])
    job = run(box(0, 0, 0, 80, 50, 3), prism(rect(0, 0, 80, 30), -43, -40, frame=XZ), scale=1)
    placed = lc.write_bake_file(tmp_path / "bake.txt", job, [0, 0, 0, 80, 50, 33])
    rows = (tmp_path / "bake.txt").read_text(encoding="utf-8").splitlines()
    assert sum(r.startswith("B\t") for r in rows) == 2 == placed["assembly_solids"]
    assert all(len(r.split("\t")) == {"C": 7, "B": 11, "L": 6, "T": 6}[r[0]] for r in rows)
    assert sum(r.startswith("T\t") for r in rows) == 2, "a title over the assembly and one over the sheets"
    assert sum(r.startswith("L\t") for r in rows) == 1, "a legend swatch for the one level"
    assert all(r.split("\t")[10] == "207,227,245" for r in rows if r[0] == "B"), "the assembly tinted by level"
    bake = lc.bake_script(str(tmp_path / "bake.txt"), str(tmp_path / "report.json"), "run-1", z_mm=0.0)
    assert "@@" not in bake and '{ "CUT", new int[] { 255, 0, 0 } }' in bake
    assert "ClearOf(doc, BoundingBox.Empty, BoundingBox.Empty, -1" in bake, "no boxes given: nothing to keep clear of"
    placed_bake = lc.bake_script(str(tmp_path / "bake.txt"), str(tmp_path / "report.json"), "run-1",
                                 model_mm=[0, 0, 0, 80, 50, 33], footprint_mm=placed["footprint_mm"], gap_mm=50)
    assert "@@" not in placed_bake and "new BoundingBox(new Point3d(0.0 * k" in placed_bake
    # replacing also removes layers an earlier run in another material left empty; keeping does not
    assert bake.count("if (true)") == 2 and "doc.Layers.Delete(layer.Index, true)" in bake
    kept = lc.bake_script(str(tmp_path / "bake.txt"), str(tmp_path / "report.json"), "run-1", replace=False)
    assert kept.count("if (false)") == 2 and "if (true)" not in kept
    with pytest.raises(ValueError):
        lc.bake_script("a", "b", 'bad"id')


def test_laser_output_goes_in_front_of_the_model_at_model_size(tmp_path):
    """The assembly and the sheets go in front of the model (-y; the 3D print goes to its right), clear of
    it, and at 1:50 the sheets are drawn 50 times cut size so that a part is as large as its board."""
    model = [0, 0, 0, 4000, 2500, 1650]
    job = run(box(0, 0, 0, 4000, 2500, 150), prism(rect(0, 0, 4000, 1500), -2150, -2000, frame=XZ), scale=50)
    placed = lc.write_bake_file(tmp_path / "bake.txt", job, model)
    rows = (tmp_path / "bake.txt").read_text(encoding="utf-8").splitlines()
    foot = placed["footprint_mm"]
    assert foot[4] < model[1], "everything is in front of the model, none of it on it"
    assert placed["assembly_offset_mm"][0] == 0 and placed["assembly_offset_mm"][1] < -2500
    assert placed["sheets_shown_at"] == 50
    sheet = next(r for r in rows if r.startswith("C\t") and r.split("\t")[2] == "SHEET" and r.split("\t")[5] == "1")
    xy = np.array([[float(v) for v in p.split(",")] for p in sheet.split("\t")[6].split(";")])
    w, h = np.ptp(xy, axis=0)
    assert w == pytest.approx(job.sheets[0].size[0] * 50) and h == pytest.approx(job.sheets[0].size[1] * 50)
    assert xy[:, 1].max() < foot[4] and xy[:, 1].min() >= foot[1] - 1e-6
    titles = [r.split("\t")[3] for r in rows if r.startswith("T\t")]
    assert any("x50" in t and "cut size" in t for t in titles), titles
    # one storey: the legend names it without a height that only means something at cut size
    assert [r.split("\t")[2] for r in rows if r.startswith("L\t")] == ["Level 1: 2 parts"]


def test_level_heights_in_the_legend_are_model_heights():
    house = run(box(0, 0, 0, 4000, 3000, 200), box(0, 0, 3000, 4000, 3000, 3200),
                prism(rect(0, 200, 4000, 3000), -2, 0, frame=XZ), scale=50)
    names = [row["name"] for row in house.legend()]
    # the slabs' mid-planes, in the model: 100 and 3100 mm (2 and 62 mm at cut size)
    assert names == ["Level 1 (at +0.10 m)", "Level 2 (at +3.10 m)"]


def load_server_module():
    os.environ["RHINO_MCP_STATE_DB"] = tempfile.mktemp(suffix=".sqlite3")
    spec = importlib.util.spec_from_file_location("almond_server_laser_cut_test", REPO / "almond_mcp" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeBridge:
    def __init__(self, objects):
        self.objects = objects
        self.scripts = []
        self.rows = None

    def __call__(self, payload, timeout=60.0):
        script = json.loads(payload)["script"]
        self.scripts.append(script)
        out = re.search(r'File\.WriteAllText\(@"([^"]+)"', script).group(1)
        if "Almond laser cut, step 1" in script:
            Path(out).write_text(json.dumps({"unit_mm": 1, "document_units": "Millimeters", "objects": self.objects,
                                             "bbox_mm": [0, 0, 0, 100, 80, 33]}), encoding="utf-8")
        else:
            source = re.search(r'ReadAllLines\(@"([^"]+)"', script).group(1)
            self.rows = Path(source).read_text(encoding="utf-8").splitlines()
            Path(out).write_text(json.dumps({"curves": sum(r.startswith("C") for r in self.rows),
                                             "solids": sum(r.startswith("B") for r in self.rows),
                                             "failed_solids": 0, "replaced": 0, "sheets_bbox": None}), encoding="utf-8")
        return json.dumps({"status": "success", "guids": []})


def test_prepare_laser_cut_reads_prepares_writes_and_bakes(tmp_path):
    server = load_server_module()
    bridge = FakeBridge([box(0, 0, 0, 100, 80, 3, name="slab"),
                         prism(rect(10, 3, 90, 33), -43, -40, frame=XZ, name="wall"),
                         {"id": "m", "name": "tree", "layer": "Site", "kind": "Mesh", "closed": False, "faces": []}])
    server._send_and_receive = bridge
    reply = json.loads(server.prepare_laser_cut(output_dir=str(tmp_path)))
    assert reply["status"] == "success", reply
    assert reply["parts"] == 2 and reply["sheets"][0]["parts"] == ["S1", "W1"]
    assert [f["object"] for f in reply["flags"]] == ["tree"]
    assert len(bridge.scripts) == 2 and reply["rhino"]["assembly_solids"] == 2
    assert all(Path(f).exists() for f in reply["files"]) and Path(reply["report"]).exists()
    assert json.loads(Path(reply["report"]).read_text(encoding="utf-8"))["decisions"]
    assert not list(Path(tempfile.gettempdir()).glob("almond_laser_*")), "work files are removed"

    assert reply["materials"] == [{"name": "3mm board", "type": "board", "thickness_mm": 3.0, "sheet_mm": [600.0, 300.0],
                                   "kerf_mm": 0.0, "typical_kerf_mm": None, "sheets": 1, "parts": 2,
                                   "utilisation": reply["sheets"][0]["used"], "settings": None}]
    assert Path(reply["cut_list"]["html"]).exists() and Path(reply["cut_list"]["csv"]).exists()
    assert "sheet_maps" not in reply, "the outlines are only sent to the panel, which asks for them"

    files_only = json.loads(server.prepare_laser_cut(output_dir=str(tmp_path), add_to_rhino=False))
    assert files_only["status"] == "success" and "rhino" not in files_only and len(bridge.scripts) == 3

    plywood = json.loads(server.prepare_laser_cut(output_dir=str(tmp_path), material="Plywood", add_to_rhino=False))
    assert plywood["materials"][0]["name"] == "3mm plywood" and plywood["materials"][0]["typical_kerf_mm"] == 0.15
    assert "granite" in json.loads(server.prepare_laser_cut(material="granite"))["message"]

    bad = json.loads(server.prepare_laser_cut(thickness_mm=-1))
    assert bad["status"] == "error" and "thickness_mm" in bad["message"]
    server._send_and_receive = FakeBridge([{"id": "m", "name": "tree", "layer": "", "kind": "Mesh", "closed": False, "faces": []}])
    nothing = json.loads(server.prepare_laser_cut(output_dir=str(tmp_path)))
    assert nothing["status"] == "error" and nothing["flags"]

    def refused(*args, **kwargs):
        raise ConnectionRefusedError()
    server._send_and_receive = refused
    assert "unavailable" in json.loads(server.prepare_laser_cut())["message"]


def test_sheet_files_go_to_the_almond_data_folder_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    bridge = FakeBridge([box(0, 0, 0, 100, 80, 3)])
    reply = lc.run(lambda script, what: json.loads(bridge(json.dumps({"script": script}))))
    assert reply["status"] == "success", reply
    folder = Path(reply["folder"])
    assert tmp_path in folder.parents and folder.parent.name == "laser"
    assert {Path(f).parent for f in reply["files"]} == {folder} and Path(reply["report"]).parent == folder


# --- the engine of the Rhino command: `almond-mcp laser` ------------------------------------------

class FakeCommand:
    """The AlmondLaserCut command's side of the conversation, as the engine's stdin and stdout:
    it sends the request, runs each script it is handed (as FakeBridge does) and answers."""

    def __init__(self, request, objects=(), answers=None):
        self.pending = [request if isinstance(request, str) else json.dumps(request) + "\n"]
        self.bridge = FakeBridge(list(objects))
        self.answers = answers
        self.said = []

    def readline(self):
        return self.pending.pop(0) if self.pending else ""

    def write(self, text):
        for line in text.splitlines():
            message = json.loads(line)
            self.said.append(message)
            if message["step"] == "run" and self.answers is None:
                self.pending.append(self.bridge(json.dumps({"script": message["script"]})) + "\n")
            elif message["step"] == "run" and self.answers:
                self.pending.append(self.answers.pop(0))

    def flush(self):
        pass

    @property
    def done(self):
        assert [m["step"] for m in self.said].count("done") == 1 and self.said[-1]["step"] == "done"
        return self.said[-1]


def test_the_rhino_command_gets_scripts_to_run_and_then_the_reply(tmp_path):
    guid = "6f1c2a7e-0000-4000-8000-000000000001"
    host = FakeCommand({"protocol": 1, "guids": [guid], "thickness_mm": 3, "scale": 1, "sheet_width_mm": 400,
                        "sheet_height_mm": 300, "output_dir": str(tmp_path), "not_an_option": 1},
                       [box(0, 0, 0, 100, 80, 3, name="slab"), prism(rect(10, 3, 90, 33), -43, -40, frame=XZ)])
    assert lc.main(host, host) == 0
    assert [(m["step"], m.get("what")) for m in host.said] == [
        ("run", "Reading the solids"), ("run", "Adding the sheets"), ("done", None)]
    assert all(m["protocol"] == lc.PROTOCOL for m in host.said)
    assert guid in host.said[0]["script"] and "@@" not in host.said[1]["script"]
    done = host.done
    assert done["status"] == "success" and done["parts"] == 2 and done["version"]
    assert done["sheets"][0]["size_mm"] == [400.0, 300.0] and done["rhino"]["assembly_solids"] == 2
    assert Path(done["folder"]) == tmp_path and all(Path(f).exists() for f in done["files"])
    assert not list(Path(tempfile.gettempdir()).glob("almond_laser_*")), "work files are removed"


def test_the_rhino_command_always_gets_an_answer(tmp_path):
    ping = FakeCommand("﻿" + json.dumps({"ping": True}) + "\n")   # .NET may send a byte-order mark
    assert lc.main(ping, ping) == 0 and ping.done["status"] == "ok" and ping.done["version"]

    for request, word in (("not json\n", "Bad request"), ("[1]\n", "Bad request"), ("", "Nothing to prepare")):
        host = FakeCommand(request, answers=[json.dumps(
            {"status": "runtime_error", "message": "Nothing to prepare: select the solids to cut in Rhino."}) + "\n"])
        assert lc.main(host, host) == 1
        assert host.done["status"] == "error" and word in host.done["message"], host.done

    bad = FakeCommand({"thickness_mm": "3"})
    assert lc.main(bad, bad) == 1 and "thickness_mm" in bad.done["message"] and len(bad.said) == 1

    gone = FakeCommand({"output_dir": str(tmp_path)}, answers=[])       # Rhino closed mid-run
    assert lc.main(gone, gone) == 1 and "stopped answering" in gone.done["message"]

    garbled = FakeCommand({"output_dir": str(tmp_path)}, answers=["{broken\n"])
    assert lc.main(garbled, garbled) == 1 and garbled.done["status"] == "error"

    failed = FakeCommand({"output_dir": str(tmp_path)}, [box(0, 0, 0, 100, 80, 3)])
    failed.bridge = lambda payload: json.dumps({"status": "compile_error", "message": "CS1002"})
    assert lc.main(failed, failed) == 1 and failed.done["message"] == "CS1002"


def test_almond_mcp_laser_speaks_json_lines_on_stdio():
    import subprocess
    run_ = subprocess.run([sys.executable, "-m", "almond_mcp", "laser"], input=b'\xef\xbb\xbf{"ping": true}\r\n',
                          capture_output=True, timeout=120, cwd=REPO)
    lines = run_.stdout.decode("utf-8").splitlines()
    assert run_.returncode == 0 and len(lines) == 1, run_.stderr.decode("utf-8", "replace")
    assert json.loads(lines[0]) == {"protocol": 1, "step": "done", "status": "ok", "version": lc.__version__}
    assert b"\r" not in run_.stdout, "one line feed ends a line, on Windows too"


HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")


def _host_laser(tmp_path, request, objects=None, command=None):
    """The bridge's ManufactureEngine (as the command uses it) against a real `almond-mcp laser` process."""
    import subprocess
    (tmp_path / "request.json").write_text(json.dumps(request), encoding="utf-8")
    args = [HOST, "--laser", str(tmp_path / "request.json")]
    if objects is not None:
        (tmp_path / "solids.json").write_text(json.dumps(
            {"unit_mm": 1, "document_units": "Millimeters", "objects": objects, "bbox_mm": [0, 0, 0, 100, 80, 33]}),
            encoding="utf-8")
        args.append(str(tmp_path / "solids.json"))
    env = dict(os.environ, ALMOND_SOLVER_COMMAND=command or f'"{sys.executable}" -m almond_mcp')
    run_ = subprocess.run(args, capture_output=True, timeout=180, env=env, cwd=REPO)
    return json.loads(run_.stdout.decode("utf-8"))


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_command_engine_process_boundary(tmp_path):
    """Request in, scripts handed back to run, reply out: UTF-8 both ways, and an answer whatever happens."""
    out = _host_laser(tmp_path, {"output_dir": str(tmp_path / "Schnitt · 切"), "thickness_mm": 3},
                      [box(0, 0, 0, 100, 80, 3, name="Bodenplatte · 床"),
                       prism(rect(10, 3, 90, 33), -43, -40, frame=XZ, name="wall")])
    assert out["status"] == "success" and out["step"] == "done", out
    assert out["ran"] == ["Reading the solids", "Adding the sheets"] and out["engine"].endswith("almond_mcp laser")
    assert out["parts"] == 2 and out["rhino"]["assembly_solids"] == 2 and out["rhino"]["curves_added"] > 4
    assert Path(out["folder"]).name == "Schnitt · 切" and all(Path(f).exists() for f in out["files"])
    assert any("Bodenplatte · 床" in line for line in out["decisions"])

    nothing = _host_laser(tmp_path, {})                    # the script fails in Rhino: its message comes back
    assert nothing["status"] == "error" and "sélection vide" in nothing["message"] and len(nothing["ran"]) == 1
    bad = _host_laser(tmp_path, {"scale": 0})
    assert bad["status"] == "error" and "scale" in bad["message"] and bad["ran"] == []
    missing = _host_laser(tmp_path, {}, command='"C:/nowhere/python.exe" -m almond_mcp')
    assert missing["status"] == "error" and "Could not start the laser-cut engine" in missing["message"]
    other = _host_laser(tmp_path, {}, command=f'"{sys.executable}" -c "import json; print(json.dumps('
                                              "{'protocol': 99, 'step': 'done', 'status': 'success'}))\"")
    assert other["status"] == "error" and "protocol mismatch" in other["message"]
    crashed = _host_laser(tmp_path, {}, command=f'"{sys.executable}" -c "import sys; print(1); '
                                                "print('not for us'); sys.exit('engine fell over')\"")
    assert crashed["status"] == "error" and "exit 1" in crashed["message"] and "engine fell over" in crashed["message"]


@pytest.mark.skipif(not HOST, reason="Needs the .NET SDK (set ALMOND_ARCHIVE_TEST_HOST as for the other .NET tests)")
def test_the_scripts_compile_against_the_rhinocommon_the_bridge_pins(tmp_path):
    """almondbridge supports every Rhino 8 service release, so the scripts may only use RhinoCommon 8.0 API."""
    import shutil
    import subprocess
    csproj = (REPO / "RhinoAlmondBridge" / "RhinoAlmondBridge.csproj").read_text(encoding="utf-8")
    version = re.search(r'PackageReference Include="RhinoCommon" Version="([^"]+)"', csproj).group(1)
    scripts = [lc.extract_script(r"C:\tmp\solids.json", ["0" * 8 + "-0000-4000-8000-" + "0" * 12], scale=100),
               lc.bake_script(r"C:\tmp\in.txt", r"C:\tmp\r.json", "run-1", z_mm=-1.5, replace=True,
                              model_mm=[0, 0, 0, 10, 10, 2], footprint_mm=[0, -30, 0, 10, -5, 0], gap_mm=5)]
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
