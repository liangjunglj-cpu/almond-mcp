"""EXPERIMENTAL G-code from Almond's own tool paths, for Marlin and Klipper printers.

The earlier decision (docs/research-2026-12-fdm-slicers.md) was to write no G-code because every
mainstream slicer is AGPL. That still holds for their code; this writer is Almond's own work from
public descriptions of the G-code dialects (RepRap/Marlin G-code reference, Klipper's G-code
document), turning ``print_3d.plan`` into moves. It is uncalibrated: the start and end sequences
are minimal and generic, and nothing about the user's printer is known except the bed size. It is
for Marlin and Klipper printers, at the user's own risk. Bambu Lab printers are printed from the
3MF in Bambu Studio: Almond does not write ``.gcode.3mf`` and never sends anything to a printer.

``write_gcode`` writes the file; ``validate_gcode`` reads it back on its own: every move inside
the bed and above it, the filament never pulled back further than the retraction, the extruded
length equal to the estimate's filament, temperatures within the filament's limits, and the time
of the moves (the same trapezoid model) close to the estimate.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from almond_mcp import __version__
from almond_mcp.manufacture import print_3d as pr

FLAVOURS = ("marlin", "klipper")
RETRACT_MM = 0.8              # pulled back before a long travel (print_3d.RETRACT_S is its time)
RETRACT_F = 1800.0            # mm/min, 30 mm/s
END_RETRACT_MM = 2.0
Z_F = 600.0                   # mm/min for moves in z
PURGE_E_PER_MM = 0.05         # mm of filament per mm of purge line
MARGIN_MM = 0.5               # how far outside the bed a move may be before the file is refused
# filament: fan from the second layer (0-255), and the hottest nozzle and bed this writer allows
FAN = {"pla": 255, "petg": 100, "abs": 0, "tpu": 200}
LIMITS = {"pla": (235, 70), "petg": (260, 90), "abs": (280, 110), "tpu": (245, 65)}
DISCLAIMER = ("EXPERIMENTAL G-code from Almond's own tool paths. Uncalibrated: check the start sequence, "
              "temperatures, bed size and first layer for your printer before you print. For Marlin and "
              "Klipper printers only, at your own risk. Bambu Lab printers: print the 3MF from Bambu Studio.")


def _f(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _accel(flavour: str, accel: float) -> str:
    if flavour == "klipper":
        return f"SET_VELOCITY_LIMIT ACCEL={accel:.0f}"
    return f"M204 S{accel:.0f}"


def check_job(job) -> list:
    """Why G-code must not be written for this job (empty when it may)."""
    st, problems = job.settings, []
    bed = st.bed
    if any(job.size[i] > bed[i] + 1e-6 for i in range(3)):
        problems.append(f"the model ({job.size[0]:.0f} x {job.size[1]:.0f} x {job.size[2]:.0f} mm) is larger than "
                        f"the {st.printer_name} build volume")
    nozzle, plate = pr.FILAMENTS[st.filament][2], pr.FILAMENTS[st.filament][3]
    hot, warm = LIMITS[st.filament]
    if nozzle > hot or plate > warm:
        problems.append("the filament temperatures are outside this writer's limits")
    return problems


def _feed(speed: float, slow: float) -> float:
    return max(min(pr.MIN_SPEED, speed), speed / slow)


def _printing_s(step, slow: float) -> float:
    total = 0.0
    for block in step.blocks:
        items = np.split(block.points, block.starts[1:])
        total += pr.paths_time(items, _feed(block.speed, slow), block.accel)[0]
    return total


def _slowdown(step) -> float:
    """How much slower than planned to print a quick layer so that it lasts the minimum layer time,
    as the estimate has it (found by halving: short moves that never reach full speed do not slow
    down in proportion)."""
    target = step.layer_s - step.moving_s
    if step.printing_s <= 0 or target <= step.printing_s * (1 + 1e-6):
        return 1.0
    low, high = 1.0, 64.0
    if _printing_s(step, high) <= target:
        return high
    for _ in range(18):
        middle = math.sqrt(low * high)
        if _printing_s(step, middle) < target:
            low = middle
        else:
            high = middle
    return high


def write_gcode(job, path: Path, flavour: str = "marlin", plans: list | None = None) -> dict:
    """Write the job as G-code (relative extrusion, absolute positions); returns what was written.
    Raises ValueError when the job cannot be printed as it stands (see ``check_job``)."""
    flavour = str(flavour or "marlin").lower()
    if flavour not in FLAVOURS:
        raise ValueError(f"Unknown G-code flavour {flavour!r}. Known: {', '.join(FLAVOURS)}.")
    problems = check_job(job)
    if problems:
        raise ValueError("No G-code written: " + "; ".join(problems) + ".")
    st, totals = job.settings, job.totals
    plans = list(pr.plan(job)) if plans is None else plans
    bed = st.bed
    nozzle_c, bed_c = pr.FILAMENTS[st.filament][2], pr.FILAMENTS[st.filament][3]
    travel_f = st.speeds["travel"] * 60.0
    lines = [
        f"; Almond {__version__} 3D print, {st.printer_name}, {st.filament_name}",
        "; " + DISCLAIMER,
        f"; FLAVOR:{flavour.capitalize()}",
        f"; layer height {st.layer_height_mm:g} mm, nozzle {st.nozzle_mm:g} mm, {st.wall_loops} walls, "
        f"{st.infill_percent:g}% {st.infill_pattern} infill, supports {st.supports}",
        f"; estimated printing time (s): {totals['model_s']:.0f} (plus heating and homing)",
        f"; filament used [mm]: {totals['filament_m'] * 1000:.1f}",
        f"; filament used [g]: {totals['filament_g']:.2f}",
        f"; bed size [mm]: {bed[0]:g} x {bed[1]:g} x {bed[2]:g}",
        f"; LAYER_COUNT:{len(job.layers)}",
        "G21 ; millimetres",
        "G90 ; absolute positions",
        "M83 ; relative extrusion",
        f"M140 S{bed_c} ; bed",
        f"M104 S{nozzle_c} ; nozzle",
        f"M190 S{bed_c}",
        f"M109 S{nozzle_c}",
        "G28 ; home",
        "M107 ; fan off",
        f"G1 Z5 F{Z_F:.0f}",
        ";TYPE:Purge",
    ]
    # a purge line along the front-left edge of the bed
    purge_y = min(bed[1] - 10.0, 120.0)
    lines += [f"G0 X5 Y10 F{travel_f:.0f}", f"G1 Z0.3 F{Z_F:.0f}",
              f"G1 X5 Y{_f(purge_y)} E{_f((purge_y - 10) * PURGE_E_PER_MM)} F1500",
              f"G1 X5.5 Y{_f(purge_y)} F1500", f"G1 X5.5 Y10 E{_f((purge_y - 10) * PURGE_E_PER_MM)} F1500",
              f"G1 E-{_f(RETRACT_MM)} F{RETRACT_F:.0f}", f"G1 Z2 F{Z_F:.0f}"]
    retracted = True
    accel_now = None
    fan_now = 0
    top = 0.0
    extruded = 0.0
    for step in plans:
        layer = step.layer
        lines += [";LAYER_CHANGE", f";LAYER:{layer.index}", f";Z:{_f(layer.z)}", f";HEIGHT:{_f(layer.height)}",
                  f"G1 Z{_f(layer.z)} F{Z_F:.0f}"]
        top = max(top, layer.z)
        fan = 0 if layer.index == 0 else FAN[st.filament]
        if fan != fan_now:
            lines.append(f"M106 S{fan}" if fan else "M107")
            fan_now = fan
        if not step.blocks:
            continue
        slow = _slowdown(step)
        for block in step.blocks:
            lines.append(f";TYPE:{pr.FEATURE_NAMES[block.feature]}")
            if block.accel != accel_now:
                lines.append(_accel(flavour, block.accel))
                accel_now = block.accel
            feed = _feed(block.speed, slow) * 60.0
            e_per_mm = block.section / pr.FILAMENT_MM2
            ends = list(block.starts[1:]) + [len(block.points)]
            for j, (a, b) in enumerate(zip(block.starts, ends)):
                points = block.points[a:b]
                x0, y0 = points[0]
                if block.retract[j] and not retracted:
                    lines.append(f"G1 E-{_f(RETRACT_MM)} F{RETRACT_F:.0f}")
                    retracted = True
                lines.append(f"G0 X{_f(x0)} Y{_f(y0)} F{travel_f:.0f}")
                if retracted:
                    lines.append(f"G1 E{_f(RETRACT_MM)} F{RETRACT_F:.0f}")
                    retracted = False
                step_mm = np.hypot(*np.diff(points, axis=0).T)
                first, carry, at = True, 0.0, (_f(x0), _f(y0))
                for (x, y), length in zip(points[1:], step_mm):
                    carry += length * e_per_mm
                    to = (_f(x), _f(y))
                    if to == at:                         # too short to show at 0.001 mm: its filament goes with the next
                        continue
                    extruded += carry
                    lines.append(f"G1 X{to[0]} Y{to[1]} E{carry:.5f}" + (f" F{feed:.0f}" if first else ""))
                    first, carry, at = False, 0.0, to
    park_z = min(bed[2], top + 10.0)
    lines += [";TYPE:End", f"G1 E-{_f(END_RETRACT_MM)} F{RETRACT_F:.0f}", f"G1 Z{_f(park_z)} F{Z_F:.0f}",
              f"G0 X5 Y{_f(bed[1] - 10.0)} F{travel_f:.0f}", "M104 S0", "M140 S0", "M107", "M84 ; motors off",
              "; end of Almond G-code"]
    text = "\n".join(lines) + "\n"
    Path(path).write_text(text, encoding="utf-8", newline="\n")
    return {"file": str(path), "flavour": flavour, "lines": len(lines), "filament_mm": round(extruded, 1)}


_WORD = re.compile(r"([A-Z])(-?\d*\.?\d+)")


def validate_gcode(path: Path, job, tolerance: float = 0.1) -> dict:
    """Read a ``write_gcode`` file back and check it on its own terms; returns {"ok", "problems", ...}.

    Checked: every move inside the bed (a little margin) and none below z = 0 or above the build
    height; the filament never pulled back more than the end retraction; the length extruded
    (purge line apart) within 1 % of the estimate's filament; temperatures within the filament's
    limits; and the time of the moves, by the same trapezoid model (acceleration, a corner speed that
    falls with the turn), within ``tolerance`` of the estimate's printing time."""
    st = job.settings
    bed = st.bed
    hot, warm = LIMITS[st.filament]
    problems = []
    x = y = z = 0.0
    feed = 3000.0
    accel = pr.PRINTERS[st.printer][2]
    relative_e = False
    pulled = 0.0
    extruded = purge = 0.0
    seconds = 0.0
    kind = "Start"
    # extrusion moves in a row, timed together when the next move breaks the chain
    chain, chain_feed, chain_accel = [], 0.0, accel
    max_temp, max_bed = 0, 0
    homed = False

    def flush():
        nonlocal seconds, chain
        if len(chain) >= 2:
            items = [np.array(chain)]
            seconds += pr.paths_time(items, chain_feed / 60.0, chain_accel)[0]
        chain = []

    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        text = raw.split(";", 1)[0].strip()
        if raw.startswith(";TYPE:"):
            kind = raw[6:].strip()
        if not text:
            continue
        head = text.split()[0]
        if head == "SET_VELOCITY_LIMIT":
            m = re.search(r"ACCEL=(\d+\.?\d*)", text)
            if m:
                flush()
                accel = float(m.group(1))
            continue
        words = dict((k, float(v)) for k, v in _WORD.findall(text[len(head):].upper()))
        if head == "M83":
            relative_e = True
        elif head == "M82":
            problems.append(f"line {number}: absolute extrusion (M82) is not what this writer uses")
        elif head == "G28":
            homed = True
        elif head in ("M104", "M109"):
            max_temp = max(max_temp, int(words.get("S", 0)))
        elif head in ("M140", "M190"):
            max_bed = max(max_bed, int(words.get("S", 0)))
        elif head == "M204":
            flush()
            accel = words.get("S", words.get("P", accel))
        elif head in ("G0", "G1"):
            if "F" in words:
                feed = words["F"]
            nx, ny, nz = words.get("X", x), words.get("Y", y), words.get("Z", z)
            e = words.get("E", 0.0)
            if not homed and ("X" in words or "Y" in words):
                problems.append(f"line {number}: moves before homing")
            if nz < -1e-9 or nz > bed[2] + 1e-6:
                problems.append(f"line {number}: z {nz:g} is outside 0 to {bed[2]:g} mm")
            if not (-MARGIN_MM <= nx <= bed[0] + MARGIN_MM and -MARGIN_MM <= ny <= bed[1] + MARGIN_MM):
                problems.append(f"line {number}: ({nx:g}, {ny:g}) is outside the {bed[0]:g} x {bed[1]:g} mm bed")
            moved = math.hypot(nx - x, ny - y)
            if e and not relative_e:
                problems.append(f"line {number}: extrusion before M83")
            if e < 0:
                pulled -= e
                if pulled > END_RETRACT_MM + 1e-6:
                    problems.append(f"line {number}: filament pulled back {pulled:g} mm")
            elif e > 0 and moved < 1e-9:
                pulled -= e                                  # the return from a retraction
                if pulled < -1e-6:
                    problems.append(f"line {number}: more filament pushed back than was pulled")
                    pulled = 0.0
            elif e > 0:
                if pulled > 1e-6:
                    problems.append(f"line {number}: extruding while the filament is pulled back")
                if kind == "Purge":
                    purge += e
                else:
                    extruded += e
            # time: chains of extrusion moves by the corner model, the rest from rest to rest
            if e > 0 and moved > 0 and kind != "Purge":
                if not chain or abs(feed - chain_feed) > 1e-6 or chain[-1] != (x, y):
                    flush()
                    chain, chain_feed, chain_accel = [(x, y)], feed, accel
                chain.append((nx, ny))
            else:
                flush()
                distance = math.hypot(moved, nz - z) if moved or nz != z else abs(e)
                if distance > 0 and kind not in ("Start", "Purge", "End"):
                    v = feed / 60.0
                    a = pr.ACCELERATIONS["travel"] if head == "G0" else accel
                    seconds += float(pr._move_time(np.array([distance]), np.zeros(1), np.zeros(1), v, a)[0])
            x, y, z = nx, ny, nz
    flush()
    nozzle_c, bed_c = pr.FILAMENTS[st.filament][2], pr.FILAMENTS[st.filament][3]
    if max_temp > hot:
        problems.append(f"nozzle {max_temp} C is above the {hot} C this writer allows for {st.filament_name}")
    if max_bed > warm:
        problems.append(f"bed {max_bed} C is above the {warm} C this writer allows for {st.filament_name}")
    if max_temp != nozzle_c or max_bed != bed_c:
        problems.append(f"temperatures {max_temp}/{max_bed} C are not the filament's {nozzle_c}/{bed_c} C")
    estimate_mm = job.totals["filament_m"] * 1000.0
    if estimate_mm > 0 and abs(extruded - estimate_mm) > 0.01 * estimate_mm + 0.5:
        problems.append(f"{extruded:.0f} mm of filament extruded, the estimate is {estimate_mm:.0f} mm")
    model_s = job.totals["model_s"]
    off = abs(seconds - model_s) / model_s if model_s > 0 else 0.0
    if off > tolerance:
        problems.append(f"the moves take {seconds:.0f} s, the estimate {model_s:.0f} s ({100 * off:.0f}% apart)")
    return {"ok": not problems, "problems": problems[:20], "filament_mm": round(extruded, 1),
            "purge_mm": round(purge, 1), "time_s": round(seconds, 1), "estimate_s": round(model_s, 1),
            "time_off": round(off, 4), "max_nozzle_c": max_temp, "max_bed_c": max_bed}
