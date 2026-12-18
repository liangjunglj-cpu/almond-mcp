"""The 3D-print tool-path viewer of the panel: the page reads what the engine writes, the bridge sends it whole
and no larger than the page takes, and the pattern picker draws every pattern the engine knows."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_print_3d import box, job_of, tube  # noqa: E402

from almond_mcp.manufacture import infill  # noqa: E402
from almond_mcp.manufacture import print_3d as pr  # noqa: E402
from almond_mcp.manufacture import timeline as tl  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "almond_mcp" / "library_ui"
BRIDGE = ROOT / "RhinoAlmondBridge"
NODE = shutil.which("node")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_pattern_thumbnails_are_current_and_cover_every_pattern():
    sys.path.insert(0, str(ROOT / "tools"))
    import build_infill_thumbnails as thumbs
    # the same lines, to the last digit's rounding: GEOS and NumPy round the odd point differently on macOS
    saved, built = _read(UI / "print-infill.svg").replace("\r\n", "\n"), thumbs.build()
    number = r"-?\d+(?:\.\d+)?"
    assert re.sub(number, "#", saved) == re.sub(number, "#", built), "run tools/build_infill_thumbnails.py"
    a, b = (np.array([float(x) for x in re.findall(number, s)]) for s in (saved, built))
    assert np.abs(a - b).max() <= 0.011, "run tools/build_infill_thumbnails.py"
    symbols = set(re.findall(r'<symbol id="pat-([a-z0-9_]+)"', _read(UI / "print-infill.svg")))
    assert symbols == set(infill.PATTERNS)
    # the page's options are the bridge's names; the picker turns each into its symbol the way print-viewer.js does
    options = re.findall(r'<option value="(\w+)"', re.search(r'<select id="mk-print-pattern">(.*?)</select>',
                                                              _read(UI / "index.html")).group(1))
    symbol = lambda v: re.sub(r"([0-9])([A-Z])", r"\1_\2", re.sub(r"([a-z])([A-Z0-9])", r"\1_\2", v)).lower().replace(   # noqa: E731
        "honeycomb_3_d", "honeycomb_3d")
    assert {symbol(v) for v in options} == symbols
    assert {pr.settings(infill_pattern=v).infill_pattern for v in options} == set(infill.PATTERNS)
    assert ".replace('honeycomb_3_d', 'honeycomb_3d')" in _read(UI / "print-viewer.js")


def test_the_viewer_is_on_the_print_tab_only():
    html = _read(UI / "index.html")
    assert '<script type="module" src="/print-viewer.js"></script>' in html and 'href="/print-viewer.css"' in html
    pane = re.search(r'<section id="mpane-print".*?</section>', html, flags=re.S).group(0)
    for needed in ('id="mk-print-viewer"', 'id="mk-print-patterns"', 'id="mk-print-gcode"', "EXPERIMENTAL",
                   "Bambu Studio", "never sends anything to a printer"):
        assert needed in pane, needed
    assert "writes no machine code" not in html
    # the G-code box starts clear
    assert re.search(r'<input id="mk-print-gcode" type="checkbox">', pane)
    script = _read(UI / "print-viewer.js")
    assert "import " in script and "from './print-timeline.mjs'" in script
    assert not re.search(r"\bfetch\(|XMLHttpRequest|new WebSocket", script), "the viewer takes its timeline from the panel only"
    for name in ("print-viewer.js", "print-viewer.css", "print-timeline.mjs", "print-infill.svg"):
        assert f'"{name}"' in _read(ROOT / "tools" / "verify_release.py"), name


def test_the_bridge_and_the_page_agree_on_the_timeline_limits():
    panel = _read(BRIDGE / "ManufacturePanel.cs")
    module = _read(UI / "print-timeline.mjs")
    assert f'TimelineFile = "{tl.NAME}"' in panel
    cs_max = re.search(r"MaxTimelineBytes = (\d+) \* (\d+) \* (\d+);", panel).groups()
    js_max = re.search(r"MAX_BYTES = (\d+) \* (\d+) \* (\d+);", module).groups()
    assert cs_max == js_max
    chunk = eval(re.search(r"TimelineChunk = ([\d *]+);", panel).group(1))       # noqa: S307 - a constant product
    parts = int(re.search(r"MAX_PARTS = (\d+);", module).group(1))
    assert chunk * parts >= int(cs_max[0]) * int(cs_max[1]) * int(cs_max[2])          # the largest file fits the pieces
    assert "'A'" in panel and "'L'" in panel and "'M'" in panel and "'T'" in panel and tl.MAGIC == b"ALMT"
    workspace = _read(BRIDGE / "ManufactureWorkspace.cs")
    # the one file of that name in the folder the engine just wrote, size-checked before it is read
    assert "Path.Combine(folder, ManufacturePanel.TimelineFile)" in workspace
    assert workspace.index("file.Length <= ManufacturePanel.MaxTimelineBytes") < workspace.index("File.ReadAllBytes")
    # the action list of the panel keeps its exact match, now with show_upto
    assert '/manufacture/(laser|print|clear|show|show_upto|open_folder)$"' in _read(BRIDGE / "LibraryPanel.cs")
    # the engine's own budget keeps the file well inside the limit
    assert 16 + 4096 + 11 * tl.POINTS < int(cs_max[0]) * int(cs_max[1]) * int(cs_max[2])


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_the_page_reads_a_timeline_the_engine_wrote(tmp_path):
    job = job_of(tube(10, 7, 6), box(-14, -2, 6, 14, 2, 8), supports="normal", infill_pattern="honeycomb")
    made = tl.write_timeline(job, tmp_path / tl.NAME)
    data = tl.read_timeline(tmp_path / tl.NAME)
    probe = made["points"] // 2
    expect = {"points": made["points"], "model_s": float(data["t"][-1]), "layers": len(job.layers), "probe": probe,
              "x": float(data["x"][probe]), "y": float(data["y"][probe])}
    env = {**os.environ, "ALMOND_TIMELINE_FILE": str(tmp_path / tl.NAME), "ALMOND_TIMELINE_EXPECT": json.dumps(expect)}
    run = subprocess.run([NODE, "--test", "--test-name-pattern=engine-written", str(ROOT / "tests" / "print_viewer.test.mjs")],
                         capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    assert re.search(r"pass 1\b", run.stdout) and not re.search(r"skipped [1-9]", run.stdout), run.stdout


def test_the_shaders_use_no_glsl_reserved_words():
    """WebGL refuses a shader that names a variable with a word GLSL ES keeps for later (``half`` did once)."""
    script = _read(UI / "print-viewer.js")
    shaders = re.findall(r"`(#version 300 es.*?)`", script, flags=re.S)
    assert len(shaders) == 4
    reserved = ("half", "fixed", "input", "output", "filter", "sizeof", "cast", "namespace", "using", "long", "short",
                "double", "hvec2", "hvec3", "hvec4", "dvec2", "dvec3", "dvec4", "fvec2", "fvec3", "fvec4", "superp",
                "unsigned", "goto", "inline", "noinline", "volatile", "public", "static", "extern", "external",
                "interface", "class", "union", "enum", "typedef", "template", "this", "packed", "asm", "common",
                "partition", "active", "resource", "sample", "attribute", "varying", "texture2D")
    for shader in shaders:
        words = set(re.findall(r"\b[A-Za-z_]\w*\b", re.sub(r"//[^\n]*", "", shader)))
        assert not words & set(reserved), sorted(words & set(reserved))
