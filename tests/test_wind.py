"""Wind study: lattice, backends, boundary layer, voxeliser, frames, engine protocol, tools, validation.

Fast tests run on the CPU (numba). Tests that need a GPU (OpenCL) or the AIJ data file skip without them;
the GPU validation cases (cylinder drag, AIJ Case A) also need ALMOND_WIND_SLOW=1 because they take minutes.
"""
from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path

import numpy as np
import pytest

numba = pytest.importorskip("numba")

from almond_mcp.environment.wind import (abl, backend_cl, backend_numba, domain as D, frames as F,  # noqa: E402
                                         lattice as L, rhino_view, run as R, validation as V, voxel)

HAVE_CL = bool(backend_cl.devices())
SLOW = os.environ.get("ALMOND_WIND_SLOW") == "1"
REPO = Path(__file__).resolve().parents[1]


def box(x0, y0, x1, y1, h, z=0.0, kind="building"):
    v = np.array([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z],
                  [x0, y0, z + h], [x1, y0, z + h], [x1, y1, z + h], [x0, y1, z + h]], float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return D.Body(v, f, kind, "box")


# --- lattice ---------------------------------------------------------------------------------------------

def test_lattice_symmetries():
    assert abs(L.W.sum() - 1) < 1e-12
    for perm in (L.OPP, L.REFY, L.REFZ):
        assert (perm[perm] == np.arange(19)).all()
    assert (L.C[L.OPP] == -L.C).all()
    # second moment of the weights is cs^2 = 1/3
    assert np.allclose(np.einsum("q,qa,qb->ab", L.W, L.C, L.C), np.eye(3) / 3)


def test_channel_flow_matches_exact_profile():
    r = V.channel(backend="numba", nz=12, steps=6000)
    assert r["max_error_rel"] < 0.01


@pytest.mark.skipif(not HAVE_CL, reason="no OpenCL device")
def test_opencl_and_numba_agree():
    """Both backends run the same algorithm: a box in an ABL with every boundary type, 60 steps."""
    nz, ny, nx = 16, 12, 30
    flags = np.zeros((nz, ny, nx), np.uint8)
    flags[:6, 4:8, 10:14] = L.SOLID
    flags[0, :, 20:] = L.SOLID | L.GROUND
    ground = np.zeros((ny, nx), np.int32)
    ground[:, 20:] = 1
    setup, _ = D.abl_setup(flags, ground, (flags == L.SOLID), 2.0, 0.3, 0.5)
    out = []
    for B in (backend_cl.OpenCLBackend, backend_numba.NumbaBackend):
        s = L.Setup(**{k: getattr(setup, k).copy() if isinstance(getattr(setup, k), np.ndarray) else getattr(setup, k)
                       for k in ("flags", "lmix", "cwall", "uin", "tau0", "fx", "xmode", "ymode", "zbot", "ztop", "umax")})
        be = B(s)
        be.step(60)
        out.append(be.populations())
        be.close()
    fluid = (flags & L.SOLID) == 0
    assert np.abs(out[0][:, fluid] - out[1][:, fluid]).max() < 2e-5


def test_boundary_layer_stays_homogeneous():
    """Blocken et al. 2007: the empty-site profile must reach the outlet unchanged."""
    r = V.homogeneity(backend="numba", nx=120, nz=30, dx=4.0, flow_throughs=2.0)
    assert r["max_deviation_rel"] < 0.05, r


# --- boundary layer ---------------------------------------------------------------------------------------

def test_terrain_categories_and_transfer():
    assert abl.terrain_z0("III") == 0.3 and abl.terrain_z0(0.7) == 0.7
    with pytest.raises(ValueError):
        abl.terrain_z0("V")
    u_same = abl.station_to_site(5.0, abl.STATION_Z0)
    assert abs(u_same - abl.friction_velocity(5.0, 10.0, abl.STATION_Z0)) < 1e-9
    # rougher site: lower speeds near the ground for the same station wind
    assert abl.log_speed(10, abl.station_to_site(5.0, 1.0), 1.0) < 5.0
    # log law reproduces its own reference speed
    us = abl.friction_velocity(6.0, 10.0, 0.05)
    assert abs(float(abl.log_speed(10.0, us, 0.05)) - 6.0) < 1e-9


