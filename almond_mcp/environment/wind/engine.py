"""``almond-mcp wind``: the live wind engine the Rhino panel (or the MCP server) starts as a subprocess.

One JSON request per line on stdin; replies as JSON lines on stdout, every one with "protocol" and "step":
  {"action": "devices"}                       -> {"step": "done", "devices": [...], "backend": ...}
  {"action": "plan", <study keys>}            -> {"step": "done", "plan": {cell size, lattice, time estimate}}
  {"action": "rose", "epw_path", ...}         -> {"step": "done", "location", "rose": {...}, "case": {...},
                                                 "cases": {"prevailing": {...}, "strong": {...}}}
  {"action": "run", <study keys>, "frames_dir"} -> {"step": "started", ...}, {"step": "frame", ...} per frame,
                                                 {"step": "done", "status": "success", "result": {...}}
  {"action": "run_dir", "run_id"}             -> {"step": "done", "run_dir"}
  {"action": "bake", "run_id", "metric", "draw_path"} -> {"step": "done", "script": C# that draws the saved run}
While a run goes, a line {"step": "stop"} (or the end of stdin) stops it with the mean so far.

Study keys: export_path (the environment export JSON) or export (inline), terrain_guids, wind {speed,
direction, reference, reference_height, terrain, north_deg} or epw_path + wind_mode, resolution, margins,
pedestrian_height, display (ratio | speed), label, backend, max_flow_throughs. Without wind.north_deg the
north of the exported Rhino model (its Sun panel) is used. "image": true adds the plan as a data URI to the
result of a run.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback

PROTOCOL = 1
# Cell updates per second inside a study with live frames, measured on the development PC (docs/wind-analysis.md):
# the bare kernels are two to three times faster, so these are what a time estimate should use.
STUDY_RATE = {"gpu": 600e6, "integrated": 200e6, "cpu": 30e6}


def _send(out, msg: dict) -> None:
    msg = {"protocol": PROTOCOL, **msg}
    out.write(json.dumps(msg, default=_default) + "\n")
    out.flush()


def _default(o):
    import numpy as np
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)


def _wind(req: dict, data: dict | None = None):
    """(Wind, weather case or None). ``data`` is the export: its Rhino north is used when none is given."""
    from . import domain as D, weather as WX
    w = dict(req.get("wind") or {})
    case = None
    if req.get("epw_path") and ("speed" not in w or "direction" not in w):
        from .. import epw
        case = WX.case_from_weather(epw.load(req["epw_path"]), req.get("wind_mode", "prevailing"), w.get("direction"))
        w.setdefault("speed", case["speed"])
        w.setdefault("direction", case["direction"])
        w.setdefault("reference", "station")
    if "speed" not in w or "direction" not in w:
        raise ValueError("Give wind {speed, direction} or an epw_path")
    wind = D.Wind(speed=float(w["speed"]), direction=float(w["direction"]),
                  reference_height=float(w.get("reference_height", 10.0)), reference=str(w.get("reference", "station")),
                  terrain=w.get("terrain", "III"), north_deg=_north(data, w.get("north_deg")))
    return wind, case


def _north(data: dict | None, north_deg) -> float:
    """As environment_tools._north: Rhino's Sun panel measures north counter-clockwise from +X (90 = +Y)."""
    if north_deg is not None:
        return float(north_deg)
    if data and data.get("rhino_north_deg") is not None:
        return float(data["rhino_north_deg"]) - 90.0
    return 0.0


def _bodies(req: dict):
    """(bodies, export data)."""
    from . import domain as D
    data = req.get("export")
    if data is None:
        with open(req["export_path"], encoding="utf-8") as fh:
            data = json.load(fh)
    return D.bodies_from_export(data, req.get("terrain_guids")), data


