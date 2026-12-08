"""Scale figures: posed, clothed bodies as small meshes (millimetres, facing -Y, feet at z = 0).

Each garment is a separate smooth solid, so the drawing gets the lines an ink figure has: hairline, collar, cuff,
hem, shoe - and the arm in front of the coat. Nothing is traced or downloaded.
"""
import math, random
import numpy as np
from skimage.measure import marching_cubes

SKIN, HAIR, TOP, LEGS, SHOE, BAG, COAT = range(1, 8)


def V(*a): return np.array(a, float)
def limb(side, flex, abd):
    """direction of a hanging limb lifted forward by flex and sideways by abd (degrees)"""
    f, a = math.radians(flex), math.radians(abd)
    d = V(side * math.sin(a), -math.sin(f) * math.cos(a), -math.cos(f) * math.cos(a)); return d / np.linalg.norm(d)


POSES = dict(
    # arm = (flex, abduct, elbow, inward), leg = (flex, abduct, knee)
    stand=dict(ra=(4, 9, 14, 4), la=(-4, 9, 18, 6), rl=(3, 3, 2), ll=(-5, 5, 4), lean=2),
    weight=dict(ra=(8, 16, 75, 45), la=(-6, 8, 12, 0), rl=(0, 2, 0), ll=(14, 9, 22), lean=0, tilt=4),
    hips=dict(ra=(-18, 42, 75, 60), la=(-4, 8, 15, 0), rl=(0, 5, 0), ll=(8, 8, 14), lean=-2, tilt=3),
    crossed=dict(ra=(22, 14, 92, 62), la=(26, 14, 84, 62), rl=(2, 4, 2), ll=(-2, 6, 4), lean=-2),
    phone=dict(ra=(28, 10, 95, 28), la=(6, 8, 12, 0), rl=(0, 3, 0), ll=(6, 6, 10), lean=5, nod=28),
    cup=dict(ra=(24, 14, 88, 20), la=(-3, 9, 20, 6), rl=(0, 4, 0), ll=(5, 6, 8), lean=2),
    talk=dict(ra=(35, 24, 70, 5), la=(12, 16, 50, 20), rl=(5, 4, 4), ll=(-6, 5, 2), lean=3),
    point=dict(ra=(80, 18, 8, 0), la=(0, 8, 14, 4), rl=(0, 4, 0), ll=(6, 6, 6), lean=2),
    wave=dict(ra=(120, 40, 45, -20), la=(0, 8, 14, 4), rl=(0, 4, 0), ll=(4, 5, 4), lean=-2),
    walk=dict(ra=(-24, 7, 22, 4), la=(26, 7, 30, 6), rl=(24, 2, 6), ll=(-20, 2, 24), lean=4),
    walk2=dict(ra=(22, 7, 34, 6), la=(-20, 8, 16, 4), rl=(-14, 2, 34), ll=(20, 2, 4), lean=4),
    walkbag=dict(ra=(6, 12, 4, 0), la=(24, 7, 34, 8), rl=(22, 2, 5), ll=(-18, 2, 22), lean=3, tilt=-2),
    run=dict(ra=(-42, 14, 85, 8), la=(48, 12, 85, 14), rl=(52, 3, 62), ll=(-30, 3, 48), lean=14),
    skip=dict(ra=(95, 45, 25, 0), la=(-30, 35, 30, 0), rl=(60, 5, 75), ll=(-6, 3, 8), lean=4),
    rail=dict(ra=(46, 14, 62, 26), la=(40, 16, 70, 30), rl=(-6, 4, 2), ll=(8, 6, 16), lean=22, nod=10),
    bend=dict(ra=(70, 14, 14, 10), la=(62, 12, 22, 12), rl=(12, 6, 18), ll=(4, 7, 14), lean=48, nod=-12),
    work=dict(ra=(44, 14, 46, 26), la=(50, 16, 40, 26), rl=(4, 5, 6), ll=(-8, 5, 4), lean=18, nod=20),
    reach=dict(ra=(150, 14, 10, 0), la=(30, 10, 60, 10), rl=(-4, 3, 2), ll=(6, 5, 10), lean=0, nod=-14),
    hold=dict(ra=(10, 30, 8, 0), la=(-4, 8, 14, 4), rl=(14, 3, 6), ll=(-12, 3, 14), lean=3, nod=8),
    sit=dict(ra=(34, 10, 62, 22), la=(30, 10, 70, 24), rl=(84, 8, 84), ll=(82, 9, 92), lean=4, seat=450),
    sit_eat=dict(ra=(44, 18, 78, 34), la=(42, 16, 66, 30), rl=(84, 7, 88), ll=(84, 8, 70), lean=16, nod=16, seat=450),
    sit_back=dict(ra=(14, 22, 48, 20), la=(38, 24, 30, 10), rl=(86, 8, 60), ll=(96, 6, 104), lean=-14, seat=440),
    sit_low=dict(ra=(30, 18, 60, 30), la=(34, 18, 62, 30), rl=(98, 12, 92), ll=(88, 12, 68), lean=-18, seat=380),
    read=dict(ra=(38, 14, 92, 24), la=(36, 14, 94, 26), rl=(86, 7, 82), ll=(100, 4, 100), lean=2, nod=26, seat=450),
    floor=dict(ra=(50, 22, 40, 20), la=(44, 24, 50, 24), rl=(70, 52, 118), ll=(72, 50, 120), lean=14, nod=18, seat=70),
    kneel=dict(ra=(56, 14, 34, 12), la=(62, 14, 26, 10), rl=(94, 10, 120), ll=(4, 6, 96), lean=16, nod=14),
    crouch=dict(ra=(64, 16, 30, 14), la=(58, 18, 44, 18), rl=(112, 18, 138), ll=(104, 20, 132), lean=26, nod=8),
    cycle=dict(ra=(64, 14, 12, 8), la=(62, 14, 14, 8), rl=(70, 5, 86), ll=(38, 5, 36), lean=24, nod=-12, seat=900),
)


