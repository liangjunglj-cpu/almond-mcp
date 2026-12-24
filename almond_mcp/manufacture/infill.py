"""Sparse-infill patterns for the 3D-print slicer (print_3d.py), from their geometric definitions.

Every pattern is drawn on a grid fixed to the bed (or, for the spirals, centred on the bed), so
that layers line up, and spaced so that the line it lays down per square millimetre is what the
density asks for: a line of width ``w`` covers ``w`` mm2 per mm, so a density ``d`` needs
``d / w`` mm of line per mm2. The spacing of each pattern follows from its geometry:

=====================  =========================================================  ==============
pattern                definition                                                   spacing
=====================  =========================================================  ==============
concentric             rings parallel to the region's edge                          w / d
rectilinear            parallel lines joined end to end, 45 / 135 degrees in        w / d
                       turn, the grid moved half a spacing every second pair
aligned rectilinear    as rectilinear, the grid never moved: every second layer     w / d
                       lies exactly on the one two below
grid                   two crossing families (45 and 135 degrees) every layer       2 w / d
line                   parallel lines, not joined, 45 / 135 degrees in turn         w / d
cubic                  the cut of three families of planes of cubes standing on     3 w / d
                       a corner: three line families at 120 degrees that shift
                       by z / sqrt(2) as the layers rise
adaptive cubic         cubic at twice the spacing (half the density) inside, and    3 w / d near
                       the full cubic near the walls and under top surfaces        walls and tops
triangles              three families at 60 degrees through common points           3 w / d
tri-hexagon            the same three families, one moved by half a spacing, so     3 w / d
                       that they make hexagons and triangles (a kagome)
gyroid                 the cut of the gyroid surface, which turns with z            period 2.5 w / d
honeycomb              flat-topped hexagons of side a, printed as waves whose       a = 8 w / (3 sqrt3 d)
                       flats meet (double walls), turned 60 degrees per layer
                       about a cell centre (the same cells every layer)
3D honeycomb           waves whose flats grow and shrink with z, turning 90         c = 1.648 w / d
                       degrees every cell height: cells closed in 3D
Hilbert curve          the Hilbert space-filling curve on a square grid             w / d
Archimedean chords     an Archimedean spiral about the bed centre, drawn in         w / d
                       straight chords
octagram spiral        a spiral of eight-pointed stars about the bed centre         P / (2 K) w / d
cross hatch            lines that bend into zigzags with z until neighbours meet    1.216 w / d
                       (a diamond grid), then straighten, turning 90 degrees
                       every cell height
lightning              only under top surfaces: the area that holds a top,          w / d inside
                       shrinking by one layer height per layer going down          that area
=====================  =========================================================  ==============

(P and K are the perimeter and area of the unit star.) The spirals, the Hilbert curve and the
cubic family are defined here from the mathematics, not from any slicer's code: Bambu Studio,
OrcaSlicer, PrusaSlicer and Cura are AGPL and none of their code was read.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon

EMPTY = Polygon()

PATTERNS = ("concentric", "rectilinear", "aligned_rectilinear", "grid", "line", "cubic", "adaptive_cubic",
            "triangles", "tri_hexagon", "gyroid", "honeycomb", "honeycomb_3d", "hilbert_curve",
            "archimedean_chords", "octagram_spiral", "cross_hatch", "lightning")
# other spellings people use, normalised (lower case, letters and digits only)
ALIASES = {"lines": "line", "3dhoneycomb": "honeycomb_3d", "hilbert": "hilbert_curve", "archimedean": "archimedean_chords",
           "octagram": "octagram_spiral", "trihexagon": "tri_hexagon", "crosshatch": "cross_hatch",
           "adaptivecubic": "adaptive_cubic", "alignedrectilinear": "aligned_rectilinear"}
# the patterns that hold the same density everywhere (the others put it where it is needed)
UNIFORM = tuple(p for p in PATTERNS if p not in ("adaptive_cubic", "lightning"))
LABELS = {"concentric": "Concentric", "rectilinear": "Rectilinear", "aligned_rectilinear": "Aligned rectilinear",
          "grid": "Grid", "line": "Line", "cubic": "Cubic", "adaptive_cubic": "Adaptive cubic", "triangles": "Triangles",
          "tri_hexagon": "Tri-hexagon", "gyroid": "Gyroid", "honeycomb": "Honeycomb", "honeycomb_3d": "3D honeycomb",
          "hilbert_curve": "Hilbert curve", "archimedean_chords": "Archimedean chords",
          "octagram_spiral": "Octagram spiral", "cross_hatch": "Cross hatch", "lightning": "Lightning"}

MAX_RINGS = 400               # concentric rings in one region
STAR_INNER = 0.72             # radius of the inner corners of the octagram, of the outer ones
CHORD_MM = 1.5                # length of a chord of the Archimedean spiral


def _mean(f, n: int = 4001) -> float:
    t = np.linspace(0.0, 1.0, n)
    return float(np.trapezoid(f(t), t))


# line per area of a 3D honeycomb wave, times its cell size c (averaged over a cell height)
HONEYCOMB_3D_K = 0.5 + _mean(lambda t: np.sqrt((1 - t) ** 2 + 1))
# line per area of a cross-hatch wave, times its spacing (averaged over a cell height)
CROSS_HATCH_K = _mean(lambda t: np.sqrt(1 + np.sin(np.pi * t) ** 2))


def _star() -> tuple:
    """(perimeter, area) of the unit octagram: 16 corners, alternately at radius 1 and STAR_INNER."""
    angle = np.arange(16) * math.pi / 8
    radius = np.where(np.arange(16) % 2 == 0, 1.0, STAR_INNER)
    x, y = radius * np.cos(angle), radius * np.sin(angle)
    perimeter = float(np.hypot(np.diff(np.append(x, x[0])), np.diff(np.append(y, y[0]))).sum())
    area = float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    return perimeter, area


STAR_P, STAR_K = _star()


def spacing(pattern: str, width: float, density: float) -> float:
    """The characteristic spacing of a pattern (see the module table) for this line width and density."""
    base = width / density
    return {"grid": 2 * base, "cubic": 3 * base, "adaptive_cubic": 3 * base, "triangles": 3 * base,
            "tri_hexagon": 3 * base, "gyroid": 2.5 * base, "honeycomb": 8 * base / (3 * math.sqrt(3)),
            "honeycomb_3d": HONEYCOMB_3D_K * base, "octagram_spiral": STAR_P / (2 * STAR_K) * base,
            "cross_hatch": CROSS_HATCH_K * base}.get(pattern, base)


# --- helpers ------------------------------------------------------------------------------------

def _polys(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    kind = shapely.get_type_id(geom)
    if kind == 3:
        return [geom]
    if kind == 6:
        return list(shapely.get_parts(geom))
    if kind == 7:
        return [p for g in geom.geoms for p in _polys(g)]
    return []


def _clip(lines: list, region, shortest: float = 0.3) -> list:
    """Polylines (n, 2) cut to a region, as polylines, without the crumbs."""
    lines = [line for line in lines if len(line) >= 2]
    if not lines or region.is_empty:
        return []
    # one line at a time: a union of them would merge the walls two waves share (honeycomb)
    shapely.prepare(region)
    cut = shapely.intersection(np.array([shapely.linestrings(line) for line in lines], dtype=object), region)
    parts = shapely.get_parts(cut[~shapely.is_empty(cut)])
    parts = parts[shapely.get_type_id(parts) == 1]
    parts = parts[shapely.length(parts) > shortest]
    if not len(parts):
        return []
    coords, index = shapely.get_coordinates(parts, return_index=True)
    return np.split(coords, np.flatnonzero(np.diff(index)) + 1)


def _runs(points: np.ndarray, bounds: tuple, margin: float) -> list:
    """The stretches of a long polyline that come within ``margin`` of a box (a cheap first cut)."""
    x0, y0, x1, y1 = bounds
    inside = ((points[:, 0] >= x0 - margin) & (points[:, 0] <= x1 + margin)
              & (points[:, 1] >= y0 - margin) & (points[:, 1] <= y1 + margin))
    if not inside.any():
        return []
    # keep one point either side of each stretch so that a segment crossing the box edge is whole
    keep = inside.copy()
    keep[1:] |= inside[:-1]
    keep[:-1] |= inside[1:]
    edges = np.flatnonzero(np.diff(np.concatenate(([0], keep.astype(np.int8), [0]))))
    return [points[a:b] for a, b in zip(edges[::2], edges[1::2]) if b - a >= 2]


def _rotated(region, angle: float, origin=(0.0, 0.0)):
    return affinity.rotate(region, -angle, origin=origin) if angle else region


def _turn_back(lines: list, angle: float, origin=(0.0, 0.0)) -> list:
    if not angle:
        return lines
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turn = np.array(((c, s), (-s, c)))
    o = np.asarray(origin, dtype=float)
    return [(line - o) @ turn + o for line in lines]


# --- parallel lines -------------------------------------------------------------------------------

def _zigzag(segments: np.ndarray, rows: np.ndarray, reach: float) -> list:
    """Chain hatch segments (n, 2, 2), already ordered along their rows, into back-and-forth paths."""
    if len(segments) == 0:
        return []
    order = np.lexsort((segments[:, 0, 0], rows))
    segments, rows = segments[order], rows[order]
    flip = rows % 2 == 1
    segments[flip] = segments[flip][:, ::-1]
    n = len(segments)
    if reach <= 0 or n == 1:
        return list(segments)
    # each segment looks, in the next row, for the start nearest to its own end; a row may hold
    # several segments (a ring of walls, a region with a hole), so this is a search and not a zip
    start_x, end_x = segments[:, 0, 0], segments[:, 1, 0]
    low = min(start_x.min(), end_x.min())
    stride = 4.0 * (max(start_x.max(), end_x.max()) - low + 1.0)
    key = (rows - rows[0]) * stride + (start_x - low)
    by = np.argsort(key)
    at = np.searchsorted(key[by], (rows - rows[0] + 1) * stride + (end_x - low))
    follower, distance = np.full(n, -1), np.full(n, np.inf)
    for shift in (-1, 0):
        j = by[np.clip(at + shift, 0, n - 1)]
        d = np.hypot(segments[j, 0, 0] - end_x, segments[j, 0, 1] - segments[:, 1, 1])
        better = (rows[j] == rows + 1) & (d < distance)
        follower[better], distance[better] = j[better], d[better]
    follower[distance > reach] = -1
    claims = np.flatnonzero(follower >= 0)
    claims = claims[np.argsort(distance[claims], kind="stable")]         # two ends want one start: the nearer has it
    _, first = np.unique(follower[claims], return_index=True)
    winners = claims[first]
    head = np.arange(n)
    head[follower[winners]] = winners
    while True:                                                            # pointer jumping to the start of each chain
        jumped = head[head]
        if np.array_equal(jumped, head):
            break
        head = jumped
    chained = np.lexsort((rows, head))
    cut = np.flatnonzero(np.diff(head[chained]) != 0) + 1
    return [chunk.reshape(-1, 2) for chunk in np.split(segments[chained], cut)]


def hatch(region, spacing_mm: float, angle: float, connect: bool = True, offset: float = 0.0) -> list:
    """Parallel lines across a region at ``angle`` degrees, on a grid fixed to the bed and moved by
    ``offset`` across the lines, as paths. Connected, neighbouring lines are joined end to end the
    way solid infill is printed."""
    if region.is_empty or spacing_mm <= 0:
        return []
    turned = _rotated(region, angle)
    x0, y0, x1, y1 = turned.bounds
    offset = offset % spacing_mm
    index = np.arange(math.ceil((y0 - offset) / spacing_mm), math.floor((y1 - offset) / spacing_mm) + 1)
    if len(index) == 0:
        return []
    ys = index * spacing_mm + offset
    lines = shapely.linestrings(np.stack((np.column_stack((np.full_like(ys, x0 - 1.0), ys)),
                                          np.column_stack((np.full_like(ys, x1 + 1.0), ys))), axis=1))
    parts = shapely.get_parts(shapely.intersection(shapely.multilinestrings(lines), turned))
    parts = parts[shapely.get_type_id(parts) == 1]
    parts = parts[shapely.get_num_coordinates(parts) == 2]
    if len(parts) == 0:
        return []
    segments = shapely.get_coordinates(parts).reshape(-1, 2, 2)
    left = segments[:, 0, 0] > segments[:, 1, 0]
    segments[left] = segments[left][:, ::-1]
    rows = np.round((segments[:, 0, 1] - offset) / spacing_mm).astype(np.int64)
    return _turn_back(_zigzag(segments, rows, 2.5 * spacing_mm if connect else -1.0), angle)


# --- the patterns ---------------------------------------------------------------------------------

def concentric(region, step: float) -> list:
    """Rings parallel to the edge, ``step`` apart, the first half a step in."""
    out = []
    for i in range(MAX_RINGS):
        ring = region.buffer(-(i + 0.5) * step, quad_segs=4)
        parts = _polys(ring)
        if not parts:
            break
        coords, index = shapely.get_coordinates(shapely.get_rings(parts), return_index=True)
        out.extend(r for r in np.split(coords, np.flatnonzero(np.diff(index)) + 1) if len(r) >= 4)
    return out


def gyroid(region, period: float, z: float) -> list:
    """The cut of a gyroid surface at height z, clipped to a region: wavy lines that turn with z."""
    from contourpy import contour_generator
    if region.is_empty:
        return []
    x0, y0, x1, y1 = region.bounds
    step = period / 20.0
    xs = np.arange(math.floor(x0 / step) - 1, math.ceil(x1 / step) + 2) * step
    ys = np.arange(math.floor(y0 / step) - 1, math.ceil(y1 / step) + 2) * step
    if len(xs) * len(ys) > 4_000_000:
        return hatch(region, period / 3.0, 45.0, connect=False)
    k = 2 * math.pi / period
    gx, gy = np.meshgrid(xs * k, ys * k)
    values = np.sin(gx) * np.cos(gy) + np.sin(gy) * math.cos(z * k) + math.sin(z * k) * np.cos(gx)
    curves = [c for c in contour_generator(x=xs, y=ys, z=values).lines(0.0) if len(c) >= 2]
    return _clip(curves, region, 0.5)


def cubic(region, step: float, z: float, offset: float = 0.0) -> list:
    """The horizontal cut of three families of planes, ``step`` apart in the cut, whose normals lean
    54.7 degrees from upright at 120 degrees to each other (cubes standing on a corner)."""
    shift = z / math.sqrt(2.0) + offset
    return [p for angle in (0.0, 60.0, 120.0) for p in hatch(region, step, angle, connect=False, offset=shift)]


def _wave(points: np.ndarray, period: float, x0: float, x1: float) -> np.ndarray:
    """A periodic polyline (one period of points, starting at x = 0) repeated from x0 to x1."""
    first, last = math.floor(x0 / period) - 1, math.ceil(x1 / period) + 1
    k = np.arange(first, last)
    tiled = (points[None, :-1, :] + np.stack((k * period, np.zeros_like(k)), axis=1)[:, None, :]).reshape(-1, 2)
    return np.vstack((tiled, points[-1] + (last - 1) * np.array((period, 0.0))))


def _waves(region, one: np.ndarray, period: float, rise: float, phase: float, angle: float, origin) -> list:
    """Copies of a wave (one period, ``one``) ``rise`` apart, every second one moved by ``phase``,
    across a region, turned by ``angle`` about ``origin``."""
    if region.is_empty:
        return []
    turned = _rotated(region, angle, origin)
    x0, y0, x1, y1 = turned.bounds
    rows = np.arange(math.floor((y0 - origin[1]) / rise) - 2, math.ceil((y1 - origin[1]) / rise) + 2)
    lines = []
    for k in rows:
        line = _wave(one, period, x0 - origin[0] - (k % 2) * phase, x1 - origin[0] - (k % 2) * phase)
        lines.append(line + np.array((origin[0] + (k % 2) * phase, origin[1] + k * rise)))
    return _turn_back(_clip(lines, turned), angle, origin)


def honeycomb(region, side: float, layer: int) -> list:
    """Flat-topped hexagons of side ``side``: waves (flat, rise, flat, fall) whose flats meet the next
    wave's, turned 0, 60 or 120 degrees about a cell centre, which keeps the same cells."""
    h = side * math.sqrt(3) / 2
    one = np.array(((0.0, 0.0), (side, 0.0), (1.5 * side, h), (2.5 * side, h), (3 * side, 0.0)))
    return _waves(region, one, 3 * side, h, 1.5 * side, 60.0 * (layer % 3), (0.5 * side, h))


