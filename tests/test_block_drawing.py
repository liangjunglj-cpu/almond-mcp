"""Block drawings: Make2D export parsing, clean-up, grading, layout, the Rhino scripts and the
draw_clean_block tool against a fake bridge (no Rhino)."""
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
LIBRARY = REPO / "GeneratedAssetfiles"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from almond_mcp import block_drawing as bd  # noqa: E402


def rect(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]], dtype=float)


def line(*pts):
    return np.array(pts, dtype=float)


def box_views(w=1000.0, d=500.0, h=800.0, inner=True):
    """A table-like block: outlines in each view, plus one inner edge (a top's underside)."""
    views = {
        "plan": [("TOP", "Outline", rect(0, 0, w, d))],
        "front": [("TOP", "Outline", rect(0, 0, w, h))],
        "side": [("TOP", "Outline", rect(0, 0, d, h))],
    }
    if inner:
        views["front"].append(("TOP", "Inner", line([0, h - 40], [w, h - 40])))
        views["side"].append(("TOP", "Inner", line([0, h - 40], [d, h - 40])))
    return {"asset": "gen-test-1", "parts": 1, "subd": 0, "views": views}


PASSPORT = {"dimensions_mm": {"width": 1000.0, "depth": 500.0, "height": 800.0}}
PLAN = {"eligible": True}


def layers(curves):
    return sorted({c[0] for c in curves})


def test_export_parsing_keeps_role_and_kind():
    raw = {"asset": "a", "views": {"plan": {"curves": [
        ["TOP", "Outline", 0, 0, 10, 0, 10, 5],
        ["LEG", 0, 0, 3, 4],          # older exports had no kind
        ["TOP", "Inner", 1, 1],        # a single point is not a curve
    ]}}}
    views = bd.parse_export(raw)["views"]["plan"]
    assert [(r, k, len(p)) for r, k, p in views] == [("TOP", "Outline", 3), ("LEG", "Unknown", 2)]


def test_duplicate_outline_is_drawn_once_on_the_profile_layer():
    curves = [("TOP", "Outline", rect(0, 0, 1000, 500)),
              ("TOP", "Outline", rect(0, 0, 1000, 500) + [0.3, -0.2]),  # Make2D drew it twice
              ("TOP", "Inner", line([0, 250], [1000, 250]))]
    out = bd.clean(curves, scale=20)
    profile = sum(bd._length(c[2]) for c in out if c[0] == "PROFILE")
    assert profile == pytest.approx(3000, rel=0.02)
    assert [c[0] for c in out if c[0] != "PROFILE"] == ["DETAIL"]
    metrics = bd.view_metrics(out)
    assert metrics["doubled_share"] == 0 and metrics["fragment_share"] == 0
    assert bd.view_metrics(curves)["doubled_share"] > 0.5  # raw: the outline is doubled


def test_generalisation_depends_on_the_scale():
    # two parallel inner edges 10 mm apart: 0.5 mm on paper at 1:20 (drawn once), 2 mm at 1:5
    curves = [("TOP", "Outline", rect(0, 0, 1000, 500)),
              ("TOP", "Inner", line([0, 200], [1000, 200])),
              ("TOP", "Inner", line([0, 210], [1000, 210]))]
    inner = lambda scale: sum(1 for c in bd.clean(curves, scale) if c[0] != "PROFILE")
    assert inner(20) == 1
    assert inner(5) == 2
    assert inner(50) == 1


def test_collinear_continuation_is_not_a_duplicate():
    # two outlines meeting end to end along y = 0: neither may be trimmed at the joint
    curves = [("SHELF", "Outline", line([-300, 145], [-300, 0], [300, 0])),
              ("PANEL", "Outline", line([300, 0], [312, 0], [312, 145]))]
    out = bd.dedupe(curves, tol=2.0)
    assert sum(bd._length(c[2]) for c in out) == pytest.approx(sum(bd._length(c[2]) for c in curves), abs=0.01)


