"""Ink: turns meshes into line drawings that are hidden by, and hide, the rest of the drawing.

Everything is projected in one-point perspective. A depth buffer holds the section model;
the figures and plants are drawn into it with a number per leaf or garment, and the lines are the borders between the numbers.
"""
import json, math, struct
import numpy as np
from numba import njit

CUT, EYE, DIST = 0, (0, 1600), 10000          # cut plane (y), eye (x, z) and its distance in front of the cut: set these before drawing


# ------------------------------------------------------------------------------------------------ meshes
def glb(path):
    """triangles of a GLB in millimetres, Z up, standing on z = 0, centred on x, y"""
    b = open(path, 'rb').read(); n = struct.unpack('<I', b[12:16])[0]; J = json.loads(b[20:20 + n]); B = b[20 + n + 8:]
    if any('draco' in x or 'meshopt' in x for x in J.get('extensionsRequired', [])): raise ValueError('compressed glb')
    def acc(i):
        a = J['accessors'][i]; v = J['bufferViews'][a['bufferView']]; t = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[a['componentType']]
        c = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[a['type']]; o = v.get('byteOffset', 0) + a.get('byteOffset', 0); st = v.get('byteStride', 0); sz = np.dtype(t).itemsize * c
        if st and st != sz: return np.stack([np.frombuffer(B, t, c, o + k * st) for k in range(a['count'])])
        return np.frombuffer(B, t, a['count'] * c, o).reshape(a['count'], c)
    out = []
    def walk(i, M):
        nd = J['nodes'][i]; T = np.eye(4)
        if 'matrix' in nd: T = np.array(nd['matrix']).reshape(4, 4).T
        else:
            if 'scale' in nd: T = np.diag(list(nd['scale']) + [1]) @ T
            if 'rotation' in nd:
                x, y, z, w = nd['rotation']; Q = np.eye(4); Q[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]; T = Q @ T
            if 'translation' in nd: T = T.copy(); T[:3, 3] += nd['translation']
        M = M @ T
        if 'mesh' in nd:
            for pr in J['meshes'][nd['mesh']]['primitives']:
                v = acc(pr['attributes']['POSITION']).astype(float); v = v @ M[:3, :3].T + M[:3, 3]; out.append(v[acc(pr['indices']).ravel().reshape(-1, 3)] if 'indices' in pr else v.reshape(-1, 3, 3))
        for c in nd.get('children', []): walk(c, M)
    for r in J['scenes'][J.get('scene', 0)]['nodes']: walk(r, np.eye(4))
    T = np.concatenate(out)[..., [0, 2, 1]] * np.array([1, -1, 1])
    lo, hi = T.reshape(-1, 3).min(0), T.reshape(-1, 3).max(0); return T - np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])


def place(T, x, y, z, rot=0, s=1):
    a = math.radians(rot); c, d = math.cos(a), math.sin(a); s = np.broadcast_to(np.array(s, float), (3,))
    T = T * s; return np.stack([T[..., 0] * c - T[..., 1] * d + x, T[..., 0] * d + T[..., 1] * c + y, T[..., 2] + z], -1)


# ------------------------------------------------------------------------------------------------ raster
@njit(cache=True)
def _raster(T, uid, Z, U, x0, z1, px, ex, ez, cut, D):
    H, W = Z.shape
    for t in range(T.shape[0]):
        sx0 = sx1 = sx2 = sy0 = sy1 = sy2 = w0 = w1 = w2 = 0.0; bad = False
        for j in range(3):
            d = T[t, j, 1] - cut + D
            if d < 2000: bad = True; break
            k = D / d; X = (ex + (T[t, j, 0] - ex) * k - x0) / px; Y = (z1 - (ez + (T[t, j, 2] - ez) * k)) / px
            if j == 0: sx0, sy0, w0 = X, Y, 1 / d
            elif j == 1: sx1, sy1, w1 = X, Y, 1 / d
            else: sx2, sy2, w2 = X, Y, 1 / d
        if bad: continue
        a = int(max(0, math.floor(min(sx0, sx1, sx2)))); b = int(min(W - 1, math.ceil(max(sx0, sx1, sx2))))
        c = int(max(0, math.floor(min(sy0, sy1, sy2)))); e = int(min(H - 1, math.ceil(max(sy0, sy1, sy2))))
        if a > b or c > e: continue
        ar = (sx1 - sx0) * (sy2 - sy0) - (sx2 - sx0) * (sy1 - sy0)
        if abs(ar) < 1e-9: continue
        for r in range(c, e + 1):
            py = r + .5
            for q in range(a, b + 1):
                qx = q + .5
                l1 = ((qx - sx0) * (sy2 - sy0) - (sx2 - sx0) * (py - sy0)) / ar; l2 = ((sx1 - sx0) * (py - sy0) - (qx - sx0) * (sy1 - sy0)) / ar; l0 = 1 - l1 - l2
                if l0 < 0 or l1 < 0 or l2 < 0: continue
                y = 1 / (l0 * w0 + l1 * w1 + l2 * w2) - D + cut
                if y >= cut and y < Z[r, q]:
                    Z[r, q] = y
                    if U.shape[0] > 1: U[r, q] = uid[t]


