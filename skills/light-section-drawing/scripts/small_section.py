"""Example: a garden studio without Rhino, section perspective, A3 1:50. To draw something else, copy the scripts and assets folders and change the scene.
Run it in the folder where studio.pdf and studio.png should go.
Millimetres; X across the gable, Y behind the cut (cut = 0), Z above the floor.
Straight things are prisms drawn by projection and hidden against a depth buffer; people, plants and round things are inked
by ink, people and flora. Pens come from assets/light_section.json."""
import json, math, os, sys, tempfile
OUT, SKILL = os.getcwd(), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True; os.environ['NUMBA_CACHE_DIR'] = os.path.join(tempfile.gettempdir(), 'numba_studio')
import cv2, numpy as np, pymupdf
from shapely.geometry import Polygon, LineString, MultiLineString, Point, box as rect
from shapely.ops import unary_union
import ink, flora, people
from people import Solid, V
D, EX, EZ, G = 8500, 2900, 1550, -450                              # eye distance, eye X and Z, garden level
ink.CUT, ink.EYE, ink.DIST = 0, (EX, EZ), D
SX, SZ, SW, SH, M = -5800, -5150, 21000, 14850, 600                # A3 at 1:50 and its margin
F = (SX + M, SX + SW - M)
PEN = {l['role']: (l['plot_weight_mm'], l['plot_color'][0] / 255) for l in json.load(open(os.path.join(SKILL, 'assets', 'light_section.json')))['layers']}
PEN['person'] = PEN['entourage']
PEN['ground_line'], PEN['section_cut'] = (.50, 0), (.35, 0)          # lighter than the A0 pens: A3 is a small sheet
P = ink.Plate(F[0], F[1], G - 2, 8200, 2.0); rng = np.random.default_rng(5)
LINES, SEGS, STROKES, SEEN = [], [], [], set()                      # drawn lines (pen, xz); 3D lines waiting to be hidden


# ------------------------------------------------------------------ scene
def seg(pen, *pts):
    for a, b in zip(pts, pts[1:]):
        k = tuple(sorted((tuple(np.round(a).astype(int)), tuple(np.round(b).astype(int)))))
        if k[0] != k[1] and k not in SEEN: SEEN.add(k); SEGS.append((pen, np.array([a, b], float)))
def solid(q): q = np.asarray(q, float); P.model(np.stack([[q[0], q[i], q[i + 1]] for i in range(1, len(q) - 1)]))
def prism(p, y0, y1, pen='seen_middle', edges=True):
    """convex outline p (x, z) from y0 to y1"""
    n = len(p); A = [(x, y0, z) for x, z in p]; B = [(x, y1, z) for x, z in p]; solid(A); solid(B)
    for i in range(n):
        j = (i + 1) % n; solid([A[i], A[j], B[j], B[i]])
        if pen and edges:
            seg(pen, A[i], B[i]); seg(pen, B[i], B[j])
            if y0 > 1: seg(pen, A[i], A[j])
def R(x0, z0, x1, z1): return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
def box(x0, y0, z0, x1, y1, z1, pen='seen_middle'): prism(R(x0, z0, x1, z1), y0, y1, pen)
def flat(pen, y, x0, z0, x1, z1): seg(pen, (x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1), (x0, y, z0))
def floor(pen, z, x0, y0, x1, y1): seg(pen, (x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), (x0, y0, z))
def inked(cls, parts, x=0, y=0, z=0, rot=0, s=1, jump=30): P.add([(k, ink.place(T, x, y, z, rot, s)) for k, T in parts], dict(cls=cls, y=y), jump)
def tube(*pts, r=20, n=14): return flora.tubes([(np.array(a, float), np.array(b, float), r, r) for a, b in zip(pts, pts[1:])], n)
def drum(x, y, z0, z1, r0, r1, n=40):
    t = 2 * np.pi * np.arange(n + 1) / n; a = np.stack([x + r1 * np.cos(t), y + r1 * np.sin(t), 0 * t + z1], 1); c = np.array([x, y, z1])
    return [(1, flora.tubes([(np.array([x, y, z0 * 1.]), np.array([x, y, z1 * 1.]), r0, r1)], n)), (2, np.stack([[c, a[i], a[i + 1]] for i in range(n)]))]