def test_curve_running_out_and_back_on_one_line_is_drawn_once():
    # Make2D joins the edges round a thin rim into one curve: out along y = 0, back along y = 0.03
    out_and_back = line([-170, 0], [170, 0], [170, 0.03], [-170, 0.03])
    out = bd.dedupe([("TOP", "Outline", out_and_back)], tol=1.0)
    assert sum(bd._length(c[2]) for c in out) == pytest.approx(340, abs=8)
    # a closed rectangle still keeps all four sides (its end meets its start end to end)
    box = line([0, 0], [400, 0], [400, 300], [0, 300], [0, 0])
    out = bd.dedupe([("TOP", "Outline", box)], tol=1.0)
    assert sum(bd._length(c[2]) for c in out) == pytest.approx(1400, abs=2)


def test_small_gaps_in_the_outline_are_closed_and_wide_ones_kept():
    # a 600 x 400 outline drawn as two curves; one joint misses by 5 mm, the other by 30 mm
    curves = [("SEAT", "Outline", line([0, 0], [600, 0], [600, 400])),
              ("SEAT", "Outline", line([605, 400], [0, 400], [0, 30]))]
    out = bd.close_gaps(curves, tol=0.4 * 20, touch=0.02 * 20)
    assert np.allclose(out[1][2][0], [600, 400], atol=0.5)       # 5 mm at 1:20 (0.25 mm on paper): closed
    assert np.allclose(out[1][2][-1], [0, 30])                     # 30 mm (1.5 mm on paper): a real opening
    assert np.allclose(out[0][2][0], [0, 0])                       # nothing loose there to bridge
    assert bd.closure(bd.clean(curves, scale=20)) < 0.95           # the 30 mm opening still leaks


def test_ends_heading_at_each_other_are_joined_and_side_by_side_ends_are_not():
    # a shell's plan outline drawn as one curve that stops 7 mm short of where it started
    loop = line([300, 0], [600, 0], [600, 500], [0, 500], [0, 0], [293, 0])
    out = bd.join_ends([("SHELL", "Outline", loop)], tol=10, touch=0.2)
    assert np.allclose(out[0][2][0], out[0][2][-1]) and bd.closure(out) == pytest.approx(1.0, abs=0.01)
    # two parallel lines ending side by side face the same way, not each other: left alone
    pair = [("A", "Outline", line([0, 0], [100, 0])), ("B", "Outline", line([0, 5], [100, 5]))]
    assert all(np.allclose(a[2], b[2]) for a, b in zip(bd.join_ends(pair, tol=10, touch=0.2), pair))


def test_a_line_hidden_behind_a_thin_part_is_not_joined_across_it():
    # a seat edge passing behind a 15 mm arm loop: Make2D stops it on each edge of the loop
    loop = [("LEG", "Outline", line([100, -300], [100, 300])), ("LEG", "Outline", line([115, -300], [115, 300]))]
    seat = [("SEAT", "Outline", line([-200, 0], [100, 0])), ("SEAT", "Outline", line([115, 0], [400, 0]))]
    out = bd.join_ends(loop + seat, tol=20, touch=0.4)
    assert all(np.allclose(a[2], b[2]) for a, b in zip(out, loop + seat))
    # the same gap with nothing in front is a broken silhouette, and is joined
    joined = bd.join_ends(seat, tol=20, touch=0.4)
    assert sum(float(np.linalg.norm(np.diff(c[2], axis=0), axis=1).sum()) for c in joined) == pytest.approx(600)


def test_speckle_smaller_than_half_a_millimetre_on_paper_is_left_out():
    # a mesh chair back: the outline, a 6 mm weave cell and a 30 mm knob, at 1:20 (10 mm cut-off)
    curves = [("BACK", "Outline", rect(0, 0, 500, 600)),
              ("BACK", "Inner", rect(200, 300, 206, 306)),
              ("BACK", "Inner", rect(100, 100, 130, 130))]
    out = bd.clean(curves, scale=20)
    sizes = sorted(round(float(np.ptp(c[2], axis=0).max())) for c in out)
    assert 6 not in sizes and 30 in sizes and 600 in sizes
    assert any(round(float(np.ptp(c[2], axis=0).max())) == 6 for c in bd.clean(curves, scale=5))  # kept at 1:5