class Solid:
    """a smooth union of round cones, ellipsoids and boxes"""
    def __init__(self, k): self.k, self.items = k, []
    def cone(self, a, b, ra, rb, sq=None): self.items.append(('c', np.array(a, float), np.array(b, float), ra, rb, sq)); return self
    def ball(self, c, r, R=None): self.items.append(('e', np.array(c, float), np.array(r, float), R)); return self
    def brick(self, c, h, r, R=None): self.items.append(('b', np.array(c, float), np.array(h, float), r, R)); return self
    def bounds(self):
        lo, hi = [], []
        for it in self.items:
            if it[0] == 'c':
                r = max(it[3], it[4]) * 1.5 + 30; lo += [np.minimum(it[1], it[2]) - r]; hi += [np.maximum(it[1], it[2]) + r]
            else:
                r = np.linalg.norm(it[2]) + 30; lo += [it[1] - r]; hi += [it[1] + r]
        return np.min(lo, 0), np.max(hi, 0)
    def field(self, P):
        out = None
        for it in self.items:
            if it[0] == 'c':
                _, a, b, ra, rb, sq = it; ab = b - a; t = np.clip(((P - a) @ ab) / (ab @ ab), 0, 1)
                q = P - (a + t[..., None] * ab)
                if sq is not None: q = q / np.array(sq)               # flattened cross-section, e.g. a chest wider than deep
                d = np.linalg.norm(q, axis=-1) - (ra + (rb - ra) * t)
            elif it[0] == 'e':
                q = P - it[1]
                if it[3] is not None: q = q @ it[3]
                m = np.linalg.norm(q / it[2], axis=-1); d = (m - 1) * it[2].min()
            else:
                q = P - it[1]
                if it[4] is not None: q = q @ it[4]
                w = np.abs(q) - it[2] + it[3]; d = np.linalg.norm(np.maximum(w, 0), axis=-1) + np.minimum(w.max(-1), 0) - it[3]
            if out is None: out = d
            else:
                h = np.maximum(self.k - np.abs(out - d), 0) / self.k; out = np.minimum(out, d) - h * h * self.k / 4
        return out
    def mesh(self, vox):
        lo, hi = self.bounds(); n = np.ceil((hi - lo) / vox).astype(int) + 2
        ax = [lo[i] + vox * np.arange(n[i]) for i in range(3)]
        F = self.field(np.stack(np.meshgrid(*ax, indexing='ij'), -1))
        if F.min() > 0 or F.max() < 0: return np.zeros((0, 3, 3))
        v, f, _, _ = marching_cubes(F.astype(np.float32), 0, spacing=(vox,) * 3); return (v + lo)[f]