def honeycomb_3d(region, cell: float, z: float) -> list:
    """Waves whose flats grow from nothing to a full cell and back over each cell height, turning 90
    degrees from one cell height to the next: closed cells in three dimensions."""
    t = (z / cell) % 1.0
    ramp = 1.0 - abs(2.0 * t - 1.0)
    flat = cell * ramp
    one = np.array(((0.0, 0.0), (flat, 0.0), (cell, cell), (cell + flat, cell), (2 * cell, 0.0)))
    one = one[np.r_[True, np.any(np.diff(one, axis=0) != 0, axis=1)]]   # no zero-length step when flat = 0
    angle = 0.0 if int(math.floor(z / cell)) % 2 == 0 else 90.0
    return _waves(region, one, 2 * cell, cell, cell, angle, (0.0, 0.0))


def cross_hatch(region, step: float, z: float) -> list:
    """Lines ``step`` apart that bend into zigzags as z rises until neighbours touch (a diamond grid),
    then straighten again, turning 90 degrees every ``2 * step`` of height."""
    height = 2.0 * step
    t = (z / height) % 1.0
    amplitude = 0.5 * step * math.sin(math.pi * t)
    angle = 45.0 if int(math.floor(z / height)) % 2 == 0 else 135.0
    one = np.array(((0.0, 0.0), (0.5 * step, amplitude), (step, 0.0), (1.5 * step, -amplitude), (2 * step, 0.0)))
    if amplitude < 1e-6:
        return hatch(region, step, angle, connect=False)
    turned = _rotated(region, angle)
    x0, y0, x1, y1 = turned.bounds
    lines = []
    for k in range(math.floor(y0 / step) - 1, math.ceil(y1 / step) + 2):
        line = _wave(one, 2 * step, x0, x1)
        if k % 2:
            line = line * np.array((1.0, -1.0))          # neighbours bend the other way, so they meet
        lines.append(line + np.array((0.0, k * step)))
    return _turn_back(_clip(lines, turned), angle)