def plan(req: dict) -> dict:
    """What a run would do, without doing it: the site as the solver sees it, cell size, device and time."""
    from . import domain as D, run as R
    bodies, data = _bodies(req)
    wind, case = _wind(req, data)
    wind.validate()
    if not any(b.kind == "building" for b in bodies):
        raise ValueError("No buildings to study: " + ("every object counts as ground. Name layers other than "
                         "'terrain' or 'ground' for the buildings." if bodies else "there are no solids, surfaces or meshes "
                         "in the chosen objects."))
    kind, dev = R.pick_backend(req.get("backend", "auto"))
    height = float(req.get("pedestrian_height", 1.5))
    p = D.plan(bodies, wind, R.budget(req.get("resolution", "preview"), kind, dev), req.get("dx"),
               req.get("margins", "compact"))
    gpu = kind == "opencl" and bool(dev and dev.get("gpu"))
    rate = STUDY_RATE["cpu" if not gpu else "integrated" if dev.get("integrated") else "gpu"]
    nz, ny, nx = p["shape"]
    steps = 2.0 * nx / 0.06                       # ~2 flow-throughs at a typical mean lattice speed
    notes = []
    if not gpu:
        notes.append("No graphics card was found for the solver: it runs on the processor, with larger cells and much slower.")
    if p["dx"] > height:
        notes.append(f"Cells of {p['dx']:.1f} m are larger than the {height:g} m the result is read at: good for comparing "
                     "places, not for exact speeds. A finer detail setting or fewer buildings makes the cells smaller.")
    return {"cell_m": p["dx"], "shape_zyx": p["shape"], "cells": p["cells"], "building_height_m": round(p["height"], 1),
            "buildings": sum(b.kind == "building" for b in bodies), "terrain": sum(b.kind == "terrain" for b in bodies),
            "site_m": [round(p["site_rx"][1] - p["site_rx"][0], 1), round(p["site_ry"][1] - p["site_ry"][0], 1)],
            "backend": kind, "gpu": gpu, "device": (dev or {}).get("name", "CPU"), "notes": notes,
            "estimate_s": round(p["cells"] * steps / rate, 0), "wind": wind.__dict__, "case": case}


def bake(req: dict) -> dict:
    """The C# that draws one metric of a saved run into the document, and the file of cells it reads."""
    from .. import render, rhino, studies
    from . import metrics
    from pathlib import Path
    result, arrays = studies.load_run(str(req["run_id"]))
    metric = req.get("metric", "wind_ratio")
    if metric not in metrics.ARRAYS or metric not in arrays or "cells" not in arrays:
        raise ValueError(f"Run {req['run_id']} has no {metric} to draw")
    unit, lo, hi, ramp, title = studies.DISPLAY[metric]
    values = arrays[metric].astype(float)
    lo, hi = render.nice_range(values, lo, hi)
    quads, labels = render.legend_geometry(arrays["cells"], lo, hi, unit, title, ramp)
    # the units of the model it is drawn into: the panel knows them, and a study without Rhino had none
    units = float(req.get("units_to_m") or result.get("inputs", {}).get("units_to_m") or 1.0)
    Path(req["draw_path"]).write_text(
        rhino.draw_file(arrays["cells"], render.colorize(values, lo, hi, ramp), units, labels, quads), encoding="utf-8")
    label = f"{result.get('label', req['run_id'])} {metric}"
    return {"script": rhino.draw_script(req["draw_path"], label, req["run_id"]), "metric": metric,
            "layer": f"{rhino.RESULT_ROOT}::{rhino.safe_label(label)}"}


def run(req: dict, out, stop: threading.Event) -> dict:
    from . import metrics, study
    bodies, data = _bodies(req)
    wind, case = _wind(req, data)
    sent = {"n": 0}

    def on_frame(fr: dict) -> None:
        sent["n"] += 1
        _send(out, {"step": "frame", "index": sent["n"], "state": fr["state"], "progress": fr["progress"],
                    "flow_throughs": fr["flow_throughs"]})

    _send(out, {"step": "started", "frames_dir": req.get("frames_dir"), "wind": wind.__dict__, "case": case})
    result = study.run_study(bodies, wind, resolution=req.get("resolution", "preview"), backend=req.get("backend", "auto"),
                             pedestrian_height=float(req.get("pedestrian_height", 1.5)), margins=req.get("margins", "compact"),
                             dx=req.get("dx"), label=req.get("label", ""), units_to_m=float(data.get("units_to_m", 1.0)), frames_dir=req.get("frames_dir"),
                             on_frame=on_frame, stop=stop.is_set, display=req.get("display", "ratio"),
                             max_flow_throughs=float(req.get("max_flow_throughs", 4.0)))
    if case:
        result["weather_case"] = {k: v for k, v in case.items() if k != "rose"}
    if req.get("image"):
        from ..panel import _data_uri
        shown = [f for f in result.get("images", []) if f.endswith(metrics.get(req.get("display", "ratio")).array + ".png")]
        if shown:
            result["image"] = _data_uri(shown[0])
    return result


