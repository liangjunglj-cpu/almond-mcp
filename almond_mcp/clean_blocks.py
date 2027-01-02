"""Native, Make2D-clean block plans fitted from generated-library meshes.

Generated GLBs are triangle soup: texture seams split vertices, flat parts are
faceted and parts are loose shells. Make2D turns all of that into clutter. This
module fits one oriented box per disjoint part (numpy only, no Rhino), measures
how far the mesh sits from the boxes, names each part by its role, and groups
repeated parts so Rhino can build one nested block per repeat.

The plan is a reviewable JSON document. ``place_clean_block`` builds the block
in Rhino from it; assets whose deviation is too large are marked ineligible and
keep using the mesh path. See docs/research-2026-11-clean-blocks.md.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from almond_mcp import drafting

# 2: cylinders, boards from panel parts; 3: bars from flat frames, revolves; 4: pipes, gates
# per direction and per part on the primitives as placed, duplicates dropped, spacing samples;
# 5: members squared up and faces aligned (regularize) when the gates still pass
PLAN_VERSION = 5
# Gates an asset must pass for a box rebuild to stand in for its mesh. Each holds in both
# directions (mesh -> primitives, primitives -> mesh) separately, and for every part.
MAX_P95_MM = 10.0
MAX_DEVIATION_MM = 25.0
MIN_KEPT_AREA_SHARE = 0.97
MAX_PARTS = 80
# A slender part (long side > SLENDER x the middle one) whose box misses the gates
# is split along its length at its kink, up to MAX_SPLIT_DEPTH times (a bent
# chair leg becomes two straight boxes).
SLENDER = 3.0
MAX_SPLIT_DEPTH = 2
# Board (slab) extraction for panel parts such as a carcass: opposite flat faces
# this far apart (mm) along one of the part's box axes make one board.
MIN_BOARD_MM, MAX_BOARD_MM = 2.0, 60.0
# Plate decomposition for flat parts with openings (a bench end frame, a C-shaped
# handle): the outline in the part's plane is covered by at most MAX_PLATE_RECTS
# rectangles, each a bar of the part's thickness. "Flat" = thin side <= PLATE_FLAT x middle.
PLATE_FLAT = 0.3
MAX_PLATE_RECTS = 14
PLATE_PIXELS = 160
# Faces parallel to the plate must cover this multiple of the outline area (2 = both sides).
PLATE_FACE_SHARE = 1.2
PLATE_ANGLES = (0,) + tuple(a * s for a in (1.5, 3, 4.5, 6, 7.5, 9, 10.5, 12, 13.5, 15) for s in (1, -1))
# A bar narrower than this (mm, and than half the plate's thickness) is a sliver left by a
# curved outline or edge noise: it is never added (a curved outline then misses the gates
# rather than being drawn as a staircase of slivers).
MIN_BAR_MM = 8.0
# A pipe path may not bend tighter than this share of its tube radius (it would fold into itself).
MIN_PIPE_BEND = 0.5
# A part may be a cylinder when its two cross-section sides agree to this ratio.
ROUND_RATIO = 0.85
# A single primitive should also fit well for the part's own size: p95 within this share
# of its middle dimension (at least MIN_RELATIVE_MM). A small round leg that a box passes
# in absolute terms still gets the closer cylinder or a set of parts.
MAX_RELATIVE_P95 = 0.15
MIN_RELATIVE_MM = 2.0
# Primitives of one shape whose surfaces lie within this of each other both ways (the two
# shells of one glass pane) are drawn once.
DUPLICATE_MM = 6.0
# Regularization, as a draughtsperson would square up a block: a member within SNAP_DEG of
# the world axes, or of a larger member's frame, takes that frame; faces of members in one
# frame that lie within ALIGN_MM of each other become one plane (legs line up, a rail meets
# the seat). Kept only when the asset still passes every gate.
SNAP_DEG = 4.0
ALIGN_MM = 3.0
# Primitive surfaces are sampled about this far apart (mm), so a hole is not missed.
SAMPLE_SPACING_MM = 20.0
MAX_SAMPLES_PER_SIDE = 60
# Parts whose bounding diagonal is under this share of the asset's are fragments.
FRAGMENT_FRACTION = 0.02
# Parts of one role whose sorted box sizes agree within this become one nested block.
REPEAT_TOLERANCE_MM = 8.0
ROLES = ("TOP", "SEAT", "SHELF", "PLATE", "PANEL", "LEG", "REAR_LEG", "BACK_POST",
         "BACK_SLAT", "RAIL", "POST", "BODY")
# Categories whose parts get furniture names; the rest get geometric ones.
FURNITURE_CATEGORIES = {"table", "desk", "seating", "bed", "storage"}
_GEOMETRIC = {"TOP": "PLATE", "SEAT": "PLATE", "SHELF": "PLATE", "LEG": "POST",
              "REAR_LEG": "POST", "BACK_POST": "POST", "BACK_SLAT": "RAIL"}
# Layer colour and Make2D lineweight (mm) per role: plates read as the main outline.
ROLE_STYLE = {"TOP": ((200, 40, 40), 0.35), "SEAT": ((200, 40, 40), 0.35),
              "PLATE": ((200, 40, 40), 0.35), "SHELF": ((190, 90, 40), 0.25),
              "PANEL": ((120, 60, 160), 0.25), "LEG": ((30, 90, 200), 0.18),
              "REAR_LEG": ((30, 90, 200), 0.18), "POST": ((30, 90, 200), 0.18),
              "BACK_POST": ((30, 90, 200), 0.18), "BACK_SLAT": ((160, 90, 0), 0.18),
              "RAIL": ((20, 140, 60), 0.18), "BODY": ((90, 90, 90), 0.25)}
PART_LAYER_ROOT = "ALMOND-PARTS"


def weld(triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Shared vertices and faces from a (n, 3, 3) triangle array.

    Only exactly coincident positions merge: UV-seam duplicates are exact copies,
    while a tolerance would also fuse separate parts that merely touch.
    """
    points = np.asarray(triangles, dtype=float).reshape(-1, 3)
    _, first, inverse = np.unique(points, axis=0, return_index=True, return_inverse=True)
    faces = np.asarray(inverse).reshape(-1, 3)
    faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])]
    return points[first], faces


def components(faces: np.ndarray) -> np.ndarray:
    """Part label per face: faces join when they share an edge.

    Parts that only touch at a corner vertex stay separate, as in Rhino's
    SplitDisjointPieces.
    """
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    owner = np.tile(np.arange(len(faces)), 3)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges, owner = edges[order], owner[order]
    same = np.all(edges[1:] == edges[:-1], axis=1)
    a, b = owner[:-1][same], owner[1:][same]
    labels = np.arange(len(faces))
    while True:
        before = labels.copy()
        low = np.minimum(labels[a], labels[b])
        np.minimum.at(labels, a, low)
        np.minimum.at(labels, b, low)
        labels = labels[labels]
        if np.array_equal(labels, before):
            return labels


def _directions(count: int = 200) -> np.ndarray:
    """Evenly spread unit vectors (Fibonacci sphere)."""
    i = np.arange(count) + 0.5
    z = 1 - 2 * i / count
    r = np.sqrt(1 - z * z)
    theta = math.pi * (1 + 5 ** 0.5) * i
    return np.column_stack([r * np.cos(theta), r * np.sin(theta), z])


def extreme_points(points: np.ndarray) -> np.ndarray:
    """Points that are extreme along fixed directions: hull candidates for box search."""
    if len(points) <= 400:
        return points
    return points[np.unique(np.argmax(points @ _directions().T, axis=0))]


def _rotation(yaw: float, tilt_x: float, tilt_y: float) -> np.ndarray:
    """Columns are the frame axes: yaw about Z, then tilt about the new X, then the new Y."""
    a, b, c = (math.radians(v) for v in (yaw, tilt_x, tilt_y))
    rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    ry = np.array([[math.cos(c), 0, math.sin(c)], [0, 1, 0], [-math.sin(c), 0, math.cos(c)]])
    return rz @ rx @ ry


