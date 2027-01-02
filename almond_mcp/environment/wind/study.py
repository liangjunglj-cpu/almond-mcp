"""A wind study: site geometry + one wind -> domain -> run -> saved environment run (+ live frames).

The live view in Rhino reads a frames folder (see frames.py) that this module writes while the solver
runs; the saved run uses the same store as the other environment studies, so show_environment_result
bakes it into the document and get_environment_run reads it back.
"""
from __future__ import annotations

import math
import json
import time
import uuid
from typing import Callable

import numpy as np

from .. import studies
from . import abl, domain as D, frames as F, run as R

VALIDATION = ("Checked against: exact channel flow (0.1 %), an empty-site boundary layer kept within 2.5 % over "
              "600 m, the Schaefer-Turek cylinder drag (6.36 at 30 cells per diameter vs 6.05-6.25) and the AIJ "
              "Case A wind-tunnel building (pedestrian-level hit rate 0.80-0.83, correlation 0.94; VDI 3783-9 asks "
              "for 0.66); see docs/wind-analysis.md.")


def _quads(run: R.WindRun) -> np.ndarray:
    """(rows, cols, 4, 3) world corner points of each plane cell, metres."""
    dom, pl = run.dom, run.plane
    ix0, ix1, iy0, iy1 = dom.region
    X, Y = np.meshgrid(np.arange(ix0, ix1 + 1), np.arange(iy0, iy1 + 1))
    z = dom.to_lattice(pl.points)[..., 2]
    corners = [(0, 0), (1, 0), (1, 1), (0, 1)]
    return np.stack([dom.to_world(X + a, Y + b, z) for a, b in corners], axis=-2)


def _images(run_dir, arrays: dict, label: str) -> list[str]:
    """Plan images of the pedestrian plane (an image must never sink the study)."""
    from .. import render
    out = []
    cells = arrays["cells"]
    normals = np.tile(np.array([[0.0, 0.0, 1.0]], np.float32), (len(cells), 1))
    for k in ("wind_ratio", "wind_speed"):
        unit, lo, hi, ramp, title = studies.DISPLAY[k]
        try:
            r = render.render_grid_png(cells, normals, arrays[k], run_dir / f"{k}.png", f"{title} - {label}", unit,
                                       lo, hi, ramp)
            out.append(r["path"])
        except Exception:  # noqa: BLE001
            continue
    return out


def confidence(dom: D.Domain, run: R.WindRun, stats: dict) -> dict:
    per_h = dom.height / dom.dx
    below = 1.5 / dom.dx
    limits = [
        "One wind direction and speed, steady mean flow: this shows where wind speeds up or drops, not wind "
        "comfort (that needs every direction weighted by how often it blows, e.g. from the weather file).",
        f"Cell size {dom.dx:.2f} m: {per_h:.0f} cells across the building height and {below:.1f} below 1.5 m "
        "(the AIJ guidelines ask for at least 3 below pedestrian height); small features under about "
        f"{2 * dom.dx:.1f} m are not resolved.",
        "Turbulence is modelled, not resolved: a mixing-length eddy viscosity (algebraic RANS-type closure) "
        "with a Smagorinsky floor. Mean speeds are the aim; gusts and peak speeds are not predicted.",
        f"Ground roughness z0 = {dom.z0:g} m (log-law wall stress); buildings are smooth, sharp-edged blocks "
        "on the lattice (stair-stepped curved and sloped faces). Trees and porous screens are not modelled.",
        "Indicative design-stage result, not a substitute for a wind-tunnel test or a certified CFD wind study.",
    ]
    warnings = []
    if dom.info["blockage_pct"] > 3.0:
        warnings.append(f"Blockage ratio {dom.info['blockage_pct']} % is above the 3 % the guidelines ask for: the "
                        "flow around the buildings is squeezed by the domain and speeds come out high; use margins='guideline' "
                        "(a larger domain).")
    if below < 1.0:
        warnings.append("The 1.5 m plane lies inside the first cell above the ground: its values are "
                        "brought down from that cell's centre with the log law. Use resolution='fine' or a smaller site for pedestrian detail.")
    if stats.get("state") not in ("converged",):
        warnings.append(f"The run ended without converging ({stats.get('state')}, {stats.get('flow_throughs')} "
                        "flow-throughs): treat the field as provisional.")
    level = "medium" if below >= 2 and stats.get("state") == "converged" else "low"
    return {"level": level, "method": "lattice Boltzmann D3Q19, regularised collision, ABL inlet",
            "limits": limits, "validation": VALIDATION, "warnings": warnings}