def _private_stdin():
    """The caller's pipe on a handle of our own, with the process's standard input pointed at the null device.

    While one thread waits in a read on a Windows pipe, every other call on that handle waits too, and a
    native library asks about the standard input as it loads: with the listener waiting, a run stopped at
    "import numba" or at the OpenCL driver until the caller sent another line.
    """
    own = os.dup(sys.stdin.fileno())
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    return open(own, "r", encoding="utf-8-sig")  # utf-8-sig as in cmd_solve


def main(stdin=None, stdout=None) -> int:
    stdin = stdin or _private_stdin()
    out = stdout or sys.stdout
    line = stdin.readline()
    if not line.strip():
        _send(out, {"step": "done", "status": "error", "message": "No request on stdin"})
        return 1
    try:
        req = json.loads(line)
    except ValueError as exc:
        _send(out, {"step": "done", "status": "error", "message": f"Bad JSON: {exc}"})
        return 1
    if req.get("protocol", PROTOCOL) != PROTOCOL:
        _send(out, {"step": "done", "status": "error",
                    "message": f"Wind protocol mismatch: engine speaks {PROTOCOL}, caller {req.get('protocol')}"})
        return 1
    action = req.get("action", "run")
    stop = threading.Event()

    def listen():
        # a {"step": "stop"} line stops the run. The end of stdin stops it only when the caller asks
        # (stop_on_eof, as the Rhino panel does, so a closed Rhino ends the engine); a shell pipe closes
        # stdin right after the request, and a caller that is gone shows up as a failed write anyway.
        for ln in stdin:
            try:
                if json.loads(ln).get("step") == "stop":
                    stop.set()
                    return
            except ValueError:
                continue
        if req.get("stop_on_eof"):
            stop.set()

    try:
        if action == "devices":
            from . import backend_cl, backend_numba, run as R
            kind, dev = R.pick_backend("auto")
            _send(out, {"step": "done", "status": "success", "backend": kind, "numba": backend_numba.available(),
                        "devices": [{k: v for k, v in d.items() if not k.startswith("_")} for d in backend_cl.devices()]})
        elif action == "plan":
            _send(out, {"step": "done", "status": "success", "plan": plan(req)})
        elif action == "rose":
            from .. import epw
            from . import weather as WX
            w = epw.load(req["epw_path"])
            case = lambda mode: {k: v for k, v in WX.case_from_weather(w, mode).items() if k != "rose"}  # noqa: E731
            _send(out, {"step": "done", "status": "success", "location": w.location.label(), "rose": WX.rose(w),
                        "case": case(req.get("wind_mode", "prevailing")),
                        "cases": {m: case(m) for m in ("prevailing", "strong")}})
        elif action == "run_dir":
            from .. import studies
            _send(out, {"step": "done", "status": "success", "run_dir": str(studies._safe_run_dir(str(req["run_id"])))})
        elif action == "bake":
            _send(out, {"step": "done", "status": "success", **bake(req)})
        elif action == "run":
            threading.Thread(target=listen, daemon=True).start()
            result = run(req, out, stop)
            _send(out, {"step": "done", "status": "success", "result": result})
        else:
            _send(out, {"step": "done", "status": "error", "message": f"Unknown action {action!r}"})
            return 1
    except Exception as exc:  # noqa: BLE001 - the caller always gets a readable answer
        if req.get("frames_dir"):
            try:
                from pathlib import Path
                st = Path(req["frames_dir"]) / "status.json"
                st.write_text(json.dumps({"state": "error", "done": True, "message": str(exc)[:400]}), encoding="utf-8")
            except OSError:
                pass
        _send(out, {"step": "done", "status": "error", "message": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc()[-2000:]})
        return 1
    return 0