def _best(points: np.ndarray, angles: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    """Smallest-volume frame; among near-ties (0.5%) prefer the least rotated."""
    rotations = np.stack([_rotation(*a) for a in angles])
    volumes = np.empty(len(angles))
    for start in range(0, len(angles), 256):
        local = np.einsum("nj,rjk->rnk", points, rotations[start:start + 256])
        volumes[start:start + 256] = np.prod(local.max(axis=1) - local.min(axis=1), axis=1)
    cost = [min(abs(y), abs(90 - y)) + abs(x) + abs(t) for y, x, t in angles]
    near = np.flatnonzero(volumes <= volumes.min() * 1.005)
    return angles[min(near, key=lambda i: (cost[i], i))]


def fit_box(points: np.ndarray) -> dict:
    """Minimum-volume oriented box: coarse yaw/tilt search, then a 1-degree refine.

    Returns centre, right-handed axes (longest first) and size, in the input units.
    """
    points = np.asarray(points, dtype=float)
    sample = extreme_points(points)
    coarse = [(y, x, t) for y in range(0, 90, 4) for x in range(-24, 25, 4) for t in range(-24, 25, 4)]
    y0, x0, t0 = _best(sample, coarse)
    fine = [(y0 + dy, x0 + dx, t0 + dt) for dy in range(-3, 4) for dx in range(-3, 4) for dt in range(-3, 4)]
    rotation = _rotation(*_best(sample, fine))
    local = points @ rotation
    low, high = local.min(axis=0), local.max(axis=0)
    centre = rotation @ ((low + high) / 2)
    size = high - low
    order = np.argsort(-size, kind="stable")
    axes = [rotation[:, i] for i in order]
    for i in (0, 1):  # deterministic signs: dominant component positive
        if axes[i][np.argmax(np.abs(axes[i]))] < 0:
            axes[i] = -axes[i]
    axes[2] = np.cross(axes[0], axes[1])
    return {"center": centre, "axes": np.array(axes), "size": size[order]}


def box_distance(points: np.ndarray, box: dict) -> np.ndarray:
    """Unsigned distance from each point to the box surface."""
    local = (np.asarray(points, dtype=float) - box["center"]) @ box["axes"].T
    q = np.abs(local) - box["size"] / 2
    outside = np.linalg.norm(np.maximum(q, 0), axis=1)
    return np.where(q.max(axis=1) > 0, outside, -q.max(axis=1))


def point_triangle_distance(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Exact distance from each point to the nearest of the triangles (n,) -- Ericson's regions."""
    points = np.asarray(points, dtype=float)
    a, b, c = (np.asarray(triangles, dtype=float)[None, :, i] for i in range(3))
    best = np.full(len(points), np.inf)
    step = max(1, 400_000 // max(len(triangles), 1))
    for start in range(0, len(points), step):
        p = points[start:start + step, None, :]
        ab, ac, ap = b - a, c - a, p - a
        d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
        bp = p - b
        d3, d4 = (ab * bp).sum(-1), (ac * bp).sum(-1)
        cp = p - c
        d5, d6 = (ab * cp).sum(-1), (ac * cp).sum(-1)
        vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
        with np.errstate(divide="ignore", invalid="ignore"):  # degenerate triangles -> NaN, skipped by nanmin
            v_ab = d1 / (d1 - d3)
            w_ac = d2 / (d2 - d6)
            w_bc = (d4 - d3) / ((d4 - d3) + (d5 - d6))
            denom = 1.0 / (va + vb + vc)
            inside = a + ab * (vb * denom)[..., None] + ac * (vc * denom)[..., None]
        conditions = [
            (d1 <= 0) & (d2 <= 0),
            (d3 >= 0) & (d4 <= d3),
            (vc <= 0) & (d1 >= 0) & (d3 <= 0),
            (d6 >= 0) & (d5 <= d6),
            (vb <= 0) & (d2 >= 0) & (d6 <= 0),
            (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0),
        ]
        closest = inside
        with np.errstate(invalid="ignore"):
            choices = [a, b, a + ab * v_ab[..., None], c, a + ac * w_ac[..., None], b + (c - b) * w_bc[..., None]]
            for condition, choice in reversed(list(zip(conditions, choices))):
                closest = np.where(condition[..., None], np.broadcast_to(choice, closest.shape), closest)
            distance = np.linalg.norm(p - closest, axis=-1)
        distance = np.where(np.isnan(distance), np.inf, distance)
        best[start:start + step] = distance.min(axis=1)
    return best


def _sample_count(length: float, minimum: int = 3) -> int:
    return int(np.clip(math.ceil(float(length) / SAMPLE_SPACING_MM), minimum, MAX_SAMPLES_PER_SIDE))


def box_surface_samples(box: dict) -> np.ndarray:
    """Grid points on all six faces of the box, about SAMPLE_SPACING_MM apart."""
    counts = [_sample_count(v) for v in box["size"]]
    samples = []
    for axis in range(3):
        i, j = [k for k in range(3) if k != axis]
        u, v = (g.ravel() for g in np.meshgrid((np.arange(counts[i]) + 0.5) / counts[i] - 0.5,
                                               (np.arange(counts[j]) + 0.5) / counts[j] - 0.5))
        for side in (-0.5, 0.5):
            local = np.zeros((len(u), 3))
            local[:, axis], local[:, i], local[:, j] = side, u, v
            samples.append(local)
    return box["center"] + (np.concatenate(samples) * box["size"]) @ box["axes"]


def fit_cylinder(points: np.ndarray, box: dict) -> dict | None:
    """A cylinder along whichever box axis has a square cross-section, or None.

    Radius is the median radial distance of the side points (caps excluded), so a
    wavy generated surface is split evenly inside and outside.
    """
    best = None
    local = (np.asarray(points, dtype=float) - box["center"]) @ box["axes"].T
    for k in range(3):
        i, j = [n for n in range(3) if n != k]
        if min(box["size"][i], box["size"][j]) < ROUND_RATIO * max(box["size"][i], box["size"][j]):
            continue
        height = float(box["size"][k])
        radial = np.hypot(local[:, i], local[:, j])
        side = np.abs(local[:, k]) < 0.45 * height
        radius = float(np.median(radial[side] if side.sum() >= 12 else radial))
        axes = np.array([box["axes"][k], box["axes"][i], np.cross(box["axes"][k], box["axes"][i])])
        cylinder = {"shape": "cylinder", "center": box["center"], "axes": axes,
                    "size": np.array([height, 2 * radius, 2 * radius])}
        error = float(np.percentile(primitive_distance(points, cylinder), 95))
        if best is None or error < best[0]:
            best = (error, cylinder)
    return best[1] if best else None


def canonical_box(center: np.ndarray, axes: np.ndarray, size: np.ndarray) -> dict:
    """Box with axes ordered longest first, right-handed, deterministic signs (as fit_box)."""
    order = np.argsort(-np.asarray(size), kind="stable")
    ordered = [np.asarray(axes[i], dtype=float) for i in order]
    for i in (0, 1):
        if ordered[i][np.argmax(np.abs(ordered[i]))] < 0:
            ordered[i] = -ordered[i]
    ordered[2] = np.cross(ordered[0], ordered[1])
    return {"center": np.asarray(center, dtype=float), "axes": np.array(ordered), "size": np.asarray(size, dtype=float)[order]}


def _planes(offsets: np.ndarray, areas: np.ndarray, faces: np.ndarray, gap: float = 2.0) -> list[tuple[float, float, np.ndarray]]:
    """Group face offsets along one axis into planes: (offset, area, face indices)."""
    if len(offsets) == 0:
        return []
    order = np.argsort(offsets)
    breaks = np.flatnonzero(np.diff(offsets[order]) > gap) + 1
    planes = []
    for idx in np.split(order, breaks):
        area = float(areas[idx].sum())
        planes.append((float(np.average(offsets[idx], weights=areas[idx] + 1e-12)), area, faces[idx]))
    return planes


def extract_boards(triangles: np.ndarray, box: dict) -> list[dict]:
    """Boards of a panel part: opposite flat faces MIN..MAX_BOARD_MM apart along a box axis.

    Each board spans the overlap of its two faces; boards may meet or overlap at joints.
    """
    local = (np.asarray(triangles, dtype=float) - box["center"]) @ box["axes"].T
    normal = np.cross(local[:, 1] - local[:, 0], local[:, 2] - local[:, 0])
    area = np.linalg.norm(normal, axis=1) / 2
    normal = normal / (2 * area[:, None] + 1e-12)
    centroid = local.mean(axis=1)
    total = float(area.sum())
    boards = []
    for k in range(3):
        others = [i for i in range(3) if i != k]
        faces = np.arange(len(local))
        plus = _planes(centroid[normal[:, k] > 0.9, k], area[normal[:, k] > 0.9], faces[normal[:, k] > 0.9])
        minus = _planes(centroid[normal[:, k] < -0.9, k], area[normal[:, k] < -0.9], faces[normal[:, k] < -0.9])
        plus = [pl for pl in plus if pl[1] > 0.005 * total]
        minus = [pl for pl in minus if pl[1] > 0.005 * total]
        for low_offset, _, low_faces in minus:
            above = [pl for pl in plus if MIN_BOARD_MM <= pl[0] - low_offset <= MAX_BOARD_MM]
            if not above:
                continue
            high_offset, _, high_faces = min(above, key=lambda pl: pl[0])
            lo = local[low_faces].reshape(-1, 3)[:, others]
            hi = local[high_faces].reshape(-1, 3)[:, others]
            start = np.maximum(lo.min(axis=0), hi.min(axis=0))
            end = np.minimum(lo.max(axis=0), hi.max(axis=0))
            if np.any(end - start <= 0):
                continue
            centre, size = np.zeros(3), np.zeros(3)
            centre[k], size[k] = (low_offset + high_offset) / 2, high_offset - low_offset
            centre[others], size[others] = (start + end) / 2, end - start
            boards.append(canonical_box(box["center"] + centre @ box["axes"], box["axes"], size))
    return boards


def _largest_rectangle(mask: np.ndarray) -> tuple[int, int, int, int, int]:
    """Largest all-True axis-aligned rectangle: (area, row0, row1, col0, col1), inclusive."""
    best = (0, 0, -1, 0, -1)
    heights = np.zeros(mask.shape[1], dtype=int)
    for row in range(mask.shape[0]):
        heights = np.where(mask[row], heights + 1, 0)
        stack: list[int] = []
        for col in range(mask.shape[1] + 1):
            h = heights[col] if col < mask.shape[1] else 0
            while stack and heights[stack[-1]] >= h:
                top = stack.pop()
                height = heights[top]
                left = stack[-1] + 1 if stack else 0
                area = int(height) * (col - left)
                if area > best[0]:
                    best = (area, row - int(height) + 1, row, left, col - 1)
            stack.append(col)
    return best


def plate_rectangles(triangles: np.ndarray, box: dict) -> list[dict]:
    """Bars covering a flat part's outline in its own plane (largest bar first).

    The outline is the union of the part's triangles projected onto the plane of
    the box's two long axes. Each step rasterises what is still uncovered in
    frames rotated by PLATE_ANGLES and takes the largest rectangle found, so an
    angled leg becomes one oriented bar rather than a staircase. Bars take the
    part's full thickness. Each bar is then extended along its length through the
    whole outline, so a leg runs on through a crossing instead of stopping at it.
    Stops when only pixel-thin edge noise is uncovered; returns [] when that
    takes more than MAX_PLATE_RECTS bars, or when the part lacks flat faces in
    the plane (a round tube).
    """
    from PIL import Image, ImageDraw

    size = box["size"]
    if size[2] > PLATE_FLAT * size[1]:
        return []
    local = (np.asarray(triangles, dtype=float) - box["center"]) @ box["axes"].T
    flat = local[:, :, :2]
    step = max(size[0], size[1]) / PLATE_PIXELS
    extent = float(np.hypot(size[0], size[1])) / 2 + step  # rotated frames need room

    def rotation(angle: float) -> np.ndarray:
        a = math.radians(angle)
        return np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])

    bars: list[np.ndarray] = []  # covered rectangles as 4 corners in the plane

    def raster(angle: float, carve: bool = True) -> np.ndarray:
        r = rotation(angle)
        n = int(math.ceil(2 * extent / step)) + 1
        image = Image.new("1", (n, n), 0)
        draw = ImageDraw.Draw(image)
        for tri in (flat @ r + extent) / step:
            draw.polygon([tuple(v) for v in tri], fill=1)
        for corners in (bars if carve else []):
            draw.polygon([tuple(v) for v in (corners @ r + extent) / step], fill=0)
        return np.asarray(image, dtype=bool)

    def extend(outline: np.ndarray, r0: int, r1: int, c0: int, c1: int) -> tuple[int, int, int, int]:
        """Grow a bar along its length through the whole outline, joints included."""
        if r1 - r0 >= c1 - c0:  # runs along rows
            while r0 > 0 and outline[r0 - 1, c0:c1 + 1].all():
                r0 -= 1
            while r1 + 1 < outline.shape[0] and outline[r1 + 1, c0:c1 + 1].all():
                r1 += 1
        else:
            while c0 > 0 and outline[r0:r1 + 1, c0 - 1].all():
                c0 -= 1
            while c1 + 1 < outline.shape[1] and outline[r0:r1 + 1, c1 + 1].all():
                c1 += 1
        return r0, r1, c0, c1

    total = int(raster(0.0).sum())
    if total == 0:
        return []
    # only genuinely flat members (square bars, boards): their faces parallel to the
    # plane cover the outline on both sides. A round tube has almost none and would
    # come out as square bars with stepped bends.
    normal = np.cross(local[:, 1] - local[:, 0], local[:, 2] - local[:, 0])
    area = np.linalg.norm(normal, axis=1) / 2
    parallel = area[np.abs(normal[:, 2]) > 0.9 * 2 * area].sum()
    if parallel < PLATE_FACE_SHARE * total * step * step:
        return []
    while True:
        left = raster(0.0)
        # stop once only pixel-thin edge noise is left: nothing survives a 1-pixel erosion
        core = left[1:-1, 1:-1] & left[:-2, 1:-1] & left[2:, 1:-1] & left[1:-1, :-2] & left[1:-1, 2:]
        if core.sum() <= 0.002 * total:
            break
        if len(bars) == MAX_PLATE_RECTS:
            return []
        best = None
        for angle in PLATE_ANGLES:
            area, r0, r1, c0, c1 = _largest_rectangle(raster(angle))
            if area and (best is None or area > best[0] * 1.02):
                best = (area, angle, r0, r1, c0, c1)
        if best is None:
            break
        # refine the angle so an angled bar is matched closely (no edge slivers left)
        coarse = best[1]
        for fine in (0.25, -0.25, 0.5, -0.5, 0.75, -0.75, 1.0, -1.0, 1.25, -1.25):
            area, r0, r1, c0, c1 = _largest_rectangle(raster(coarse + fine))
            if area > best[0]:
                best = (area, coarse + fine, r0, r1, c0, c1)
        _, angle, r0, r1, c0, c1 = best
        if min(r1 - r0 + 1, c1 - c0 + 1) * step < min(MIN_BAR_MM, 0.5 * size[2]):
            # only slivers are left: never draw one. The gates then judge whether the
            # bars so far cover the outline (a frame) or not (a curved outline)
            break
        r0, r1, c0, c1 = extend(raster(angle, carve=False), r0, r1, c0, c1)
        x0, x1 = c0 * step - extent, (c1 + 1) * step - extent
        y0, y1 = r0 * step - extent, (r1 + 1) * step - extent
        rotated = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
        bars.append(rotated @ rotation(angle).T)  # back to the plane frame
    boxes = []
    for corners in bars:
        centre2 = corners.mean(axis=0)
        u, v = corners[1] - corners[0], corners[3] - corners[0]
        axes = np.array([np.append(u / np.linalg.norm(u), 0.0), np.append(v / np.linalg.norm(v), 0.0), [0.0, 0.0, 1.0]])
        world_axes = axes @ box["axes"]
        centre = box["center"] + np.append(centre2, 0.0) @ box["axes"]
        boxes.append(canonical_box(centre, world_axes, np.array([np.linalg.norm(u), np.linalg.norm(v), size[2]])))
    return boxes


def _try_set(points: np.ndarray, triangles: np.ndarray, context: np.ndarray,
             primitives: list[dict], minimum: int = 2) -> list[tuple[dict, np.ndarray, np.ndarray]] | None:
    """Accept a set of primitives for one part only if the set passes the gates.

    Then prune redundant ones, smallest first: a primitive goes only if every bit
    of surface it covers is still within 2 mm of another (slivers left over from
    rasterising), never just because the gates would tolerate the hole it leaves.
    """
    if len(primitives) < minimum:
        return None
    samples = surface_samples(triangles)
    to_each = [primitive_distance(samples, b) for b in primitives]
    back = [surface_to_mesh(primitive_samples(b), context) for b in primitives]

    def passes(keep: list[int]) -> bool:
        to_set = np.min(np.stack([to_each[i] for i in keep]), axis=0)
        return _passes(to_set, np.concatenate([back[i] for i in keep]))

    keep = list(range(len(primitives)))
    if not passes(keep):
        return None
    for i in sorted(keep, key=lambda i: float(np.prod(primitives[i]["size"]))):
        others = [k for k in keep if k != i]
        if len(others) < max(minimum, 1):
            break
        mine = to_each[i] <= 1.0
        elsewhere = np.min(np.stack([to_each[k][mine] for k in others]), axis=0) if mine.any() else np.zeros(0)
        if (elsewhere <= 2.0).all() and passes(others):
            keep.remove(i)
    primitives = [primitives[i] for i in keep]
    nearest = np.argmin(np.stack([primitive_distance(points, b) for b in primitives]), axis=0)
    return [(b, points[nearest == i], context) for i, b in enumerate(primitives)]


def _simplify(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Douglas-Peucker on a 2D polyline (keeps both ends)."""
    if len(points) < 3:
        return points
    start, end = points[0], points[-1]
    d = end - start
    n = np.linalg.norm(d)
    rel = points - start
    dist = np.abs(rel[:, 0] * d[1] - rel[:, 1] * d[0]) / n if n > 1e-9 else np.linalg.norm(rel, axis=1)
    i = int(np.argmax(dist))
    if dist[i] <= tolerance:
        return np.array([start, end])
    return np.vstack([_simplify(points[:i + 1], tolerance)[:-1], _simplify(points[i:], tolerance)])


def _segment_distance_2d(q: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Distance from 2D points to a 2D polyline."""
    a, b = poly[:-1], poly[1:]
    ab = b - a
    t = np.clip(((q[:, None, :] - a) * ab).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-12), 0, 1)
    closest = a + t[..., None] * ab
    return np.linalg.norm(q[:, None, :] - closest, axis=-1).min(axis=1)


def fit_revolve(points: np.ndarray, box: dict, triangles: np.ndarray | None = None) -> dict | None:
    """A surface of revolution about a box axis with a square cross-section, or None.

    The profile is the outer radius in slices along the axis (half-plane coordinates
    [axial, radius], axial measured from the box centre), closed to the axis at an end
    only where the mesh has material near the axis there, simplified to 1 mm. With
    ``triangles`` that test uses the whole surface (edge midpoints, centroids), so a cap
    triangulated from its rim alone, with no vertex near the axis, still closes.
    """
    best = None
    local = (np.asarray(points, dtype=float) - box["center"]) @ box["axes"].T
    surface = local if triangles is None else (surface_samples(triangles) - box["center"]) @ box["axes"].T
    for k in range(3):
        i, j = [n for n in range(3) if n != k]
        if min(box["size"][i], box["size"][j]) < ROUND_RATIO * max(box["size"][i], box["size"][j]):
            continue
        axial, radial = local[:, k], np.hypot(local[:, i], local[:, j])
        length = float(box["size"][k])
        bins = max(8, min(120, int(length / 2)))
        edges = np.linspace(axial.min(), axial.max(), bins + 1)
        index = np.clip(np.searchsorted(edges, axial, side="right") - 1, 0, bins - 1)
        outer = np.full(bins, np.nan)
        inner = np.full(bins, np.nan)
        np.fmax.at(outer, index, radial)
        np.fmin.at(inner, index, radial)
        filled = ~np.isnan(outer)
        if filled.sum() < 2:
            continue
        centres = (edges[:-1] + edges[1:]) / 2
        measured_walls = filled & (inner >= 0.3 * outer)
        wall_spread = (outer - inner)[measured_walls]
        outer = np.interp(centres, centres[filled], outer[filled])
        inner = np.interp(centres, centres[filled], inner[filled])
        width = (edges[-1] - edges[0]) / bins
        # solid (outer radius, capped where the mesh reaches the axis) or hollow (ring, tube,
        # open shade: outer radius up, inner radius back down). Slices across a nearly flat
        # dome also span many radii, so both are built and the closer one is kept.
        solid = [[edges[0], outer[0]]] + [[c, r] for c, r in zip(centres, outer)] + [[edges[-1], outer[-1]]]
        s_axial, s_radial = surface[:, k], np.hypot(surface[:, i], surface[:, j])
        if (s_radial[s_axial <= edges[0] + width] < 0.3 * outer[0]).any():
            solid.insert(0, [edges[0], 0.0])
        if (s_radial[s_axial >= edges[-1] - width] < 0.3 * outer[-1]).any():
            solid.append([edges[-1], 0.0])
        candidates = [(False, _simplify(np.array(solid), 1.0))]
        # two separate walls in most measured slices (not a cap, nor a nearly flat dome
        # spanning radii; empty slices are interpolated and so do not count)
        if measured_walls.sum() >= 0.5 * filled.sum() and len(wall_spread) and np.median(wall_spread) > 3.0:
            loop = ([[edges[0], outer[0]]] + [[c, r] for c, r in zip(centres, outer)] + [[edges[-1], outer[-1]]]
                    + [[edges[-1], inner[-1]]] + [[c, r] for c, r in zip(centres[::-1], inner[::-1])]
                    + [[edges[0], inner[0]]])
            ring = _simplify(np.array(loop), 1.0)
            candidates.append((True, np.vstack([ring, ring[:1]])))
        half_plane = np.column_stack([axial, radial])
        hollow, profile = min(candidates, key=lambda c: float(np.percentile(_segment_distance_2d(half_plane, c[1]), 95)))
        axes = np.array([box["axes"][k], box["axes"][i], np.cross(box["axes"][k], box["axes"][i])])
        radius = float(profile[:, 1].max())
        revolve = {"shape": "revolve", "center": box["center"], "axes": axes, "hollow": hollow,
                   "size": np.array([length, 2 * radius, 2 * radius]), "profile": profile}
        error = float(np.percentile(primitive_distance(points, revolve), 95))
        if best is None or error < best[0]:
            best = (error, revolve)
    return best[1] if best else None


def _close(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    """Morphological closing (dilate then erode, 8-connected): fills pinholes in an outline."""
    def grow(m, on):
        out = m.copy()
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                shifted = np.roll(np.roll(m, dr, 0), dc, 1)
                out = (out | shifted) if on else (out & shifted)
        return out
    padded = np.pad(mask, radius + 1)
    return grow(grow(padded, True), False)[radius + 1:-radius - 1, radius + 1:-radius - 1]


def _thin(mask: np.ndarray) -> np.ndarray:
    """Zhang-Suen thinning: a one-pixel skeleton of a binary image."""
    img = np.pad(mask.astype(bool), 1)
    while True:
        changed = False
        for step in (0, 1):
            p2, p3, p4 = np.roll(img, 1, 0), np.roll(np.roll(img, 1, 0), -1, 1), np.roll(img, -1, 1)
            p5, p6 = np.roll(np.roll(img, -1, 0), -1, 1), np.roll(img, -1, 0)
            p7, p8, p9 = np.roll(np.roll(img, -1, 0), 1, 1), np.roll(img, 1, 1), np.roll(np.roll(img, 1, 0), 1, 1)
            ring = [p2, p3, p4, p5, p6, p7, p8, p9, p2]
            count = sum(r.astype(int) for r in ring[:8])
            transitions = sum((~a & b).astype(int) for a, b in zip(ring[:8], ring[1:]))
            if step == 0:
                cond = ~(p2 & p4 & p6) & ~(p4 & p6 & p8)
            else:
                cond = ~(p2 & p4 & p8) & ~(p2 & p6 & p8)
            remove = img & (count >= 2) & (count <= 6) & (transitions == 1) & cond
            if remove.any():
                img = img & ~remove
                changed = True
        if not changed:
            return img[1:-1, 1:-1]


def _trace(skeleton: np.ndarray) -> list[list[tuple[int, int]]]:
    """Chains of skeleton pixels from end points (crossing number 1) through to the end.

    Ends and junctions are found by the crossing number (0->1 transitions around a
    pixel), so diagonal staircase steps, which have three neighbours, are not mistaken
    for junctions. Walks prefer 4-connected neighbours and never revisit a pixel; a
    junction ends one chain and the rest of the skeleton is walked from what is left.
    """
    pixels = set(zip(*np.nonzero(skeleton)))
    ring = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]

    def crossings(p):
        on = [(p[0] + dr, p[1] + dc) in pixels for dr, dc in ring]
        return sum(1 for a, b in zip(on, on[1:] + on[:1]) if not a and b)

    def neighbours(p, free):
        near = [(p[0] + dr, p[1] + dc) for dr, dc in ((-1, 0), (0, 1), (1, 0), (0, -1)) if (p[0] + dr, p[1] + dc) in free]
        return near or [(p[0] + dr, p[1] + dc) for dr, dc in ((-1, 1), (1, 1), (1, -1), (-1, -1))
                        if (p[0] + dr, p[1] + dc) in free]

    free, chains = set(pixels), []
    ends = sorted(p for p in pixels if crossings(p) == 1)
    while free:
        start = next((e for e in ends if e in free), None) or min(free)
        chain, cur = [start], start
        free.discard(start)
        while True:
            options = neighbours(cur, free)
            if not options:
                break
            cur = options[0]
            free.discard(cur)
            chain.append(cur)
            if crossings(cur) >= 3:   # junction: end this chain here, keep the pixel for others
                free.add(cur)
                break
        if len(chain) > 1:
            chains.append(chain)
        elif start not in free:
            continue
    return chains


def _walk(skeleton: np.ndarray, reach: float) -> np.ndarray | None:
    """The skeleton as one path: from the end farthest from its centre, step to the nearest
    unvisited pixel (jumping up to ``reach`` pixels across a messy bend). None unless the
    walk covers 85% of the skeleton, i.e. unless it really is one continuous tube."""
    pixels = np.argwhere(skeleton).astype(float)
    if len(pixels) < 2:
        return None
    start = int(np.argmax(np.linalg.norm(pixels - pixels.mean(axis=0), axis=1)))
    free = np.ones(len(pixels), dtype=bool)
    order, cur = [start], start
    free[start] = False
    while free.any():
        d = np.abs(pixels - pixels[cur]).max(axis=1)
        d[~free] = np.inf
        nxt = int(np.argmin(d))
        if d[nxt] > reach:
            break
        free[nxt] = False
        order.append(nxt)
        cur = nxt
    return pixels[order] if len(order) >= 0.85 * len(pixels) else None


def _prune_spurs(xy: np.ndarray, short: float) -> np.ndarray:
    """Drop the tip of every out-and-back spur: a vertex where the path reverses (over 150
    degrees) next to a segment shorter than ``short`` (a skeleton stub, not a bend)."""
    xy = np.asarray(xy, dtype=float)
    while len(xy) > 2:
        d = np.diff(xy, axis=0)
        n = np.linalg.norm(d, axis=1)
        cos = (d[:-1] * d[1:]).sum(1) / np.maximum(n[:-1] * n[1:], 1e-12)
        spur = np.flatnonzero((cos < math.cos(math.radians(150))) & (np.minimum(n[:-1], n[1:]) < short))
        if not len(spur):
            break
        xy = np.delete(xy, spur[0] + 1, axis=0)
    return xy


def fit_pipes(triangles: np.ndarray, box: dict) -> list[dict]:
    """Round tubes lying in one plane (a bike rack, a lamp arm) as pipes along their centrelines.

    The outline in the part's plane is thinned to a skeleton and traced into branches;
    the tube diameter is the part's thickness out of that plane. Branches shorter than
    the diameter (skeleton spurs) are dropped.
    """
    from PIL import Image, ImageDraw

    size = box["size"]
    if size[2] > PLATE_FLAT * size[1]:
        return []
    local = (np.asarray(triangles, dtype=float) - box["center"]) @ box["axes"].T
    step = max(size[0], size[1]) / (2 * PLATE_PIXELS)
    width, height = int(math.ceil(size[0] / step)) + 3, int(math.ceil(size[1] / step)) + 3
    image = Image.new("1", (width, height), 0)
    draw = ImageDraw.Draw(image)
    for tri in (local[:, :, :2] + size[:2] / 2) / step + 1:
        draw.polygon([tuple(v) for v in tri], fill=1)
    radius = float(size[2]) / 2
    skeleton = _thin(_close(np.asarray(image, dtype=bool)))
    walk = _walk(skeleton, max(3.0, 4 * radius / step))
    if walk is not None:  # one continuous tube (a U, an arc): one pipe, no joints to draw
        chains = [walk]
    else:
        chains = [np.array(c, dtype=float) for c in _trace(skeleton)]
    # drop skeleton spurs, then rejoin chains a dropped spur had split: two ends within two
    # tube diameters of each other (a messy bend leaves a gap about that wide) and no
    # third chain meeting there
    reach = max(3.0, 4 * radius / step)
    chains = [c for c in chains if len(c) > 1 and np.linalg.norm(np.diff(c, axis=0), axis=1).sum() * step >= 2 * radius]
    merged = True
    while merged:
        merged = False
        for i in range(len(chains)):
            for j in range(i + 1, len(chains)):
                a, b = chains[i], chains[j]
                for ea, eb in ((-1, 0), (-1, -1), (0, 0), (0, -1)):
                    if np.abs(a[ea] - b[eb]).max() > reach:
                        continue
                    shared = sum(1 for k, c in enumerate(chains) if k not in (i, j)
                                 and min(np.abs(c[0] - a[ea]).max(), np.abs(c[-1] - a[ea]).max()) <= reach)
                    if shared:
                        continue
                    first = a if ea == -1 else a[::-1]
                    second = b if eb == 0 else b[::-1]
                    chains[i] = np.vstack([first, second])
                    del chains[j]
                    merged = True
                    break
                if merged:
                    break
            if merged:
                break
    pipes = []
    for rc in chains:
        xy = np.column_stack([(rc[:, 1] - 1) * step - size[0] / 2, (rc[:, 0] - 1) * step - size[1] / 2])
        xy = _simplify(xy, max(step, 0.25 * radius))
        xy = _prune_spurs(xy, 4 * radius)
        d = np.diff(xy, axis=0)
        n = np.linalg.norm(d, axis=1)
        turn = np.arccos(np.clip((d[:-1] * d[1:]).sum(1) / np.maximum(n[:-1] * n[1:], 1e-12), -1, 1))
        # local bend radius at each vertex; tighter than half the tube and the pipe folds
        # into itself (the skeleton doubled back)
        bend = np.minimum(n[:-1], n[1:]) / (2 * np.tan(np.maximum(turn, 1e-9) / 2))
        if len(bend) and bend.min() < MIN_PIPE_BEND * radius:
            return []
        path = box["center"] + np.column_stack([xy, np.zeros(len(xy))]) @ box["axes"]
        lo, hi = path.min(axis=0) - radius, path.max(axis=0) + radius
        pipes.append({"shape": "pipe", "path": path, "radius": radius,
                      "center": (lo + hi) / 2, "axes": np.eye(3), "size": hi - lo})
    return pipes


def _segment_distance_3d(q: np.ndarray, poly: np.ndarray) -> np.ndarray:
    a, b = poly[:-1], poly[1:]
    ab = b - a
    t = np.clip(((q[:, None, :] - a) * ab).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-12), 0, 1)
    return np.linalg.norm(q[:, None, :] - (a + t[..., None] * ab), axis=-1).min(axis=1)


