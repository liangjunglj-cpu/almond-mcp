"""Suggested CO2-laser settings: STARTING POINTS for a test grid, not a material database.

Every machine, tube, lens, focus and sheet batch differs: run a small test grid (speed across, power
down) on an offcut of the same sheet before cutting a job, and keep the setting that just cuts
through cleanly. The figures are Almond's own rounded values, worked out from public, widely
shared rules of thumb (docs/laser-cut.md lists the sources); no material database is copied.

How the table works:

* one reference cut per material and laser class (40 W hobby/K40, 60 W school or fab-lab tube,
  100 W) at a reference thickness: speed in mm/s, power in percent of the tube;
* another thickness scales the cutting speed with reference/thickness (energy per millimetre of cut
  grows with the depth); below the class's slowest useful speed the cut is split into passes;
* a score (a light line that does not go through: where parts land) runs about three times the
  reference cutting speed at under half its power, and an engraved label line about twice the speed
  at half the power; neither depends on the thickness;
* power is kept between 12 % (many tubes do not fire reliably lower) and the class's ceiling.
"""
from __future__ import annotations

import math

CLASSES = (40, 60, 100)
CLASS_NAMES = {40: "40 W (K40 / hobby desktop)", 60: "60 W (school / fab-lab)", 100: "100 W (production)"}
# the slowest cutting speed worth running in one pass, and the fastest vector line, per class (mm/s)
_SLOWEST = {40: 3.0, 60: 4.0, 100: 5.0}
_FASTEST_LINE = {40: 80.0, 60: 120.0, 100: 150.0}
_MAX_POWER = {40: 85, 60: 80, 100: 75}   # a tube is kept below full power for its life

# material type -> (reference thickness mm, {class: (cut speed mm/s, cut power %)}, notes)
REFERENCE = {
    "plywood": (3.0, {40: (6.0, 80), 60: (12.0, 65), 100: (22.0, 55)},
                "Birch/poplar laser ply. Glue lines and knots vary: a sheet may need a second pass in places."),
    "mdf": (3.0, {40: (6.0, 80), 60: (13.0, 65), 100: (20.0, 55)},
            "Smokes heavily and soots the lens: good extraction and air assist; clean the lens after."),
    "basswood": (3.0, {40: (8.0, 70), 60: (15.0, 60), 100: (25.0, 50)}, "Cuts cleanly; edges brown less at speed."),
    "balsa": (3.0, {40: (12.0, 50), 60: (20.0, 40), 100: (30.0, 30)},
              "Soft and light: little power needed. It catches fire easily: never leave the laser."),
    "acrylic": (3.0, {40: (7.0, 80), 60: (14.0, 70), 100: (25.0, 50)},
                "Cast acrylic cuts with a polished edge (extruded melts back). Leave the backing film on to stop "
                "marks; low air assist gives the clearest edge."),
    "greyboard": (2.0, {40: (10.0, 60), 60: (20.0, 50), 100: (35.0, 40)},
                  "Greyboard / chipboard / Finnish board. Charring at the edge is normal; flip a part to hide it."),
    "cardboard": (3.0, {40: (20.0, 45), 60: (35.0, 35), 100: (50.0, 30)},
                  "Corrugated card is a fire risk: air assist on, never leave the laser while it runs."),
    "foamboard": (5.0, {40: (15.0, 40), 60: (25.0, 30), 100: (40.0, 25)},
                  "PVC-free foam board only. The foam core melts back and can ignite: many labs cut only the "
                  "face paper with the laser, or cut foam board with a knife."),
    "card": (0.5, {40: (30.0, 30), 60: (50.0, 25), 100: (80.0, 15)},
             "Paper card stock. Hold it flat (pins or a honeycomb with tape): a lifted sheet burns."),
}

SAFETY = ("Never laser PVC, vinyl, polycarbonate, ABS or a material you cannot identify (chlorine and cyanide "
          "fumes, fire). Run extraction and air assist, and never leave the laser while it cuts.")
CAVEAT = ("Starting points from public rules of thumb, not tested on your machine: run a test grid on an "
          "offcut of the same sheet first. Every machine differs.")


def laser_class(power_w: float) -> int:
    """The class whose table is used for a tube of ``power_w`` watts."""
    p = float(power_w)
    return 40 if p < 50 else 60 if p < 80 else 100


def _speed(value: float) -> float:
    return round(value * 2) / 2 if value < 10 else float(round(value))


def _power(value: float, ceiling: int) -> int:
    return int(max(12, min(ceiling, 5 * round(value / 5))))


def suggest(kind: str, thickness_mm: float, power_w: float = 60.0) -> dict | None:
    """Settings to start the test grid from, for one material type and thickness, or None for the
    generic "board" (no material known)."""
    row = REFERENCE.get(kind)
    if row is None:
        return None
    klass = laser_class(power_w)
    t_ref, table, note = row
    speed, power = table[klass]
    ceiling = _MAX_POWER[klass]
    t = max(0.1, float(thickness_mm))
    cut = speed * t_ref / t
    passes = 1
    if cut < _SLOWEST[klass]:
        passes = math.ceil(_SLOWEST[klass] / cut)
        cut *= passes
    line_max = _FASTEST_LINE[klass]
    return {
        "laser_class": CLASS_NAMES[klass],
        "laser_w": klass,
        "cut": {"speed_mm_s": _speed(min(cut, line_max)), "power_pct": _power(power, ceiling), "passes": passes},
        "score": {"speed_mm_s": _speed(min(3 * speed, line_max)), "power_pct": _power(0.4 * power, ceiling), "passes": 1},
        "engrave": {"speed_mm_s": _speed(min(2 * speed, line_max)), "power_pct": _power(0.5 * power, ceiling),
                    "passes": 1},
        "note": note,
        "caveat": CAVEAT,
    }


def describe(setting: dict | None, what: str) -> str:
    """'12 mm/s, 65 %, 1 pass' for one process of a suggestion ('' when there is none)."""
    if not setting:
        return ""
    s = setting[what]
    passes = s["passes"]
    return f"{s['speed_mm_s']:g} mm/s, {s['power_pct']} %" + (f", {passes} passes" if passes > 1 else "")


def table(kinds=None, thicknesses: dict | None = None) -> list:
    """Rows for the documented table: every class for every material at its reference thickness
    (or the thicknesses given per kind)."""
    rows = []
    for kind in kinds or REFERENCE:
        for t in (thicknesses or {}).get(kind, [REFERENCE[kind][0]]):
            for klass in CLASSES:
                s = suggest(kind, t, klass)
                rows.append({"material": kind, "thickness_mm": t, "laser": CLASS_NAMES[klass],
                             "cut": describe(s, "cut"), "score": describe(s, "score"), "engrave": describe(s, "engrave")})
    return rows