@lru_cache(maxsize=8)
def _hilbert(order: int) -> np.ndarray:
    """The cells (x, y) of the Hilbert curve of a 2^order square, in the order it visits them."""
    n = 1 << order
    d = np.arange(n * n, dtype=np.int64)
    x, y = np.zeros_like(d), np.zeros_like(d)
    t = d.copy()
    s = 1
    while s < n:
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        flip = (ry == 0) & (rx == 1)
        x = np.where(flip, s - 1 - x, x)
        y = np.where(flip, s - 1 - y, y)
        swap = ry == 0
        x, y = np.where(swap, y, x), np.where(swap, x, y)
        x += s * rx
        y += s * ry
        t //= 4
        s *= 2
    return np.column_stack((x, y))


def hilbert_curve(region, step: float) -> list:
    """The Hilbert curve on a square grid of ``step`` from the bed's corner, cut to the region."""
    if region.is_empty:
        return []
    x0, y0, x1, y1 = region.bounds
    reach = max(x1, y1, 1e-9) / step
    order = max(1, math.ceil(math.log2(max(reach, 2.0))))
    if order > 11:                                         # 4 million cells: a curve this fine is solid anyway
        return hatch(region, step, 45.0, connect=True)
    cells = (_hilbert(order) + 0.5) * step
    return _clip(_runs(cells, (x0, y0, x1, y1), step), region)