def test_shares_of_linework_are_weighted_by_length_not_vertices():
    # a 2 mm stub with 50 vertices beside a long line must not count like 50 mm of doubled line
    stub = np.column_stack([np.linspace(0, 2, 50), np.full(50, 0.5)])
    curves = [("PROFILE", "joined", line([-500, 0], [500, 0])), ("PROFILE", "joined", stub)]
    assert bd.view_metrics(curves, 20)["doubled_share"] < 0.01


def test_profile_wins_over_a_board_edge_just_inside_it():
    # plan of a shelf unit whose side panels stand 11.6 mm proud of the shelves: the shelf
    # outline runs along the profile and then inside the panel (closer than 0.7 mm at 1:20)
    shelf = ("SHELF", "Outline", line([300.4, -145], [-300.4, -145], [-300.4, 145], [300.4, 145], [300.4, -145]))
    left = ("PANEL", "Outline", rect(-312, -145, -300.4, 145))
    right = ("PANEL", "Outline", rect(300.4, -145, 312, 145))
    out = bd.clean([shelf, left, right], scale=20)
    xs = np.concatenate([c[2] for c in out])[:, 0]
    assert xs.min() == pytest.approx(-312) and xs.max() == pytest.approx(312)
    def profile_run_at(x):  # length of PROFILE linework running along x = const
        total = 0.0
        for layer, _, pts in out:
            if layer == "PROFILE":
                a, b = pts[:-1], pts[1:]
                on = (np.abs(a[:, 0] - x) < 0.01) & (np.abs(b[:, 0] - x) < 0.01)
                total += float(np.abs(b[on, 1] - a[on, 1]).sum())
        return total
    assert profile_run_at(312) == pytest.approx(290, abs=1) and profile_run_at(-312) == pytest.approx(290, abs=1)
    assert profile_run_at(300.4) == 0  # the shelf's edge inside the panel is not drawn at 1:20


def test_silhouette_inside_the_profile_is_visible():
    curves = [("BODY", "Outline", rect(0, 0, 600, 600)),
              ("BODY", "Outline", rect(100, 100, 500, 500))]  # e.g. a basin rim seen from above
    out = bd.clean(curves, scale=20)
    assert layers(out) == ["PROFILE", "VISIBLE"]


def test_box_grades_aaa_and_size_or_fidelity_failures_are_caught():
    result = bd.grade(box_views(), PASSPORT, PLAN, scale=20)
    assert result["grade"] == "AAA", result["failed_checks"]
    assert result["views"]["plan"]["closure"] == pytest.approx(1.0, abs=0.01)
    small = bd.grade(box_views(w=950), PASSPORT, PLAN)
    assert small["grade"] == "-" and "size" in small["failed_checks"]
    assert small["size_error_mm"]["width"] == pytest.approx(-50, abs=1)
    unfit = bd.grade(box_views(), PASSPORT, {"eligible": False})
    assert unfit["grade"] == "-" and "fidelity" in unfit["failed_checks"]
    # a drawing of the library mesh itself needs no clean-block plan, only the right size
    mesh = bd.grade({**box_views(), "source": "mesh"}, PASSPORT, None)
    assert mesh["grade"] == "AAA" and "fidelity" not in mesh["failed_checks"]
    summary = bd.summary(result)
    assert summary["grade"] == "AAA" and summary["meaning"] == bd.GRADE_MEANING["AAA"]


def test_raw_doubled_linework_grades_a():
    data = box_views()
    data["views"]["front"].append(("TOP", "Outline", rect(0, 0, 1000, 800) + [0.4, 0.0]))
    raw = bd.grade(data, PASSPORT, PLAN, cleaned=False)
    assert raw["grade"] == "A" and "doubled_aa" in raw["failed_checks"]
    assert bd.grade(data, PASSPORT, PLAN)["grade"] == "AAA"