def rotx(d): c, s = math.cos(math.radians(d)), math.sin(math.radians(d)); return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
def roty(d): c, s = math.cos(math.radians(d)), math.sin(math.radians(d)); return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def person(pose='stand', H=1720, sex='f', top='shirt', legs='trousers', hair='short', extra=(), seat=None, seed=0):
    """returns [(part id, triangles)]"""
    p = POSES[pose]; rnd = random.Random(seed); fem = sex == 'f'
    child = max(0., min(1., (1500 - H) / 500))                     # 0 grown-up ... 1 five years old
    u = H / 1720
    hd = u * (1 + .34 * child); tl = 505 * u * (1 - .02 * child); th, ca = 432 * u * (1 - .08 * child), 410 * u * (1 - .08 * child)
    ua, fa = 285 * u * (1 - .08 * child), 250 * u * (1 - .08 * child); sw = (152 if fem else 176) * u * (1 - .02 * child); hw = (92 if fem else 86) * u
    g = u * (1 + .10 * child)                                      # girth
    tilt = p.get('tilt', 0); hip = V(0, 0, 0)
    # legs first, then set the pelvis height so that the lower foot stands on the floor
    joints = {}
    for side, key in ((1, 'rl'), (-1, 'll')):
        f, a, k = p[key]; h0 = hip + V(side * hw, 0, 0); kn = h0 + limb(side, f, a) * th; an = kn + limb(side, f - k, a * .5) * ca
        joints[key] = (h0, kn, an, f - k)
    st = p.get('seat'); sole = 62 * g
    if st is not None: z0 = (seat if seat is not None else st * (1 if st > 100 and child < .3 else (u if st > 100 else 1))) + 78 * g
    else: z0 = -min(j[2][2] for j in joints.values()) + sole
    off = V(0, 0, z0); joints = {k: tuple(q + off if isinstance(q, np.ndarray) else q for q in j) for k, j in joints.items()}; hip = hip + off
    L = rotx(p['lean']) @ roty(tilt)
    up = lambda x, y, z: hip + L @ V(x, y, z)
    waist, chest, neck0 = up(0, 0, tl * .34), up(0, 2, tl * .72), up(0, 6 * u, tl * 1.0)
    HR = rotx(p['lean'] * .45 + p.get('nod', 0)); hc = neck0 + L @ V(0, -8 * u, 62 * u) + HR @ V(0, -16 * u, 92 * hd * .95)
    arms = {}
    for side, key in ((1, 'ra'), (-1, 'la')):
        f, a, e, inn = p[key]; sh = up(side * sw * .97, 4, tl * .885); el = sh + limb(side, f, a) * ua
        d = limb(side, f + e, a * .35); d = d + V(-side * math.sin(math.radians(inn)) * 1.0, 0, 0); d /= np.linalg.norm(d); wr = el + d * fa; arms[key] = (sh, el, wr, d)
    vox = 13 * max(.75, u); M = []

    # ---- skin: head, neck, hands (and what the clothes leave bare)
    sk = Solid(18 * u)
    sk.ball(hc, V(72, 90, 108) * hd, HR).ball(hc + HR @ V(0, -22, -52) * hd, V(54, 58, 58) * hd, HR).ball(hc + HR @ V(0, -92, -14) * hd, V(12, 17, 22) * hd, HR)
    sk.cone(neck0 - L @ V(0, 0, 30 * u), hc - HR @ V(0, -18 * hd, 60 * hd), 50 * g, 46 * g)
    for s_, k in ((1, 'ra'), (-1, 'la')):
        sh, el, wr, d = arms[k]; sk.cone(wr, wr + d * 62 * u, 25 * g, 30 * g, None).cone(wr + d * 55 * u, wr + d * 128 * u, 25 * g, 12 * g)
        if top in ('tee', 'dress', 'tank'): sk.cone(el, wr, 40 * g, 28 * g)
    bare = legs in ('skirt', 'shorts', 'dress')
    if bare:
        for k in ('rl', 'll'): h0, kn, an, _ = joints[k]; sk.cone(h0 + (kn - h0) * .6, kn, 64 * g, 55 * g).cone(kn, kn + (an - kn) * .35, 54 * g, 56 * g).cone(kn + (an - kn) * .35, an, 56 * g, 34 * g)
    M.append((SKIN, sk))

    # ---- hair
    h = Solid(20 * u); H_ = lambda x, y, z: hc + HR @ (V(x, y, z) * hd)
    if hair != 'bald':
        h.ball(H_(0, 14, 24), V(80, 92, 100) * hd, HR)
        if hair == 'short': h.ball(H_(0, -34, 72), V(66, 58, 36) * hd, HR)
        if hair == 'bob':
            for s_ in (-1, 1): h.ball(H_(s_ * 58, 14, -36), V(32, 70, 92) * hd, HR)
            h.ball(H_(0, 62, -40), V(70, 40, 84) * hd, HR).ball(H_(0, -36, 74), V(70, 52, 36) * hd, HR)
        if hair == 'long':
            for s_ in (-1, 1): h.cone(H_(s_ * 60, 6, 0), H_(s_ * 66, 22, -190), 34 * hd, 22 * hd)
            h.cone(H_(0, 60, 10), H_(0, 74, -250), 72 * hd, 46 * hd, (1.2, .6, 1)).ball(H_(0, -36, 74), V(70, 52, 36) * hd, HR)
        if hair == 'bun': h.ball(H_(0, 74, 92), V(44, 44, 40) * hd, HR).ball(H_(0, -32, 78), V(64, 50, 30) * hd, HR)
        if hair == 'tail': h.cone(H_(0, 92, 60), H_(0, 130, -120), 34 * hd, 14 * hd).ball(H_(0, -32, 78), V(64, 50, 30) * hd, HR)
        if hair == 'curly':
            for a in range(16):
                t = a * 2.4; z = 100 - a * 10; h.ball(H_(math.cos(t) * 72, 24 + math.sin(t) * 70, z), V(40, 40, 40) * hd)
        M.append((HAIR, h))
        # cut the face free again: the front of the hair block is trimmed by a ball
        h.trim = (H_(0, -86, -44), 92 * hd)

    # ---- shirt, jumper, jacket, coat
    t_ = Solid(34 * u); fat = dict(shirt=1.0, tee=1.0, jumper=1.12, jacket=1.14, coat=1.16, dress=.97, tank=.95, hoodie=1.16)[top]
    cw, ww = (118 if fem else 138) * g * fat, (96 if fem else 116) * g * fat; flat = (1.32, .86, 1)
    hem = up(0, 0, -tl * (dict(coat=.0, jacket=.06, hoodie=.05).get(top, .03)));
    t_.cone(chest, waist, cw * .86, ww * .88, flat).cone(waist, hem, ww * .9, (110 if fem else 112) * g * fat * .94, flat)
    for side in (1, -1): t_.cone(chest + L @ V(0, 0, 30 * u), up(side * sw * .80, 4, tl * .90), cw * .50, 46 * g * fat)
    if fem and child < .3:
        for side in (1, -1): t_.ball(up(side * 62 * u, -74 * u * fat, tl * .70), V(60, 52, 58) * u)
    ar = dict(shirt=1.05, tee=1.1, jumper=1.2, jacket=1.2, coat=1.22, dress=1.0, tank=.9, hoodie=1.25)[top]
    for k in ('ra', 'la'):
        sh, el, wr, d = arms[k]
        if top in ('tee', 'dress', 'tank'): t_.cone(sh, sh + (el - sh) * (.75 if top != 'tank' else .1), 52 * g * ar, 50 * g * ar)
        else: t_.cone(sh, el, 52 * g * ar, 45 * g * ar).cone(el, wr, 46 * g * ar, 36 * g * ar)
    if top == 'hoodie': t_.ball(up(0, 84 * u, tl * .98), V(110, 64, 62) * u)
    if top in ('coat', 'jacket', 'jumper'): t_.cone(up(0, 8, tl * .99), up(0, -2, tl * 1.07), 70 * g, 62 * g)
    M.append((TOP, t_))
    if top == 'coat' or legs in ('skirt', 'dress'):
        s_ = Solid(40 * u); ln = dict(coat=.46, skirt=.62, dress=.72).get('coat' if top == 'coat' else legs)
        kn = [joints[k][0] + (joints[k][1] - joints[k][0]) * ln * 1.35 if (joints[k][1] - joints[k][0])[2] < -.5 * th else joints[k][1] for k in ('rl', 'll')]
        for q, k in zip(kn, ('rl', 'll')): s_.cone(up(0, 0, tl * .22), q, ww * .98, 128 * g, (1.12, .95, 1));
        mid = (kn[0] + kn[1]) / 2; s_.cone(up(0, 0, tl * .2), mid, ww * 1.0, 128 * g, (1.2, .95, 1))
        if max(q[2] for q in kn) < hip[2] - .3 * th: s_.plane = max(q[2] for q in kn) - 10 * u
        M.append((COAT if top == 'coat' else LEGS, s_))
    # ---- trousers
    if legs in ('trousers', 'wide', 'shorts', 'jeans'):
        tr = Solid(30 * u); wd = dict(trousers=1.0, jeans=.92, wide=1.25, shorts=1.1)[legs]; tr.cone(up(0, 0, tl * .1), up(0, 6, -60 * u), 100 * g, 104 * g, (1.22, 1.0, 1))
        for k in ('rl', 'll'):
            h0, kn, an, _ = joints[k]; tr.cone(h0, kn, 96 * g, 72 * g * wd)
            if legs != 'shorts': tr.cone(kn, an + (kn - an) / ca * 8, 70 * g * wd, 56 * g * wd)
        M.append((LEGS, tr))
    # ---- shoes
    so = Solid(16 * u)
    for side, k in ((1, 'rl'), (-1, 'll')):
        h0, kn, an, f = joints[k]; tip = max(-60, min(40, f)) * .8 if an[2] > 120 * u else 0
        fd = rotx(0) @ V(side * .16, -math.cos(math.radians(tip)), math.sin(math.radians(tip))); dn = V(0, 0, -1) if tip == 0 else limb(side, f, 0)
        base = an + dn * 34 * g; so.cone(an + dn * 6 * g, base + fd * -14 * u, 44 * g, 38 * g).cone(base - fd * 34 * u, base + fd * 120 * u, 36 * g, 27 * g, (1.05, 1, 1)).cone(base + fd * 60 * u, base + fd * 150 * u, 34 * g, 25 * g)
    M.append((SHOE, so))
    # ---- things carried
    e = Solid(8 * u); W_r, W_l = arms['ra'][2] + arms['ra'][3] * 85 * u, arms['la'][2] + arms['la'][3] * 85 * u; used = True
    if 'backpack' in extra: e.brick(up(0, 170 * g, tl * .62), V(140, 80, 210) * u, 60 * u, L)
    elif 'tote' in extra: e.brick(W_r + V(0, 0, -330 * u), V(50, 190, 170) * u, 24 * u); e.cone(W_r, W_r + V(0, -90, -180) * u, 9 * u, 9 * u).cone(W_r, W_r + V(0, 90, -180) * u, 9 * u, 9 * u)
    elif 'book' in extra: m = (W_r + W_l) / 2; e.brick(m + V(0, -20, 40) * u, V(150, 16, 105) * u, 8 * u, rotx(-40))
    elif 'cup' in extra: e.cone(W_r + V(0, -20, -20), W_r + V(0, -20, 70), 32 * u, 40 * u)
    elif 'tray' in extra: m = (W_r + W_l) / 2; e.brick(m + V(0, -120, 10), V(230, 160, 12), 10); e.cone(m + V(60, -120, 20), m + V(60, -120, 110), 35, 35).cone(m + V(-70, -150, 20), m + V(-70, -150, 80), 60, 60)
    elif 'ball' in extra: e.ball(W_r + V(0, -90, 0), V(110, 110, 110))
    elif 'satchel' in extra: e.brick(hip + V(-sw - 40 * u, 60 * u, -40 * u), V(50, 150, 110) * u, 24 * u)
    else: used = False
    if used: M.append((BAG, e))
    if 'cap' in extra:
        c = Solid(10); c.ball(H_(0, 4, 52), V(86, 98, 66) * hd, HR).ball(H_(0, -104, 40), V(62, 62, 10) * hd, HR); M.append((BAG, c))
    if 'hat' in extra:
        c = Solid(14); c.ball(H_(0, 6, 78), V(82, 94, 62) * hd, HR).ball(H_(0, 4, 48), V(150, 160, 12) * hd, HR); M.append((BAG, c))
    if 'scarf' in extra:
        c = Solid(20); c.cone(up(0, -10 * u, tl * 1.01), up(0, -14 * u, tl * 1.09), 76 * g, 66 * g).cone(up(40 * u, -110 * u, tl * .98), up(60 * u, -150 * u, tl * .55), 34 * g, 40 * g, (1.3, .6, 1)); M.append((BAG, c))
    out = []
    for pid, s in M:
        if hasattr(s, 'trim'):
            f0, (c, r) = s.field, s.trim; s.field = lambda P, f0=f0, c=c, r=r: np.maximum(f0(P), r - np.linalg.norm(P - c, axis=-1))
        if hasattr(s, 'plane'):
            f1, pl = s.field, s.plane; s.field = lambda P, f1=f1, pl=pl: np.maximum(f1(P), pl - P[..., 2])
        out.append((pid, s.mesh(vox * (.7 if pid in (SKIN, HAIR, SHOE, BAG) else 1))))
    return out