# ---- shell: walls, roof, floor, the ground beyond
T, M0 = 220, math.tan(math.radians(38)); zr = lambda x, o=0: 2500 + (3000 - abs(x - 3000)) * M0 + o / math.cos(math.radians(38))   # o = distance out of the roof plane
BK, OV = 2880, 450; IN = [(T, 0), (6000 - T, 0), (6000 - T, zr(T)), (3000, zr(3000)), (T, zr(T))]
solid([(-6e4, 0, G), (6e4, 0, G), (6e4, 2e5, G), (-6e4, 2e5, G)])
box(0, 0, -220, 6000, 3100, 0, None); prism([(0, 0), (T, 0), (T, zr(T)), (0, zr(0))], 0, BK, None)                          # floor, left wall
xr = 6000 - T; WY, WZ0, WZ1 = 1950, 800, 2080                                                                                        # right wall with the desk window
box(xr, 0, 0, 6000, BK, WZ0, None); box(xr, WY, WZ0, 6000, BK, WZ1, None); prism([(xr, WZ1), (6000, WZ1), (6000, zr(6000)), (xr, zr(xr))], 0, BK, None)
DX, WX = (1000, 1800), (2480, 3780)                                                                                                # back wall: door, window
for a, b, c, d in ((T, DX[0], 0, 2080), (DX[0], DX[1], 0, 1000), (DX[1], WX[0], 0, 2080), (WX[0], WX[1], 0, 800), (WX[1], xr, 0, 2080)): box(a, 2945 if (a, c) == (DX[0], 0) else BK, c, b, 3100, d, None)
prism([(0, 2080), (6000, 2080), (6000, zr(6000)), (3000, zr(3000)), (0, zr(0))], BK, 3100, None)
for s in (1, -1):
    m = lambda x: 3000 + s * (x - 3000)                                                                                           # mirror
    prism([(m(-OV), zr(-OV, 150)), (m(-OV), zr(-OV, 220)), (3000, zr(3000, 220)), (3000, zr(3000)), (m(-40), zr(-40)), (m(-40), zr(-40, 150))], 0, 3350, None)
    seg('seen_middle', (m(-OV), 0, zr(-OV, 150)), (m(-OV), 3350, zr(-OV, 150)), (m(0), 3350, zr(0, 150))); seg('seen_middle', (m(0), 0, zr(0)), (m(0), 3100, zr(0)))
    for k in range(5):                                                                                                                # purlins
        x = 330 + k * 560; nx, nz = math.sin(math.radians(38)), -math.cos(math.radians(38)); ux, uz = -nz, nx
        prism([(m(x + ux * a + nx * b), zr(x) + uz * a + nz * b) for a, b in ((-35, 2), (35, 2), (35, 140), (-35, 140))], 0, BK, 'seen_near_fine')
    for y in (900, 1950): prism([(m(T), 0), (m(T + 80), 0), (m(T + 80), zr(T + 80, -310)), (m(T), zr(T, -310))], y, y + 90, 'seen_middle')
    for y in (900, 1950): prism([(m(T), zr(T, -140)), (m(T), zr(T, -310)), (3000, zr(3000, -310)), (3000, zr(3000, -140))], y, y + 90, 'seen_middle')
for y in (900, 1950): box(1290, y + 90, 3180, 4710, y + 140, 3320)
box(2950, 0, zr(3000, -140), 3050, BK, zr(3000) - 42, 'seen_near_fine')
for i, j in ((0, 1), (1, 2), (2, 3), (3, 4), (4, 0)): seg('seen_middle', (IN[i][0], BK, IN[i][1]), (IN[j][0], BK, IN[j][1])); seg('seen_near', (IN[i][0], 0, IN[i][1]), (IN[i][0], BK, IN[i][1]))
for x in np.arange(T + 150, xr, 150):                                                                                             # boards: back wall, floor
    holes = [(0, 2080)] if DX[0] - 60 < x < DX[1] + 60 else [(740, 2140)] if WX[0] - 60 < x < WX[1] + 60 else []; z = 0
    for a, b in holes + [(zr(x), 0)]:
        if a > z: seg('texture', (x, BK, z), (x, BK, a))
        z = b
    seg('texture', (x, 0, 0), (x, BK, 0))
for y in np.arange(150, BK, 180):
    for s in (T, xr): seg('texture', (s, y, zr(T)), (3000, y, zr(3000)))