def test_open_plan_outline_is_not_aaa():
    for gap in (5.0, 300.0):  # a gap the loose tolerance bridges, and one that encloses nothing
        data = box_views()
        data["views"]["plan"] = [("TOP", "Outline", line([0, 0], [1000, 0], [1000, 500], [0, 500], [0, gap]))]
        result = bd.grade(data, PASSPORT, PLAN)
        assert result["grade"] == "AA" and "closed_plan" in result["failed_checks"], gap
        assert result["views"]["plan"]["closure"] < 0.5


def test_grading_needs_plan_front_and_side():
    data = box_views()
    del data["views"]["side"]
    with pytest.raises(ValueError, match="side"):
        bd.grade(data, PASSPORT, PLAN)


def test_simplify_drops_collinear_points_only():
    pts = np.column_stack([np.linspace(0, 100, 101), np.zeros(101)])
    assert len(bd.simplify(pts, 0.05)) == 2
    corner = np.vstack([pts, [[100, 50]]])
    out = bd.simplify(corner, 0.05)
    assert out.tolist() == [[0, 0], [100, 0], [100, 50]]
    arc = np.column_stack([np.cos(np.linspace(0, 1.5, 200)), np.sin(np.linspace(0, 1.5, 200))]) * 500
    simple = bd.simplify(arc, 0.05)
    assert 10 < len(simple) < 200
    # every original point stays within the tolerance of the simplified polyline
    dense, _, _ = bd.densify([("", "", simple)], 0.01)
    assert max(np.min(np.linalg.norm(dense - p, axis=1)) for p in arc[::7]) < 0.06


def test_layout_is_third_angle_and_aligned():
    drawn = {name: bd.clean(curves, 20) for name, curves in box_views()["views"].items()}
    curves, labels, boxes = bd.layout(drawn, 20, (5000.0, -200.0))
    gap = 20 * 20
    assert boxes["front"][:2] == [5000.0, -200.0]
    assert boxes["plan"][0] == boxes["front"][0] and boxes["plan"][2] == boxes["front"][2]  # same width, aligned
    assert boxes["plan"][1] == pytest.approx(boxes["front"][3] + gap)                       # above the front
    assert boxes["side"][0] == pytest.approx(boxes["front"][2] + gap)                       # right of the front
    assert boxes["side"][1] == boxes["front"][1] and boxes["side"][3] == boxes["front"][3]   # same height
    titles = {view: text for view, _, _, _, text in labels}
    assert titles == {"plan": "PLAN  1:20", "front": "FRONT ELEVATION  1:20", "side": "SIDE ELEVATION  1:20"}
    assert all(h == 50.0 for _, _, _, h, _ in labels)  # 2.5 mm lettering at 1:20
    assert all(y < boxes[v][1] for v, _, y, _, _ in labels)
    for _, view, pts in curves:
        x0, y0, x1, y1 = boxes[view]
        assert pts[:, 0].min() >= x0 - 1e-6 and pts[:, 0].max() <= x1 + 1e-6
        assert pts[:, 1].min() >= y0 - 1e-6 and pts[:, 1].max() <= y1 + 1e-6


def test_layout_places_back_and_axon_views():
    views = box_views()["views"]
    views["back"] = views["front"]
    views["axon"] = [("TOP", "Outline", rect(0, 0, 900, 700))]
    drawn = {name: bd.clean(curves, 50) for name, curves in views.items()}
    _, labels, boxes = bd.layout(drawn, 50, (0.0, 0.0))
    assert boxes["back"][0] > boxes["side"][2] + 1000  # widened: the side view is narrower than its title
    assert boxes["axon"][0] == pytest.approx(boxes["side"][0]) and boxes["axon"][1] == boxes["plan"][1]
    assert {text for *_, text in labels} >= {"AXONOMETRIC", "BACK ELEVATION  1:50"}


