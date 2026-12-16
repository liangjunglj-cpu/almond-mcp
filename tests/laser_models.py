"""Synthetic architecture models for the laser-cut tests and the nesting benchmark: solids as Rhino's
exporter (laser_cut.extract_script) writes them, with no Rhino.

``boolean_boxes`` is the faces of a union of axis-aligned boxes minus others (what BooleanUnion and
BooleanDifference leave): every face planar, coplanar neighbours merged, openings as inner loops.
``building`` puts one together: a multi-storey house booleaned into one polysurface with doors and
windows, a pitched roof and gables, a stair of stacked treads, a curved garden wall.
"""
from __future__ import annotations

import math
from itertools import count

import numpy as np
from shapely.geometry import box as _rect
from shapely.ops import unary_union

_ids = count(50_000)


def _guid() -> str:
    return f"00000000-0000-4000-8000-{next(_ids):012d}"


def _flat(points) -> list:
    return [float(c) for p in points for c in p]


def boolean_boxes(add, sub=(), name="", layer="Default") -> dict:
    """One closed polysurface: the union of the ``add`` boxes (x0, y0, z0, x1, y1, z1) minus the ``sub`` boxes."""
    boxes = list(add) + list(sub)
    axes = [np.array(sorted({float(b[a]) for b in boxes} | {float(b[a + 3]) for b in boxes})) for a in range(3)]
    centres = [(g[:-1] + g[1:]) / 2 for g in axes]
    cx, cy, cz = np.meshgrid(*centres, indexing="ij")

    def inside(b):
        return (cx > b[0]) & (cx < b[3]) & (cy > b[1]) & (cy < b[4]) & (cz > b[2]) & (cz < b[5])

    solid = np.zeros(cx.shape, dtype=bool)
    for b in add:
        solid |= inside(b)
    for b in sub:
        solid &= ~inside(b)
    sizes = [np.diff(g) for g in axes]
    volume = float((solid * sizes[0][:, None, None] * sizes[1][None, :, None] * sizes[2][None, None, :]).sum())
    faces = []
    for a in range(3):
        u, v = (a + 1) % 3, (a + 2) % 3
        padded = np.pad(solid, [(1, 1) if k == a else (0, 0) for k in range(3)])
        lo = np.take(padded, range(0, padded.shape[a] - 1), axis=a)
        hi = np.take(padded, range(1, padded.shape[a]), axis=a)
        for sign, mask in ((1.0, lo & ~hi), (-1.0, hi & ~lo)):
            for k in range(mask.shape[a]):
                plane = np.take(mask, k, axis=a)          # indexed by the other two axes in order
                if not plane.any():
                    continue
                other = [x for x in range(3) if x != a]
                rects = []
                for i, j in zip(*np.nonzero(plane)):
                    coords = {other[0]: (axes[other[0]][i], axes[other[0]][i + 1]),
                              other[1]: (axes[other[1]][j], axes[other[1]][j + 1])}
                    rects.append(_rect(coords[u][0], coords[v][0], coords[u][1], coords[v][1]))
                merged = unary_union(rects)
                polys = [merged] if merged.geom_type == "Polygon" else list(merged.geoms)
                w = axes[a][k]
                n = [0.0, 0.0, 0.0]
                n[a] = sign
                for poly in polys:
                    poly = poly.simplify(0)

                    def lift(ring):
                        out = []
                        for pu, pv in list(ring.coords)[:-1]:
                            p = [0.0, 0.0, 0.0]
                            p[a], p[u], p[v] = w, pu, pv
                            out.append(p)
                        return _flat(out)

                    faces.append({"planar": True, "n": n,
                                  "loops": [lift(poly.exterior)] + [lift(h) for h in poly.interiors]})
    return {"id": _guid(), "name": name, "layer": layer, "kind": "Brep", "closed": True, "volume_mm3": volume,
            "faces": faces}