# ---- openings
for x0, x1, z0 in ((*DX, 0), (*WX, 800)): flat('seen_middle', BK, x0 - 60, z0 - (60 if z0 else 0), x1 + 60, 2140); flat('seen_middle_fine', BK, x0, z0, x1, 2080); seg('seen_middle_fine', (x0, BK, z0), (x0, 3100, z0)); seg('seen_middle_fine', (x0, BK, 2080), (x0, 3050, 2080))
def frame(x0, z0, x1, z1, y, w=55, pen='seen_middle_fine', d=50): [box(*b, pen) for b in ((x0, y, z0, x0 + w, y + d, z1), (x1 - w, y, z0, x1, y + d, z1), (x0 + w, y, z0, x1 - w, y + d, z0 + w), (x0 + w, y, z1 - w, x1 - w, y + d, z1))]
frame(WX[0], 800, 3130, 2080, 2990); frame(3130, 800, WX[1], 2080, 2990); box(WX[0] - 90, 2800, 770, WX[1] + 90, BK, 800)
frame(DX[0], 0, DX[1], 2080, 2890, 50); box(DX[0] + 50, 2900, 40, DX[1] - 50, 2940, 980, 'seen_middle_fine'); frame(DX[0] + 50, 980, DX[1] - 50, 2030, 2900, 90); flat('texture', 2899, DX[0] + 150, 160, DX[1] - 150, 880)
seg('seen_middle', (DX[1] - 105, 2880, 1000), (DX[1] - 105, 2880, 1140)); seg('seen_middle', (DX[1] - 105, 2880, 1060), (DX[1] - 190, 2880, 1060))
seg('seen_near_fine', (xr, 0, WZ0), (xr, WY, WZ0), (xr, WY, WZ1), (xr, 0, WZ1)); seg('seen_near_fine', (6000, 0, WZ0), (6000, WY, WZ0), (6000, WY, WZ1), (6000, 0, WZ1)); seg('seen_near_fine', (xr, WY, WZ0), (6000, WY, WZ0)); seg('seen_near_fine', (xr, WY, WZ1), (6000, WY, WZ1))
for y in (930, WY - 55): box(5880, y, WZ0, 5940, y + 55, WZ1, 'seen_near_fine')
box(5690, 0, 775, xr, WY + 60, 800, 'seen_near_fine')

# ---- desk, chair, the person
box(4990, 250, 705, 5640, 1780, 735, 'seen_near')
for x in (5010, 5580):
    for y in (270, 1710): box(x, y, 0, x + 45, y + 45, 705, 'seen_near_fine')
box(5055, 290, 640, 5580, 310, 705, 'seen_near_fine')
for x, y in ((4475, 800), (4475, 1150), (4845, 800), (4845, 1150)): box(x, y, 0, x + 30, y + 30, 770 if x < 4500 else 398, 'seen_near_fine')
box(4465, 795, 398, 4890, 1190, 420, 'seen_near_fine'); box(4475, 830, 640, 4495, 1150, 770, 'seen_near_fine')
people.POSES['desk'] = dict(ra=(38, 12, 58, 20), la=(32, 12, 66, 16), rl=(84, 7, 86), ll=(80, 8, 104), lean=10, nod=14, seat=450)
inked('person', people.person('desk', 1700, 'f', 'jumper', 'jeans', 'bob', seat=452), 4700, 1000, 0, 76, jump=26)
prism([(5180, 736), (5410, 736), (5410, 750), (5180, 750)], 860, 1190, 'seen_near_fine'); prism([(5410, 750), (5418, 750), (5490, 960), (5482, 960)], 860, 1190, 'seen_near_fine')
for q in ((5150, 330, 5360, 620), (5230, 420, 5440, 700)): floor('seen_near_fine', 737, *q)
inked('near', drum(5480, 760, 736, 830, 34, 40), jump=12); inked('near', drum(5540, 1330, 736, 840, 38, 38), jump=12)
for a in (-30, 0, 24, 45): seg('people_inner', (5540, 1330, 800), (5540 + a, 1330, 930 + abs(a)))
inked('near', [(1, tube((5560, 1620, 736), (5560, 1620, 775), r=70, n=24)), (2, tube((5560, 1620, 770), (5610, 1600, 1150), (5290, 1480, 1370), r=11)), (3, flora.tubes([(np.array([5300, 1480, 1385.]), np.array([5210, 1445, 1270.]), 28, 92)], 28))], jump=15)
for k, (w, h) in enumerate(((230, 38), (210, 30), (190, 45))): z = 736 + [0, 38, 68][k]; box(5330 - k * 8, 1500, z, 5330 + w, 1660, z + h, 'seen_near_fine')
inked('near', drum(4960, 1560, 0, 330, 105, 140), jump=20)
# ---- back wall: books, drawings
solid([(3960, 2660, 40), (5665, 2660, 40), (5665, 2660, 835), (3960, 2660, 835)])
def books(x0, x1, z, y, hmax):
    x = x0
    while x < x1 - 60:
        w = rng.uniform(22, 60); h = hmax * rng.uniform(.62, .93)
        if rng.random() < .1: x += rng.uniform(60, 170); continue
        flat('people_inner', y, x, z, min(x + w, x1), z + h); x += w + 5
