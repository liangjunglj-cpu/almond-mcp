"""Author a clean block from exact parts: the plan, the SubD cages and a mesh come from one definition.

Units mm, Z up, front facing -Y, bottom centre at the origin. A definition adds parts to a
``Block``; the same parts then give

* ``plan()``      the place_clean_block plan (boxes, cylinders, revolves, pipes, extrusions);
* ``cage()``      the SubD control cages (Catmull-Clark: Rhino's plain SubD of the cage);
* ``triangles()`` a tessellation, for the library GLB and for measuring against a source mesh.

Curved outlines are polygons with a fillet radius per corner, ``(x, y, r)``, so Rhino gets true
lines and arcs.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from almond_mcp import clean_blocks as cb

X, Y, Z = np.eye(3)
AXES = {"x": X, "y": Y, "z": Z}
# (local x, local y) of a profile plane, named by the direction it is extruded along
PLANES = {"x": (Y, Z), "y": (-X, Z), "z": (X, Y)}  # local x cross local y = the extrusion direction


# --- 2D outlines: polygons with filleted corners -------------------------------------------

def rect(w: float, h: float, r: float = 0.0, cx: float = 0.0, cy: float = 0.0) -> list[tuple]:
    return [(cx - w / 2, cy - h / 2, r), (cx + w / 2, cy - h / 2, r),
            (cx + w / 2, cy + h / 2, r), (cx - w / 2, cy + h / 2, r)]


def fillet_points(loop: list[tuple], chord: float = 0.15) -> np.ndarray:
    """A closed filleted polygon as points (not repeated at the end), arcs within ``chord`` mm."""
    pts = np.array([(p[0], p[1]) for p in loop], dtype=float)
    radii = [float(p[2]) if len(p) > 2 else 0.0 for p in loop]
    out = []
    for i, r in enumerate(radii):
        out += _corner(pts[i - 1], pts[i], pts[(i + 1) % len(pts)], r, chord)
    return np.array(out)


def path_points(path: list[tuple], chord: float = 0.15) -> np.ndarray:
    """An open filleted path as points, its two ends included."""
    pts = np.array([(p[0], p[1]) for p in path], dtype=float)
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        out += _corner(pts[i - 1], pts[i], pts[i + 1], float(path[i][2]) if len(path[i]) > 2 else 0.0, chord)
    return np.array([*out, pts[-1]])


def along(points: np.ndarray, shares) -> np.ndarray:
    """Points at the given shares of a polyline's length."""
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
    return np.column_stack([np.interp(np.asarray(shares) * s[-1], s, points[:, k]) for k in range(points.shape[1])])


def _corner(a, b, c, r, chord):
    u, v = (a - b) / np.linalg.norm(a - b), (c - b) / np.linalg.norm(c - b)
    turn = math.pi - math.acos(max(-1.0, min(1.0, float(u @ v))))
    if r <= 0 or turn < 1e-4:
        return [b]
    cut = r * math.tan(turn / 2)
    p, q = b + u * cut, b + v * cut
    bis = (u + v) / np.linalg.norm(u + v)
    centre = b + bis * r / math.cos(turn / 2)
    n = max(2, int(math.ceil(turn / (2 * math.acos(max(-1.0, 1 - min(chord / r, 1.0)))))))
    a0 = math.atan2(*(p - centre)[::-1])
    a1 = math.atan2(*(q - centre)[::-1])
    d = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    return [centre + r * np.array([math.cos(a0 + d * k / n), math.sin(a0 + d * k / n)]) for k in range(n + 1)]


