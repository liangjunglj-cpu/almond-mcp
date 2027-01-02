"""MCP tools for environmental analysis (climate, sun, daylight, solar radiation, thermal comfort and
energy). Registered on the Almond server by ``register``; the analysis itself lives in
``almond_mcp.environment`` and runs in this process, so only geometry export and result drawing
touch Rhino."""
from __future__ import annotations

import json
import math
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, Callable, Literal

import numpy as np
from pydantic import Field

from almond_mcp import paths
from almond_mcp.environment import comfort, daylight, epw, rhino, render, scene as scenemod, solar, studies, thermal
from almond_mcp.tool_params import (SHOEBOX_KEYS, Background, ContextGuids, Day, EdgeOffset, EpwPath, FloorGuids,
                                    GroundReflectance, Guids, Materials, Month, Months, NorthDeg, PointInTime,
                                    Quality, RunLabel, Shoebox, ShowInRhino, WorkPlane, one_of)

Sender = Callable[[bytes, float], str]

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
WRITES = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}


# Background jobs: a long study on a real model can outlast the MCP client's request timeout, so the
# analyze tools can run in a thread and hand back a job id at once (poll with get_environment_run).
JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def _params(fn, values: dict) -> dict:
    """The call's own arguments (locals() also holds closure names), with background switched off."""
    import inspect
    out = {k: values[k] for k in inspect.signature(fn).parameters if k in values}
    out["background"] = False
    return out


def _start_job(kind: str, work: Callable[[], dict]) -> dict:
    job_id = f"job-{kind}-{uuid.uuid4().hex[:8]}"
    with _JOBS_LOCK:
        JOBS[job_id] = {"state": "running", "kind": kind, "started": time.time()}

    def run():
        try:
            result = work()
            state = "done" if result.get("status") == "success" else "error"
            with _JOBS_LOCK:
                JOBS[job_id].update(state=state, result=result, finished=time.time())
        except Exception as exc:  # noqa: BLE001 - a job must always end in a readable state
            with _JOBS_LOCK:
                JOBS[job_id].update(state="error", result=_err(f"{type(exc).__name__}: {exc}"), finished=time.time())

    threading.Thread(target=run, name=job_id, daemon=True).start()
    return {"status": "running", "job_id": job_id,
            "next_step": f"get_environment_run('{job_id}') until its status is no longer 'running'"}


def _job_status(job_id: str) -> dict | None:
    with _JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return None
        if job["state"] == "running":
            out = {"status": "running", "job_id": job_id, "kind": job["kind"],
                   "elapsed_s": round(time.time() - job["started"], 1)}
            if job.get("progress"):
                out["progress"] = job["progress"]
            return out
        out = dict(job["result"])
        out["job_id"] = job_id
        return out


def _err(message: str, **extra) -> dict:
    return {"status": "error", "message": message, **extra}


def _shoebox(spec: dict, materials: dict | None, north_deg: float | None):
    """(Shoebox, Scene) for a shoebox study, with the call's material overrides applied."""
    box = studies.shoebox_from_spec(spec)
    sc = box.build({k: scenemod.material_from_spec(k, v) for k, v in (materials or {}).items()})
    sc.north_deg = float(north_deg or 0.0)
    return box, sc


def _weather(epw_path: str):
    if not epw_path:
        raise ValueError("epw_path is required: the full path to an EnergyPlus weather file (.epw), "
                         "e.g. from climate.onebuilding.org")
    return epw.load(epw_path)


def _execute(send: Sender, script: str, timeout: float) -> dict:
    reply = json.loads(send(json.dumps({"type": "execute", "script": script}).encode("utf-8"), timeout))
    if not isinstance(reply, dict) or reply.get("status") != "success":
        msg = reply.get("message") or reply.get("error") or reply if isinstance(reply, dict) else reply
        raise RuntimeError(f"Rhino script failed: {str(msg)[:600]}")
    return reply


def _export(send: Sender, guids: list[str]) -> dict:
    out_dir = paths.user_data_dir() / "environment" / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{uuid.uuid4().hex}.json"
    try:
        _execute(send, rhino.export_script(guids, str(out)), 240.0)
        if not out.is_file():
            raise RuntimeError("The Rhino export wrote no file")
        data = json.loads(out.read_text(encoding="utf-8"))
    finally:
        try:
            out.unlink()
        except OSError:
            pass
    if data.get("missing"):
        raise ValueError(f"These GUIDs are not in the Rhino document: {data['missing'][:5]}")
    if not data.get("objects"):
        raise ValueError("Nothing to analyse: the export produced no meshable geometry (surfaces, polysurfaces, "
                         "extrusions, meshes, SubD or blocks of them)")
    return data


def _north(data: dict | None, north_deg: float | None) -> float:
    if north_deg is not None:
        return float(north_deg)
    if data and data.get("rhino_north_deg") is not None:
        # Rhino's Sun panel: north measured counter-clockwise from +X (90 = +Y)
        return float(data["rhino_north_deg"]) - 90.0
    return 0.0


def _geometry(send: Sender, grid_guids, geometry_guids, materials, glazing, north_deg):
    """(export data, scene) for a Rhino study. geometry_guids empty = every visible object."""
    ids = list(dict.fromkeys(list(geometry_guids or []) + (list(grid_guids or []) if geometry_guids else [])))
    data = _export(send, ids)
    scene = scenemod.scene_from_export(data, materials, glazing or scenemod.DEFAULT_GLAZING)
    scene.north_deg = _north(data, north_deg)
    return data, scene


def _draw(send: Sender, run_id: str, metric: str = "", vmin=None, vmax=None, units_to_m: float | None = None) -> dict:
    result, arrays = studies.load_run(run_id)
    if "cells" not in arrays:
        return _err(f"Run {run_id} has no sensor grid to draw (thermal runs report per zone).")
    metrics = result.get("display_metrics") or []
    metric = metric or (metrics[0] if metrics else "")
    if metric not in arrays:
        return _err(f"Metric '{metric}' is not in run {run_id}; available: {metrics}")
    unit, lo, hi, ramp, title = studies.DISPLAY.get(metric, ("", None, None, "viridis", metric))
    vals = arrays[metric].astype(float) * (100.0 if metric in studies.PERCENT_METRICS else 1.0)
    lo, hi = render.nice_range(vals, vmin if vmin is not None else lo, vmax if vmax is not None else hi)
    colors = render.colorize(vals, lo, hi, ramp)
    quads, labels = render.legend_geometry(arrays["cells"], lo, hi, unit, title, ramp, normals=arrays.get("normals"))
    scale = units_to_m or float(result.get("inputs", {}).get("units_to_m") or 1.0)
    if result.get("inputs", {}).get("source") == "blocks":      # studied without a model: draw in the open one's units
        from .environment.wind import rhino_view
        scale = float(rhino_view.doc_info(send, rhino_view.live_root().parent)["units_to_m"])
    text = rhino.draw_file(arrays["cells"], colors, scale, labels, quads)
    # Python writes, Rhino reads: the temp folder, never user_data_dir (see paths.exchange_dir)
    f = paths.exchange_dir() / f"draw-{uuid.uuid4().hex}.txt"
    f.write_text(text, encoding="utf-8")
    try:
        reply = _execute(send, rhino.draw_script(str(f), f"{result.get('label', run_id)} {metric}", run_id), 120.0)
    finally:
        try:
            f.unlink()
        except OSError:
            pass
    return {"status": "success", "metric": metric, "range": [lo, hi], "unit": unit,
            "layer": f"{rhino.RESULT_ROOT}::{rhino.safe_label(result.get('label', run_id) + ' ' + metric)}",
            "guids": reply.get("guids") or reply.get("created_guids") or []}


# what a bad input can raise in the engine; answered as status=error, never as a crash
INPUT_ERRORS = (ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError, OverflowError, MemoryError,
                OSError, RuntimeError)


def _bridge_errors(exc: Exception) -> dict:
    if isinstance(exc, ConnectionRefusedError):
        return _err("Rhino is not reachable: open Rhino 8 with the almondbridge plugin, or use shoebox=... to analyse "
                    "a parametric room without Rhino.")
    return _err(f"{type(exc).__name__}: {exc}")


