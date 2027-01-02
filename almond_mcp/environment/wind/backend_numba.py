"""CPU backend (numba, all cores): the same algorithm as the OpenCL kernel in backend_cl.py.

About 30x slower than a laptop GPU, so the studies use it at preview resolution only.
"""
from __future__ import annotations

import numpy as np

from ..kernel_lock import KERNEL_LOCK
from . import lattice as L

_KERNELS = None


def _build():
    global _KERNELS
    if _KERNELS is not None:
        return _KERNELS
    from almond_mcp.environment import raytrace  # noqa: F401 - sets the numba cache dir (MAX_PATH-safe)
    from numba import njit, prange

    CX = L.C[:, 0].astype(np.int64).copy()
    CY = L.C[:, 1].astype(np.int64).copy()
    CZ = L.C[:, 2].astype(np.int64).copy()
    OPP, REFY, REFZ = L.OPP.copy(), L.REFY.copy(), L.REFZ.copy()
    WQ = L.W.astype(np.float32)
    S2 = np.float32(L.SQRT2)

    @njit(inline="always", fastmath=True)
    def feqd(q, rho, ux, uy, uz, usq):
        cu = CX[q] * ux + CY[q] * uy + CZ[q] * uz
        return WQ[q] * ((rho - 1.0) + rho * (3.0 * cu + 4.5 * cu * cu - 1.5 * usq))

    @njit(parallel=True, fastmath=True, cache=True)
    def init_eq(f, flags, uin):
        nz, ny, nx = flags.shape
        for z in prange(nz):
            for y in range(ny):
                ux = uin[z, y, 0]; uy = uin[z, y, 1]; uz = uin[z, y, 2]
                usq = ux * ux + uy * uy + uz * uz
                for x in range(nx):
                    solid = flags[z, y, x] & 1
                    for q in range(19):
                        f[q, z, y, x] = 0.0 if solid else feqd(q, 1.0, ux, uy, uz, usq)

    @njit(parallel=True, fastmath=True, cache=True)
    def step(fa, fb, flags, lmix, cwall, uin, tau0, fx, xmode, ymode, zbot, ztop, umax):
        nz, ny, nx = flags.shape
        for zp in prange(nz):
            z = np.int64(zp)                     # prange indices are unsigned: keep the arithmetic integer
            fl = np.empty(19, np.float32)
            for y in range(ny):
                for x in range(nx):
                    if flags[z, y, x] & 1:
                        continue
                    if xmode == 0 and (x == 0 or x == nx - 1):
                        mx = 1 if x == 0 else nx - 2
                        msolid = flags[z, y, mx] & 1
                        r1 = 1.0; u1x = 0.0; u1y = 0.0; u1z = 0.0
                        if not msolid:
                            r1 = 1.0; jx = 0.0; jy = 0.0; jz = 0.0
                            for q in range(19):
                                v = fa[q, z, y, mx]; r1 += v; jx += v * CX[q]; jy += v * CY[q]; jz += v * CZ[q]
                            u1x = jx / r1; u1y = jy / r1; u1z = jz / r1
                        if x == 0:
                            rb = r1; ubx = uin[z, y, 0]; uby = uin[z, y, 1]; ubz = uin[z, y, 2]
                        else:
                            rb = 1.0; ubx = u1x; uby = u1y; ubz = u1z
                        us1 = u1x * u1x + u1y * u1y + u1z * u1z
                        usb = ubx * ubx + uby * uby + ubz * ubz
                        for q in range(19):
                            neq = 0.0 if msolid else fa[q, z, y, mx] - feqd(q, r1, u1x, u1y, u1z, us1)
                            fb[q, z, y, x] = feqd(q, rb, ubx, uby, ubz, usb) + neq
                        continue
                    rho = 1.0; jx = 0.0; jy = 0.0; jz = 0.0
                    for q in range(19):
                        sx = x - CX[q]; sy = y - CY[q]; sz = z - CZ[q]; qq = q; bb = False
                        if sx < 0 or sx >= nx:
                            sx = (sx + nx) % nx
                        if sy < 0 or sy >= ny:
                            if ymode == 2:
                                sy = (sy + ny) % ny
                            elif ymode == 0:
                                qq = REFY[qq]; sy = y
                            else:
                                bb = True
                        if sz < 0:
                            if zbot == 0:
                                qq = REFZ[qq]; sz = z
                            else:
                                bb = True
                        elif sz >= nz:
                            if ztop == 0:
                                qq = REFZ[qq]; sz = z
                            else:
                                bb = True
                        v = 0.0
                        if not bb:
                            fm = flags[sz, sy, sx]
                            if fm & 1:
                                if (fm & 2) and CZ[q] == 1:
                                    if flags[z, sy, sx] & 1:
                                        bb = True
                                    else:
                                        v = fa[REFZ[qq], z, sy, sx]
                                else:
                                    bb = True
                            else:
                                v = fa[qq, sz, sy, sx]
                        if bb:
                            v = fa[OPP[q], z, y, x]
                        fl[q] = v; rho += v; jx += v * CX[q]; jy += v * CY[q]; jz += v * CZ[q]
                    Fx = fx; Fy = 0.0; Fz = 0.0
                    cw = cwall[z, y, x]
                    if cw > 0.0:
                        hx = jx / rho; hy = jy / rho; uh = np.sqrt(hx * hx + hy * hy)
                        Fx -= cw * rho * uh * hx; Fy -= cw * rho * uh * hy
                    ux = (jx + 0.5 * Fx) / rho; uy = (jy + 0.5 * Fy) / rho; uz = (jz + 0.5 * Fz) / rho
                    usq = ux * ux + uy * uy + uz * uz
                    if usq > umax * umax:
                        s = umax / np.sqrt(usq); ux *= s; uy *= s; uz *= s; usq = umax * umax
                    pxx = 0.0; pyy = 0.0; pzz = 0.0; pxy = 0.0; pxz = 0.0; pyz = 0.0
                    for q in range(19):
                        d = fl[q] - feqd(q, rho, ux, uy, uz, usq)
                        cx = CX[q]; cy = CY[q]; cz = CZ[q]
                        pxx += cx * cx * d; pyy += cy * cy * d; pzz += cz * cz * d
                        pxy += cx * cy * d; pxz += cx * cz * d; pyz += cy * cz * d
                    Pi = np.sqrt(pxx * pxx + pyy * pyy + pzz * pzz + 2.0 * (pxy * pxy + pxz * pxz + pyz * pyz))
                    lm = lmix[z, y, x]
                    tau = 0.5 * (tau0 + np.sqrt(tau0 * tau0 + 18.0 * S2 * lm * lm * Pi / rho))
                    om = 1.0 / tau
                    t3 = 1.0 / 3.0
                    for q in range(19):
                        cx = CX[q]; cy = CY[q]; cz = CZ[q]
                        reg = 4.5 * WQ[q] * ((cx * cx - t3) * pxx + (cy * cy - t3) * pyy + (cz * cz - t3) * pzz
                                             + 2.0 * (cx * cy * pxy + cx * cz * pxz + cy * cz * pyz))
                        reg -= 1.5 * WQ[q] * (cx * Fx + cy * Fy + cz * Fz)   # first moment of f_neq is -F/2
                        cu = cx * ux + cy * uy + cz * uz
                        S = WQ[q] * (3.0 * ((cx - ux) * Fx + (cy - uy) * Fy + (cz - uz) * Fz)
                                     + 9.0 * cu * (cx * Fx + cy * Fy + cz * Fz))
                        fb[q, z, y, x] = feqd(q, rho, ux, uy, uz, usq) + (1.0 - om) * reg + (1.0 - 0.5 * om) * S

    @njit(parallel=True, fastmath=True, cache=True)
    def sample(f, idx, out):
        N = f.shape[1] * f.shape[2] * f.shape[3]
        ff = f.reshape(19, N)
        for i in prange(idx.size):
            m = idx[i]
            r = 1.0; jx = 0.0; jy = 0.0; jz = 0.0
            for q in range(19):
                v = ff[q, m]; r += v; jx += v * CX[q]; jy += v * CY[q]; jz += v * CZ[q]
            out[i, 0] = jx / r; out[i, 1] = jy / r; out[i, 2] = jz / r; out[i, 3] = r

    _KERNELS = (init_eq, step, sample)
    return _KERNELS


