"""Measure the cantilever armchair's three cushions from its mesh -> cantilever_cushions.json (run once).

    python tools/authored_blocks/extract_cushions.py

Each cushion is a closed part of the mesh. Seen square on to its own plane (x across, v along,
w out of it toward the sitter), its two faces are sampled on a coarse grid, made symmetrical in x.
"""
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from almond_mcp import clean_blocks as cb  # noqa: E402

# which way each cushion runs in the side view (y, z); the sitter is on the left of it
ALONG = {"seat": ((-455, 385), (147, 300)), "back": ((175, 275), (395, 770)), "head": ((372, 772), (425, 1000))}
ACROSS = (0.0, 0.42, 0.74, 0.93)            # share of the half width
STATIONS = (0.06, 0.16, 0.34, 0.5, 0.66, 0.84, 0.94)


def through(tris, origin, d):
    """Where a line crosses a surface (distances along d)."""
    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-9
    s = origin - tris[ok, 0]
    u = np.einsum("ij,ij->i", s, h[ok]) / det[ok]
    q = np.cross(s, e1[ok])
    v = q @ d / det[ok]
    t = np.einsum("ij,ij->i", e2[ok], q) / det[ok]
    return t[(u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)]


def main():
    kept = cb._load_parts(REPO / "GeneratedAssetfiles/models/gen-armchair-cantilever-bentwood-1.glb")["kept"]
    parts = sorted((t for _, t in kept), key=len, reverse=True)[3:]  # after the shell and the two loops
    out = {}
    for (name, (a, b)), tris in zip(ALONG.items(), parts):
        o, v = np.array([0, *a], float), np.array([0, b[0] - a[0], b[1] - a[1]], float)
        v /= np.linalg.norm(v)
        w = np.array([0, -v[2], v[1]])
        p = tris.reshape(-1, 3)
        lo, hi = float(((p - o) @ v).min()), float(((p - o) @ v).max())
        half = float(np.abs(p[:, 0]).max())
        top, bottom = [], []
        for f in STATIONS:
            rows = {}
            for k in ACROSS:
                hits = [through(tris, o + v * (lo + f * (hi - lo)) + np.array([sx * k * half, 0, 0]), w) for sx in (-1, 1)]
                hits = [h for h in hits if len(h) >= 2]
                rows[k] = (float(np.mean([h.max() for h in hits])), float(np.mean([h.min() for h in hits])))
            top.append([round(rows[k][0], 1) for k in ACROSS])
            bottom.append([round(rows[k][1], 1) for k in ACROSS])
        out[name] = {"origin": a, "along": [round(float(x), 5) for x in v[1:]], "from": round(lo, 1), "to": round(hi, 1), "half": round(half, 1),
                     "across": ACROSS, "stations": STATIONS, "top": top, "bottom": bottom}
        print(name, "v", round(lo), round(hi), "half", round(half), "centre top", [r[0] for r in top], "bottom", [r[0] for r in bottom])
    (Path(__file__).parent / "cantilever_cushions.json").write_text(json.dumps(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