def primitive_distance(points: np.ndarray, primitive: dict) -> np.ndarray:
    """Unsigned distance from each point to a box or cylinder surface."""
    if primitive.get("shape", "box") == "box":
        return box_distance(points, primitive)
    if primitive["shape"] == "pipe":  # capsule along the centreline (round end caps)
        return np.abs(_segment_distance_3d(np.asarray(points, dtype=float), primitive["path"]) - primitive["radius"])
    local = (np.asarray(points, dtype=float) - primitive["center"]) @ primitive["axes"].T
    if primitive["shape"] == "revolve":
        half_plane = np.column_stack([local[:, 0], np.hypot(local[:, 1], local[:, 2])])
        return _segment_distance_2d(half_plane, np.asarray(primitive["profile"], dtype=float))
    dr = np.hypot(local[:, 1], local[:, 2]) - primitive["size"][1] / 2
    da = np.abs(local[:, 0]) - primitive["size"][0] / 2
    outside = np.hypot(np.maximum(dr, 0), np.maximum(da, 0))
    return np.where((dr <= 0) & (da <= 0), np.minimum(-dr, -da), outside)


def primitive_samples(primitive: dict) -> np.ndarray:
    """Points spread over a box's faces or a cylinder's side and caps."""
    if primitive.get("shape", "box") == "box":
        return box_surface_samples(primitive)
    angles = np.linspace(0, 2 * math.pi, 24, endpoint=False)
    if primitive["shape"] == "pipe":
        path, radius = primitive["path"], primitive["radius"]
        rows = []
        for a, b in zip(path[:-1], path[1:]):
            d = b - a
            length = np.linalg.norm(d)
            if length < 1e-9:
                continue
            d /= length
            u = np.cross(d, [0, 0, 1] if abs(d[2]) < 0.9 else [1, 0, 0]); u /= np.linalg.norm(u)
            v = np.cross(d, u)
            for t in np.linspace(0, length, max(2, int(length / 20)) + 1):
                rows += [a + d * t + radius * (math.cos(w) * u + math.sin(w) * v) for w in angles[::2]]
        return np.array(rows)
    if primitive["shape"] == "revolve":
        profile = np.asarray(primitive["profile"], dtype=float)
        dense = []
        for a, b in zip(profile[:-1], profile[1:]):
            steps = max(1, int(np.linalg.norm(b - a) / 15))
            dense += [a + (b - a) * t for t in np.arange(steps) / steps]
        dense.append(profile[-1])
        rows = [[x, r * math.cos(t), r * math.sin(t)] for x, r in dense for t in angles]
        return primitive["center"] + np.array(rows) @ primitive["axes"]
    height, radius = primitive["size"][0], primitive["size"][1] / 2
    rings = _sample_count(height, minimum=7)
    rows = [[h, radius * math.cos(a), radius * math.sin(a)]
            for h in ((np.arange(rings) + 0.5) / rings - 0.5) * height for a in angles]
    for end in (-height / 2, height / 2):
        rows.append([end, 0.0, 0.0])
        rows += [[end, f * radius * math.cos(a), f * radius * math.sin(a)]
                 for f in (0.3, 0.65, 0.95) for a in angles[::2]]
    return primitive["center"] + np.array(rows) @ primitive["axes"]


# Surface-to-mesh distances are exact up to this cap (mm) and reported as the cap
# beyond it: only triangles near a primitive are searched, which keeps fitting fast.
DISTANCE_CAP_MM = 4 * MAX_DEVIATION_MM


def surface_to_mesh(samples: np.ndarray, triangles: np.ndarray, cap: float = DISTANCE_CAP_MM) -> np.ndarray:
    """Distance from each sample to the mesh, exact up to ``cap`` and clamped to it."""
    triangles = np.asarray(triangles, dtype=float)
    samples = np.asarray(samples, dtype=float)
    out = np.full(len(samples), float(cap))
    if not len(samples) or not len(triangles):
        return out
    t_low, t_high = triangles.min(axis=1), triangles.max(axis=1)
    # samples in cells of 2 x cap: each cell only searches triangles within cap of it
    keys = np.floor(samples / (2 * cap)).astype(np.int64)
    _, cell = np.unique(keys, axis=0, return_inverse=True)
    cell = np.asarray(cell).ravel()
    order = np.argsort(cell, kind="stable")
    for idx in np.split(order, np.flatnonzero(np.diff(cell[order])) + 1):
        low, high = samples[idx].min(axis=0) - cap, samples[idx].max(axis=0) + cap
        near = np.all((t_high >= low) & (t_low <= high), axis=1)
        if near.any():
            out[idx] = np.minimum(point_triangle_distance(samples[idx], triangles[near]), cap)
    return out


def surface_samples(triangles: np.ndarray) -> np.ndarray:
    """Vertices, edge midpoints and centroids: the mesh surface, not just its corners.

    A long bar has vertices only near its ends; checking those alone misses a
    gap where no box covers the middle of the bar.
    """
    t = np.asarray(triangles, dtype=float)
    mids = (t + np.roll(t, -1, axis=1)) / 2
    return np.unique(np.concatenate([t.reshape(-1, 3), mids.reshape(-1, 3), t.mean(axis=1)]), axis=0)


