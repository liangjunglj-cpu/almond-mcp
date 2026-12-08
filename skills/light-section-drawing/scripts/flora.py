"""Trees, shrubs and grasses as small 3D models (millimetres, standing on z = 0). Every leaf has its own number, so ink.py
draws each one; with one number per twig the same tree becomes a pale outline for the background."""
import math
import numpy as np


def _norm(v): return v / (np.linalg.norm(v) + 1e-9)


def tubes(segs, n=7):
    """segments (a, b, ra, rb) -> triangles"""
    if not segs: return np.zeros((0, 3, 3))
    a = np.array([s[0] for s in segs]); b = np.array([s[1] for s in segs]); ra = np.array([s[2] for s in segs]); rb = np.array([s[3] for s in segs])
    d = b - a; d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-9; h = np.where(np.abs(d[:, 2:3]) < .9, np.array([[0, 0, 1.]]), np.array([[1., 0, 0]]))
    u = np.cross(d, h); u /= np.linalg.norm(u, axis=1, keepdims=True); v = np.cross(d, u); t = 2 * np.pi * np.arange(n + 1) / n
    ring = u[:, None] * np.cos(t)[None, :, None] + v[:, None] * np.sin(t)[None, :, None]
    A = a[:, None] + ring * ra[:, None, None]; B = b[:, None] + ring * rb[:, None, None]
    return np.concatenate([np.stack([A[:, :-1], B[:, :-1], B[:, 1:]], 2), np.stack([A[:, :-1], B[:, 1:], A[:, 1:]], 2)], 1).reshape(-1, 3, 3)


def leaves(pos, size, rng, aspect=.5, droop=.3, axis=None):
    """diamond leaves, random attitude; returns triangles and leaf index"""
    n = len(pos); pos = np.asarray(pos); d = rng.normal(size=(n, 3)); d[:, 2] -= droop
    if axis is not None: d = d * .55 + axis
    d /= np.linalg.norm(d, axis=1, keepdims=True); s = np.cross(d, rng.normal(size=(n, 3))); s /= np.linalg.norm(s, axis=1, keepdims=True)
    L = size * rng.uniform(.65, 1.25, (n, 1)); m1 = pos + d * L * .35; m2 = pos + d * L * .62; tip = pos + d * L; w = s * L * aspect / 2
    T = np.stack([np.stack([pos, m1 + w, m1 - w], 1), np.stack([m1 - w, m1 + w, m2 + w * .85], 1), np.stack([m1 - w, m2 + w * .85, m2 - w * .85], 1), np.stack([m2 - w * .85, m2 + w * .85, tip], 1)], 1)
    return T.reshape(-1, 3, 3), np.repeat(np.arange(n), 4)


def tree(H=9000, kind='broad', seed=0, leaf=150, dens=1.0, per='leaf'):
    """[(number or numbers, triangles)] - trunk and branches, then leaves"""
    rng = np.random.default_rng(seed); K = dict(
        broad=dict(clear=.24, spread=52, up=.16, ratio=.72, n=4, depth=5, r=.020, first=.42), lime=dict(clear=.22, spread=44, up=.24, ratio=.70, n=4, depth=5, r=.020, first=.40),
        birch=dict(clear=.28, spread=36, up=.30, ratio=.68, n=3, depth=5, r=.011, first=.34), poplar=dict(clear=.10, spread=20, up=.55, ratio=.66, n=4, depth=4, r=.014, first=.26),
        apple=dict(clear=.30, spread=62, up=.06, ratio=.74, n=4, depth=4, r=.026, first=.46), indoor=dict(clear=.40, spread=46, up=.26, ratio=.70, n=4, depth=5, r=.013, first=.34))[kind]
    segs, tips, twig = [], [], [0]
    def grow(p, d, L, r, k):
        steps = 4 if k < 2 else 3; l = L / steps; kids = []
        for i in range(steps):
            d = _norm(d + rng.normal(size=3) * (.07 if k == 0 else .17) + np.array([0, 0, K['up'] * (.5 if k else .25)])); q = p + d * l; r2 = r * (.90 if k == 0 else .80); segs.append((p, q, r, r2)); p, r = q, r2
            if k >= K['depth'] - 2:
                twig[0] += 1
                for _ in range(rng.poisson((3.2 if k == K['depth'] - 1 else 1.4) * dens * 2)): tips.append((p + rng.normal(size=3) * leaf * .85, twig[0]))
            if (k == 0 and i >= 1) or (k > 0 and i >= 1): kids.append((p.copy(), d.copy(), r))
        if k + 1 >= K['depth']: return
        spin = rng.uniform(0, 6.28)
        for p0, d0, r0 in kids:
            for j in range(max(1, K['n'] - 2 + (k == 0)) if p0 is not kids[-1][0] else K['n'] - 1 + (k == 0)):
                spin += 2.4; a = math.radians(K['spread'] * rng.uniform(.6, 1.25)); h = np.cross(d0, [0.3, .2, 1.]); h = _norm(h) if np.linalg.norm(h) > .1 else np.array([1., 0, 0]); w = np.cross(d0, h)
                grow(p0, _norm(d0 * math.cos(a) + (h * math.cos(spin) + w * math.sin(spin)) * math.sin(a)), L * K['ratio'] * rng.uniform(.75, 1.1), r0 * .66, k + 1)
    grow(np.zeros(3), np.array([0, 0, 1.]), H * K['first'], H * K['r'], 0)
    top = max(s[1][2] for s in segs); f = H / max(top, 1); segs = [(a * f, b * f, ra * f, rb * f) for a, b, ra, rb in segs]
    out = [(0, tubes(segs))]
    # root flare
    fl = H * K['r']; out[0] = (0, np.concatenate([out[0][1], tubes([(np.array([0, 0, 0.]), np.array([0, 0, H * .035]), fl * 1.7, fl)], 9)]))
    if tips:
        pos = np.array([t[0] for t in tips]) * np.array([1, 1, 1]) ; pos = pos * f if abs(f - 1) > .01 else pos
        T, idx = leaves(pos, leaf, rng); tw = np.array([t[1] for t in tips])
        out.append((idx + 1 if per == 'leaf' else tw[idx] + 1, T))
    return out


