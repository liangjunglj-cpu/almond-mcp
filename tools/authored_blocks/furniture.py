"""Common furniture for the library, modelled from exact parts (no generated mesh, no vendor's design).

Sizes are ordinary nominal ones (a 900 x 2000 mattress, a 600 mm kitchen module, a 900 mm worktop),
chosen from general practice; no standard or catalogue was consulted. Each function returns a
Block whose front faces -Y. ``CATALOGUE`` holds what the library needs to know about each.
"""
from __future__ import annotations

import math

import numpy as np

from . import core as c

OAK, WALNUT, BIRCH = "wood-oak", "wood-walnut", "wood-birch-ply"
WHITE, LINEN, STEEL, DARK, STONE = "plaster-white", "fabric-linen", "aluminium-anodized", "steel-painted-charcoal", "stone-granite-paving"
GAP = 4.0    # between neighbouring fronts
FRONT = 19.0  # door and drawer fronts


# --- shared pieces ------------------------------------------------------------------------------

def span(b, role, x, y, z, material=None):
    """A box from its extents: (x0, x1), (y0, y1), (z0, z1)."""
    lo, hi = np.array([x[0], y[0], z[0]], float), np.array([x[1], y[1], z[1]], float)
    b.box(role, hi - lo, (lo + hi) / 2, material=material)


def front(b, x, z, y, pull=None, material=None, pull_material=STEEL):
    """A door or drawer front whose back is at y, shrunk by half a gap all round, with a bar pull:
    'top' / 'bottom' (horizontal), 'left' / 'right' (vertical) or 'knob'."""
    x0, x1, z0, z1 = x[0] + GAP / 2, x[1] - GAP / 2, z[0] + GAP / 2, z[1] - GAP / 2
    span(b, "PANEL", (x0, x1), (y - FRONT, y), (z0, z1), material)
    f, cx, cz = y - FRONT, (x0 + x1) / 2, (z0 + z1) / 2
    if pull in ("top", "bottom"):
        length = min(320.0, 0.45 * (x1 - x0))
        z = z1 - 45 if pull == "top" else z0 + 45
        b.box("RAIL", (length, 28, 12), (cx, f - 14, z), material=pull_material)
    elif pull in ("left", "right"):
        length = min(320.0, 0.45 * (z1 - z0))
        b.box("RAIL", (12, 28, length), (x0 + 40 if pull == "left" else x1 - 40, f - 14, cz), material=pull_material)
    elif pull == "knob":
        b.cylinder("RAIL", 24, 26, (cx, f - 12, cz), axis="y", material=pull_material)


def tapered_leg(b, height, *feet, top=20.0, foot=12.0, material=None):
    b.revolve("LEG", [(0, 0), (0, foot), (height, top), (height, 0)], *[(x, y, 0) for x, y in feet], material=material)


def cushion(size, soft, crown):
    """A soft box whose every face bulges a little. Real upholstery does, and it matters in a drawing:
    a dead-flat face seen edge-on has no one outline, and Make2D draws it twice or not at all."""
    return c.soft_box(size, soft, crown, [max(2, round(s / 320)) for s in size])


def swan_neck(x, y, z, rise, reach, drop, n=9):
    """Centre line of a tap: up, over in a half circle toward -Y, down."""
    r = reach / 2
    arc = [(x, y - r + r * math.cos(a), z + rise + r * math.sin(a)) for a in np.linspace(0, math.pi, n)]
    return [(x, y, z), *arc, (x, y - reach, z + rise - drop)]


# --- bedroom --------------------------------------------------------------------------------------

def _bed(asset_id, w, pillows):
    b = c.Block(asset_id, "bed", OAK)
    out = w / 2 + 30
    span(b, "RAIL", (-out, -w / 2), (-1040, 990), (120, 320))
    span(b, "RAIL", (w / 2, out), (-1040, 990), (120, 320))
    span(b, "RAIL", (-w / 2, w / 2), (-1040, -1010), (120, 320))
    b.extrude("BACK_SLAT", [(-out, 120), (out, 120), (out, 1000, 40), (-out, 1000, 40)], 50, (0, 1015, 0), axes=(c.X, c.Z))
    for x in (-out + 40, out - 40):
        for y in (-960, 930):
            b.box("LEG", (60, 60, 120), (x, y, 60))
    b.subd("SEAT", cushion((w, 1996, 220), 40, (4, 4, 6)), (0, -10, 360), material=LINEN)
    b.subd("SHELF", cushion((w + 76, 1360, 130), 34, (5, 5, 10)), (0, -372, 458), material=LINEN)  # duvet
    b.subd("SHELF", cushion((w + 84, 250, 54), 20, (3, 4, 5)), (0, 188, 534), material=LINEN)     # turned back
    each = min(700.0, (w - 40) / pillows - 20)
    for k in range(pillows):
        x = (k - (pillows - 1) / 2) * (each + 30)
        b.subd("BODY", cushion((each, 430, 150), 62, (8, 8, 18)), (x, 735, 540), axes=c.rotation("x", 14), material=LINEN)
    return c.centre(b)