def prism(outline, w0, w1, frame, name="", layer="Default") -> dict:
    """A board: ``outline`` in the plane of ``frame`` (rows u, v, n), extruded from w0 to w1 along n."""
    u, v, n = (np.asarray(r, dtype=float) for r in frame)
    ring = np.asarray(outline, dtype=float)
    if 0.5 * float(np.dot(ring[:, 0], np.roll(ring[:, 1], -1)) - np.dot(ring[:, 1], np.roll(ring[:, 0], -1))) < 0:
        ring = ring[::-1]

    def lift(points, w):
        return [(x * u + y * v + w * n).tolist() for x, y in points]

    faces = [{"planar": True, "n": n.tolist(), "loops": [_flat(lift(ring, w1))]},
             {"planar": True, "n": (-n).tolist(), "loops": [_flat(lift(ring, w0))]}]
    for p, q in zip(ring, np.roll(ring, -1, axis=0)):
        out = (q - p)[1] * u - (q - p)[0] * v
        faces.append({"planar": True, "n": (out / np.linalg.norm(out)).tolist(),
                      "loops": [_flat(lift([p, q], w0) + lift([q, p], w1))]})
    area = abs(0.5 * float(np.dot(ring[:, 0], np.roll(ring[:, 1], -1)) - np.dot(ring[:, 1], np.roll(ring[:, 0], -1))))
    return {"id": _guid(), "name": name, "layer": layer, "kind": "Brep", "closed": True,
            "volume_mm3": area * (w1 - w0), "faces": faces}


def arc_wall(cx, cy, z0, radius, thickness, degrees, height, start=0.0, name="curved wall", layer="Default") -> dict:
    """A wall curved in plan around (cx, cy), as two ruled faces and four flat ones."""
    angles = np.radians(np.linspace(start, start + degrees, 121))
    faces = []
    for r, sign in ((radius + thickness / 2, 1.0), (radius - thickness / 2, -1.0)):
        ring = [(cx + r * math.cos(a), cy + r * math.sin(a), z0) for a in angles] \
            + [(cx + r * math.cos(a), cy + r * math.sin(a), z0 + height) for a in angles[::-1]]
        grid = np.radians(np.linspace(start, start + degrees, 9)[1:-1])
        faces.append({
            "planar": False,
            "normals": [c for a in grid for _ in range(7) for c in (sign * math.cos(a), sign * math.sin(a), 0.0)],
            "iso_u": [c for a in angles for c in (cx + r * math.cos(a), cy + r * math.sin(a), z0 + height / 2)],
            "iso_v": [c for z in np.linspace(z0, z0 + height, 21)
                      for c in (cx + r * math.cos(angles[60]), cy + r * math.sin(angles[60]), z)],
            "loops": [_flat(ring)]})
    r0, r1 = radius - thickness / 2, radius + thickness / 2
    plan = [(cx + r1 * math.cos(a), cy + r1 * math.sin(a)) for a in angles] \
        + [(cx + r0 * math.cos(a), cy + r0 * math.sin(a)) for a in angles[::-1]]
    for z, nz in ((z0 + height, 1.0), (z0, -1.0)):
        faces.append({"planar": True, "n": [0, 0, nz], "loops": [_flat((x, y, z) for x, y in plan)]})
    for a, sign in ((angles[0], -1.0), (angles[-1], 1.0)):
        c, s = math.cos(a), math.sin(a)
        quad = [(cx + r0 * c, cy + r0 * s, z0), (cx + r1 * c, cy + r1 * s, z0),
                (cx + r1 * c, cy + r1 * s, z0 + height), (cx + r0 * c, cy + r0 * s, z0 + height)]
        faces.append({"planar": True, "n": [-sign * s, sign * c, 0], "loops": [_flat(quad)]})
    return {"id": _guid(), "name": name, "layer": layer, "kind": "Brep", "closed": True,
            "volume_mm3": math.radians(degrees) * radius * thickness * height, "faces": faces}