def clip_triangles(triangles: np.ndarray, origin: np.ndarray, normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split triangles by a plane into the (below, above) halves, cutting the ones that straddle it."""
    triangles = np.asarray(triangles, dtype=float)
    d = (triangles - origin) @ normal
    below_all, above_all = (d <= 0).all(axis=1), (d >= 0).all(axis=1)
    below, above = [triangles[below_all]], [triangles[above_all & ~below_all]]
    straddle = ~below_all & ~above_all
    for tri, dist in zip(triangles[straddle], d[straddle]):
        low_poly, high_poly = [], []
        for i in range(3):
            j = (i + 1) % 3
            (low_poly if dist[i] <= 0 else high_poly).append(tri[i])
            if (dist[i] < 0 < dist[j]) or (dist[j] < 0 < dist[i]):
                cross = tri[i] + (tri[j] - tri[i]) * (dist[i] / (dist[i] - dist[j]))
                low_poly.append(cross)
                high_poly.append(cross)
        for poly, out in ((low_poly, below), (high_poly, above)):
            if len(poly) >= 3:
                out.append(np.array([[poly[0], poly[k], poly[k + 1]] for k in range(1, len(poly) - 1)]))
    def stack(parts):
        parts = [x for x in parts if len(x)]
        return np.concatenate(parts) if parts else np.zeros((0, 3, 3))
    return stack(below), stack(above)


def _two_sided(points: np.ndarray, triangles: np.ndarray, primitive: dict) -> tuple[np.ndarray, np.ndarray]:
    """(mesh -> primitive, primitive -> mesh) distances."""
    return primitive_distance(points, primitive), surface_to_mesh(primitive_samples(primitive), triangles)


def _direction_ok(distances: np.ndarray) -> bool:
    return not len(distances) or (float(np.percentile(distances, 95)) <= MAX_P95_MM
                                  and float(distances.max()) <= MAX_DEVIATION_MM)


def _passes(to_primitive: np.ndarray, to_mesh: np.ndarray) -> bool:
    """Both gates in each direction on its own: neither can hide the other's misses."""
    return _direction_ok(to_primitive) and _direction_ok(to_mesh)


def _worst_p95(distances: tuple[np.ndarray, np.ndarray]) -> float:
    return max(float(np.percentile(d, 95)) for d in distances if len(d))


def _set_p95(triangles: np.ndarray, context: np.ndarray, primitives: list[dict]) -> float:
    cover = np.min(np.stack([primitive_distance(surface_samples(triangles), b) for b in primitives]), axis=0)
    return _worst_p95((cover, np.concatenate([surface_to_mesh(primitive_samples(b), context) for b in primitives])))


def fit_part(points: np.ndarray, triangles: np.ndarray, depth: int = 0,
             context: np.ndarray | None = None) -> list[tuple[dict, np.ndarray, np.ndarray]]:
    """Primitives for one part: a box, a cylinder when that fits better, or for a
    bent slender part, boxes split at its kink.

    ``context`` is every kept triangle of the asset: a primitive's surface is
    checked against the whole object, so a cap that meets the neighbouring part
    (a stacked bollard segment) is not counted as a gap.
    Returns (primitive, points, context) per piece; the caller measures deviation.
    """
    context = triangles if context is None else context
    box = fit_box(points)
    box_error = _two_sided(points, context, box)
    options = [(box, box_error)]
    cylinder = fit_cylinder(points, box)
    if cylinder is not None:
        cylinder_error = _two_sided(points, context, cylinder)
        options.append((cylinder, cylinder_error))
    passing = [(prim, err) for prim, err in options if _passes(*err)]
    if not passing and cylinder is not None:
        revolve = fit_revolve(points, box, triangles)
        if revolve is not None:
            revolve_error = _two_sided(points, context, revolve)
            if _passes(*revolve_error):
                passing.append((revolve, revolve_error))
    if passing:
        # the closer fit wins; a box only needs to tie within 0.5 mm (a round leg is a cylinder)
        best, error = min(passing, key=lambda pe: _worst_p95(pe[1]) - (0.5 if pe[0] is box else 0.0))
        if _worst_p95(error) <= max(MIN_RELATIVE_MM, MAX_RELATIVE_P95 * float(box["size"][1])):
            return [(best, points, context)]
        # close in absolute terms but loose for so small a part: a set of parts may follow it
        # better; never worse than the single primitive
        sets = [(extract_boards(triangles, box) if box["size"][0] < SLENDER * box["size"][1] else [], 2),
                (plate_rectangles(triangles, box), 2), (fit_pipes(triangles, box), 1)]
        for candidates, minimum in sets:
            accepted = _try_set(points, triangles, context, candidates, minimum=minimum)
            if accepted and _set_p95(triangles, context, [b for b, _, _ in accepted]) < _worst_p95(error):
                return accepted
        return [(best, points, context)]
    if cylinder is not None and (_worst_p95(cylinder_error) < _worst_p95(box_error)
                                 and box["size"][0] < SLENDER * box["size"][1]):
        return [(cylinder, points, context)]
    if box["size"][0] < SLENDER * box["size"][1]:
        accepted = _try_set(points, triangles, context, extract_boards(triangles, box))
        if accepted:
            return accepted
    accepted = _try_set(points, triangles, context, plate_rectangles(triangles, box))
    if accepted:
        return accepted
    accepted = _try_set(points, triangles, context, fit_pipes(triangles, box), minimum=1)
    if accepted:
        return accepted
    if depth >= MAX_SPLIT_DEPTH or box["size"][0] < SLENDER * box["size"][1] or len(points) < 16:
        return [(box, points, context)]
    axis = box["axes"][0]
    half = box["size"][0] / 2
    best = None
    for fraction in np.arange(0.15, 0.86, 0.025):
        # clip the surface at the cut so both halves reach it: their boxes meet with
        # no gap, and a coarse bar (vertices only at its ends) is still scored right
        below, above = clip_triangles(triangles, box["center"] + axis * (-half + fraction * box["size"][0]), axis)
        if len(below) == 0 or len(above) == 0:
            continue
        low, high = np.unique(below.reshape(-1, 3), axis=0), np.unique(above.reshape(-1, 3), axis=0)
        if len(low) < 4 or len(high) < 4:
            continue
        volume = (np.prod(fit_box(low)["size"]) + np.prod(fit_box(high)["size"]))
        if best is None or volume < best[0]:
            best = (volume, (low, below), (high, above))
    if best is None:
        return [(box, points, context)]
    return [piece for half_points, half_tris in best[1:]
            for piece in fit_part(half_points, half_tris, depth + 1, context)]


def box_corners(box: dict) -> np.ndarray:
    signs = np.array([[sx, sy, sz] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)], dtype=float)
    return box["center"] + (signs * box["size"] / 2) @ box["axes"]


def classify(boxes: list[dict], height: float, furniture: bool = True) -> list[str]:
    """Part role from shape and position, relative to the main horizontal plate.

    Non-furniture assets get geometric names (PLATE, POST, RAIL...) instead of
    seat/leg vocabulary.
    """
    info = []
    for box in boxes:
        corners = box_corners(box)
        low, high = corners.min(axis=0), corners.max(axis=0)
        thin_axis = box["axes"][2]
        info.append({
            "low": low, "high": high, "dz": high[2] - low[2],
            "dxy": max(high[0] - low[0], high[1] - low[1]),
            "thin": box["size"][2] < 0.12 * box["size"][1],
            "horizontal": abs(thin_axis[2]) > 0.9,
            "footprint": box["size"][0] * box["size"][1],
        })
    plates = [i for i, p in enumerate(info) if p["thin"] and p["horizontal"]]
    plate = max(plates, key=lambda i: info[i]["footprint"]) if plates else None
    plate_z = info[plate]["high"][2] if plate is not None else None
    roles = []
    for i, p in enumerate(info):
        if i == plate:
            role = "TOP" if plate_z > 0.75 * height else "SEAT"
        elif p["thin"] and p["horizontal"]:
            role = "SHELF"
        elif p["thin"] and p["dz"] > 0.5 * p["dxy"]:
            role = "PANEL"
        elif p["dz"] > p["dxy"]:
            if plate_z is None:
                role = "POST"
            elif p["low"][2] < 0.05 * height:
                role = "REAR_LEG" if p["high"][2] > plate_z + 0.1 * height else "LEG"
            else:
                role = "BACK_POST"
        elif max(boxes[i]["size"][0], 1e-9) > 3 * boxes[i]["size"][1]:
            role = "BACK_SLAT" if plate_z is not None and p["low"][2] > plate_z - 1 else "RAIL"
        else:
            role = "BODY"
        roles.append(role if furniture else _GEOMETRIC.get(role, role))
    return roles


def group_repeats(boxes: list[dict], roles: list[str], tolerance: float = REPEAT_TOLERANCE_MM) -> list[list[int]]:
    groups: list[list[int]] = []
    for i, box in enumerate(boxes):
        for group in groups:
            j = group[0]
            if (roles[j] == roles[i] and boxes[j].get("shape", "box") == box.get("shape", "box")
                    and box.get("shape") not in ("revolve", "pipe")
                    and np.all(np.abs(boxes[j]["size"] - box["size"]) < tolerance)):
                group.append(i)
                break
        else:
            groups.append([i])
    return groups


def _r(values, digits: int = 3) -> list[float]:
    return [round(float(v), digits) + 0.0 for v in values]  # + 0.0: no "-0.0" in the JSON


def _load_parts(glb_path: Path, units: str = "mm") -> dict:
    """Weld a library GLB and split it into kept parts (points, triangles); drop fragments."""
    data = Path(glb_path).read_bytes()
    triangles = drafting.load_triangles(Path(glb_path), units, "y", data=data)
    vertices, faces = weld(triangles)
    labels = components(faces)
    span = vertices.max(axis=0) - vertices.min(axis=0)
    diagonal = float(np.linalg.norm(span))
    height = float(span[2])
    # split faces by part label without a per-label mask scan
    order = np.argsort(labels, kind="stable")
    unique_labels, starts = np.unique(labels[order], return_index=True)
    groups = np.split(order, starts[1:])
    tri = vertices[faces]
    face_area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    kept, fragments, kept_area = [], 0, 0.0
    for members in groups:
        member = vertices[np.unique(faces[members])]
        if len(member) < 4 or np.linalg.norm(member.max(axis=0) - member.min(axis=0)) < FRAGMENT_FRACTION * diagonal:
            fragments += 1
            continue
        kept.append((member, tri[members]))
        kept_area += float(face_area[members].sum())
        if len(kept) > MAX_PARTS:
            break
    return {"data": data, "triangles": triangles, "vertices": vertices, "labels": unique_labels,
            "kept": kept, "fragments": fragments, "span": span, "height": height,
            "kept_share": float(kept_area / max(face_area.sum(), 1e-9))}


def _base_plan(loaded: dict, asset_id: str, category: str) -> dict:
    return {
        "plan_version": PLAN_VERSION, "asset_id": asset_id, "category": category, "strategy": "box",
        "source_sha256": hashlib.sha256(loaded["data"]).hexdigest(),
        "source_triangles": int(len(loaded["triangles"])), "welded_vertices": int(len(loaded["vertices"])),
        "pieces": int(len(loaded["labels"])), "fragments_dropped": loaded["fragments"],
        "gates": {"max_p95_mm": MAX_P95_MM, "max_deviation_mm": MAX_DEVIATION_MM,
                  "min_kept_area_share": MIN_KEPT_AREA_SHARE, "max_parts": MAX_PARTS,
                  "applied": "each direction and each part separately, on the primitives as placed"},
        "fitter": fitter_fingerprint(),
    }


def _summary(d: np.ndarray) -> dict:
    return {"mean_mm": round(float(d.mean()), 2), "p95_mm": round(float(np.percentile(d, 95)), 2),
            "max_mm": round(float(d.max()), 2)}


def _frame_match(axes: np.ndarray, frame: np.ndarray, degrees: float):
    """(permutation, signs) with axes[k] ~ signs[k] * frame[perm[k]] within ``degrees``, or None."""
    dots = np.asarray(axes) @ np.asarray(frame).T
    perm = np.argmax(np.abs(dots), axis=1)
    if len(set(perm.tolist())) < 3:
        return None
    best = np.abs(dots[np.arange(3), perm])
    if np.all(best >= math.cos(math.radians(degrees))):
        return perm, np.sign(dots[np.arange(3), perm])
    return None


def regularize(primitives: list[dict], points: list[np.ndarray]) -> tuple[list[dict], int]:
    """Square up and align boxes and cylinders (see SNAP_DEG, ALIGN_MM); returns the new list
    and how many primitives moved. Pipes and revolves are left as fitted."""
    out = [dict(prim) for prim in primitives]
    frames: list[np.ndarray] = [np.eye(3)]
    frame_of: dict[int, tuple[int, np.ndarray]] = {}
    order = sorted(range(len(primitives)), key=lambda i: (-float(np.prod(primitives[i]["size"])), i))
    for i in order:
        prim = primitives[i]
        shape = prim.get("shape", "box")
        if shape not in ("box", "cylinder"):
            continue
        for fi, frame in enumerate(frames):
            match = _frame_match(prim["axes"], frame, SNAP_DEG)
            if match is not None:
                break
        else:
            frames.append(np.asarray(prim["axes"], dtype=float))
            fi, match = len(frames) - 1, (np.arange(3), np.ones(3))
        perm, signs = match
        axes = signs[:, None] * frames[fi][perm]
        axes[2] = np.cross(axes[0], axes[1])
        pts = np.asarray(points[i], dtype=float)
        near = pts[primitive_distance(pts, prim) <= 5.0] if len(pts) else pts
        refit = None
        if shape == "box" and len(near) >= 4:
            local = (near - prim["center"]) @ axes.T
            lo, hi = local.min(axis=0), local.max(axis=0)
            # the refit may adjust the member, never collapse it (few points near a big box
            # would give a sliver): otherwise the box is only turned into the frame
            if np.all(np.abs((hi - lo) - prim["size"]) <= np.maximum(5.0, 0.1 * prim["size"])):
                refit = {**prim, "axes": axes, "center": prim["center"] + ((lo + hi) / 2) @ axes, "size": hi - lo}
        out[i] = refit or {**prim, "axes": axes}
        frame_of[i] = (fi, perm)
    # faces of members sharing a frame: planes within ALIGN_MM become one
    for fi, frame in enumerate(frames):
        members = [i for i, (f, _) in frame_of.items() if f == fi]
        for j in range(3):
            planes = []  # (coordinate, member, which side, axis index in member)
            for i in members:
                prim = out[i]
                k = int(np.flatnonzero(frame_of[i][1] == j)[0])
                if prim.get("shape", "box") == "cylinder" and k != 0:
                    continue  # a cylinder's round sides are not planes
                if prim["size"][k] < 3 * ALIGN_MM:
                    continue  # never close up a thin board's own two faces
                c = float(prim["center"] @ frame[j])
                half = float(prim["size"][k]) / 2
                planes += [(c - half, i, -1, k), (c + half, i, 1, k)]
            planes.sort()
            cluster: list = []
            for plane in planes + [(math.inf, -1, 0, 0)]:
                if cluster and plane[0] - cluster[0][0] > ALIGN_MM:
                    if len({m for _, m, _, _ in cluster}) > 1:
                        target = float(np.median([c for c, _, _, _ in cluster]))
                        for c, i, side, k in cluster:
                            centre = float(out[i]["center"] @ frame[j])
                            lo = centre - out[i]["size"][k] / 2
                            hi = centre + out[i]["size"][k] / 2
                            lo, hi = (target, hi) if side < 0 else (lo, target)
                            if hi - lo < 1.0:
                                continue
                            size = np.array(out[i]["size"], dtype=float)
                            size[k] = hi - lo
                            shift = (lo + hi) / 2 - centre
                            out[i] = {**out[i], "size": size, "center": out[i]["center"] + shift * frame[j]}
                    cluster = []
                cluster.append(plane)
    moved = sum(1 for a, b in zip(primitives, out)
                if not (np.allclose(a["center"], b["center"], atol=0.05) and np.allclose(a["size"], b["size"], atol=0.05)
                        and np.allclose(a["axes"], b["axes"], atol=1e-6)))
    return out, moved