def bed_single():
    return _bed("gen-bed-single-1", 900, 1)


def bed_queen():
    return _bed("gen-bed-queen-1", 1500, 2)


def bedside_table():
    b = c.Block("gen-bedside-table-1", "storage", OAK)
    tapered_leg(b, 140, *[(x, y) for x in (-190, 190) for y in (-150, 150)], top=18, foot=11)
    span(b, "BODY", (-225, 225), (-181, 200), (140, 500))
    span(b, "TOP", (-225, 225), (-200, 200), (500, 520))
    front(b, (-225, 225), (140, 320), -181, "knob")
    front(b, (-225, 225), (320, 500), -181, "knob")
    return c.centre(b)


def wardrobe_sliding():
    b = c.Block("gen-wardrobe-sliding-1", "storage", OAK)
    for x in ((-900, -880), (880, 900)):
        span(b, "PANEL", x, (-310, 310), (0, 2200))
    span(b, "BODY", (-880, 880), (-240, 310), (60, 2140))
    span(b, "RAIL", (-880, 880), (-300, 310), (0, 60))
    span(b, "TOP", (-880, 880), (-300, 310), (2140, 2200))
    span(b, "PANEL", (-880, 30), (-266, -244), (66, 2134), WHITE)   # rear door
    span(b, "PANEL", (-30, 880), (-294, -272), (66, 2134), WHITE)   # front door
    span(b, "RAIL", (-850, -826), (-274, -266), (700, 1500), STEEL)
    span(b, "RAIL", (826, 850), (-302, -294), (700, 1500), STEEL)
    return c.centre(b)


def dresser():
    b = c.Block("gen-dresser-6-drawer-1", "storage", WALNUT)
    tapered_leg(b, 120, *[(x, y) for x in (-640, 640) for y in (-180, 180)])
    span(b, "BODY", (-700, 700), (-221, 240), (120, 780))
    span(b, "TOP", (-700, 700), (-240, 240), (780, 800))
    for x in ((-700, 0), (0, 700)):
        for z in ((120, 340), (340, 560), (560, 780)):
            front(b, x, z, -221, "top")
    return c.centre(b)


# --- living ---------------------------------------------------------------------------------------

def armchair_upholstered():
    b = c.Block("gen-armchair-upholstered-1", "seating", LINEN)
    tapered_leg(b, 130, *[(x, y) for x in (-330, 330) for y in (-320, 320)], material=OAK)
    b.subd("RAIL", cushion((560, 740, 180), 26, (0, 4, 3)), (0, -20, 220))
    for x in (-345, 345):
        b.subd("BODY", cushion((140, 780, 480), 42, (5, 5, 5)), (x, -20, 370))
    b.subd("BACK_SLAT", cushion((822, 150, 680), 46, (5, 5, 6)), (0, 372, 468), axes=c.rotation("x", -8))
    b.subd("SEAT", cushion((546, 660, 160), 50, (4, 6, 16)), (0, -72, 386))
    b.subd("BACK_SLAT", cushion((540, 170, 420), 62, (6, 18, 10)), (0, 232, 640), axes=c.rotation("x", -12))
    return c.centre(b)


def sofa_corner():
    b = c.Block("gen-sofa-corner-chaise-1", "seating", LINEN)
    for x, y in ((-1260, -380), (-1260, 380), (1260, -380), (1260, 380), (0, 380), (520, -1120), (1100, -1120), (0, -380)):
        b.cylinder("LEG", 100, 45, (x, y, 50), material=DARK)
    b.subd("RAIL", cushion((2360, 880, 180), 28, (0, 4, 3)), (0, 0, 190))
    b.subd("RAIL", cushion((716, 800, 180), 28, (4, 4, 3)), (812, -800, 190))  # chaise base
    for x in (-1260, 1260):
        b.subd("BODY", cushion((180, 900, 480), 46, (5, 5, 5)), (x, 0, 340))
    b.subd("BACK_SLAT", cushion((2690, 170, 620), 48, (6, 6, 8)), (0, 400, 410))
    for x in (-765, 45):
        b.subd("SEAT", cushion((806, 740, 170), 52, (3, 6, 16)), (x, -80, 355))
    b.subd("SEAT", cushion((716, 1480, 170), 52, (3, 6, 16)), (809, -450, 355))
    for x, w in ((-765, 790), (45, 790), (809, 700)):
        b.subd("BACK_SLAT", cushion((w, 190, 440), 66, (6, 20, 12)), (x, 248, 620), axes=c.rotation("x", -13))
    return c.centre(b)