def _offset(path: list[tuple], d: float, closed: bool) -> list[tuple]:
    """Mitre offset of a filleted path by ``d`` to its left; each radius follows its turn."""
    p = np.array([(v[0], v[1]) for v in path], dtype=float)
    r = [float(v[2]) if len(v) > 2 else 0.0 for v in path]
    n, out = len(p), []
    for i in range(n):
        before = p[i] - p[i - 1] if (closed or i > 0) else None
        after = p[(i + 1) % n] - p[i] if (closed or i < n - 1) else None
        dirs = [v / np.linalg.norm(v) for v in (before, after) if v is not None]
        normals = [np.array([-v[1], v[0]]) for v in dirs]
        if len(normals) == 1:
            out.append((*(p[i] + d * normals[0]), 0.0))
            continue
        m = normals[0] + normals[1]
        m /= np.linalg.norm(m)
        point = p[i] + m * d / float(m @ normals[0])
        left = dirs[0][0] * dirs[1][1] - dirs[0][1] * dirs[1][0] > 0  # a left turn tightens to the left
        out.append((*point, max(0.0, r[i] - d if left else r[i] + d) if r[i] > 0 else 0.0))
    return out


def strip(path: list[tuple], thickness: float, closed: bool = False, end_radius: float = 0.0) -> list[list[tuple]]:
    """Outline loops of a bent strip (laminated ply, flat bar) along a filleted centre line."""
    a, b = _offset(path, thickness / 2, closed), _offset(path, -thickness / 2, closed)
    if closed:
        area = lambda loop: abs(_area(np.array([v[:2] for v in loop])))
        return sorted([a, b], key=area, reverse=True)
    loop = a + b[::-1]
    for i in (0, len(a) - 1, len(a), len(loop) - 1):
        loop[i] = (*loop[i][:2], end_radius)
    return [loop]


def _area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)))


def triangulate(loops: list[np.ndarray]) -> np.ndarray:
    """Triangles (n, 3, 2) of a polygon with holes."""
    import shapely
    from shapely.geometry import Polygon

    poly = Polygon(loops[0], loops[1:])
    if not poly.is_valid:
        raise ValueError("outline crosses itself")
    tris = shapely.constrained_delaunay_triangles(poly).geoms
    return np.array([np.array(t.exterior.coords)[:3] for t in tris])


# --- SubD: Catmull-Clark, as Rhino evaluates a smooth SubD ------------------------------------

def soft_box(size, soft: float, crown=(0.0, 0.0, 0.0), divisions=(1, 1, 1)) -> tuple[np.ndarray, list]:
    """Control cage of a cushion: a box whose edges round over about ``soft`` mm. ``crown`` pushes
    the middle of the +/-x, y, z faces outward; ``divisions`` adds loops between the soft edges."""
    lines = []
    for s, n in zip(size, divisions):
        e = min(soft, s / 3)
        inner = np.linspace(-s / 2 + e, s / 2 - e, n + 1)
        lines.append(np.concatenate([[-s / 2], inner, [s / 2]]))
    nx, ny, nz = (len(v) for v in lines)
    index, verts = {}, []

    def vertex(i, j, k):
        if (i, j, k) not in index:
            p = np.array([lines[0][i], lines[1][j], lines[2][k]])
            ends = [(i, nx), (j, ny), (k, nz)]
            for axis, (m, n) in enumerate(ends):
                if m in (0, n - 1) and crown[axis]:
                    inside = all(0 < q < c - 1 for a, (q, c) in enumerate(ends) if a != axis)
                    if inside:
                        f = 1.0
                        for a, (q, c) in enumerate(ends):
                            if a != axis:
                                f *= 1 - (2 * lines[a][q] / size[a]) ** 2
                        p[axis] += math.copysign(crown[axis] * f, p[axis])
            index[(i, j, k)] = len(verts)
            verts.append(p)
        return index[(i, j, k)]

    quads = []
    for axis, (n, u, v) in enumerate(((nx, ny, nz), (ny, nz, nx), (nz, nx, ny))):
        for side in (0, n - 1):
            for a in range(u - 1):
                for b in range(v - 1):
                    ring = []
                    for da, db in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        ijk = [0, 0, 0]
                        ijk[axis], ijk[(axis + 1) % 3], ijk[(axis + 2) % 3] = side, a + da, b + db
                        ring.append(vertex(*ijk))
                    quads.append(ring if side else ring[::-1])
    return np.array(verts), quads


