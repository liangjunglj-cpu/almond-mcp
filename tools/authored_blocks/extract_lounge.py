"""Measure the lounge chair's three padded bodies from its mesh -> lounge_chair.json (run once).

    python tools/authored_blocks/extract_lounge.py

Each body is cut by planes across its length; the outline of each cut is split at the widest
point (the plywood shell's rim) into the shell's outside and the cushion's face, made
symmetrical and resampled. chairs.py lofts those into SubD cages.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import shapely  # noqa: E402
from shapely.geometry import LineString, Polygon, box  # noqa: E402

from almond_mcp import drafting  # noqa: E402

# origin and end of each body's back line in the side view (y, z); the sitter is on its left;
# stations along it (share of its length); and how far forward of it to look
BODIES = {
    "seat": {"a": (-452, 260), "b": (142, 150), "depth": 215, "stations": [0.012, 0.05, 0.14, 0.27, 0.39, 0.48, 0.56, 0.64, 0.76, 0.87, 0.925, 0.962, 0.99],
             # cut off the arm pads and the shell's side ears, which are modelled separately (y, z)
             "under": [(-470, 425), (-300, 416), (-200, 398), (-150, 384), (-60, 372), (0, 366), (60, 345), (110, 318), (200, 230)],
             "half": 356},
    "back": {"a": (207, 224), "b": (347, 517), "depth": 178, "stations": [0.01, 0.04, 0.1, 0.25, 0.42, 0.6, 0.78, 0.9, 0.96], "half": 356,
             "cap": {0.04: 84, 0.1: 124}},  # below the arms: without the wing, which is modelled separately
    "head": {"a": (366, 540), "b": (447, 832), "depth": 190, "stations": [-0.03, 0.0, 0.08, 0.2, 0.36, 0.54, 0.72, 0.87, 0.94, 0.975], "half": 356},
}
N = 13  # points across


def section(tris, origin, normal):
    s = (tris - origin) @ normal
    m = (s.min(axis=1) < 0) & (s.max(axis=1) > 0)
    out = []
    for t, d in zip(tris[m], s[m]):
        p = [t[i] + (t[(i + 1) % 3] - t[i]) * d[i] / (d[i] - d[(i + 1) % 3]) for i in range(3) if d[i] * d[(i + 1) % 3] < 0]
        if len(p) == 2:
            out.append(p)
    return np.array(out)


def resample(pts, n):
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
    # closer together at the rims, where the section turns
    f = 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, n))
    f = 0.55 * f + 0.45 * np.linspace(0, 1, n)
    return np.column_stack([np.interp(f * s[-1], s, pts[:, k]) for k in range(2)])


def outline(lines):
    """The filled, symmetrical outline of a cut, sealing the mesh's tears (wider only if needed)."""
    for seal in (8, 13, 20, 30, 45):
        grown = shapely.union_all(shapely.buffer(lines, seal, quad_segs=4))
        big = max(getattr(grown, "geoms", [grown]), key=lambda g: Polygon(g.exterior).area)
        poly = Polygon(big.exterior).buffer(-seal)
        poly = poly.union(shapely.transform(poly, lambda p: p * [-1, 1])).buffer(-10).buffer(10)
        if poly.is_empty:
            continue
        poly = max(getattr(poly, "geoms", [poly]), key=lambda g: g.area)
        if poly.area > 12000 and poly.convex_hull.area < 1.25 * poly.area:
            return poly
    return None


def main():
    mesh = drafting.load_triangles(REPO / "GeneratedAssetfiles/models/gen-lounge-chair-leather-plywood-1.glb", "mm", "y")
    result = {}
    for name, body in BODIES.items():
        a, b = np.array([0, *body["a"]], float), np.array([0, *body["b"]], float)
        length = np.linalg.norm(b - a)
        v = (b - a) / length
        w = np.array([0, -v[2], v[1]])  # to the left of the back line: toward the sitter
        rows, kept = {"shell": [], "face": []}, []
        for f in body["stations"]:
            o = a + v * f * length
            seg = section(mesh, o, v)
            uv = np.stack([seg[:, :, 0], (seg - o) @ w], axis=2)
            keep = (np.abs(uv[:, :, 0]).max(1) < body["half"] + 6) & (uv[:, :, 1].min(1) > -14) & (uv[:, :, 1].max(1) < body["depth"])
            if "under" in body:
                yz = np.array(body["under"])
                keep &= (seg[:, :, 2] < np.interp(seg[:, :, 1], yz[:, 0], yz[:, 1])).all(axis=1)
            lines = shapely.linestrings(uv[keep])
            poly = outline(lines)
            if poly is None:
                print(name, f, "no closed outline: skipped")
                continue
            kept.append(f)
            if f in body.get("cap", {}):
                poly = poly.intersection(box(-400, -60, 400, body["cap"][f]))
            ring = np.array(poly.exterior.coords)[:-1]
            if not Polygon(ring).exterior.is_ccw:
                ring = ring[::-1]
            ring = np.array([Polygon(ring).exterior.interpolate(s).coords[0] for s in np.arange(0, Polygon(ring).exterior.length, 3)])
            # rims: the widest point each side (the upper one where the wall is upright)
            right = int(np.argmax(ring[:, 0] + 0.12 * ring[:, 1]))
            left = int(np.argmin(ring[:, 0] - 0.12 * ring[:, 1]))
            walk = lambda i, j: ring[i:j + 1] if i <= j else np.concatenate([ring[i:], ring[:j + 1]])
            face, shell = walk(right, left), walk(left, right)  # ccw: over the sitter's side, then round the back
            face, shell = resample(face[::-1], N), resample(shell, N)
            for key, pts in (("face", face), ("shell", shell)):  # exactly symmetrical
                pts = (pts + pts[::-1] * [-1, 1]) / 2
                rows[key].append([[round(float(x), 1), round(float(y), 1)] for x, y in pts])
            print(name, f, "rim", face[0].round(), "shell mid", shell[N // 2].round(), "face mid", face[N // 2].round(), "area", round(poly.area))
        result[name] = {"a": body["a"], "b": body["b"], "length": round(float(length), 2), "stations": kept, **rows}
    (Path(__file__).parent / "lounge_chair.json").write_text(json.dumps(result) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