@njit(cache=True)
def _cracks(U, Z, S, obj, jump):
    """borders between numbers. U = numbers, Z = depth of the ink objects, S = depth of the model; returns vertex pairs and a label"""
    H, W = U.shape; cap = 1 << 20; A = np.empty(cap, np.int64); B = np.empty(cap, np.int64); L = np.empty(cap, np.int32); n = 0
    for r in range(H):
        for q in range(W):
            for o in range(2):
                r2, q2 = (r, q + 1) if o == 0 else (r + 1, q)
                if r2 >= H or q2 >= W: continue
                u = U[r, q]; v = U[r2, q2]
                if u == 0 and v == 0: continue
                vu = u > 0 and Z[r, q] < S[r, q]; vv = v > 0 and Z[r2, q2] < S[r2, q2]
                if not vu and not vv: continue
                lab = -1
                if vu and vv:
                    if u != v: near = u if Z[r, q] <= Z[r2, q2] else v; lab = obj[near] * 2 + (1 if obj[u] != obj[v] else 0)
                    elif abs(Z[r, q] - Z[r2, q2]) > jump[u]: lab = obj[u] * 2
                elif vu:
                    if S[r2, q2] > Z[r, q] - 40: lab = obj[u] * 2 + 1
                else:
                    if S[r, q] > Z[r2, q2] - 40: lab = obj[v] * 2 + 1
                if lab < 0: continue
                if n == cap:
                    A2 = np.empty(cap * 2, np.int64); B2 = np.empty(cap * 2, np.int64); L2 = np.empty(cap * 2, np.int32); A2[:n] = A; B2[:n] = B; L2[:n] = L; A, B, L = A2, B2, L2; cap *= 2
                if o == 0: A[n] = r * (W + 1) + q + 1; B[n] = (r + 1) * (W + 1) + q + 1
                else: A[n] = (r + 1) * (W + 1) + q; B[n] = (r + 1) * (W + 1) + q + 1
                L[n] = lab; n += 1
    return A[:n], B[:n], L[:n]


@njit(cache=True)
def _walk(a, b, start, inc, lab, nv):
    ne = a.shape[0]; used = np.zeros(ne, np.uint8); out = np.empty(ne * 2 + 4, np.int64); off = np.empty(ne + 1, np.int64); cl = np.empty(ne, np.int32); no = nc = 0
    for phase in range(2):
        for e0 in range(ne):
            if used[e0]: continue
            for side in range(2):
                if used[e0]: break
                v = a[e0] if side == 0 else b[e0]
                if phase == 0 and start[v + 1] - start[v] == 2: continue
                off[nc] = no; cl[nc] = lab[e0]; out[no] = v; no += 1; e = e0
                while True:
                    used[e] = 1; w = b[e] if a[e] == v else a[e]
                    if no >= out.shape[0]:
                        o2 = np.empty(no * 2, np.int64); o2[:no] = out; out = o2
                    out[no] = w; no += 1
                    if start[w + 1] - start[w] != 2: break
                    f = inc[start[w]]; f = inc[start[w] + 1] if f == e else f
                    if used[f] or lab[f] // 2 != lab[e] // 2 and phase == 0 and False: break
                    e = f; v = w
                nc += 1
    off[nc] = no; return out[:no], off[:nc + 1], cl[:nc]


@njit(cache=True)
def _smooth(x, y, it):
    n = x.shape[0]; cyc = n > 4 and x[0] == x[n - 1] and y[0] == y[n - 1]
    for _ in range(it):
        px, py = x.copy(), y.copy()
        for i in range(n):
            if i == 0 or i == n - 1:
                if not cyc: continue
                a, b = n - 2, 1
            else: a, b = i - 1, i + 1
            x[i] = .25 * px[a] + .5 * px[i] + .25 * px[b]; y[i] = .25 * py[a] + .5 * py[i] + .25 * py[b]
    return x, y


