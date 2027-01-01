"""The live-view hand-off: a folder the running solver writes and Rhino's display conduit reads.

Files (little-endian; every write goes to a temporary name and is renamed, so a reader never sees half):
  grid.bin     b"AWG1", int32 rows, int32 cols, float32 points[rows*cols*3] (document units),
               uint8 valid[rows*cols]
  context.bin  b"AWC1", int32 n, float32 triangles[n*9] (optional massing not in the document)
  frame.bin    b"AWF1", int32 index, float32 values[rows*cols] (NaN = no value), float32 vectors[rows*cols*2]
               (world x, y wind velocity, m/s)
  status.json  {"index", "state", "progress", "metric", "unit", "vmin", "vmax", "title", "label", "run_id",
                "flow_throughs", "simulated_time_s", "done", "result"?}
The conduit polls status.json; when "index" changes it reads frame.bin. grid.bin changes only between runs
(its "grid" counter in status.json tells the conduit to reload it).
"""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import numpy as np

GRID_MAGIC = b"AWG1"
FRAME_MAGIC = b"AWF1"
CONTEXT_MAGIC = b"AWC1"


def _atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    for _ in range(50):                               # a reader may hold the file open for a moment (Windows)
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            import time
            time.sleep(0.01)
    os.replace(tmp, path)


class FrameWriter:
    def __init__(self, folder: str | Path, points: np.ndarray, valid: np.ndarray, metric: str = "ratio",
                 vmin: float = 0.0, vmax: float = 2.0, ref_speed: float = 1.0, label: str = "", run_id: str = ""):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        rows, cols = valid.shape
        self.rows, self.cols = rows, cols
        self.metric, self.ref = metric, float(ref_speed)
        self.index = 0
        prev = self._status()
        self.grid = int(prev.get("grid", 0)) + 1
        self.base = {"metric": metric, "unit": "-" if metric == "ratio" else "m/s", "vmin": vmin, "vmax": vmax,
                     "title": ("Wind speed ratio at pedestrian height (1 = open ground)" if metric == "ratio"
                               else "Mean wind speed at pedestrian height"),
                     "label": label, "run_id": run_id, "grid": self.grid, "rows": rows, "cols": cols}
        head = GRID_MAGIC + struct.pack("<ii", rows, cols)
        _atomic(self.dir / "grid.bin", head + np.asarray(points, "<f4").tobytes() + np.asarray(valid, np.uint8).tobytes())
        self._write_status({"index": 0, "state": "starting", "progress": 0.0, "done": False})

    def _status(self) -> dict:
        try:
            return json.loads((self.dir / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_status(self, extra: dict) -> None:
        _atomic(self.dir / "status.json", json.dumps({**self.base, **extra}).encode("utf-8"))

    def write(self, fr: dict) -> None:
        self.index += 1
        speed = np.asarray(fr["speed"], float)
        vals = speed / self.ref if self.metric == "ratio" else speed
        vec = np.asarray(fr["vector"], float)[..., :2]
        data = FRAME_MAGIC + struct.pack("<i", self.index) + vals.astype("<f4").tobytes() + vec.astype("<f4").tobytes()
        _atomic(self.dir / "frame.bin", data)
        self._write_status({"index": self.index, "state": fr["state"], "progress": fr["progress"],
                            "flow_throughs": fr["flow_throughs"], "simulated_time_s": fr["simulated_time_s"],
                            "done": False})

    def finish(self, result: dict) -> None:
        h = result.get("headline", {})
        self._write_status({"index": self.index, "state": result.get("performance", {}).get("state", "done"),
                            "progress": 1.0, "done": True, "run_id": result.get("run_id", ""),
                            "summary": {k: h.get(k) for k in ("max_ratio", "max_speed_ms", "area_ratio_over_1_2_pct")}})

    def fail(self, message: str) -> None:
        self._write_status({"index": self.index, "state": "error", "progress": 1.0, "done": True, "message": message[:400]})


def write_context(folder: str | Path, triangles: np.ndarray) -> None:
    """context.bin: b"AWC1", int32 n, float32 triangles[n*3*3] (document units). Massing that is not in the
    Rhino document (blocks=...), drawn by the view as light grey context."""
    tri = np.asarray(triangles, dtype="<f4").reshape(-1, 3, 3)
    _atomic(Path(folder) / "context.bin", CONTEXT_MAGIC + struct.pack("<i", len(tri)) + tri.tobytes())


def read_grid(folder: str | Path) -> tuple[np.ndarray, np.ndarray]:
    b = (Path(folder) / "grid.bin").read_bytes()
    assert b[:4] == GRID_MAGIC
    rows, cols = struct.unpack("<ii", b[4:12])
    n = rows * cols
    pts = np.frombuffer(b, "<f4", n * 3, 12).reshape(rows, cols, 3)
    valid = np.frombuffer(b, np.uint8, n, 12 + n * 12).reshape(rows, cols).astype(bool)
    return pts, valid


def read_frame(folder: str | Path, rows: int, cols: int) -> tuple[int, np.ndarray, np.ndarray]:
    b = (Path(folder) / "frame.bin").read_bytes()
    assert b[:4] == FRAME_MAGIC
    idx = struct.unpack("<i", b[4:8])[0]
    n = rows * cols
    vals = np.frombuffer(b, "<f4", n, 8).reshape(rows, cols)
    vec = np.frombuffer(b, "<f4", n * 2, 8 + n * 4).reshape(rows, cols, 2)
    return idx, vals, vec