for x in (3960, 4520, 5080, 5640): box(x, 2580, 0, x + 25, BK, 860, 'seen_middle_fine')
for z in (40, 440, 835): box(3960, 2580, z, 5665, BK, z + 25, 'seen_middle_fine' if z < 800 else 'seen_middle')
for x in (3990, 4550, 5110): books(x, x + 520, 65, 2640, 370); books(x, x + 520, 465, 2640, 365)
for x0, z0, x1, z1 in ((3990, 1180, 4430, 1800), (4492, 1480, 4900, 1780), (4961, 1180, 5300, 1660), (5010, 1720, 5280, 1930), (5370, 1330, 5660, 1740)):
    y = BK - 14; solid([(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)]); flat('seen_middle_fine', y, x0, z0, x1, z1); w, h = x1 - x0, z1 - z0; kind = int(x0) % 3
    at = lambda *q: [(x0 + w * a, y, z0 + h * b) for a, b in q]
    if kind == 0: seg('texture', *at((.1, .3), (.25, .3), (.25, .55), (.45, .75), (.65, .55), (.65, .3), (.9, .3)))
    elif kind == 1: [seg('texture', *at((.15, .2 + .12 * k), (.85 - .3 * (k % 2), .2 + .12 * k))) for k in range(6)]
    else: seg('texture', *at((.5, .12), (.5, .5))); t = np.linspace(0, 2 * np.pi, 13); seg('texture', *at(*[(.5 + .25 * math.cos(k), .62 + .22 * math.sin(k)) for k in t]))
# ---- stove, logs, daybed, rug, plants, pendant
box(1900, 2440, 110, 2300, 2780, 780); flat('seen_middle_fine', 2439, 1950, 330, 2250, 700); flat('seen_middle_fine', 2439, 1985, 365, 2215, 665); flat('seen_middle_fine', 2439, 1950, 170, 2250, 290)
for x in (1920, 2245): box(x, 2460, 0, x + 35, 2495, 110, 'seen_middle_fine')
inked('mid', [(1, tube((2100, 2620, 780), (2100, 2620, 5150), r=70, n=30)), (2, tube((2100, 2620, 5150), (2100, 2620, 5260), r=120, n=30)), (3, tube((2100, 2620, 1650), (2100, 2620, 1690), r=78, n=30))], jump=200)
box(2560, 2560, 0, 2585, BK, 520); box(3665, 2560, 0, 3690, BK, 520); box(2560, 2560, 520, 3690, BK, 545); solid([(2585, 2600, 0), (3665, 2600, 0), (3665, 2600, 520), (2585, 2600, 520)])
for i in range(11):
    for j in range(4):
        x, z, r = 2638 + i * 98 + 49 * (j % 2), 52 + j * 88 + rng.uniform(-4, 4), rng.uniform(40, 48); t = np.linspace(0, 2 * np.pi, 15)
        if x < 3640: STROKES.append(('people_inner', np.stack([x + r * np.cos(t), 0 * t + 2598, z + r * np.sin(t)], 1))); seg('texture', (x - r * .5, 2598, z), (x + r * .5, 2598, z + r * .4))
box(310, 350, 130, 1110, 2250, 270, 'seen_near'); [box(x, y, 0, x + 50, y + 50, 130, 'seen_near') for x in (340, 1030) for y in (380, 2160)]
inked('near', [(1, Solid(10).brick(V(710, 1300, 350), V(395, 940, 85), 60).mesh(14))], jump=60)
tilt = people.roty(18); inked('near', [(i + 1, Solid(60).brick(V(425, y, 620), V(80, 235, 215), 75, tilt).mesh(12)) for i, y in enumerate((800, 1330, 1880))], jump=250)
inked('mid', [(1, Solid(20).brick(V(830, 2000, 470), V(190, 150, 45), 30).mesh(10))], jump=40)
solid([(1500, 560, 12), (4050, 560, 12), (4050, 2150, 12), (1500, 2150, 12)])
for q in ((1500, 560, 4050, 2150), (1580, 640, 3970, 2070)): floor('seen_middle_fine', 13, *q)
def pot(x, y, z, r, h, H, seed, n): inked('mid', drum(x, y, z, z + h, r * .75, r), jump=15); inked('plant', flora.broadleaf(H, n, seed), x, y, z + h - 20, seed * 31, jump=25)
inked('mid', drum(520, 2600, 0, 340, 130, 175), jump=15); inked('plant', flora.tree(1050, 'indoor', 3, leaf=120, dens=.07), 520, 2600, 320, 30, jump=25); pot(2700, 2850, 800, 70, 110, 260, 5, 8); pot(3560, 2850, 800, 60, 100, 330, 8, 7)
a = np.linspace(-1.5, 1.5, 10); ball = [np.array([2750, 1400, 2330 + 230 * math.sin(t)]) for t in a]
inked('near', [(i + 1, flora.tubes([(ball[i], ball[i + 1], 260 * math.cos(a[i]), 260 * math.cos(a[i + 1]))], 40)) for i in range(9)], jump=400); seg('seen_near_fine', (2750, 1400, 2560), (2750, 1400, zr(2750)))