def register(mcp, send: Sender) -> dict:
    """Register the environmental tools on ``mcp``; returns them by name."""

    @mcp.tool(annotations=READ_ONLY)
    def climate_summary(
        epw_path: EpwPath,
        hdd_base_c: Annotated[float, Field(description="Base of the heating degree days, degC.")] = 18.0,
        cdd_base_c: Annotated[float, Field(description="Base of the cooling degree days, degC.")] = 18.0,
        strategy_thresholds: Annotated[dict | None, Field(description=(
            'Changed strategy limits, e.g. {"comfort": {"t_max": 27}}; the reply lists all.'))] = None,
        include_psychrometric_bins: Annotated[bool, Field(description=(
            "Add the temperature x humidity-ratio histogram, for a psychrometric chart."))] = False,
        diurnal_chart: Annotated[bool, Field(description="Also write each month's average day as PNG, SVG and CSV.")] = False,
    ) -> dict:
        """(BETA) Climate of a site from an EPW weather file: temperature, humidity, sun, wind and passive-design hours. No
        Rhino needed. Returns data quality (every repaired or missing value counted), monthly values, degree days, design
        temperatures, wind rose, outdoor adaptive-comfort hours, indicative passive-strategy hours on the bioclimatic
        chart, and extreme_weeks: the warmest and coldest 7 days, with the file's own typical / extreme periods."""
        try:
            w = _weather(epw_path)
            out = {"status": "success", **studies.climate_report(w, hdd_base_c, cdd_base_c, strategy_thresholds,
                                                                 include_psychrometric_bins)}
            if diurnal_chart:
                ch = studies.climate_charts(w)
                out["diurnal"] = {"run_id": ch["run_id"], "files": ch["files"], "hours": ch["diurnal"]["hours"]}
            return out
        except (ValueError, OSError) as exc:
            return _err(str(exc))

    @mcp.tool(annotations=READ_ONLY)
    def sun_path(
        epw_path: Annotated[str, Field(description=(
            "Full path of the site's weather file (.epw); replaces latitude, longitude and time_zone."))] = "",
        latitude: Annotated[float | None, Field(description="Degrees, north positive.")] = None,
        longitude: Annotated[float | None, Field(description="Degrees, east positive.")] = None,
        time_zone: Annotated[float | None, Field(description="Hours from UTC, e.g. 8.")] = None,
        month: Month = 6,
        day: Day = 21,
        north_deg: Annotated[float, Field(description=(
            "True north from the model's +Y, degrees counter-clockwise; turns the sun vectors."))] = 0.0,
        include_diagram: Annotated[bool, Field(description=(
            "Add the sun-path diagram: the 21st of each month and hourly analemmas."))] = False,
    ) -> dict:
        """(BETA) Sun positions at a site on one day: sunrise, solar noon, sunset, day length, and altitude, azimuth and sun
        vector per hour. Give epw_path, or latitude, longitude and time_zone; no Rhino needed. Azimuth is clockwise from
        true north; times are local standard time."""
        try:
            if epw_path:
                loc = _weather(epw_path).location
                lat, lon, tz = loc.latitude, loc.longitude, loc.time_zone
            else:
                if latitude is None or longitude is None or time_zone is None:
                    return _err("Give epw_path, or latitude, longitude and time_zone.")
                lat, lon, tz = float(latitude), float(longitude), float(time_zone)
                if not (-90 <= lat <= 90 and -180 <= lon <= 180 and -12 <= tz <= 14):
                    return _err("latitude, longitude or time_zone out of range")
            solar.hour_index(month, day, 12)                 # validates month and day
            doy = int(epw.MONTH_START[month - 1] + day)
            t = np.arange(0, 24.01, 1.0)
            sp = solar.sun_position(lat, lon, tz, np.full_like(t, doy), t)
            vec = solar.direction_vector(sp["altitude"], sp["azimuth"], north_deg)
            hours = [{"hour": float(h), "altitude": round(float(a), 2), "azimuth": round(float(z), 2),
                      "vector": np.round(v, 4).tolist()} for h, a, z, v in zip(t, sp["altitude"], sp["azimuth"], vec) if a > -1]
            out = {"status": "success", "latitude": lat, "longitude": lon, "time_zone": tz, "date": f"{month}/{day}",
                   "events": solar.day_events(lat, lon, tz, doy), "hourly": hours,
                   "note": "Local standard time (no daylight saving)."}
            if include_diagram:
                out["diagram"] = solar.sun_path(lat, lon, tz, north_deg)
            return out
        except (ValueError, OSError) as exc:
            return _err(str(exc))

    @mcp.tool(annotations=WRITES)
    def shadow_study(
        epw_path: EpwPath,
        month: Month = 3,
        day: Day = 20,
        times: Annotated[list[str] | None, Field(description=(
            'Local standard times "HH:MM" (no daylight saving; 12:00 is not solar noon); default 09:00, 12:00, 15:00.'))] = None,
        geometry_guids: ContextGuids = None,
        shoebox: Shoebox = None,
        pixels: Annotated[int, Field(ge=160, le=2000, description="Size of each plan, pixels.")] = 560,
        north_deg: NorthDeg = None,
        rhino_view: Annotated[str, Field(description=(
            'Also capture this Rhino viewport, e.g. "Perspective", with the document sun at each position (restored '
            "afterwards)."))] = "",
        rhino_display_mode: Annotated[str, Field(description=(
            "Display mode of those captures; its settings decide whether shadows show."))] = "Rendered",
    ) -> dict:
        """(BETA) Sun and shadow study for a date: shadow plans of the model seen from above, side by side on one PNG sheet.
        Ray traced on the scene the daylight and thermal studies use: closed room volumes are left out, glazing casts no
        shadow. Each shot also reports its solar time."""
        from almond_mcp.environment import shadows
        try:
            loc = _weather(epw_path).location
            run_id = studies.new_run_id("sun")
            d = studies.runs_dir() / run_id
            d.mkdir(parents=True, exist_ok=True)
            if shoebox:
                sc = scenemod.Shoebox(**shoebox).build()
                sc.north_deg = float(north_deg or 0.0)
            else:
                data, sc = _geometry(send, [], geometry_guids, None, None, north_deg)
                sc = shadows.without_room_volumes(sc, data)
            st = shadows.study(sc, loc, month, day, times, str(d / f"shadow-plans-{month:02d}{day:02d}.png"), int(pixels))
            rows, notes = st["shots"], st["notes"]
            files = {"shadow_plans": st["sheet"]}
            if rhino_view and not shoebox:
                shots = [(a, z, str(d / f"rhino-{month:02d}{day:02d}-{r['time'].replace(':', '')}.png")) for (a, z), r in zip(st["suns"], rows)]
                _execute(send, rhino.sun_views_script(shots, rhino_view, 1600, 1000, rhino_display_mode, True), 300.0)
                for (_, _, p), row in zip(shots, rows):
                    if Path(p).is_file():
                        row["rhino_png"] = p
                if not all("rhino_png" in r for r in rows):
                    notes.append(f"Some Rhino captures were not written: is display mode '{rhino_display_mode}' available?")
            result = {"status": "success", "run_id": run_id, "site": loc.label(), "date": st["date"],
                      "time_convention": st["time_convention"], "north_deg": st["north_deg"], "shots": rows, "files": files,
                      "plan": st["plan"], "notes": notes}
            studies.save_run(run_id, dict(result, study="shadow_study", label=f"shadows {month}/{day}"), None, {})
            return result
        except (ValueError, OSError) as exc:
            return _err(str(exc))
        except Exception as exc:  # noqa: BLE001
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def analyze_daylight(
        epw_path: Annotated[str, Field(description=(
            "Full path of the weather file (.epw). Needed for annual, and point_in_time unless the sky is overcast or "
            "uniform; adds EN 17037 targets to daylight_factor."))] = "",
        study: Annotated[Literal["annual", "daylight_factor", "point_in_time"], Field(description=(
            "annual: the weather year. daylight_factor: CIE overcast sky. point_in_time: one hour."))] = "annual",
        grid_guids: FloorGuids = None,
        geometry_guids: ContextGuids = None,
        shoebox: Shoebox = None,
        quality: Quality = "medium",
        grid_spacing_m: Annotated[float, Field(ge=0.1, le=20, description="Sensor spacing, m.")] = 0.6,
        work_plane_m: WorkPlane = 0.76,
        edge_offset_m: EdgeOffset = 0.0,
        materials: Materials = None,
        glazing: Annotated[str, Field(description=(
            "Rhino only: library glazing for generic glass; default glazing_double_lowe."))] = "",
        shade_transmittance: Annotated[float | None, Field(ge=0, le=1, description=(
            "Diffuse transmittance of closed shades; default 0.15."))] = None,
        dynamic_shading: Annotated[bool, Field(description=(
            "Annual: shades close when over 2 % of sensors get over 1000 lux of direct sun."))] = True,
        aperture_grouping: Annotated[str, one_of(
            "Which windows share a shade: by facade direction, each object, or all.",
            "orientation", "object", "single")] = "orientation",
        occupied_hours: Annotated[list[float] | None, Field(description=(
            "Annual: [start, end] hour; default [8, 18], as LM-83."))] = None,
        weekdays_only: Annotated[bool, Field(description="Annual: Monday to Friday only (LM-83: every day).")] = False,
        da_threshold_lux: Annotated[float, Field(description="Annual: lux that counts as daylit.")] = 300.0,
        point_in_time: PointInTime = None,
        views: Annotated[list[dict] | None, Field(description=(
            'Annual: eye points for glare (DGPs), [{"position": [x, y, z], "direction": [dx, dy, dz]}] in metres.'))] = None,
        ground_reflectance: GroundReflectance = 0.2,
        north_deg: NorthDeg = None,
        probes: Annotated[list[list[float]] | None, Field(description=(
            "Points [x, y] or [x, y, z], m, where every metric is reported (nearest sensor)."))] = None,
        probe_distance_from_window_m: Annotated[float | None, Field(description=(
            "Shoebox: a probe on the centreline this far from the facade, m."))] = None,
        show_in_rhino: ShowInRhino = True,
        label: RunLabel = "",
        background: Background = False,
    ) -> dict:
        """(BETA) Daylight simulation of rooms by daylight coefficients (Almond's own engine): sDA, ASE, daylight factor, lux,
        glare. Give grid_guids in Rhino, or a shoebox (no Rhino). annual returns sDA300/50% and ASE1000,250h per IES
        LM-83, DA, cDA, UDI, mean lux and EN 17037 daylight provision.

        A Rhino object's material comes from the materials override, its construction, its user text almond:env_material or
        its layer / object / render-material name (glass, window, floor, ceiling, wall, roof, ground, context, shading,
        furniture ...), else its orientation. The reply lists every classification: check it before trusting the numbers.
        Saves the run with PNG plans; show_environment_result draws another metric."""
        if background:
            fn = getattr(analyze_daylight, "fn", analyze_daylight)
            args = _params(fn, locals())
            return _start_job("daylight", lambda: fn(**args))
        try:
            if study not in ("annual", "daylight_factor", "point_in_time"):
                return _err("study must be 'annual', 'daylight_factor' or 'point_in_time'.")
            sky = (point_in_time or {}).get("sky", "epw")
            needs_site = study == "annual" or (study == "point_in_time" and sky not in studies.SUNLESS_SKIES)
            weather = _weather(epw_path) if (epw_path or needs_site) else None
            occ = occupied_hours or [8.0, 18.0]
            if len(occ) != 2:
                return _err("occupied_hours must be [start, end]")
            if not 0.1 <= grid_spacing_m <= 20:
                return _err("grid_spacing_m must be between 0.1 and 20")
            inputs = {"epw_path": epw_path, "grid_spacing_m": grid_spacing_m, "work_plane_m": work_plane_m,
                      "materials": materials, "glazing": glazing, "shade_transmittance": shade_transmittance}
            if shoebox:
                box, sc = _shoebox(shoebox, materials, north_deg)
                grid = box.floor_grid(sc, grid_spacing_m, work_plane_m, edge_offset_m)
                inputs.update(shoebox=box.__dict__, units_to_m=1.0)
                show_in_rhino = False
                if probe_distance_from_window_m is not None:
                    probes = list(probes or []) + [box.to_scene([box.width / 2, float(probe_distance_from_window_m),
                                                                 work_plane_m])[0].tolist()]
            else:
                if not grid_guids:
                    return _err("Give grid_guids (the floor surfaces to analyse), or a shoebox to study without Rhino.")
                data, sc = _geometry(send, grid_guids, geometry_guids, materials, glazing, north_deg)
                grid = studies.grid_from_export(data, sc, grid_guids, grid_spacing_m, work_plane_m, edge_offset_m)
                inputs.update(grid_guids=grid_guids, geometry_guids=geometry_guids or "all visible",
                              units_to_m=data.get("units_to_m"), document_units=data.get("units"))
            studies.apply_shade_transmittance(sc, shade_transmittance)
            grid, dropped = studies.drop_enclosed_sensors(sc, grid)
            res = studies.run_daylight(sc, grid, weather, study, quality, label, (float(occ[0]), float(occ[1])),
                                       weekdays_only, dynamic_shading, aperture_grouping, da_threshold_lux,
                                       point_time=point_in_time, views=views, ground_reflectance=ground_reflectance,
                                       inputs=inputs, dropped=dropped, probes=probes)
            res["status"] = "success"
            if show_in_rhino:
                try:
                    res["rhino"] = _draw(send, res["run_id"], "", units_to_m=inputs.get("units_to_m"))
                except Exception as exc:  # noqa: BLE001 - drawing must not lose the analysis
                    res["rhino"] = _err(f"Results saved, but drawing them failed: {exc}")
            res["next_steps"] = ("show_environment_result(run_id, metric=...) to draw another metric; "
                                 "list_environment_runs to compare options.")
            return res
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def compare_daylight_cases(
        epw_path: EpwPath,
        cases: Annotated[list[dict], Field(min_length=1, max_length=12, description=(
            'Each changes some of base: {"id": "ID3", "shoebox": {...}, "materials": {...}, "glazing": '
            '"glazing_triple_lowe", "shade_transmittance": 0.1, "static_shade_transmittance": 0.14}.'))],
        base: Annotated[dict | None, Field(description=(
            f"What every case starts from, same keys as a case. shoebox: any of {SHOEBOX_KEYS}. shade_transmittance: the "
            "dynamic shade that closes against direct sun. static_shade_transmittance: a blind kept down all year, which "
            "multiplies the glazing's transmittance."))] = None,
        quality: Quality = "medium",
        grid_spacing_m: Annotated[float, Field(gt=0, description="Sensor spacing, m.")] = 0.6,
        work_plane_m: WorkPlane = 0.76,
        edge_offset_m: EdgeOffset = 0.5,
        probe_distance_from_window_m: Annotated[float, Field(description=(
            "Probe on the centreline, distance from the facade, m."))] = 2.0,
        view_out: Annotated[bool, Field(description="Also assess EN 17037 view out.")] = True,
        view_height_m: Annotated[float, Field(description="Eye height for view out, m.")] = 1.2,
        label: RunLabel = "",
        background: Background = False,
    ) -> dict:
        """(BETA) Daylight of shoebox design cases side by side, with a bar chart per metric and a CSV table. No Rhino needed.
        Per case: mean daylight factor, annual sDA300/50 % and ASE, DA300 at the probe, EN 17037 daylight provision
        (area reaching 300 lx and 100 lx, and the level met) and view out."""
        if background:
            fn = getattr(compare_daylight_cases, "fn", compare_daylight_cases)
            args = _params(fn, locals())
            return _start_job("daylight-cases", lambda: fn(**args))
        from almond_mcp.environment import cases as cs, charts, en17037 as en
        try:
            weather = _weather(epw_path)
            base = base or {}
            if not cases or len(cases) > 12:
                return _err("Give 1..12 cases")
            run_id = studies.new_run_id("dlcases")
            d = studies.runs_dir() / run_id
            d.mkdir(parents=True, exist_ok=True)
            rows = []
            for k, case in enumerate(cases):
                bad = sorted(set(case) - {"id", "label", "shoebox", "materials", "glazing", "shade_transmittance",
                                          "static_shade_transmittance"})
                if bad:
                    return _err(f"case {k + 1}: unknown key(s) {bad}")
                spec = {**(base.get("shoebox") or {}), **(case.get("shoebox") or {})}
                if not spec:
                    return _err("Every case needs a shoebox (in base or in the case)")
                mats = {**(base.get("materials") or {}), **(case.get("materials") or {})}
                glazing = case.get("glazing", base.get("glazing"))
                if glazing:
                    spec["glazing"] = glazing
                static = case.get("static_shade_transmittance", base.get("static_shade_transmittance"))
                if static is not None:
                    if not 0.0 < float(static) <= 1.0:
                        return _err(f"case {k + 1}: static_shade_transmittance must be in (0, 1]")
                    gname = spec.get("glazing") or scenemod.DEFAULT_GLAZING
                    tau = scenemod.material_from_spec(gname, mats.get(gname)).transmittance
                    mats[gname] = {**(mats.get(gname) if isinstance(mats.get(gname), dict) else {}),
                                   "transmittance": round(float(tau) * float(static), 4)}
                shade = case.get("shade_transmittance", base.get("shade_transmittance"))
                cid = str(case.get("id") or f"case {k + 1}")
                row = {"id": cid, "label": str(case.get("label") or cid)}
                for study in ("daylight_factor", "annual"):
                    box = studies.shoebox_from_spec(spec)
                    sc = box.build({n: scenemod.material_from_spec(n, v) for n, v in mats.items()})
                    grid = box.floor_grid(sc, grid_spacing_m, work_plane_m, edge_offset_m)
                    studies.apply_shade_transmittance(sc, shade)
                    probe = box.to_scene([box.width / 2, probe_distance_from_window_m, work_plane_m])[0].tolist()
                    res = studies.run_daylight(sc, grid, weather, study, quality, f"{cid} {study}", probes=[probe],
                                               inputs={"shoebox": box.__dict__, "case": cid})
                    m = res["metrics"]
                    if study == "daylight_factor":
                        row.update(mean_df_pct=m["average_df_pct"], median_df_pct=m["median_df_pct"], df_run=res["run_id"])
                    else:
                        p = res["probes"][0]
                        prov = m.get("en17037", {})
                        row.update(sda_pct=m["sda_pct"], ase_pct=m["ase_pct"], da_at_probe_pct=p.get("da"),
                                   en17037_area_target_300lx_pct=prov.get("minimum", {}).get("area_meeting_target_pct"),
                                   en17037_area_minimum_100lx_pct=prov.get("minimum", {}).get("area_meeting_minimum_pct"),
                                   en17037_level=prov.get("level"), annual_run=res["run_id"])
                if view_out:
                    box = studies.shoebox_from_spec(spec)
                    sc = box.build({n: scenemod.material_from_spec(n, v) for n, v in mats.items()})
                    vg = box.floor_grid(sc, grid_spacing_m, view_height_m, edge_offset_m)
                    vs = en.view_summary(en.view_out(sc, vg.points), vg.cell_area)
                    row.update(view_out_area_pct=vs["area_at_least_pct"], view_out_level=vs["level_of_most_points"])
                rows.append(row)
            ids = [r["id"] for r in rows]
            files = {}
            for key, title, unit, refs in (
                    ("mean_df_pct", "Mean daylight factor", "DF %", [(2.0, "2 %", charts.GREEN)]),
                    ("sda_pct", "Spatial daylight autonomy sDA300/50%", "% of floor", [(55.0, "55 %", charts.GREEN)]),
                    ("da_at_probe_pct", f"Daylight autonomy DA300 at {probe_distance_from_window_m:g} m from the window", "% of hours", []),
                    ("en17037_area_target_300lx_pct", "EN 17037 minimum level: area reaching 300 lx", "% of floor", [(50.0, "50 %", charts.GREEN)]),
                    ("en17037_area_minimum_100lx_pct", "EN 17037 minimum level: area reaching 100 lx", "% of floor", [(95.0, "95 %", charts.GREEN)])):
                c = charts.bar_chart(ids, [r.get(key) for r in rows], title, unit, width=560, height=300, refs=refs)
                files[key] = charts.save(c, d / f"bars-{key.replace('_pct', '')}")
            keys = ["id", "label", "mean_df_pct", "median_df_pct", "sda_pct", "ase_pct", "da_at_probe_pct",
                    "en17037_area_target_300lx_pct", "en17037_area_minimum_100lx_pct", "en17037_level", "view_out_level"]
            lines = [",".join(keys)] + [",".join(str(r.get(k, "")) for k in keys) for r in rows]
            (d / "daylight-cases.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            files["table_csv"] = str(d / "daylight-cases.csv")
            result = {"status": "success", "run_id": run_id, "study": "daylight_cases", "label": label or "daylight cases",
                      "weather": weather.location.label(), "cases": rows, "files": files,
                      "settings": {"quality": quality, "grid_spacing_m": grid_spacing_m, "work_plane_m": work_plane_m,
                                   "edge_offset_m": edge_offset_m, "probe_distance_from_window_m": probe_distance_from_window_m,
                                   "view_height_m": view_height_m},
                      "notes": ["Reference lines on the charts are common targets (DF 2 %, sDA 55 %, EN 17037 minimum level "
                                "50 % / 95 % of the area), drawn for orientation only."]}
            studies.save_run(run_id, result, None, {})
            return result
        except (ValueError, OSError, RuntimeError, TypeError) as exc:
            return _bridge_errors(exc)

    def _en_scene(grid_guids, geometry_guids, shoebox, north_deg, height, spacing, edge, need_grid=True):
        """(scene, grid or None, inputs) for the EN 17037 tools: a shoebox, or Rhino geometry."""
        from almond_mcp.environment import shadows
        if shoebox:
            box = studies.shoebox_from_spec(shoebox)
            sc = box.build()
            sc.north_deg = float(north_deg or 0.0)
            grid = box.floor_grid(sc, spacing, height, edge) if need_grid else None
            return sc, grid, {"shoebox": box.__dict__, "units_to_m": 1.0}
        if need_grid and not grid_guids:
            raise ValueError("Give grid_guids (the floor surfaces of the rooms to assess), or a shoebox.")
        data, sc = _geometry(send, list(grid_guids or []), geometry_guids, None, None, north_deg)
        sc = shadows.without_room_volumes(sc, data)
        grid = studies.grid_from_export(data, sc, grid_guids, spacing, height, edge) if need_grid else None
        return sc, grid, {"grid_guids": grid_guids, "units_to_m": data.get("units_to_m")}

    @mcp.tool(annotations=WRITES)
    def en17037_view_out(
        grid_guids: FloorGuids = None,
        geometry_guids: ContextGuids = None,
        shoebox: Shoebox = None,
        view_height_m: Annotated[float, Field(description="Eye height above the floor, m.")] = 1.2,
        grid_spacing_m: Annotated[float, Field(ge=0.2, le=5, description="Viewpoint spacing, m.")] = 0.6,
        edge_offset_m: EdgeOffset = 0.5,
        north_deg: NorthDeg = None,
        show_in_rhino: ShowInRhino = True,
        label: RunLabel = "",
    ) -> dict:
        """(BETA) EN 17037 view out of the windows, ray traced on a grid: the share of the floor at each level, minimum to high.
        A viewpoint gets the lowest of three levels: horizontal sight angle (14 / 28 / 54 deg), outside distance (6 / 20 /
        50 m) and layers seen (landscape / one more / sky, landscape and ground). Writes plan PNGs. Indicative, by
        Almond's own implementation; not a certification."""
        from almond_mcp.environment import en17037 as en
        try:
            if not 0.2 <= grid_spacing_m <= 5:
                return _err("grid_spacing_m must be 0.2..5")
            sc, grid, inputs = _en_scene(grid_guids, geometry_guids, shoebox, north_deg, view_height_m, grid_spacing_m, edge_offset_m)
            if shoebox:
                show_in_rhino = False
            t0 = time.time()
            v = en.view_out(sc, grid.points)
            run_id = studies.new_run_id("viewout")
            arrays = {"view_level": v["level"].astype(float), "sight_angle_deg": v["sight_angle_deg"],
                      "outside_distance_m": np.minimum(v["outside_distance_m"], 999.0)}
            summ = en.view_summary(v, grid.cell_area)
            result = {"run_id": run_id, "study": "en17037_view_out", "label": label or "view out",
                      "metrics": summ, "inputs": {**inputs, "view_height_m": view_height_m, "grid_spacing_m": grid_spacing_m,
                                                  "edge_offset_m": edge_offset_m},
                      "grid": {"sensors": grid.n, "area_m2": round(grid.area, 2), "spacing_m": grid.spacing},
                      "display_metrics": list(arrays), "timing_s": round(time.time() - t0, 2),
                      "headline": "view out: " + ", ".join(f"{k} on {p} %" for k, p in summ["area_at_least_pct"].items()),
                      "notes": ["Indicative, by Almond's implementation of the EN 17037 Annex A view-out principles; "
                                "thresholds quoted by value. Glazing is treated as clear; frames and mullions modelled as "
                                "geometry reduce the sight angle."]}
            run_dir = studies.save_run(run_id, result, grid, arrays)
            result["images"] = studies._images(run_dir, grid, arrays, list(arrays), result["label"])
            result["run_dir"] = str(run_dir)
            result["status"] = "success"
            if show_in_rhino:
                try:
                    result["rhino"] = _draw(send, run_id, "view_level", units_to_m=inputs.get("units_to_m"))
                except Exception as exc:  # noqa: BLE001
                    result["rhino"] = _err(f"Results saved, but drawing them failed: {exc}")
            return result
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def en17037_sunlight(
        epw_path: EpwPath,
        month: Month = 3,
        day: Day = 21,
        date_range: Annotated[list[list[int]] | None, Field(description=(
            "Also scan every day from one [month, day] to another, e.g. [[2, 1], [3, 21]] (at most 120 days), with a "
            "chart."))] = None,
        geometry_guids: ContextGuids = None,
        shoebox: Shoebox = None,
        min_altitude_deg: Annotated[float, Field(ge=0, lt=60, description=(
            "Lowest sun that counts; the standard's value depends on the location."))] = 10.0,
        window_guids: Annotated[Guids, Field(description=(
            "Glazing to assess (GUIDs); default: glazing with a window construction, else all glazing, inside glass "
            "too."))] = None,
        north_deg: NorthDeg = None,
        label: RunLabel = "",
    ) -> dict:
        """(BETA) EN 17037 exposure to sunlight: the hours of direct sun each window gets on one day, and the level met. Taken
        at the window's centre on its inside face, with the building and surroundings blocking the sun. Levels: 1.5 h
        minimum, 3 h medium, 4 h high. The standard uses a day from 1 February to 21 March. Check the windows listed in
        the reply. Indicative design check, not a certification."""
        from almond_mcp.environment import en17037 as en
        try:
            loc = _weather(epw_path).location
            sc, _, inputs = _en_scene([], geometry_guids, shoebox, north_deg, 0, 1, 0, need_grid=False)
            run_id = studies.new_run_id("sunlight")
            d = studies.runs_dir() / run_id
            d.mkdir(parents=True, exist_ok=True)
            st = en.sunlight_study(sc, loc, month, day, d, date_range, min_altitude_deg, window_guids)
            st.pop("chart_svg", None)
            result = {"status": "success", "run_id": run_id, "study": "en17037_sunlight", "label": label or "sunlight",
                      **st, "inputs": inputs}
            studies.save_run(run_id, result, None, {})
            return result
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def analyze_solar_radiation(
        epw_path: EpwPath,
        grid_guids: Annotated[Guids, Field(description=(
            "Surfaces to analyse (GUIDs), unless shoebox; sensors go on the side that faces open sky."))] = None,
        geometry_guids: ContextGuids = None,
        shoebox: Shoebox = None,
        months: Annotated[Months, Field(description="e.g. [6, 7, 8]; default: all.")] = None,
        hours: Annotated[list[float] | None, Field(description="[start, end], local standard time; default: all day.")] = None,
        grid_spacing_m: Annotated[float, Field(gt=0, description="Sensor spacing, m.")] = 1.0,
        offset_m: Annotated[float, Field(description="Distance of sensors from the surface, m.")] = 0.05,
        bounces: Annotated[int, Field(description=(
            "Reflections to follow, off ground and neighbours too; 0: direct sky and sun only."))] = 1,
        quality: Quality = "draft",
        materials: Materials = None,
        ground_reflectance: GroundReflectance = 0.2,
        north_deg: NorthDeg = None,
        show_in_rhino: ShowInRhino = True,
        label: RunLabel = "",
        background: Background = False,
    ) -> dict:
        """(BETA) Incident solar irradiation (kWh/m2) and direct-sun hours on surfaces - roofs, facades, ground, a site. For the
        year or a period: Perez cumulative sky plus the sun traced hourly, shaded by every object in the model. Give
        grid_guids in Rhino, or a shoebox (its glazed facade, no Rhino). Returns totals, monthly means and PNG maps."""
        if background:
            fn = getattr(analyze_solar_radiation, "fn", analyze_solar_radiation)
            args = _params(fn, locals())
            return _start_job("radiation", lambda: fn(**args))
        try:
            weather = _weather(epw_path)
            inputs = {"epw_path": epw_path, "grid_spacing_m": grid_spacing_m, "offset_m": offset_m, "months": months,
                      "hours": hours, "materials": materials}
            if shoebox:
                box, sc = _shoebox(shoebox, materials, north_deg)
                sel = box.part_mask(sc, "facade") | box.part_mask(sc, "window")
                g0 = scenemod.grid_from_triangles(sc.vertices, sc.triangles[sel], grid_spacing_m, 0.0, 0.0, face_up=False)
                inputs.update(shoebox=box.__dict__, units_to_m=1.0)
                show_in_rhino = False
            else:
                if not grid_guids:
                    return _err("Give grid_guids (the surfaces to analyse), or a shoebox.")
                data, sc = _geometry(send, grid_guids, geometry_guids, materials, "", north_deg)
                g0 = studies.grid_from_export(data, sc, grid_guids, grid_spacing_m, 0.0, 0.0, face_up=False)
                inputs.update(grid_guids=grid_guids, units_to_m=data.get("units_to_m"), document_units=data.get("units"))
            grid, dropped = studies.orient_outward(g0, sc, offset_m)
            res = studies.run_radiation(sc, grid, weather, quality, months, hours, bounces, label, ground_reflectance, inputs,
                                        dropped=dropped)
            res["status"] = "success"
            if show_in_rhino:
                try:
                    res["rhino"] = _draw(send, res["run_id"], "kwh_m2", units_to_m=inputs.get("units_to_m"))
                except Exception as exc:  # noqa: BLE001
                    res["rhino"] = _err(f"Results saved, but drawing them failed: {exc}")
            return res
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def analyze_thermal(
        epw_path: EpwPath,
        zone_guids: Annotated[Guids, Field(description=(
            "Closed volumes, one per zone (GUIDs), unless shoebox. Glazing within 30 cm of a face is its window; "
            "faces shared by listed zones are adiabatic."))] = None,
        geometry_guids: Annotated[Guids, Field(description=(
            "Windows and shading objects (GUIDs); default: all visible."))] = None,
        shoebox: Shoebox = None,
        construction: Annotated[Literal["insulated", "typical", "uninsulated_masonry", "lightweight_tropical"], Field(
            description="Preset U-values and mass.")] = "typical",
        u_values: Annotated[dict | None, Field(description=(
            "W/m2K in place of the preset's. Keys: wall, roof, ground_floor, exposed_floor, window."))] = None,
        thermal_mass: Annotated[str, one_of(
            "Default: the construction's.", "very_light", "light", "medium", "heavy", "very_heavy")] = "",
        free_running: Annotated[bool, Field(description=(
            "No heating or cooling; test passive design with natural_ventilation_ach."))] = False,
        heating_setpoint_c: Annotated[float | None, Field(description="degC when occupied; null: no heating.")] = 20.0,
        cooling_setpoint_c: Annotated[float | None, Field(description="degC when occupied; null: no cooling.")] = 26.0,
        schedule: Annotated[Literal["office", "school", "residential", "bedroom", "always"], Field(
            description="Hours of people, lights and equipment.")] = "office",
        infiltration_ach: Annotated[float, Field(ge=0, description="Air leakage, always, air changes/h.")] = 0.3,
        ventilation_ach: Annotated[float | None, Field(ge=0, description=(
            "Fresh air when occupied, air changes/h, instead of the l/s rates."))] = None,
        ventilation_l_s_m2: Annotated[float | None, Field(ge=0, description=(
            "Fresh air when occupied, l/s per m2; default by schedule (office 1.4, school 4.0, others 0.42)."))] = None,
        natural_ventilation_ach: Annotated[float, Field(ge=0, description=(
            "Extra air changes/h with windows open; 0: never open."))] = 0.0,
        natural_ventilation_above_c: Annotated[float, Field(description="Windows open when inside is warmer, degC.")] = 24.0,
        occupancy_w_m2: Annotated[float, Field(description="Heat from people, W/m2 of floor.")] = 7.5,
        equipment_w_m2: Annotated[float, Field(description="Heat from equipment, W/m2 of floor.")] = 10.0,
        lighting_w_m2: Annotated[float, Field(description="Lighting power, W/m2 of floor.")] = 8.0,
        window_g: Annotated[float | None, Field(description="Solar factor of all windows; default: the glazing's.")] = None,
        window_u: Annotated[float | None, Field(description="U-value of all windows, W/m2K; default: the glazing's.")] = None,
        shading_g_factor: Annotated[float, Field(ge=0, le=1, description=(
            "Multiplies a window's g while its movable shade is down; 1: no shade."))] = 1.0,
        shading_min_outdoor_c: Annotated[float | None, Field(description=(
            "Shade stays up on days colder than this, degC, e.g. 12."))] = None,
        clothing_summer: Annotated[float, Field(description="clo, for PMV.")] = 0.5,
        clothing_winter: Annotated[float, Field(description="clo, for PMV.")] = 1.0,
        metabolic_rate: Annotated[float, Field(description="met (1.2: seated office work).")] = 1.2,
        air_speed: Annotated[float, Field(description="Indoors, m/s.")] = 0.1,
        materials: Materials = None,
        ground_z_m: Annotated[float | None, Field(description=(
            "z of the ground, m; default: a lowest floor is on the ground unless a building floor lies under it (then "
            "exposed to outside air)."))] = None,
        tm52_months: Annotated[Months, Field(description=(
            "Default May-September; south of the equator November-March."))] = None,
        heating_setback_c: Annotated[float | None, Field(ge=0, le=40, description=(
            "degC when unoccupied; default: off."))] = None,
        cooling_setback_c: Annotated[float | None, Field(ge=0, le=40, description=(
            "degC when unoccupied; default: off."))] = None,
        people_per_m2: Annotated[float | None, Field(ge=0, le=2, description=(
            "Their heat at metabolic_rate replaces occupancy_w_m2."))] = None,
        ventilation_l_s_person: Annotated[float | None, Field(ge=0, le=100, description=(
            "Fresh air per person, l/s, added to ventilation_l_s_m2 (0 if not given); needs people_per_m2, not with "
            "ventilation_ach."))] = None,
        heating_months: Annotated[Months, Field(description="e.g. [11, 12, 1, 2, 3]; default: all.")] = None,
        cooling_months: Annotated[Months, Field(description="Default: all.")] = None,
        ventilation_months: Annotated[Months, Field(description="Mechanical fresh air; default: all.")] = None,
        natural_ventilation_months: Annotated[Months, Field(description="Default: all.")] = None,
        natural_ventilation_min_outdoor_c: Annotated[float, Field(description=(
            "Windows stay shut when outside is colder, degC."))] = 12.0,
        shading_on_above_w_m2: Annotated[float, Field(description="Sun on the window that lowers the shade, W/m2.")] = 300.0,
        custom_schedule: Annotated[dict | None, Field(description=(
            'Own day profiles: {"occupancy": {"weekday": [24 fractions], "weekend": [24]}, "lighting": {...}, '
            '"equipment": {...}}.'))] = None,
        comfort_months: Annotated[Months, Field(description=(
            "Season of the adaptive EN 16798-1 hour counts; default: all."))] = None,
        lighting_control: Annotated[str, one_of(
            "Lights top up daylight on the work plane. Shoebox only (Rhino rooms: analyze_rooms); default: follow the "
            "schedule.", "continuous", "stepped", "on_off")] = "",
        lighting_target_lux: Annotated[float, Field(description="For lighting_control, 50-2000.")] = 300.0,
        lighting_steps: Annotated[int, Field(description="For stepped, 1-10.")] = 3,
        lighting_min_power: Annotated[float, Field(description="For continuous: lowest share of power, 0-1.")] = 0.1,
        export_csv: Annotated[bool, Field(description="Also write each zone's hourly results and energy balance.")] = False,
        north_deg: NorthDeg = None,
        label: RunLabel = "",
        background: Background = False,
    ) -> dict:
        """(BETA) Hourly thermal simulation of zones for a year: heating and cooling energy, peaks, temperatures and comfort.
        ISO 13790 5R1C per zone, solar gains ray traced on the real geometry. Give zone_guids in Rhino, or a shoebox (one
        exposed facade, no Rhino); for rooms with layered constructions use analyze_rooms. Returns kWh/m2, peak W/m2,
        adaptive ASHRAE 55 and EN 16798-1 (Cat II) hours, CIBSE TM52 overheating, PMV/PPD, and each zone's annual gains
        and losses per term."""
        if background:
            fn = getattr(analyze_thermal, "fn", analyze_thermal)
            args = _params(fn, locals())
            return _start_job("thermal", lambda: fn(**args))
        try:
            weather = _weather(epw_path)
            st = thermal.Settings(construction=construction, u_values=u_values or {}, mass=thermal_mass or None,
                                  infiltration_ach=infiltration_ach, ventilation_ach=ventilation_ach,
                                  ventilation_l_s_m2=ventilation_l_s_m2,
                                  heating_setpoint=None if free_running else heating_setpoint_c,
                                  cooling_setpoint=None if free_running else cooling_setpoint_c,
                                  schedule=schedule, occupancy_w_m2=occupancy_w_m2, equipment_w_m2=equipment_w_m2,
                                  lighting_w_m2=lighting_w_m2, natural_ventilation_ach=natural_ventilation_ach,
                                  natural_ventilation_on_above=natural_ventilation_above_c,
                                  shading_g_factor=shading_g_factor, shading_min_outdoor_c=shading_min_outdoor_c,
                                  window_u=window_u, window_g=window_g,
                                  clothing_summer=clothing_summer, clothing_winter=clothing_winter,
                                  metabolic_rate=metabolic_rate, air_speed=air_speed,
                                  heating_setback=heating_setback_c, cooling_setback=cooling_setback_c,
                                  people_per_m2=people_per_m2, ventilation_l_s_person=ventilation_l_s_person,
                                  heating_months=heating_months, cooling_months=cooling_months,
                                  ventilation_months=ventilation_months, natural_ventilation_months=natural_ventilation_months,
                                  natural_ventilation_min_outdoor=natural_ventilation_min_outdoor_c,
                                  shading_on_above_w_m2=shading_on_above_w_m2, custom_schedule=custom_schedule,
                                  comfort_months=comfort_months, tm52_months=tm52_months, lighting_control=lighting_control or None,
                                  lighting_target_lux=lighting_target_lux, lighting_steps=lighting_steps,
                                  lighting_min_power=lighting_min_power)
            st.validate()
            inputs = {"epw_path": epw_path, "materials": materials, "export_csv": export_csv}
            if shoebox:
                box, sc = _shoebox(shoebox, materials, north_deg)
                glass = next(m for m in sc.materials if m.name == box.glazing)
                zones = [thermal.zone_from_shoebox(box, sc, glass)]
                inputs["shoebox"] = box.__dict__
            else:
                if not zone_guids:
                    return _err("Give zone_guids (closed volumes, one per zone), or a shoebox.")
                ids = list(dict.fromkeys(list(geometry_guids or []) + list(zone_guids))) if geometry_guids else []
                data = _export(send, ids)
                sc = scenemod.scene_from_export(data, materials)
                sc.north_deg = _north(data, north_deg)
                zones = studies.zones_from_export(data, sc, zone_guids, ground_z_m)
                inputs.update(zone_guids=zone_guids, units_to_m=data.get("units_to_m"), ground_z_m=ground_z_m)
            res = studies.run_thermal(zones, sc, weather, st, label, inputs)
            res["status"] = "success"
            return res
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def compare_thermal_cases(
        epw_path: EpwPath,
        cases: Annotated[list[dict], Field(min_length=1, max_length=12, description=(
            'Each is merged over base: {"id": "ID2", "settings": {...}, "shoebox": {...}}.'))],
        base: Annotated[dict | None, Field(description=(
            f'What every case starts from: {{"shoebox": {{...}}, "settings": {{...}}}}. shoebox: any of {SHOEBOX_KEYS}. '
            "settings: heating_setpoint, cooling_setpoint, heating_setback, cooling_setback, people_per_m2, "
            "ventilation_l_s_person, ventilation_l_s_m2, infiltration_ach, natural_ventilation_ach, heat_recovery, "
            "equipment_w_m2, lighting_w_m2, u_values, window_u, window_g, shading_g_factor, shading_on_above_w_m2, schedule, "
            'custom_schedule, comfort_months ... (a wrong name lists all); "free_running": true clears both set-points.'))] = None,
        zone_guids: Annotated[Guids, Field(description=(
            "Without a shoebox: [GUID] of the zone's closed volume in Rhino; cases then vary settings only."))] = None,
        geometry_guids: Annotated[Guids, Field(description=(
            "With zone_guids: windows and shading objects (GUIDs); default: all visible."))] = None,
        balance_case: Annotated[str, Field(description="id of a case; default: the first.")] = "",
        label: RunLabel = "",
    ) -> dict:
        """(BETA) Run thermal design cases of one zone side by side on the same weather year and compare them. Returns heating /
        cooling / lighting kWh/m2, peaks, operative min / max, hours above 26 degC, adaptive Cat II too-warm / too-cool
        hours and TM52, with hourly CSVs (every energy-balance term), charts of the warmest and coldest week, and
        balance_case's energy balance on the hottest and coldest day."""
        from almond_mcp.environment import cases as cs
        try:
            weather = _weather(epw_path)
            base = base or {}
            rhino_zone = None
            if not (base.get("shoebox") or all(c.get("shoebox") for c in cases or [])):
                if not zone_guids:
                    return _err("Give base={'shoebox': {...}} (or a shoebox in every case), or zone_guids for a Rhino zone.")
                ids = list(dict.fromkeys(list(geometry_guids or []) + list(zone_guids))) if geometry_guids else []
                rhino_zone = _export(send, ids)

            def make_zones(m):
                if m["shoebox"]:
                    box = studies.shoebox_from_spec(m["shoebox"])
                    sc = box.build()
                    return [thermal.zone_from_shoebox(box, sc, scenemod.LIBRARY[box.glazing])], sc
                sc = scenemod.scene_from_export(rhino_zone)
                sc.north_deg = _north(rhino_zone, None)
                return studies.zones_from_export(rhino_zone, sc, zone_guids[:1]), sc

            run_id = studies.new_run_id("cases")
            out = cs.run_thermal_cases(weather, base, cases, make_zones, studies.runs_dir() / run_id, balance_case)
            result = {"status": "success", "run_id": run_id, "study": "thermal_cases", "label": label or "thermal cases",
                      "weather": weather.location.label(), **out}
            studies.save_run(run_id, result, None, {})
            return result
        except (ValueError, OSError, RuntimeError, TypeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=READ_ONLY)
    def thermal_comfort(
        air_temperature_c: Annotated[float, Field(gt=-50, lt=60, description="degC.")],
        mean_radiant_temperature_c: Annotated[float | None, Field(gt=-50, lt=80, description=(
            "degC; default: the air temperature."))] = None,
        relative_humidity: Annotated[float, Field(ge=0, le=100, description="%.")] = 50.0,
        air_speed: Annotated[float, Field(ge=0, description="m/s.")] = 0.1,
        metabolic_rate: Annotated[float, Field(ge=0.5, le=6, description="met (1.2: seated office work).")] = 1.2,
        clothing: Annotated[float, Field(ge=0, le=4, description="clo (0.5 summer, 1.0 winter).")] = 0.5,
        outdoor_running_mean_c: Annotated[float | None, Field(description=(
            "Running mean outdoor temperature, degC; needed for the adaptive limits."))] = None,
    ) -> dict:
        """(BETA) Comfort calculator for one condition, with PMV/PPD, operative temperature, psychrometrics and adaptive limits.
        PMV/PPD per ISO 7730, with its validity range; adaptive limits per ASHRAE 55 (80 / 90 %, with the elevated-air-speed
        allowance) and EN 16798-1 categories I-III."""
        try:
            tr = air_temperature_c if mean_radiant_temperature_c is None else mean_radiant_temperature_c
            if not (-50 < air_temperature_c < 60 and -50 < tr < 80 and 0 <= relative_humidity <= 100):
                return _err("Inputs out of range (air -50..60 degC, radiant -50..80 degC, RH 0..100 %).")
            if air_speed < 0 or not 0.5 <= metabolic_rate <= 6 or not 0 <= clothing <= 4:
                return _err("air_speed >= 0, metabolic_rate 0.5..6 met, clothing 0..4 clo.")
            p = comfort.pmv_ppd(air_temperature_c, tr, air_speed, relative_humidity, metabolic_rate, clothing)
            t_op = float(comfort.operative_temperature(air_temperature_c, tr, air_speed))
            w = float(comfort.humidity_ratio(air_temperature_c, relative_humidity))
            out = {"status": "success",
                   "pmv": round(float(p["pmv"]), 2), "ppd_pct": round(float(p["ppd"]), 1),
                   "pmv_category_iso7730": ("A (|PMV| < 0.2)" if abs(float(p["pmv"])) < 0.2 else
                                            "B (|PMV| < 0.5)" if abs(float(p["pmv"])) < 0.5 else
                                            "C (|PMV| < 0.7)" if abs(float(p["pmv"])) < 0.7 else "outside C"),
                   "within_iso7730_range": bool(p["within_iso7730_range"]),
                   "operative_temperature_c": round(t_op, 2),
                   "psychrometrics": {"humidity_ratio_g_kg": round(w * 1000, 2),
                                      "dew_point_c": round(float(comfort.dew_point(air_temperature_c, max(relative_humidity, 0.1))), 2),
                                      "wet_bulb_c": round(float(comfort.wet_bulb(air_temperature_c, max(relative_humidity, 0.1))), 2),
                                      "enthalpy_kj_kg": round(float(comfort.enthalpy(air_temperature_c, w)), 2)}}
            if outdoor_running_mean_c is not None:
                a = comfort.adaptive_ashrae55(np.full(24, t_op), np.array([outdoor_running_mean_c]), air_speed)
                out["adaptive_ashrae55"] = {"neutral_c": round(float(a["neutral"][0]), 2),
                                            "range_80_c": [round(float(a["lower_80"][0]), 2), round(float(a["upper_80"][0]), 2)],
                                            "range_90_c": [round(float(a["lower_90"][0]), 2), round(float(a["upper_90"][0]), 2)],
                                            "comfortable_80": bool(a["comfortable_80"][0]), "comfortable_90": bool(a["comfortable_90"][0]),
                                            "applicable": bool(a["applicable"][0]), "air_speed_bonus_k": a["air_speed_bonus_k"]}
                out["adaptive_en16798"] = {}
                for cat in ("I", "II", "III"):
                    e = comfort.adaptive_en16798(np.full(24, t_op), np.array([outdoor_running_mean_c]), cat)
                    out["adaptive_en16798"][cat] = {"range_c": [round(float(e["lower"][0]), 2), round(float(e["upper"][0]), 2)],
                                                    "comfortable": bool(e["comfortable"][0])}
            return out
        except (ValueError, TypeError) as exc:
            return _err(str(exc))

    @mcp.tool(annotations=READ_ONLY)
    def comfort_setpoints(
        metabolic_rate: Annotated[float, Field(ge=0.7, le=4, description="met: seated office 1.2, sleeping 0.8.")] = 1.2,
        clothing_heating: Annotated[float, Field(ge=0, le=2, description="Winter clothing, clo.")] = 1.0,
        clothing_cooling: Annotated[float, Field(ge=0, le=2, description="Summer clothing, clo.")] = 0.5,
        relative_humidity: Annotated[float, Field(ge=0, le=100, description="%.")] = 50.0,
        air_speed: Annotated[float, Field(ge=0, le=2, description="m/s.")] = 0.1,
        category: Annotated[Literal["I", "II", "III", "IV"], Field(description=(
            "EN 16798-1: PMV within 0.2, 0.5, 0.7 or 1.0."))] = "II",
        radiant_minus_air_k: Annotated[float, Field(ge=-10, le=10, description="K; negative for cold windows.")] = 0.0,
    ) -> dict:
        """(BETA) Heating and cooling set-points from PMV for an activity and clothing, to use in the thermal studies. Heating:
        the lowest operative temperature within the category in winter clothing; cooling: the highest in summer clothing.
        Use them as heating_setpoint_c / cooling_setpoint_c, and state the assumptions with them."""
        try:
            if not (0.7 <= metabolic_rate <= 4 and 0 <= clothing_heating <= 2 and 0 <= clothing_cooling <= 2
                    and 0 <= relative_humidity <= 100 and 0 <= air_speed <= 2 and -10 <= radiant_minus_air_k <= 10):
                return _err("Inputs out of range: met 0.7..4, clo 0..2, RH 0..100 %, air speed 0..2 m/s, radiant offset -10..10 K.")
            return {"status": "success", **comfort.pmv_setpoints(metabolic_rate, clothing_heating, clothing_cooling,
                                                                  relative_humidity, air_speed, category, radiant_minus_air_k)}
        except ValueError as exc:
            return _err(str(exc))

    @mcp.tool(annotations=WRITES)
    def show_environment_result(
        run_id: Annotated[str, Field(description="See list_environment_runs. With clear, empty: all runs.")] = "",
        metric: Annotated[str, Field(description=(
            "One of the run's display_metrics, e.g. da, ase_hours, udi_useful, df, lux, kwh_m2, sun_hours; default: "
            "the first."))] = "",
        clear: Annotated[bool, Field(description="Remove the run's drawings instead.")] = False,
        min_value: Annotated[float | None, Field(description="Low end of the colour scale; default: by metric.")] = None,
        max_value: Annotated[float | None, Field(description="High end of the colour scale.")] = None,
    ) -> dict:
        """(BETA) Draw a saved daylight, radiation or view-out run in Rhino as a vertex-coloured mesh with a legend. It goes on
        layer Almond::Environment::<label metric>, replacing that layer's drawing."""
        try:
            if clear:
                label = ""
                if run_id:
                    r, _ = studies.load_run(run_id)
                    label = r.get("label", "")
                if label:
                    # each metric has its own layer: clear every Environment layer that starts with the label
                    scripts = [rhino.clear_script(f"{label} {m}") for m in (r.get("display_metrics") or [])]
                else:
                    scripts = [rhino.clear_script("")]
                for s in scripts:
                    _execute(send, s, 60.0)
                return {"status": "success", "cleared": run_id or "all environment results"}
            if not run_id:
                return _err("Give run_id (see list_environment_runs).")
            return _draw(send, run_id, metric, min_value, max_value)
        except (ValueError, OSError, RuntimeError) as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=READ_ONLY)
    def list_environment_runs(limit: Annotated[int, Field(description="1-200.")] = 20) -> dict:
        """(BETA) Saved environmental analysis runs, newest first, with their headline results."""
        return {"status": "success", "runs": studies.list_runs(max(1, min(int(limit), 200))),
                "directory": str(studies.runs_dir())}

    @mcp.tool(annotations=READ_ONLY)
    def get_environment_run(
        run_id: Annotated[str, Field(description="run_id, or the job_id of a background study.")],
        include_values: Annotated[bool, Field(description=(
            "Add one metric's value at every sensor, with the points in metres."))] = False,
        metric: Annotated[str, Field(description="For include_values; default: the run's first.")] = "",
    ) -> dict:
        """(BETA) A saved run in full (inputs, assumptions, classification, metrics, image paths), or a background job's state. A
        job answers 'running' with elapsed_s (no progress estimate), then its result. Job ids are lost if the server
        restarts; a finished run's run_id is saved to disk."""
        job = _job_status(run_id)
        if job is not None:
            if job.get("status") != "success" or not include_values:
                return job
            run_id = job["run_id"]
        try:
            result, arrays = studies.load_run(run_id)
            result["status"] = "success"
            if include_values:
                m = metric or (result.get("display_metrics") or [None])[0]
                if m not in arrays:
                    return _err(f"Metric '{m}' not in this run; available: {[k for k in arrays if k not in ('points','normals','cells','area')]}")
                result["values"] = {"metric": m, "values": np.round(arrays[m].astype(float), 4).tolist(),
                                    "points": np.round(arrays["points"].astype(float), 3).tolist() if "points" in arrays else None}
            return result
        except (ValueError, OSError) as exc:
            return _err(str(exc))

    @mcp.tool(annotations=READ_ONLY)
    def list_environment_materials() -> dict:
        """(BETA) The environmental material library (reflectance; glazing and shade transmittance, g and U) and the layer-name
        rules that pick from it. Use the names in materials overrides or as Rhino user text almond:env_material."""
        lib = [{"name": m.name, "kind": m.kind, **({"reflectance": m.reflectance} if m.kind == "opaque" else
                                                    {"transmittance": m.transmittance, "shade_transmittance": m.shade_transmittance,
                                                     "g_value": m.g_value, "u_value": m.u_value} if m.kind == "glazing" else {})}
               for m in scenemod.LIBRARY.values()]
        rules = [{"pattern": p, "material": m or scenemod.DEFAULT_GLAZING} for p, m in scenemod._RULES]
        return {"status": "success", "materials": lib, "name_rules_first_match_wins": rules,
                "unmatched": "classified per triangle by orientation: facing up -> floor (0.2), down -> ceiling (0.7), else wall (0.5)",
                "constructions": thermal.CONSTRUCTIONS, "thermal_mass_classes": list(thermal.MASS_CLASSES),
                "ray_backend": daylight.raytrace.backend()}

    # ── rooms, constructions, code packs ─────────────────────────────────────

    @mcp.tool(annotations=READ_ONLY)
    def list_constructions(
        kind: Annotated[str, one_of(
            "Default: all.", "wall_external", "wall_internal", "roof", "floor_ground", "floor_exposed",
            "floor_internal", "ceiling_internal", "window", "door")] = "",
        region: Annotated[str, one_of(
            "Default: all.", "eu", "ch", "de", "uk", "sg", "tropical", "temperate")] = "",
    ) -> dict:
        """(BETA) The construction library: layered walls, roofs, floors, partitions, windows and doors with U-value, mass and
        finishes. Also glazing g and visible transmittance, construction sets (defaults per surface kind, for define_room),
        and the sources and licences of the data. Assign one with assign_construction."""
        from almond_mcp.environment import constructions as asm
        try:
            sets = asm._load("assemblies.json")["sets"]
            if kind and kind not in asm.KINDS:
                return _err(f"kind must be one of {', '.join(asm.KINDS)}")
            regions = sorted({r for a in asm.library().values() for r in a.get("regions", [])} |
                             {r for st in sets for r in st["regions"]})
            if region and region not in regions:
                return _err(f"region must be one of {', '.join(r for r in regions if r != 'any')}")
            return {"status": "success", "constructions": asm.catalogue(kind, region),
                    "sets": [s for s in sets if not region or region in s["regions"] or "any" in s["regions"]],
                    "frames": list(asm.frames().values()),
                    "sources": [{k: s[k] for k in ("id", "title", "licence", "attribution")} for s in asm.sources().values()],
                    "note": "Layer data: EnergyPlus / ASHRAE HOF (BSD-style licence); finishes, frames and assembly "
                            "compositions are Almond assumptions - check against product data."}
        except ValueError as exc:
            return _err(str(exc))

    @mcp.tool(annotations=READ_ONLY)
    def get_construction(
        construction: Annotated[str, Field(description="Library id (list_constructions), or give custom.")] = "",
        custom: Annotated[dict | None, Field(description=(
            'Own build-up, outside to inside: {"kind": "wall_external", "layers": [{"material": "concrete_2400", '
            '"thickness_m": 0.2}, ...]}.'))] = None,
        diagram: Annotated[bool, Field(description="Add an SVG section detail.")] = True,
    ) -> dict:
        """(BETA) One construction in full: layers from outside to inside, U-value, heat capacity and finishes, or a window's
        values. U-value by EN ISO 6946, areal heat capacity each side by EN ISO 13786 (periodic method); windows give U_g,
        U_w, g and visible transmittance. Layers list conductivity, density, specific heat, resistance and source."""
        from almond_mcp.environment import constructions as asm
        try:
            if custom and construction:
                return _err("Give either construction (a library id) or custom (an inline build-up), not both")
            if custom is not None and not isinstance(custom, dict):
                return _err("custom must be an object such as {\"kind\": \"wall_external\", \"layers\": [...]}")
            p = asm.properties(custom if custom else construction)
            out = {"status": "success", **p}
            if diagram:
                from almond_mcp.environment import diagrams
                out["section_svg"] = diagrams.construction_section(p).svg()
            return out
        except INPUT_ERRORS as exc:
            return _err(str(exc))

    @mcp.tool(annotations=READ_ONLY)
    def list_code_packs() -> dict:
        """(BETA) Regional code packs for envelope checks: what each contains, its licence and the attribution to show. Packs:
        sg_bca (ETTV / RETV / RTTV; only the method, indicative, not a Green Mark assessment), uk_adl_2021 (Approved
        Document L limiting U-values, OGL), de_banz_2020 (German age-band U-values, public domain), eu_hotmaps (EU stock
        U-values, CC BY 4.0)."""
        from almond_mcp.environment import codes
        return {"status": "success", "packs": codes.packs()}

    @mcp.tool(annotations=WRITES)
    def define_room(
        name: Annotated[str, Field(description="Must be unique: objects are grouped into a room by name.")],
        guids: Annotated[list[str], Field(description="The volume, the bounding surfaces or the boundary curve.")],
        use: Annotated[str, one_of(
            "Sets gains, schedule and set-points.", "living", "bedroom", "kitchen", "bath", "circulation", "office",
            "classroom", "outdoor")] = "living",
        construction_set: Annotated[str, Field(description=(
            "Set for faces with no construction, e.g. eu_new_build (list_constructions)."))] = "",
        heating_setpoint_c: Annotated[float | str | None, Field(description='degC (5-40) or "off"; default: by use.')] = None,
        cooling_setpoint_c: Annotated[float | str | None, Field(description=(
            'degC (5-40, above heating) or "off"; default: by use.'))] = None,
        height_m: Annotated[float | None, Field(description="For a boundary curve only, in metres.")] = None,
        enclosure: Annotated[str, one_of(
            "What bounds the room. auto: decide from the model (list_rooms says when that is ambiguous); closed: its own "
            "faces, whatever is modelled around it; open: only the elements modelled around it.",
            "auto", "closed", "open")] = "auto",
        remove: Annotated[bool, Field(description="Clear these objects' room tags instead.")] = False,
    ) -> dict:
        """(BETA) Mark Rhino objects as one room for the room studies (user text almond:room...). The objects are a closed volume,
        several surfaces that bound the room (roof, walls - the room is the prism over their plan), or a closed planar
        curve with height_m. Rooms need not be enclosed: open pavilions and loggias are assessed with a warning. Nothing
        is tagged if any GUID is missing. Undoable in Rhino."""
        from almond_mcp.environment import rooms as rm
        try:
            if not guids:
                return _err("Give the GUIDs of the room's volume, surfaces or boundary curve")
            if remove:
                tags = {k: "" for k in ("room", "room_use", "room_set", "room_heat_c", "room_cool_c", "room_height",
                                        "room_enclosure")}
            else:
                if not name.strip():
                    return _err("A room needs a name")
                if use not in rm.ROOM_USES:
                    return _err(f"use must be one of {', '.join(rm.ROOM_USES)}")
                if construction_set:
                    from almond_mcp.environment import constructions as asm
                    if construction_set not in {s["id"] for s in asm._load("assemblies.json")["sets"]}:
                        return _err(f"Unknown construction set '{construction_set}' (list_constructions)")
                sp = rm.parse_setpoints(heating_setpoint_c, cooling_setpoint_c)
                if height_m is not None:
                    rm.check_height(float(height_m))
                tags = {"room": name.strip(), "room_use": use, "room_set": construction_set,
                        "room_heat_c": "" if heating_setpoint_c is None else
                        ("off" if sp.get("heating_setpoint", 0) is None else f"{sp['heating_setpoint']:g}"),
                        "room_cool_c": "" if cooling_setpoint_c is None else
                        ("off" if sp.get("cooling_setpoint", 0) is None else f"{sp['cooling_setpoint']:g}"),
                        "room_height": "" if height_m is None else f"{float(height_m):g}",
                        "room_enclosure": rm.parse_enclosure(enclosure)}
            reply = _execute(send, rhino.tag_script({g: tags for g in guids}, unique_room="" if remove else name.strip()), 60.0)
            return {"status": "success", "room": None if remove else name.strip(), "tagged": len(guids),
                    "guids": reply.get("guids") or [], "next_step": "list_rooms to see the enclosure check"}
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def assign_construction(
        guids: Annotated[list[str], Field(description="GUIDs of the elements.")],
        construction: Annotated[str, Field(description="Id from list_constructions; empty: remove it.")],
    ) -> dict:
        """(BETA) Give Rhino elements (walls, slabs, roofs, windows) a construction (user text almond:construction). Rooms pick up
        the construction of each element that bounds them; analyses use its U-value, mass, finishes and glazing. Undoable
        in Rhino."""
        from almond_mcp.environment import constructions as asm
        try:
            if construction:
                asm.get(construction)
            reply = _execute(send, rhino.tag_script({g: {"construction": construction} for g in guids}), 60.0)
            return {"status": "success", "construction": construction or None, "tagged": len(guids),
                    "guids": reply.get("guids") or [], "summary": asm.summary(construction) if construction else None}
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=READ_ONLY)
    def list_rooms(geometry_guids: ContextGuids = None) -> dict:
        """(BETA) The rooms defined in Rhino with their enclosure check: enclosed, semi-open or open. Also the open share of
        the sides and top, openings by orientation, and the constructions found on their boundaries."""
        from almond_mcp.environment import rooms as rm
        try:
            data = _export(send, list(geometry_guids or []))
            rooms, encs, scene, notes = studies.prepare_rooms(data)
            out = []
            for r, e in zip(rooms, encs):
                found = sorted({c for c in e.tri_construction if c})
                out.append({"room": r.name, "use": r.use, "defined_by": r.source, "construction_set": r.construction_set or None,
                            "floor_area_m2": round(rm._floor_area(r), 2), "height_m": round(r.height, 2),
                            "enclosure": e.to_json(), "constructions_on_boundary": found, "guids": r.guids})
            return {"status": "success", "rooms": out, "warnings": notes}
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def analyze_rooms(
        epw_path: Annotated[str, Field(description="Full path of the weather file (.epw); may be empty for daylight_factor.")],
        study: Annotated[Literal["thermal", "daylight"], Field(description="What to analyse.")] = "thermal",
        geometry_guids: ContextGuids = None,
        construction: Annotated[str, one_of(
            "Thermal: preset for faces with no construction.",
            "insulated", "typical", "uninsulated_masonry", "lightweight_tropical")] = "typical",
        schedule: Annotated[str, one_of(
            "Thermal: fallback only; a room's use sets its schedule.",
            "office", "school", "residential", "bedroom", "always")] = "residential",
        infiltration_ach: Annotated[float, Field(description="Thermal: air leakage, air changes/h.")] = 0.3,
        natural_ventilation_ach: Annotated[float, Field(description=(
            "Thermal: extra air changes/h with windows open; 0: never open."))] = 0.0,
        shading_g_factor: Annotated[float, Field(description=(
            "Thermal: multiplies a window's g while its movable shade is down, 0-1; 1: no shade."))] = 1.0,
        shading_min_outdoor_c: Annotated[float | None, Field(description=(
            "Thermal: shade stays up on days colder than this, degC."))] = None,
        daylight_study: Annotated[str, one_of(
            "As study in analyze_daylight.", "annual", "daylight_factor", "point_in_time")] = "annual",
        quality: Annotated[str, one_of("Daylight: ray-tracing effort.", "draft", "medium", "high")] = "medium",
        spacing_m: Annotated[float, Field(description="Daylight: sensor spacing, m.")] = 0.5,
        envelope_pack: Annotated[str, one_of(
            "Thermal: also check this code pack (list_code_packs); default: none.",
            "sg_bca", "uk_adl_2021", "de_banz_2020", "eu_hotmaps")] = "",
        pack_options: Annotated[dict | None, Field(description=(
            '{"residential": true} (sg_bca: RETV), {"dwelling": false, "flat_roof": false} (uk_adl_2021), '
            '{"age_band": "1958-1968"} (de_banz_2020), {"country": "de", "sector": "service"} (eu_hotmaps).'))] = None,
        cooling: Annotated[bool, Field(description="Thermal: false: no mechanical cooling.")] = True,
        heat_recovery: Annotated[float, Field(description=(
            "Thermal: efficiency on the mechanical fresh air, 0-0.95 (0.8: a typical unit)."))] = 0.0,
        label: RunLabel = "",
        point_in_time: PointInTime = None,
        thermal_settings: Annotated[dict | None, Field(description=(
            'Other settings by name, e.g. {"heating_months": [11, 12, 1, 2, 3], "natural_ventilation_months": [5, 6, '
            '7, 8, 9], "natural_ventilation_on_above": 18, "natural_ventilation_min_outdoor": 10, "comfort_months": '
            '[5, 6, 7, 8, 9], "heating_setback": 16, "lighting_control": "continuous", "custom_schedule": {...}}; a '
            "wrong name lists all."))] = None,
        background: Background = False,
    ) -> dict:
        """(BETA) Analyse the rooms defined in Rhino (define_room) with their constructions (assign_construction).
        Thermal: enclosed and semi-open rooms as coupled ISO 13790 zones (mass from the constructions, heat flow between
        rooms, air through openings), open rooms as semi-outdoor comfort (MRT with sun on the body, SET*); "building" in
        the reply is the whole-building heating / cooling / lighting kWh/m2. Daylight: a work-plane grid and metrics per
        room. Saves the run."""
        if background:
            fn = getattr(analyze_rooms, "fn", analyze_rooms)
            args = _params(fn, locals())
            return _start_job("rooms", lambda: fn(**args))
        try:
            if study not in ("thermal", "daylight"):
                return _err("study must be thermal or daylight")
            if envelope_pack:
                from almond_mcp.environment import codes
                codes.check_options(envelope_pack, pack_options or {})        # before the simulation, not after
            data = _export(send, list(geometry_guids or []))
            if study == "daylight":
                weather = epw.load(epw_path) if epw_path else None
                res = studies.run_rooms_daylight(data, weather, daylight_study, quality, label, spacing_m,
                                                 point_time=point_in_time)
            elif study == "thermal":
                weather = _weather(epw_path)
                from almond_mcp.environment import cases as cs
                st = cs.settings_from({"construction": construction, "schedule": schedule, "infiltration_ach": infiltration_ach,
                                       "natural_ventilation_ach": natural_ventilation_ach, "shading_g_factor": shading_g_factor,
                                       "shading_min_outdoor_c": shading_min_outdoor_c, "heat_recovery": heat_recovery,
                                       **(thermal_settings or {})})
                res = studies.run_rooms_thermal(data, weather, st, label, {"epw_path": epw_path, "units_to_m": data.get("units_to_m")},
                                                envelope_pack=envelope_pack, pack_options=pack_options, cooling=cooling)
            else:
                return _err("study must be thermal or daylight")
            res["status"] = "success"
            return res
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=READ_ONLY)
    def check_envelope(
        pack: Annotated[Literal["sg_bca", "uk_adl_2021", "de_banz_2020", "eu_hotmaps"], Field(
            description="See list_code_packs.")],
        epw_path: Annotated[str, Field(description=(
            "Full path of the weather file (.epw); sg_bca needs it for its solar correction factors."))] = "",
        geometry_guids: ContextGuids = None,
        residential: Annotated[bool, Field(description="sg_bca: RETV instead of ETTV.")] = False,
        dwelling: Annotated[bool, Field(description="uk_adl_2021: false: not a dwelling.")] = True,
        age_band: Annotated[str, one_of(
            "de_banz_2020: year built.", "<=1918", "1919-1948", "1949-1957", "1958-1968", "1969-1978",
            "1979-1983", "1984-1994", "1995-2001", ">=2002")] = ">=2002",
        country: Annotated[str, Field(description='eu_hotmaps: e.g. "fr"; Greece "gr", UK "uk".')] = "de",
        sector: Annotated[str, one_of("For eu_hotmaps.", "residential", "service")] = "residential",
        flat_roof: Annotated[bool, Field(description="uk_adl_2021: false for pitched roofs.")] = True,
        user_tables_path: Annotated[str, Field(description=(
            'sg_bca: JSON file of your own licensed CF tables to use instead, {"ETTV_walls": {"N": 0.8, ...}}.'))] = "",
    ) -> dict:
        """(BETA) Check the envelope of the rooms defined in Rhino against a code pack (list_code_packs). Packs: sg_bca, ETTV or
        RETV per facade and overall, shading from the glazing g-value; uk_adl_2021, area-weighted U per element against the
        limiting values; de_banz_2020 / eu_hotmaps, U-values of the building stock to compare with (they do not check the
        model). Faces with no construction use preset U-values and are listed. Indicative design checks, not
        certification."""
        from almond_mcp.environment import codes, rooms as rm
        try:
            options = {"residential": residential, "dwelling": dwelling, "age_band": age_band, "country": country,
                       "sector": sector, "flat_roof": flat_roof}
            codes.check_options(pack, options)
            weather = epw.load(epw_path) if epw_path else None
            tables = codes.load_user_tables(user_tables_path) if user_tables_path else None
            data = _export(send, list(geometry_guids or []))
            rooms, encs, scene, notes = studies.prepare_rooms(data)
            zones = rm.zones_from_rooms(rooms, encs, scene, studies._windows(scene), problems=notes)
            st = thermal.Settings()
            for z in zones:
                thermal.apply_construction(z, st)
            surfaces = studies.envelope_surfaces(zones)
            res = codes.check_envelope(surfaces, pack, weather, user_tables=tables, north_deg=scene.north_deg, **options)
            preset = sorted({(s["room"], s["kind"]) for s in surfaces if not s.get("construction")})
            if preset:
                notes.append("No construction on: " + ", ".join(f"{r} {k}" for r, k in preset) +
                             f" - the '{st.construction}' preset U-values stand in (assign_construction or a room construction set)")
            return {"status": "success", **res, "notes": notes}
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    @mcp.tool(annotations=WRITES)
    def place_simulation_tutorial(
        part: Annotated[Literal["all", "environment", "structure"], Field(description="Which part to place.")] = "all",
        origin: Annotated[list[float] | None, Field(description="[x, y, z], m; default: beside the visible model.")] = None,
    ) -> dict:
        """(BETA) Place Almond's simulation tutorial model in Rhino: an annotated scene that shows what each analysis needs. The
        environment part is a room with a window, a loggia, a neighbouring block and a north arrow, ready for analyze_rooms
        with your own weather file; the structure part a 6 x 4 m frame that passes 10 kN + 2.0/1.0 kN/m2 in
        validate_structure. On 'Almond Tutorial::<Part>' layers; placing a part again replaces it. Undoable in Rhino."""
        from almond_mcp import tutorial
        try:
            if origin is not None and (len(origin) != 3 or not all(math.isfinite(float(v)) for v in origin)):
                return _err("origin must be [x, y, z] in metres")
            reply = _execute(send, tutorial.script(part, tuple(float(v) for v in origin) if origin else None), 60.0)
            return {"status": "success", "part": part, "objects": len(reply.get("guids") or []),
                    "layers": [f"{tutorial.ROOT}::{p.capitalize()}" for p in tutorial.spec(part)],
                    "rooms": [tutorial.ENV_ROOM, tutorial.ENV_LOGGIA] if part in ("all", "environment") else [],
                    "requirements": tutorial.requirements(),
                    "next_step": ("list_rooms, then analyze_rooms(epw_path=..., study='thermal') or "
                                  "analyze_rooms(epw_path='', study='daylight', daylight_study='daylight_factor')")
                    if part != "structure" else
                    "validate_structure on the members and support points on 'Almond Tutorial::Structure'"}
        except INPUT_ERRORS as exc:
            return _bridge_errors(exc)

    from almond_mcp.environment.wind import tools as wind_tools
    wind = wind_tools.register(mcp, send)
    return {**wind, "climate_summary": climate_summary, "sun_path": sun_path, "analyze_daylight": analyze_daylight,
            "analyze_solar_radiation": analyze_solar_radiation, "analyze_thermal": analyze_thermal,
            "thermal_comfort": thermal_comfort, "show_environment_result": show_environment_result,
            "list_environment_runs": list_environment_runs, "get_environment_run": get_environment_run,
            "list_environment_materials": list_environment_materials, "list_constructions": list_constructions,
            "get_construction": get_construction, "list_code_packs": list_code_packs, "define_room": define_room,
            "assign_construction": assign_construction, "list_rooms": list_rooms, "analyze_rooms": analyze_rooms,
            "check_envelope": check_envelope, "shadow_study": shadow_study, "compare_thermal_cases": compare_thermal_cases,
            "comfort_setpoints": comfort_setpoints, "compare_daylight_cases": compare_daylight_cases,
            "en17037_view_out": en17037_view_out, "en17037_sunlight": en17037_sunlight,
            "place_simulation_tutorial": place_simulation_tutorial}