@njit(cache=True)
def _rdp(x, y, tol):
    n = x.shape[0]; keep = np.zeros(n, np.uint8); keep[0] = keep[n - 1] = 1
    if n > 4 and abs(x[0] - x[n - 1]) < 1e-9 and abs(y[0] - y[n - 1]) < 1e-9: keep[n // 2] = 1; st = [(0, n // 2), (n // 2, n - 1)]
    else: st = [(0, n - 1)]
    while len(st):
        i, j = st.pop()
        if j <= i + 1: continue
        dx, dy = x[j] - x[i], y[j] - y[i]; L = math.hypot(dx, dy) + 1e-12; m = -1; best = tol
        for k in range(i + 1, j):
            d = abs((x[k] - x[i]) * dy - (y[k] - y[i]) * dx) / L
            if d > best: best = d; m = k
        if m >= 0: keep[m] = 1; st.append((i, m)); st.append((m, j))
    return keep


def chains(A, B, L, W, smooth=4, tol=.3):
    """cracks -> smoothed polylines [(label, xy in pixels)]"""
    if len(A) == 0: return []
    K = int(L.max()) + 1; vs, inv = np.unique(np.concatenate([A * K + L, B * K + L]), return_inverse=True); vs = vs // K; n = len(A); a, b = inv[:n], inv[n:]; order = np.argsort(inv, kind='stable'); inc = order % n
    start = np.zeros(len(vs) + 1, np.int64); np.add.at(start, inv + 1, 1); start = np.cumsum(start)
    out, off, cl = _walk(a, b, start, inc, L, len(vs)); X = (vs % (W + 1)).astype(float); Y = (vs // (W + 1)).astype(float); res = []
    for i in range(len(cl)):
        s = out[off[i]:off[i + 1]]; x, y = X[s].copy(), Y[s].copy()
        if len(s) > 2: x, y = _smooth(x, y, smooth)
        k = _rdp(x, y, tol).astype(bool); res.append((int(cl[i]), np.stack([x[k], y[k]], 1)))
    return res


class Plate:
    """the whole sheet as pixels"""
    def __init__(self, x0, x1, z0, z1, px):
        self.x0, self.x1, self.z0, self.z1, self.px = x0, x1, z0, z1, px; H, W = int(round((z1 - z0) / px)), int(round((x1 - x0) / px))
        self.S = np.full((H, W), 1e9, np.float32); self.Z = np.full((H, W), 1e9, np.float32); self.U = np.zeros((H, W), np.int32)
        self.obj, self.jump, self.rows = [0], [1e9], [None]; self.dummy = np.zeros((1, 1), np.int32)
    def _go(self, T, uid, Z, U): _raster(T.astype(np.float64), uid, Z, U, self.x0, self.z1, self.px, EYE[0], EYE[1], CUT, DIST)
    def model(self, T): self._go(T, np.zeros(len(T), np.int32), self.S, self.dummy)
    def add(self, parts, row, jump=45):
        """parts = [(number of the part, triangles)] or triangles with an array of numbers; row = what the object is"""
        o = len(self.rows); self.rows.append(row)
        for key, T in parts:
            if len(T) == 0: continue
            if np.isscalar(key): u = len(self.obj); self.obj.append(o); self.jump.append(jump); self._go(T, np.full(len(T), u, np.int32), self.Z, self.U)
            else:
                k, inv = np.unique(key, return_inverse=True); u0 = len(self.obj); self.obj += [o] * len(k); self.jump += [jump] * len(k); self._go(T, (u0 + inv).astype(np.int32), self.Z, self.U)
        return o
    def lines(self, smooth=4, tol=.3):
        A, B, L = _cracks(self.U, self.Z, self.S, np.array(self.obj, np.int32), np.array(self.jump, np.float32)); self.ncracks = len(A)
        for lab, p in chains(A, B, L, self.U.shape[1], smooth, tol):
            yield self.rows[lab // 2], lab & 1, np.stack([self.x0 + p[:, 0] * self.px, self.z1 - p[:, 1] * self.px], 1)
    def at(self, X, Zz):
        r = np.clip(((self.z1 - Zz) / self.px).astype(int), 0, self.S.shape[0] - 1); q = np.clip(((X - self.x0) / self.px).astype(int), 0, self.S.shape[1] - 1); return r, q
