"""Running one wind direction: backend choice, the pedestrian-level plane, frames while it runs, the
running mean, convergence and the final result.

A run starts from the approach-flow profile everywhere, develops for one flow-through (the time the
mean wind needs to cross the domain), then averages. Every quarter flow-through the mean plane is
compared with the previous check; two checks in a row under ``tol`` relative change and the run has
converged. ``stop()`` ends it early with the mean so far.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from . import abl, backend_cl, backend_numba, lattice as L
from .domain import Domain

# cell budgets per resolution preset; the CPU fallback is about 30x slower, so it gets far fewer
PRESETS = {
    "gpu": {"preview": 2_500_000, "standard": 10_000_000, "fine": 22_000_000},
    "cpu": {"preview": 400_000, "standard": 1_200_000, "fine": 2_500_000},
}


def pick_backend(prefer: str = "auto") -> tuple[str, dict | None]:
    """("opencl", device) or ("numba", None)."""
    if prefer in ("auto", "opencl", "gpu"):
        devs = backend_cl.devices()
        gpus = [d for d in devs if d["gpu"]]
        if gpus or (devs and prefer != "auto"):
            return "opencl", (gpus or devs)[0]
        if prefer in ("opencl", "gpu"):
            raise RuntimeError("No OpenCL device: install the GPU driver, or pip install 'almond-mcp[wind]' for pyopencl")
    if not backend_numba.available():
        raise RuntimeError("The wind study needs Almond's optional wind packages. In the settings of your AI app, start "
                           'Almond with the command uvx and the arguments --from "almond-mcp[wind]" almond-mcp, then restart '
                           "the app. In another Python: pip install \"almond-mcp[wind]\".")
    return "numba", None


def budget(resolution: str, kind: str, device: dict | None = None) -> int:
    table = PRESETS["gpu" if kind == "opencl" and (device or {}).get("gpu", True) else "cpu"]
    if resolution not in table:
        raise ValueError(f"resolution must be one of {list(table)}")
    cells = table[resolution]
    if device is not None:                      # leave a third of the card to Rhino's viewport
        fit = int(device["memory_mb"] * 2**20 * 0.6 / (2 * L.Q * 4 + 9))
        fit = min(fit, int(device.get("max_alloc_mb", 1e9) * 2**20 / (L.Q * 4)))
        cells = min(cells, fit)
    return cells


@dataclass
class Plane:
    """Sample points of a horizontal plane at a height above the local ground, on the lattice columns of
    the site region: grid (rows = lattice y, cols = lattice x), two cells per point to interpolate in z."""
    idx0: np.ndarray
    idx1: np.ndarray
    t: np.ndarray
    valid: np.ndarray            # (rows, cols) bool
    points: np.ndarray           # (rows, cols, 3) world metres
    height: float
    ref_speed: float             # undisturbed approach-flow speed at this height, m/s
    gain: np.ndarray             # (rows, cols) log-law correction from the cell centres to this height


def pedestrian_plane(dom: Domain, height: float = 1.5) -> Plane:
    nz, ny, nx = dom.shape
    ix0, ix1, iy0, iy1 = dom.region
    X, Y = np.meshgrid(np.arange(ix0, ix1 + 1), np.arange(iy0, iy1 + 1))
    g = dom.ground[Y, X].astype(float)
    zs = g + height / dom.dx                            # cells above the floor
    kz = zs - 0.5
    k0 = np.floor(kz).astype(np.int64)
    t = kz - k0
    low = k0 < g                                        # below the first fluid cell centre: use that cell
    k0 = np.where(low, g.astype(np.int64), k0)
    t = np.where(low, 0.0, t)
    # Cells cannot follow the log law near the ground: a first cell centre above this height reads too fast, a
    # straight line between two centres too slow. Scaled so that the undisturbed wind reads as itself on any cell size.
    centre = lambda k: abl.log_speed((k - g + 0.5) * dom.dx, dom.ustar, dom.z0)
    gain = dom.inlet_speed(height) / ((1 - t) * centre(k0) + t * centre(k0 + 1))
    k0 = np.clip(k0, 0, nz - 1)
    k1 = np.clip(k0 + 1, 0, nz - 1)
    solid = dom.setup.flags & L.SOLID
    s0 = solid[k0, Y, X] > 0
    s1 = solid[k1, Y, X] > 0
    gain = np.where(s1 & ~low, 1.0, gain)               # under a canopy the log law does not hold
    t = np.where(s1, 0.0, t)
    valid = ~s0
    flat = lambda k: (X + nx * (Y + ny * k)).astype(np.int64)
    # drawn over the real ground: over the rounded one it would dip into a slab or a slope
    pts = dom.to_world(X + 0.5, Y + 0.5, dom.surface[Y, X] + height / dom.dx)
    return Plane(flat(k0), flat(k1), t.astype(np.float32), valid, pts, float(height), dom.inlet_speed(height), gain)


def _world_vectors(dom: Domain, u: np.ndarray) -> np.ndarray:
    """Lattice velocities (..., 3) -> world m/s (..., 3)."""
    out = np.empty_like(u, dtype=np.float64)
    out[..., 0] = (u[..., 0] * dom.flow[0] + u[..., 1] * dom.lateral[0]) * dom.scale
    out[..., 1] = (u[..., 0] * dom.flow[1] + u[..., 1] * dom.lateral[1]) * dom.scale
    out[..., 2] = u[..., 2] * dom.scale
    return out


class WindRun:
    def __init__(self, dom: Domain, backend: str = "auto", pedestrian_height: float = 1.5):
        self.dom = dom
        kind, device = pick_backend(backend)
        if kind == "opencl":
            self.be = backend_cl.OpenCLBackend(dom.setup, device)
        else:
            self.be = backend_numba.NumbaBackend(dom.setup)
        self.plane = pedestrian_plane(dom, pedestrian_height)
        self._pidx = np.concatenate([self.plane.idx0.ravel(), self.plane.idx1.ravel()])
        u_in = dom.setup.uin[..., 0]
        mean_in = float(u_in[u_in > 0].mean()) if (u_in > 0).any() else 0.05
        self.flow_through = max(50, int(math.ceil(dom.shape[2] / mean_in)))
        self.state = "ready"

    # --- the plane from samples -------------------------------------------------------------------------
    def _plane_from(self, s: np.ndarray) -> dict:
        """s (2M, >=3) lattice velocities at idx0 then idx1 -> speeds and world vectors on the plane grid."""
        m = self.plane.idx0.size
        t = self.plane.t.ravel()[:, None]
        u = (1 - t) * s[:m, :3] + t * s[m:, :3]
        vec = _world_vectors(self.dom, u).reshape(self.plane.valid.shape + (3,)) * self.plane.gain[..., None]
        speed = np.linalg.norm(vec, axis=-1)
        speed[~self.plane.valid] = np.nan
        vec[~self.plane.valid] = np.nan
        return {"speed": speed, "vector": vec}

    def instantaneous(self) -> dict:
        return self._plane_from(self.be.sample(self._pidx, "plane_now"))

    def mean(self) -> dict | None:
        acc, n = self.be.read_accumulated("plane")
        if n == 0:
            return None
        s = acc / n
        out = self._plane_from(s)
        # rms speed: sqrt(mean |u|^2), interpolated the same way; includes the resolved unsteadiness
        m = self.plane.idx0.size
        t = self.plane.t.ravel()
        ms = ((1 - t) * s[:m, 3] + t * s[m:, 3]).reshape(self.plane.valid.shape)
        rms = np.sqrt(np.maximum(ms, 0)) * self.dom.scale * self.plane.gain
        rms[~self.plane.valid] = np.nan
        out["speed_rms"] = rms
        out["samples"] = n
        return out

    # --- the loop -------------------------------------------------------------------------------------
    def run(self, on_frame: Callable[[dict], None] | None = None, stop: Callable[[], bool] | None = None,
            max_flow_throughs: float = 4.0, develop_flow_throughs: float = 1.0, tol: float = 0.01,
            frame_interval: float = 0.25, max_seconds: float | None = None) -> dict:
        ft = self.flow_through
        max_steps = int(max_flow_throughs * ft)
        develop = int(develop_flow_throughs * ft)
        check_every = max(1, ft // 4)
        acc_every = max(1, ft // 400)
        t0 = time.perf_counter()
        chunk = 20
        next_check = develop + check_every
        last_mean = None
        hits = 0
        converged = False
        self.state = "developing"
        self.be.reset_accumulated("plane")
        frames = 0
        history = []
        while self.be.steps < max_steps:
            if stop is not None and stop():
                self.state = "stopped"
                break
            ts = time.perf_counter()
            done = 0
            while done < chunk and self.be.steps < max_steps:
                n = min(acc_every - (self.be.steps % acc_every), chunk - done)
                self.be.step(n)
                done += n
                if self.be.steps >= develop and self.be.steps % acc_every == 0:
                    self.be.accumulate(self._pidx, "plane")
            self.be.sync()
            el = max(time.perf_counter() - ts, 1e-4)
            # aim each chunk at one frame interval
            chunk = int(min(max(chunk * frame_interval / el, 5), 5000))
            if self.be.steps >= develop:
                self.state = "averaging"
            if self.be.steps >= next_check:
                cur = self.mean()
                if cur is not None and last_mean is not None:
                    a, b = cur["speed"], last_mean
                    ok = np.isfinite(a) & np.isfinite(b)
                    change = float(np.sqrt(np.mean((a[ok] - b[ok]) ** 2)) / max(np.sqrt(np.mean(b[ok] ** 2)), 1e-9)) if ok.any() else 1.0
                    history.append(round(change, 4))
                    hits = hits + 1 if change < tol else 0
                    if hits >= 2:
                        converged = True
                if cur is not None:
                    last_mean = cur["speed"]
                next_check += check_every
            if on_frame is not None:
                frames += 1
                on_frame(self.frame())
            if converged:
                self.state = "converged"
                break
            if max_seconds is not None and time.perf_counter() - t0 > max_seconds:
                self.state = "time_limit"
                break
        else:
            self.state = "max_steps"
        wall = time.perf_counter() - t0
        self.stats = {"steps": self.be.steps, "flow_through_steps": ft, "flow_throughs": round(self.be.steps / ft, 2),
                      "seconds": round(wall, 2), "mlups": round(self.dom.setup.cells * self.be.steps / max(wall, 1e-9) / 1e6, 1),
                      "state": self.state, "convergence_history": history, "frames": frames,
                      "simulated_time_s": round(self.be.steps * self.dom.dt, 1)}
        return self.stats

    def frame(self) -> dict:
        """What the live view draws now: the mean once averaging has started, else the instantaneous plane."""
        m = self.mean() if self.state != "developing" else None
        p = m if m is not None else self.instantaneous()
        ft = self.flow_through
        progress = min(0.99, self.be.steps / (2.5 * ft)) if self.state not in ("converged", "stopped") else 1.0
        return {"state": self.state, "steps": self.be.steps, "flow_throughs": round(self.be.steps / ft, 2),
                "progress": round(progress, 3), "speed": p["speed"], "vector": p["vector"],
                "simulated_time_s": round(self.be.steps * self.dom.dt, 1), "mean": m is not None}

    def probe(self, points: np.ndarray, samples: int = 40, every: int | None = None) -> np.ndarray:
        """Mean world velocity (m/s) at arbitrary world points, trilinear between the eight surrounding cell
        centres (solid corners dropped and the weights renormalised), averaged over ``samples`` samples
        ``every`` steps apart (default: spread over a quarter flow-through)."""
        dom = self.dom
        nz, ny, nx = dom.shape
        p = dom.to_lattice(np.asarray(points, float)) - 0.5
        i0 = np.floor(p).astype(np.int64)
        f = p - i0
        idx, wts = [], []
        solid = dom.setup.flags & L.SOLID
        for dz in (0, 1):
            for dy in (0, 1):
                for dxx in (0, 1):
                    ix = np.clip(i0[:, 0] + dxx, 0, nx - 1)
                    iy = np.clip(i0[:, 1] + dy, 0, ny - 1)
                    iz = np.clip(i0[:, 2] + dz, 0, nz - 1)
                    w = (f[:, 0] if dxx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                    w = np.where(solid[iz, iy, ix] > 0, 0.0, w)
                    idx.append(ix + nx * (iy + ny * iz))
                    wts.append(w)
        idx = np.stack(idx, 1)
        wts = np.stack(wts, 1)
        wts = wts / np.maximum(wts.sum(1, keepdims=True), 1e-12)
        every = every or max(1, self.flow_through // (4 * samples))
        acc = np.zeros((idx.shape[0], 3))
        for _ in range(samples):
            self.be.step(every)
            s = self.be.sample(idx.ravel(), "probe")[:, :3].reshape(idx.shape + (3,))
            acc += (s * wts[..., None]).sum(1)
        return _world_vectors(dom, acc / samples)

    def close(self) -> None:
        self.be.close()