# ------------------------------------------------------------------ garden
tr = flora.tree(7000, 'lime', 21, leaf=125, dens=.75); TX, TY, FL = 9900, 1150, (1, .42, 1)      # flattened towards the cut so that it stays behind it
inked('trunk', [(k, ink.place(q, 0, 0, 0, 40)) for k, q in tr[:1]], TX, TY, G, 0, FL, 60); inked('tree', [(k, ink.place(q, 0, 0, 0, 40)) for k, q in tr[1:]], TX, TY, G, 0, FL, 60)
for i, (x, y, H) in enumerate(((-15500, 14000, 6800), (-7500, 16500, 5600), (33000, 17000, 7600), (26000, 18500, 6200), (14500, 15000, 5600), (2000, 14500, 5200), (6200, 15500, 5200))): inked('pale', flora.tree(H, ('lime', 'broad', 'birch')[i % 3], 60 + i, leaf=260, dens=.2, per='twig'), x, y, G, i * 50, jump=1e6)
fence = [(x, 9800) for x in np.arange(-16000, 34000, 260)]
for x, y in fence: seg('context_fine', (x, y, G), (x, y, 1050))
seg('context', (-16000, 9800, 1050), (34000, 9800, 1050)); seg('context', (-16000, 9800, G), (34000, 9800, G))
solid([(-16000, 9850, G), (34000, 9850, G), (34000, 9850, 1050), (-16000, 9850, 1050)])
inked('near', drum(-420, 420, G, 480, 250, 285), jump=40); inked('near', [(1, tube((-OV - 60, 10, 2310), (-OV - 60, 10, 2200), (-400, 400, 1950), (-400, 400, 480), r=34, n=16))], jump=90)
for x0, y0 in ((-4500, 700), (-4500, 2300)):
    box(x0, y0, G, x0 + 2500, y0 + 35, G + 320, 'seen_near_fine'); box(x0, y0 + 1000, G, x0 + 2500, y0 + 1035, G + 320, 'seen_middle_fine'); box(x0 + 2465, y0, G, x0 + 2500, y0 + 1035, G + 320, 'seen_near_fine')
    for i in range(7): inked('plant', flora.shrub(230, rng.uniform(300, 620), 70, 95, i + int(y0)), x0 + 250 + i * 340, y0 + 500, G + 250, 0, jump=25)
for i, (x, y, r, h) in enumerate(((11900, 2600, 800, 900), (13400, 3300, 900, 1200), (7600, 4200, 620, 700), (-2000, 5200, 700, 900))): inked('tree', flora.shrub(r, h, 330, 120, i), x, y, G, jump=40)
def tufts(x, y, h, n, sp=.5): STROKES.extend(('trees' if y < 1500 else 'trees_fine' if y < 5000 else 'trees_pale', q) for q, k in flora.tuft(x, y, G, h, rng, n, sp))
for x in np.arange(F[0] + 60, F[1], 85):
    if not -700 < x < 6250: tufts(x + rng.uniform(-40, 40), rng.uniform(20, 160), rng.uniform(60, 150), 5)
for _ in range(16): tufts(TX + rng.normal() * 190, TY - rng.uniform(140, 260), rng.uniform(110, 210), 6)
for _ in range(330):
    y = rng.uniform(300, 9300); x = EX + (rng.uniform(*F) - EX) * (D + y) / D
    if not (-150 < x < 6150 and y < 3200) and not (-4600 < x < -1900 and y < 3500): tufts(x, y, rng.uniform(140, 260), 6, .8)
for i in range(6): t = np.linspace(0, 2 * np.pi, 22); STROKES.append(('seen_middle_fine', np.stack([1400 + (i % 2) * 160 - 80 + 300 * np.cos(t), 3600 + i * 620 + 220 * np.sin(t), 0 * t + G + 2], 1)))

# ------------------------------------------------------------------ hide and collect
far = lambda A: cv2.dilate(A, np.ones((3, 3), np.uint8)); NEAR = np.minimum(far(P.S), far(P.Z))
def proj(p): k = D / (p[:, 1] + D); return np.stack([EX + (p[:, 0] - EX) * k, EZ + (p[:, 2] - EZ) * k], 1)
for pen, p in SEGS + STROKES:
    L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]; n = max(2, int(L[-1] / 3)); t = np.unique(np.r_[np.linspace(0, L[-1], n), L]); q = np.stack([np.interp(t, L, p[:, i]) for i in range(3)], 1)
    xz = proj(q); r, c = P.at(xz[:, 0], xz[:, 1]); ok = (q[:, 1] <= NEAR[r, c] + 9) & (q[:, 1] >= 0) & (xz[:, 0] > P.x0) & (xz[:, 0] < P.x1) & (xz[:, 1] > P.z0) & (xz[:, 1] < P.z1)
    e = np.flatnonzero(np.diff(np.r_[0, ok.astype(int), 0]))
    for a, b in zip(e[::2], e[1::2]):
        if b - a > 3: s = xz[a:b]; LINES.append((pen, s[[0, -1]] if len(p) == 2 else s))
