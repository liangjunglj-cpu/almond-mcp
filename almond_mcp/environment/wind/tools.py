"""MCP tools for the wind study, registered by environment_tools.register."""
from __future__ import annotations

import math
import threading
import time
import uuid

import numpy as np

STOPS: dict[str, threading.Event] = {}


def blocks_to_bodies(blocks: list[dict]):
    """Simple massing without Rhino: [{"x", "y", "width", "depth", "height", "rotation_deg"?, "z"?}] in metres,
    (x, y) the footprint centre."""
    from .domain import Body
    out = []
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    for i, b in enumerate(blocks or []):
        try:
            x, y = float(b["x"]), float(b["y"])
            w, d, h = float(b["width"]), float(b["depth"]), float(b["height"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Block {i}: needs x, y, width, depth, height (metres)")
        if min(w, d, h) <= 0 or max(w, d, h) > 2000:
            raise ValueError(f"Block {i}: width, depth and height must be between 0 and 2000 m")
        z = float(b.get("z", 0.0))
        a = math.radians(float(b.get("rotation_deg", 0.0)))
        c, s = math.cos(a), math.sin(a)
        corners = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]
        ring = [(x + c * u - s * v, y + s * u + c * v) for u, v in corners]
        verts = np.array([[px, py, z] for px, py in ring] + [[px, py, z + h] for px, py in ring])
        out.append(Body(verts, f.copy(), "building", str(b.get("name", f"block {i + 1}"))))
    return out


def register(mcp, send) -> dict:
    from almond_mcp import environment_tools as ET
    from . import domain as D, rhino_view, study, weather as WX

    @mcp.tool(annotations=ET.READ_ONLY)
    def wind_rose(epw_path: str, months: list[int] | None = None, hours: list[int] | None = None,
                  mode: str = "prevailing") -> dict:
        """(BETA) The weather file's wind rose (16 sectors: hours, frequency, mean and 95th-percentile speed at
        10 m) and the wind case a study would use: mode 'prevailing' (most frequent direction at its mean
        speed), 'strong' (direction with the highest 95th-percentile speed, at that speed) or 'annual_mean'.
        months (1-12) and hours [start, end) narrow the period, e.g. summer afternoons."""
        try:
            w = ET._weather(epw_path)
            filt = {"months": months, "hours": tuple(hours) if hours else None}
            case = WX.case_from_weather(w, mode, **filt)
            return {"status": "success", "location": w.location.label(), "rose": case.pop("rose"), "case": case}
        except ET.INPUT_ERRORS as exc:
            return ET._err(f"{type(exc).__name__}: {exc}")

    @mcp.tool(annotations=ET.WRITES)
    def analyze_wind(geometry_guids: list[str] | None = None, terrain_guids: list[str] | None = None,
                     blocks: list[dict] | None = None, epw_path: str = "", wind_mode: str = "prevailing",
                     speed: float | None = None, direction: float | None = None, reference: str = "station",
                     reference_height: float = 10.0, terrain: str = "III", north_deg: float | None = None,
                     resolution: str = "preview", margins: str = "compact", pedestrian_height: float = 1.5,
                     display: str = "ratio", live: bool = True, label: str = "", background: bool = True,
                     max_flow_throughs: float = 4.0) -> dict:
        """(BETA) Wind around buildings: a 3D airflow simulation (lattice Boltzmann on the GPU through OpenCL,
        CPU fallback) of one wind direction and speed over the site, drawn live in every Rhino viewport as a
        coloured plane at pedestrian height (1.5 m above the ground) with wind arrows, refreshing as it runs.

        Geometry: geometry_guids (buildings and terrain; empty = every visible object), or blocks=[{x, y, width,
        depth, height, rotation_deg}] in metres to study massing without Rhino. Terrain: terrain_guids, else
        objects whose layer or name says terrain / ground / topo. Wind: speed (m/s) + direction (degrees from
        north the wind comes FROM), or epw_path + wind_mode (prevailing | strong | annual_mean). reference:
        'station' = a weather-file / met-mast speed at reference_height in open terrain, transferred to the
        site roughness; 'site' = the speed at the site itself. terrain: site roughness, EN 1991-1-4 category
        0, I, II, III (suburb, default), IV (city centre) or z0 in metres.
        resolution: preview (seconds on a laptop GPU) | standard | fine; margins: compact | guideline.
        display: ratio (speed / open-ground speed at the same height; >1 windier, <1 sheltered) | speed (m/s).
        background=True returns a job_id at once (the live view updates meanwhile); poll get_environment_run,
        stop early with stop_wind. The result's confidence block states the limits: one steady wind case,
        modelled turbulence, cell size; indicative, not a certified wind study. Bake the finished run with
        show_environment_result(run_id, metric='wind_ratio')."""
        try:
            if resolution not in ("preview", "standard", "fine"):
                return ET._err("resolution must be preview, standard or fine")
            if display not in ("ratio", "speed"):
                return ET._err("display must be ratio or speed")
            units = 1.0
            data = None
            frames_dir = None
            if live:
                frames_dir = rhino_view.live_root() / f"run-{uuid.uuid4().hex[:8]}"
                frames_dir.mkdir(parents=True, exist_ok=True)
            if blocks:
                bodies = blocks_to_bodies(blocks)
                if live:
                    # blocks are in metres; the live view draws in the open document's units
                    try:
                        data = rhino_view.doc_info(send, frames_dir)
                        units = float(data.get("units_to_m", 1.0))
                    except Exception:  # noqa: BLE001 - no Rhino: the study still runs, without a view
                        data = None
                    from . import frames as F
                    F.write_context(frames_dir, np.concatenate([b.vertices[b.faces] for b in bodies]) / units)
            else:
                data = ET._export(send, list(geometry_guids or []))
                bodies = D.bodies_from_export(data, terrain_guids)
                units = float(data.get("units_to_m", 1.0))
            nd = ET._north(data, north_deg)
            case = None
            if speed is None or direction is None:
                if not epw_path:
                    return ET._err("Give speed and direction, or epw_path (with wind_mode) to take them from the weather file.")
                case = WX.case_from_weather(ET._weather(epw_path), wind_mode)
                speed = case["speed"] if speed is None else speed
                direction = case["direction"] if direction is None else direction
                case.pop("rose", None)
            wind = D.Wind(speed=float(speed), direction=float(direction) % 360.0, reference_height=float(reference_height),
                          reference=reference, terrain=terrain, north_deg=nd)
            wind.validate()
            view = None
            stop = threading.Event()

            def work() -> dict:
                nonlocal view
                if frames_dir is not None:
                    try:
                        view = rhino_view.show(send, str(frames_dir))
                    except Exception as exc:  # noqa: BLE001 - no Rhino: the study still runs
                        view = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
                res = study.run_study(bodies, wind, resolution=resolution, pedestrian_height=float(pedestrian_height),
                                      margins=margins, label=label, units_to_m=units,
                                      frames_dir=str(frames_dir) if frames_dir else None,
                                      stop=stop.is_set, display=display, max_flow_throughs=float(max_flow_throughs),
                                      on_frame=progress)
                if case:
                    res["weather_case"] = case
                res["live_view"] = view
                res["next_step"] = (f"show_environment_result('{res['run_id']}', metric='wind_ratio') bakes it into "
                                    "the document; clear_wind_view() removes the live view")
                return res

            job_id = f"job-wind-{uuid.uuid4().hex[:8]}"

            def progress(fr: dict) -> None:
                with ET._JOBS_LOCK:
                    j = ET.JOBS.get(job_id)
                    if j is not None:
                        j["progress"] = {"state": fr["state"], "progress": fr["progress"],
                                         "flow_throughs": fr["flow_throughs"]}

            if not background:
                STOPS["__fg__"] = stop
                try:
                    return work()
                finally:
                    STOPS.pop("__fg__", None)
            STOPS[job_id] = stop
            with ET._JOBS_LOCK:
                ET.JOBS[job_id] = {"state": "running", "kind": "wind", "started": time.time()}

            def runner():
                try:
                    result = work()
                    st = "done" if result.get("status") == "success" else "error"
                    with ET._JOBS_LOCK:
                        ET.JOBS[job_id].update(state=st, result=result, finished=time.time())
                except Exception as exc:  # noqa: BLE001
                    if frames_dir is not None:
                        try:
                            (frames_dir / "status.json").write_text(
                                '{"state": "error", "done": true, "message": %s}' % __import__("json").dumps(str(exc)[:300]),
                                encoding="utf-8")
                        except OSError:
                            pass
                    with ET._JOBS_LOCK:
                        ET.JOBS[job_id].update(state="error", result=ET._err(f"{type(exc).__name__}: {exc}"),
                                               finished=time.time())
                finally:
                    STOPS.pop(job_id, None)

            threading.Thread(target=runner, name=job_id, daemon=True).start()
            return {"status": "running", "job_id": job_id, "wind": {k: v for k, v in wind.__dict__.items()},
                    "weather_case": case, "live_view_folder": str(frames_dir) if frames_dir else None,
                    "next_step": f"get_environment_run('{job_id}') until it is no longer 'running'; stop_wind('{job_id}') "
                                 "ends it early with the mean so far"}
        except ET.INPUT_ERRORS as exc:
            return ET._bridge_errors(exc)

    @mcp.tool(annotations=ET.WRITES)
    def stop_wind(job_id: str = "") -> dict:
        """(BETA) Stop a running wind study (job_id from analyze_wind; empty = all). It finishes with the mean so
        far and saves the run (marked as not converged)."""
        ids = [job_id] if job_id else list(STOPS)
        hit = [j for j in ids if j in STOPS]
        for j in hit:
            STOPS[j].set()
        return {"status": "success" if hit else "error", "stopped": hit,
                **({} if hit else {"message": "No running wind study with that id"})}

    @mcp.tool(annotations=ET.WRITES)
    def clear_wind_view() -> dict:
        """(BETA) Remove the live wind view from the Rhino viewports (it never touches the document; baked
        results stay)."""
        try:
            return rhino_view.show(send, None)
        except ET.INPUT_ERRORS as exc:
            return ET._bridge_errors(exc)

    return {"wind_rose": wind_rose, "analyze_wind": analyze_wind, "stop_wind": stop_wind, "clear_wind_view": clear_wind_view}
