"""What a wind study takes as its site, its wind and its answer: the cases a review of the feature found wrong."""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

pytest.importorskip("numba")
from almond_mcp import environment_tools as ET  # noqa: E402
from almond_mcp.environment import epw, rhino, studies  # noqa: E402
from almond_mcp.environment.wind import abl, domain as D, run as R, study, tools, weather as WX  # noqa: E402
from tests.env_weather import synthetic_weather  # noqa: E402
from tests.test_wind import _StubMCP, _export_of, box  # noqa: E402


# --- what counts as ground ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["Terrain", "Site::Terrain_mesh", "TerrainMesh", "Ground", "01_Ground", "ground plane",
                                  "Topo", "topography", "DEM", "Contours", "Landscape", "Gelände", "site surface"])
def test_ground_layers(name):
    assert D.TERRAIN_NAMES.search(name)


@pytest.mark.parametrize("name", ["Ground Floor::Walls", "GroundFloor", "Ground_level", "ground beams", "Academy",
                                  "Demolition", "Background", "Underground car park", "Topology", "Tower"])
def test_building_layers_are_not_ground(name):
    assert not D.TERRAIN_NAMES.search(name)


def _site(*layers, **tags):
    data = _export_of([box(40 * i, 0, 40 * i + 20, 20, 20) for i in range(len(layers))])
    for o, layer in zip(data["objects"], layers):
        o["layer"] = layer
        o.update(tags.get(layer, {}))
    return data


def test_marked_ground_adds_to_the_named_layers():
    data = _site("Massing", "Terrain", "Plaza")
    plaza = data["objects"][2]["guid"]
    assert [b.kind for b in D.bodies_from_export(data)] == ["building", "terrain", "building"]
    assert [b.kind for b in D.bodies_from_export(data, [plaza])] == ["building", "terrain", "terrain"]


def test_open_rooms_and_annotation_are_not_solid():
    data = _site("Massing", "Annotation", "Court", "Shade", Court={"room": "Court", "room_enclosure": "open"},
                 Shade={"env_material": "ignore"})
    assert len(D.bodies_from_export(data)) == 1


def test_a_site_without_buildings_is_refused():
    with pytest.raises(ValueError, match="No buildings"):
        study.run_study([box(0, 0, 20, 20, 5, kind="terrain")], D.Wind(5.0, 270.0), backend="numba")


def test_the_lattice_never_passes_its_budget():
    """It can be the largest buffer the graphics card allows: rounding up by one row made the run fail."""
    rng = np.random.default_rng(1)
    for _ in range(200):
        w, d, h = rng.uniform(5, 120, 3)
        cells = int(rng.integers(50_000, 20_000_000))
        p = D.plan([box(0, 0, w, d, h)], D.Wind(5.0, float(rng.uniform(0, 360))), cells)
        assert p["cells"] <= cells and p["cells"] > 0.85 * cells


def test_roughness_length_as_text():
    assert abl.terrain_z0("0.5") == 0.5 and abl.terrain_z0("II") == 0.05
    for bad in ("forest", "-1", "9"):
        with pytest.raises(ValueError):
            abl.terrain_z0(bad)


@pytest.mark.parametrize("scale", [1000.0, 0.01])
def test_wrong_units_are_named(scale):
    with pytest.raises(ValueError, match="units of the model"):
        D.plan([box(0, 0, 20 * scale, 20 * scale, 26 * scale)], D.Wind(5.0, 0.0), 1_200_000)


def test_an_earlier_result_is_not_a_building():
    data = _site("Massing", "Almond::Environment::Wind 5 m_s from 270 deg wind_ratio")
    assert len(D.bodies_from_export(data)) == 1


def test_one_broken_driver_does_not_hide_the_others(monkeypatch):
    import sys
    from types import SimpleNamespace as NS

    class Broken:
        name = "broken"

        def get_devices(self):
            raise RuntimeError("PLATFORM_NOT_FOUND_KHR")
    card = NS(name="Card", global_mem_size=8 * 2**30, max_mem_alloc_size=2 * 2**30, type=4, host_unified_memory=False)
    monkeypatch.setitem(sys.modules, "pyopencl", NS(device_type=NS(GPU=4), get_platforms=lambda: [
        NS(name="Good", get_devices=lambda: [NS(name="half dead"), card]), Broken()]))
    found = R.backend_cl.devices()
    assert [d["name"] for d in found] == ["Card"] and found[0]["gpu"] and not found[0]["integrated"]


# --- the wind in the weather file --------------------------------------------------------------------------

def _weather(direction, speed):
    w = synthetic_weather()
    w.data["wind_direction"][:] = direction
    w.data["wind_speed"][:] = speed
    return w


def _hours(r):
    return {s["name"]: s["hours"] for s in r["sectors"]}