def coffee_table_rect():
    b = c.Block("gen-coffee-table-rect-1", "table", OAK)
    b.extrude("TOP", c.rect(1200, 600, 45), 24, (0, 0, 388))
    b.extrude("SHELF", c.rect(1090, 490, 24), 16, (0, 0, 130))
    b.cylinder("LEG", 376, 34, *[(x, y, 188) for x in (-520, 520) for y in (-220, 220)], material=DARK)
    return c.centre(b)


def bookcase():
    b = c.Block("gen-bookcase-tall-1", "storage", OAK)
    for x in ((-450, -430), (430, 450)):
        span(b, "PANEL", x, (-150, 150), (0, 2000))
    for z in (60, 440, 800, 1130, 1430, 1720, 1980):
        span(b, "SHELF", (-430, 430), (-145, 142), (z, z + 20))
    span(b, "PANEL", (-430, 430), (142, 150), (60, 2000))
    span(b, "RAIL", (-430, 430), (-125, -105), (0, 60))
    return c.centre(b)


# --- dining and office ------------------------------------------------------------------------------

def bar_stool():
    b = c.Block("gen-bar-stool-1", "seating", OAK)
    b.cylinder("SEAT", 40, 370, (0, 0, 730), material=LINEN)
    b.cylinder("PLATE", 16, 330, (0, 0, 702))
    top, foot = 112.0, 178.0
    for sx in (-1, 1):
        for sy in (-1, 1):
            p, q = np.array([sx * top, sy * top, 700]), np.array([sx * foot, sy * foot, 0])
            b.cylinder("LEG", np.linalg.norm(p - q), 28, (p + q) / 2, axis=p - q)
    at = foot + (top - foot) * 250 / 700
    b.extrude("RAIL", [c.rect(2 * at + 16, 2 * at + 16, 70), c.rect(2 * at - 16, 2 * at - 16, 54)], 16, (0, 0, 250), material=DARK)
    return c.centre(b)


def meeting_table():
    b = c.Block("gen-meeting-table-1", "table", WALNUT)
    b.extrude("TOP", c.rect(2400, 1100, 160), 28, (0, 0, 726))
    for x in (-760, 760):
        b.box("LEG", (90, 460, 670), (x, 0, 355), material=DARK)
        b.extrude("RAIL", c.rect(140, 820, 60), 20, (x, 0, 10), material=DARK)
        b.box("RAIL", (100, 780, 22), (x, 0, 701), material=DARK)
    b.box("RAIL", (1430, 60, 70), (0, 0, 655), material=DARK)
    return c.centre(b)


# --- kitchen ----------------------------------------------------------------------------------------

def _plinth(b, w):
    span(b, "RAIL", (-w / 2, w / 2), (-230, 290), (0, 100), DARK)


def kitchen_base():
    b = c.Block("gen-kitchen-base-unit-1", "storage", WHITE)
    _plinth(b, 600)
    span(b, "BODY", (-300, 300), (-270, 290), (100, 860))
    span(b, "TOP", (-300, 300), (-320, 300), (860, 900), STONE)
    front(b, (-300, 300), (700, 860), -270, "top")
    front(b, (-300, 300), (100, 700), -270, "top")
    return c.centre(b)


