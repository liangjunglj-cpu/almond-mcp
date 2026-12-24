"""3D print: the sparse-infill patterns, the timeline of the panel's viewer, and the experimental G-code."""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box as square

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_print_3d import FakeRhino, box, job_of, tube  # noqa: E402

from almond_mcp.manufacture import gcode as gc  # noqa: E402
from almond_mcp.manufacture import infill as fi  # noqa: E402
from almond_mcp.manufacture import print_3d as pr  # noqa: E402
from almond_mcp.manufacture import timeline as tl  # noqa: E402

W = 0.45


def line_per_area(pattern: str, density: float, region=square(40, 40, 200, 200), samples: int = 16) -> float:
    """Line laid per mm2, as a share of what the density asks for, averaged over one cell height."""
    step = fi.spacing(pattern, W, density)
    zs = np.linspace(0.0, 2 * step, samples, endpoint=False) + 3.0
    total = 0.0
    for layer, z in enumerate(zs):
        paths = fi.paths(pattern, region, W, density, layer, z, centre=(128.0, 128.0))
        total += sum(float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in paths)
    return total / samples * W / region.area / density


@pytest.mark.parametrize("pattern", fi.UNIFORM)
@pytest.mark.parametrize("density", (0.1, 0.25))
def test_every_pattern_lays_the_line_its_density_asks_for(pattern, density):
    share = line_per_area(pattern, density)
    if pattern in ("rectilinear", "aligned_rectilinear"):
        assert 1.0 <= share <= 1.12, share              # plus the joins along the edge
    else:
        assert share == pytest.approx(1.0, abs=0.05), share


def test_adaptive_cubic_is_dense_near_the_walls_and_sparse_inside():
    share = line_per_area("adaptive_cubic", 0.15)
    assert 0.5 < share < 0.95
    dense = square(100, 100, 120, 120)
    region = square(70, 70, 150, 150)
    plain = sum(len(p) for p in fi.paths("adaptive_cubic", region, W, 0.15, 3, 3.0))
    under = sum(len(p) for p in fi.paths("adaptive_cubic", region, W, 0.15, 3, 3.0, dense=dense))
    assert under > plain


def test_patterns_that_turn_and_move_with_the_layers():
    region = square(0, 0, 40, 40)
    first, second = (fi.paths("cubic", region, W, 0.2, k, z) for k, z in ((0, 1.0), (1, 1.2)))
    assert not np.allclose(first[0], second[0]), "cubic moves with z"
    # honeycomb: the same cells every layer, the waves turned 60 degrees about a cell centre
    for k in (0, 1, 2):
        step = np.concatenate([np.diff(p, axis=0) for p in fi.paths("honeycomb", region, W, 0.2, k, 0.0)])
        angle = np.round(np.degrees(np.arctan2(step[:, 1], step[:, 0])) % 180).astype(int) % 180
        length = np.hypot(step[:, 0], step[:, 1])
        assert length[np.isin(angle, (0, 60, 120))].sum() > 0.97 * length.sum(), k   # only the cut ends differ
    # aligned rectilinear keeps its grid, rectilinear moves it every second pair of layers
    assert np.allclose(np.concatenate(fi.paths("aligned_rectilinear", region, W, 0.2, 0, 0)),
                       np.concatenate(fi.paths("aligned_rectilinear", region, W, 0.2, 2, 0)))
    assert not np.allclose(np.concatenate(fi.paths("rectilinear", region, W, 0.2, 0, 0))[:5],
                           np.concatenate(fi.paths("rectilinear", region, W, 0.2, 2, 0))[:5])
    # the spirals are about the bed centre, the Hilbert curve on the bed grid: layers stack
    for pattern in ("archimedean_chords", "octagram_spiral", "hilbert_curve", "concentric"):
        assert np.allclose(np.concatenate(fi.paths(pattern, region, W, 0.2, 0, 0, centre=(20, 20))),
                           np.concatenate(fi.paths(pattern, region, W, 0.2, 5, 1, centre=(20, 20)))), pattern


def test_the_hilbert_curve_visits_every_cell_once_in_unit_steps():
    cells = fi._hilbert(4)
    assert len({tuple(c) for c in cells}) == 256
    assert np.all(np.abs(np.diff(cells, axis=0)).sum(axis=1) == 1)