def house(x=0.0, y=0.0, storeys=2, width=12000.0, depth=8000.0, storey=3000.0, wall=200.0, slab=200.0,
          partition=100.0, name="house", layer="Model") -> list:
    """A multi-storey house booleaned into one polysurface (slabs, outer walls with doors and windows, an
    inner partition per storey), a pitched roof of two boards on two gables, and a stair of stacked treads."""
    X0, Y0, X1, Y1 = x, y, x + width, y + depth
    add, sub = [], []
    for k in range(storeys + 1):
        z = k * storey
        add.append((X0, Y0, z, X1, Y1, z + slab))                         # ground slab, floors and the top slab
        if k == storeys:
            break
        z0, z1 = z + slab, (k + 1) * storey
        add += [(X0, Y0, z0, X1, Y0 + wall, z1), (X0, Y1 - wall, z0, X1, Y1, z1),
                (X0, Y0, z0, X0 + wall, Y1, z1), (X1 - wall, Y0, z0, X1, Y1, z1)]
        add.append((X0 + 0.45 * width, Y0 + wall, z0, X0 + 0.45 * width + partition, Y1 - wall, z1))
        sill, head = z0 + 900, z0 + 2100
        for i in range(4):                                                 # windows front and back
            wx = X0 + width * (0.1 + 0.22 * i)
            sub.append((wx, Y0 - 1, sill, wx + 1200, Y0 + wall + 1, head))
            sub.append((wx, Y1 - wall - 1, sill, wx + 1200, Y1 + 1, head))
        for i in range(2):                                                 # windows at the ends
            wy = Y0 + depth * (0.2 + 0.4 * i)
            sub.append((X0 - 1, wy, sill, X0 + wall + 1, wy + 1000, head))
            sub.append((X1 - wall - 1, wy, sill, X1 + 1, wy + 1000, head))
        door = X0 + 0.6 * width if k == 0 else None
        if door:
            sub.append((door, Y0 - 1, z0, door + 1000, Y0 + wall + 1, z0 + 2100))
        sub.append((X0 + 0.45 * width - 1, Y0 + 0.5 * depth, z0, X0 + 0.45 * width + partition + 1,
                    Y0 + 0.5 * depth + 900, z0 + 2100))                    # a door in the partition
    solids = [boolean_boxes(add, sub, name=name, layer=layer)]
    top = storeys * storey + slab
    rise = 0.35 * depth
    pitch = math.atan2(rise, depth / 2)
    for side in (-1.0, 1.0):                                              # gables: a triangle on each end
        tri = [(Y0 + wall, top), (Y1 - wall, top), ((Y0 + Y1) / 2, top + rise - wall)]
        gx = X0 if side < 0 else X1 - wall
        frame = ((0, 1.0, 0), (0, 0, 1.0), (1.0, 0, 0))
        solids.append(prism(tri, gx, gx + wall, frame, name=f"{name} gable", layer=layer))
    run_ = math.hypot(depth / 2, rise) + 300
    c, s = math.cos(pitch), math.sin(pitch)
    ridge = np.array(((X0 + X1) / 2, (Y0 + Y1) / 2, top + rise))
    for side in (-1.0, 1.0):                                              # roof boards, eaves beyond the walls
        u = np.array((1.0 if side < 0 else -1.0, 0.0, 0.0))
        v = np.array((0.0, -side * c, s))                                 # up the slope towards the ridge
        n = np.cross(u, v)
        xs = sorted((float(u @ (X0 - 300, 0, 0)), float(u @ (X1 + 300, 0, 0))))
        y1 = float(v @ ridge)
        outline = [(xs[0], y1 - run_), (xs[1], y1 - run_), (xs[1], y1), (xs[0], y1)]
        w0 = float(n @ ridge)
        solids.append(prism(outline, w0, w0 + slab, (u, v, n), name=f"{name} roof", layer=f"{layer}::Roof"))
    tread, rise_t, width_t = 250.0, storey / 16, 1000.0                   # stacked treads, ground to first floor
    sx, sy = X0 + 0.5 * width + 200, Y0 + wall + 100
    for k in range(15):
        z = slab + k * rise_t
        solids.append(prism([(sx, sy + k * tread), (sx + width_t, sy + k * tread),
                             (sx + width_t, sy + k * tread + tread + 50), (sx, sy + k * tread + tread + 50)],
                            z, z + rise_t, ((1.0, 0, 0), (0, 1.0, 0), (0, 0, 1.0)), name=f"{name} tread {k + 1}",
                            layer=f"{layer}::Stair"))
    return solids


def site(houses=1, curved=True, layer="Model") -> list:
    """``houses`` houses in a row, and a curved garden wall."""
    solids = []
    for i in range(houses):
        solids += house(x=i * 14000.0, name=f"house {i + 1}", layer=layer)
    if curved:
        solids.append(arc_wall(6000.0, -2000.0, 0.0, 6000.0, 200.0, 70.0, 1800.0, start=200.0,
                               name="garden wall", layer=f"{layer}::Garden"))
    return solids