def sheet(top: np.ndarray, bottom: np.ndarray, mid=False) -> tuple[np.ndarray, list]:
    """Control cage of a padded sheet between two point grids (n, m, 3), its edges closed; with
    ``mid`` a ring halfway up the edge keeps a thick edge's face flat, or, as a function of the
    grid place (i, j) and the midpoint, puts the ring where a cushion's edge bulges to."""
    n, m = top.shape[:2]
    verts = [*top.reshape(-1, 3), *bottom.reshape(-1, 3)]
    t = lambda i, j: i * m + j
    b = lambda i, j: n * m + i * m + j
    quads = []
    for i in range(n - 1):
        for j in range(m - 1):
            quads.append([t(i, j), t(i + 1, j), t(i + 1, j + 1), t(i, j + 1)])
            quads.append([b(i, j), b(i, j + 1), b(i + 1, j + 1), b(i + 1, j)])
    ring = ([(i, 0) for i in range(n)] + [(n - 1, j) for j in range(1, m)]
            + [(i, m - 1) for i in range(n - 2, -1, -1)] + [(0, j) for j in range(m - 2, 0, -1)])
    half = {}
    if mid:
        for ij in ring:
            half[ij] = len(verts)
            halfway = (top[ij] + bottom[ij]) / 2
            verts.append(mid(*ij, halfway) if callable(mid) else halfway)
    for p, q in zip(ring, ring[1:] + ring[:1]):
        if mid:
            quads.append([t(*p), half[p], half[q], t(*q)])
            quads.append([half[p], b(*p), b(*q), half[q]])
        else:
            quads.append([t(*p), b(*p), b(*q), t(*q)])
    return np.array(verts), quads


def catmull_clark(verts: np.ndarray, faces: list, levels: int) -> tuple[np.ndarray, np.ndarray]:
    """Closed quad mesh refined ``levels`` times, then pushed to the limit surface."""
    v, f = np.asarray(verts, dtype=float), np.asarray(faces, dtype=int)
    for _ in range(levels):
        v, f = _refine(v, f)
    return _limit(v, f), f


def _edges(f):
    half = np.stack([f, np.roll(f, -1, axis=1)], axis=2).reshape(-1, 2)
    key = np.sort(half, axis=1)
    edges, inverse, count = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    if not (count == 2).all():
        raise ValueError("a SubD cage must be closed")
    return edges, inverse.reshape(len(f), 4)


def _refine(v, f):
    n = len(v)
    edges, fe = _edges(f)
    fp = v[f].mean(axis=1)
    esum = np.zeros((len(edges), 3))
    np.add.at(esum, fe.reshape(-1), np.repeat(fp, 4, axis=0))
    ep = (v[edges].sum(axis=1) + esum) / 4
    val = np.bincount(edges.reshape(-1), minlength=n).astype(float)
    fsum, msum = np.zeros((n, 3)), np.zeros((n, 3))
    np.add.at(fsum, f.reshape(-1), np.repeat(fp, 4, axis=0))
    mid = v[edges].mean(axis=1)
    np.add.at(msum, edges[:, 0], mid)
    np.add.at(msum, edges[:, 1], mid)
    vp = (fsum / val[:, None] + 2 * msum / val[:, None] + (val - 3)[:, None] * v) / val[:, None]
    a, b = n + len(fp), n
    quads = np.stack([np.stack([f[:, k], a + fe[:, k], b + np.arange(len(f)), a + fe[:, k - 1]], axis=1)
                      for k in range(4)], axis=1).reshape(-1, 4)
    return np.concatenate([vp, fp, ep]), quads


def _limit(v, f):
    """Limit positions: (n^2 v + 4 sum(edge neighbours) + sum(face-opposite)) / (n (n + 5))."""
    n = len(v)
    edges, _ = _edges(f)
    val = np.bincount(edges.reshape(-1), minlength=n).astype(float)
    nb, opp = np.zeros((n, 3)), np.zeros((n, 3))
    np.add.at(nb, edges[:, 0], v[edges[:, 1]])
    np.add.at(nb, edges[:, 1], v[edges[:, 0]])
    for k in range(4):
        np.add.at(opp, f[:, k], v[f[:, (k + 2) % 4]])
    return (val[:, None] ** 2 * v + 4 * nb + opp) / (val * (val + 5))[:, None]


