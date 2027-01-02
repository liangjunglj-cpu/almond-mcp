"""MCP tools for the wind study, registered by environment_tools.register."""
from __future__ import annotations

import math
import threading
import time
import uuid
from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from almond_mcp.tool_params import EpwPath, NorthDeg, RunLabel, one_of

STOPS: dict[str, threading.Event] = {}
SOLVING = threading.Lock()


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
    def wind_rose(
        epw_path: EpwPath,
        months: Annotated[list[int] | None, Field(description="Months to count (1-12); default: the whole year.")] = None,
        hours: Annotated[list[int] | None, Field(description=(
            "[start, end): hours of the day to count, e.g. [12, 18]; default: all."))] = None,
        mode: Annotated[Literal["prevailing", "strong", "annual_mean"], Field(description=(
            "Wind case to return. prevailing: most frequent direction at its mean speed; strong: direction with the highest "
            "95th-percentile speed, at that speed; annual_mean: most frequent direction at the overall mean speed."))]
            = "prevailing",
    ) -> dict:
        """(BETA) Wind rose of a weather file and the wind case a study would use. Needs no Rhino. Returns 16 sectors
        with hours, frequency, mean and 95th-percentile speed at 10 m, and the case for analyze_wind."""
        try:
            w = ET._weather(epw_path)
            filt = {"months": months, "hours": tuple(hours) if hours else None}
            case = WX.case_from_weather(w, mode, **filt)
            return {"status": "success", "location": w.location.label(), "rose": case.pop("rose"), "case": case}
        except ET.INPUT_ERRORS as exc:
            return ET._err(f"{type(exc).__name__}: {exc}")

    @mcp.tool(annotations=ET.WRITES)
    def analyze_wind(
        geometry_guids: Annotated[list[str] | None, Field(description=(
            "Buildings and terrain (GUIDs), unless blocks; default: all visible."))] = None,
        terrain_guids: Annotated[list[str] | None, Field(description=(
            "Objects that are ground (GUIDs); default: those whose layer or name says terrain, ground or topo."))] = None,
        blocks: Annotated[list[dict] | None, Field(description=(
            "Massing to study instead of Rhino geometry, m: [{x, y, width, depth, height, rotation_deg, z}]; x, y is the "
            "centre, the last two may be left out."))] = None,
        epw_path: Annotated[str, Field(description=(
            "Weather file (.epw) to take the wind from when speed or direction is left out."))] = "",
        wind_mode: Annotated[str, one_of("With epw_path: the wind case, as in wind_rose.",
                                         "prevailing", "strong", "annual_mean")] = "prevailing",
        speed: Annotated[float | None, Field(description="Wind speed, m/s, 0.5 to 60.")] = None,
        direction: Annotated[float | None, Field(description="Where the wind comes from, degrees clockwise from north.")] = None,
        reference: Annotated[Literal["station", "site"], Field(description=(
            "Where speed was measured. station: a weather station in open country, carried over to the site's terrain; "
            "site: at the site itself."))] = "station",
        reference_height: Annotated[float, Field(ge=2, le=200, description="Height at which speed was measured, m.")] = 10.0,
        terrain: Annotated[str, Field(description=(
            "Surroundings, EN 1991-1-4 category: 0 sea, I lakes, II open country, III suburb, IV city centre; or a "
            "roughness length z0 in m."))] = "III",
        north_deg: NorthDeg = None,
        resolution: Annotated[Literal["preview", "standard", "fine"], Field(description=(
            "Cell size: finer is slower. preview takes seconds on a laptop graphics card."))] = "preview",
        margins: Annotated[Literal["compact", "guideline"], Field(description=(
            "Space around the site. guideline: as large as the AIJ guidelines ask, for a final check."))] = "compact",
        pedestrian_height: Annotated[float, Field(description="Height above the ground of the result, m.")] = 1.5,
        display: Annotated[Literal["ratio", "speed"], Field(description=(
            "What the live view shows. ratio: speed over open-ground speed (above 1 windier, below 1 sheltered); "
            "speed: m/s."))] = "ratio",
        live: Annotated[bool, Field(description="Draw the flow in the Rhino viewports while it runs.")] = True,
        label: RunLabel = "",
        background: Annotated[bool, Field(description=(
            "Return a job_id at once, to poll with get_environment_run; false: wait for the result."))] = True,
        max_flow_throughs: Annotated[float, Field(description=(
            "Longest run, in passes of the wind through the domain; it ends earlier once settled."))] = 4.0,
    ) -> dict:
        """(BETA) Wind around buildings for one direction and speed, simulated in 3D and drawn live in the Rhino viewports.
        Give speed and direction, or epw_path. Runs on the graphics card, else much slower on the processor. Use it to see
        where wind speeds up or is sheltered at pedestrian height. Stop early with stop_wind; draw the finished run into the
        document with show_environment_result(run_id, metric='wind_ratio'). Indicative: one steady wind, modelled
        turbulence; read the result's confidence block. Not a wind-comfort assessment or a certified wind study."""
        try:
            if resolution not in ("preview", "standard", "fine"):
                return ET._err("resolution must be preview, standard or fine")
            if display not in ("ratio", "speed"):
                return ET._err("display must be ratio or speed")
            if not 1.5 <= float(max_flow_throughs) <= 20:
                return ET._err("max_flow_throughs must be between 1.5 and 20: the first pass only builds the wind up")
            study.R.pick_backend()                      # a missing package is said now, not by a job that fails later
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
                wanted = list(geometry_guids or [])
                if wanted:
                    wanted = list(dict.fromkeys(wanted + list(terrain_guids or [])))
                data = ET._export(send, wanted)
                found = {str(o.get("guid", "")).lower() for o in data.get("objects", [])}
                lost = [g for g in terrain_guids or [] if str(g).lower() not in found]
                if lost:
                    return ET._err(f"terrain_guids not found among the studied objects: {', '.join(map(str, lost[:5]))}")
                bodies = D.bodies_from_export(data, terrain_guids)
                units = float(data.get("units_to_m", 1.0))
            nd = ET._north(data, north_deg)
            case = None
            if speed is None or direction is None:
                if not epw_path:
                    return ET._err("Give speed and direction, or epw_path (with wind_mode) to take them from the weather file.")
                case = WX.case_from_weather(ET._weather(epw_path), wind_mode, direction if speed is None else None)
                speed = case["speed"] if speed is None else speed
                direction = case["direction"] if direction is None else direction
                case.pop("rose", None)
            wind = D.Wind(speed=float(speed), direction=float(direction) % 360.0, reference_height=float(reference_height),
                          reference=reference, terrain=terrain, north_deg=nd)
            wind.validate()
            view = None
            stop = threading.Event()

            def work() -> dict:
                while not SOLVING.acquire(timeout=0.5):           # one study at a time: two would share the card's memory
                    if stop.is_set():
                        raise ValueError("Stopped while waiting for another wind study to finish. Nothing was calculated.")
                try:
                    return solve()
                finally:
                    SOLVING.release()

            def solve() -> dict:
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
                                      source="blocks" if blocks else "model",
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
                STOPS[job_id] = stop
                try:
                    return work()
                finally:
                    STOPS.pop(job_id, None)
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
    def stop_wind(
        job_id: Annotated[str, Field(description="From analyze_wind; default: every running wind study.")] = "",
    ) -> dict:
        """(BETA) Stop a running wind study and keep its result so far. The run is saved with the mean up to then, marked as
        not converged."""
        ids = [job_id] if job_id else list(STOPS)
        hit = [j for j in ids if j in STOPS]
        for j in hit:
            STOPS[j].set()
        return {"status": "success" if hit else "error", "stopped": hit,
                **({} if hit else {"message": "No running wind study with that id"})}

    @mcp.tool(annotations=ET.WRITES)
    def clear_wind_view() -> dict:
        """(BETA) Remove the live wind view from the Rhino viewports. The document is not changed, and results drawn into it
        stay."""
        try:
            return rhino_view.show(send, None)
        except ET.INPUT_ERRORS as exc:
            return ET._bridge_errors(exc)

    return {"wind_rose": wind_rose, "analyze_wind": analyze_wind, "stop_wind": stop_wind, "clear_wind_view": clear_wind_view}