def _spiral_runs(region, points: np.ndarray, margin: float) -> list:
    return _clip(_runs(points, region.bounds, margin), region)


def archimedean_chords(region, step: float, centre) -> list:
    """An Archimedean spiral about ``centre`` whose turns are ``step`` apart, in chords of about
    CHORD_MM (r = step * theta / 2 pi, arc length ~ step * theta^2 / 4 pi)."""
    if region.is_empty:
        return []
    x0, y0, x1, y1 = region.bounds
    cx, cy = centre
    reach = max(math.hypot(x - cx, y - cy) for x in (x0, x1) for y in (y0, y1)) + step
    turns_length = math.pi * reach * reach / step               # the length of the spiral out to ``reach``
    count = int(turns_length / CHORD_MM) + 2
    if count > 3_000_000:
        return hatch(region, step, 45.0, connect=True)
    theta = np.sqrt(4 * math.pi * np.arange(count) * CHORD_MM / step)
    radius = step * theta / (2 * math.pi)
    points = np.column_stack((cx + radius * np.cos(theta), cy + radius * np.sin(theta)))
    points = points[radius <= reach]
    return _spiral_runs(region, points, step)


def octagram_spiral(region, step: float, centre) -> list:
    """A spiral of eight-pointed stars about ``centre``: 16 corners a turn, alternately on the
    spiral and STAR_INNER of it, growing by ``step`` a turn."""
    if region.is_empty:
        return []
    x0, y0, x1, y1 = region.bounds
    cx, cy = centre
    reach = max(math.hypot(x - cx, y - cy) for x in (x0, x1) for y in (y0, y1)) / STAR_INNER + step
    corners = int(16 * reach / step) + 2
    if corners > 3_000_000:
        return hatch(region, step, 45.0, connect=True)
    i = np.arange(corners)
    angle = i * math.pi / 8
    radius = step * i / 16 * np.where(i % 2 == 0, 1.0, STAR_INNER)
    points = np.column_stack((cx + radius * np.cos(angle), cy + radius * np.sin(angle)))
    return _spiral_runs(region, points, step)