def run_study(bodies: list[D.Body], wind: D.Wind, resolution: str = "preview", backend: str = "auto",
              pedestrian_height: float = 1.5, margins: str = "compact", dx: float | None = None, label: str = "",
              units_to_m: float = 1.0, frames_dir: str | None = None, on_frame: Callable[[dict], None] | None = None,
              stop: Callable[[], bool] | None = None, max_flow_throughs: float = 4.0, display: str = "ratio",
              max_seconds: float | None = None, run_id: str | None = None, source: str = "model") -> dict:
    if not 0.1 <= float(pedestrian_height) <= 200.0:
        raise ValueError("pedestrian_height must be between 0.1 and 200 m above the ground")
    if not any(b.kind == "building" for b in bodies):
        raise ValueError("No buildings to study" + (": every object counts as ground. Name layers other than 'terrain' or "
                                                    "'ground' for the buildings." if bodies else "."))
    kind, device = R.pick_backend(backend)
    notes = []
    t0 = time.perf_counter()
    dom = D.build(bodies, wind, cells=R.budget(resolution, kind, device), dx=dx, margins=margins)
    if pedestrian_height > dom.shape[0] * dom.dx / 2:
        raise ValueError(f"pedestrian_height {pedestrian_height:g} m is too close to the top of the studied air "
                         f"({dom.shape[0] * dom.dx:.0f} m)")
    try:
        run = R.WindRun(dom, backend=kind if kind == "numba" else backend, pedestrian_height=pedestrian_height)
    except Exception as exc:  # noqa: BLE001 - whatever the driver says: the processor still gives an answer
        if kind != "opencl" or backend != "auto" or not R.backend_numba.available():
            raise
        kind = "numba"
        notes.append("The graphics card could not run the study, so the processor did, with larger cells "
                     f"({type(exc).__name__}: {str(exc)[:160]}).")
        dom = D.build(bodies, wind, cells=R.budget(resolution, kind), dx=dx, margins=margins)
        run = R.WindRun(dom, backend=kind, pedestrian_height=pedestrian_height)
    t_build = time.perf_counter() - t0
    run_id = run_id or f"wind-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    label = label or f"Wind {wind.speed:g} m/s from {wind.direction:g} deg, {time.strftime('%H.%M.%S')}"   # the time: each
    # drawing replaces the one with the same label, and two designs are compared under the same wind
    ref = run.plane.ref_speed
    writer = None
    vmax = 2.0 if display == "ratio" else max(2.0, math.ceil(2.0 * ref))      # the live view's colour range

    def live(action: Callable[[], object]) -> object:
        """The live picture is an extra: a full disk or a cleaned temp folder must not sink the study."""
        nonlocal writer
        try:
            return action()
        except OSError as exc:
            writer = None
            notes.append(f"The live view stopped ({exc.strerror or exc}). The result is not affected.")
            return None

    if frames_dir:
        writer = live(lambda: F.FrameWriter(frames_dir, run.plane.points / units_to_m, run.plane.valid,
                                            metric=display, vmin=0.0, vmax=vmax, ref_speed=ref, label=label, run_id=run_id))

    def frame(fr: dict) -> None:
        if writer is not None:
            live(lambda: writer.write(fr))
        if on_frame is not None:
            on_frame(fr)

    try:
        stats = run.run(on_frame=frame, stop=stop, max_flow_throughs=max_flow_throughs, max_seconds=max_seconds)
        m = run.mean()
        if m is None:
            if stats["state"] == "stopped":
                raise ValueError("Stopped before the wind had crossed the site, so there is no average yet and nothing was "
                                 "saved. Let it run until the average starts.")
            m = run.instantaneous()
        speed = m["speed"]
        ratio = speed / ref
        valid = run.plane.valid & np.isfinite(speed)
        quads = _quads(run)[valid]
        vec = m["vector"][valid]
        arrays = {"cells": quads, "wind_speed": speed[valid], "wind_ratio": ratio[valid],
                  "points": run.plane.points[valid], "vectors": vec}
        r = ratio[valid]
        area = dom.dx ** 2
        headline = {
            "max_speed_ms": round(float(np.nanmax(speed)), 2) if valid.any() else None,
            "max_ratio": round(float(np.nanmax(r)), 2) if r.size else None,
            "mean_ratio": round(float(np.nanmean(r)), 2) if r.size else None,
            "area_faster_than_open_pct": round(100.0 * float((r > 1.0).mean()), 1) if r.size else None,
            "area_ratio_over_1_2_pct": round(100.0 * float((r > 1.2).mean()), 1) if r.size else None,
            "area_ratio_under_0_5_pct": round(100.0 * float((r < 0.5).mean()), 1) if r.size else None,
            "plane_area_m2": round(float(r.size * area), 0),
        }
        result = {
            "status": "success", "study": "wind", "run_id": run_id, "label": label,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "inputs": {"speed_ms": wind.speed, "direction_deg": wind.direction, "reference": wind.reference,
                       "reference_height_m": wind.reference_height, "terrain": wind.terrain, "north_deg": wind.north_deg,
                       "resolution": resolution, "margins": margins, "pedestrian_height_m": pedestrian_height,
                       "units_to_m": units_to_m, "source": source},
            "domain": {"cell_m": round(dom.dx, 3), "shape_zyx": list(dom.shape), "building_height_m": round(dom.height, 2),
                       **dom.info},
            "approach_speed_at_plane_ms": round(ref, 3),
            "headline": headline,
            "display": display, "vmax": vmax,
            "metrics_explained": {
                "wind_ratio": f"mean speed at {pedestrian_height:g} m divided by the undisturbed approach-flow speed at "
                              f"the same height ({ref:.2f} m/s): above 1 = windier than open ground, below 1 = sheltered",
                "wind_speed": f"mean wind speed at {pedestrian_height:g} m above the ground, m/s"},
            "display_metrics": ["wind_ratio", "wind_speed"],
            "performance": {"backend": run.be.label, "setup_s": round(t_build, 2), **stats},
            "confidence": confidence(dom, run, stats),
        }
        ground = [b.name or "unnamed" for b in bodies if b.kind == "terrain"]
        if ground:                                  # a name decides this, so the reader must be able to see it
            shown = ", ".join(dict.fromkeys(ground[:6])) + (" and more" if len(ground) > 6 else "")
            result["confidence"]["limits"].append(f"{len(ground)} object{'s' if len(ground) != 1 else ''} counted as ground, "
                                                  f"not as buildings: {shown}.")
        result["warnings"] = notes + list(result["confidence"]["warnings"])
        if run.be.kind == "opencl" and stats.get("seconds", 0) > 20 and stats.get("mlups", 1e9) < 100:
            result["warnings"].append(
                f"The GPU ran at {stats['mlups']} million cell updates per second, far below its usual speed: other "
                "programs (a game, Blender, a browser) are probably using it or its memory. Close them or use a "
                "lower resolution.")
        run_dir = studies.save_run(run_id, result, None, arrays)
        result["images"] = _images(run_dir, arrays, label)
        (run_dir / "result.json").write_text(json.dumps(studies._jsonable(result), indent=1), encoding="utf-8")
        result["run_dir"] = str(run_dir)
        if writer is not None:
            live(lambda: writer.finish(result))
        return result
    except Exception as exc:
        if writer is not None:
            live(lambda: writer.fail(str(exc)))
        raise
    finally:
        run.close()
