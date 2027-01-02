"""The Wind workspace of the Almond panel: the page, what the panel lets it ask, and the engine agree."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("numba")
from almond_mcp.environment.wind import abl, domain as D, engine, run as R  # noqa: E402
from test_manufacture_panel import _page, _read  # noqa: E402
from test_wind import _export_of, box  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UI, BRIDGE = ROOT / "almond_mcp" / "library_ui", ROOT / "RhinoAlmondBridge"
HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")
needs_host = pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")

# request key -> the control of the page that sets it
CONTROLS = {"speed": "wd-speed", "direction": "wd-direction", "terrain": "wd-terrain", "scope": "wd-scope",
            "resolution": "wd-resolution", "display": "wd-display", "margins": "wd-margins",
            "pedestrian_height": "wd-height", "reference": "wd-reference", "reference_height": "wd-ref-height"}
ASKED = {"speed": 5, "direction": 225, "terrain": "III", "scope": "visible", "resolution": "preview", "display": "ratio",
         "margins": "compact", "pedestrian_height": 1.5, "reference": "station", "reference_height": 10}


def _cs_list(name: str) -> list:
    return re.findall(r'"([^"]+)"', re.search(r"string\[\] %s = \{([^}]*)\}" % name, _read(BRIDGE / "WindPanel.cs")).group(1))


# --- the page ---------------------------------------------------------------------------------------------

def test_home_and_navigation_reach_the_workspace():
    html, app = _read(UI / "index.html"), _read(UI / "app.js")
    assert re.search(r'<a class="workspace-card" href="#wind"><span class="workspace-number">05</span>', html)
    assert '<section id="wind-page" class="analysis-page env-page wind-page" hidden>' in html
    assert '<script type="module" src="/wind.js"></script>' in html and 'href="/wind.css"' in html
    assert "'wind'" in re.search(r"const PAGES = \[([^\]]+)\]", app).group(1)
    environment = html[html.index('id="environment-page"'):html.index('id="wind-page"')]
    assert 'href="#wind"' in environment                                       # also reached from Environment
    assert 'page!="wind"' in _read(BRIDGE / "LibraryPanel.cs")
    assert '"AlmondWind"' in _read(BRIDGE / "WindWorkspace.cs")
    for name in ("wind.js", "wind-view.mjs", "wind.css"):
        assert (UI / name).is_file() and f'"{name}"' in _read(ROOT / "tools" / "verify_release.py")


def test_the_page_says_beta_and_what_it_is_not():
    html = _read(UI / "index.html")
    page = html[html.index('id="wind-page"'):html.index('id="manufacture-page"')]
    assert "(BETA)" in page and "not a wind-comfort assessment" in page and "does not replace a wind-tunnel test" in page


def test_every_control_the_script_uses_exists():
    page, script = _page(), _read(UI / "wind.js")
    used = set(re.findall(r"'(wd-[a-z-]+[a-z])'", script))
    assert len(used) > 25 and not used - page.ids, sorted(used - page.ids)
    settings = script[script.index("function settings()"):script.index("function ready()")]
    assert set(re.findall(r"(\w+):", settings)) == set(CONTROLS) == set(ASKED)


def test_routes_sent_allowed_and_handled_are_the_same():
    sent = set(re.findall(r'data-wind="(\w+)"', _read(UI / "index.html"))) | {"hello"}
    allowed = set(re.search(r"/wind/\(([^)]+)\)\$", _read(BRIDGE / "LibraryPanel.cs")).group(1).split("|"))
    workspace = _read(BRIDGE / "WindWorkspace.cs")
    handled = set(re.findall(r'case "(\w+)":', workspace)) | set(re.findall(r'action == "(\w+)"', workspace))
    assert sent == allowed == handled


def test_the_page_asks_rhino_only_once_it_takes_requests():
    script = _read(UI / "wind.js")
    assert "rhinoReady&&!greeted" in script and "addEventListener('almond-rhino-ready'" in script
    assert script.count("request('hello')") == 1 and "addEventListener('load'" not in script


def test_choices_and_start_values_are_the_engines():
    controls = _page().controls
    lists = {"terrain": ("Terrains", abl.TERRAIN), "resolution": ("Resolutions", ("preview", "standard", "fine")),
             "margins": ("Margins", D.MARGINS), "display": ("Displays", ("ratio", "speed")),
             "reference": ("References", ("station", "site")), "scope": ("Scopes", ("visible", "selected"))}
    for key, (name, known) in lists.items():
        allowed = _cs_list(name)
        assert set(controls[CONTROLS[key]]["options"]) <= set(allowed) == set(known), key
        assert controls[CONTROLS[key]]["value"] == ASKED[key], key
    for resolution in controls["wd-resolution"]["options"]:
        assert R.budget(resolution, "numba", None) > 0
    for key in ("speed", "pedestrian_height", "reference_height"):
        control = controls[CONTROLS[key]]
        low, high = re.search(r'"%s", ([\d.]+), ([\d.]+),' % key, _read(BRIDGE / "WindPanel.cs")).groups()
        page = re.search(r"'%s':\['[^']+',([\d.]+),([\d.]+)\]" % CONTROLS[key], _read(UI / "wind.js")).groups()
        assert (float(page[0]), float(page[1]), float(control["value"])) == (float(low), float(high), ASKED[key])
    for name in ("wd-speed", "wd-exact", "wd-height", "wd-ref-height"):
        assert controls[name]["type"] == "text", "a number field drops a decimal comma while typing: 22,5 becomes 225"


def test_warnings_name_settings_as_the_page_does():
    """The engine's own warnings say margins='guideline'; every such phrase has its name on the page."""
    phrases = set(re.findall(r"\w+='\w+'", _read(ROOT / "almond_mcp" / "environment" / "wind" / "study.py").split("warnings = []")[1]
                             .split("level =")[0]))
    table = _read(UI / "wind-view.mjs").split("ON_THE_PAGE = {")[1].split("};")[0]
    assert phrases and all(p in table for p in phrases)
    html = _read(UI / "index.html")
    for label in ("Advanced", "Space around the site", "As the guidelines ask", "Detail", "Fine"):
        assert label in table and label in html


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not available")
def test_what_the_page_shows():
    run = subprocess.run([shutil.which("node"), "--test", str(ROOT / "tests" / "wind_view.test.mjs")], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr


# --- the panel's checks (the bridge's own code) -----------------------------------------------------------

def _panel(tmp_path, check: str, payload: dict):
    (tmp_path / "in.json").write_text(json.dumps(payload), encoding="utf-8")
    run = subprocess.run([HOST, "--wind-panel", check, str(tmp_path / "in.json")], capture_output=True, timeout=60)
    assert run.returncode == 0, run.stderr.decode("utf-8", "replace")
    return json.loads(run.stdout.decode("utf-8"))


@needs_host
def test_panel_checks_what_the_page_asks_for(tmp_path):
    req = _panel(tmp_path, "study", {**ASKED, "direction": 360, "export_path": "C:/secret.json", "backend": "numba"})
    assert req == {"wind": {"speed": 5.0, "direction": 0.0, "reference": "station", "reference_height": 10.0, "terrain": "III"},
                   "resolution": "preview", "margins": "compact", "pedestrian_height": 1.5, "display": "ratio"}
    D.Wind(**req["wind"]).validate()                       # the engine takes it as it is
    assert _panel(tmp_path, "study", {"speed": 4, "direction": 10})["wind"]["terrain"] == "III"
    for wrong, says in (({"speed": None}, "missing"), ({"speed": 500}, "from 0.5 to 60"), ({"speed": "5"}, "number"),
                        ({"direction": -1}, "from 0 to 360"), ({"terrain": "V"}, "surroundings"), ({"resolution": 3}, "detail"),
                        ({"margins": "none"}, "space"), ({"display": "gust"}, "show"), ({"pedestrian_height": 0}, "Height")):
        assert says in _panel(tmp_path, "study", {**ASKED, **wrong})["error"], wrong
    assert _panel(tmp_path, "scope", {"scope": "selected"}) == "selected"
    assert "error" in _panel(tmp_path, "scope", {"scope": "everything"})


@needs_host
def test_panel_takes_only_wind_runs_and_metrics(tmp_path):
    assert _panel(tmp_path, "run_id", {"run_id": "wind-20270101-232636-be31bd"}) == "wind-20270101-232636-be31bd"
    for wrong in ("", "..\\..\\x", "daylight-20270101-232636-be31bd", "wind-20270101-232636-be31bd\n", None, 3):
        assert "error" in _panel(tmp_path, "run_id", {"run_id": wrong}), wrong
    assert _panel(tmp_path, "metric", {"display": "speed"}) == "wind_speed"
    assert "error" in _panel(tmp_path, "metric", {"display": "cells"})


@needs_host
def test_panel_tells_the_page_only_what_it_shows(tmp_path):
    told = _panel(tmp_path, "result", {"result": {"run_id": "r", "headline": {"max_ratio": 2}, "display": "speed", "vmax": 6,
                                                  "run_dir": r"C:\Users\someone\runs\r", "images": [r"C:\Users\someone\a.png"],
                                                  "confidence": {"level": "medium", "limits": ["One wind."]}}})
    assert told == {"kind": "result", "run_id": "r", "headline": {"max_ratio": 2}, "display": "speed", "vmax": 6,
                    "limits": ["One wind."], "level": "medium"}
    assert _panel(tmp_path, "message", {"message": "ValueError: No geometry", "trace": "x"}) == "No geometry"


# --- the engine process -----------------------------------------------------------------------------------

@needs_host
def test_release_command_asks_for_the_wind_packages():
    def arguments(given):
        return subprocess.run([HOST, "--wind-arguments", given], capture_output=True, text=True, timeout=30).stdout.strip()
    assert arguments("almond-mcp@0.9.1 wind") == '--from "almond-mcp[wind]==0.9.1" almond-mcp wind'
    assert arguments("almond-mcp wind") == '--from "almond-mcp[wind]" almond-mcp wind'
    assert arguments("-m almond_mcp wind") == "-m almond_mcp wind"          # ALMOND_SOLVER_COMMAND: as it is
    assert re.search(r"^wind = \[", _read(ROOT / "pyproject.toml"), re.M)


def _run_request(tmp_path, flow: float) -> dict:
    return {"protocol": 1, "action": "run", "export": _export_of([box(-8, -8, 8, 8, 24)]), "backend": "numba", "dx": 4.0,
            "wind": {"speed": 5, "direction": 270, "reference": "site"}, "max_flow_throughs": flow,
            "frames_dir": str(tmp_path / "f"), "stop_on_eof": True}


def test_engine_runs_and_ends_while_the_caller_keeps_stdin_open(tmp_path):
    """As Rhino does: the pipe stays open for a "stop". A reader waiting on the process's own stdin made every
    native library wait as it loaded (Windows), so the run did not start before the pipe closed."""
    with subprocess.Popen([sys.executable, "-m", "almond_mcp", "wind"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={**os.environ, "ALMOND_ENV_RUNS_DIR": str(tmp_path / "runs")}) as p:
        late = threading.Timer(90, p.kill)
        late.start()
        try:
            p.stdin.write((json.dumps(_run_request(tmp_path, 0.2)) + "\n").encode("utf-8"))
            p.stdin.flush()
            steps = [json.loads(x) for x in p.stdout]        # to the end of the process, with stdin still open
            assert p.wait(10) == 0
        finally:
            late.cancel()
            p.kill()
    assert steps[0]["step"] == "started" and steps[-1]["status"] == "success"
    assert sum(s["step"] == "done" for s in steps) == 1


@needs_host
def test_panel_stops_a_run_and_keeps_the_result(tmp_path):
    """WindEngine (the bridge's own code) with the real engine: stop once it averages, one answer, a result."""
    (tmp_path / "in.json").write_text(json.dumps(_run_request(tmp_path, 50.0)), encoding="utf-8")
    run = subprocess.run([HOST, "--wind", str(tmp_path / "in.json"), "averaging"], capture_output=True, timeout=110,
                         env={**os.environ, "ALMOND_ENV_RUNS_DIR": str(tmp_path / "runs"),
                              "ALMOND_SOLVER_COMMAND": f'"{sys.executable}" -m almond_mcp'})
    assert run.returncode == 0, run.stdout.decode("utf-8", "replace")[-600:]          # 0: exactly one answer
    steps = [json.loads(x) for x in run.stdout.decode("utf-8").splitlines()]
    assert steps[0]["step"] == "started" and steps[-1]["status"] == "success"
    assert steps[-1]["result"]["performance"]["state"] == "stopped"
    assert any("provisional" in w for w in steps[-1]["result"]["warnings"])


@needs_host
def test_panel_answers_once_when_the_engine_fails(tmp_path):
    (tmp_path / "in.json").write_text(json.dumps({"action": "plan", "export": {"objects": []},
                                                  "wind": {"speed": 5, "direction": 0}}), encoding="utf-8")
    for command, says in ((f'"{sys.executable}" -m almond_mcp', "no solids"), (f'"{sys.executable}" -c pass', "")):
        run = subprocess.run([HOST, "--wind", str(tmp_path / "in.json")], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                             env={**os.environ, "ALMOND_SOLVER_COMMAND": command})
        last = json.loads(run.stdout.decode("utf-8").splitlines()[-1])
        assert run.returncode == 0 and last["status"] == "error" and last["message"] and says in last["message"], last


@needs_host
@pytest.mark.parametrize("objects", [5, 2000])
def test_stop_returns_at_once_while_the_solver_downloads(tmp_path, objects):
    """uvx does not read its input while it downloads, so a request with many objects fills the pipe. Stop is called on
    Rhino's own thread: waiting for that pipe froze Rhino until the download ended."""
    (tmp_path / "in.json").write_text(json.dumps({"action": "plan", "terrain_guids": ["0" * 36] * objects,
                                                  "wind": {"speed": 5, "direction": 0}}), encoding="utf-8")
    (tmp_path / "busy.py").write_text("import time\ntime.sleep(6)\n", encoding="utf-8")       # reads nothing, then ends
    run = subprocess.Popen([HOST, "--wind", str(tmp_path / "in.json")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env={**os.environ, "ALMOND_SOLVER_COMMAND": f'"{sys.executable}" "{tmp_path / "busy.py"}"'})
    time.sleep(2)
    out, err = run.communicate(b"stop\n", timeout=60)
    took = re.search(rb"stop returned after (\d+) ms", err)
    assert took and int(took[1]) < 1000, err
    answers = [json.loads(x) for x in out.decode("utf-8").splitlines()]
    assert run.returncode == 0 and len(answers) == 1 and answers[0]["status"] == "error"


@needs_host
def test_an_old_solver_is_named_as_such(tmp_path):
    (tmp_path / "in.json").write_text(json.dumps({"action": "plan"}), encoding="utf-8")
    (tmp_path / "old.py").write_text("import sys\nsys.exit(\"error: argument command: invalid choice: 'wind' (choose from serve)\")\n")
    run = subprocess.run([HOST, "--wind", str(tmp_path / "in.json")], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                         env={**os.environ, "ALMOND_SOLVER_COMMAND": f'"{sys.executable}" "{tmp_path / "old.py"}"'})
    assert "too old for the wind study" in json.loads(run.stdout.decode("utf-8").splitlines()[-1])["message"]


@needs_host
@pytest.mark.skipif(os.name != "nt", reason="only .NET Framework hands its sockets to child processes")
def test_a_solver_that_outlives_rhino_does_not_hold_the_bridge_port(tmp_path):
    import socket

    def port_free(*as_before) -> bool:
        alive = tmp_path / "alive"
        alive.unlink(missing_ok=True)
        (tmp_path / "slow.py").write_text(f"import pathlib, time\nfor _ in range(25):\n    pathlib.Path(r'{alive}').write_text(str(time.time()))\n"
                                          "    time.sleep(0.2)\n")
        with (tmp_path / "told").open("wb") as told:                   # a file: a pipe would stay open until the child ends
            subprocess.run([HOST, "--port-probe", sys.executable, f'"{tmp_path / "slow.py"}"', *as_before], stdout=told, timeout=30)
        port = int((tmp_path / "told").read_text().split()[0])
        time.sleep(2)                                                  # the host has ended; its child has started
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                free = True
            except OSError:
                free = False
        assert time.time() - float(alive.read_text()) < 1.5            # and was running all the while
        time.sleep(4)                                                  # let it end
        return free
    assert port_free()
    assert not port_free("inherited")


def test_the_live_view_can_always_be_cleared_and_stays_with_its_model():
    html, view = _read(UI / "index.html"), _read(ROOT / "RhinoAlmondBridge" / "WindView.cs")
    assert html.count('data-wind="clear_view"') == 1
    assert html.index('data-wind="clear_view"') < html.index('<section id="wd-result"')
    for draws in ("PostDrawObjects(DrawEventArgs e)", "DrawForeground(DrawEventArgs e)", "CalculateBoundingBoxZoomExtents("):
        assert "Elsewhere(e.RhinoDoc)" in view[view.index(draws):][:160]


# --- what the engine tells the panel ---------------------------------------------------------------------

def _ask(req: dict) -> dict:
    import io
    out = io.StringIO()
    engine.main(io.StringIO(json.dumps(req) + "\n"), out)
    return json.loads(out.getvalue().splitlines()[-1])


def test_north_comes_from_the_rhino_model():
    site = {**_export_of([box(-8, -8, 8, 8, 24)]), "rhino_north_deg": 120.0}           # Sun panel: 90 is +Y
    ask = {"action": "plan", "export": site, "backend": "numba", "wind": {"speed": 5, "direction": 0}}
    assert _ask(ask)["plan"]["wind"]["north_deg"] == 30.0
    ask["wind"]["north_deg"] = 5
    assert _ask(ask)["plan"]["wind"]["north_deg"] == 5.0
    site.pop("rhino_north_deg"); ask["wind"].pop("north_deg")
    assert _ask(ask)["plan"]["wind"]["north_deg"] == 0.0


def test_plan_describes_the_site_and_refuses_one_without_buildings():
    site = _export_of([box(-8, -8, 8, 8, 24), box(-200, -200, 200, 200, 1, z=-1)])
    site["objects"][1]["layer"] = "Terrain"
    ask = {"action": "plan", "export": site, "backend": "numba", "wind": {"speed": 5, "direction": 0}}
    plan = _ask(ask)["plan"]
    assert (plan["buildings"], plan["terrain"], plan["gpu"]) == (1, 1, False)
    assert any("No graphics card" in n for n in plan["notes"])
    site["objects"] = site["objects"][1:]
    assert "every object counts as ground" in _ask(ask)["message"]


def test_result_picture_and_drawing(tmp_path, monkeypatch):
    from almond_mcp.environment import studies
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    done = _ask({**_run_request(tmp_path, 1.5), "stop_on_eof": False, "image": True, "display": "speed"})["result"]
    assert done["image"].startswith("data:image/png;base64,") and done["display"] == "speed" and done["vmax"] > 0
    told = _ask({"action": "bake", "run_id": done["run_id"], "metric": "wind_speed", "draw_path": str(tmp_path / "d.txt")})
    assert told["status"] == "success" and told["layer"].startswith("Almond::Environment::") and (tmp_path / "d.txt").stat().st_size > 100
    assert "d.txt" in told["script"]
    folder = _ask({"action": "run_dir", "run_id": done["run_id"]})
    assert Path(folder["run_dir"]).is_dir() and done["run_id"] in folder["run_dir"]
    assert _ask({"action": "run_dir", "run_id": "../../x"})["status"] == "error"
    assert _ask({"action": "bake", "run_id": done["run_id"], "metric": "cells", "draw_path": str(tmp_path / "e.txt")})["status"] == "error"


@needs_host
def test_a_new_run_keeps_the_live_folders_of_running_ones(tmp_path, monkeypatch):
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(tmp_path))
    root = tmp_path / "almond-wind" / "live"
    for i in range(12):
        for kind in ("running", "finished"):
            (root / f"run-{kind}{i}").mkdir(parents=True)
            (root / f"run-{kind}{i}" / "status.json").write_text(json.dumps({"done": kind == "finished"}))
    made = _panel(tmp_path, "live_folder", {})
    left = [d.name for d in root.iterdir()]
    assert Path(made).name in left
    assert sum(n.startswith("run-running") for n in left) == 12
    assert sum(n.startswith("run-finished") for n in left) < 8


def test_stop_works_while_the_buildings_are_read():
    """That phase has no engine to stop yet: the workspace must drop the run, and a late reply must not start it."""
    source = _read(ROOT / "RhinoAlmondBridge" / "WindWorkspace.cs")
    stop = source[source.index('if (action == "stop")'):source.index('if (action == "hello")')]
    assert stop.index("_preparing != null") < stop.index("No wind study is running.")
    late = source[source.index("Task.Run(async"):source.index("if (run) Run(request, exported);")]
    assert "!ReferenceEquals(_preparing, mine)" in late and "return;" in late
    assert "if(p.kind==='frame'){setBusy(true,true);" in _read(UI / "wind.js")