@pytest.mark.parametrize("width", [150.0, 450.0, 2400.0])
def test_view_titles_never_run_into_the_next_view(width):
    views = box_views(w=width, d=width / 2, h=800)["views"]
    views["back"] = views["front"]
    drawn = {name: bd.clean(curves, 20) for name, curves in views.items()}
    _, labels, boxes = bd.layout(drawn, 20, (0.0, 0.0))
    row = sorted((x, text) for view, x, y, h, text in labels if view in ("front", "side", "back"))
    for (x, text), (next_x, _) in zip(row, row[1:]):
        assert x + len(text) * bd.TITLE_CHAR_MM * 20 < next_x
    assert boxes["side"][0] - boxes["front"][2] >= 20 * 20


def test_bake_file_rows(tmp_path):
    curves = [("PROFILE", "plan", line([0, 0], [10.5, 0])), ("DETAIL", "front", line([0, 0], [0, 3]))]
    labels = [("plan", 0.0, -160.0, 50.0, "PLAN  1:20")]
    path = tmp_path / "bake.txt"
    bd.write_bake_file(path, curves, labels, 20)
    rows = [r.split("\t") for r in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0] == ["C", "PROFILE", "plan", "0.35", "0.000,0.000;10.500,0.000"]
    assert rows[1][:4] == ["C", "DETAIL", "front", "0.13"]
    assert rows[2] == ["T", "plan", "0.000", "-160.000", "50.000", "0.18", "PLAN  1:20"]


def test_scripts_fill_every_placeholder_and_escape_quotes():
    make2d = bd.make2d_script(r"C:\t\out.json", instance_id=" 1b0c ", asset_id='gen-"q"', views=["plan", "axon"])
    assert "@@" not in make2d and r'@"C:\t\out.json"' in make2d
    assert 'string asset = @"gen-""q""";' in make2d and 'string wanted = @"1b0c";' in make2d
    assert 'new string[] { "plan", "axon" }' in make2d
    with pytest.raises(ValueError):
        bd.make2d_script("o.json", views=["section"])
    assert "objectIds = new string[] {  };" in make2d  # no mesh objects: the block path
    guid = "9ccb65ce-0125-414e-b243-ea9b42617104"
    mesh = bd.make2d_script("o.json", object_ids=[guid, ""])
    assert f'new string[] {{ "{guid}" }};' in mesh and "@@" not in mesh
    with pytest.raises(ValueError):
        bd.make2d_script("o.json", object_ids=['x"); evil(); ("'])
    bake = bd.bake_script("in.txt", "r.json", "0" * 36, "gen-x", 50, z_mm=12.5, replace=False)
    assert "@@" not in bake and 'scale = @"1:50"' in bake and "if (false)" in bake and "12.5 * k" in bake
    assert set(bd.PLOT_WEIGHTS) == set(bd.SCALES)


# --- the MCP tool, against a fake bridge -----------------------------------------------------