def test_pattern_names_and_their_other_spellings():
    for name, expected in (("Lines", "line"), ("3D honeycomb", "honeycomb_3d"), ("Honeycomb3D", "honeycomb_3d"),
                           ("AlignedRectilinear", "aligned_rectilinear"), ("tri-hexagon", "tri_hexagon"),
                           ("Hilbert curve", "hilbert_curve"), ("gyroid", "gyroid")):
        assert pr.settings(infill_pattern=name).infill_pattern == expected
    with pytest.raises(ValueError):
        pr.settings(infill_pattern="voronoi")
    assert set(fi.LABELS) == set(fi.PATTERNS) and len(fi.PATTERNS) == 17


def test_lightning_holds_up_the_top_only():
    job = job_of(box(0, 0, 0, 40, 40, 16), infill_pattern="lightning", infill_percent=20)
    sparse = [sum(float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in layer.paths.get(pr.SPARSE, []))
              for layer in job.layers]
    tops = [k for k, layer in enumerate(job.layers) if pr.SOLID in layer.paths and k > 10]
    below = tops[0] - 1
    assert sparse[below] > 0 and sparse[3] < sparse[below], "it narrows going down"
    plain = job_of(box(0, 0, 0, 40, 40, 16), infill_pattern="grid", infill_percent=20)
    assert pr.summary(job)["filament_use"]["grams"] < pr.summary(plain)["filament_use"]["grams"]
    open_top = job_of(box(0, 0, 0, 40, 40, 16), infill_pattern="lightning", top_layers=0)
    assert not any(pr.SPARSE in layer.paths for layer in open_top.layers), "nothing to hold up, no infill"


# --- the timeline -------------------------------------------------------------------------------

def test_the_timeline_plays_the_estimate(tmp_path):
    job = job_of(tube(12, 9, 8), box(-16, -2, 8, 16, 2, 10), infill_pattern="gyroid", supports="normal")
    made = tl.write_timeline(job, tmp_path / tl.NAME)
    data = tl.read_timeline(tmp_path / tl.NAME)
    header, t = data["header"], data["t"]
    assert made["points"] == header["points"] == len(t) > 1000 and made["thinned_mm"] == 0
    assert np.all(np.diff(t) >= -1e-3), "time only goes forward"
    assert t[-1] == pytest.approx(job.totals["model_s"], rel=1e-4)
    assert header["model_s"] == pytest.approx(job.totals["model_s"], abs=0.01)
    assert len(header["layers"]) == len(job.layers)
    for k, (z, height, start, end, first, count) in enumerate(header["layers"]):
        assert z == pytest.approx(job.layers[k].z) and start <= end
        if count:
            assert set(data["layer"][first:first + count]) == {k} and data["start"][first]
            assert start <= t[first] and t[first + count - 1] <= end + 1e-3
    assert [f[0] for f in header["features"]] == list(pr.FEATURE_NAMES)
    assert all(re.fullmatch(r"#[0-9a-f]{6}", f[1]) for f in header["features"])
    # every point is on its path to a few thousandths of a millimetre, in the plan's order
    every = np.concatenate([block.points for step in pr.plan(job) for block in step.blocks])
    assert np.abs(every[:, 0] - data["x"]).max() < 0.01 and np.abs(every[:, 1] - data["y"]).max() < 0.01
    assert {pr.OUTER, pr.INNER, pr.SPARSE, pr.SUPPORT} <= set(int(i) for i in np.unique(data["feature"]))
    assert data["retract"].sum() > 0 and not (data["retract"] & ~data["start"]).any()