def regularize_checked(primitives: list[dict], points: list[np.ndarray], owner: list[int],
                       parts: list[np.ndarray], every: np.ndarray) -> tuple[list[dict], int]:
    """regularize(), then put back as fitted the parts that no longer pass on their own (a leg
    that really splays stays splayed) and check again."""
    regular, moved = regularize(primitives, points)
    if not moved:
        return primitives, 0
    for _ in range(3):
        bad = set()
        for k, tris in enumerate(parts):
            mine = [b for b, o in zip(regular, owner) if o == k]
            if mine and not _passes(_cover(tris, regular),
                                    np.concatenate([surface_to_mesh(primitive_samples(b), every) for b in mine])):
                bad.add(k)
        if not bad:
            break
        regular = [primitives[i] if owner[i] in bad else b for i, b in enumerate(regular)]
    else:
        return primitives, 0
    moved = sum(1 for a, b in zip(primitives, regular) if a is not b and not (
        np.allclose(a["center"], b["center"], atol=0.05) and np.allclose(a["size"], b["size"], atol=0.05)
        and np.allclose(a["axes"], b["axes"], atol=1e-6)))
    return regular, moved


def drop_duplicates(primitives: list[dict], tolerance: float = DUPLICATE_MM) -> list[int]:
    """Indices to keep: of two primitives of one shape whose surfaces each lie within
    ``tolerance`` of the other (the front and back shells of one glass pane), the larger.
    A thin tray on a tabletop is not a duplicate: the tabletop's surface is far from it."""
    samples = [primitive_samples(p) for p in primitives]
    keep: list[int] = []
    for i in sorted(range(len(primitives)), key=lambda i: (-float(np.prod(primitives[i]["size"])), i)):
        a = primitives[i]
        duplicate = False
        for j in keep:
            b = primitives[j]
            if (a.get("shape", "box") != b.get("shape", "box")
                    or np.linalg.norm(a["center"] - b["center"]) > 3 * tolerance
                    or np.abs(np.sort(a["size"]) - np.sort(b["size"])).max() > 2 * tolerance):
                continue
            if (primitive_distance(samples[i], b).max() <= tolerance
                    and primitive_distance(samples[j], a).max() <= tolerance):
                duplicate = True
                break
        if not duplicate:
            keep.append(i)
    return sorted(keep)


def as_placed(groups: list[dict]) -> list[dict]:
    """The primitives exactly as the plan places them: rounded frames, a repeat group's
    shared (mean) size. The gates are measured on these, not on the fitted primitives."""
    placed = []
    for group in groups:
        shape = group.get("shape", "box")
        size = np.array(group["size_mm"], dtype=float)
        for member in group["members"]:
            x, y = np.array(member["x_axis"], dtype=float), np.array(member["y_axis"], dtype=float)
            primitive = {"shape": shape, "center": np.array(member["center"], dtype=float),
                         "axes": np.array([x, y, np.cross(x, y)]), "size": size}
            if shape == "revolve":
                primitive["profile"] = np.array(group["profile"], dtype=float)
            elif shape == "pipe":
                primitive.update(path=np.array(group["path"], dtype=float), radius=float(group["radius"]))
            placed.append(primitive)
    return placed


def _cover(triangles: np.ndarray, primitives: list[dict]) -> np.ndarray:
    """Distance from a part's surface to the nearest of the primitives."""
    samples = surface_samples(triangles)
    d = np.full(len(samples), np.inf)
    for primitive in primitives:
        d = np.minimum(d, primitive_distance(samples, primitive))
    return d


def _direction_reasons(distances: np.ndarray, label: str) -> list[str]:
    if not len(distances):
        return []
    p95, worst = round(float(np.percentile(distances, 95)), 2), round(float(distances.max()), 2)
    out = []
    if p95 > MAX_P95_MM:
        out.append(f"p95 deviation {p95} mm > {MAX_P95_MM} ({label})")
    if worst > MAX_DEVIATION_MM:
        out.append(f"max deviation {worst} mm > {MAX_DEVIATION_MM} ({label})")
    return out


def _worst_summary(*summaries: dict) -> dict:
    """Headline deviation: each statistic from the worse direction."""
    return {key: max(s[key] for s in summaries) for key in ("mean_mm", "p95_mm", "max_mm")}


def _gate_primitives(parts: list[np.ndarray], every: np.ndarray, placed: list[dict],
                     owner: list[int]) -> tuple[dict, list[str], list[np.ndarray], list[np.ndarray]]:
    """Deviation of the placed primitives, per direction, and the reasons they fail (if any).

    Mesh -> primitives is sampled over each part's surface (gaps between pieces show);
    primitives -> mesh over each primitive against the whole asset (a box bulging past an
    arch shows). Each direction is gated on its own, then each part on its own.
    """
    cover = [_cover(t, placed) for t in parts]
    to_box = np.concatenate(cover)
    deviation = {"mesh_to_box": _summary(to_box)}
    reasons = _direction_reasons(to_box, "mesh -> primitives")
    if reasons:
        return ({**deviation, **deviation["mesh_to_box"], "box_to_mesh": "skipped: mesh_to_box already fails"},
                reasons, cover, [])
    back_each = [surface_to_mesh(primitive_samples(p), every) for p in placed]
    back = [np.concatenate([back_each[i] for i, o in enumerate(owner) if o == k] or [np.zeros(0)])
            for k in range(len(parts))]
    to_mesh = np.concatenate(back_each)
    deviation["box_to_mesh"] = _summary(to_mesh)
    deviation = {**_worst_summary(deviation["mesh_to_box"], deviation["box_to_mesh"]), **deviation}
    reasons = _direction_reasons(to_mesh, "primitives -> mesh")
    reasons += _part_reasons([(c, b) for c, b in zip(cover, back)])
    return deviation, reasons, cover, back


def _part_reasons(pairs: list[tuple[np.ndarray, np.ndarray]], label: str = "part") -> list[str]:
    failing = [(k, _worst_p95((c, b))) for k, (c, b) in enumerate(pairs) if not _passes(c, b)]
    if not failing:
        return []
    k, p95 = max(failing, key=lambda kp: kp[1])
    return [f"{len(failing)} {label}(s) miss the gates on their own (worst: {label} {k + 1}, p95 {p95:.2f} mm)"]


def _primitive_groups(boxes: list[dict], roles: list[str]) -> tuple[list[dict], list[int]]:
    """Plan groups, and the box index of each placed member in order."""
    repeats = group_repeats(boxes, roles)
    return [{
        "role": roles[g[0]],
        **({"shape": boxes[g[0]]["shape"]} if boxes[g[0]].get("shape", "box") != "box" else {}),
        **({"profile": [_r(pt, 2) for pt in boxes[g[0]]["profile"]]} if boxes[g[0]].get("shape") == "revolve" else {}),
        **({"path": [_r(pt, 2) for pt in boxes[g[0]]["path"]], "radius": round(float(boxes[g[0]]["radius"]), 2)}
           if boxes[g[0]].get("shape") == "pipe" else {}),
        "size_mm": _r(np.mean([boxes[i]["size"] for i in g], axis=0), 2),
        "members": [{"center": _r(boxes[i]["center"]), "x_axis": _r(boxes[i]["axes"][0], 6),
                     "y_axis": _r(boxes[i]["axes"][1], 6)} for i in g],
    } for g in repeats], [i for g in repeats for i in g]


def plan_asset(glb_path: Path, asset_id: str, *, units: str = "mm", category: str = "") -> dict:
    """Fit a box-part plan for one library GLB (bottom-centre at the origin, mm, Z up)."""
    loaded = _load_parts(glb_path, units)
    kept, span, height, kept_share = loaded["kept"], loaded["span"], loaded["height"], loaded["kept_share"]
    plan = _base_plan(loaded, asset_id, category)
    if not kept or len(kept) > MAX_PARTS:
        plan.update(eligible=False, reason=f"more than {MAX_PARTS} parts after dropping fragments"
                    if kept else "no parts left after dropping fragments")
        return plan
    every = np.concatenate([t for _, t in kept])
    boxes, owner, piece_points = [], [], []
    for k, (members, tris) in enumerate(kept):
        for primitive, pts, _ in fit_part(members, tris, context=every):
            boxes.append(primitive)
            owner.append(k)
            piece_points.append(pts)
    plan["split_parts"] = len(boxes) - len(kept)
    unique = drop_duplicates(boxes)
    plan["duplicates_dropped"] = len(boxes) - len(unique)
    boxes, owner = [boxes[i] for i in unique], [owner[i] for i in unique]
    piece_points = [piece_points[i] for i in unique]

    def judged(primitives):
        roles = classify(primitives, height, furniture=category in FURNITURE_CATEGORIES)
        groups, order = _primitive_groups(primitives, roles)
        deviation, reasons, _, _ = _gate_primitives([t for _, t in kept], every, as_placed(groups),
                                                    [owner[i] for i in order])
        return groups, deviation, reasons

    regular, moved = regularize_checked(boxes, piece_points, owner, [t for _, t in kept], every)
    plan["regularized"] = 0
    if moved:
        groups, deviation, reasons = judged(regular)
        if not reasons:
            plan["regularized"] = moved
    if not plan["regularized"]:
        groups, deviation, reasons = judged(boxes)
    if kept_share < MIN_KEPT_AREA_SHARE:
        reasons.append(f"dropped fragments hold {1 - kept_share:.1%} of the surface area")
    plan.update({
        "eligible": not reasons, "reason": "; ".join(reasons) or "passes all gates",
        "kept_area_share": round(kept_share, 4), "deviation": deviation,
        "dimensions_mm": _r(span, 1),
        "groups": groups,
    })
    plan["cylinders"] = sum(len(g["members"]) for g in plan["groups"] if g.get("shape") == "cylinder")
    plan["revolves"] = sum(len(g["members"]) for g in plan["groups"] if g.get("shape") == "revolve")
    plan["pipes"] = sum(len(g["members"]) for g in plan["groups"] if g.get("shape") == "pipe")
    plan["roles"] = {role: sum(len(g["members"]) for g in plan["groups"] if g["role"] == role)
                     for role in ROLES if any(g["role"] == role for g in plan["groups"])}
    plan["plan_sha256"] = hashlib.sha256(json.dumps(plan["groups"], sort_keys=True).encode()).hexdigest()
    if not plan["eligible"]:
        del plan["groups"], plan["plan_sha256"]  # keep the verdict, not unusable geometry
    return plan


def build_library_plans(library_dir: Path, previous: dict | None = None) -> dict:
    """Plans for every asset in a generated library's manifest.

    SubD plans in ``previous`` (fitted with Rhino by ``build_clean_blocks.py --subd``) and
    authored ones (modelled by tools/authored_blocks) are kept while their GLB, plan version
    and cage file still match.
    """
    library_dir = Path(library_dir)
    kept_subd = {a: p for a, p in (previous or {}).get("assets", {}).items()
                 if (p.get("authored") or p.get("strategy") in ("subd", "mixed")) and not _plan_is_stale(library_dir, a, p)}
    manifest = json.loads((library_dir / "manifest.json").read_text(encoding="utf-8"))
    assets = manifest.get("assets", manifest) if isinstance(manifest, dict) else manifest
    plans = {}
    for asset in assets:
        asset_id = asset.get("asset_id") or asset.get("id")
        model = library_dir / (asset.get("file") or f"models/{asset_id}.glb")
        if not model.is_file():
            continue
        if asset_id in kept_subd:
            plans[asset_id] = kept_subd[asset_id]
            continue
        try:
            plans[asset_id] = plan_asset(model, asset_id, category=asset.get("category", ""))
        except ValueError as exc:
            plans[asset_id] = {"plan_version": PLAN_VERSION, "asset_id": asset_id, "fitter": fitter_fingerprint(),
                               "eligible": False, "reason": f"could not read mesh: {exc}"}
        except MemoryError:  # one heavy asset must not abort the whole rebuild
            plans[asset_id] = {"plan_version": PLAN_VERSION, "asset_id": asset_id, "fitter": "",
                               "eligible": False, "reason": "ran out of memory while fitting; rebuild to retry"}
    return {
        "schema_version": 1, "plan_version": PLAN_VERSION, "fitter": fitter_fingerprint(),
        "description": "Native block plans fitted from the generated meshes (boxes, cylinders, "
                       "boards and bars offline; SubD cages fitted in Rhino). place_clean_block builds "
                       "eligible ones in Rhino. Regenerate with python tools/build_clean_blocks.py "
                       "(add --subd with Rhino running for the SubD plans).",
        "eligible": sorted(a for a, p in plans.items() if p.get("eligible")),
        "assets": plans,
    }


def _plan_is_stale(library_dir: Path, asset_id: str, plan: dict | None, model: Path | None = None) -> bool:
    model = model or Path(library_dir) / "models" / f"{asset_id}.glb"
    if not plan or plan.get("plan_version") != PLAN_VERSION:
        return True
    if plan.get("fitter") != fitter_fingerprint() and not plan.get("authored"):  # authored plans are not fitted
        return True
    if model.is_file() and plan.get("source_sha256", "") != hashlib.sha256(model.read_bytes()).hexdigest():
        return True
    if plan.get("strategy") in ("subd", "mixed"):
        cage = Path(library_dir) / plan.get("cage_file", "")
        if not cage.is_file() or hashlib.sha256(cage.read_bytes()).hexdigest() != plan.get("cage_sha256"):
            return True
    return False