def test_ten_degree_directions_do_not_favour_the_cardinal_points():
    rng = np.random.default_rng(2)
    even = _hours(WX.rose(_weather(np.round(rng.uniform(0, 360, 8760) / 10) * 10 % 360, 4.0)))
    assert max(even.values()) < 1.2 * min(even.values())
    # a north-easterly and a weaker easterly: rounding the directions must not turn the site's main wind
    true = np.where(rng.random(8760) < 0.57, rng.normal(45, 9, 8760), rng.normal(90, 9, 8760)) % 360
    exact = WX.case_from_weather(_weather(true, 4.0))
    rounded = WX.case_from_weather(_weather(np.round(true / 10) * 10 % 360, 4.0))
    assert exact["sector"] == rounded["sector"] == "NE"
    assert sum(_hours(rounded["rose"]).values()) == pytest.approx(8760, abs=8)


def test_strong_wind_needs_more_than_one_hour():
    d, s = np.full(8760, 225.0), np.full(8760, 6.0)
    d[100], s[100] = 67.0, 25.0
    assert WX.case_from_weather(_weather(d, s), "strong")["sector"] == "SW"


def test_speed_belongs_to_the_direction_asked_for():
    d = np.where(np.arange(8760) % 4, 225.0, 45.0)
    w = _weather(d, np.where(d == 45.0, 2.0, 8.0))
    case = WX.case_from_weather(w, direction=45)
    assert (case["speed"], case["direction"], case["sector"]) == (2.0, 45.0, "NE")
    with pytest.raises(ValueError, match="no wind from"):
        WX.case_from_weather(w, direction=135)


def test_filled_hours_are_not_counted_as_wind(tmp_path):
    d = np.where(np.arange(8760) % 2, 200.0, 340.0)
    w = _weather(d, 5.0)
    w.data["wind_direction"][1000:3000] = np.nan
    w.data["wind_direction"][5000:5003] = np.nan                  # a short gap is bridged and stays
    back = epw.load(epw.write_epw(w, tmp_path / "gap.epw"))
    r = WX.rose(back)
    assert r["hours_without_record"] == 2000 and r["hours"] == 6760
    assert _hours(r)["W"] <= 3


def test_half_hourly_north_wind_stays_north(tmp_path):
    w = _weather(350.0, 4.0)
    lines = epw.write_epw(w, tmp_path / "one.epw").read_text(encoding="utf-8").splitlines()
    head, rows = lines[:8], lines[8:]
    assert head[7].startswith("DATA PERIODS,1,1")
    head[7] = head[7].replace("DATA PERIODS,1,1", "DATA PERIODS,1,2")
    double = []
    for row in rows:
        f = row.split(",")
        assert float(f[20]) == 350
        double += [",".join(f[:4] + ["30"] + f[5:]), ",".join(f[:4] + ["60"] + f[5:20] + ["10"] + f[21:])]
    (tmp_path / "two.epw").write_text("\n".join(head + double) + "\n", encoding="utf-8")
    assert WX.case_from_weather(epw.load(tmp_path / "two.epw"))["sector"] == "N"


# --- what a run answers --------------------------------------------------------------------------------------

@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    return tmp_path / "runs"


TOWER, WEST = [box(-8, -8, 8, 8, 24)], D.Wind(5.0, 270.0, reference="site")


def test_stop_before_the_average_saves_nothing(runs):
    with pytest.raises(ValueError, match="no average yet"):
        study.run_study(TOWER, WEST, backend="numba", dx=5.0, stop=lambda: True)
    assert not runs.exists() or not list(runs.iterdir())