def test_a_big_timeline_is_thinned_but_keeps_its_clock(tmp_path):
    job = job_of(box(0, 0, 0, 30, 30, 6), infill_pattern="gyroid")
    whole = tl.read_timeline(Path(tl.write_timeline(job, tmp_path / "a.bin")["file"]))
    thin = tl.write_timeline(job, tmp_path / "b.bin", budget=len(whole["t"]) // 3)
    small = tl.read_timeline(tmp_path / "b.bin")
    assert thin["points"] <= len(whole["t"]) // 3 and thin["thinned_mm"] > 0
    assert small["header"]["thinned_mm"] == thin["thinned_mm"]
    assert small["t"][-1] == pytest.approx(whole["t"][-1], rel=1e-6)
    assert small["start"].sum() == whole["start"].sum(), "every path keeps its ends"
    assert sum(row[5] for row in small["header"]["layers"]) == thin["points"]


# --- G-code ---------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def printed():
    return job_of(tube(12, 9, 10), box(-16, -2, 10, 16, 2, 12), supports="normal", filament="PETG")


@pytest.mark.parametrize("flavour", gc.FLAVOURS)
def test_gcode_is_read_back_and_agrees_with_the_estimate(tmp_path, printed, flavour):
    made = gc.write_gcode(printed, tmp_path / "a.gcode", flavour)
    check = gc.validate_gcode(tmp_path / "a.gcode", printed)
    assert check["ok"], check["problems"]
    assert check["filament_mm"] == pytest.approx(printed.totals["filament_m"] * 1000, rel=0.005)
    assert check["time_off"] < 0.1 and check["max_nozzle_c"] == 240 and check["max_bed_c"] == 70
    text = (tmp_path / "a.gcode").read_text(encoding="utf-8")
    assert made["flavour"] == flavour and "EXPERIMENTAL" in text.splitlines()[1]
    assert len(re.findall(r"^;LAYER:\d+$", text, flags=re.M)) == len(printed.layers)
    assert set(re.findall(r"^;TYPE:(.+)$", text, flags=re.M)) >= {"Outer wall", "Inner wall", "Support", "Purge", "End"}
    assert "M83" in text and "G28" in text and "M82" not in text
    assert ("SET_VELOCITY_LIMIT ACCEL=" in text) == (flavour == "klipper") and ("M204 S" in text) == (flavour == "marlin")
    fans = re.findall(r"^M106 S(\d+)", text, flags=re.M)
    assert fans and int(fans[0]) == gc.FAN["petg"]
    assert text.index("M106") > text.index(";LAYER:1\n"), "no fan on the first layer"


def test_gcode_reading_catches_what_would_harm_a_printer(tmp_path, printed):
    gc.write_gcode(printed, tmp_path / "a.gcode")
    good = (tmp_path / "a.gcode").read_text(encoding="utf-8")
    for change, said in (
        (lambda s: s.replace(";LAYER:3\n", ";LAYER:3\nG1 Z-0.5\n", 1), "outside 0"),
        (lambda s: s.replace(";LAYER:3\n", ";LAYER:3\nG0 X900 Y10\n", 1), "outside the"),
        (lambda s: s.replace("M109 S240", "M109 S300"), "above the"),
        (lambda s: s.replace(";LAYER:3\n", ";LAYER:3\nG1 E-5 F1800\n", 1), "pulled back"),
        (lambda s: s.replace("M83 ; relative extrusion\n", ""), "before M83"),
        (lambda s: re.sub(r"E(\d+\.\d+)\n", lambda m: f"E{float(m.group(1)) * 1.5:.5f}\n", s), "filament extruded"),
        (lambda s: s.replace("G28 ; home\n", ""), "before homing"),
    ):
        (tmp_path / "b.gcode").write_text(change(good), encoding="utf-8")
        check = gc.validate_gcode(tmp_path / "b.gcode", printed)
        assert not check["ok"] and any(said in p for p in check["problems"]), (said, check["problems"])


def test_no_gcode_for_a_model_larger_than_the_bed(tmp_path):
    job = job_of(box(0, 0, 0, 200, 10, 2), printer="A1mini")
    with pytest.raises(ValueError, match="larger than"):
        gc.write_gcode(job, tmp_path / "a.gcode")
    with pytest.raises(ValueError, match="flavour"):
        gc.write_gcode(job_of(box(0, 0, 0, 5, 5, 2)), tmp_path / "a.gcode", "bambu")
    written = {}
    files = pr.write_files(job, tmp_path / "out", gcode=True, written=written)
    assert not written["gcode"]["written"] and not any(f.endswith(".gcode") for f in files)
    assert any("larger than" in f["fix"] for f in job.flags)


def test_prepare_3d_print_writes_gcode_only_when_asked(tmp_path):
    from test_print_3d import load_server_module
    server = load_server_module()
    server._send_and_receive = FakeRhino(box(0, 0, 0, 10, 10, 6))
    reply = json.loads(server.prepare_3d_print(output_dir=str(tmp_path), gcode=True, gcode_flavour="Klipper",
                                               infill_pattern="honeycomb", add_to_rhino=False))
    assert reply["status"] == "success", reply
    assert reply["gcode"]["written"] and reply["gcode"]["checked"] and reply["gcode"]["flavour"] == "klipper"
    assert "experimental" in reply["next_step"].lower() and reply["settings"]["infill_pattern"] == "honeycomb"
    assert (tmp_path / "almond_print.gcode").exists()
    report = json.loads((tmp_path / "print_report.json").read_text(encoding="utf-8"))
    assert report["gcode"]["checked"]
    bad = json.loads(server.prepare_3d_print(gcode=True, gcode_flavour="bambu"))
    assert bad["status"] == "error" and "gcode_flavour" in bad["message"]
    assert "gcode" in pr._REQUEST and "gcode_flavour" in pr._REQUEST
    assert math.isfinite(reply["time"]["total_s"])