INK = dict(person=('person', 'people_inner'), near=('seen_near_fine', 'people_inner'), mid=('seen_middle_fine', 'people_inner'), plant=('plants', 'trees_fine'), tree=('trees', 'trees_fine'), trunk=('plants', 'trees'), pale=('trees_pale', 'trees_pale'))
for row, k, p in P.lines(5, .35):
    if len(p) > 1 and np.abs(np.diff(p, axis=0)).sum() > 14: LINES.append((INK[row['cls']][0 if k else 1], p))

# pen strokes on the person: folds, hem, cuff, face, hair (on the sheet, in mm)
for q in (((447, 575), (458, 566), (471, 562)), ((450, 586), (466, 580), (484, 579)), ((363, 598), (380, 604), (396, 604)), ((368, 580), (384, 586)), ((393, 478), (398, 492), (400, 506)), ((506, 545), (520, 553), (540, 556)), ((600, 543), (604, 558), (602, 572)),
          ((506, 708), (516, 716), (526, 720)), ((512, 728), (520, 731)), ((440, 640), (455, 652), (474, 660)), ((452, 636), (470, 645)), ((486, 862), (500, 866), (512, 862)), ((478, 886), (520, 887), (570, 885)), ((534, 872), (542, 866)), ((540, 874), (548, 869)), ((420, 560), (428, 590), (432, 612)),
          ((485, 366), (491, 365)), ((484, 374), (488, 376), (491, 374)), ((481, 407), (488, 406)), *[((365 + 7 * k, 618 + k * .7), (364 + 7 * k, 625 + k * .7)) for k in range(10)], *[((440 + 2 * k, 338), (424 + 6 * k, 358), (412 + 8 * k, 400 - abs(k - 2) * 2)) for k in range(6)]): LINES.append(('people_inner', np.array(q) * (2500 / 1200, -2500 / 1200) + (3700, 2000)))