@pytest.mark.parametrize("broken", ["write", "finish", "__init__"])
def test_a_full_disk_stops_the_live_view_not_the_study(runs, tmp_path, monkeypatch, broken):
    def fail(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(study.F.FrameWriter, broken, fail)
    res = study.run_study(TOWER, WEST, backend="numba", dx=5.0, frames_dir=str(tmp_path / "live"), max_flow_throughs=1.5)
    assert res["status"] == "success" and (runs / res["run_id"]).is_dir()
    if broken != "finish":
        assert "live view stopped" in res["warnings"][0]


def test_a_failing_graphics_card_falls_back_to_the_processor(runs, monkeypatch):
    real = R.WindRun

    def run(dom, backend="auto", **k):
        if backend == "auto":
            raise RuntimeError("clBuildProgram failed")
        return real(dom, backend=backend, **k)
    monkeypatch.setattr(R, "WindRun", run)
    monkeypatch.setattr(R, "pick_backend", lambda prefer="auto": (
        ("numba", None) if prefer == "numba" else ("opencl", {"gpu": True, "memory_mb": 4000})))
    res = study.run_study(TOWER, WEST, dx=5.0, max_flow_throughs=1.5)
    assert res["performance"]["backend"].lower().startswith(("cpu", "numba")) and "processor" in res["warnings"][0]
    with pytest.raises(RuntimeError):                              # asked for by name: no silent change
        R.WindRun(None)


@pytest.mark.parametrize("height", [0.0, -1.0, float("nan"), 60.0])
def test_result_height_is_checked(height):
    with pytest.raises(ValueError, match="pedestrian_height"):
        study.run_study(TOWER, WEST, backend="numba", dx=5.0, pedestrian_height=height)


def test_the_notes_speak_of_the_height_asked_for(runs):
    res = study.run_study(TOWER, WEST, backend="numba", dx=3.0, pedestrian_height=10.0, max_flow_throughs=1.5)
    said = " ".join(res["confidence"]["limits"] + res["warnings"])
    assert "below 10 m" in said and "1.5 m" not in said and "plane lies inside the first cell" not in said


def test_drawn_result_keeps_its_shape_at_national_coordinates():
    quad = np.array([[[2600000.25, 1200000.5, 400.0], [2600001.65, 1200000.5, 400.0],
                      [2600001.65, 1200001.9, 400.0], [2600000.25, 1200001.9, 400.0]]])
    for units in (1.0, 0.001, 0.3048):
        text = rhino.draw_file(quad, [(1, 2, 3)], units, [((2600000.25, 1200000.5, 400.0), "key")])
        drawn = np.array([float(x) for x in text.splitlines()[0].split(",")[1:13]]).reshape(4, 3) * units
        assert np.abs(drawn - quad[0]).max() < 0.01


# --- the tool -----------------------------------------------------------------------------------------------

@pytest.fixture
def tool(monkeypatch):
    monkeypatch.setattr(R, "pick_backend", lambda prefer="auto": ("numba", None))
    return tools.register(_StubMCP(), send=None)


def test_terrain_guids_are_part_of_the_site(tool, monkeypatch):
    data, asked = _site("Massing", "Plaza"), []
    b, t = (o["guid"] for o in data["objects"])
    monkeypatch.setattr(ET, "_export", lambda send, guids: asked.append(guids) or data)
    seen = {}
    monkeypatch.setattr(study, "run_study", lambda bodies, *a, **k: seen.update(kinds=[x.kind for x in bodies]) or
                        {"status": "success", "run_id": "r"})
    res = tool["analyze_wind"](geometry_guids=[b], terrain_guids=[t], speed=5, direction=0, live=False, background=False)
    assert res["status"] == "success" and asked == [[b, t]] and seen["kinds"] == ["building", "terrain"]
    res = tool["analyze_wind"](geometry_guids=[b], terrain_guids=["nope"], speed=5, direction=0, live=False)
    assert res["status"] == "error" and "nope" in res["message"]


def test_one_study_at_a_time_and_a_waiting_one_can_be_stopped(tool, monkeypatch):
    running, most, lock = [0], [0], threading.Lock()

    def slow(*a, **k):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.3)
        with lock:
            running[0] -= 1
        return {"status": "success", "run_id": "r"}
    monkeypatch.setattr(study, "run_study", slow)
    ask = dict(blocks=[{"x": 0, "y": 0, "width": 16, "depth": 16, "height": 24}], speed=5, live=False)
    jobs = [tool["analyze_wind"](direction=d, **ask)["job_id"] for d in (0, 90, 180)]
    with tools.SOLVING:
        waiting = tool["analyze_wind"](direction=270, **ask)["job_id"]
        tool["stop_wind"](waiting)
        end = time.time() + 10
        while ET.JOBS[waiting]["state"] == "running" and time.time() < end:
            time.sleep(0.05)
        assert "while waiting" in ET.JOBS[waiting]["result"]["message"]
    end = time.time() + 20
    while any(ET.JOBS[j]["state"] == "running" for j in jobs) and time.time() < end:
        time.sleep(0.05)
    assert [ET.JOBS[j]["state"] for j in jobs] == ["done"] * 3 and most[0] == 1


def test_missing_wind_packages_are_said_at_once(monkeypatch):
    monkeypatch.setattr(R.backend_cl, "devices", lambda: [])
    monkeypatch.setattr(R.backend_numba, "available", lambda: False)
    res = tools.register(_StubMCP(), send=None)["analyze_wind"](blocks=[{"x": 0, "y": 0, "width": 9, "depth": 9, "height": 9}],
                                                                speed=5, direction=0, live=False)
    assert res["status"] == "error" and '--from "almond-mcp[wind]" almond-mcp' in res["message"]


def test_a_study_of_blocks_is_drawn_in_the_open_model_s_units(monkeypatch):
    from almond_mcp.environment.wind import rhino_view
    monkeypatch.setattr(rhino_view, "doc_info", lambda send, folder: {"units_to_m": 0.001})
    cells = np.array([[[0, 0, 1.5], [2, 0, 1.5], [2, 2, 1.5], [0, 2, 1.5]]], float)
    monkeypatch.setattr(studies, "load_run", lambda run_id: (
        {"inputs": {"units_to_m": 1.0, "source": "blocks"}, "label": "x", "display": "ratio", "display_metrics": ["wind_ratio"]},
        {"cells": cells, "wind_ratio": np.array([1.0])}))
    drawn = {}
    real = rhino.draw_file
    monkeypatch.setattr(rhino, "draw_file", lambda c, col, units, *a: drawn.update(units=units) or real(c, col, units, *a))
    ET._draw(lambda payload, timeout=0: '{"status": "success"}', "run", "wind_ratio")
    assert drawn["units"] == 0.001