def dog(L=700):
    s = Solid(50); u = L / 700; B = lambda x, y, z: V(x, y, z) * u
    s.cone(B(0, -180, 430), B(0, 200, 420), 105 * u, 82 * u).cone(B(0, -200, 470), B(0, -290, 590), 70 * u, 56 * u).ball(B(0, -330, 630), B(66, 84, 66)).cone(B(0, -370, 620), B(0, -450, 595), 42 * u, 28 * u)
    for x in (-60, 60):
        s.cone(B(x, -180, 400), B(x, -190, 40), 46 * u, 24 * u).cone(B(x, 200, 400), B(x, 240, 220), 58 * u, 34 * u).cone(B(x, 240, 220), B(x, 200, 40), 32 * u, 22 * u)
        s.cone(B(x, -195, 25), B(x, -235, 22), 24 * u, 20 * u).cone(B(x, 195, 25), B(x, 155, 22), 24 * u, 20 * u)
    s.cone(B(0, 250, 470), B(0, 400, 640), 30 * u, 12 * u); e = Solid(8)
    for x in (-58, 58): e.cone(B(x, -300, 670), B(x * 1.35, -290, 590), 28 * u, 16 * u, (.6, 1, 1))
    return [(1, s.mesh(11)), (2, e.mesh(9))]