def kitchen_sink():
    b = c.Block("gen-kitchen-sink-unit-1", "storage", WHITE)
    w = 1000
    _plinth(b, w)
    span(b, "BODY", (-w / 2, w / 2), (-270, 290), (100, 660))
    for x in ((-w / 2, -w / 2 + 18), (w / 2 - 18, w / 2)):
        span(b, "PANEL", x, (-270, 290), (660, 860))
    span(b, "PANEL", (-w / 2 + 18, w / 2 - 18), (272, 290), (660, 860))
    front(b, (-w / 2, 0), (100, 860), -270, "top")
    front(b, (0, w / 2), (100, 860), -270, "top")
    top = [(-w / 2, -320), (w / 2, -320), (w / 2, 300), (-w / 2, 300)]
    b.extrude("TOP", [top, c.rect(560, 400, 60, 0, -40)], 40, (0, 0, 880), material=STONE)
    b.extrude("BODY", [c.rect(560, 400, 60, 0, -40), c.rect(544, 384, 52, 0, -40)], 206, (0, 0, 791), material=STEEL)
    b.extrude("PLATE", c.rect(546, 386, 53, 0, -40), 8, (0, 0, 692), material=STEEL)
    b.cylinder("PLATE", 6, 90, (0, -40, 699), material=STEEL)
    b.cylinder("POST", 34, 50, (0, 225, 917), material=STEEL)
    b.pipe("POST", swan_neck(0, 225, 915, 180, 190, 60), 24, material=STEEL)
    b.box("RAIL", (90, 14, 14), (62, 225, 922), material=STEEL)
    return c.centre(b)


def kitchen_tall():
    b = c.Block("gen-kitchen-tall-oven-unit-1", "storage", WHITE)
    _plinth(b, 600)
    span(b, "BODY", (-300, 300), (-270, 290), (100, 2200))
    front(b, (-300, 300), (100, 400), -270, "top")
    front(b, (-300, 300), (400, 740), -270, "top")
    span(b, "PANEL", (-298, 298), (-292, -270), (742, 1236), DARK)     # oven door
    span(b, "PANEL", (-225, 225), (-296, -292), (820, 1110), DARK)     # its window
    span(b, "RAIL", (-240, 240), (-334, -320), (1180, 1196), STEEL)    # its handle
    for x in (-215, 215):
        span(b, "RAIL", (x - 8, x + 8), (-322, -292), (1180, 1196), STEEL)
    span(b, "PANEL", (-298, 298), (-292, -270), (1240, 1338), DARK)    # controls
    b.cylinder("RAIL", 22, 46, (-150, -303, 1289), (150, -303, 1289), axis="y", material=STEEL)
    span(b, "PANEL", (-70, 70), (-295, -292), (1265, 1313), DARK)
    front(b, (-300, 300), (1340, 2200), -270, "bottom")
    return c.centre(b)


def kitchen_wall():
    b = c.Block("gen-kitchen-wall-unit-1", "storage", WHITE)
    span(b, "BODY", (-400, 400), (-156, 175), (0, 720))
    front(b, (-400, 0), (0, 720), -156, "bottom")
    front(b, (0, 400), (0, 720), -156, "bottom")
    return c.centre(b)


# --- bathroom -----------------------------------------------------------------------------------------

def vanity():
    b = c.Block("gen-vanity-basin-1", "sanitary", OAK)
    span(b, "RAIL", (-420, 420), (-170, 230), (0, 120), DARK)
    span(b, "BODY", (-450, 450), (-211, 240), (120, 640))
    for x in ((-450, -432), (432, 450)):
        span(b, "PANEL", x, (-211, 240), (640, 820))
    span(b, "PANEL", (-432, 432), (222, 240), (640, 820))
    front(b, (-450, 450), (120, 470), -211, "top")
    front(b, (-450, 450), (470, 820), -211, "top")
    slab = [(-460, -264, 12), (460, -264, 12), (460, 240), (-460, 240)]  # overhangs the pulls
    b.extrude("TOP", [slab, c.rect(520, 300, 110, 0, -40)], 32, (0, 0, 836), material=WHITE)
    b.extrude("BODY", [c.rect(520, 300, 110, 0, -40), c.rect(496, 276, 98, 0, -40)], 130, (0, 0, 786), material=WHITE)
    b.extrude("PLATE", c.rect(498, 278, 99, 0, -40), 10, (0, 0, 726), material=WHITE)
    b.cylinder("PLATE", 6, 60, (0, -40, 734), material=STEEL)
    b.cylinder("POST", 20, 50, (0, 172, 862), material=STEEL)
    b.pipe("POST", swan_neck(0, 172, 862, 90, 120, 24), 24, material=STEEL)
    return c.centre(b)


# --- what the library needs to know ----------------------------------------------------------------------

_PLAN = ["plan", "section", "interior_axonometric", "interior_perspective"]