def available() -> bool:
    try:
        import numba  # noqa: F401
        return True
    except ImportError:
        return False


class NumbaBackend:
    kind = "numba"

    def __init__(self, setup: L.Setup):
        setup.validate()
        self.setup = setup
        self._init, self._step, self._sample = _build()
        nz, ny, nx = setup.shape
        self.N = setup.cells
        self.fa = np.zeros((19, nz, ny, nx), np.float32)
        self.fb = np.zeros_like(self.fa)
        self._acc: dict[str, list] = {}
        self.steps = 0
        import os
        self.device_info = {"name": f"CPU ({os.cpu_count()} threads)", "gpu": False}
        self.init_equilibrium()

    @property
    def label(self) -> str:
        return f"CPU (numba) - {self.device_info['name']}"

    def init_equilibrium(self) -> None:
        with KERNEL_LOCK:
            self._init(self.fa, self.setup.flags, self.setup.uin)
        self.steps = 0

    def set_inlet(self, uin: np.ndarray) -> None:
        self.setup.uin = np.ascontiguousarray(uin, dtype=np.float32)

    def step(self, count: int = 1) -> None:
        s = self.setup
        for _ in range(int(count)):
            with KERNEL_LOCK:                        # per step, so that two studies take turns
                self._step(self.fa, self.fb, s.flags, s.lmix, s.cwall, s.uin, np.float32(s.tau0), np.float32(s.fx),
                           s.xmode, s.ymode, s.zbot, s.ztop, np.float32(s.umax))
            self.fa, self.fb = self.fb, self.fa
            self.steps += 1

    def sync(self) -> None:
        pass

    def sample(self, idx: np.ndarray, name: str = "_") -> np.ndarray:
        idx = np.ascontiguousarray(idx, dtype=np.int64).ravel()
        out = np.empty((idx.size, 4), np.float32)
        if idx.size:
            with KERNEL_LOCK:
                self._sample(self.fa, idx, out)
        return out

    def accumulate(self, idx: np.ndarray, name: str) -> None:
        s = self.sample(idx, name)
        acc = self._acc.get(name)
        if acc is None or acc[0].shape[0] != s.shape[0]:
            acc = self._acc[name] = [np.zeros((s.shape[0], 4), np.float64), 0]
        acc[0][:, :3] += s[:, :3]
        acc[0][:, 3] += (s[:, :3].astype(np.float64) ** 2).sum(1)
        acc[1] += 1

    def read_accumulated(self, name: str) -> tuple[np.ndarray, int]:
        acc = self._acc.get(name)
        if acc is None:                       # nothing accumulated yet (stopped during the first flow-through)
            return np.zeros((0, 4), np.float32), 0
        return acc[0].astype(np.float32), acc[1]

    def reset_accumulated(self, name: str) -> None:
        acc = self._acc.get(name)
        if acc is not None:
            acc[0][:] = 0
            acc[1] = 0

    def populations(self) -> np.ndarray:
        return self.fa.copy()

    def close(self) -> None:
        self.fa = self.fb = None