# ------------------------------------------------------------------ the page
pt = 72 / 25.4 / 50; ops = []; tx = lambda p: (np.asarray(p, float) - (SX, SZ)) * pt
def path(p, close=False): q = tx(p); return f'{q[0][0]:.2f} {q[0][1]:.2f} m ' + ' '.join(f'{x:.2f} {y:.2f} l' for x, y in q[1:]) + (' h' if close else '')
def pen(role, w=None): a, g = PEN[role]; ops.append(f'{(w or a) * 72 / 25.4:.3f} w {g:.3f} G')
def line(role, p, w=None, dash=None): pen(role, w); ops.append((f'[{" ".join(str(d * 72 / 25.4) for d in dash)}] 0 d ' if dash else '') + path(p) + ' S' + (' [] 0 d' if dash else ''))
def fill(g, gray): [ops.append(f'{gray} g ' + ' '.join(path(r.coords, True) for r in (q.exterior, *q.interiors)) + ' f*') for q in getattr(g, 'geoms', [g])]
def outline(role, g): [(pen(role), ops.append(path(r.coords, True) + ' S')) for q in getattr(g, 'geoms', [g]) for r in (q.exterior, *q.interiors)]
def hatch(g, *fam):
    x0, z0, x1, z1 = g.bounds; c = np.array([(x0 + x1) / 2, (z0 + z1) / 2]); R_ = math.hypot(x1 - x0, z1 - z0) / 2 + 100
    for ang, step in fam:
        d = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang))]); nrm = np.array([-d[1], d[0]]); step *= 50
        off = c @ nrm % step
        h = MultiLineString([(c + nrm * (s - off) - d * R_, c + nrm * (s - off) + d * R_) for s in np.arange(-R_ // step * step, R_, step)]).intersection(g)
        for q in getattr(h, 'geoms', [h]):
            if q.geom_type == 'LineString' and not q.is_empty: line('hatch', q.coords)
ops.append('1 J 1 j'); order = {r: i for i, r in enumerate(('context_fine', 'context', 'trees_pale', 'texture'))}
for role, p in sorted(LINES, key=lambda l: order.get(l[0], 9)): line(role, p)

# ---- ground: grain, stones, roots, pads
conc = unary_union([rect(x - 100, -1000, x + 100, -220).union(rect(x - 230, -1200, x + 230, -1000)) for x in (110, 3000, 5890)])
base = -3350; stones = []; STR = ((-1650, 70, 0), (-2750, 90, 2)); strat = lambda x, z0, A, ph: z0 + A * np.sin(x / 2300 + ph) + A * .5 * np.sin(x / 870 + ph)
for _ in range(2600):
    u = rng.random(); x, z, r = rng.uniform(F[0] + 60, F[1] - 60), G - 130 - 2650 * u, rng.uniform(16, 34) + 60 * rng.random() ** 4
    c = Point(x, z).buffer(r * 1.5)
    if rng.random() > 1.05 - u or c.intersects(conc) or any(abs(z - strat(x, *q)) < r + 25 for q in STR): continue
    if any(abs(s.x - x) < 190 and abs(s.y - z) < 190 and s.distance(Point(x, z)) < r + q + 25 for s, q in stones): continue
    stones.append((Point(x, z), r)); t = np.linspace(0, 2 * np.pi, 10)[:-1]; k = r * rng.uniform(.72, 1.1, 9); a = rng.uniform(0, 3); line('stones', np.r_[p := np.stack([x + k * 1.25 * np.cos(t + a), z + k * .85 * np.sin(t + a)], 1), p[:1]], .07)
pen('soil')
for w, n, dep in ((.13, 9000, 170), (.10, 12000, 520), (.09, 5000, 1300)):
    ops.append(f'{w * 72 / 25.4:.3f} w'); x = rng.uniform(*F, n); z = G - 12 - rng.exponential(dep, n); keep = z > base
    for a, b in zip(x[keep], z[keep]):
        if not conc.contains(Point(a, b)): q = tx((a, b)); ops.append(f'{q[0]:.2f} {q[1]:.2f} m {q[0] + .01:.2f} {q[1]:.2f} l S')
bx, by = proj(np.array([[TX, TY, G]]))[0]
def root(p, a, L, w, k):
    pts = [p]
    for _ in range(5): a += rng.normal() * .22; p = p + L / 5 * np.array([math.cos(a), math.sin(a)]); pts.append(p)
    q = np.array(pts); q = q[:next((i for i, v in enumerate(q[:, 1]) if v > G - 8), len(q))]
    if len(q) < 2: return
    line('stones', q, w); pts = list(q) + [q[-1]] * (6 - len(q))
    if k: [root(pts[i], a + rng.choice([-1, 1]) * rng.uniform(.3, .8), L * rng.uniform(.45, .75), w * .75, k - 1) for i in (2, 3, 5)]
for a in np.linspace(math.radians(192), math.radians(348), 9): root(np.array([bx + 170 * math.cos(a), G - 10.]), a, 620 + 250 * abs(math.cos(a)), .13, 2)
xs = np.linspace(F[0], F[1], 120)
for q in STR:
    run = LineString(np.stack([xs, strat(xs, *q)], 1)).difference(conc.buffer(40)); [line('strata', q.coords, dash=(6, 2, .5, 2)) for q in getattr(run, 'geoms', [run])]

# ---- the cut
mir = lambda p: [(6000 - x, z) for x, z in p]; pl = lambda p: Polygon(p).buffer(0)
floor_, soffit = rect(0, -200, 6000, -22), rect(0, -220, 6000, 0)
wallL = pl([(0, -220), (T, -220), (T, zr(T)), (0, zr(0))]); wallR = pl(mir([(0, -220), (T, -220), (T, zr(T)), (0, zr(0))])).difference(rect(xr, WZ0, 6000, WZ1))
half = [(-40, zr(-40)), (3000, zr(3000)), (3000, zr(3000, 220)), (-OV, zr(-OV, 220)), (-OV, zr(-OV, 150)), (-40, zr(-40, 150))]; roof = unary_union([pl(half), pl(mir(half))])
cut = unary_union([soffit, wallL, wallR, roof]); fill(cut, 1)
insR = [(-40, zr(-40, 20)), (3000, zr(3000, 20)), (3000, zr(3000, 160)), (-40, zr(-40, 160))]; insW = [(55, -22), (200, -22), (200, zr(200)), (55, zr(55))]
ins = unary_union([pl(insR), pl(mir(insR))]); iw = unary_union([pl(insW), pl(mir(insW)).difference(rect(xr, WZ0, 6000, WZ1))])
black = [rect(55, 0, 200, 60), rect(5800, 0, 5945, 60), rect(5800, WZ0 - 90, 5945, WZ0), rect(5800, WZ1, 5945, WZ1 + 220), rect(2950, zr(3000, -140), 3050, zr(3000) - 42)]
black += [pl(q) for f in (lambda p: p, mir) for q in [f([(55, zr(55) - 120), (200, zr(200) - 120), (200, zr(200)), (55, zr(55))])] + [f([(x + ux * a + nx * b, zr(x) + uz * a + nz * b) for a, b in ((-35, 0), (35, 0), (35, 140), (-35, 140))]) for x in (330 + 560 * k for k in range(5))]]
black = unary_union(black)
for g in (ins, iw.difference(black), floor_.difference(iw)): hatch(g.buffer(0), (60, 1.15), (120, 1.15))
for g in (ins, iw, floor_):
    e = g.boundary.intersection(cut.buffer(-8)); [line('cut_layers', l.coords) for l in getattr(e, 'geoms', [e]) if l.geom_type == 'LineString']
outline('section_cut', cut); fill(unary_union([black, conc]), 0); outline('cut_solid', unary_union([black, conc]))
for z in (WZ0, WZ1 - 60): g = rect(5875, z, 5945, z + 60); fill(g, 1); outline('cut_joinery', g)
for x in (5902, 5920): line('cut_glass', [(x, WZ0 + 60), (x, WZ1 - 60)])
sill = rect(5690, 775, xr, 800).union(rect(5945, 770, 6050, 795)); fill(sill, 1); outline('cut_joinery', sill)
t = np.linspace(math.pi, 2 * math.pi, 14)
for x in (-OV - 60, 6000 + OV + 60): line('cut_joinery', np.stack([x + 58 * np.cos(t), zr(-OV, 190) - 10 + 58 * np.sin(t)], 1))
gl = LineString([(F[0], G), (F[1], G)]).difference(conc); [line('ground_line', q.coords) for q in gl.geoms]

# ---- sky, words
for cx, cz, w, h in ((-2600, 7500, 2100, 420), (3000, 8550, 0, 0), (12600, 8100, 1700, 360)):
    for j in range(int(h / 42)):
        for i in range(int(-w / 84), int(w / 84) + 1):
            x, z = cx + i * 84 + (j % 2) * 42, cz + j * 42; e = h * (.5 + .5 * math.sin(i * 84 / w * 5 + 1.6) ** 2) * (1 - (i * 84 / w) ** 2); s = min(1 - j * 42 / max(e, 1), 2.5 * (1 - abs(i * 84 / w)), .3 + j / 3)
            if s > .05 and F[0] < x < F[1]: pen('sky', .12 + .4 * s); q = tx((x, z)); ops.append(f'{q[0]:.2f} {q[1]:.2f} m {q[0] + .01:.2f} {q[1]:.2f} l S')
for x, z, s in ((6300, 6900, 110), (6650, 7080, 90), (6950, 6850, 100), (7350, 7200, 80), (5950, 7250, 75)): line('seen_middle_fine', [(x - s, z + s * .35), (x - s * .5, z + s * .42), (x, z), (x + s * .45, z + s * .55), (x + s, z + s * .4)])
bx0, bz = F[0], -4450
for i in range(5): b = rect(bx0 + i * 1000, bz, bx0 + (i + 1) * 1000, bz + 38); fill(b, i % 2); outline('cut_layers', b)
doc = pymupdf.open(); page = doc.new_page(width=420 * 72 / 25.4, height=297 * 72 / 25.4); x = doc.get_new_xref(); doc.update_object(x, '<<>>'); doc.update_stream(x, ('q ' + '\n'.join(ops) + ' Q').encode()); doc.xref_set_key(page.xref, 'Contents', f'{x} 0 R')
SEGOE = r'C:\Windows\Fonts\segoeui.ttf'; font = pymupdf.Font(fontfile=SEGOE) if os.path.exists(SEGOE) else pymupdf.Font('helv'); tw = pymupdf.TextWriter(page.rect)
def words(s, x, z, size, track=0, align=.5):
    X, Y = tx((x, z)); X -= align * (font.text_length(s, size) + track * (len(s) - 1))
    for c in s: tw.append((X, page.rect.height - Y), c, font, size); X += font.text_length(c, size) + track
words('GARDEN STUDIO', SX + SW / 2, -4330, 13, 2.2); words('Section perspective, 1:50 at the cut', SX + SW / 2, -4560, 6.5)
for i in (0, 1, 5): words(f'{i}' + (' m' if i == 5 else ''), bx0 + i * 1000, bz - 150, 5.5, align=0 if i == 0 else .5)
tw.write_text(page); doc.set_metadata(dict(title='Garden studio, section perspective 1:50')); doc.subset_fonts(); doc.save(os.path.join(OUT, 'studio.pdf'), deflate=True, garbage=3)
page.get_pixmap(matrix=pymupdf.Matrix(2500 / page.rect.width, 2500 / page.rect.width)).save(os.path.join(OUT, 'studio.png')); print(len(LINES), 'lines', len(stones), 'stones')