def adaptive_cubic(region, step: float, z: float, dense) -> list:
    """Cubic at twice ``step`` everywhere, and the lines in between where it must be dense: near the
    walls (within two steps of the edge) and in ``dense`` (under top surfaces)."""
    coarse = cubic(region, 2 * step, z)
    near = region.difference(region.buffer(-2 * step, quad_segs=2))
    if dense is not None and not dense.is_empty:
        near = near.union(dense.intersection(region))
    if near.is_empty:
        return coarse
    return coarse + cubic(near, 2 * step, z, offset=step)


def paths(pattern: str, region, width: float, density: float, layer: int, z: float, centre=(0.0, 0.0),
          dense=None) -> list:
    """Sparse-infill paths of a pattern at a density (0 to 1) in a region.

    ``layer`` and ``z`` turn and move the patterns that change from layer to layer; ``centre`` is
    the centre of the spirals (the middle of the bed); ``dense`` is where adaptive cubic is full
    density (under top surfaces). Lightning is drawn by the caller in the area that holds a top."""
    if region.is_empty or density <= 0:
        return []
    density = min(density, 1.0)
    step = spacing(pattern, width, density)
    turn = 45.0 if layer % 2 == 0 else 135.0
    if pattern == "concentric":
        return concentric(region, step)
    if pattern == "rectilinear":
        return hatch(region, step, turn, connect=True, offset=0.5 * step * ((layer // 2) % 2))
    if pattern == "aligned_rectilinear":
        return hatch(region, step, turn, connect=True)
    if pattern in ("line", "lightning"):
        return hatch(region, step, turn, connect=False)
    if pattern == "cubic":
        return cubic(region, step, z)
    if pattern == "adaptive_cubic":
        return adaptive_cubic(region, step, z, dense)
    if pattern == "triangles":
        return [p for angle in (0.0, 60.0, 120.0) for p in hatch(region, step, angle, connect=False)]
    if pattern == "tri_hexagon":
        return [p for angle, offset in ((0.0, 0.0), (60.0, 0.0), (120.0, 0.5 * step))
                for p in hatch(region, step, angle, connect=False, offset=offset)]
    if pattern == "gyroid":
        return gyroid(region, step, z)
    if pattern == "honeycomb":
        return honeycomb(region, step, layer)
    if pattern == "honeycomb_3d":
        return honeycomb_3d(region, step, z)
    if pattern == "hilbert_curve":
        return hilbert_curve(region, step)
    if pattern == "archimedean_chords":
        return archimedean_chords(region, step, centre)
    if pattern == "octagram_spiral":
        return octagram_spiral(region, step, centre)
    if pattern == "cross_hatch":
        return cross_hatch(region, step, z)
    return [p for angle in (45.0, 135.0) for p in hatch(region, step, angle, connect=False)]   # grid


def lightning_areas(sparse: list, tops: list, step: float) -> list:
    """Per layer, the part of the sparse region that holds up a top surface: what the layer above
    has as solid infill or as lightning area, shrunk by ``step`` (one layer of 45-degree overhang),
    within this layer's sparse region. Lowest layer first."""
    n = len(sparse)
    out = [EMPTY] * n
    carried = EMPTY
    for k in range(n - 1, -1, -1):
        above = tops[k + 1] if k + 1 < n else EMPTY
        shrunk = carried.buffer(-step, quad_segs=2) if not carried.is_empty else EMPTY
        need = shrunk if above.is_empty else (above if shrunk.is_empty else shapely.union(above, shrunk))
        if sparse[k].is_empty or need.is_empty:
            carried = EMPTY
            continue
        area = need.intersection(sparse[k])
        out[k] = area if not area.is_empty and area.area > 1e-3 else EMPTY
        carried = out[k]
    return out
