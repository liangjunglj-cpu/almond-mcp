"""Validation cases for the wind solver, shared by tests/test_wind.py and tools/wind_validation.py.

1. channel       body-force channel flow between no-slip walls vs the exact parabola (verification)
2. homogeneity   an empty site: the log-law approach flow must reach the outlet unchanged
                 (Blocken, Stathopoulos & Carmeliet 2007)
3. cylinder      Schaefer & Turek 1996, benchmark 3D-1Z: steady flow past a circular cylinder in a square
                 channel at Re = 20; published drag coefficient C_D in [6.05, 6.25]
4. aij_case_a    AIJ benchmark Case A (Meng & Hibi 1998 wind tunnel; Tominaga et al. 2008, JWEIA 96): a
                 1:1:2 building in a boundary layer, mean wind speed at z = 0.125 b around it. The data file
                 (CaseA(1_1_2).xls from www.aij.or.jp/jpn/publish/cfdguide) is not redistributed; point
                 ALMOND_AIJ_CASE_A at a local copy. Reading it needs xlrd.
Metrics for 4: hit rate q (|P - O| <= D |O| or |P - O| <= W, D = 0.25, W = 0.05 U_H; the VDI 3783-9 form),
FAC1.3 (share of points within a factor 1.3), correlation R, mean bias. Points where the experiment
measured below 0.1 U_H are dominated by fluctuation and kept, but also reported separately.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path

import numpy as np

from . import abl, lattice as L

SCHAEFER_TUREK_CD = (6.05, 6.25)


def _backend(setup, backend: str = "auto"):
    from . import run as R
    kind, dev = R.pick_backend(backend)
    if kind == "opencl":
        from .backend_cl import OpenCLBackend
        return OpenCLBackend(setup, dev)
    from .backend_numba import NumbaBackend
    return NumbaBackend(setup)


def channel(backend: str = "auto", nz: int = 24, nu: float = 0.1, force: float = 1e-6, steps: int = 20000) -> dict:
    """Max error of the channel profile relative to its peak."""
    nx, ny = 4, 3
    z = np.zeros((nz, ny, nx), np.float32)
    s = L.Setup(flags=z.astype(np.uint8), lmix=z, cwall=z, uin=np.zeros((nz, ny, 3), np.float32),
                tau0=0.5 + 3 * nu, fx=force, xmode=L.X_PERIODIC, ymode=L.Y_PERIODIC, zbot=L.Z_NOSLIP, ztop=L.Z_NOSLIP)
    be = _backend(s, backend)
    try:
        be.step(steps)
        u = be.sample(np.arange(nz) * nx * ny + 1 + nx)[:, 0] + 0.5 * force
    finally:
        be.close()
    zc = np.arange(nz) + 0.5
    exact = force / (2 * nu) * zc * (nz - zc)
    return {"max_error_rel": float(np.abs(u - exact).max() / exact.max()), "backend": be.kind}


def homogeneity(backend: str = "auto", nx: int = 300, nz: int = 60, dx: float = 2.0, z0: float = 0.3,
                speed10: float = 5.0, flow_throughs: float = 3.0) -> dict:
    """Largest deviation of the mean profile from the inlet log law at the domain middle and outlet."""
    from . import domain as D
    ny = 4
    ustar = abl.friction_velocity(speed10, 10.0, z0)
    flags = np.zeros((nz, ny, nx), np.uint8)
    s, scale = D.abl_setup(flags, np.zeros((ny, nx), np.int32), np.zeros(flags.shape, bool), dx, z0, ustar)
    be = _backend(s, backend)
    try:
        be.step(int(flow_throughs * nx / s.uin[:, 0, 0].mean()))
        zc = (np.arange(nz) + 0.5) * dx
        ref = abl.log_speed(zc, ustar, z0)
        out = {}
        for name, xi in (("middle", nx // 2), ("outlet", nx - 10)):
            u = be.sample(np.arange(nz) * nx * ny + nx + xi)[:, 0] * scale
            out[name] = float(np.abs((u - ref) / ref).max())
    finally:
        be.close()
    return {"max_deviation_rel": max(out.values()), **{f"{k}_rel": v for k, v in out.items()},
            "fetch_m": nx * dx, "z0_m": z0}


def cylinder(cells_per_d: int = 20, backend: str = "auto", tol: float = 1e-3, max_flow_throughs: float = 6.0) -> dict:
    """Schaefer & Turek 3D-1Z drag coefficient (momentum exchange on the bounce-back links)."""
    D_, h = 0.1, 0.1 / cells_per_d
    nx, ny, nz = int(round(2.5 / h)), int(round(0.41 / h)), int(round(0.41 / h))
    um = 0.1 if cells_per_d <= 20 else 0.06
    nu = 1e-3 * (h * um / 0.45) / h ** 2
    x = (np.arange(nx) + 0.5) * h
    y = (np.arange(ny) + 0.5) * h
    zc = (np.arange(nz) + 0.5) * h
    X, Y = np.meshgrid(x, y)
    flags = np.zeros((nz, ny, nx), np.uint8)
    flags[:, (X - 0.5) ** 2 + (Y - 0.2) ** 2 <= 0.05 ** 2] = L.SOLID
    Yz, Zz = np.meshgrid(y, zc)
    Hy, Hz = ny * h, nz * h
    uin = np.zeros((nz, ny, 3), np.float32)
    uin[..., 0] = 16 * um * Yz * Zz * (Hy - Yz) * (Hz - Zz) / (Hy ** 2 * Hz ** 2)
    zero = np.zeros(flags.shape, np.float32)
    s = L.Setup(flags=flags, lmix=zero, cwall=zero, uin=uin, tau0=0.5 + 3 * nu,
                ymode=L.Y_NOSLIP, zbot=L.Z_NOSLIP, ztop=L.Z_NOSLIP)
    be = _backend(s, backend)
    ubar = 4 * um / 9
    ft = int(nx / ubar)
    fluid = (flags & 1) == 0
    links = []
    for q in range(1, 19):
        cx, cy, cz = L.C[q]
        if cx == 0:
            continue
        nb = np.roll(flags, shift=(-cz, -cy, -cx), axis=(0, 1, 2)) & 1
        links.append((q, cx, fluid & (nb > 0)))
    t0 = time.perf_counter()
    hist = []
    try:
        prev = None
        for _ in range(int(max_flow_throughs * 3)):
            be.step(ft // 3)
            f = be.populations()
            fx = sum(2 * cx * (f[q][m].astype(np.float64) + L.W[q]).sum() for q, cx, m in links)
            cd = 2 * fx / (ubar ** 2 * cells_per_d * nz)
            hist.append(round(float(cd), 4))
            if prev is not None and abs(cd - prev) < tol:
                break
            prev = cd
    finally:
        be.close()
    lo, hi = SCHAEFER_TUREK_CD
    return {"cd": hist[-1], "reference": [lo, hi], "error_to_band_pct": round(100 * max(0, hist[-1] - hi, lo - hist[-1]) / hi, 2),
            "cells_per_d": cells_per_d, "cells": nx * ny * nz, "history": hist, "seconds": round(time.perf_counter() - t0, 1)}


# ---- AIJ Case A ---------------------------------------------------------------------------------------

def aij_case_a_path() -> Path | None:
    p = os.environ.get("ALMOND_AIJ_CASE_A")
    cands = [Path(p)] if p else []
    la = os.environ.get("LOCALAPPDATA")
    if la:
        cands.append(Path(la) / "Almond" / "wind" / "validation" / "CaseA_1_1_2.xls")
    for c in cands:
        if c.is_file() and c.stat().st_size > 1000:
            return c
    return None


def load_aij_case_a(path: str | Path) -> dict:
    import xlrd
    book = xlrd.open_workbook(str(path))
    inflow = book.sheet_by_name("Inflow")
    zb, U = [], []
    for r in range(2, inflow.nrows):
        row = inflow.row_values(r)
        if row and row[1] != "" and row[2] != "":
            zb.append(float(row[1]))
            U.append(float(row[2]))
    sheet = next(s for s in book.sheets() if "0.125" in s.name)
    pts = []
    for r in range(2, sheet.nrows):
        row = sheet.row_values(r)
        vals = [v for v in row if v != ""]
        if len(vals) >= 7 and isinstance(vals[0], float):
            _, xb, yb, zb_, u, v, w = vals[:7]
            pts.append((xb, yb, zb_, u, v, w))
    return {"inflow_zb": np.array(zb), "inflow_u": np.array(U), "points": np.array(pts, float)}


def fit_log_law(zb: np.ndarray, u: np.ndarray, top_b: float = 3.0) -> tuple[float, float]:
    """(u*/kappa, z0/b) of a log law fitted to the inflow below top_b building widths."""
    m = zb <= top_b
    A = np.c_[np.log(zb[m]), np.ones(m.sum())]
    a, c = np.linalg.lstsq(A, u[m], rcond=None)[0]       # u = a ln z - a ln z0
    return float(a), float(math.exp(-c / a))


def hit_rate(pred: np.ndarray, obs: np.ndarray, D: float = 0.25, W: float = 0.05) -> float:
    ok = (np.abs(pred - obs) <= D * np.abs(obs)) | (np.abs(pred - obs) <= W)
    return float(ok.mean())


def aij_case_a(path: str | Path | None = None, cells_per_b: int = 16, backend: str = "auto",
               margins: str = "compact", b: float = 20.0) -> dict:
    from . import domain as D, run as R
    path = path or aij_case_a_path()
    if path is None:
        raise FileNotFoundError("AIJ Case A data not found: set ALMOND_AIJ_CASE_A to CaseA(1_1_2).xls")
    data = load_aij_case_a(path)
    a, z0b = fit_log_law(data["inflow_zb"], data["inflow_u"])
    uh = float(np.interp(2.0, data["inflow_zb"], data["inflow_u"]))         # measured speed at roof height
    H = 2 * b
    v = np.array([[-b / 2, -b / 2, 0], [b / 2, -b / 2, 0], [b / 2, b / 2, 0], [-b / 2, b / 2, 0],
                  [-b / 2, -b / 2, H], [b / 2, -b / 2, H], [b / 2, b / 2, H], [-b / 2, b / 2, H]], float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    z0 = z0b * b
    # wind along +x: blowing towards east = coming from the west (270 deg) with north = +y
    wind = D.Wind(speed=a * math.log((H + z0) / z0), direction=270.0, reference_height=H, reference="site", terrain=z0)
    t0 = time.perf_counter()
    dom = D.build([D.Body(v, f, "building", "case A")], wind, dx=b / cells_per_b, margins=margins)
    run = R.WindRun(dom, backend=backend)
    try:
        stats = run.run(max_flow_throughs=4.0)
        P = data["points"]
        pts = np.c_[P[:, 0] * b, P[:, 1] * b, P[:, 2] * b]
        vel = run.probe(pts)
    finally:
        run.close()
    pred = np.linalg.norm(vel, axis=1) / float(abl.log_speed(H, dom.ustar, dom.z0))
    obs = np.linalg.norm(P[:, 3:6], axis=1) / uh
    r = float(np.corrcoef(pred, obs)[0, 1])
    fac = float(((pred / np.maximum(obs, 1e-9) >= 1 / 1.3) & (pred / np.maximum(obs, 1e-9) <= 1.3)).mean())
    strong = obs >= 0.1
    return {"hit_rate": round(hit_rate(pred, obs), 3), "hit_rate_obs_over_0_1": round(hit_rate(pred[strong], obs[strong]), 3),
            "fac1_3": round(fac, 3), "correlation": round(r, 3), "mean_bias": round(float((pred - obs).mean()), 3),
            "points": int(len(obs)), "cells_per_b": cells_per_b, "cell_m": dom.dx, "cells": dom.setup.cells,
            "blockage_pct": dom.info["blockage_pct"], "margins": margins, "fit": {"z0_over_b": round(z0b, 4), "u_h_ms": uh},
            "run": stats, "seconds": round(time.perf_counter() - t0, 1),
            "table": np.c_[P[:, :3], obs, pred].round(3).tolist()}