def test_flow_direction_convention():
    f, lat = D.flow_vectors(270.0)            # a westerly blows towards +x (east) with north = +y
    assert np.allclose(f, [1, 0], atol=1e-12) and np.allclose(lat, [0, 1], atol=1e-12)
    f, _ = D.flow_vectors(0.0)                # a northerly blows towards -y
    assert np.allclose(f, [0, -1], atol=1e-12)
    f, _ = D.flow_vectors(0.0, north_deg=90.0)  # north turned to -x: a northerly blows towards +x
    assert np.allclose(f, [1, 0], atol=1e-12)


# --- voxels ---------------------------------------------------------------------------------------------

def test_voxel_box_and_open_mesh():
    b = box(2, 3, 6, 5, 4)                            # 4 x 2 x 4 cells
    tri = b.vertices[b.faces]
    s = voxel.solid_cells(tri, (8, 8, 10))
    assert s.sum() == 4 * 2 * 4
    assert s[:4, 3:5, 2:6].all()
    roof = box(2, 3, 6, 5, 4)
    roof.faces = roof.faces[2:4]                      # the roof alone: open underneath, fills to the floor
    s2 = voxel.solid_cells(roof.vertices[roof.faces], (8, 8, 10))
    assert (s2 == s).all()


def test_distance_transform_is_exact():
    rng = np.random.default_rng(3)
    solid = rng.random((7, 8, 9)) > 0.97
    d = voxel.distance(solid)
    pts = np.argwhere(solid)
    grid = np.indices(solid.shape).reshape(3, -1).T
    brute = np.sqrt(((grid[:, None, :] - pts[None]) ** 2).sum(-1)).min(1).reshape(solid.shape)
    assert np.allclose(d, brute, atol=1e-5)


