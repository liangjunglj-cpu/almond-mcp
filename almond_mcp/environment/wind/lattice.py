"""D3Q19 lattice constants and the per-cell setup every backend shares.

Written from the published lattice-Boltzmann literature (Krueger et al., "The Lattice Boltzmann Method",
Springer 2017; regularised collision after Latt & Chopard 2006; Guo, Zheng & Shi 2002 forcing; Hou et al.
1996 eddy-viscosity relaxation). No code from other LBM packages is used.

Storage convention (all backends): populations are kept as deviations from the rest weights,
``f~ = f - w`` (Skordos 1993), single precision, flat index ``n = x + nx * (y + ny * z)`` with the
19 directions as the slowest axis: ``f[q * N + n]``. Arrays on the host are shaped (nz, ny, nx).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

C = np.array([[0, 0, 0], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1],
              [1, 1, 0], [-1, -1, 0], [1, -1, 0], [-1, 1, 0], [1, 0, 1], [-1, 0, -1], [1, 0, -1], [-1, 0, 1],
              [0, 1, 1], [0, -1, -1], [0, 1, -1], [0, -1, 1]], dtype=np.int64)
W = np.array([1 / 3] + [1 / 18] * 6 + [1 / 36] * 12)
Q = 19


def _index_of(v) -> int:
    return int(np.where((C == np.asarray(v)).all(axis=1))[0][0])


OPP = np.array([_index_of(-c) for c in C], dtype=np.int64)
REFY = np.array([_index_of((c[0], -c[1], c[2])) for c in C], dtype=np.int64)   # specular reflection in y
REFZ = np.array([_index_of((c[0], c[1], -c[2])) for c in C], dtype=np.int64)   # specular reflection in z

# cell flags
SOLID = 1          # bounce-back obstacle (building, terrain step)
GROUND = 2         # a solid whose top face is rough ground: populations coming up out of it reflect
                   # specularly and the wall-stress model supplies the friction instead
# boundary modes
X_INOUT, X_PERIODIC = 0, 1
Y_SLIP, Y_NOSLIP, Y_PERIODIC = 0, 1, 2
Z_SLIP, Z_NOSLIP = 0, 1

SQRT2 = float(np.sqrt(2.0))
KAPPA = 0.41       # von Karman constant


def feq_dev(rho: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Equilibrium deviations f_eq - w, shape (19, *rho.shape); u has a trailing axis of 3."""
    cu = np.tensordot(C.astype(float), np.moveaxis(u, -1, 0), axes=(1, 0))
    usq = (u * u).sum(-1)
    wq = W.reshape((Q,) + (1,) * rho.ndim)
    return wq * ((rho - 1.0) + rho * (3 * cu + 4.5 * cu * cu - 1.5 * usq))


@dataclass
class Setup:
    """Everything a backend needs to run one lattice (lattice units throughout).

    flags   (nz, ny, nx) uint8   SOLID / GROUND bits
    lmix    (nz, ny, nx) float32 eddy-viscosity length scale in cells (>= the Smagorinsky floor)
    cwall   (nz, ny, nx) float32 wall-stress coefficient of fluid cells resting on rough ground, else 0
    uin     (nz, ny, 3)  float32 inlet velocity per column (x = 0), lattice units
    """
    flags: np.ndarray
    lmix: np.ndarray
    cwall: np.ndarray
    uin: np.ndarray
    tau0: float = 0.5 + 3e-4         # molecular relaxation time: tau0 = 0.5 + 3 nu0
    fx: float = 0.0                  # uniform body force along +x (drives the ABL against ground stress)
    xmode: int = X_INOUT
    ymode: int = Y_SLIP
    zbot: int = Z_SLIP
    ztop: int = Z_SLIP
    umax: float = 0.3                # velocity limiter (stability guard, lattice units)
    extra: dict = field(default_factory=dict)

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(int(s) for s in self.flags.shape)           # (nz, ny, nx)

    @property
    def cells(self) -> int:
        nz, ny, nx = self.shape
        return nz * ny * nx

    def validate(self) -> None:
        nz, ny, nx = self.shape
        if min(nx, ny, nz) < 3:
            raise ValueError("The lattice needs at least 3 cells along each axis")
        for name, arr, shp in (("lmix", self.lmix, (nz, ny, nx)), ("cwall", self.cwall, (nz, ny, nx)),
                               ("uin", self.uin, (nz, ny, 3))):
            if arr.shape != shp:
                raise ValueError(f"{name} has shape {arr.shape}, expected {shp}")
        if not 0.5 < self.tau0 < 2.0:
            raise ValueError("tau0 must lie in (0.5, 2)")
        self.flags = np.ascontiguousarray(self.flags, dtype=np.uint8)
        self.lmix = np.ascontiguousarray(self.lmix, dtype=np.float32)
        self.cwall = np.ascontiguousarray(self.cwall, dtype=np.float32)
        self.uin = np.ascontiguousarray(self.uin, dtype=np.float32)

    def bytes_needed(self) -> int:
        """Device memory: two population sets plus the per-cell arrays."""
        return self.cells * (2 * Q * 4 + 1 + 4 + 4)
