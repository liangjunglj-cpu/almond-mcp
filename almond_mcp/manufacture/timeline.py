"""The print as it happens in time, for the tool-path viewer of the Manufacture panel.

``write_timeline`` writes ``print_timeline.bin`` beside the STL, 3MF and report: every point of
every tool path in the order it is printed, with the time the nozzle reaches it, from the same plan
as the estimate (``print_3d.plan``), so the viewer's clock ends on the estimate. The panel reads it
through the Rhino bridge (ManufactureWorkspace.cs) and draws it with WebGL (library_ui/print-viewer.js).

Layout, little-endian::

    b"ALMT", uint32 version, uint32 n, header JSON (UTF-8, padded with spaces to 4 bytes)
    float32 t[n]       seconds since the first layer starts (the warm-up is in the header)
    uint16  x[n], y[n] position: origin + q * step, in mm on the bed
    uint16  layer[n]
    uint8   kind[n]    bits 0-4 the line type (print_3d.FEATURES), bit 7 a travel ends here (a new
                       path starts), bit 6 the filament was pulled back for that travel

A big print is thinned to stay under ``POINTS``: points closer than a tolerance along a path are
dropped (the ends of every path stay, with their times), and the header says by how much.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np

from almond_mcp.manufacture import print_3d as pr

MAGIC = b"ALMT"
VERSION = 1
POINTS = 1_000_000            # about 11 MB
NAME = "print_timeline.bin"
START, RETRACT = 0x80, 0x40


def _stream(job, plans: list) -> tuple:
    """Every point in print order: (x, y, t, layer, kind) arrays and per-layer rows."""
    xs, ys, ts, layers, kinds, rows = [], [], [], [], [], []
    clock, count = 0.0, 0
    for step in plans:
        layer = step.layer
        start = clock
        stretch = step.stretch
        cursor = clock + pr.LAYER_CHANGE_S * stretch if step.blocks else clock
        first = count
        for block in step.blocks:
            m = len(block.points)
            dt = np.concatenate(([0.0], block.seconds)) * stretch
            dt[block.starts] += block.travel_s * stretch
            t = cursor + np.cumsum(dt)
            kind = np.full(m, block.feature, dtype=np.uint8)
            kind[block.starts] |= START
            kind[block.starts[block.retract]] |= RETRACT
            xs.append(block.points[:, 0]), ys.append(block.points[:, 1]), ts.append(t)
            layers.append(np.full(m, layer.index, dtype=np.uint16)), kinds.append(kind)
            cursor = float(t[-1])
            count += m
        clock = start + step.layer_s
        rows.append([round(layer.z, 4), round(layer.height, 4), round(start, 3), round(clock, 3), first, count - first])
    if not xs:
        empty = np.zeros(0)
        return empty, empty, empty, np.zeros(0, dtype=np.uint16), np.zeros(0, dtype=np.uint8), rows
    return (np.concatenate(xs), np.concatenate(ys), np.concatenate(ts), np.concatenate(layers),
            np.concatenate(kinds), rows)


def _thin(x, y, kind, tolerance: float) -> np.ndarray:
    """Which points stay: the ends of every path, and a point every ``tolerance`` mm along it."""
    n = len(x)
    if tolerance <= 0 or n == 0:
        return np.ones(n, dtype=bool)
    start = (kind & START) != 0
    start[0] = True
    end = np.zeros(n, dtype=bool)
    end[:-1] = start[1:]
    end[-1] = True
    step = np.hypot(np.diff(x, prepend=x[0]), np.diff(y, prepend=y[0]))
    step[start] = 0.0
    along = np.cumsum(step)
    path = np.cumsum(start) - 1
    base = along[np.flatnonzero(start)][path]          # the distance at the start of each point's path
    bucket = np.floor((along - base) / tolerance)
    new = np.ones(n, dtype=bool)
    new[1:] = (bucket[1:] != bucket[:-1]) | start[1:]
    return new | start | end


def write_timeline(job, path: Path, plans: list | None = None, budget: int = POINTS) -> dict:
    """Write the timeline of ``job`` to ``path``; returns what went into it."""
    plans = list(pr.plan(job)) if plans is None else plans
    x, y, t, layer, kind, rows = _stream(job, plans)
    full = len(x)
    tolerance, keep = 0.0, np.ones(full, dtype=bool)
    while keep.sum() > budget and tolerance < 64:
        tolerance = 0.25 if tolerance == 0 else tolerance * 2
        keep = _thin(x, y, kind, tolerance)
    if keep.sum() > budget:                            # still too many paths: keep every k-th of them, ends first
        starts = np.flatnonzero((kind & START) != 0)
        every = math.ceil(keep.sum() / budget)
        path = np.cumsum((kind & START) != 0) - 1
        keep &= (path % every == 0) | (np.arange(full) == starts[-1])
    x, y, t, layer, kind = x[keep], y[keep], t[keep], layer[keep], kind[keep]
    count = len(x)
    before = np.concatenate(([0], np.cumsum(keep)))     # points kept before each point: where each layer starts now
    for row in rows:
        first, many = row[4], row[5]
        row[4], row[5] = int(before[first]), int(before[first + many] - before[first])
    st = job.settings
    lo = np.array((min(0.0, float(x.min())) if count else 0.0, min(0.0, float(y.min())) if count else 0.0))
    hi = np.array((max(st.bed[0], float(x.max())) if count else st.bed[0], max(st.bed[1], float(y.max())) if count else st.bed[1]))
    scale = np.maximum(hi - lo, 1e-6) / 65535.0
    qx = np.round((x - lo[0]) / scale[0]).astype("<u2") if count else np.zeros(0, "<u2")
    qy = np.round((y - lo[1]) / scale[1]).astype("<u2") if count else np.zeros(0, "<u2")
    totals = job.totals
    header = {
        "format": "almond-print-timeline", "version": VERSION, "points": count, "points_before_thinning": full,
        "thinned_mm": tolerance, "origin": [float(lo[0]), float(lo[1])], "step": [float(scale[0]), float(scale[1])],
        "bed": list(st.bed), "size": [round(v, 3) for v in job.size], "printer": st.printer_name,
        "filament": st.filament_name, "filament_colour": "#%02x%02x%02x" % st.colour,
        "layer_height_mm": st.layer_height_mm, "infill_pattern": st.infill_pattern,
        "features": [[name, "#%02x%02x%02x" % colour, round(st.width(width_key), 3)]
                     for name, colour, _speed, _accel, width_key in pr.FEATURES],
        "layers": rows, "model_s": round(totals.get("model_s", 0.0), 3), "prepare_s": totals.get("prepare_s", pr.PREPARE_S),
        "total_s": round(totals.get("total_s", 0.0), 3),
    }
    text = json.dumps(header, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    with open(path, "wb") as handle:
        handle.write(MAGIC + struct.pack("<II", VERSION, count) + struct.pack("<I", len(text)) + text)
        handle.write(t.astype("<f4").tobytes())
        handle.write(qx.tobytes())
        handle.write(qy.tobytes())
        handle.write(layer.astype("<u2").tobytes())
        handle.write(kind.astype(np.uint8).tobytes())
    return {"file": str(path), "points": count, "points_before_thinning": full, "thinned_mm": tolerance,
            "bytes": Path(path).stat().st_size}


def read_timeline(path: Path) -> dict:
    """The arrays of a timeline file (the viewer's reading, in Python, for the tests)."""
    raw = Path(path).read_bytes()
    if raw[:4] != MAGIC:
        raise ValueError("Not a print timeline.")
    version, count, size = struct.unpack_from("<III", raw, 4)
    if version != VERSION:
        raise ValueError(f"Timeline version {version} is not {VERSION}.")
    header = json.loads(raw[16:16 + size])
    at = 16 + size
    t = np.frombuffer(raw, "<f4", count, at)
    at += 4 * count
    qx = np.frombuffer(raw, "<u2", count, at)
    qy = np.frombuffer(raw, "<u2", count, at + 2 * count)
    layer = np.frombuffer(raw, "<u2", count, at + 4 * count)
    kind = np.frombuffer(raw, np.uint8, count, at + 6 * count)
    if at + 7 * count != len(raw):
        raise ValueError("The timeline is cut short.")
    ox, oy = header["origin"]
    sx, sy = header["step"]
    return {"header": header, "t": t, "x": ox + qx * sx, "y": oy + qy * sy, "layer": layer,
            "feature": kind & 0x1F, "start": (kind & START) != 0, "retract": (kind & RETRACT) != 0}