def stale_plans(library_dir: Path, plans: dict) -> list[str]:
    """Asset ids whose plan is from an older plan version or fitter, fitted to a different
    GLB, or (SubD) whose cage file is missing or changed. An asset with no plan yet is not stale."""
    library_dir = Path(library_dir)
    manifest = json.loads((library_dir / "manifest.json").read_text(encoding="utf-8"))
    stale = []
    for asset in manifest.get("assets", []):
        asset_id = asset.get("asset_id")
        model = library_dir / (asset.get("file") or f"models/{asset_id}.glb")
        plan = plans.get("assets", {}).get(asset_id)
        if plan is None or not model.is_file():
            continue
        if _plan_is_stale(library_dir, asset_id, plan, model):
            if not ("could not read mesh" in plan.get("reason", "")):
                stale.append(asset_id)
    return stale


def load_library_plans(library_dir: Path) -> dict:
    """The built plan file, or an empty plan set when it has not been built."""
    path = Path(library_dir) / "clean_blocks.json"
    if not path.is_file():
        return {"assets": {}, "eligible": []}
    return json.loads(path.read_text(encoding="utf-8"))


def definition_name(asset_id: str) -> str:
    return f"almond_{asset_id}"


def record_subd_setting(plan: dict, key: str, value) -> dict:
    """Record a Rhino fit setting (e.g. the QuadRemesh quad cap) in a SubD plan and refresh its
    plan_sha256 the way plan_with_subd computes it."""
    plan["subd"][key] = value
    plan["plan_sha256"] = hashlib.sha256((json.dumps(plan["groups"], sort_keys=True) + plan["cage_sha256"]
                                          + json.dumps(plan["subd"], sort_keys=True)).encode()).hexdigest()
    return plan


# Functions that place, store or report plans rather than fit them: editing them does
# not make the stored plans stale.
_NOT_FITTING = {"fitter_fingerprint", "build_library_plans", "_plan_is_stale", "stale_plans",
                "load_library_plans", "definition_name", "_cs", "placement_script", "placement_class", "write_subd_input",
                "subd_fit_script", "parse_subd_result", "cage_text", "record_subd_setting"}
_FINGERPRINT: list[str] = []


def fitter_fingerprint() -> str:
    """Hash of the fitting code and its constants (comments and docstrings ignored).

    Stored in every plan: a fitter change that forgets to bump PLAN_VERSION still makes
    the plans stale, so ``build_clean_blocks.py --check`` and the tests catch it.
    """
    if _FINGERPRINT:
        return _FINGERPRINT[0]
    import ast
    import io
    import tokenize

    source = Path(__file__).read_text(encoding="utf-8")
    lines = source.splitlines(keepends=True)
    skip = set()
    for node in ast.parse(source).body:
        names = ({node.name} if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                 else {t.id for t in getattr(node, "targets", [getattr(node, "target", None)]) if isinstance(t, ast.Name)})
        if names & (_NOT_FITTING | {"_SCRIPT", "_NOT_FITTING", "_FINGERPRINT"}) or isinstance(node, (ast.Import, ast.ImportFrom)):
            skip.update(range(node.lineno, node.end_lineno + 1))
        elif isinstance(node, ast.Expr):  # the module docstring
            skip.update(range(node.lineno, node.end_lineno + 1))
        elif isinstance(node, ast.FunctionDef) and ast.get_docstring(node) is not None:
            doc = node.body[0]
            skip.update(range(doc.lineno, doc.end_lineno + 1))
    kept = "".join(line for n, line in enumerate(lines, 1) if n not in skip)
    tokens = [t.string for t in tokenize.generate_tokens(io.StringIO(kept).readline)
              if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                                tokenize.DEDENT, tokenize.ENDMARKER)]
    _FINGERPRINT.append(hashlib.sha256((str(PLAN_VERSION) + "\x00" + "\x00".join(tokens)).encode()).hexdigest()[:16])
    return _FINGERPRINT[0]


def _cs(value: str) -> str:
    """C# verbatim-string body: only quotes need doubling."""
    return str(value).replace('"', '""')


_SCRIPT = r"""
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.Display;

public class Script
{
    // role, shape, size x/y/z (mm), 9 doubles per member (centre, x axis, y axis), profile.
    // A cylinder runs along its x axis: size = length, diameter, diameter. A revolve turns
    // its profile (axial, radius pairs) about its x axis.
    static readonly object[][] Groups = new object[][]
    {
        @@GROUPS@@
    };
    static readonly Dictionary<string, int[]> Colors = new Dictionary<string, int[]>
    {
        @@COLORS@@
    };
    static readonly Dictionary<string, double> Weights = new Dictionary<string, double>
    {
        @@WEIGHTS@@
    };
    static readonly Dictionary<string, string> Meta = new Dictionary<string, string>
    {
        @@META@@
    };

    static int RoleLayer(RhinoDoc doc, string role)
    {
        int root = doc.Layers.FindByFullPath("@@ROOT@@", -1);
        if (root < 0) root = doc.Layers.Add(new Layer { Name = "@@ROOT@@" });
        int index = doc.Layers.FindByFullPath("@@ROOT@@::" + role, -1);
        if (index >= 0) return index;
        var c = Colors[role];
        return doc.Layers.Add(new Layer { Name = role, ParentLayerId = doc.Layers[root].Id,
            Color = System.Drawing.Color.FromArgb(c[0], c[1], c[2]), PlotWeight = Weights[role] });
    }

    // A smooth curve through a simplified polyline: split at real corners (turns over
    // cornerDeg), each span interpolated, and kept only where it stays within tol of the
    // polyline (Curve.Fit alone wandered 300 mm off a U-shaped bike-rack rail); else the polyline.
    static Curve Smooth(List<Point3d> pts, double tol, double cornerDeg)
    {
        var spans = new List<List<Point3d>>();
        var cur = new List<Point3d> { pts[0] };
        for (int i = 1; i < pts.Count; i++)
        {
            cur.Add(pts[i]);
            if (i < pts.Count - 1)
            {
                var u = pts[i] - pts[i - 1];
                var v = pts[i + 1] - pts[i];
                if (u.Length > 1e-9 && v.Length > 1e-9 && Vector3d.VectorAngle(u, v) > RhinoMath.ToRadians(cornerDeg))
                {
                    spans.Add(cur);
                    cur = new List<Point3d> { pts[i] };
                }
            }
        }
        spans.Add(cur);
        var pieces = new List<Curve>();
        foreach (var span in spans)
        {
            Curve poly = span.Count == 2 ? (Curve)new LineCurve(span[0], span[1]) : new PolylineCurve(span);
            Curve best = poly;
            if (span.Count >= 3)
            {
                var c = Curve.CreateInterpolatedCurve(span, 3, CurveKnotStyle.ChordSquareRoot);
                double maxD, maxA, maxB, minD, minA, minB;
                if (c != null && Curve.GetDistancesBetweenCurves(poly, c, tol / 10, out maxD, out maxA, out maxB,
                                                                 out minD, out minA, out minB) && maxD <= tol)
                    best = c;
            }
            pieces.Add(best);
        }
        var joined = Curve.JoinCurves(pieces, tol / 10);
        return joined != null && joined.Length == 1 ? joined[0] : new PolylineCurve(pts);
    }

    // An outline of lines and true arcs: a polygon with a fillet radius at each corner, closed
    // or (a profile to turn) open.
    static Curve Filleted(double[] v, int start, int n, double k, double z, bool closed)
    {
        var p = new Point3d[n];
        for (int i = 0; i < n; i++) p[i] = new Point3d(v[start + 3 * i] * k, v[start + 3 * i + 1] * k, z);
        var enter = new Point3d[n];
        var leave = new Point3d[n];
        var middle = new Point3d[n];
        var round = new bool[n];
        for (int i = 0; i < n; i++)
        {
            double r = v[start + 3 * i + 2] * k;
            var a = p[(i + n - 1) % n] - p[i];
            var b = p[(i + 1) % n] - p[i];
            a.Unitize(); b.Unitize();
            enter[i] = leave[i] = p[i];
            if (!closed && (i == 0 || i == n - 1)) continue;
            double turn = Math.PI - Vector3d.VectorAngle(a, b);
            if (r <= 0 || turn < 1e-4) continue;
            var bisector = a + b;
            bisector.Unitize();
            enter[i] = p[i] + a * (r * Math.Tan(turn / 2));
            leave[i] = p[i] + b * (r * Math.Tan(turn / 2));
            middle[i] = p[i] + bisector * (r / Math.Cos(turn / 2) - r);
            round[i] = true;
        }
        var outline = new PolyCurve();
        for (int i = 0; i < n; i++)
        {
            if (round[i]) outline.Append(new Arc(enter[i], middle[i], leave[i]));
            if (!closed && i == n - 1) return outline;
            var next = enter[(i + 1) % n];
            if (leave[i].DistanceTo(next) > 1e-6 * k) outline.Append(new Line(leave[i], next));
        }
        outline.MakeClosed(1e-3 * k);
        return outline;
    }

    static int FindMaterial(RhinoDoc doc)
    {
        @@MATERIAL@@
    }

    public static List<Guid> Run(RhinoDoc doc)
    {
        double k = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        string name = @"@@NAME@@";
        int mat = FindMaterial(doc);
        var existing = doc.InstanceDefinitions.Find(name);
        // the build key lives in the document's string table (Rhino 6+): definition user
        // strings only exist from Rhino 8.9, and almondbridge supports every Rhino 8
        bool reused = existing != null && doc.Strings.GetValue("@@STORE@@", name) == "@@BUILD@@";
        int nested = 0, interpolationFallbacks = 0;
        var usedNested = new HashSet<string>();
        if (!reused)
        {
            var geoms = new List<GeometryBase>();
            var attrs = new List<ObjectAttributes>();
            int gi = 0;
            foreach (var g in Groups)
            {
                gi++;
                string role = (string)g[0];
                string shape = (string)g[1];
                double sx = (double)g[2] * k, sy = (double)g[3] * k, sz = (double)g[4] * k;
                var f = (double[])g[5];
                var prof = (double[])g[6];
                var a = new ObjectAttributes { LayerIndex = RoleLayer(doc, role), Name = role.ToLowerInvariant() };
                a.SetUserString("almond:part_role", role);
                if (mat >= 0) { a.MaterialIndex = mat; a.MaterialSource = ObjectMaterialSource.MaterialFromObject; }
                Brep proto;
                if (shape == "pipe")
                {
                    var rail = new List<Point3d>();
                    for (int i = 0; i + 2 < prof.Length; i += 3) rail.Add(new Point3d(prof[i] * k, prof[i + 1] * k, prof[i + 2] * k));
                    Curve centre = Smooth(rail, Math.Max(1.0 * k, 0.15 * sy / 2), 60);
                    var tubes = Brep.CreatePipe(centre, sy / 2, false, PipeCapMode.Round, true,
                                                doc.ModelAbsoluteTolerance, doc.ModelAngleToleranceRadians);
                    if (tubes == null || tubes.Length == 0) throw new Exception("Rhino could not pipe a part of " + name);
                    foreach (var tube in tubes) { geoms.Add(tube); attrs.Add(a.Duplicate()); }
                    continue;
                }
                if (shape == "cylinder")
                    proto = new Cylinder(new Circle(new Plane(new Point3d(-sx / 2, 0, 0), Vector3d.XAxis), sy / 2), sx).ToBrep(true, true);
                else if (shape == "revolve" || shape == "turned")
                {
                    Curve profile;
                    if (shape == "turned")  // lines and true arcs: x, radius, fillet per corner
                        profile = Filleted(prof, 0, prof.Length / 3, k, 0, false);
                    else
                    {
                        // smooth the simplified profile but keep its real corners
                        var pts = new List<Point3d>();
                        for (int i = 0; i + 1 < prof.Length; i += 2) pts.Add(new Point3d(prof[i] * k, prof[i + 1] * k, 0));
                        profile = Smooth(pts, 1.0 * k, 25);
                    }
                    var rev = RevSurface.Create(profile, new Line(Point3d.Origin, new Point3d(1, 0, 0)));
                    proto = rev == null ? null : Brep.CreateFromRevSurface(rev, false, false);
                    if (proto == null) throw new Exception("Rhino could not revolve a profile of " + name);
                }
                else if (shape == "extrude")
                {
                    // profile: number of outlines, then per outline its corner count and x, y, radius
                    var outlines = new List<Curve>();
                    int at = 1;
                    for (int l = 0; l < (int)prof[0]; l++)
                    {
                        int n = (int)prof[at];
                        outlines.Add(Filleted(prof, at + 1, n, k, -sz / 2, true));
                        at += 1 + 3 * n;
                    }
                    var flat = Brep.CreatePlanarBreps(outlines, doc.ModelAbsoluteTolerance);
                    if (flat == null || flat.Length != 1) throw new Exception("Rhino could not fill an outline of " + name);
                    proto = flat[0].Faces[0].CreateExtrusion(new LineCurve(new Point3d(0, 0, -sz / 2), new Point3d(0, 0, sz / 2)), true);
                    if (proto == null || !proto.IsSolid) throw new Exception("Rhino could not extrude an outline of " + name);
                    if (proto.SolidOrientation == BrepSolidOrientation.Inward) proto.Flip();
                }
                else
                    proto = new Box(Plane.WorldXY, new Interval(-sx / 2, sx / 2), new Interval(-sy / 2, sy / 2),
                                    new Interval(-sz / 2, sz / 2)).ToBrep();
                var frames = new List<Transform>();
                for (int i = 0; i + 8 < f.Length; i += 9)
                {
                    var pl = new Plane(new Point3d(f[i] * k, f[i + 1] * k, f[i + 2] * k),
                                       new Vector3d(f[i + 3], f[i + 4], f[i + 5]), new Vector3d(f[i + 6], f[i + 7], f[i + 8]));
                    frames.Add(Transform.PlaneToPlane(Plane.WorldXY, pl));
                }
                if (frames.Count == 1)
                {
                    var b = proto.DuplicateBrep();
                    b.Transform(frames[0]);
                    geoms.Add(b);
                    attrs.Add(a);
                    continue;
                }
                string subName = name + "__" + role.ToLowerInvariant() + "_" + gi;
                var sub = doc.InstanceDefinitions.Find(subName);
                int subIndex;
                if (sub == null)
                    subIndex = doc.InstanceDefinitions.Add(subName, "Repeated " + role + " of " + name, Point3d.Origin,
                        new GeometryBase[] { proto }, new[] { a });
                else
                {
                    subIndex = sub.Index;
                    doc.InstanceDefinitions.ModifyGeometry(subIndex, new GeometryBase[] { proto }, new[] { a });
                }
                if (subIndex < 0) throw new Exception("Rhino refused the nested definition " + subName);
                nested++;
                usedNested.Add(subName);
                var subId = doc.InstanceDefinitions[subIndex].Id;
                foreach (var t in frames)
                {
                    geoms.Add(new InstanceReferenceGeometry(subId, t));
                    attrs.Add(a.Duplicate());
                }
            }
            // SubD parts: rebuild each from its stored quad cage (same cage + options = same SubD)
            string cage = @"@@CAGE@@";
            if (cage.Length > 0)
            {
                var ci = System.Globalization.CultureInfo.InvariantCulture;
                var lines = System.IO.File.ReadAllLines(cage);
                int li = 0;
                while (li < lines.Length)
                {
                    var head = lines[li++].Split(' ');
                    if (head.Length < 5 || head[0] != "P") continue;
                    string role = head[1];
                    bool interpolate = head[2] == "1";
                    int nv = int.Parse(head[3]), nf = int.Parse(head[4]);
                    var mesh = new Mesh();
                    for (int i = 0; i < nv; i++)
                    {
                        var t = lines[li++].Split(' ');
                        mesh.Vertices.Add(double.Parse(t[0], ci) * k, double.Parse(t[1], ci) * k, double.Parse(t[2], ci) * k);
                    }
                    for (int i = 0; i < nf; i++)
                    {
                        var t = lines[li++].Split(' ').Select(int.Parse).ToArray();
                        if (t.Length == 4) mesh.Faces.AddFace(t[0], t[1], t[2], t[3]); else mesh.Faces.AddFace(t[0], t[1], t[2]);
                    }
                    var opts = @@HARD@@ ? SubDCreationOptions.InteriorCreases : SubDCreationOptions.Smooth;
                    opts.InterpolateMeshVertices = interpolate;
                    var sd = SubD.CreateFromMesh(mesh, opts);
                    // Interpolating a large cage can be ill-conditioned: the stored cage (rounded
                    // to 0.001 mm) may blow up where the fit did not. Same guard as the fit: a
                    // SubD that leaves the cage's box is rebuilt as a plain SubD of the cage.
                    var room = mesh.GetBoundingBox(true); room.Inflate(0.1 * room.Diagonal.Length);
                    if (interpolate && (sd == null || !room.Contains(sd.GetBoundingBox(true).Min)
                                        || !room.Contains(sd.GetBoundingBox(true).Max)))
                    {
                        opts.InterpolateMeshVertices = false;
                        sd = SubD.CreateFromMesh(mesh, opts);
                        interpolationFallbacks++;
                    }
                    if (sd == null) throw new Exception("Rhino could not rebuild a SubD part of " + name);
                    var a = new ObjectAttributes { LayerIndex = RoleLayer(doc, role), Name = role.ToLowerInvariant() };
                    a.SetUserString("almond:part_role", role);
                    if (mat >= 0) { a.MaterialIndex = mat; a.MaterialSource = ObjectMaterialSource.MaterialFromObject; }
                    geoms.Add(sd);
                    attrs.Add(a);
                }
            }
            int defIndex;
            if (existing == null)
                defIndex = doc.InstanceDefinitions.Add(name, "Almond clean block (native parts)", Point3d.Origin, geoms, attrs);
            else
            {
                defIndex = existing.Index;
                doc.InstanceDefinitions.ModifyGeometry(defIndex, geoms, attrs);
            }
            if (defIndex < 0) throw new Exception("Rhino refused the block definition " + name);
            doc.Strings.SetString("@@STORE@@", name, "@@BUILD@@");
            // nested definitions a previous plan made and this one no longer uses (Delete
            // refuses any that are still referenced)
            foreach (var old in doc.InstanceDefinitions.GetList(true))
                if (old.Name.StartsWith(name + "__") && !usedNested.Contains(old.Name))
                    doc.InstanceDefinitions.Delete(old.Index, false, true);
        }
        var definition = doc.InstanceDefinitions.Find(name);

        int layerIndex = doc.Layers.FindByFullPath(@"@@LAYER@@", -1);
        if (layerIndex < 0) layerIndex = doc.Layers.Add(new Layer { Name = @"@@LAYER@@" });
        var ia = new ObjectAttributes { LayerIndex = layerIndex, Name = @"@@ASSET@@" };
        foreach (var kv in Meta) ia.SetUserString(kv.Key, kv.Value);
        @@PASSPORT@@
        var insert = new Point3d(@@X@@ * k, @@Y@@ * k, @@Z@@ * k);
        var id = doc.Objects.AddInstanceObject(definition.Index, Transform.Translation(insert - Point3d.Origin), ia);
        if (id == Guid.Empty) throw new Exception("Rhino refused the block instance");
        // measure unrotated (the size check compares the block's own extents), then rotate
        // the exploded parts' own extents (an instance's box can lag its definition's geometry)
        var bb = BoundingBox.Empty;
        RhinoObject[] parts; ObjectAttributes[] partAttrs; Transform[] partXf;
        ((InstanceObject)doc.Objects.FindId(id)).Explode(true, out parts, out partAttrs, out partXf);
        for (int i = 0; i < parts.Length; i++)
        {
            // GetBoundingBox(Transform) under-measures a revolve with arcs in its profile
            var moved = parts[i].Geometry.Duplicate();
            moved.Transform(partXf[i]);
            bb.Union(moved.GetBoundingBox(true));
        }
        if (Math.Abs(@@ROT@@) > 1e-9)
            doc.Objects.Transform(id, Transform.Rotation(RhinoMath.ToRadians(@@ROT@@), Vector3d.ZAxis, insert), true);
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        System.IO.File.WriteAllText(@"@@REPORT@@",
            "{\"instance\":\"" + id + "\",\"definition\":\"" + name + "\",\"reused\":" + (reused ? "true" : "false")
            + ",\"nested_definitions\":" + nested
            + ",\"subd_interpolation_fallbacks\":" + interpolationFallbacks
            + ",\"width\":" + ((bb.Max.X - bb.Min.X) / k).ToString("F1", inv)
            + ",\"depth\":" + ((bb.Max.Y - bb.Min.Y) / k).ToString("F1", inv)
            + ",\"height\":" + ((bb.Max.Z - bb.Min.Z) / k).ToString("F1", inv) + "}");
        doc.Views.Redraw();
        return new List<Guid>();
    }
}
"""