# --- the block --------------------------------------------------------------------------------

def _unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def rotation(axis: str, degrees: float) -> np.ndarray:
    """Rows are the rotated x, y, z axes."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    x, y, z = AXES[axis]
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return (np.eye(3) + s * k + (1 - c) * k @ k).T


class Block:
    def __init__(self, asset_id: str, category: str = "", material: str = "wood-birch-ply"):
        self.asset_id, self.category, self.material = asset_id, category, material
        self.parts: list[dict] = []
        self.hollow_mesh = False  # the library mesh is a shell with faces inside it; the block is solid

    def _add(self, role, shape, size, centre, axes, material, **extra):
        if role not in cb.ROLE_STYLE:
            raise ValueError(f"unknown role {role}")
        self.parts.append({"role": role, "shape": shape, "size": [float(v) for v in size],
                           "center": np.asarray(centre, dtype=float), "axes": np.asarray(axes, dtype=float),
                           "material": material or self.material, **extra})

    def box(self, role, size, *centres, axes=None, material=None):
        for c in centres:
            self._add(role, "box", size, c, np.eye(3) if axes is None else axes, material)

    def cylinder(self, role, length, diameter, *centres, axis="z", material=None):
        x = _unit(AXES[axis] if isinstance(axis, str) else axis)
        y = _unit(np.cross(Z if abs(x[2]) < 0.9 else X, x))
        for c in centres:
            self._add(role, "cylinder", (length, diameter, diameter), c, (x, y, np.cross(x, y)), material)

    def revolve(self, role, profile, *bases, material=None):
        """``profile``: (height, radius) pairs turned about a vertical axis through each base point."""
        prof = [(float(a), float(r)) for a, r in profile]
        length = max(a for a, _ in prof) - min(a for a, _ in prof)
        d = 2 * max(r for _, r in prof)
        for c in bases:
            self._add(role, "revolve", (length, d, d), c, (Z, X, Y), material, profile=prof)

    def turned(self, role, outline, *bases, material=None):
        """A filleted outline, (height, radius, fillet) from the axis round to the axis again, turned about
        a vertical axis: like ``revolve``, with true arcs."""
        out = [(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0) for p in outline]
        pts = path_points(out)
        d = 2 * float(pts[:, 1].max())
        for b in bases:
            self._add(role, "turned", (float(np.ptp(pts[:, 0])), d, d), b, (Z, X, Y), material, outline=out)

    def pipe(self, role, path, diameter, material=None):
        path = [tuple(float(v) for v in p) for p in path]
        span = np.ptp(np.array(path), axis=0)
        self._add(role, "pipe", span + diameter, np.mean(path, axis=0), np.eye(3), material,
                  path=path, radius=diameter / 2)

    def extrude(self, role, loops, thickness, *origins, along="z", axes=None, material=None):
        """A filleted outline (loops[0], holes after it) extruded ``thickness`` mm, centred on each
        origin along ``along``; or in the plane of ``axes`` (its x and y rows)."""
        loops = [loops] if isinstance(loops[0][0], (int, float)) else loops
        loops = [[(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0) for p in loop] for loop in loops]
        x, y = PLANES[along] if axes is None else (_unit(axes[0]), _unit(axes[1]))
        pts = fillet_points(loops[0])
        for o in origins:
            self._add(role, "extrude", (*np.ptp(pts, axis=0), thickness), o, (x, y, np.cross(x, y)), material, loops=loops)

    def subd(self, role, cage, centre=(0, 0, 0), axes=None, material=None):
        verts, quads = cage
        verts = np.asarray(verts, dtype=float) @ (np.eye(3) if axes is None else np.asarray(axes)) + np.asarray(centre, dtype=float)
        # outward faces, whatever order the cage was listed in
        fan = np.array([[q[0], q[1], q[2]] for q in quads] + [[q[0], q[2], q[3]] for q in quads])
        t = verts[fan]
        if float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()) < 0:
            quads = [q[::-1] for q in quads]
        self._add(role, "subd", np.ptp(verts, axis=0), verts.mean(axis=0), np.eye(3), material, verts=verts, quads=quads)

    def mirror_x(self, start: int):
        """Repeat every part added since ``start`` mirrored in x."""
        flip = np.diag([-1.0, 1.0, 1.0])
        for p in self.parts[start:]:
            q = dict(p)
            q["center"] = p["center"] @ flip
            if p["shape"] == "subd":
                q["verts"], q["quads"] = p["verts"] @ flip, [f[::-1] for f in p["quads"]]
            elif p["shape"] == "pipe":
                q["path"] = [(-a, b, c) for a, b, c in p["path"]]
            else:  # mirror, then turn the local z round so the frame stays right-handed
                ax = p["axes"] @ flip
                q["axes"] = np.array([ax[0], ax[1], np.cross(ax[0], ax[1])])
            self.parts.append(q)

    # -- tessellation --
    def part_triangles(self, part: dict, fine: bool = False) -> np.ndarray:
        shape, (sx, sy, sz) = part["shape"], part["size"]
        if shape == "subd":
            v, f = catmull_clark(part["verts"], part["quads"], 3 if fine else 2)
            return np.concatenate([v[f[:, [0, 1, 2]]], v[f[:, [0, 2, 3]]]])
        if shape == "pipe":
            return _tube(np.array(part["path"]), part["radius"], 32 if fine else 16)
        if shape == "box":
            loops, t = [np.array([(-sx / 2, -sy / 2), (sx / 2, -sy / 2), (sx / 2, sy / 2), (-sx / 2, sy / 2)])], sz
            local = _prism(loops, t)
        elif shape == "extrude":
            local = _prism([fillet_points(l, 0.1 if fine else 0.4) for l in part["loops"]], sz)
        else:
            prof = {"cylinder": lambda: [(-sx / 2, 0), (-sx / 2, sy / 2), (sx / 2, sy / 2), (sx / 2, 0)],
                    "turned": lambda: path_points(part["outline"], 0.1 if fine else 0.4),
                    "revolve": lambda: part["profile"]}[shape]()
            local = _lathe(np.array(prof, dtype=float), 96 if fine else 40)
        return local @ part["axes"] + part["center"]

    def triangles(self, fine: bool = False) -> np.ndarray:
        return np.concatenate([self.part_triangles(p, fine) for p in self.parts])

    def by_material(self) -> dict[str, np.ndarray]:
        out: dict[str, list] = {}
        for p in self.parts:
            out.setdefault(p["material"], []).append(self.part_triangles(p))
        return {m: np.concatenate(t) for m, t in out.items()}

    # -- plan --
    def groups(self) -> list[dict]:
        groups: dict[str, dict] = {}
        for p in self.parts:
            if p["shape"] == "subd":
                continue
            g = {"role": p["role"], **({"shape": p["shape"]} if p["shape"] != "box" else {})}
            if p["shape"] == "revolve":
                g["profile"] = [cb._r(v, 2) for v in p["profile"]]
            elif p["shape"] == "turned":
                g["profile"] = [cb._r(v, 3) for v in p["outline"]]
            elif p["shape"] == "pipe":
                g["path"], g["radius"] = [cb._r(v, 2) for v in p["path"]], round(p["radius"], 2)
            elif p["shape"] == "extrude":
                g["loops"] = [[cb._r(v, 3) for v in loop] for loop in p["loops"]]
            g["size_mm"] = cb._r(p["size"], 2)
            member = {"center": cb._r(p["center"]), "x_axis": cb._r(p["axes"][0], 6), "y_axis": cb._r(p["axes"][1], 6)}
            groups.setdefault(json.dumps(g, sort_keys=True), {**g, "members": []})["members"].append(member)
        return list(groups.values())

    def cage(self) -> str:
        soft = [p for p in self.parts if p["shape"] == "subd"]
        return cb.cage_text([{"vertices": p["verts"], "faces": p["quads"], "interpolated": False} for p in soft],
                            [p["role"] for p in soft]) if soft else ""

    def plan(self, model: Path, deviation: dict, reasons: list[str], basis: str) -> dict:
        soft = [p for p in self.parts if p["shape"] == "subd"]
        groups, cage = self.groups(), self.cage()
        tris = self.triangles()
        shapes = [p["shape"] for p in self.parts]
        roles = [p["role"] for p in self.parts]
        plan = {
            "plan_version": cb.PLAN_VERSION, "asset_id": self.asset_id, "category": self.category,
            "strategy": "box" if not soft else "mixed" if groups else "subd",
            "authored": {"by": "tools/authored_blocks", "basis": basis},
            "source_sha256": hashlib.sha256(Path(model).read_bytes()).hexdigest(),
            "gates": {"max_p95_mm": cb.MAX_P95_MM, "max_deviation_mm": cb.MAX_DEVIATION_MM,
                      "applied": "each direction, on the block as placed"
                      + ("; mesh faces that no drawing shows left out" if self.hollow_mesh else "")},
            "fitter": cb.fitter_fingerprint(),
            "eligible": not reasons, "reason": "; ".join(reasons) or "passes all gates (authored)",
            "kept_area_share": 1.0, "deviation": deviation,
            "dimensions_mm": cb._r(np.ptp(tris.reshape(-1, 3), axis=0), 1), "groups": groups,
            "cylinders": shapes.count("cylinder"), "revolves": shapes.count("revolve") + shapes.count("turned"),
            "pipes": shapes.count("pipe"), "extrusions": shapes.count("extrude"),
            "roles": {r: roles.count(r) for r in cb.ROLES if r in roles},
        }
        seal = json.dumps(groups, sort_keys=True)
        if soft:
            plan["subd_parts"] = [{"role": p["role"], "quads": len(p["quads"]), "closed": True, "interpolated": False} for p in soft]
            plan["subd"] = {"hard_edges": False, "cage": "authored"}
            plan["cage_file"] = f"{cb.SUBD_DIR}/{self.asset_id}.cage"
            plan["cage_sha256"] = hashlib.sha256(cage.encode("utf-8")).hexdigest()
            seal += plan["cage_sha256"] + json.dumps(plan["subd"], sort_keys=True)
        plan["plan_sha256"] = hashlib.sha256(seal.encode()).hexdigest()
        return plan


def _prism(loops: list[np.ndarray], t: float) -> np.ndarray:
    cap = triangulate(loops)
    flip = [_area(c) < 0 for c in cap]
    cap = np.array([c[::-1] if f else c for c, f in zip(cap, flip)])
    z = np.full(cap.shape[:2] + (1,), t / 2)
    out = [np.concatenate([cap, z], axis=2), np.concatenate([cap, -z], axis=2)[:, ::-1]]
    for k, loop in enumerate(loops):
        p = loop if (_area(loop) > 0) == (k == 0) else loop[::-1]
        q = np.roll(p, -1, axis=0)
        lo, hi = -t / 2, t / 2
        col = lambda a, h: np.column_stack([a, np.full(len(a), h)])
        out.append(np.stack([col(p, lo), col(q, lo), col(q, hi)], axis=1))
        out.append(np.stack([col(p, lo), col(q, hi), col(p, hi)], axis=1))
    return np.concatenate(out)


def _lathe(prof: np.ndarray, n: int) -> np.ndarray:
    """(axial, radius) turned about local x."""
    a = np.linspace(0, 2 * math.pi, n + 1)
    ring = np.stack([np.column_stack([np.full(n + 1, x), r * np.cos(a), r * np.sin(a)]) for x, r in prof])
    p, q, r, s = ring[:-1, :-1], ring[:-1, 1:], ring[1:, 1:], ring[1:, :-1]
    tris = np.concatenate([np.stack([p, q, r], axis=2).reshape(-1, 3, 3), np.stack([p, r, s], axis=2).reshape(-1, 3, 3)])
    size = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    return tris[size > 1e-9]


def _tube(path: np.ndarray, radius: float, n: int) -> np.ndarray:
    """A round-ended tube along a polyline (parallel-transported rings)."""
    tangent = np.array([_unit(v) for v in np.gradient(path, axis=0)])
    side = _unit(np.cross(tangent[0], Z if abs(tangent[0][2]) < 0.9 else X))
    angle = np.linspace(0, 2 * math.pi, n + 1)
    rings = []

    def ring(centre, t, s, r):
        return centre + r * (np.outer(np.cos(angle), s) + np.outer(np.sin(angle), np.cross(t, s)))

    for k, (p, t) in enumerate(zip(path, tangent)):
        side = _unit(side - t * (side @ t))
        if k == 0:
            rings += [ring(p - t * radius * math.sin(a), t, side, max(radius * math.cos(a), 1e-6)) for a in np.linspace(math.pi / 2, 0, 5)[:-1]]
        rings.append(ring(p, t, side, radius))
        if k == len(path) - 1:
            rings += [ring(p + t * radius * math.sin(a), t, side, max(radius * math.cos(a), 1e-6)) for a in np.linspace(0, math.pi / 2, 5)[1:]]
    r = np.array(rings)
    p, q, u, w = r[:-1, :-1], r[:-1, 1:], r[1:, 1:], r[1:, :-1]
    return np.concatenate([np.stack([p, q, u], axis=2).reshape(-1, 3, 3), np.stack([p, u, w], axis=2).reshape(-1, 3, 3)])


# --- measuring against a source mesh ------------------------------------------------------------

def samples(triangles: np.ndarray, spacing: float = 8.0, limit: int = 16000) -> np.ndarray:
    """Points spread over a surface by area (plus every vertex, up to ``limit`` in all)."""
    rng = np.random.default_rng(7)
    e1, e2 = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    area = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
    n = int(min(limit // 2, max(2000, area.sum() / spacing ** 2)))
    k = rng.choice(len(triangles), n, p=area / area.sum())
    u, v = rng.random((2, n))
    over = u + v > 1
    u[over], v[over] = 1 - u[over], 1 - v[over]
    pts = triangles[k, 0] + u[:, None] * e1[k] + v[:, None] * e2[k]
    verts = np.unique(np.round(triangles.reshape(-1, 3), 2), axis=0)
    if len(verts) > limit - n:
        verts = verts[rng.choice(len(verts), limit - n, replace=False)]
    return np.concatenate([pts, verts])


SEARCH_MM = 45.0  # distances are exact up to here, well past the 25 mm gate


def inside(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Which points lie inside a closed surface (crossings of a ray, two of three directions agreeing)."""
    votes = np.zeros(len(points), dtype=int)
    lo, hi = triangles.reshape(-1, 3).min(axis=0), triangles.reshape(-1, 3).max(axis=0)
    near = np.flatnonzero(np.all((points > lo) & (points < hi), axis=1))
    for d in (_unit((0.31, 0.17, 0.93)), _unit((0.91, -0.27, 0.21)), _unit((-0.19, 0.95, 0.23))):
        e1, e2 = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        h = np.cross(d, e2)
        det = np.einsum("ij,ij->i", e1, h)
        ok = np.abs(det) > 1e-12
        t0, e1, e2, h, inv = triangles[ok, 0], e1[ok], e2[ok], h[ok], 1 / det[ok]
        for k in near:
            s = points[k] - t0
            u = inv * np.einsum("ij,ij->i", s, h)
            m = (u >= 0) & (u <= 1)
            r = np.cross(s[m], e1[m])
            v = inv[m] * (r @ d)
            dist = inv[m] * np.einsum("ij,ij->i", e2[m], r)
            votes[k] += int(((v >= 0) & (u[m] + v <= 1) & (dist > 1e-9)).sum()) % 2
    return votes >= 2