def _entry(build, product, variant, tags, clearance, *, priority="primary", mode="3d_furniture", plane="floor", roles=None, kg=(30, 40, "contents"), mount=None):
    front_, back, left, right = clearance
    return {"build": build, "product": product, "variant": variant, "tags": tags, "priority": priority, "mode": mode,
            "plane": plane, "roles": roles or _PLAN, "kg": kg, "mount": mount,
            "clearance_mm": {"front": front_, "back": back, "left": left, "right": right}}


CATALOGUE = [
    _entry(bed_single, "Bed, single", "oak frame, 900 x 2000 mattress, duvet and one pillow", ["bed", "single", "bedroom", "mattress", "furniture"],
           (700, 0, 0, 600), kg=(60, 80, "one occupant")),
    _entry(bed_queen, "Bed, queen", "oak frame, 1500 x 2000 mattress, duvet and two pillows", ["bed", "queen", "double", "bedroom", "mattress", "furniture"],
           (700, 0, 600, 600), kg=(90, 160, "two occupants")),
    _entry(bedside_table, "Bedside table", "oak, two drawers on tapered legs", ["bedside", "nightstand", "bedroom", "drawers", "storage"],
           (500, 0, 0, 0), priority="secondary", kg=(15, 10, "contents")),
    _entry(wardrobe_sliding, "Wardrobe, sliding doors", "two doors, 1800 wide", ["wardrobe", "closet", "bedroom", "sliding", "storage"],
           (800, 0, 0, 0), kg=(140, 120, "clothes")),
    _entry(dresser, "Dresser, six drawers", "walnut on tapered legs", ["dresser", "chest", "drawers", "bedroom", "storage"],
           (800, 0, 0, 0), kg=(60, 60, "clothes")),
    _entry(armchair_upholstered, "Armchair, upholstered", "loose seat and back cushion, oak legs", ["armchair", "lounge", "upholstered", "seating", "living room"],
           (500, 0, 100, 100), kg=(30, 80, "one occupant")),
    _entry(sofa_corner, "Sofa, corner with chaise", "three back cushions, chaise on the right", ["sofa", "sectional", "corner", "chaise", "couch", "seating", "living room"],
           (500, 0, 0, 0), kg=(120, 320, "four occupants")),
    _entry(coffee_table_rect, "Coffee table, rectangular", "oak top and shelf, round steel legs", ["coffee table", "low table", "living room", "table"],
           (400, 400, 300, 300), priority="secondary", kg=(25, 20, "items on the table")),
    _entry(bookcase, "Bookcase, tall", "open, oak, six shelves", ["bookcase", "shelving", "bookshelf", "living room", "office", "storage"],
           (800, 0, 0, 0), kg=(45, 200, "books")),
    _entry(bar_stool, "Bar stool", "round padded seat, splayed oak legs, foot rail", ["bar stool", "counter stool", "kitchen", "seating"],
           (500, 100, 100, 100), priority="secondary", kg=(8, 80, "one occupant")),
    _entry(meeting_table, "Meeting table", "2400 x 1100, rounded walnut top, two pedestals", ["meeting table", "conference", "boardroom", "office", "table"],
           (900, 900, 900, 900), kg=(95, 60, "items on the table")),
    _entry(kitchen_base, "Kitchen base unit", "600 module, drawer over door, stone worktop", ["kitchen", "base unit", "cabinet", "counter", "worktop"],
           (1000, 0, 0, 0), priority="fixed", kg=(70, 60, "contents")),
    _entry(kitchen_sink, "Kitchen sink unit", "1000 module, undermounted bowl and tap", ["kitchen", "sink", "base unit", "cabinet", "tap"],
           (1000, 0, 0, 0), priority="fixed", kg=(90, 50, "contents and water")),
    _entry(kitchen_tall, "Kitchen tall unit with oven", "600 module, built-in oven, two drawers", ["kitchen", "tall unit", "oven", "larder", "cabinet"],
           (1000, 0, 0, 0), priority="fixed", kg=(110, 60, "contents")),
    _entry(kitchen_wall, "Kitchen wall unit", "800 module, two doors", ["kitchen", "wall unit", "cabinet", "cupboard"],
           (1000, 0, 0, 0), priority="fixed", plane="wall", mount=1400, kg=(30, 50, "contents")),
    _entry(vanity, "Vanity basin", "two drawers, inset basin and tap", ["vanity", "basin", "washbasin", "bathroom", "sanitary"],
           (700, 0, 100, 100), priority="fixed", mode="3d_fixture", roles=["plan", "section", "axonometric"], kg=(60, 80, "one user")),
]