BUILD_STORE = "almond:clean_blocks"


def build_key(plan: dict) -> str:
    """What a placed definition was built from: the plan, the C# template, the plan version."""
    template = hashlib.sha256(_SCRIPT.encode("utf-8")).hexdigest()
    return hashlib.sha256(f"{plan['plan_sha256']}|{template}|{PLAN_VERSION}".encode()).hexdigest()


def placement_script(plan: dict, *, x_mm: float, y_mm: float, z_mm: float,
                     rotation_degrees: float, layer: str, report_path: str,
                     material: dict | None = None, material_name: str = "",
                     passport: dict | None = None, cage_path: str = "", scene_cs: str = "", helper: bool = True) -> str:
    """C# that builds (or reuses) the asset's native block and inserts one instance.

    ``scene_cs`` (scene_document.placement_cs) registers the instance ``id`` in a scene. It is added here and
    not in _SCRIPT, whose hash tells whether a block already in a document is up to date. Without ``helper`` the
    script leaves out the class scene_cs calls, for a caller that adds it once for several placements.

    The definition holds one closed box or cylinder polysurface per part on
    ALMOND-PARTS::<role> layers (shared by every block, so Make2D lineweights
    follow the role); repeated parts are one nested definition, instanced.
    A definition is reused when its build key (plan hash + this template + plan version,
    kept in the document string table) matches, otherwise rebuilt.
    The insertion point is the asset's bottom centre. A SubD plan's parts are rebuilt
    from the quad cages in ``cage_path`` (required for strategy "subd").
    """
    values = [x_mm, y_mm, z_mm, rotation_degrees]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
        raise ValueError("Placement values must be finite numbers")
    if not plan.get("eligible"):
        raise ValueError(f"{plan.get('asset_id')} has no eligible clean-block plan: {plan.get('reason')}")
    if plan.get("strategy") in ("subd", "mixed"):
        if not cage_path or not Path(cage_path).is_file():
            raise ValueError(f"{plan.get('asset_id')} is a SubD plan and needs its cage file")
        if hashlib.sha256(Path(cage_path).read_bytes()).hexdigest() != plan.get("cage_sha256"):
            raise ValueError(f"The cage file for {plan.get('asset_id')} does not match its plan; rebuild it")
        unknown = [p["role"] for p in plan.get("subd_parts", []) if p["role"] not in ROLE_STYLE]
        if unknown:
            raise ValueError(f"Unknown part role {unknown[0]}")
    else:
        cage_path = ""
    rows = []
    for group in plan["groups"]:
        if group["role"] not in ROLE_STYLE:
            raise ValueError(f"Unknown part role {group['role']}")
        frames = []
        for member in group["members"]:
            frames.extend(member["center"] + member["x_axis"] + member["y_axis"])
        sx, sy, sz = (float(v) for v in group["size_mm"])
        shape = group.get("shape", "box")
        if shape not in ("box", "cylinder", "revolve", "turned", "pipe", "extrude"):
            raise ValueError(f"Unknown part shape {shape}")
        if shape == "extrude":
            profile = [float(len(group["loops"]))]
            for loop in group["loops"]:
                profile += [float(len(loop)), *(float(v) for corner in loop for v in corner)]
        else:
            profile = [float(v) for pt in group.get("profile", group.get("path", [])) for v in pt]
        if shape == "pipe":
            sy = sz = 2 * float(group["radius"])
        rows.append('new object[] { "%s", "%s", %r, %r, %r, new double[] { %s }, new double[] { %s } }'
                    % (group["role"], shape, sx, sy, sz, ", ".join(repr(float(v)) for v in frames),
                       ", ".join(repr(v) for v in profile)))
    colors = ",\n        ".join('{ "%s", new int[] { %d, %d, %d } }' % (role, *rgb)
                                for role, (rgb, _) in ROLE_STYLE.items())
    weights = ",\n        ".join('{ "%s", %r }' % (role, w) for role, (_, w) in ROLE_STYLE.items())
    asset_id = plan["asset_id"]
    meta = {
        "almond:asset_id": asset_id,
        "almond:geometry": {"subd": "native_subd_block", "mixed": "native_polysurface_and_subd_block"}.get(
            plan.get("strategy"), "native_polysurface_block"),
        "almond:block_strategy": plan["strategy"],
        "almond:plan_sha256": plan["plan_sha256"],
        "almond:block_build": build_key(plan),
        "almond:source_sha256": plan["source_sha256"],
        "almond:deviation_mm": json.dumps(plan["deviation"], sort_keys=True),
        "almond:anchor": "bottom_center",
        "almond:units": "mm",
    }
    meta_rows = ",\n        ".join('{ @"%s", @"%s" }' % (_cs(k), _cs(v)) for k, v in meta.items())
    if material:
        r, g, b = (int(v) for v in material["base_color"])
        material_body = f"""int index = doc.Materials.Find(@"{_cs(material_name)}", true);
        if (index >= 0) return index;
        var m = new Material {{ Name = @"{_cs(material_name)}",
            DiffuseColor = System.Drawing.Color.FromArgb({r}, {g}, {b}),
            Transparency = 1.0 - {float(material.get("opacity", 1.0))!r} }};
        m.ToPhysicallyBased();
        if (m.PhysicallyBased != null)
        {{
            m.PhysicallyBased.BaseColor = new Color4f({r} / 255f, {g} / 255f, {b} / 255f, 1f);
            m.PhysicallyBased.Metallic = {float(material.get("metallic", 0.0))!r};
            m.PhysicallyBased.Roughness = {float(material.get("roughness", 0.5))!r};
        }}
        return doc.Materials.Add(m);"""
    else:
        material_body = "return -1;"
    passport_stamp = ""
    if passport:
        passport_stamp = f'ia.SetUserString("almond:passport", @"{_cs(json.dumps(passport, ensure_ascii=True))}");'
    script = _SCRIPT
    for key, value in {
        "@@GROUPS@@": ",\n        ".join(rows), "@@COLORS@@": colors, "@@WEIGHTS@@": weights,
        "@@META@@": meta_rows, "@@ROOT@@": PART_LAYER_ROOT, "@@MATERIAL@@": material_body,
        "@@NAME@@": _cs(definition_name(asset_id)), "@@LAYER@@": _cs(layer), "@@ASSET@@": _cs(asset_id),
        "@@PASSPORT@@": passport_stamp, "@@X@@": repr(float(x_mm)), "@@Y@@": repr(float(y_mm)),
        "@@Z@@": repr(float(z_mm)), "@@ROT@@": repr(float(rotation_degrees)), "@@REPORT@@": _cs(report_path),
        "@@CAGE@@": _cs(cage_path), "@@HARD@@": "true" if (plan.get("subd") or {}).get("hard_edges") else "false",
        "@@STORE@@": BUILD_STORE, "@@BUILD@@": build_key(plan),
    }.items():
        script = script.replace(key, value)
    if scene_cs:
        from almond_mcp.scene_document import HELPER_CS
        placed = "        var inv = System.Globalization.CultureInfo.InvariantCulture;\n        System.IO.File.WriteAllText("
        if script.count(placed) != 1:
            raise ValueError("The block script has no single place to register the instance")
        script = script.replace(placed, f"        {scene_cs}\n{placed}") + (HELPER_CS if helper else "")
    return script


def placement_class(name: str, plan: dict, **placement) -> str:
    """The same placement as a static class ``name`` with Place(doc), to be one step of a larger script: without
    the using lines, and with no method called Run, which is what the bridge looks for."""
    _, head, body = placement_script(plan, **placement, helper=False).partition("public class Script")
    run = "public static List<Guid> Run(RhinoDoc doc)"
    if not head or body.count(run) != 1:
        raise ValueError("The block script has no single entry point")
    return f"public static class {name}{body.replace(run, 'public static List<Guid> Place(RhinoDoc doc)')}"


# --- SubD strategy (Rhino-assisted build) -------------------------------------
#
# Upholstery and other soft parts are not boxes. For assets whose offline plan fails,
# tools/build_clean_blocks.py --subd keeps the primitives of the parts that do fit and
# asks Rhino to QuadRemesh the rest and make interpolated SubDs (the limit surface passes
# through the quad mesh vertices, so it does not shrink). The quad meshes ("cages") are
# stored as text files next to the plans; place_clean_block rebuilds the same SubDs.

SUBD_CATEGORIES = {"seating", "bed", "textile", "table", "storage", "sanitary", "landscape", "lighting"}
SUBD_EDGES_MM = (30.0, 22.0)  # tried in order, finer if the coarser fit misses the gates
MAX_SUBD_PARTS = 30
SUBD_DIR = "clean_blocks"


def write_subd_input(path: Path, parts: list[np.ndarray], context: np.ndarray) -> None:
    """Triangles for Rhino: ``M <n>`` + n rows of 9 coordinates per part to fit, then
    ``A <n>`` + every kept triangle of the asset (for the SubD -> mesh check)."""
    rows = []
    blocks = [("M", tris) for tris in parts] + [("A", context)]  # by position: a part may be the context itself
    for label, tris in blocks:
        rows.append(f"{label} {len(tris)}")
        rows += [" ".join(f"{v:.3f}" for v in t.ravel()) for t in np.asarray(tris, dtype=float)]
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


