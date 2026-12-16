"""Nesting of laser-cut parts on sheets (docs/laser-cut.md, "Sheets").

Rectangle packing made to waste less on architecture models:

* each part is packed by its bounding rectangle, turned to the smallest one first (laser_cut._lay_flat);
* two parts that leave much of their rectangles empty (gables, L-shaped walls, stair stringers) are
  tried as a pair, the second turned 180 degrees and slid against the first, and packed as one
  rectangle when that saves at least an eighth of the area;
* the openings of a part (windows, doors) become free space that small parts are packed into;
* several sort orders and fitting rules are tried (maximal rectangles), and the packing with the fewest
  sheets is kept, then the one that leaves the last sheet emptiest (the largest offcut);
* ``grain=True`` locks the rotation: parts keep their direction (a wall's length along the sheet's
  width) and only turn by 180 degrees, for plywood grain.

Pure geometry (numpy, shapely); no Rhino.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon, box

_EPS = 1e-9
TIME_BUDGET_S = 2.5     # per material: the heuristics stop trying once it is spent (at least one runs)


def rotate_xy(xy, angle: int) -> np.ndarray:
    """Points turned anticlockwise about the origin by 0, 90, 180 or 270 degrees (exactly)."""
    xy = np.asarray(xy, dtype=float)[:, :2]
    x, y = xy[:, 0], xy[:, 1]
    return {0: np.column_stack((x, y)), 90: np.column_stack((-y, x)), 180: np.column_stack((-x, -y)),
            270: np.column_stack((y, -x))}[angle % 360]


def rotate_geom(geom, angle: int):
    return affinity.rotate(geom, angle % 360, origin=(0, 0)) if angle % 360 else geom


@dataclass
class Placement:
    """One copy of a part on a sheet: sheet point = rotate(part point, angle) + (dx, dy), in mm."""
    part: object
    angle: int
    dx: float
    dy: float
    copy: int = 1
    label_strokes: list = field(default_factory=list)   # in sheet mm, set by the labelling
    leader: list = field(default_factory=list)          # label off the part: strokes and the leader line
    label_text: str = ""

    def place(self, points) -> np.ndarray:
        return rotate_xy(points, self.angle) + (self.dx, self.dy)

    @property
    def shape(self):
        return affinity.translate(rotate_geom(self.part.shape, self.angle), self.dx, self.dy)


@dataclass
class Sheet:
    material: object
    index: int
    size: tuple
    oversize: bool = False
    placed: list = field(default_factory=list)   # Placement

    @property
    def parts_area(self) -> float:
        return sum(p.part.shape.area for p in self.placed)

    @property
    def used_share(self) -> float:
        return self.parts_area / (self.size[0] * self.size[1])

    @property
    def labels(self) -> list:
        seen = []
        for p in self.placed:
            if p.part.label not in seen:
                seen.append(p.part.label)
        return seen


# --- items: what is packed as one rectangle ------------------------------------------------------

@dataclass
class _Item:
    members: list          # (part, angle, ox, oy): member point = rotate(part point, angle) + (ox, oy)
    w: float
    h: float
    holes: list            # (x, y, w, h) free rectangles inside openings, in the item frame
    key: str = ""

    def turned(self) -> "_Item":
        """The item turned 90 degrees anticlockwise, lower-left corner back at the origin."""
        H = self.h
        members = [(p, (a + 90) % 360, H - oy, ox) for p, a, ox, oy in self.members]
        holes = [(H - y - h, x, h, w) for x, y, w, h in self.holes]
        return _Item(members, self.h, self.w, holes, self.key)

    @property
    def area(self) -> float:
        return sum(p.shape.area for p, *_ in self.members)


def _hole_rects(shape) -> list:
    """Axis-aligned rectangles inside the openings of a part (its own frame)."""
    out = []
    for ring in shape.interiors:
        hole = Polygon(ring)
        if hole.area < 4.0:
            continue
        x0, y0, x1, y1 = hole.bounds
        if hole.area >= 0.97 * (x1 - x0) * (y1 - y0):
            out.append((x0, y0, x1 - x0, y1 - y0))
            continue
        c = hole.representative_point()
        inner = hole.buffer(-0.01)
        for k in range(1, 12):   # shrink the bounding box about a point inside until it fits
            s = 0.85 ** k
            r = box(c.x - s * (c.x - x0), c.y - s * (c.y - y0), c.x + s * (x1 - c.x), c.y + s * (y1 - c.y))
            if inner.contains(r):
                bx0, by0, bx1, by1 = r.bounds
                out.append((bx0, by0, bx1 - bx0, by1 - by0))
                break
    return out


def _single(part) -> _Item:
    w, h = part.size
    return _Item([(part, 0, 0.0, 0.0)], w, h, _hole_rects(part.shape), part.label)


def _pair(a, b, gap: float):
    """a and b (turned 180) slid together as one item, or None when that does not save area."""
    A = a.shape
    B = rotate_geom(b.shape, 180)
    bx0, by0, _, _ = B.bounds
    B = affinity.translate(B, -bx0, -by0)
    wa, ha = a.size
    wb, hb = b.size
    best = None
    for axis in (0, 1):
        for align in (0.0, 1.0):
            if axis == 0:
                base, along = (0.0, align * (ha - hb)), (1.0, 0.0)
                reach = wa + gap
            else:
                base, along = (align * (wa - wb), 0.0), (0.0, 1.0)
                reach = ha + gap

            def at(s):
                return affinity.translate(B, base[0] + along[0] * s, base[1] + along[1] * s)

            def free(s):
                moved = at(s)
                return not moved.intersects(A) and moved.distance(A) >= gap - 1e-6

            lo, hi = 0.0, reach
            if free(lo):
                hi = lo
            else:
                for _ in range(16):
                    mid = (lo + hi) / 2
                    if free(mid):
                        hi = mid
                    else:
                        lo = mid
            moved = at(hi)
            x0, y0, x1, y1 = A.union(moved).bounds
            area = (x1 - x0 + gap) * (y1 - y0 + gap)
            if best is None or area < best[0]:
                best = (area, hi, base, along, (x0, y0, x1, y1))
    area, s, base, along, (x0, y0, x1, y1) = best
    alone = (wa + gap) * (ha + gap) + (wb + gap) * (hb + gap)
    if area > 0.875 * alone:
        return None
    # b turned 180 about the origin lies in [-wb, 0] x [-hb, 0]: (wb, hb) puts it back at the origin
    ox, oy = wb + base[0] + along[0] * s - x0, hb + base[1] + along[1] * s - y0
    members = [(a, 0, -x0, -y0), (b, 180, ox, oy)]
    holes = [(x - x0, y - y0, w, h) for x, y, w, h in _hole_rects(a.shape)]
    holes += [(ox - x - w, oy - y - h, w, h) for x, y, w, h in _hole_rects(b.shape)]
    return _Item(members, x1 - x0, y1 - y0, holes, f"{a.label}+{b.label}")


def _items(copies: list, gap: float, budget_s: float) -> list:
    """Single parts, and pairs of parts that leave much of their rectangle empty."""
    loose = [p for p in copies if p.shape.area < 0.8 * p.size[0] * p.size[1]]
    rest = [p for p in copies if p.shape.area >= 0.8 * p.size[0] * p.size[1]]
    items, used = [_single(p) for p in rest], set()
    start = time.perf_counter()
    loose.sort(key=lambda p: -p.shape.area)
    for i, a in enumerate(loose):
        if i in used:
            continue
        used.add(i)
        best = None
        if time.perf_counter() - start < budget_s:
            others = [j for j in range(len(loose)) if j not in used]
            others.sort(key=lambda j: abs(loose[j].size[0] - a.size[0]) + abs(loose[j].size[1] - a.size[1]))
            for j in others[:6]:
                item = _pair(a, loose[j], gap)
                if item is not None and (best is None or item.w * item.h < best[1].w * best[1].h):
                    best = (j, item)
        if best is None:
            items.append(_single(a))
        else:
            used.add(best[0])
            items.append(best[1])
    return items


# --- one sheet: maximal rectangles ------------------------------------------------------------------

_RULES = ("bssf", "blsf", "baf", "bl")


class _Bin:
    """Maximal-rectangles packing of one sheet's usable area (each item carries the gap on its right
    and top). The openings of placed parts are added as free rectangles."""

    def __init__(self, width: float, height: float):
        self.free = [(0.0, 0.0, width, height)]
        self.used = 0.0

    def best(self, w: float, h: float, rule: str, turn: bool):
        best = None
        for fx, fy, fw, fh in self.free:
            for turned, (pw, ph) in ((False, (w, h)), (True, (h, w))) if turn else ((False, (w, h)),):
                if pw <= fw + _EPS and ph <= fh + _EPS:
                    dw, dh = fw - pw, fh - ph
                    if rule == "bssf":
                        score = (min(dw, dh), max(dw, dh))
                    elif rule == "blsf":
                        score = (max(dw, dh), min(dw, dh))
                    elif rule == "baf":
                        score = (fw * fh - pw * ph, min(dw, dh))
                    else:
                        score = (fy + ph, fx)
                    score = (*score, fy, fx, turned)
                    if best is None or score < best[0]:
                        best = (score, fx, fy, pw, ph, turned)
        return best

    def place(self, x: float, y: float, pw: float, ph: float) -> None:
        split = []
        for fx, fy, fw, fh in self.free:
            if x >= fx + fw - _EPS or x + pw <= fx + _EPS or y >= fy + fh - _EPS or y + ph <= fy + _EPS:
                split.append((fx, fy, fw, fh))
                continue
            if x > fx + _EPS:
                split.append((fx, fy, x - fx, fh))
            if x + pw < fx + fw - _EPS:
                split.append((x + pw, fy, fx + fw - (x + pw), fh))
            if y > fy + _EPS:
                split.append((fx, fy, fw, y - fy))
            if y + ph < fy + fh - _EPS:
                split.append((fx, y + ph, fw, fy + fh - (y + ph)))
        self._set(split)
        self.used += pw * ph

    def add_free(self, rects: list) -> None:
        self._set(self.free + [r for r in rects if r[2] > 1.0 and r[3] > 1.0])

    def _set(self, rects: list) -> None:
        """Keep the free rectangles that no other one contains (of two equal ones, the first)."""
        rects = list(dict.fromkeys(r for r in rects if r[2] > 1e-6 and r[3] > 1e-6))
        if len(rects) < 2:
            self.free = rects
            return
        r = np.asarray(rects, dtype=float)
        x0, y0, x1, y1 = r[:, 0], r[:, 1], r[:, 0] + r[:, 2], r[:, 1] + r[:, 3]
        # inside[i, j]: rectangle i lies inside rectangle j
        inside = ((x0[:, None] >= x0[None, :] - _EPS) & (y0[:, None] >= y0[None, :] - _EPS)
                  & (x1[:, None] <= x1[None, :] + _EPS) & (y1[:, None] <= y1[None, :] + _EPS))
        np.fill_diagonal(inside, False)
        mutual = inside & inside.T
        later = np.triu(np.ones_like(inside), 1).T.astype(bool)     # [i, j] with j < i
        drop = (inside & ~mutual).any(axis=1) | (mutual & later).any(axis=1)
        self.free = [rects[i] for i in range(len(rects)) if not drop[i]]


def _pack(items: list, usable: tuple, gap: float, rule: str, turn: bool, global_fit: bool) -> list:
    """Bins of (item, x, y) with the item already turned as placed."""
    bins: list = []
    for item in items:
        w, h = item.w + gap, item.h + gap
        choice = None
        for k, (b, _) in enumerate(bins):
            found = b.best(w, h, rule, turn)
            if found is None:
                continue
            if not global_fit:
                choice = (k, found)
                break
            if choice is None or found[0] < choice[1][0]:
                choice = (k, found)
        if choice is None:
            b = _Bin(*usable)
            bins.append((b, []))
            found = b.best(w, h, rule, turn)
            if found is None:      # cannot happen: the caller keeps oversize items out
                raise ValueError("item larger than the sheet")
            choice = (len(bins) - 1, found)
        k, (_, x, y, pw, ph, turned) = choice
        b, placed = bins[k]
        placed_item = item.turned() if turned else item
        b.place(x, y, pw, ph)
        b.add_free([(x + hx + gap, y + hy + gap, hw - gap, hh - gap) for hx, hy, hw, hh in placed_item.holes])
        placed.append((placed_item, x, y))
    return [placed for _, placed in bins]


_ORDERS = {
    "longest side": lambda it: (-max(it.w, it.h), -min(it.w, it.h), it.key),
    "area": lambda it: (-it.w * it.h, it.key),
    "height": lambda it: (-it.h, -it.w, it.key),
    "width": lambda it: (-it.w, -it.h, it.key),
    "perimeter": lambda it: (-(it.w + it.h), it.key),
}


def nest(parts: list, margin: float, gap: float, grain: bool = False, budget_s: float = TIME_BUDGET_S) -> tuple:
    """Sheets per material for ``parts`` (each with .board.material, .shape, .size, .quantity, .label).
    Returns (sheets, report): what was tried and kept, per material."""
    sheets, report = [], []
    groups: dict = {}
    for part in parts:
        groups.setdefault(part.board.material, []).append(part)
    for mat, own_parts in groups.items():
        start = time.perf_counter()
        copies = [part for part in own_parts for _ in range(part.quantity)]
        usable = (mat.sheet_mm[0] - 2 * margin + gap, mat.sheet_mm[1] - 2 * margin + gap)

        def fits(w, h):
            return (w + gap <= usable[0] + _EPS and h + gap <= usable[1] + _EPS) or (
                not grain and h + gap <= usable[0] + _EPS and w + gap <= usable[1] + _EPS)

        big = [p for p in copies if not fits(*p.size)]
        small = [p for p in copies if fits(*p.size)]
        items = [it for it in _items(small, gap, budget_s / 4) if fits(it.w, it.h)]
        paired = {id(p) for it in items for p, *_ in it.members}
        items += [_single(p) for p in small if id(p) not in paired]      # pairs too large go back as singles
        best, tried = None, 0
        for order_name, order in _ORDERS.items():
            for rule in _RULES:
                for global_fit in (False, True):
                    if tried and time.perf_counter() - start > budget_s:
                        break
                    tried += 1
                    packed = _pack(sorted(items, key=order), usable, gap, rule, not grain, global_fit)
                    last = sum(it.area for it, *_ in packed[-1]) if packed else 0.0
                    score = (len(packed), last)
                    if best is None or score < best[0]:
                        best = (score, packed, f"{order_name}, {rule}, {'best sheet' if global_fit else 'first sheet'}")
        own: list = []
        for packed in (best[1] if best else []):
            sheet = Sheet(mat, 0, tuple(mat.sheet_mm))
            copy_no: dict = {}
            for item, x, y in packed:
                for part, angle, ox, oy in item.members:
                    copy_no[id(part)] = copy_no.get(id(part), 0) + 1
                    sheet.placed.append(Placement(part, angle, margin + x + ox, margin + y + oy, copy_no[id(part)]))
            own.append(sheet)
        for part in big:
            w, h = part.size
            sheet = Sheet(mat, 0, (w + 2 * margin, h + 2 * margin), oversize=True)
            sheet.placed.append(Placement(part, 0, margin, margin))
            own.append(sheet)
            locked = grain and h + gap <= usable[0] + _EPS and w + gap <= usable[1] + _EPS
            note = (f"FLAG {w:.0f} x {h:.0f} mm does not fit a {mat.sheet_mm[0]:g} x {mat.sheet_mm[1]:g} mm sheet"
                    + (" with the grain locked (it would fit turned)" if locked else "")
                    + ": split the part in the model or use a larger sheet")
            if note not in part.notes:
                part.notes.append(note)
        for k, sheet in enumerate(own, 1):
            sheet.index = k
        sheets.extend(own)
        report.append({"material": mat.name, "kept": best[2] if best else None, "tried": tried,
                       "pairs": sum(1 for it in items if len(it.members) > 1),
                       "in_openings": sum(1 for s in own for p in s.placed if _inside_opening(p, s)),
                       "seconds": round(time.perf_counter() - start, 2)})
    return sheets, report


def _inside_opening(placement: Placement, sheet: Sheet) -> bool:
    """Is this part packed inside the opening of another part on the sheet?"""
    if not placement.part.size[0] or len(sheet.placed) < 2:
        return False
    c = placement.shape.representative_point()
    for other in sheet.placed:
        if other is placement or not other.part.shape.interiors:
            continue
        outline = Polygon(other.shape.exterior)
        if outline.contains(c):
            return True
    return False