def load_server_module():
    os.environ["RHINO_MCP_GENERATED_ASSET_DIR"] = str(LIBRARY)
    os.environ["RHINO_MCP_STATE_DB"] = tempfile.mktemp(suffix=".sqlite3")
    spec = importlib.util.spec_from_file_location("almond_server_block_drawing_test",
                                                  REPO / "almond_mcp" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def chair_export():
    """A Make2D export shaped like the dining chair's (its measured passport size)."""
    from almond_mcp import exchange
    dims = exchange.load_contract(LIBRARY / "models" / "gen-dining-chair-1.almond.json")["passport"]["dimensions_mm"]
    w, d, h = dims["width"], dims["depth"], dims["height"]
    data = box_views(w, d, h)
    as_json = {name: {"curves": [[role, kind, *pts.ravel().tolist()] for role, kind, pts in curves]}
               for name, curves in data["views"].items()}
    return {"asset": "gen-dining-chair-1", "instance": "6f1c2a7e-0000-4000-8000-000000000001", "parts": 9,
            "subd": 0, "bbox_mm": [-w / 2, -d / 2, 0, w / 2, d / 2, h], "views": as_json}


class FakeBridge:
    def __init__(self, make2d_reply=None):
        self.scripts = []
        self.make2d_reply = make2d_reply
        self.bake_rows = None

    def __call__(self, payload, timeout=60.0):
        request = json.loads(payload)
        script = request["script"]
        self.scripts.append(script)
        if "Almond block drawing, step 1" in script:
            if self.make2d_reply:
                return json.dumps(self.make2d_reply)
            out = re.search(r'File\.WriteAllText\(@"([^"]+)"', script).group(1)
            Path(out).write_text(json.dumps(chair_export()), encoding="utf-8")
        else:
            source = re.search(r'ReadAllLines\(@"([^"]+)"', script).group(1)
            self.bake_rows = Path(source).read_text(encoding="utf-8").splitlines()
            report = re.search(r'File\.WriteAllText\(@"([^"]+)"', script).group(1)
            Path(report).write_text(json.dumps({"curves": sum(r.startswith("C") for r in self.bake_rows),
                                                "texts": 3, "groups": 3, "replaced": 0}), encoding="utf-8")
        return json.dumps({"status": "success", "guids": []})


def test_draw_clean_block_runs_make2d_cleans_grades_and_bakes():
    server = load_server_module()
    bridge = FakeBridge()
    server._send_and_receive = bridge
    reply = json.loads(server.draw_clean_block(asset_id="gen-dining-chair-1"))
    assert reply["status"] == "success", reply
    assert len(bridge.scripts) == 2
    assert reply["instance_id"] == chair_export()["instance"]
    assert reply["grade"]["grade"] == "AAA" and reply["grade"]["scale"] == "1:20"
    assert set(reply["views"]) == {"plan", "front", "side"}
    assert reply["views"]["front"]["curves"]["PROFILE"] >= 1
    assert reply["plot_weights_mm"]["PROFILE"] == 0.35
    # default placement: front elevation 1 m right of the block, at its base
    bbox = chair_export()["bbox_mm"]
    assert reply["views"]["front"]["box_mm"][:2] == [round(bbox[3] + 1000, 1), round(bbox[1], 1)]
    assert sum(r.startswith("T\t") for r in bridge.bake_rows) == 3
    assert 'string instance = @"6f1c2a7e-0000-4000-8000-000000000001"' in bridge.scripts[1]
    assert "if (true)" in bridge.scripts[1]  # replace the earlier drawing
    leftovers = list(Path(tempfile.gettempdir()).glob("almond_block_drawing_*"))
    assert leftovers == []


def test_draw_clean_block_without_the_side_view_is_not_graded():
    server = load_server_module()
    server._send_and_receive = FakeBridge()
    reply = json.loads(server.draw_clean_block(instance_id="6f1c2a7e-0000-4000-8000-000000000001",
                                               views=["plan", "front"], scale=50, x_mm=0, y_mm=0))
    assert reply["status"] == "success" and reply["grade"] is None
    assert reply["views"]["front"]["box_mm"][:2] == [0.0, 0.0]
    assert reply["plot_weights_mm"]["PROFILE"] == 0.25


def test_draw_clean_block_reports_rhino_refusals_and_bad_arguments():
    server = load_server_module()
    bridge = FakeBridge(make2d_reply={"status": "runtime_error",
                                      "message": "2 selected clean blocks match (a, b); pass instance_id."})
    server._send_and_receive = bridge
    reply = json.loads(server.draw_clean_block())
    assert reply["status"] == "error" and "pass instance_id" in reply["message"]
    assert len(bridge.scripts) == 1  # nothing baked
    sent = []
    server._send_and_receive = lambda *a, **k: sent.append(a) or "{}"
    assert json.loads(server.draw_clean_block(views=["section"]))["status"] == "error"
    assert json.loads(server.draw_clean_block(views=["plan", "plan"]))["status"] == "error"
    assert json.loads(server.draw_clean_block(scale=30))["status"] == "error"
    assert json.loads(server.draw_clean_block(x_mm=float("nan")))["status"] == "error"
    assert sent == []