def subd_fit_script(input_path: str, edge_mm: float, hard_edges: bool, out_path: str,
                    wrap_mm: float = 0.0, max_quads: int = 2000) -> str:
    """C# that fits one interpolated SubD per part in ``input_path`` (see write_subd_input)
    and writes cages + deviations to ``out_path``.

    Output (text): ``P part <closed> <interpolated> <nv> <nf> <to_p95> <to_max> <back_p95> <back_max>``
    per part, then nv lines ``x y z`` (mm, asset frame) and nf lines of 3 or 4 vertex
    indices (``F <reason>`` for a part that could not be fitted); finally ``D <n_to> <n_back>``
    and the raw mesh->SubD and SubD->asset distances, one per line, for the asset-level gates.

    With ``wrap_mm`` > 0 each part is first ShrinkWrapped at that edge length: a watertight
    mesh around fragmented, thin or open geometry, which QuadRemesh can then handle. The
    gates still measure against the original part.
    """
    if not (isinstance(edge_mm, (int, float)) and math.isfinite(edge_mm) and edge_mm > 0):
        raise ValueError("edge must be a positive number")
    return r"""
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Rhino;
using Rhino.Geometry;

public class Script
{
    static Mesh ReadMesh(string[] lines, ref int li, int n)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        var m = new Mesh();
        for (int i = 0; i < n; i++)
        {
            var t = lines[li++].Split(' ').Select(v => double.Parse(v, inv)).ToArray();
            int a = m.Vertices.Add(t[0], t[1], t[2]), b = m.Vertices.Add(t[3], t[4], t[5]), c = m.Vertices.Add(t[6], t[7], t[8]);
            m.Faces.AddFace(a, b, c);
        }
        m.Vertices.CombineIdentical(true, true);
        m.Weld(Math.PI);
        m.Faces.CullDegenerateFaces();
        m.Compact();
        m.Normals.ComputeNormals();
        return m;
    }

    public static List<Guid> Run(RhinoDoc doc)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        var lines = System.IO.File.ReadAllLines(@"@@IN@@");
        var parts = new List<Mesh>(); Mesh all = null;
        int li = 0;
        while (li < lines.Length)
        {
            var head = lines[li++].Split(' ');
            if (head.Length < 2) continue;
            var m = ReadMesh(lines, ref li, int.Parse(head[1]));
            if (head[0] == "A") all = m; else parts.Add(m);
        }
        var text = new StringBuilder();
        var allTo = new List<double>(); var allBack = new List<double>();
        foreach (var original in parts)
        {
            var part = original;
            if (@@WRAP@@ > 0)
            {
                var wp = new ShrinkWrapParameters { TargetEdgeLength = @@WRAP@@, Offset = 0, SmoothingIterations = 1,
                    FillHolesInInputObjects = true, PolygonOptimization = 0 };
                var inflate = typeof(ShrinkWrapParameters).GetProperty("InflateVerticesAndPoints");  // Rhino 8.3+
                if (inflate != null) { object boxed = wp; inflate.SetValue(boxed, false); wp = (ShrinkWrapParameters)boxed; }
                Mesh wrapped = null;
                try { wrapped = original.ShrinkWrap(wp); } catch { }
                if (wrapped == null || wrapped.Faces.Count == 0) { text.AppendLine("F wrap"); continue; }
                part = wrapped;
            }
            double area = AreaMassProperties.Compute(part).Area;
            int target = (int)Math.Max(24, Math.Min(@@MAXQ@@, area / (@@EDGE@@ * @@EDGE@@)));
            var qp = new QuadRemeshParameters { TargetQuadCount = target, AdaptiveSize = 0,
                AdaptiveQuadCount = false, DetectHardEdges = @@HARD@@ };
            Mesh q = null;
            try { q = part.QuadRemesh(qp); } catch { }
            if (q == null || q.Faces.Count == 0) { text.AppendLine("F remesh"); continue; }
            // Hard edges become SubD creases along the remesh's unwelded edges. On a textured
            // surface (woven webbing) the remesher splits along every fold of the texture, so
            // weld edges whose faces meet at under 30 degrees: real corners stay creased.
            if (@@HARD@@) q.Weld(RhinoMath.ToRadians(30.0));
            var opts = @@HARD@@ ? SubDCreationOptions.InteriorCreases : SubDCreationOptions.Smooth;
            opts.InterpolateMeshVertices = true;
            var sd = SubD.CreateFromMesh(q, opts);
            bool interpolated = true;
            var room = original.GetBoundingBox(true); room.Inflate(0.1 * room.Diagonal.Length);
            if (sd == null || !room.Contains(sd.GetBoundingBox(true).Min) || !room.Contains(sd.GetBoundingBox(true).Max))
            {
                opts.InterpolateMeshVertices = false;   // interpolation blew up: plain SubD of the cage
                sd = SubD.CreateFromMesh(q, opts);
                interpolated = false;
            }
            if (sd == null) { text.AppendLine("F subd"); continue; }
            var limit = Mesh.CreateFromSubD(sd, 3);
            var to = new List<double>();
            foreach (var p in original.Vertices.ToPoint3dArray()) to.Add(limit.ClosestPoint(p).DistanceTo(p));
            for (int fi = 0; fi < original.Faces.Count; fi++) { var c = original.Faces.GetFaceCenter(fi); to.Add(limit.ClosestPoint(c).DistanceTo(c)); }
            var back = new List<double>();
            foreach (var p in limit.Vertices.ToPoint3dArray()) back.Add(all.ClosestPoint(p).DistanceTo(p));
            allTo.AddRange(to); allBack.AddRange(back);
            var st = to.OrderBy(x => x).ToList(); var sb = back.OrderBy(x => x).ToList();
            text.AppendLine(string.Format(inv, "P part {0} {1} {2} {3} {4:F2} {5:F2} {6:F2} {7:F2}",
                original.IsClosed ? 1 : 0, interpolated ? 1 : 0, q.Vertices.Count, q.Faces.Count,
                st[(int)(0.95 * (st.Count - 1))], st.Last(), sb[(int)(0.95 * (sb.Count - 1))], sb.Last()));
            foreach (var v in q.Vertices)
                text.AppendLine(string.Format(inv, "{0:F3} {1:F3} {2:F3}", v.X, v.Y, v.Z));
            foreach (var f in q.Faces)
                text.AppendLine(f.IsQuad ? string.Format("{0} {1} {2} {3}", f.A, f.B, f.C, f.D)
                                         : string.Format("{0} {1} {2}", f.A, f.B, f.C));
        }
        text.AppendLine("D " + allTo.Count + " " + allBack.Count);
        foreach (var d in allTo) text.AppendLine(d.ToString("F2", inv));
        foreach (var d in allBack) text.AppendLine(d.ToString("F2", inv));
        System.IO.File.WriteAllText(@"@@OUT@@", text.ToString());
        return new List<Guid>();
    }
}
""".replace("@@IN@@", _cs(input_path)).replace("@@EDGE@@", repr(float(edge_mm))).replace(
        "@@HARD@@", "true" if hard_edges else "false").replace("@@OUT@@", _cs(out_path)).replace(
        "@@WRAP@@", repr(float(wrap_mm))).replace("@@MAXQ@@", str(int(max_quads)))


def parse_subd_result(text: str) -> tuple[list[dict], np.ndarray, np.ndarray, int]:
    """Parts (cage vertices/faces + stats), mesh->SubD and SubD->mesh distances, failed parts."""
    lines = text.splitlines()
    parts, failed, i = [], 0, 0
    to_mesh = from_mesh = np.zeros(0)
    while i < len(lines):
        head = lines[i].split()
        i += 1
        if not head:
            continue
        if head[0] == "F":
            failed += 1
        elif head[0] == "P":
            closed, interpolated, nv, nf = (int(v) for v in head[2:6])
            stats = [float(v) for v in head[6:10]]
            vertices = np.array([[float(v) for v in lines[i + k].split()] for k in range(nv)])
            faces = [[int(v) for v in lines[i + nv + k].split()] for k in range(nf)]
            i += nv + nf
            parts.append({"closed": bool(closed), "interpolated": bool(interpolated), "vertices": vertices,
                          "faces": faces, "to_p95": stats[0], "to_max": stats[1],
                          "back_p95": stats[2], "back_max": stats[3]})
        elif head[0] == "D":
            n_to, n_back = int(head[1]), int(head[2])
            values = np.array([float(v) for v in lines[i:i + n_to + n_back]])
            to_mesh, from_mesh = values[:n_to], values[n_to:]
            i += n_to + n_back
    return parts, to_mesh, from_mesh, failed


def cage_text(parts: list[dict], roles: list[str]) -> str:
    """The stored cage file: role, interpolation flag, then vertices and faces per part."""
    out = ["# Almond clean-block SubD cages: P <role> <interpolated> <n vertices> <n faces>, mm, bottom centre at origin"]
    for part, role in zip(parts, roles):
        out.append(f"P {role} {int(part['interpolated'])} {len(part['vertices'])} {len(part['faces'])}")
        out += [f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in part["vertices"]]
        out += [" ".join(str(v) for v in face) for face in part["faces"]]
    return "\n".join(out) + "\n"


def split_parts(glb_path: Path, units: str = "mm") -> dict:
    """Offline fit of every part, sorted into parts that pass with primitives and parts
    that need SubD (each judged on its own: coverage + primitive -> whole asset)."""
    loaded = _load_parts(glb_path, units)
    every = np.concatenate([t for _, t in loaded["kept"]]) if loaded["kept"] else np.zeros((0, 3, 3))
    passing, failing = [], []
    for points, tris in loaded["kept"]:
        fitted = fit_part(points, tris, context=every)
        pieces = [b for b, _, _ in fitted]
        back = np.concatenate([surface_to_mesh(primitive_samples(b), every) for b in pieces])
        if _passes(_cover(tris, pieces), back):
            passing.append({"pieces": pieces, "tris": tris, "points": [pts for _, pts, _ in fitted]})
        else:
            failing.append(tris)
    return {**loaded, "every": every, "passing": passing, "failing": failing}


def wrap_split(glb_path: Path, units: str = "mm") -> dict:
    """A split that sends the whole asset, fragments included, to Rhino as one part to ShrinkWrap."""
    loaded = _load_parts(glb_path, units)
    every = np.asarray(loaded["triangles"], dtype=float)
    return {**loaded, "kept_share": 1.0, "every": every, "passing": [], "failing": [every]}


def plan_with_subd(split: dict, asset_id: str, category: str, parts: list[dict], to_mesh: np.ndarray,
                   from_mesh: np.ndarray, failed: int, *, edge_mm: float, hard_edges: bool,
                   wrap_mm: float = 0.0) -> tuple[dict, str]:
    """A mixed plan: primitives for the parts that fit offline, SubD (from Rhino) for the rest.

    Judged by the same gates over every part: coverage and primitive -> mesh for the
    primitive parts, mesh -> SubD and SubD -> mesh for the SubD parts. Returns the
    plan and the cage file text.
    """
    boxes, owner = [], []
    for k, part in enumerate(split["passing"]):
        boxes += part["pieces"]
        owner += [k] * len(part["pieces"])
    every_points = [pts for part in split["passing"] for pts in part.get("points", [])]
    unique = drop_duplicates(boxes)
    points = [every_points[i] for i in unique] if len(every_points) == len(boxes) else []
    boxes, owner = [boxes[i] for i in unique], [owner[i] for i in unique]
    regularized = 0
    if boxes and points:
        boxes, regularized = regularize_checked(boxes, points, owner, [part["tris"] for part in split["passing"]],
                                                split["every"])
    subd_boxes = [fit_box(part["vertices"]) for part in parts]
    roles = classify(boxes + subd_boxes, split["height"], furniture=category in FURNITURE_CATEGORIES)
    box_roles, subd_roles = roles[:len(boxes)], roles[len(boxes):]
    text = cage_text(parts, subd_roles)
    plan = _base_plan(split, asset_id, category)
    plan["strategy"] = "mixed" if boxes else "subd"
    plan["regularized"] = regularized
    plan["subd"] = {"edge_mm": edge_mm, "hard_edges": hard_edges, "parts_failed": failed}
    if wrap_mm:
        plan["subd"]["shrinkwrap_mm"] = wrap_mm
    groups, order = _primitive_groups(boxes, box_roles) if boxes else ([], [])
    placed, placed_owner = as_placed(groups), [owner[i] for i in order]
    cover = [_cover(part["tris"], placed) for part in split["passing"]] if placed else []
    back_each = [surface_to_mesh(primitive_samples(p), split["every"]) for p in placed]
    back = [np.concatenate([back_each[i] for i, o in enumerate(placed_owner) if o == k] or [np.zeros(0)])
            for k in range(len(cover))]
    # each direction pooled over primitive and SubD parts, gated on its own; then each part
    to_block = np.concatenate(cover + [np.asarray(to_mesh, dtype=float)])
    to_surface = np.concatenate(back_each + [np.asarray(from_mesh, dtype=float)])
    reasons = []
    if not parts or not len(to_mesh) or not len(from_mesh):
        reasons.append("no SubD parts")
    if len(to_block) and len(to_surface):
        plan["deviation"] = {**_worst_summary(_summary(to_block), _summary(to_surface)),
                             "mesh_to_block": _summary(to_block), "block_to_mesh": _summary(to_surface),
                             "subd_mesh_to_surface": _summary(to_mesh) if len(to_mesh) else None,
                             "subd_surface_to_mesh": _summary(from_mesh) if len(from_mesh) else None}
    reasons += _direction_reasons(to_block, "mesh -> block") + _direction_reasons(to_surface, "block -> mesh")
    reasons += _part_reasons(list(zip(cover, back)), "primitive part")
    subd_misses = [k for k, p in enumerate(parts)
                   if max(p["to_p95"], p["back_p95"]) > MAX_P95_MM or max(p["to_max"], p["back_max"]) > MAX_DEVIATION_MM]
    if subd_misses:
        k = max(subd_misses, key=lambda k: max(parts[k]["to_p95"], parts[k]["back_p95"]))
        reasons.append(f"{len(subd_misses)} SubD part(s) miss the gates on their own (worst: SubD part {k + 1}, "
                       f"p95 {max(parts[k]['to_p95'], parts[k]['back_p95']):.2f} mm)")
    if failed:
        reasons.append(f"{failed} parts could not be remeshed")
    if split["kept_share"] < MIN_KEPT_AREA_SHARE:
        reasons.append(f"dropped fragments hold {1 - split['kept_share']:.1%} of the surface area")
    cage_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    plan.update({
        "eligible": not reasons, "reason": "; ".join(reasons) or f"passes all gates ({plan['strategy']})",
        "kept_area_share": round(split["kept_share"], 4), "dimensions_mm": _r(split["span"], 1),
        "groups": groups,
        "subd_parts": [{"role": r, "quads": len(p["faces"]), "closed": p["closed"],
                        "interpolated": p["interpolated"]} for p, r in zip(parts, subd_roles)],
        "cage_file": f"{SUBD_DIR}/{asset_id}.cage", "cage_sha256": cage_sha,
        "roles": {role: roles.count(role) for role in ROLES if role in roles},
    })
    plan["plan_sha256"] = hashlib.sha256((json.dumps(groups, sort_keys=True) + cage_sha
                                          + json.dumps(plan["subd"], sort_keys=True)).encode()).hexdigest()
    return plan, text