def test_domain_build_sizes_and_fields():
    dom = D.build([box(-10, -10, 10, 10, 30)], D.Wind(5.0, 270.0, reference="site"), cells=200_000)
    nz, ny, nx = dom.shape
    assert 0.8 * 200_000 < dom.setup.cells < 1.3 * 200_000
    assert dom.buildings.sum() > 0 and dom.info["blockage_pct"] < 5
    # the tower sits 3H downstream of the inlet
    xs = np.where(dom.buildings.any(axis=(0, 1)))[0]
    assert abs(xs.min() * dom.dx - 3 * 30) < 2 * dom.dx
    # inlet: log law, slower near the ground, lattice speed 0.1 at the lid
    u = dom.setup.uin[:, ny // 2, 0]
    assert u[0] < u[nz // 2] < u[-1] <= 0.1 + 1e-6
    open_ground = (dom.setup.flags[0] & L.SOLID) == 0
    assert (dom.setup.cwall[0][open_ground] > 0).all() and (dom.setup.cwall[0][~open_ground] == 0).all()
    assert (dom.setup.cwall[1] == 0).all()
    # world <-> lattice round trip
    p = np.array([[3.0, -4.0, 7.0]])
    q = dom.to_world(*dom.to_lattice(p).T)
    assert np.allclose(p, q)


def test_terrain_is_ground_not_building():
    terr = box(-600, -600, 600, 600, 4, z=-4, kind="terrain")
    dom = D.build([box(-10, -10, 10, 10, 20), terr], D.Wind(5, 270, reference="site"), cells=150_000)
    assert (dom.ground > 0).all()
    k = int(dom.ground[0, 0])
    assert (dom.setup.flags[:k] & L.GROUND).all()
    assert (dom.setup.cwall[k] > 0).any()


@pytest.mark.parametrize("thick", [1.0, 1.9, 2.6, 7.0])
def test_result_is_drawn_above_the_real_ground(thick):
    # thinner than a cell: the lattice rounds the slab away or up, the drawing must not follow
    from almond_mcp.environment.wind import run as R
    slab = box(-600, -600, 600, 600, thick, z=-thick, kind="terrain")
    dom = D.build([box(-10, -10, 10, 10, 20), slab], D.Wind(5, 270, reference="site"), dx=4.0)
    assert R.pedestrian_plane(dom, 1.5).points[..., 2] == pytest.approx(1.5, abs=1e-6)


def test_result_follows_a_slope_and_ignores_a_bridge():
    from almond_mcp.environment.wind import run as R
    slope = D.Body(np.array([[-600, -600, 0], [600, -600, 60], [600, 600, 60], [-600, 600, 0]], float),
                   np.array([[0, 1, 2], [0, 2, 3]]), kind="terrain")
    bridge = box(-600, 40, 600, 60, 2, z=100, kind="terrain")
    dom = D.build([box(-10, -10, 10, 10, 20, z=29), slope, bridge], D.Wind(5, 270, reference="site"), dx=4.0)
    p = R.pedestrian_plane(dom, 1.5).points
    assert np.abs(p[..., 2] - (30 + p[..., 0] * 0.05 + 1.5)).max() < 0.01


# --- a study end to end (CPU) -------------------------------------------------------------------------------

def test_single_building_study_on_cpu(tmp_path, monkeypatch):
    from almond_mcp.environment import studies
    from almond_mcp.environment.wind import study
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    frames = tmp_path / "frames"
    res = study.run_study([box(-8, -8, 8, 8, 24)], D.Wind(5.0, 270.0, reference="site"), backend="numba",
                          dx=3.0, frames_dir=str(frames), max_flow_throughs=2.5)
    assert res["status"] == "success"
    h = res["headline"]
    assert 1.0 < h["max_ratio"] < 3.0                     # corner speed-up
    assert h["area_ratio_under_0_5_pct"] > 0               # a sheltered wake
    conf = res["confidence"]
    assert conf["level"] in ("low", "medium") and any("not a substitute" in x for x in conf["limits"])
    # the saved run draws like any environment run
    result, arrays = studies.load_run(res["run_id"])
    assert arrays["cells"].shape[1:] == (4, 3) and len(arrays["wind_ratio"]) == len(arrays["cells"])
    # frames: grid + last frame readable, status says done
    pts, valid = F.read_grid(frames)
    st = json.loads((frames / "status.json").read_text())
    assert st["done"] and st["index"] > 0
    idx, vals, vec = F.read_frame(frames, *valid.shape)
    assert idx == st["index"] and np.isfinite(vals[valid]).all()


def test_wake_is_downstream():
    """Wind from the west: the sheltered area lies east (+x) of the tower."""
    dom = D.build([box(-8, -8, 8, 8, 24)], D.Wind(5.0, 270.0, reference="site"), dx=3.0)
    run = R.WindRun(dom, backend="numba")
    try:
        run.run(max_flow_throughs=2.0)
        v = run.probe(np.array([[30.0, 0, 1.5], [-30.0, 0, 1.5], [0, 30.0, 1.5]]), samples=4)
    finally:
        run.close()
    sp = np.linalg.norm(v, axis=1)
    assert sp[0] < sp[1] and sp[0] < sp[2]
    assert v[2, 0] > 0                                    # beside the tower the wind still blows east


# --- weather ----------------------------------------------------------------------------------------------

def test_wind_rose_from_weather():
    from almond_mcp.environment.wind import weather as WX
    from tests.env_weather import synthetic_weather
    w = synthetic_weather()
    w.data["wind_direction"][:] = 225.0
    w.data["wind_speed"][:] = np.where(np.arange(8760) % 2, 4.0, 6.0)
    r = WX.rose(w)
    sw = [s for s in r["sectors"] if s["name"] == "SW"][0]
    assert sw["frequency_pct"] == 100.0 and sw["mean_speed_ms"] == 5.0
    case = WX.case_from_weather(w, "strong")
    assert case["direction"] == 225.0 and case["speed"] == 6.0


# --- engine protocol ------------------------------------------------------------------------------------------

def _export_of(bodies):
    return {"units_to_m": 1.0, "objects": [{"guid": f"0000000{i}-0000-0000-0000-000000000000", "layer": "Massing",
                                             "name": b.name, "vertices": b.vertices.ravel().tolist(),
                                             "faces": b.faces.ravel().tolist()} for i, b in enumerate(bodies)]}


def test_engine_run_protocol(tmp_path, monkeypatch):
    from almond_mcp.environment import studies
    from almond_mcp.environment.wind import engine
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    req = {"protocol": 1, "action": "run", "export": _export_of([box(-8, -8, 8, 8, 24)]), "backend": "numba",
           "dx": 4.0, "wind": {"speed": 5, "direction": 270, "reference": "site"}, "frames_dir": str(tmp_path / "f"),
           "max_flow_throughs": 1.5}
    out = io.StringIO()
    assert engine.main(io.StringIO(json.dumps(req) + "\n"), out) == 0
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0]["step"] == "started" and lines[-1]["step"] == "done" and lines[-1]["status"] == "success"
    assert any(x["step"] == "frame" for x in lines)
    assert all(x["protocol"] == 1 for x in lines)
    assert (tmp_path / "f" / "frame.bin").is_file()


def test_engine_plan_and_errors():
    from almond_mcp.environment.wind import engine
    out = io.StringIO()
    req = {"action": "plan", "export": _export_of([box(-8, -8, 8, 8, 24)]), "wind": {"speed": 5, "direction": 0},
           "backend": "numba", "resolution": "preview"}
    engine.main(io.StringIO(json.dumps(req) + "\n"), out)
    plan = json.loads(out.getvalue())["plan"]
    assert plan["cells"] > 0 and plan["cell_m"] > 0 and plan["estimate_s"] >= 0
    out = io.StringIO()
    assert engine.main(io.StringIO(json.dumps({"action": "run", "export": {"objects": []}, "wind": {"speed": 5, "direction": 0}}) + "\n"), out) == 1
    last = json.loads(out.getvalue().splitlines()[-1])
    assert last["step"] == "done" and last["status"] == "error" and "No buildings" in last["message"]
    out = io.StringIO()
    assert engine.main(io.StringIO('{"protocol": 99}\n'), out) == 1


# --- tools ----------------------------------------------------------------------------------------------

def test_blocks_to_bodies():
    from almond_mcp.environment.wind.tools import blocks_to_bodies
    b = blocks_to_bodies([{"x": 10, "y": 5, "width": 20, "depth": 10, "height": 30, "rotation_deg": 90}])[0]
    assert np.allclose(b.vertices[:, 0].min(), 5) and np.allclose(b.vertices[:, 1].max(), 15)
    with pytest.raises(ValueError):
        blocks_to_bodies([{"x": 0, "y": 0, "width": -1, "depth": 1, "height": 1}])


# --- the Rhino conduit ------------------------------------------------------------------------------------

def test_conduit_source_is_plain_rhinocommon_and_wrapped():
    src = rhino_view.conduit_source()
    assert src == (REPO / "RhinoAlmondBridge" / "WindView.cs").read_text(encoding="utf-8")
    assert "using Newtonsoft" not in src                       # compiled by execute too: plain RhinoCommon only
    script = rhino_view.prototype_script(r"C:\x\y", "abc")
    assert "namespace AlmondWindProto_abc" in script and "namespace RhinoAlmondBridge" not in script
    assert "public static System.Collections.Generic.List<Guid> Run(RhinoDoc doc)" in script
    assert rhino_view.prototype_script(None).count("new AlmondWindProto") == 0
    with pytest.raises(ValueError):
        rhino_view.prototype_script('C:\\bad"path')
    # the conduit's ramp and the saved-run ramp are the same colours
    from almond_mcp.environment import render
    cs = re.findall(r"Color\.FromArgb\((\d+), (\d+), (\d+)\)", src.split("Stops =")[1].split("};")[0])
    assert ["#%02x%02x%02x" % tuple(int(v) for v in c) for c in cs] == render.RAMPS["wind"]


def test_bridge_handles_wind_view_inside_almond_data_only():
    src = (REPO / "RhinoAlmondBridge" / "BridgeServer.cs").read_text(encoding="utf-8")
    assert 'case "wind_view":' in src and "StartsWith(root" in src


def test_wheel_ships_the_conduit_source():
    assert '"RhinoAlmondBridge/WindView.cs" = "almond_mcp/data/wind/WindView.cs"' in (REPO / "pyproject.toml").read_text()


# --- validation against published benchmarks (GPU, minutes) ----------------------------------------------

@pytest.mark.skipif(not (HAVE_CL and SLOW), reason="needs an OpenCL GPU and ALMOND_WIND_SLOW=1")
def test_schaefer_turek_cylinder_drag():
    r = V.cylinder(cells_per_d=20)
    assert r["error_to_band_pct"] < 5.0, r


@pytest.mark.skipif(not (HAVE_CL and SLOW and V.aij_case_a_path()), reason="needs a GPU, ALMOND_WIND_SLOW=1 and the AIJ file")
def test_aij_case_a_pedestrian_wind():
    pytest.importorskip("xlrd")
    r = V.aij_case_a(cells_per_b=16)
    assert r["hit_rate"] >= 0.6 and r["correlation"] >= 0.8, {k: v for k, v in r.items() if k != "table"}


class _StubMCP:
    def tool(self, **_):
        return lambda fn: fn


def test_analyze_wind_job_can_be_stopped(tmp_path, monkeypatch):
    """Background job: starts at once, stop_wind ends it early, the run is saved and marked not converged."""
    import time
    from almond_mcp import environment_tools as ET
    from almond_mcp.environment import studies
    from almond_mcp.environment.wind import tools
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    monkeypatch.setattr(R, "pick_backend", lambda prefer="auto": ("numba", None))
    monkeypatch.setattr(R, "budget", lambda *a: 60_000)
    t = tools.register(_StubMCP(), send=None)
    job = t["analyze_wind"](blocks=[{"x": 0, "y": 0, "width": 16, "depth": 16, "height": 24}], speed=5, direction=270,
                            live=False, resolution="preview")
    assert job["status"] == "running" and job["job_id"].startswith("job-wind-")
    deadline = time.time() + 120
    while ET._job_status(job["job_id"])["status"] == "running" and time.time() < deadline:
        if (ET.JOBS[job["job_id"]].get("progress") or {}).get("state") == "averaging":
            t["stop_wind"](job["job_id"])
        time.sleep(0.05)
    res = ET._job_status(job["job_id"])
    assert res["status"] == "success", res
    assert res["performance"]["state"] == "stopped"
    assert any("without converging" in w for w in res["warnings"])
    assert t["stop_wind"]("nope")["status"] == "error"
    assert t["analyze_wind"](blocks=[{"x": 0, "y": 0, "width": 1, "depth": 1, "height": 1}])["status"] == "error"


def test_live_frames_live_in_the_shared_temp_folder(tmp_path):
    """Not %LOCALAPPDATA%: a packaged MCP client writes there through a private copy that Rhino cannot see."""
    import tempfile
    root = rhino_view.live_root()
    assert root.is_relative_to(Path(tempfile.gettempdir()) / "almond-wind")
    src = (REPO / "RhinoAlmondBridge" / "BridgeServer.cs").read_text(encoding="utf-8")
    assert 'Path.Combine(System.IO.Path.GetTempPath(), "almond-wind")' in src


def test_context_massing_file(tmp_path):
    b = box(0, 0, 10, 10, 20)
    F.write_context(tmp_path, b.vertices[b.faces] * 1000.0)
    raw = (tmp_path / "context.bin").read_bytes()
    assert raw[:4] == b"AWC1" and int.from_bytes(raw[4:8], "little") == 12
    tri = np.frombuffer(raw[8:], "<f4").reshape(-1, 3, 3)
    assert tri.max() == 20000.0


@pytest.mark.parametrize("dx", [0.7, 2.0, 5.0, 8.0])
def test_open_ground_reads_as_open_ground_on_any_cell_size(dx):
    """Cells over 3 m hold no centre below 1.5 m: the first one, read as it is, made open ground
    20-50 % too windy; a straight line between two centres made it up to 5 % too calm."""
    dom = D.build([box(-20, -20, 20, 20, 24)], D.Wind(5.0, 270.0, reference="site", terrain="III"), dx=dx, cells=400_000)
    plane = R.pedestrian_plane(dom, 1.5)
    z = (np.arange(dom.shape[0]) + 0.5) * dx
    column = np.array([dom.inlet_speed(h) for h in z])                 # undisturbed wind in every cell
    nz, ny, nx = dom.shape
    k0, k1 = plane.idx0 // (ny * nx), plane.idx1 // (ny * nx)
    t = plane.t.reshape(plane.valid.shape)
    k0, k1 = k0.reshape(t.shape), k1.reshape(t.shape)
    ratio = ((1 - t) * column[k0] + t * column[k1]) * plane.gain / plane.ref_speed
    assert ratio[plane.valid] == pytest.approx(1.0, abs=0.002)


def test_open_ground_far_from_the_building_stays_near_one(tmp_path, monkeypatch):
    """The same through a whole run: beside the wake, a coarse study must not call open ground windy."""
    from almond_mcp.environment import studies
    from almond_mcp.environment.wind import study
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    res = study.run_study([box(-15, -15, 15, 15, 20), box(-2, 148, 2, 152, 3)],
                          D.Wind(5.0, 270.0, reference="site", terrain="III"), backend="numba", dx=5.0, max_flow_throughs=2.5)
    _, arrays = studies.load_run(res["run_id"])
    at = arrays["cells"].mean(axis=1)
    open_ground = (at[:, 1] > 75) & (at[:, 1] < 125)
    assert open_ground.sum() > 20
    assert np.median(arrays["wind_ratio"][open_ground]) == pytest.approx(1.0, abs=0.1)
    assert res["headline"]["area_ratio_over_1_2_pct"] < 40


def _live_runs(root, count, done):
    made = []
    for i in range(count):
        d = root / f"run-{'d' if done else 'r'}{i:07d}"
        d.mkdir()
        (d / "status.json").write_text(json.dumps({"state": "averaging", "done": done}))
        made.append(d)
    return made


def test_a_new_live_study_keeps_the_folders_of_running_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(rhino_view.tempfile, "gettempdir", lambda: str(tmp_path))
    root = rhino_view.live_root()
    running = _live_runs(root, 12, False)
    finished = _live_runs(root, 12, True)
    starting = root / "run-starting"                                     # no status yet
    starting.mkdir()
    abandoned = _live_runs(tmp_path, 1, False)[0].rename(root / "run-crashed")
    old = abandoned.stat().st_mtime - rhino_view.ABANDONED_S - 60
    for d, when in [(abandoned, old)] + [(r, abandoned.stat().st_mtime - 30) for r in running]:
        os.utime(d, (when, when))
    rhino_view.live_root()
    assert all(d.is_dir() for d in running) and starting.is_dir()
    assert not abandoned.exists()
    assert sum(d.is_dir() for d in finished) <= rhino_view.KEEP_RUNS


def test_two_studies_at_once_on_workqueue_threads():
    """What numba has on a Mac: two parallel kernels at the same time end the whole process."""
    import subprocess
    import sys
    script = '''
import threading, numpy as np
from almond_mcp.environment.wind import backend_numba as B, domain as D, voxel
from tests.test_wind import box
doms = [D.build([box(-10, -10, 10, 10, 20)], D.Wind(5.0, d, reference="site"), cells=60_000) for d in (0.0, 90.0)]
start, done = threading.Barrier(2), []
def work(dom):
    be = B.NumbaBackend(dom.setup); start.wait()
    for _ in range(15):
        be.step(10); be.sample(np.arange(500)); voxel.distance((dom.setup.flags & 1) > 0)
    done.append(1)
ts = [threading.Thread(target=work, args=(d,)) for d in doms]
[t.start() for t in ts]; [t.join() for t in ts]
print("finished", len(done))
'''
    run = subprocess.run([sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True, timeout=300,
                         env={**os.environ, "NUMBA_THREADING_LAYER": "workqueue", "PYTHONPATH": str(REPO)})
    assert run.returncode == 0 and "finished 2" in run.stdout, run.stdout + run.stderr
