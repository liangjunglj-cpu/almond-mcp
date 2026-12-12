"""Laser cut on architecture models: boards organised by storey and type, labels and their options,
nesting (pairs, parts in openings, grain lock, several orders), the cut list, the sheet labels and the
suggested laser settings. Models from tests/laser_models.py (no Rhino)."""
import csv
import re
import sys
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[1]
for p in (REPO, REPO / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import laser_models as lm  # noqa: E402
from almond_mcp.manufacture import laser_cut as lc  # noqa: E402
from almond_mcp.manufacture import laser_nest as ln  # noqa: E402
from almond_mcp.manufacture import laser_settings as ls  # noqa: E402


def prepare(objects, **kw):
    kw.setdefault("scale", 50)
    kw.setdefault("thickness_mm", 3)
    return lc.prepare({"objects": objects}, lc.options(**kw))


@pytest.fixture(scope="module")
def house():
    return prepare(lm.site(1))


def placed_shapes(sheet):
    return [p.shape for p in sheet.placed]


# --- organised boards ---------------------------------------------------------------------------

def test_a_house_is_split_into_storeys_and_numbered_in_assembly_order(house):
    labels = [p.label for p in house.parts]
    assert len(house.levels) == 3, "ground slab, first floor, roof floor"
    assert all(re.fullmatch(r"L\d-[SWRC]\d\d", t) for t in labels), labels
    assert labels == sorted(labels, key=lambda t: (int(t[1]), "SWRC".index(t[3]), int(t[4:])))
    assert len(set(labels)) == len(labels)
    # the stair treads stand on the ground floor; they are not storeys of their own
    treads = [p for p in house.parts if "tread" in p.board.solid.name]
    assert len(treads) == 15 and {p.level for p in treads} == {1}
    # roof boards and gables go with the top level, the garden wall with the ground
    assert {p.label[:2] for p in house.parts if "roof" in p.board.solid.name} == {"L3"}
    assert next(p for p in house.parts if p.element == "curved wall").label == "L1-C01"


def test_a_partition_meeting_a_full_height_wall_stays_one_storey_tall(house):
    """The joint used to grow a partition up the whole height of the outer wall it met."""
    storey = 3000 / 50
    for p in house.parts:
        if p.element == "wall" and "gable" not in p.board.solid.name:
            assert min(p.size) <= 2 * storey + 4, (p.label, p.size)
            # no thin strips: the part is as full as its outline
            assert p.shape.area > 0.5 * p.shape.envelope.area or len(p.shape.interiors), p.label


def test_label_formats_prefix_and_sheet_number():
    objects = lm.site(1)
    by_type = prepare(objects, label_format="type")
    assert {p.label for p in by_type.parts} >= {"S1", "W1", "R1", "C1"}
    numbers = prepare(objects, label_format="number")
    assert [p.label for p in numbers.parts] == [str(k) for k in range(1, len(numbers.parts) + 1)]
    pre = prepare(objects, label_prefix="a-", label_sheet_number=True)
    texts = [p.label_text for s in pre.sheets for p in s.placed if p.label_strokes]
    assert texts and all(re.fullmatch(r"A-L\d-[SWRC]\d\d/\d|\d+", t) for t in texts), texts[:4]
    assert all(t.endswith(f"/{s.index}") for s in pre.sheets for t in
               (p.label_text for p in s.placed if p.label_strokes and "-" in p.label_text))
    with pytest.raises(ValueError):
        lc.options(label_format="roman")
    with pytest.raises(ValueError):
        lc.options(label_prefix="much too long")


def test_a_model_without_storeys_keeps_short_labels():
    job = prepare([lm.boolean_boxes([(0, 0, 0, 4000, 200, 2400)])], scale=50)
    assert [p.label for p in job.parts] == ["W1"]


# --- labels on the sheet --------------------------------------------------------------------------

def _label_layer(job, kind):
    return [c[3].round(3).tobytes() for s in job.sheets for c in lc.sheet_curves(s, job.opts) if c[0] == kind]


def test_labels_stay_inside_their_part_and_clear_of_marks(house):
    for sheet in house.sheets:
        for p in sheet.placed:
            if not p.label_strokes:
                continue
            shape = p.shape.buffer(-0.3)
            for stroke in p.label_strokes:
                assert all(shape.contains(Polygon([(x - .01, y - .01), (x + .01, y - .01), (x + .01, y + .01)]))
                           for x, y in stroke), p.part.label


def test_a_part_too_small_for_its_label_gets_a_number_or_a_leader():
    job = prepare(lm.site(1), scale=100, thickness_mm=2)
    treads = [p for s in job.sheets for p in s.placed if "tread" in p.part.board.solid.name]
    assert treads and all(p.label_strokes or p.leader for p in treads)
    short = [p for p in treads if p.label_text and p.label_text != p.part.label]
    assert all(p.label_text.isdigit() for p in short)
    assert all("too small" in " ".join(p.part.notes) for p in short)


def test_label_modes(house):
    engrave = _label_layer(house, "LABEL")
    assert engrave and not [c for c in _label_layer(house, "SCORE") if c in engrave]
    scored = prepare(lm.site(1), labels="score")
    assert not _label_layer(scored, "LABEL") and len(_label_layer(scored, "SCORE")) > len(_label_layer(house, "SCORE"))
    off = prepare(lm.site(1), labels="off")
    assert not _label_layer(off, "LABEL")
    assert all(not p.label_strokes for s in off.sheets for p in s.placed)


# --- nesting --------------------------------------------------------------------------------------

def test_nesting_is_tight_and_never_overlaps(house):
    for sheet in house.sheets:
        w, h = sheet.size
        shapes = placed_shapes(sheet)
        for a in range(len(shapes)):
            assert shapes[a].within(Polygon([(4.9, 4.9), (w - 4.9, 4.9), (w - 4.9, h - 4.9), (4.9, h - 4.9)]))
            for b in range(a + 1, len(shapes)):
                assert shapes[a].distance(shapes[b]) >= house.opts.spacing_mm - 0.05
    # one house at 1:50 on 600 x 300: two sheets (the old packer needed three)
    assert len(house.sheets) == 2
    assert house.totals()["utilisation"] > 0.7


def test_small_parts_go_into_window_openings(house):
    report = house.nesting[0]
    assert report["in_openings"] > 0
    big = [p for s in house.sheets for p in s.placed if p.part.shape.interiors]
    holes = unary_union([Polygon(r.coords) for p in big for r in p.shape.interiors])
    small = [p for s in house.sheets for p in s.placed if p.shape.within(holes.buffer(0.01))]
    assert len(small) == report["in_openings"]


def test_gables_are_paired_head_to_tail():
    triangle = Polygon([(0, 0), (100, 0), (50, 40)])
    material = lc.Material("3mm board", 3.0, (600.0, 300.0))
    board = lc.Board(solid=None, material=material, frame=np.eye(3), w_lo=0, w_hi=3, profile=triangle)
    parts = [lc.Part(label=f"W{k}", board=board, shape=triangle, engrave=[], slits=[]) for k in (1, 2)]
    sheets, report = ln.nest(parts, 5, 2)
    assert report[0]["pairs"] == 1 and len(sheets) == 1
    a, b = sheets[0].placed
    assert (a.angle - b.angle) % 360 == 180
    assert a.shape.distance(b.shape) >= 2 - 0.05
    # the pair takes less than the two boxes side by side
    x0, y0, x1, y1 = unary_union([a.shape, b.shape]).bounds
    assert (x1 - x0) * (y1 - y0) < 0.875 * 2 * (100 + 2) * (40 + 2)


def test_grain_lock_keeps_walls_along_the_sheet():
    job = prepare(lm.site(1), material="plywood", rotation="grain")
    for s in job.sheets:
        for p in s.placed:
            assert p.angle in (0, 180), (p.part.label, p.angle)
    assert any("grain" in d for d in job.decisions())


def test_two_hundred_parts_nest_in_seconds():
    import time
    parts = prepare(lm.site(6), scale=100, thickness_mm=2, sheet_width_mm=600, sheet_height_mm=400).parts
    assert len(parts) > 150
    t = time.time()
    sheets, report = ln.nest(parts, 5, 2)
    assert time.time() - t < 10
    assert sum(p.part.shape.area for s in sheets for p in s.placed) == pytest.approx(
        sum(p.shape.area * p.quantity for p in parts))


# --- colours, settings, cut list ------------------------------------------------------------------

def test_layers_follow_lightburn_colours():
    assert lc.COLOURS["CUT"] == (255, 0, 0) and lc.COLOURS["SCORE"] == (0, 0, 255)
    assert lc.COLOURS["LABEL"] == (0, 0, 0)
    assert lc.DXF_COLOURS == {"CUT": 1, "SCORE": 5, "LABEL": 7, "SHEET": 8}


def test_tints_are_pale_and_distinct(house):
    legend = house.legend()
    assert [row["name"].split(" (")[0] for row in legend] == ["Level 1", "Level 2", "Level 3"]
    rgb = [tuple(int(r["colour"][i:i + 2], 16) for i in (1, 3, 5)) for r in legend]
    assert len(set(rgb)) == len(rgb) and all(min(c) > 150 for c in rgb), "pale tints only"
    by_material = prepare(lm.site(1), colour_by="material",
                          materials=[{"type": "card", "thickness_mm": 1, "layers": ["roof"]}]).legend()
    assert len(by_material) == 2 and "card" in by_material[1]["name"]


@pytest.mark.parametrize("kind", ["plywood", "mdf", "acrylic", "card", "greyboard", "basswood"])
def test_settings_are_starting_points_that_scale_with_power_and_thickness(kind):
    s40, s100 = ls.suggest(kind, 3, 40), ls.suggest(kind, 3, 100)
    assert s40["cut"]["speed_mm_s"] < s100["cut"]["speed_mm_s"]
    thick = ls.suggest(kind, 6, 60)
    thin = ls.suggest(kind, 1.5, 60)
    assert thick["cut"]["speed_mm_s"] * thick["cut"]["passes"] < thin["cut"]["speed_mm_s"] * 4 + 1
    for what in ("cut", "score", "engrave"):
        assert 10 <= s40[what]["power_pct"] <= 85 and s40[what]["speed_mm_s"] > 0
    assert s100["score"]["power_pct"] < s100["cut"]["power_pct"]
    assert "test" in ls.CAVEAT.lower()
    assert ls.suggest("board", 3, 60) is None


def test_the_cut_list_and_sheet_labels(tmp_path, house):
    out = lc.write_docs(house, tmp_path)
    html = Path(out["html"]).read_text(encoding="utf-8")
    for text in ("Boards to use", "Laser settings", "3mm board", "600 × 300", "L1-W03", "Sheet labels",
                 "test grid", "Level 1"):
        assert text in html, text
    assert "<script" not in html, "a static page: prints and opens anywhere"
    rows = list(csv.DictReader(Path(out["csv"]).open(encoding="utf-8-sig")))
    assert len(rows) == len(house.parts)
    assert {"label", "width_mm", "height_mm", "material", "thickness_mm", "quantity", "sheets", "level"} <= set(rows[0])
    assert len(out["sheet_labels"]) == len(house.sheets) == len(out["sheet_maps"])
    sticker = Path(out["sheet_labels"][0]).read_text(encoding="utf-8")
    assert 'width="100.0mm"' in sticker and "SHEET 1 OF 2" in sticker
    # light drawing: no heavy dark fills
    fills = re.findall(r'fill="(#[0-9a-fA-F]{6})"', Path(out["sheet_maps"][0]).read_text(encoding="utf-8"))
    assert fills and all(sum(int(f[i:i + 2], 16) for i in (1, 3, 5)) > 450 for f in fills if f.lower() != "#000000")


def test_the_summary_tells_totals_and_settings(house):
    s = house.summary()
    t = s["totals"]
    assert t["sheets"] == 2 and 0 < t["utilisation"] < 1
    assert t["waste_m2"] == pytest.approx(t["sheet_area_m2"] - t["parts_area_m2"], abs=1e-3)
    assert s["laser"]["power_w"] == 60 and "test" in s["laser"]["caveat"].lower()
    assert set(s["layers"]) == {"CUT", "SCORE", "LABEL", "SHEET"}
    assert all("level" in p and "sheets" in p for p in s["parts"])