def patched(triangles: np.ndarray) -> np.ndarray:
    """The mesh with each tear (a closed loop of open edges) covered: by a fan from every corner,
    since a loop that folds over itself defeats a single fan, lapping a little past the edge."""
    v, index = np.unique(np.round(triangles.reshape(-1, 3), 2), axis=0, return_inverse=True)
    f = index.reshape(-1, 3)
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    _, inverse, count = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    after = {int(a): int(b) for a, b in edges[count[inverse.reshape(-1)] == 1]}
    fans = [triangles]
    while after:
        loop = [next(iter(after))]
        while loop[-1] in after:
            loop.append(after.pop(loop[-1]))
        if len(loop) > 3 and loop[-1] == loop[0]:
            p = v[loop]
            p = p + 0.05 * (p - p[:-1].mean(axis=0))
            fans += [np.stack([p[:-1], p[1:], np.broadcast_to(apex, p[1:].shape)], axis=1) for apex in p[:-1]]
    return np.concatenate(fans)


DRAWN_FROM = [X, -X, Y, -Y, Z, *(np.array([x, y, 0.8]) / math.sqrt(2.64) for x in (-1, 1) for y in (-1, 1))]


def seen(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Which points of a surface some drawing shows: the plan, an elevation or an axonometric."""
    t0, e1, e2 = triangles[:, 0], triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    out = np.zeros(len(points), dtype=bool)
    for d in DRAWN_FROM:
        h = np.cross(d, e2)
        det = np.einsum("ij,ij->i", e1, h)
        ok = np.abs(det) > 1e-9
        o, a, b, n, inv = t0[ok], e1[ok], e2[ok], h[ok], 1 / det[ok]
        for part in np.array_split(np.flatnonzero(~out), max(1, (~out).sum() // 500 + 1)):
            s = points[part][:, None] + 0.5 * d - o
            u = inv * np.einsum("pij,ij->pi", s, n)
            r = np.cross(s, a)
            v = inv * (r @ d)
            ahead = inv * np.einsum("pij,ij->pi", r, b) > 0
            out[part] = ~((u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & ahead).any(axis=1)
    return out


def visible_samples(block: Block, per_part: int = 900) -> tuple[np.ndarray, np.ndarray]:
    """Points on the block's outside (owner part per point): faces buried in another part, such as
    a cushion's underside, are in no drawing and are left out."""
    solids = [block.part_triangles(p) for p in block.parts]
    area = [0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() for t in solids]
    pts, owner = [], []
    for k, part in enumerate(block.parts):
        n = int(min(per_part, max(60, area[k] / 150)))
        s = samples(block.part_triangles(part, fine=True), limit=2 * n)[:n]
        pts.append(s)
        owner.append(np.full(len(s), k))
    pts, owner = np.concatenate(pts), np.concatenate(owner)
    buried = np.zeros(len(pts), dtype=bool)
    for k, solid in enumerate(solids):
        ask = np.flatnonzero(~buried & (owner != k))
        buried[ask[inside(pts[ask], solid)]] = True
    return pts[~buried], owner[~buried]


def measure(block: Block, mesh: np.ndarray) -> tuple[dict, list[str]]:
    """Deviation both ways and the reasons it misses the gates (the block's visible faces only)."""
    points = samples(mesh)
    if block.hollow_mesh:
        points = points[seen(points, patched(mesh))]
    a = cb.surface_to_mesh(points, block.triangles(fine=True), SEARCH_MM)
    outside = visible_samples(block)[0]
    if block.hollow_mesh:  # a shell may have no underside either
        outside = outside[seen(outside, block.triangles(fine=True))]
    b = cb.surface_to_mesh(outside, mesh, SEARCH_MM)
    deviation = {**cb._worst_summary(cb._summary(a), cb._summary(b)),
                 "mesh_to_block": cb._summary(a), "block_to_mesh": cb._summary(b)}
    return deviation, cb._direction_reasons(a, "mesh -> block") + cb._direction_reasons(b, "block -> mesh")


def centre(block: Block) -> Block:
    """Move the block so its bottom centre is the origin (the library's anchor)."""
    p = block.triangles(fine=True).reshape(-1, 3)
    lo, hi = p.min(axis=0), p.max(axis=0)
    move = -np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
    for part in block.parts:
        part["center"] = part["center"] + move
        if part["shape"] == "subd":
            part["verts"] = part["verts"] + move
        elif part["shape"] == "pipe":
            part["path"] = [tuple(np.array(q) + move) for q in part["path"]]
    return block