def shrub(R=600, H=900, n=420, leaf=95, seed=0, per='leaf'):
    rng = np.random.default_rng(seed); d = rng.normal(size=(n, 3)); d /= np.linalg.norm(d, axis=1, keepdims=True); d[:, 2] = np.abs(d[:, 2]); r = rng.uniform(.55, 1, (n, 1)) ** .5
    pos = d * r * np.array([R, R, H]) * (1 + .15 * np.sin(3 * np.arctan2(d[:, 1], d[:, 0]) + seed))[:, None]
    T, idx = leaves(pos, leaf, rng, .55, -.4, axis=d * .6); st = tubes([(np.array([0, 0, 0.]), p * .9, 8, 4) for p in pos[:26]], 4); return [(0, st), (idx + 1 if per == 'leaf' else idx // 6 + 1, T)]


def broadleaf(H=1200, n=13, seed=0, w=.30):
    """big-leaved house plant: arching stems, long leaves"""
    rng = np.random.default_rng(seed); segs, parts = [], []
    for i in range(n):
        a = i * 2.4 + rng.uniform(-.3, .3); out = np.array([math.cos(a), math.sin(a), 0]); reach = H * rng.uniform(.18, .5); top = H * rng.uniform(.45, 1); base = out * 25
        pts = [base + out * reach * t ** 1.5 + np.array([0, 0, top * (1.5 * t - .5 * t * t)]) for t in np.linspace(0, 1, 6)]; segs += [(pts[j], pts[j + 1], 9, 7) for j in range(5)]
        L = H * rng.uniform(.28, .42); d = _norm(out + np.array([0, 0, .35])); s = np.cross(d, [0, 0, 1]); s = _norm(s); N = 7
        mid = [pts[-1] + d * L * t + np.array([0, 0, -.5 * L * t * t]) for t in np.linspace(0, 1, N)]; wd = [L * w * math.sin(math.pi * t ** .8) ** .8 + 1 for t in np.linspace(0.02, .99, N)]
        for sgn, pid in ((1, 2 * i + 1), (-1, 2 * i + 2)):
            T = []
            for j in range(N - 1):
                A, B, C, D = mid[j], mid[j + 1], mid[j + 1] + sgn * s * wd[j + 1] + [0, 0, .25 * wd[j + 1]], mid[j] + sgn * s * wd[j] + [0, 0, .25 * wd[j]]; T += [[A, B, C], [A, C, D]]
            parts.append((pid, np.array(T)))
    return [(0, tubes(segs, 5))] + parts


def vine(L=1200, n=9, seed=0, width=500, leaf=80):
    """hanging plant: stems falling from z = 0"""
    rng = np.random.default_rng(seed); segs, pos = [], []
    for i in range(n):
        p = np.array([rng.uniform(-width / 2, width / 2), rng.uniform(-60, 60), 20.]); ln = L * rng.uniform(.35, 1); k = max(3, int(ln / 70)); d = np.array([rng.normal() * .3, -.5, .2])
        for j in range(k):
            d = _norm(d * .6 + np.array([rng.normal() * .25, rng.normal() * .1, -.75])); q = p + d * 70; segs.append((p, q, 5, 5)); p = q; pos += [p + rng.normal(size=3) * 25 for _ in range(2)]
    T, idx = leaves(pos, leaf, rng, .75, .8); return [(0, tubes(segs, 4)), (idx + 1, T)]


# -------------------------------------------------------------------- strokes: single ink lines in space
def tuft(x, y, z, h, rng, n=9, spread=.5, flower=0.):
    """grass blades as 3D polylines [(points, kind)]; kind 'b' blade, 'f' flower head"""
    out = []
    for _ in range(n):
        a = rng.uniform(0, 6.28); r = rng.uniform(0, .06) * h; l = h * rng.uniform(.55, 1.1); b = spread * rng.uniform(.2, 1); t = np.linspace(0, 1, 5)
        P = np.stack([x + math.cos(a) * (r + b * l * t ** 2), y + math.sin(a) * (r + b * l * t ** 2), z + l * (t - .35 * b * t ** 2)], 1); out.append((P, 'b'))
        if rng.random() < flower:
            q = 2 * np.pi * np.arange(8) / 7; R = h * rng.uniform(.045, .08); out.append((np.stack([P[-1, 0] + R * np.cos(q), np.full(8, P[-1, 1]), P[-1, 2] + R * .8 * np.sin(q)], 1), 'f'))
    return out
