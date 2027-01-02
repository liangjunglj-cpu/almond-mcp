"""Mesh-free elastic buckling of a rigid-jointed frame, as a reference for ``frame_solver``.

Every member is one exact beam-column element: the stability functions (the closed-form stiffness of a
prismatic Euler-Bernoulli member under constant axial force) in both bending planes, and the Wagner term in
torsion. The critical factor is found with the Wittrick-Williams count (W. H. Wittrick and F. W. Williams,
Int. J. Mech. Sci. 12 (1970) 781-791; Q. J. Mech. Appl. Math. 24 (1971) 263-284): the number of buckling
loads below alpha equals the number of negative eigenvalues of K(alpha) plus the number of fixed-ended
member loads below alpha. No member subdivision, so no discretisation error, and no close buckling modes
are missed. Loads must act at the nodes (constant axial force in every member).

Only the first-order axial forces come from ``frame_solver``; they are checked against OpenSees elsewhere."""
from __future__ import annotations

import math

import numpy as np

from almond_mcp import frame_solver as fs


def stability_functions(EI: float, L: float, P: float) -> np.ndarray:
    """Exact bending stiffness of [v1, th1, v2, th2] under axial force P (compression positive)."""
    t = P * L * L / EI
    u = math.sqrt(abs(t))
    if u < 1e-2:                                               # series: avoids 0/0 at P = 0
        s, c = 4 - 2 * t / 15, 2 + t / 30
    elif t > 0:
        d = 2 * (1 - math.cos(u)) - u * math.sin(u)
        s, c = u * (math.sin(u) - u * math.cos(u)) / d, u * (u - math.sin(u)) / d
    else:                                                      # divided by cosh u, so large u does not overflow
        ch, th = 1 / math.cosh(min(u, 700.0)), math.tanh(u)
        d = 2 * (ch - 1) + u * th
        s, c = u * (u - th) / d, u * (th - u * ch) / d
    a, b = (2 * (s + c) - t) * EI / L ** 3, (s + c) * EI / L ** 2
    s, c = s * EI / L, c * EI / L
    return np.array([[a, b, -a, b], [b, s, -b, c], [-a, -b, a, -b], [b, c, -b, s]])


def fixed_ended_loads_below(EI: float, L: float, P: float) -> int:
    """How many fixed-ended buckling loads of one member in one plane lie below P: half-angles h = kL/2 with
    sin h = 0 (symmetric) or tan h = h (antisymmetric)."""
    if P <= 0:
        return 0
    h = 0.5 * L * math.sqrt(P / EI)
    n = int(h // math.pi)
    for k in range(1, n + 1):                                  # tan h = h has one root in (k pi, k pi + pi/2)
        lo, hi = k * math.pi, (k + 0.5) * math.pi
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            # tan h - h, written without the pole
            lo, hi = (mid, hi) if math.tan(mid - k * math.pi) < mid else (lo, mid)
        n += lo < h
    return n


def critical_load_factor(frame: fs.Frame, combination: dict, tol: float = 1e-7) -> float:
    """Smallest alpha at which ``frame`` buckles under alpha x combination."""
    if any(e.truss or (e.releases and any(e.releases)) for e in frame.elements):
        raise ValueError("rigid-jointed beam members only")
    if frame.member_loads or frame.gravity is not None:
        raise ValueError("loads must act at the nodes (constant axial force per member)")
    m = fs.prepare(frame)
    N = fs.axial_forces(m, combination)

    def count(alpha: float) -> int:
        K, inside = np.zeros((m.ndof, m.ndof)), 0
        for ei, e in enumerate(frame.elements):
            _, L, T, idx = m.geo[ei]
            s, E, G, P = e.section, e.material.E, e.material.G, -alpha * N[ei]
            k = np.zeros((12, 12))
            for (i, j), v in (((0, 6), E * s.A / L), ((3, 9), (G * s.J - P * (s.Iy + s.Iz) / s.A) / L)):
                k[i, i] = k[j, j] = v
                k[i, j] = k[j, i] = -v
            for dofs, EI, sign in (((1, 5, 7, 11), E * s.Iz, 1.0), ((2, 4, 8, 10), E * s.Iy, -1.0)):
                S = np.array([1.0, sign, 1.0, sign])           # local ry = -dw/dx
                k[np.ix_(dofs, dofs)] += stability_functions(EI, L, P) * np.outer(S, S)
                inside += fixed_ended_loads_below(EI, L, P)
            K[np.ix_(idx, idx)] += T.T @ k @ T
        K = K[np.ix_(m.free, m.free)]
        return inside + int(np.count_nonzero(np.linalg.eigvalsh((K + K.T) / 2) < 0))

    lo, hi = 0.0, 1.0
    while count(hi) == 0:
        lo, hi = hi, 2 * hi
        if hi > 1e6:
            return math.inf
    while hi - lo > tol * hi:
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if count(mid) else (mid, hi)
    return hi


def gridshell(nx: int = 4, ny: int = 3, length: float = 13.0, width: float = 9.0, rise: float = 2.5,
              q: float = 20.0) -> fs.Frame:
    """Corner-supported gridshell roof: RHS 500x200x16 ribs on a doubly curved nx x ny grid, with CHS 88.9x5
    X-braces that cross without a joint, under q kN/m2 as nodal loads (case "Q"). The sections, the 3.25 x 3 m
    bay and the four corner supports are those of the shell roof in docs/research-2026-10-gh-stress-test.md;
    the surface is our own. Its critical mode is a brace buckling between almost rigid joints."""
    f, steel = fs.Frame(), fs.material("S355")
    rib, brace = fs.rhs(500, 200, 16), fs.chs(88.9, 5)
    n = {}
    for i in range(nx + 1):
        for j in range(ny + 1):
            u, v = 2 * i / nx - 1, 2 * j / ny - 1
            n[i, j] = f.add_node((length * i / nx, width * j / ny, rise * (2 - u * u - v * v) / 2))
    for i in range(nx + 1):
        for j in range(ny + 1):
            if i < nx:
                f.add_element(n[i, j], n[i + 1, j], rib, steel)
            if j < ny:
                f.add_element(n[i, j], n[i, j + 1], rib, steel)
            if i < nx and j < ny:
                f.add_element(n[i, j], n[i + 1, j + 1], brace, steel)
                f.add_element(n[i + 1, j], n[i, j + 1], brace, steel)
            share = (0.5 if i in (0, nx) else 1.0) * (0.5 if j in (0, ny) else 1.0)
            f.load(n[i, j], fz=-q * length * width / (nx * ny) * share, case="Q")
    for i in (0, nx):
        for j in (0, ny):
            f.pin(n[i, j])
    return f
