"""Turning triangle meshes into lattice cells, and the distance from each cell to the nearest building.

Solids are found column by column: a vertical line through each column centre is intersected with every
triangle, the crossing heights are sorted, and the cells between pairs of crossings are solid. An odd
number of crossings means the mesh is open underneath (a roof without a floor slab, a terrain surface),
so the domain floor counts as the first crossing: open buildings and terrain then fill down to the floor,
which is what a site model means. Column centres are nudged by an irrational fraction of a cell so a line
never runs exactly through a shared triangle edge.
"""
from __future__ import annotations

import numpy as np

from ..kernel_lock import KERNEL_LOCK

_NUDGE = (0.5 + 1.1e-5 * np.sqrt(2.0), 0.5 + 1.3e-5 * np.sqrt(3.0))
_K = None


def _kernels():
    global _K
    if _K is not None:
        return _K
    from almond_mcp.environment import raytrace  # noqa: F401 - numba cache dir
    from numba import njit, prange

    @njit(cache=True)
    def crossings(tri, nx, ny, ox, oy):
        """(column index, z) of every column-line / triangle crossing. tri (T, 3, 3) in cell units."""
        cap = 1024
        cols = np.empty(cap, np.int64)
        zs = np.empty(cap, np.float64)
        k = 0
        for t in range(tri.shape[0]):
            ax, ay, az = tri[t, 0, 0], tri[t, 0, 1], tri[t, 0, 2]
            bx, by, bz = tri[t, 1, 0], tri[t, 1, 1], tri[t, 1, 2]
            cx, cy, cz = tri[t, 2, 0], tri[t, 2, 1], tri[t, 2, 2]
            den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(den) < 1e-12:
                continue                                   # vertical (wall) triangle: no column crosses it
            x0 = max(0, int(np.floor(min(ax, bx, cx) - ox)))
            x1 = min(nx - 1, int(np.ceil(max(ax, bx, cx) - ox)))
            y0 = max(0, int(np.floor(min(ay, by, cy) - oy)))
            y1 = min(ny - 1, int(np.ceil(max(ay, by, cy) - oy)))
            for iy in range(y0, y1 + 1):
                py = iy + oy
                for ix in range(x0, x1 + 1):
                    px = ix + ox
                    l1 = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / den
                    l2 = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / den
                    l3 = 1.0 - l1 - l2
                    if l1 < 0.0 or l2 < 0.0 or l3 < 0.0:
                        continue
                    if k >= cap:
                        cap *= 2
                        c2 = np.empty(cap, np.int64); z2 = np.empty(cap, np.float64)
                        c2[:k] = cols[:k]; z2[:k] = zs[:k]
                        cols = c2; zs = z2
                    cols[k] = iy * nx + ix
                    zs[k] = l1 * az + l2 * bz + l3 * cz
                    k += 1
        return cols[:k], zs[:k]

    @njit(cache=True)
    def fill(cols, zs, nx, ny, nz, out):
        """Mark solid cells between sorted crossing pairs; out (nz, ny, nx) uint8, value 1."""
        n = cols.size
        i = 0
        while i < n:
            j = i
            while j < n and cols[j] == cols[i]:
                j += 1
            c = cols[i]
            iy = c // nx
            ix = c - iy * nx
            m = j - i
            seg = np.sort(zs[i:j])
            start = 0
            if m % 2 == 1:                                  # open underneath: the floor is the first crossing
                k1 = min(nz - 1, int(np.floor(seg[0] - 0.5)))
                for k in range(0, k1 + 1):
                    out[k, iy, ix] = 1
                start = 1
            p = start
            while p + 1 < m:
                lo = seg[p]; hi = seg[p + 1]
                k0 = max(0, int(np.ceil(lo - 0.5)))
                k1 = min(nz - 1, int(np.floor(hi - 0.5)))
                for k in range(k0, k1 + 1):
                    out[k, iy, ix] = 1
                p += 2
            i = j
        return out

    @njit(parallel=True, cache=True)
    def edt_axis(g, axis_len, lines):
        """Exact 1D squared-distance transform (Felzenszwalb & Huttenlocher 2012) on each line of g (L, n)."""
        INF = 1e20
        for li in prange(lines):
            f = g[li].copy()
            n = axis_len
            v = np.zeros(n, np.int64)
            zz = np.zeros(n + 1)
            k = 0
            v[0] = 0
            zz[0] = -INF
            zz[1] = INF
            for q in range(1, n):
                s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * q - 2.0 * v[k])
                while s <= zz[k]:
                    k -= 1
                    s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * q - 2.0 * v[k])
                k += 1
                v[k] = q
                zz[k] = s
                zz[k + 1] = INF
            k = 0
            for q in range(n):
                while zz[k + 1] < q:
                    k += 1
                d = q - v[k]
                g[li, q] = d * d + f[v[k]]
        return g

    _K = (crossings, fill, edt_axis)
    return _K


def solid_cells(triangles_cells: np.ndarray, shape: tuple[int, int, int]) -> np.ndarray:
    """(nz, ny, nx) bool: cells whose centre is inside the meshes. Triangles are in cell units, the lattice
    origin at (0, 0, 0) = the corner of cell (0, 0, 0)."""
    crossings, fill, _ = _kernels()
    nz, ny, nx = shape
    out = np.zeros(shape, np.uint8)
    tri = np.ascontiguousarray(triangles_cells, dtype=np.float64)
    if tri.size == 0:
        return out.astype(bool)
    cols, zs = crossings(tri, nx, ny, _NUDGE[0], _NUDGE[1])
    if cols.size:
        order = np.lexsort((zs, cols))
        fill(cols[order], zs[order], nx, ny, nz, out)
    return out.astype(bool)


def top_surface(triangles_cells: np.ndarray, ny: int, nx: int) -> np.ndarray:
    """(ny, nx) height in cell units of the highest surface over each column centre; nan where there is none."""
    crossings, _, _ = _kernels()
    top = np.full(ny * nx, -np.inf)
    cols, zs = crossings(np.ascontiguousarray(triangles_cells, dtype=np.float64), nx, ny, _NUDGE[0], _NUDGE[1])
    np.maximum.at(top, cols, zs)
    return np.where(np.isfinite(top), top, np.nan).reshape(ny, nx)


def distance(solid: np.ndarray, cap: float = 1e6) -> np.ndarray:
    """Euclidean distance (cells) from each cell centre to the nearest solid cell centre; inf if none."""
    _, _, edt_axis = _kernels()
    if not solid.any():
        return np.full(solid.shape, np.inf, np.float32)
    g = np.where(solid, 0.0, 1e20)
    for axis in range(3):
        moved = np.moveaxis(g, axis, -1)
        shp = moved.shape
        lines = np.ascontiguousarray(moved).reshape(-1, shp[-1])
        with KERNEL_LOCK:
            edt_axis(lines, shp[-1], lines.shape[0])
        g = np.moveaxis(lines.reshape(shp), -1, axis)
    return np.minimum(np.sqrt(g), cap).astype(np.float32)
