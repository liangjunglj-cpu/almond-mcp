"""Clean rebuilds of library assets that fitting did not do justice.

The webbed armchair and leather lounge chair have torn GLBs (44,000-57,000 open edges), so
QuadRemesh outlined every tear: cages of 50,000 quads, hours of Make2D. The cantilever armchair
fitted, but as 10,000-quad SubDs whose drawing came out broken; the bollard lost its flared cap.
Here each is modelled as a person would model it, with dimensions measured from the mesh, and
gated against the mesh like any other plan.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import core as c

# Side elevation of the armchair (y, z, fillet radius), least-squares fitted to the mesh outline.
LOOP = [(-317.7, 12.1, 79.5), (292.5, 11.2, 75.9), (296.3, 276.6, 724.6), (254.0, 458.5, 181.7),
        (143.0, 516.0, 223.9), (-335.5, 599.3, 132.0), (-342.0, 309.7, 2137.1)]
SIDE_RAIL = [(-330.0, 355.0, 0), (-244.7, 354.0, 492.4), (145.8, 270.9, 66.6), (188.3, 490.7, 1050.3), (330.0, 791.6, 0)]


def webbed_armchair() -> c.Block:
    """Bent-birch loops, L-shaped side rails and a webbing seat drawn as one smooth sheet."""
    b = c.Block("gen-armchair-bent-birch-webbed-1", "seating")
    b.extrude("LEG", c.strip(LOOP, 22, closed=True), 63, (-312.5, 0, 0), (312.5, 0, 0), along="x")
    b.extrude("RAIL", c.strip(SIDE_RAIL, 44, end_radius=6), 39, (-261, 0, 0), (261, 0, 0), along="x")
    web = c._offset(SIDE_RAIL, 20.0, False)  # on the sitter's side of the rails
    b.extrude("SEAT", c.strip(web, 9, end_radius=3), 482, (0, 0, 0), along="x", material="fabric-linen")
    b.extrude("RAIL", c.rect(24, 46, 7, -341, 350), 562, (0, 0, 0), along="x")  # front cross rail
    end, d = np.array(SIDE_RAIL[-1][:2]), np.array(SIDE_RAIL[-1][:2]) - np.array(SIDE_RAIL[-2][:2])
    d = d / np.linalg.norm(d)
    end = end + 2 * np.array([-d[1], d[0]])  # top cross rail, behind the webbing
    b.extrude("RAIL", c.strip([(*(end - 40 * d), 0), (*end, 0)], 27, end_radius=7), 482, (0, 0, 0), along="x")
    return b


# --- leather and plywood lounge chair ---------------------------------------------------------

def _through(cage, rounds: int = 5):
    """Control cage whose SubD passes through the given points (a small cage, so this settles)."""
    target, quads = cage
    f = np.asarray(quads)
    control = target.copy()
    for _ in range(rounds):
        control = control + 0.8 * (target - c._limit(control, f))
    return control, quads


def _padded_body(b: c.Block, body: dict, ply: float, seam: float):
    """A plywood shell and the cushion in it, lofted through measured cross-sections."""
    start, along = np.array([0, *body["a"]], float), np.array([0, *body["b"]], float) - np.array([0, *body["a"]], float)
    v = along / np.linalg.norm(along)
    w = np.array([0, -v[2], v[1]])
    shell, inner, bed, face = [], [], [], []
    for f, s, t in zip(body["stations"], body["shell"], body["face"]):
        s, t = np.array(s, float), np.array(t, float)
        tangent = np.gradient(s, axis=0)
        normal = np.column_stack([-tangent[:, 1], tangent[:, 0]])
        normal /= np.linalg.norm(normal, axis=1)[:, None]  # s runs left to right round the back: this points inside
        place = lambda p: start + f * along + p[:, :1] * np.array([1.0, 0, 0]) + p[:, 1:] * w
        shell.append(place(s))
        inner.append(place(s + ply * normal))
        bed.append(place(s + (ply - 3) * normal))
        lift = np.sin(np.linspace(0, np.pi, len(t))) ** 0.5  # the face meets the shell a seam's width inside the rim
        face.append(place(np.column_stack([t[:, 0] * (1 - seam * (1 - lift)), t[:, 1] + 4 * (1 - lift)])))
    shell, inner, bed, face = (np.array(g) for g in (shell, inner, bed, face))
    b.subd("PANEL", _through(c.sheet(inner, shell), 3))
    b.subd("SEAT", _through(c.sheet(face, bed, mid=True)), material="rubber-black")


def leather_lounge_chair() -> c.Block:
    """Three plywood shells with cushions, two arm pads, on a five-star base."""
    b = c.Block("gen-lounge-chair-leather-plywood-1", "seating")
    bodies = json.loads((Path(__file__).parent / "lounge_chair.json").read_text(encoding="utf-8"))
    for name in ("seat", "back", "head"):
        _padded_body(b, bodies[name], 13, 0.03)

    # arm pads: one profile (x, z) run along a line that falls toward the back
    fall = c._unit((0, 1, -0.125))
    up = np.array([0, -fall[2], fall[1]])
    pad = [(274, 381, 6), (341, 381, 10), (341, 451, 28), (438, 451, 8), (438, 506, 10), (284, 506, 78)]
    first = len(b.parts)
    # local x = -X and y = up make local z run along the arm; origin is the arm's middle
    mid_y, mid_drop = -74.0, -0.125 * (-74.0 + 200.0)
    b.extrude("RAIL", [(-x, (z - 440) * up[2], r) for x, z, r in pad], 388, (0, mid_y, 440 + mid_drop),
              axes=(np.array([-1.0, 0, 0]), up))
    # the seat shell's ear, rising outside the pad
    lean = np.array([np.sin(np.radians(10)), 0, np.cos(np.radians(10))])
    ear = [(-285, -55, 10), (-266, 5, 25), (-226, 78, 22), (-84, 66, 30), (-50, -5, 40), (-20, -55, 10)]
    b.extrude("PANEL", ear, 13, (353, 0, 366), axes=(np.array([0, 1.0, 0]), lean))
    # the back shell's wing, under the pad
    tilt = np.array([np.sin(np.radians(8)), 0, np.cos(np.radians(8))])
    wing = [(-44, 14, 12), (-34, 60, 18), (90, 48, 8), (140, 44), (140, -40), (95, -60, 8), (55, -10, 40)]
    b.extrude("PANEL", wing, 16, (340, 0, 358), axes=(np.array([0, 1.0, 0]), tilt))
    b.mirror_x(first)

    # base: five legs from a hub at (0, -62), feet, column and under-seat bracket
    hub = np.array([0.0, -62.0, 0.0])
    for foot in ((0, 238), (302, 46), (-302, 46), (190, -312), (-190, -312)):
        d = np.array([*foot, 0.0]) - hub
        reach = float(np.linalg.norm(d))
        d /= reach
        leg = [(12, 37), (60, 37), (reach - 12, 18), (reach + 10, 18), (reach + 10, 49, 4), (reach * 0.5, 74), (46, 97, 8), (12, 97)]
        b.extrude("LEG", leg, 27, hub, axes=(d, c.Z))
        b.cylinder("POST", 18, 38, hub + d * (reach - 3) + np.array([0, 0, 9]))
    b.revolve("POST", [(37, 0), (37, 34), (97, 34), (100, 30), (112, 24), (138, 24), (142, 34), (190, 36), (190, 0)], hub)
    for x, y, z in ((118, -205, 207), (-118, -205, 207), (138, -8, 168), (-138, -8, 168)):
        p, q = np.array([0, -62, 163.0]), np.array([x, y, z], float)
        d = c._unit(q - p)
        side = c._unit(np.cross(c.Z, d))
        b.box("RAIL", (np.linalg.norm(q - p), 24, 18), (p + q) / 2, axes=(d, side, np.cross(d, side)))
    # the two braces that carry the headrest
    for x in (-164, 164):
        for lo, hi in (((215, 262), (350, 540)), ((350, 540), (424, 742))):
            p, q = np.array([x, lo[0], lo[1]], float), np.array([x, hi[0], hi[1]], float)
            d = c._unit(q - p)
            n = np.cross(c.X, d)
            b.box("RAIL", (np.linalg.norm(q - p), 26, 12), (p + q) / 2 + n * -2, axes=(d, c.X, np.cross(d, c.X)))
    return b


# --- cantilever armchair ------------------------------------------------------------------------

# Side elevation (y, z, fillet radius), least-squares fitted to the mesh. The plywood shell is
# dished: its middle hangs lower and further back than its edges.
CANTILEVER_LOOP = [(-374.1, 7.5, 80.2), (309.9, 7.5, 90.5), (312.9, 185.5, 1780.8), (292.7, 534.0, 100.8),
                   (-385.2, 568.0, 173.0), (-396.5, 233.3, 2134.7)]
SHELL_MIDDLE = [(-444.9, 337.4, 0), (-322.0, 326.5, 1926.6), (219.5, 232.7, 77.7), (258.0, 479.8, 245.2), (430.4, 729.8, 341.4), (447.4, 972.0, 0)]
SHELL_EDGE = [(-442.3, 356.4, 0), (-264.0, 343.2, 2631.3), (202.1, 253.0, 58.3), (225.3, 476.8, 320.1), (405.1, 729.6, 308.6), (427.7, 974.1, 0)]


def _cushion(b: c.Block, cushion: dict):
    """A loose cushion through the faces measured from the mesh, its edges bulging to full size."""
    o, v = np.array([0, *cushion["origin"]], float), np.array([0, *cushion["along"]], float)
    w = np.array([0, -v[2], v[1]])
    lo, hi, half = cushion["from"], cushion["to"], cushion["half"]
    x = [-k for k in cushion["across"][:0:-1]] + list(cushion["across"])
    mirror = lambda row: list(row[:0:-1]) + list(row)
    grid = lambda face: np.array([[o + v * (lo + f * (hi - lo)) + np.array([k * half, 0, 0]) + w * h for k, h in zip(x, mirror(row))]
                                  for f, row in zip(cushion["stations"], face)])
    top, bottom = grid(cushion["top"]), grid(cushion["bottom"])
    n, m = top.shape[:2]

    def edge(i, j, p):  # the rim: out to the cushion's full width and length, less at the corners
        corner = i in (0, n - 1) and j in (0, m - 1)
        out = 0.55 if corner else 1.0
        if j in (0, m - 1):
            p = p + np.array([np.sign(p[0]) * out * (half - abs(p[0])), 0, 0])
        if i in (0, n - 1):
            p = p + v * out * ((lo if i == 0 else hi) - float((p - o) @ v))
        return p

    b.subd("SEAT", _through(c.sheet(top, bottom, mid=edge)), material="fabric-linen")


def cantilever_armchair() -> c.Block:
    """Two bent-birch loops, a dished plywood shell and three loose cushions."""
    b = c.Block("gen-armchair-cantilever-bentwood-1", "seating")
    # 15 mm, not the mesh's 12: under 14 mm the two edges are drawn as one line at 1:20
    b.extrude("LEG", c.strip(CANTILEVER_LOOP, 15, closed=True), 70, (-308.5, 0, 0), (308.5, 0, 0), along="x")
    # shares along the shell, closer together round the bends
    shares = np.concatenate([np.linspace(0, 0.4, 7)[:-1], np.linspace(0.4, 0.52, 8)[:-1], np.linspace(0.52, 1, 14)])
    middle, side = c.along(c.path_points(SHELL_MIDDLE), shares), c.along(c.path_points(SHELL_EDGE), shares)
    top, bottom = [], []
    # 270 a side tucks the shell behind the cushions; standing a few mm proud, it swallowed their outline
    for x in (-270.0, -259.0, -190.0, -95.0, 0.0, 95.0, 190.0, 259.0, 270.0):
        line = middle + (side - middle) * (x / 250.0) ** 2
        tangent = np.gradient(line, axis=0)
        normal = np.column_stack([-tangent[:, 1], tangent[:, 0]])
        normal /= np.linalg.norm(normal, axis=1)[:, None]
        place = lambda p: np.column_stack([np.full(len(p), x), p])
        top.append(place(line + 10 * normal))
        bottom.append(place(line - 10 * normal))
    b.subd("PANEL", _through(c.sheet(np.array(top), np.array(bottom)), 3))
    cushions = json.loads((Path(__file__).parent / "cantilever_cushions.json").read_text(encoding="utf-8"))
    for name in ("seat", "back", "head"):
        _cushion(b, cushions[name])
    return b


# --- birch stool --------------------------------------------------------------------------------

def birch_stool() -> c.Block:
    """A round seat on four bent legs (the mesh has four, whatever the asset is called)."""
    b = c.Block("gen-stool-bent-birch-3leg-1", "seating")
    b.cylinder("SEAT", 29, 386, (0, 0, 425.5))
    # (distance from the middle, z): down the outside of a leg, back up its inside. The top is let
    # into the seat, so the bend meets its underside at an angle instead of grazing it
    leg = [(203.6, 423, 42), (244.3, 0), (217.0, 0), (179.7, 386, 20)]
    across = [(-r, *rest) for r, *rest in leg]
    b.extrude("LEG", leg + across[::-1], 35, (0, 0, 0), along="x")  # one strip makes the front and back legs
    b.extrude("LEG", [(17.5, 423), *leg, (17.5, 386)], 35, (0, 0, 0), axes=(c.X, c.Z))
    b.mirror_x(len(b.parts) - 1)
    return b


# --- bollard --------------------------------------------------------------------------------------

def bollard() -> c.Block:
    """A plain post under a flared, domed cap."""
    b = c.Block("gen-bollard-1", "site_furniture", "steel-painted-charcoal")
    b.cylinder("POST", 868, 164.6, (0, 0, 434))
    # the cap, on a spigot that drops inside the post
    b.turned("BODY", [(847, 0), (847, 77), (868, 77), (868, 80.5), (875, 81.6, 9), (886.8, 98.4, 4.5), (897, 84, 14), (900, 60, 60), (900, 0)], (0, 0, 0))
    return b
