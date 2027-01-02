"""3D-print preparation: Rhino solids and meshes -> a sliced preview, time, filament, STL and 3MF.

The pipeline (docs/3d-print.md):

1. ``extract_script`` has Rhino mesh every chosen object (polysurfaces, extrusions, SubDs, meshes,
   blocks) and write the triangles in millimetres at print size.
2. ``slice_job`` is a planar FDM slicer, with no Rhino:

   * each object is cut into layers (even-odd per object, so open or inside-out meshes still
     slice; objects that overlap are merged);
   * every layer gets its walls, its top and bottom shells (found from the layers above and
     below), sparse infill in the chosen pattern, bridges over air, a brim, and supports under
     overhangs steeper than the threshold, down to the bed or to the model;
   * every extrusion is timed with a trapezoid speed profile (acceleration, corner slow-down,
     the filament's flow limit, minimum layer time) and weighed.

   Whatever a printer would not make as drawn is flagged with what to change: open meshes,
   features thinner than one line, overhangs with supports off, a model larger than the bed.
3. ``write_files`` writes the STL and 3MF to print from, the report, the timeline the panel's
   tool-path viewer plays (timeline.py) and, when asked, EXPERIMENTAL G-code for Marlin and
   Klipper printers (gcode.py); ``bake_script`` adds the preview to Rhino on ALMOND-PRINT::*
   layers: the printed body with its layer steps, the supports, the bed, and the tool paths
   coloured by line type.

``run`` is the three steps against anything that runs the scripts in Rhino: the bridge for the
prepare_3d_print MCP tool, the AlmondPrint3D Rhino command for ``main`` (``almond-mcp print``).

The settings carry the names and stock values people know from Bambu Studio, taken from public
documentation (docs/research-2026-12-fdm-slicers.md). The engine is an independent implementation
in numpy and shapely: it shares no code with Bambu Studio, OrcaSlicer, PrusaSlicer, Slic3r or
Cura, all of which are AGPL. The sparse-infill patterns are drawn from their geometric
definitions (infill.py). G-code is optional and experimental: print a Bambu Lab printer from the
3MF in Bambu Studio. The time and filament are estimates, to compare options and to plan, not a promise.
"""
from __future__ import annotations

import json
import math
import re
import struct
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from almond_mcp import __version__, paths
from almond_mcp.manufacture import infill, placement
from almond_mcp.manufacture.infill import gyroid, hatch  # noqa: F401  (the tests and older callers use them from here)

LAYER_ROOT = "ALMOND-PRINT"
MAX_OBJECTS = 2000
MAX_TRIANGLES = 3_000_000
MAX_LAYERS = 4000
MESH_TOLERANCE_MM = 0.01      # chord error of the meshes Rhino makes, at print size
PREVIEW_POINTS = 1_500_000    # tool-path points added to Rhino before layers are skipped
PREVIEW_CURVES = 12_000       # tool-path curves added to Rhino before layers are skipped (each is a Rhino object)
PREVIEW_VERTICES = 1_200_000  # vertices of the printed body before its steps are merged
PREPARE_S = 390.0             # heating, levelling and purging before the first layer (two Bambu samples: 6-7 min)
MIN_LAYER_S = 6.0             # a layer is slowed to last this long so it can cool (the PLA figure)
MIN_SPEED = 20.0              # ... but not below this speed
CORNER_SPEED = 9.0            # mm/s carried through a sharp corner
RETRACT_S = 0.06              # one retraction and its return (0.8 mm at 30 mm/s, each way)
FILAMENT_MM2 = math.pi * (1.75 / 2) ** 2

EMPTY = Polygon()

# Line types, as a slicer's preview names them: (name, colour, speed key, acceleration key, width key).
# The colours follow the familiar slicer previews but are pulled apart so that no two neighbours in
# a print read alike: warm walls, brick infill, purple solid, pink top, blue bottom, sky bridge,
# green support (dark under the model), brown brim.
FEATURES = (
    ("Outer wall", (255, 125, 56), "outer_wall", "outer_wall", "outer_wall"),
    ("Inner wall", (255, 210, 63), "inner_wall", "normal", "inner_wall"),
    ("Sparse infill", (176, 48, 42), "sparse_infill", "normal", "sparse_infill"),
    ("Internal solid infill", (154, 92, 207), "solid_infill", "normal", "solid_infill"),
    ("Top surface", (255, 92, 157), "top_surface", "top_surface", "top_surface"),
    ("Bottom surface", (63, 111, 214), "solid_infill", "normal", "solid_infill"),
    ("Bridge", (79, 209, 232), "bridge", "normal", "solid_infill"),
    ("Support", (60, 180, 75), "support", "normal", "support"),
    ("Support interface", (20, 92, 37), "support_interface", "normal", "support"),
    ("Brim", (150, 110, 70), "outer_wall", "normal", "initial_layer"),
)
OUTER, INNER, SPARSE, SOLID, TOP, BOTTOM, BRIDGE, SUPPORT, INTERFACE, BRIM = range(len(FEATURES))
FEATURE_NAMES = tuple(f[0] for f in FEATURES)

# Build volumes in mm (x, y, z) and the normal printing acceleration in mm/s2.
PRINTERS = {
    "a1mini": ("Bambu Lab A1 mini", (180.0, 180.0, 180.0), 6000.0),
    "a1": ("Bambu Lab A1", (256.0, 256.0, 256.0), 6000.0),
    "p1s": ("Bambu Lab P1S", (256.0, 256.0, 256.0), 10000.0),
    "x1c": ("Bambu Lab X1 Carbon", (256.0, 256.0, 256.0), 10000.0),
    "p2s": ("Bambu Lab P2S", (256.0, 256.0, 256.0), 10000.0),
    "h2s": ("Bambu Lab H2S", (340.0, 320.0, 340.0), 10000.0),
    "h2d": ("Bambu Lab H2D", (325.0, 320.0, 325.0), 10000.0),
    "generic": ("Generic 220 x 220 x 250", (220.0, 220.0, 250.0), 3000.0),
}

# name, density g/cm3, nozzle C, bed C, flow limit mm3/s, colour of the preview
FILAMENTS = {
    "pla": ("PLA", 1.24, 220, 55, 21.0, (236, 236, 228)),
    "petg": ("PETG", 1.27, 240, 70, 18.0, (212, 226, 236)),
    "abs": ("ABS", 1.05, 265, 90, 16.0, (232, 228, 216)),
    "tpu": ("TPU 95A", 1.22, 230, 35, 12.0, (60, 60, 64)),
}

PATTERNS = infill.PATTERNS
SUPPORTS = ("off", "normal", "buildplate", "tree")
TREE_TIPS = 4000              # contact points of a tree before they are spaced wider
TREE_FOOT_MM = 1.5            # a trunk widens over this height above the bed, to hold on to it
TREE_RING_MM = 2.4            # the preview of a branch is a tube with a ring this often
BRIMS = ("auto", "on", "off")

# mm/s, for a 0.4 mm nozzle (the stock 0.20 mm profile)
SPEEDS = {"outer_wall": 200.0, "inner_wall": 300.0, "sparse_infill": 270.0, "solid_infill": 250.0,
          "top_surface": 200.0, "bridge": 50.0, "support": 150.0, "support_interface": 80.0,
          "travel": 500.0, "initial_layer": 50.0, "initial_layer_infill": 105.0}
ACCELERATIONS = {"outer_wall": 5000.0, "top_surface": 2000.0, "initial_layer": 500.0, "travel": 10000.0}
WIDTHS = {"outer_wall": 0.42, "inner_wall": 0.45, "sparse_infill": 0.45, "solid_infill": 0.42,
          "top_surface": 0.42, "support": 0.42, "initial_layer": 0.5}   # x nozzle / 0.4
BOTTOM_LAYERS = {0.08: 7, 0.12: 5, 0.16: 4}


# --- settings -----------------------------------------------------------------------------------

@dataclass
class Settings:
    printer: str = "a1"
    filament: str = "pla"
    nozzle_mm: float = 0.4
    layer_height_mm: float = 0.2
    initial_layer_mm: float = 0.2
    wall_loops: int = 2
    top_layers: int = 5
    bottom_layers: int = 3
    infill_percent: float = 15.0
    infill_pattern: str = "grid"
    supports: str = "normal"
    support_angle: float = 30.0
    support_gap_mm: float = 0.2       # above and below a support
    support_xy_mm: float = 0.35
    support_spacing_mm: float = 2.5
    interface_layers: int = 2
    interface_spacing_mm: float = 0.5
    tree_spacing_mm: float = 4.0      # between the contact points of a tree
    tree_branch_mm: float = 1.6       # diameter of a branch under its tip
    tree_trunk_mm: float = 6.0        # ... and of the thickest trunk
    tree_angle: float = 40.0          # a branch leans at most this far from upright
    tree_taper: float = 2.0           # degrees by which a branch thickens on the way down
    tree_join_mm: float = 12.0        # branches closer than this lean towards each other
    brim: str = "auto"
    brim_width_mm: float = 5.0
    scale: float = 1.0
    cost_per_kg: float = 0.0
    speeds: dict = field(default_factory=lambda: dict(SPEEDS))

    @property
    def bed(self) -> tuple:
        return PRINTERS[self.printer][1]

    @property
    def printer_name(self) -> str:
        return PRINTERS[self.printer][0]

    @property
    def filament_name(self) -> str:
        return FILAMENTS[self.filament][0]

    @property
    def density(self) -> float:
        return FILAMENTS[self.filament][1]

    @property
    def flow_limit(self) -> float:
        return FILAMENTS[self.filament][4]

    @property
    def colour(self) -> tuple:
        return FILAMENTS[self.filament][5]

    def width(self, key: str) -> float:
        return WIDTHS[key] * self.nozzle_mm / 0.4

    def acceleration(self, key: str) -> float:
        return ACCELERATIONS.get(key, PRINTERS[self.printer][2])


def _finite(value, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number.")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}.")
    return float(value)


def _whole(value, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}.")
    return value


def _choice(value, name: str, known) -> str:
    key = re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
    for item in known:
        if key == re.sub(r"[^a-z0-9]+", "", item.lower()):
            return item
    raise ValueError(f"Unknown {name} {value!r}. Known: {', '.join(known)}.")


def settings(printer: str = "A1", filament: str = "PLA", layer_height_mm: float = 0.2, wall_loops: int = 2,
             top_layers: int | None = None, bottom_layers: int | None = None, infill_percent: float = 15.0,
             infill_pattern: str = "grid", supports: str = "normal", support_angle: float = 30.0,
             brim: str = "auto", scale: float = 1.0, nozzle_mm: float = 0.4, cost_per_kg: float = 0.0) -> Settings:
    """Checked settings; raises ValueError with a message for the tool reply.

    ``top_layers`` and ``bottom_layers`` left out follow the stock profiles: at least 1 mm of top
    shell (5 layers at 0.2 mm) and 3 bottom layers, more for thinner layers.
    """
    nozzle = _finite(nozzle_mm, "nozzle_mm", 0.2, 0.8)
    height = _finite(layer_height_mm, "layer_height_mm", 0.04, 0.8 * nozzle + 1e-9)
    out = Settings(
        printer=_choice(printer, "printer", list(PRINTERS)), filament=_choice(filament, "filament", list(FILAMENTS)),
        nozzle_mm=nozzle, layer_height_mm=height, initial_layer_mm=min(max(height, 0.2 * nozzle / 0.4), 0.8 * nozzle),
        wall_loops=_whole(wall_loops, "wall_loops", 1, 20),
        infill_percent=_finite(infill_percent, "infill_percent", 0.0, 100.0),
        infill_pattern=_choice(infill.ALIASES.get(re.sub(r"[^a-z0-9]+", "", str(infill_pattern or "").lower()),
                                                  infill_pattern), "infill_pattern", PATTERNS),
        supports=_choice(supports, "supports", SUPPORTS),
        support_angle=_finite(support_angle, "support_angle", 0.0, 89.0),
        brim=_choice(brim, "brim", BRIMS), scale=_finite(scale, "scale", 0.001, 100000.0),
        cost_per_kg=_finite(cost_per_kg, "cost_per_kg", 0.0, 100000.0))
    out.top_layers = (max(5, math.ceil(1.0 / height - 1e-9)) if top_layers is None
                      else _whole(top_layers, "top_layers", 0, 100))
    out.bottom_layers = (BOTTOM_LAYERS.get(round(height, 3), max(3, math.ceil(0.56 / height - 1e-9)) if height < 0.2 else 3)
                         if bottom_layers is None else _whole(bottom_layers, "bottom_layers", 0, 100))
    return out


# --- meshes -------------------------------------------------------------------------------------

@dataclass
class PrintObject:
    id: str
    name: str
    layer: str
    kind: str
    vertices: np.ndarray       # (n, 3) mm, welded
    faces: np.ndarray          # (m, 3) indices
    open_edges: int = 0
    odd_edges: int = 0         # edges shared by more than two triangles
    volume: float = 0.0

    @property
    def title(self) -> str:
        return self.name or f"{self.kind} {self.id[:8]}"


def weld(triangles: np.ndarray) -> tuple:
    """(vertices, faces) of a triangle soup, with coincident corners merged and slivers dropped."""
    tri = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    keys = np.round(tri.reshape(-1, 3) / 1e-4).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    faces = inverse.reshape(-1, 3)
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    return tri.reshape(-1, 3)[first], faces[keep]


def _edge_counts(faces: np.ndarray) -> tuple:
    edges = np.sort(np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]])), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int((counts == 1).sum()), int((counts > 2).sum())


def make_object(triangles, id: str = "", name: str = "", layer: str = "", kind: str = "mesh") -> PrintObject:
    v, f = weld(triangles)
    opened, odd = _edge_counts(f) if len(f) else (0, 0)
    a, b, c = (v[f[:, i]] for i in range(3)) if len(f) else (np.zeros((0, 3)),) * 3
    volume = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0) if len(f) else 0.0
    return PrintObject(id=id, name=name, layer=layer, kind=kind, vertices=v, faces=f, open_edges=opened,
                       odd_edges=odd, volume=abs(volume))


def read_export(meta: dict, blob: bytes) -> list:
    """The objects of an ``extract_script`` export: the JSON it wrote and its binary triangles."""
    if blob[:4] != b"ALMM":
        raise ValueError("Rhino wrote no meshes.")
    count = struct.unpack_from("<i", blob, 4)[0]
    rows = meta.get("objects") or []
    if count != len(rows):
        raise ValueError("The mesh export is incomplete.")
    out, at = [], 8
    for row in rows:
        n = struct.unpack_from("<i", blob, at)[0]
        at += 4
        tri = np.frombuffer(blob, dtype="<f4", count=n * 9, offset=at)
        at += n * 36
        if n:
            out.append(make_object(tri, id=str(row.get("id", "")), name=str(row.get("name", "")),
                                   layer=str(row.get("layer", "")), kind=str(row.get("kind", "mesh"))))
    return out


# --- slicing ------------------------------------------------------------------------------------

def _polys(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    kind = shapely.get_type_id(geom)
    if kind == 3:
        return [geom]
    if kind == 6:
        return list(shapely.get_parts(geom))
    if kind == 7:
        return [p for g in geom.geoms for p in _polys(g)]
    return []


def _area(geom) -> float:
    parts = _polys(geom)
    return float(shapely.area(parts).sum()) if parts else 0.0


def _clean(geom):
    """Polygons only, valid, or EMPTY."""
    if geom is None or geom.is_empty:
        return EMPTY
    if not geom.is_valid:
        geom = geom.buffer(0)
    parts = _polys(geom)
    if len(parts) > 1:
        parts = [p for p, keep in zip(parts, shapely.area(parts) > 1e-6) if keep]
    elif parts and parts[0].area <= 1e-6:
        parts = []
    if not parts:
        return EMPTY
    return parts[0] if len(parts) == 1 else shapely.multipolygons(parts)


def _even_odd(rings: list):
    """The even-odd fill of closed rings: a ring inside an odd number of others is a hole."""
    polys = []
    for ring in rings:
        if len(ring) >= 4:
            poly = Polygon(ring)
            if not poly.is_valid:
                poly = poly.buffer(0)
            polys.extend(p for p in _polys(poly) if p.area > 1e-6)
    if not polys:
        return EMPTY
    if len(polys) == 1:
        return polys[0]
    polys.sort(key=lambda p: -p.area)
    shells = np.array([Polygon(p.exterior) for p in polys], dtype=object)
    shapely.prepare(shells)
    inside = shapely.contains(shells[:, None], shells[None, :])   # [i, j]: i contains j
    np.fill_diagonal(inside, False)
    depth = inside.sum(axis=0)
    out = []
    for i, shell in enumerate(shells):
        if depth[i] % 2:
            continue
        holes = [shells[j] for j in np.flatnonzero(inside[i] & (depth == depth[i] + 1))]
        out.append(shell.difference(unary_union(holes)) if holes else shell)
    return _clean(unary_union(out))


def layer_heights(height: float, settings_: Settings) -> np.ndarray:
    """Top of every layer, from the bed."""
    first, h = settings_.initial_layer_mm, settings_.layer_height_mm
    count = 1 + max(0, math.ceil((height - first) / h - 1e-6))
    return first + h * np.arange(count)


def slice_object(obj: PrintObject, planes: np.ndarray) -> tuple:
    """One polygon set per plane (z ascending), and how many open contours were dropped."""
    v, f = obj.vertices, obj.faces
    z = v[:, 2]
    fz = z[f]
    first = np.searchsorted(planes, fz.min(axis=1), side="right")     # planes with zmin < plane <= zmax
    last = np.searchsorted(planes, fz.max(axis=1), side="right")
    count = np.maximum(last - first, 0)
    tri = np.repeat(np.arange(len(f)), count)
    if len(tri) == 0:
        return [EMPTY] * len(planes), 0
    start = np.cumsum(count) - count
    layer = first[tri] + (np.arange(len(tri)) - start[tri])
    corners = f[tri]
    above = z[corners] >= planes[layer][:, None]
    lone = np.argmax(above == (above.sum(axis=1) == 1)[:, None], axis=1)   # the corner alone on its side
    rows = np.arange(len(tri))
    a = corners[rows, lone]

    def cross(other):
        # the same edge is cut from the same end in both triangles that share it, so the points match exactly
        lo, hi = np.minimum(a, other), np.maximum(a, other)
        t = (planes[layer] - z[lo]) / (z[hi] - z[lo])
        return v[lo, :2] + t[:, None] * (v[hi, :2] - v[lo, :2])

    p, q = cross(corners[rows, (lone + 1) % 3]), cross(corners[rows, (lone + 2) % 3])
    keep = np.any(p != q, axis=1)
    p, q, layer = p[keep], q[keep], layer[keep]
    order = np.argsort(layer, kind="stable")
    p, q, layer = p[order], q[order], layer[order]
    bounds = np.searchsorted(layer, np.arange(len(planes) + 1))
    out, dropped = [], 0
    for k in range(len(planes)):
        i, j = bounds[k], bounds[k + 1]
        if j - i < 3:
            out.append(EMPTY)
            continue
        lines = shapely.linestrings(np.stack((p[i:j], q[i:j]), axis=1))
        merged = shapely.line_merge(shapely.multilinestrings(lines))
        rings, loose = [], []
        for part in shapely.get_parts(merged):
            (rings if part.is_closed else loose).append(part)
        if loose:   # loops that touch at a point, or the gaps of an open mesh
            faces, _cuts, dangles, _invalid = shapely.polygonize_full(loose)
            rings.extend(poly.exterior for poly in shapely.get_parts(faces))
            dropped += len(shapely.get_parts(dangles))
        out.append(_even_odd([np.asarray(r.coords)[:, :2] for r in rings]))
    return out, dropped


# --- tool paths ---------------------------------------------------------------------------------

def _rings(geom) -> list:
    """Every ring of a polygon set as a closed (n, 2) array."""
    parts = _polys(geom)
    if not parts:
        return []
    coords, ring = shapely.get_coordinates(shapely.get_rings(parts), return_index=True)   # outside first, then holes
    return [r for r in np.split(coords, np.flatnonzero(np.diff(ring)) + 1) if len(r) >= 4]


def _inset(geom, distance: float):
    if geom.is_empty:
        return EMPTY
    return _clean(geom.buffer(-distance, join_style="mitre", mitre_limit=2.0))


def sparse_infill(region, st: Settings, layer: int, z: float, dense=None) -> list:
    """Sparse infill lines of the chosen pattern at the chosen density (see infill.py)."""
    density = st.infill_percent / 100.0
    if region.is_empty or density <= 0:
        return []
    return infill.paths(st.infill_pattern, region, st.width("sparse_infill"), density, layer, z,
                        centre=(st.bed[0] / 2, st.bed[1] / 2), dense=dense)


@dataclass
class Layer:
    index: int
    z: float                # top of the layer
    height: float
    outline: object         # the model in this layer
    support: object = EMPTY
    paths: dict = field(default_factory=dict)   # feature index -> list of (n, 2) arrays

    def add(self, feature: int, items: list) -> None:
        items = [p for p in items if len(p) >= 2]
        if items:
            self.paths.setdefault(feature, []).extend(items)


def _thin(points: np.ndarray, apart: float) -> np.ndarray:
    """The points in their order, without those closer than ``apart`` to one already kept."""
    keep = np.ones(len(points), dtype=bool)
    for i in range(len(points) - 1):
        if keep[i]:
            keep[i + 1:] &= np.hypot(*(points[i + 1:] - points[i]).T) >= apart
    return points[keep]


def _contact_points(region, spacing: float) -> np.ndarray:
    """Where a tree touches an overhang: along its edge, a little in, then on a triangular grid
    that is the same in every layer (so a slope, which is a strip per layer, is covered evenly),
    and one point for a patch too small for either."""
    found = []
    edge = region.buffer(-0.35 * spacing, quad_segs=2)
    for ring in _rings(edge):
        line = shapely.linestrings(ring)
        length = float(shapely.length(line))
        count = max(1, round(length / spacing))
        at = shapely.line_interpolate_point(line, (np.arange(count) + 0.5) * length / count)
        found.append(shapely.get_coordinates(at))
    x0, y0, x1, y1 = region.bounds
    pitch = spacing * math.sqrt(3) / 2
    rows = np.arange(math.floor(y0 / pitch), math.ceil(y1 / pitch) + 1)
    columns = np.arange(math.floor(x0 / spacing) - 1, math.ceil(x1 / spacing) + 1)
    grid = np.column_stack(((columns[None, :] * spacing + (rows[:, None] % 2) * spacing / 2).ravel(),
                            np.repeat(rows * pitch, len(columns))))
    found.append(grid[shapely.contains_xy(region, grid[:, 0], grid[:, 1])])
    points = np.concatenate(found) if found else np.zeros((0, 2))
    parts = _polys(region)
    if len(points):
        _at, hit = shapely.STRtree(parts).query(shapely.points(points), predicate="within")
        holds = set(hit.tolist())
        parts = [p for i, p in enumerate(parts) if i not in holds]
    if parts:
        points = np.concatenate((points, shapely.get_coordinates([p.representative_point() for p in parts])))
    return _thin(points, 0.6 * spacing)


def _joined(count: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """A label per item, the same for items linked by the pairs (a, b), directly or in a chain."""
    label = np.arange(count)
    while True:
        low = np.minimum(label[a], label[b])
        new = label.copy()
        np.minimum.at(new, a, low)
        np.minimum.at(new, b, low)
        new = new[new]
        if np.array_equal(new, label):
            return label
        label = new


def _union_apart(shapes: np.ndarray):
    """The union of many polygons most of which touch no other: only those that do are merged
    (a union of a thousand separate circles is slow, a list of them is not)."""
    shapes = shapes[~shapely.is_empty(shapes)]
    if len(shapes) < 8:
        return shapely.union_all(shapes) if len(shapes) else EMPTY
    a, b = shapely.STRtree(shapes).query(shapes, predicate="intersects")
    mixed = np.zeros(len(shapes), dtype=bool)
    mixed[a[a != b]] = True
    parts = shapely.get_parts(shapes[~mixed])
    if mixed.any():
        parts = np.concatenate((parts, shapely.get_parts(shapely.union_all(shapes[mixed]))))
    parts = parts[shapely.get_type_id(parts) == 3]
    return shapely.multipolygons(parts) if len(parts) else EMPTY


def _tree_regions(outlines: list, overhang: list, wide: list, st: Settings, heights, tree: dict) -> tuple:
    """Tree supports: (support, interface, stems) regions per layer, and what was grown in
    ``tree``. The stems are the support without its interface.

    Contact points under the overhangs are the tips of branches. Each starts as a pad under the
    surface and narrows to a branch. Going down a layer at a time, a branch leans towards the open
    bed while the model is below it, leans towards a neighbour and becomes one branch with it,
    keeps clear of the model, and thickens. It ends on the bed, or on the model where it cannot
    lean far enough to pass it. This is Almond's own rule set, not a copy of any slicer's."""
    n = len(outlines)
    h = st.layer_height_mm
    gap = max(1, round(st.support_gap_mm / h))
    clear = st.support_xy_mm
    lean, taper = math.tan(math.radians(st.tree_angle)), math.tan(math.radians(st.tree_taper))
    branch, trunk = st.tree_branch_mm / 2, st.tree_trunk_mm / 2
    spacing = st.tree_spacing_mm
    area = sum(_area(o) for o in overhang)
    if area / spacing ** 2 > TREE_TIPS:
        spacing = math.sqrt(area / TREE_TIPS)
    pad = 0.55 * spacing                        # radius of the pad under the surface
    heights = np.asarray(heights, dtype=float)
    floor = np.concatenate(([0.0], np.cumsum(heights)[:-1]))       # the bottom of each layer

    # what stands between a point of a layer and the bed: everything the model is below it
    below, grown, shadow = EMPTY, EMPTY, []
    for outline in outlines:
        if not outline.is_empty and (below.is_empty or not below.covers(outline)):
            below = outline if below.is_empty else _clean(unary_union((below, outline)))
            grown = below.buffer(clear + branch, quad_segs=2)
        shadow.append(grown)

    support, interface, stems = [EMPTY] * n, [EMPTY] * n, [EMPTY] * n
    # a branch: where it is, how many tips it carries, how far below its highest tip it is, and
    # what the taper has added; its radius follows from the last three
    xy, load, depth, thick = np.zeros((0, 2)), np.zeros(0), np.zeros(0), np.zeros(0)
    base = np.zeros(0)
    tips = on_model = 0
    # for the preview: rings (x, y, z, radius) along the branches, and the pairs of rings that a
    # tube joins, upper ring first; ``last`` is the lowest ring of each branch so far
    rings, tubes, caps, made = [], [], [], 0
    last, last_z = np.zeros(0, dtype=int), np.zeros(0)

    def ring(at: np.ndarray, z, radius: np.ndarray) -> np.ndarray:
        nonlocal made
        rings.append(np.column_stack((at, np.broadcast_to(z, len(at)), radius)))
        made += len(at)
        return np.arange(made - len(at), made)

    for k in range(n - 1, -1, -1):
        outline = outlines[k]
        if len(xy):
            step = heights[k] * lean
            depth = depth + heights[k]
            thick = thick + heights[k] * taper
            base = np.minimum(trunk, branch * load ** 0.3 + thick)
            move = np.zeros_like(xy)
            if not shadow[k].is_empty:          # towards the open bed
                under = np.flatnonzero(shapely.contains_xy(shadow[k], xy[:, 0], xy[:, 1]))
                if len(under):
                    ends = shapely.get_coordinates(shapely.shortest_line(
                        shapely.points(xy[under]), shadow[k].boundary)).reshape(-1, 2, 2)
                    out = ends[:, 1] - ends[:, 0]
                    far = np.hypot(out[:, 0], out[:, 1])
                    can = (far > 1e-9) & (far <= floor[k] * lean)      # it can be out before the bed
                    move[under[can]] = out[can] / far[can, None]
            if len(xy) > 1:                     # towards the nearest neighbour
                points = shapely.points(xy)
                reach = min(st.tree_join_mm, 2 * floor[k] * lean)
                if reach > 0:
                    pair, far = shapely.STRtree(points).query_nearest(
                        points, max_distance=reach, return_distance=True, exclusive=True, all_matches=False)
                    a, b = pair
                    ok = far > 1e-9
                    a, b, far = a[ok], b[ok], far[ok]
                    pull = (xy[b] - xy[a]) / far[:, None]
                    leaning = np.abs(move[a]).sum(axis=1) > 0
                    move[a] = np.where(leaning[:, None], move[a] + 0.6 * pull, pull * np.minimum(1.0, far / (2 * step))[:, None])
            size = np.hypot(move[:, 0], move[:, 1])
            long = size > 1.0
            move[long] /= size[long, None]
            new = xy + move * step
            if not outline.is_empty:            # clear of the model in this layer
                points = shapely.points(new)
                near = shapely.distance(outline, points)
                need = clear + base
                close = np.flatnonzero(near < need)
                if len(close):
                    ends = shapely.get_coordinates(shapely.shortest_line(
                        points[close], outline.boundary)).reshape(-1, 2, 2)
                    away = ends[:, 0] - ends[:, 1]
                    far = np.hypot(away[:, 0], away[:, 1])
                    inside = near[close] <= 0
                    push = np.where(inside, -(far + need[close]), need[close] - far)
                    ok = far > 1e-9
                    new[close[ok]] += away[ok] / far[ok, None] * push[ok, None]
                    total = new - xy                                   # the whole step stays within the lean
                    size = np.hypot(total[:, 0], total[:, 1])
                    long = size > step
                    new[long] = xy[long] + total[long] * (step / size[long])[:, None]
                    stays = shapely.distance(outline, shapely.points(new)) >= clear
                    if not stays.all():                                # it rests on the model from here up
                        on_model += int((~stays).sum())
                        ends = ~stays & (last_z > floor[k] + heights[k] + 1e-9)     # down to the layer above this one
                        tubes.append(np.column_stack((last[ends], ring(xy[ends], floor[k] + heights[k], base[ends]))))
                        new, load, depth, thick, base = new[stays], load[stays], depth[stays], thick[stays], base[stays]
                        last, last_z = last[stays], last_z[stays]
            xy = new
            if len(xy) > 1:                     # branches that meet become one
                points = shapely.points(xy)
                a, b = shapely.STRtree(points).query(points, predicate="dwithin", distance=max(2 * step, 0.3))
                if (a != b).any():
                    label = _joined(len(xy), a, b)
                    names, group = np.unique(label, return_inverse=True)
                    total = np.bincount(group, load)
                    xy = np.column_stack((np.bincount(group, load * xy[:, 0]) / total,
                                          np.bincount(group, load * xy[:, 1]) / total))
                    shallow, thickest = np.full(len(names), np.inf), np.zeros(len(names))
                    np.minimum.at(shallow, group, depth)            # the pad of its youngest tip is still narrowing
                    np.maximum.at(thickest, group, thick)
                    load, depth, thick = total, shallow, thickest   # a little thicker for each tip, not their sum
                    base = np.minimum(trunk, branch * load ** 0.3 + thick)
                    met = np.bincount(group) > 1
                    fork = np.zeros(len(names), dtype=int)
                    fork[met] = ring(xy[met], floor[k], np.maximum(base, pad - depth)[met])
                    tubes.append(np.column_stack((last[met[group]], fork[group][met[group]])))
                    below_fork, below_z = np.zeros(len(names), dtype=int), np.zeros(len(names))
                    below_fork[group], below_z[group] = last, last_z
                    last, last_z = np.where(met, fork, below_fork), np.where(met, floor[k], below_z)
        source = k + 1 + gap                    # the layers in between stay empty: that is the gap
        if source < n and not overhang[source].is_empty:
            new = _contact_points(overhang[source], spacing)
            fresh = depth <= spacing            # a tip that already holds this part of the surface
            if len(new) and fresh.any():
                at, _hit = shapely.STRtree(shapely.points(xy[fresh])).query(
                    shapely.points(new), predicate="dwithin", distance=0.8 * spacing)
                new = np.delete(new, np.unique(at), axis=0)
            if len(new) and not outline.is_empty:   # right next to the model the surface is held by it
                new = new[shapely.distance(outline, shapely.points(new)) >= clear]
            if len(new):
                tips += len(new)
                xy = np.concatenate((xy, new))
                load = np.concatenate((load, np.ones(len(new))))
                depth = np.concatenate((depth, np.zeros(len(new))))
                thick = np.concatenate((thick, np.zeros(len(new))))
                base = np.concatenate((base, np.full(len(new), branch)))
                top = ring(new, floor[k] + heights[k], np.full(len(new), pad))
                caps.append(top)
                last, last_z = np.concatenate((last, top)), np.concatenate((last_z, np.full(len(new), floor[k] + heights[k])))
        if not len(xy):
            continue
        radius = np.maximum(base, pad - depth) + max(0.0, TREE_FOOT_MM - floor[k])
        points = shapely.points(xy)
        circles = shapely.buffer(points, radius, quad_segs=4)
        # clear of the model in this layer, and by the gap above and below it
        solid = [o for o in outlines[max(0, k - gap):k + gap + 1] if not o.is_empty]
        touch = np.zeros(len(xy), dtype=bool)
        for o in solid:
            touch |= shapely.distance(o, points) < radius + clear
        if touch.any():
            circles[touch] = shapely.difference(circles[touch], unary_union(solid).buffer(clear, quad_segs=2))
        young = depth < st.interface_layers * h - 1e-6
        above = [wide[j] for j in range(source, min(n, source + st.interface_layers)) if not wide[j].is_empty]
        if young.any() and above:
            interface[k] = _clean(_union_apart(circles[young]).intersection(unary_union(above)))
            stems[k] = _clean(_union_apart(circles[~young]))
            support[k] = interface[k] if stems[k].is_empty else _clean(unary_union((interface[k], stems[k])))
        else:
            support[k] = stems[k] = _clean(_union_apart(circles))
        foot = k == 0 or floor[k] <= TREE_FOOT_MM < floor[k + 1]
        due = np.flatnonzero((last_z - floor[k] >= TREE_RING_MM) | (foot & (last_z > floor[k])))
        if len(due):
            lower = ring(xy[due], floor[k], radius[due])
            tubes.append(np.column_stack((last[due], lower)))
            last[due], last_z[due] = lower, floor[k]
    if rings:
        tree["tubes"] = (np.concatenate(rings), np.concatenate(tubes) if tubes else np.zeros((0, 2), dtype=int),
                         np.concatenate(caps))
    tree.update(contact_points=tips, trunks_on_bed=int(len(xy)), on_model=on_model, spacing_mm=round(spacing, 2))
    return support, interface, stems


def _support_regions(outlines: list, st: Settings, heights=None, tree: dict | None = None) -> tuple:
    """(support, interface, overhang, stems) regions per layer. Normal supports stand under
    overhangs flatter than the threshold and run straight down to the bed, or to the model below;
    tree supports are grown by ``_tree_regions``, which also gives the support without its
    interface (``stems``, None otherwise)."""
    n = len(outlines)
    h = st.layer_height_mm
    reach = h / math.tan(math.radians(st.support_angle)) if st.support_angle > 0 else 0.0
    grow = 2 * st.width("support")
    overhang, wide = [EMPTY] * n, [EMPTY] * n
    for k in range(1, n):
        if outlines[k].is_empty:
            continue
        below = outlines[k - 1].buffer(reach + 1e-3, quad_segs=2) if not outlines[k - 1].is_empty else EMPTY
        over = [p for p in _polys(outlines[k].difference(below)) if p.area > 0.05]
        if over:
            overhang[k] = _clean(unary_union(over))
            wide[k] = overhang[k].buffer(grow, quad_segs=2)
    support, interface = [EMPTY] * n, [EMPTY] * n
    if st.supports == "off" or st.support_angle <= 0:
        return support, interface, overhang, None
    if st.supports == "tree":
        support, interface, stems = _tree_regions(outlines, overhang, wide, st, [h] * n if heights is None else heights,
                                                  {} if tree is None else tree)
        return support, interface, overhang, stems
    gap = max(1, round(st.support_gap_mm / h))
    current = EMPTY
    for k in range(n - 1, -1, -1):
        source = k + 1 + gap            # the layers in between stay empty: that is the gap
        if source < n and not wide[source].is_empty:
            current = wide[source] if current.is_empty else unary_union((current, wide[source]))
        if current.is_empty:
            continue
        if not outlines[k].is_empty:
            # simplified: the outlines of neighbouring layers differ by a hair, and the cut of each
            # would otherwise leave its own crumbs of vertices on the edge, layer after layer
            current = _clean(current.difference(outlines[k].buffer(st.support_xy_mm, quad_segs=2)).simplify(0.01))
        support[k] = current
    if st.supports == "buildplate":       # keep only what stands on the bed
        for k in range(1, n):
            if not support[k].is_empty:
                support[k] = (_clean(support[k].intersection(support[k - 1].buffer(0.05, quad_segs=1)))
                              if not support[k - 1].is_empty else EMPTY)
    for k in range(n):
        if support[k].is_empty:
            continue
        above = [wide[j] for j in range(k + 1 + gap, min(n, k + 1 + gap + st.interface_layers)) if not wide[j].is_empty]
        if above:
            interface[k] = _clean(support[k].intersection(unary_union(above)))
    return support, interface, overhang, None


@dataclass
class Job:
    settings: Settings
    objects: list
    layers: list
    size: tuple                 # of the model on the bed, mm
    shift: tuple                # added to the export to put it on the bed, mm
    notes: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    brim: bool = False
    overhang_mm2: float = 0.0
    thin_mm3: float = 0.0
    model_mm3: float = 0.0
    totals: dict = field(default_factory=dict)
    tree: dict = field(default_factory=dict)    # what tree supports grew: contact points, trunks
    tubes: tuple | None = None                  # ... and their branches for the preview (rings, pairs, tip rings)

    def flag(self, obj, fix: str) -> None:
        self.flags.append({"object_id": obj.id if obj else None, "object": obj.title if obj else "print",
                           "part": None, "fix": fix})


def _speed(st: Settings, feature: int, first: bool, height: float) -> tuple:
    """(speed, acceleration, width, cross-section) of a line type in a layer, with the filament's flow limit."""
    _name, _colour, speed_key, accel_key, width_key = FEATURES[feature]
    width = st.width("initial_layer" if first else width_key)
    if first:
        speed = st.speeds["initial_layer_infill" if feature in (SOLID, BOTTOM, SPARSE) else "initial_layer"]
        accel = st.acceleration("initial_layer")
    else:
        speed, accel = st.speeds[speed_key], st.acceleration(accel_key)
    section = height * (width - height) + math.pi * (height / 2) ** 2
    return min(speed, st.flow_limit / section), accel, width, section


def _move_time(length: np.ndarray, v_in: np.ndarray, v_out: np.ndarray, speed: float, accel: float) -> np.ndarray:
    """Time of straight moves: speed up from v_in, cruise at ``speed``, slow to v_out."""
    up, down = (speed ** 2 - v_in ** 2) / (2 * accel), (speed ** 2 - v_out ** 2) / (2 * accel)
    cruise = length - up - down
    full = (speed - v_in) / accel + (speed - v_out) / accel + np.maximum(cruise, 0) / speed
    peak = np.sqrt(np.maximum((2 * accel * length + v_in ** 2 + v_out ** 2) / 2, np.maximum(v_in, v_out) ** 2))
    short = (peak - v_in) / accel + (peak - v_out) / accel
    return np.where(cruise >= 0, full, short)


def _steps(items: list, speed: float, accel: float) -> tuple:
    """(points, seconds and length of each step, which steps are inside a path) of these paths
    printed one after the other: every corner is taken slower the sharper it is."""
    points = np.concatenate(items)
    ends = np.cumsum([len(p) for p in items])
    step = np.diff(points, axis=0)
    length = np.linalg.norm(step, axis=1)
    inside = np.ones(len(step), dtype=bool)
    inside[ends[:-1] - 1] = False                      # the jump from one path to the next
    unit = step / np.maximum(length, 1e-12)[:, None]
    carry = np.full(len(points), CORNER_SPEED)
    cos = np.einsum("ij,ij->i", unit[:-1], unit[1:])
    through = inside[:-1] & inside[1:]
    carry[1:-1] = np.where(through, np.maximum(speed * np.clip(cos, 0, 1) ** 2, CORNER_SPEED), CORNER_SPEED)
    carry = np.minimum(carry, speed)
    seconds = _move_time(length, carry[:-1], carry[1:], speed, accel)
    return points, np.where(inside, seconds, 0.0), np.where(inside, length, 0.0), inside


def paths_time(items: list, speed: float, accel: float) -> tuple:
    """(seconds, millimetres) of printing these paths: every corner is taken slower the sharper it is."""
    if not items:
        return 0.0, 0.0
    _points, seconds, length, _inside = _steps(items, speed, accel)
    return float(seconds.sum()), float(length.sum())


def _travel(items: list, at) -> tuple:
    """(the jumps in mm, where the nozzle ends, the order, which are printed backwards) of printing
    these paths nearest first, each from whichever end is nearer, the way a slicer orders them.
    ``at`` is where the nozzle is."""
    n = len(items)
    jumps, order, flip = np.zeros(n), np.zeros(n, dtype=int), np.zeros(n, dtype=bool)
    if n == 0:
        return jumps, at, order, flip
    ends = np.array([(p[0], p[-1]) for p in items], dtype=float)          # (n, 2 ends, xy)
    index = np.arange(n)
    if at is None:
        at = ends[0, 0]
    left = n
    for i in range(n):
        near = ends[:min(left, 800)] - at                                  # a window keeps huge layers quick
        d2 = np.einsum("ijk,ijk->ij", near, near)
        j, side = divmod(int(d2.argmin()), 2)
        jumps[i] = math.sqrt(d2[j, side])
        order[i], flip[i] = index[j], side == 1
        at = ends[j, 1 - side].copy()
        left -= 1
        ends[j], index[j] = ends[left], index[left]
    return jumps, at, order, flip


LAYER_CHANGE_S = 0.4          # the step up to the next layer
JUMP_MM = 0.05                # a jump shorter than this is no travel
RETRACT_MM = 2.0              # a travel longer than this retracts (except across infill)


@dataclass
class Block:
    """The paths of one line type in one layer, in the order they are printed."""
    feature: int
    points: np.ndarray        # (m, 2): the paths one after the other, each from the end it is printed from
    starts: np.ndarray        # (n,): the first point of each path
    seconds: np.ndarray       # (m - 1,): time of each step; 0 for the step from one path to the next
    length: np.ndarray        # (m - 1,): length of each step; 0 for the step from one path to the next
    travel_mm: np.ndarray     # (n,): the jump to the start of each path
    travel_s: np.ndarray      # (n,): ... and its time, with the retraction
    retract: np.ndarray       # (n,): whether the filament is pulled back for it
    speed: float
    accel: float
    width: float
    section: float            # mm2 of the line


@dataclass
class LayerPlan:
    layer: object
    blocks: list
    printing_s: float         # extruding
    moving_s: float           # the step up, travel and retraction
    layer_s: float            # all of it, after slowing a quick layer down to cool

    @property
    def stretch(self) -> float:
        total = self.printing_s + self.moving_s
        return self.layer_s / total if total > 0 else 1.0


def plan(job: Job):
    """Every layer as it is printed, in order: line types in turn, the paths of each nearest first.
    The estimate, the timeline of the preview and the G-code are all read from this."""
    st = job.settings
    v_travel, a_travel = st.speeds["travel"], st.acceleration("travel")
    for layer in job.layers:
        first = layer.index == 0
        blocks, printing, moving, at = [], 0.0, LAYER_CHANGE_S, None
        for index in sorted(layer.paths):
            items = layer.paths[index]
            speed, accel, width, section = _speed(st, index, first, layer.height)
            if index == BRIDGE:
                section = math.pi * (st.nozzle_mm / 2) ** 2     # a bridge is a round thread
            jump, at, order, flip = _travel(items, at)
            ordered = [items[i][::-1] if back else items[i] for i, back in zip(order, flip)]
            points, seconds, length, _inside = _steps(ordered, speed, accel)
            starts = np.concatenate(([0], np.cumsum([len(p) for p in ordered])[:-1]))
            jump = np.where(jump > JUMP_MM, jump, 0.0)
            travel = _move_time(jump, np.zeros_like(jump), np.zeros_like(jump), v_travel, a_travel)
            retract = (jump > RETRACT_MM) & (index not in (SPARSE, SOLID))   # no retraction on the way across infill
            travel = travel + RETRACT_S * retract
            printing += float(seconds.sum())
            moving += float(travel.sum())
            blocks.append(Block(index, points, starts, seconds, length, jump, travel, retract, speed, accel, width, section))
        if not blocks:
            yield LayerPlan(layer, [], 0.0, 0.0, 0.0)
            continue
        total = printing + moving
        # a quick layer is slowed down to cool, as far as the slowest speed allows
        slowest = max(1.0, min(b.speed for b in blocks) / MIN_SPEED)
        layer_s = min(max(total, MIN_LAYER_S), total * slowest) if total < MIN_LAYER_S else total
        yield LayerPlan(layer, blocks, printing, moving, layer_s)


def slice_job(objects: list, st: Settings | None = None) -> Job:
    """Slice the objects (already at print size, in mm) and estimate the print. No Rhino needed."""
    st = st or Settings()
    objects = [o for o in objects if len(o.faces)]
    if not objects:
        raise ValueError("Nothing to print: none of the chosen objects has a mesh.")
    lo = np.min([o.vertices.min(axis=0) for o in objects], axis=0)
    hi = np.max([o.vertices.max(axis=0) for o in objects], axis=0)
    size = tuple(float(v) for v in hi - lo)
    bed = st.bed
    shift = np.array((bed[0] / 2 - (lo[0] + hi[0]) / 2, bed[1] / 2 - (lo[1] + hi[1]) / 2, -lo[2]))
    for obj in objects:
        obj.vertices = obj.vertices + shift
    tops = layer_heights(size[2], st)
    if len(tops) > MAX_LAYERS:
        raise ValueError(f"{size[2]:.0f} mm tall is {len(tops)} layers of {st.layer_height_mm:g} mm, more than "
                         f"the {MAX_LAYERS} this slices. If the model is drawn at full size, pass its scale "
                         f"(scale=100 for a 1:100 model).")
    heights = np.diff(tops, prepend=0.0)
    planes = tops - heights / 2
    job = Job(settings=st, objects=objects, layers=[], size=size, shift=tuple(float(v) for v in shift))

    per_object, dropped = [], 0
    for obj in objects:
        cut, loose = slice_object(obj, planes)
        per_object.append(cut)
        dropped += loose
        if obj.open_edges or obj.odd_edges:
            job.flag(obj, f"the mesh is not closed ({obj.open_edges} open edge{'s' if obj.open_edges != 1 else ''}"
                          + (f", {obj.odd_edges} shared by more than two faces" if obj.odd_edges else "")
                          + "): it was sliced as well as it could be; join or cap it so that it is a closed solid")
    outlines = []
    for k in range(len(tops)):
        parts = [cut[k] for cut in per_object if not cut[k].is_empty]
        merged = EMPTY if not parts else (parts[0] if len(parts) == 1 else _clean(unary_union(parts)))
        outlines.append(_clean(merged.simplify(0.004)) if not merged.is_empty else EMPTY)
    if all(o.is_empty for o in outlines):
        raise ValueError("The chosen objects have no volume to print.")
    for obj, cut in zip(objects, per_object):
        k = next((i for i, region in enumerate(cut) if not region.is_empty), 0)
        if k > 0 and (outlines[k - 1].is_empty or cut[k].intersection(outlines[k - 1]).area < 0.2):   # mm2: less than a line
            job.flag(obj, f"starts {tops[k - 1]:.1f} mm above the bed with nothing under it: it prints on supports "
                          "only; move it down onto the bed or onto another object")
    for k, top in enumerate(tops):
        job.layers.append(Layer(index=k, z=float(top), height=float(heights[k]), outline=outlines[k]))
    n = len(job.layers)

    # walls, and what is left inside them
    w_out, w_in = st.width("outer_wall"), st.width("inner_wall")
    inner = []
    for layer in job.layers:
        first = layer.index == 0
        wo, wi = (st.width("initial_layer"),) * 2 if first else (w_out, w_in)
        region = layer.outline
        if region.is_empty:
            inner.append(EMPTY)
            continue
        centre = _inset(region, wo / 2)
        lost = _area(region) - _area(centre.buffer(wo / 2 + 0.01, join_style="mitre", mitre_limit=2.0)) if not centre.is_empty else _area(region)
        if lost > 0.02:
            job.thin_mm3 += lost * layer.height
        job.model_mm3 += _area(region) * layer.height
        layer.add(OUTER, _rings(centre))
        for i in range(1, st.wall_loops):
            ring = _inset(region, wo + (i - 0.5) * wi)
            if ring.is_empty:
                break
            layer.add(INNER, _rings(ring))
        inner.append(_inset(region, wo + (st.wall_loops - 1) * wi - 0.15 * st.width("sparse_infill")))

    # shells and infill
    w_solid, w_top = st.width("solid_infill"), st.width("top_surface")
    solids, sparse = [EMPTY] * n, [EMPTY] * n
    for layer in job.layers:
        k, region = layer.index, inner[layer.index]
        if region.is_empty:
            continue
        first = k == 0
        angle = 45.0 if k % 2 == 0 else 135.0

        def covered(step: int, count: int):
            """What stays covered by the next ``count`` layers in one direction."""
            cover = region
            for j in range(1, count + 1):
                i = k + step * j
                if not 0 <= i < n or outlines[i].is_empty:
                    return EMPTY
                cover = cover.intersection(outlines[i])
                if cover.is_empty:
                    return EMPTY
            return cover

        if st.infill_percent >= 100:
            solid = region
        else:
            top = region.difference(covered(1, st.top_layers)) if st.top_layers else EMPTY
            bottom = region.difference(covered(-1, st.bottom_layers)) if st.bottom_layers else EMPTY
            solid = _clean(unary_union((top, bottom)).buffer(0.3 * w_solid).intersection(region))
            solid = _clean(MultiPolygon([p for p in _polys(solid) if p.area > w_solid * w_solid])) if not solid.is_empty else EMPTY
        skin = _clean(region.difference(outlines[k + 1])) if k + 1 < n and st.top_layers else (region if st.top_layers else EMPTY)
        skin = _clean(skin.intersection(solid)) if not solid.is_empty else EMPTY
        air = EMPTY
        if not first and st.bottom_layers and not solid.is_empty:
            air = _clean(solid.difference(outlines[k - 1].buffer(0.05)).difference(skin)) if not outlines[k - 1].is_empty else _clean(solid.difference(skin))
            air = _clean(MultiPolygon([p for p in _polys(air) if p.area > 4 * w_solid * w_solid])) if not air.is_empty else EMPTY
        rest = _clean(solid.difference(skin).difference(air)) if not solid.is_empty else EMPTY
        width_here = st.width("initial_layer") if first else w_solid
        layer.add(TOP, hatch(skin, st.width("initial_layer") if first else w_top, angle))
        layer.add(BRIDGE, hatch(air, st.nozzle_mm, angle))
        layer.add(BOTTOM if first else SOLID, hatch(rest, width_here, angle))
        solids[k] = solid
        if st.infill_percent < 100:
            sparse[k] = _clean(region.difference(solid)) if not solid.is_empty else region
    # sparse infill, once every layer's shells are known: adaptive cubic is dense under the tops and
    # lightning is only where a top needs holding up
    if st.infill_percent > 0 and any(not r.is_empty for r in sparse):
        dense = [None] * n
        if st.infill_pattern == "lightning":
            sparse = infill.lightning_areas(sparse, solids, st.layer_height_mm)
        elif st.infill_pattern == "adaptive_cubic":
            reach = infill.spacing("adaptive_cubic", st.width("sparse_infill"), st.infill_percent / 100.0)
            above = min(40, max(1, math.ceil(2 * reach / st.layer_height_mm)))
            for k in range(n):
                tops = [solids[j] for j in range(k + 1, min(n, k + 1 + above)) if not solids[j].is_empty]
                dense[k] = _clean(unary_union(tops)) if tops else None
        for layer in job.layers:
            k = layer.index
            if not sparse[k].is_empty:
                layer.add(SPARSE, sparse_infill(sparse[k], st, k, layer.z - layer.height / 2, dense[k]))

    # supports
    support, interface, overhang, stems = _support_regions(outlines, st, heights, job.tree)
    job.tubes = job.tree.pop("tubes", None)
    job.overhang_mm2 = float(sum(_area(o) for o in overhang))
    w_sup = st.width("support")
    for layer in job.layers:
        k = layer.index
        region = support[k]
        if region.is_empty:
            continue
        layer.support = region
        top = interface[k]
        base = stems[k] if stems else _clean(region.difference(top)) if not top.is_empty else region
        layer.add(SUPPORT, _rings(_inset(base, w_sup / 2)))
        if st.supports == "tree":               # a branch is a tube of two lines, with nothing inside
            layer.add(SUPPORT, _rings(_inset(base, 1.5 * w_sup)))
        else:
            layer.add(SUPPORT, hatch(_inset(base, w_sup), st.support_spacing_mm, 0.0, connect=False))
        layer.add(INTERFACE, hatch(top, st.interface_spacing_mm, 90.0))

    # brim: on when asked, or when the part is tall for its footprint (a rule of thumb)
    base = next((layer for layer in job.layers if not layer.outline.is_empty), None)
    contact = _area(job.layers[0].outline)
    tall = contact > 0 and size[2] / math.sqrt(contact) > 2.0
    job.brim = st.brim == "on" or (st.brim == "auto" and (tall or contact < 60.0) and contact > 0)
    if job.brim and base is job.layers[0]:
        wb = st.width("initial_layer")
        filled = unary_union([Polygon(p.exterior) for p in _polys(base.outline)])
        for i in range(max(1, round(st.brim_width_mm / wb))):
            job.layers[0].add(BRIM, _rings(unary_union([Polygon(p.exterior) for p in _polys(
                filled.buffer(0.1 + (i + 0.5) * wb, quad_segs=3))])))
    _estimate(job)
    _notes(job, dropped)
    return job


def _estimate(job: Job) -> None:
    """Time, length and filament of every line type, and of the whole print."""
    st = job.settings
    feature = {i: {"time_s": 0.0, "length_mm": 0.0, "volume_mm3": 0.0} for i in range(len(FEATURES))}
    travel_s, travel_mm, layers_s = 0.0, 0.0, 0.0
    for step in plan(job):
        for block in step.blocks:
            row = feature[block.feature]
            length = float(block.length.sum())
            row["time_s"] += float(block.seconds.sum())
            row["length_mm"] += length
            row["volume_mm3"] += length * block.section
            travel_mm += float(block.travel_mm.sum())
        travel_s += step.moving_s if step.blocks else 0.0
        layers_s += step.layer_s
    printing = sum(row["time_s"] for row in feature.values())
    cooling = max(0.0, layers_s - printing - travel_s)
    volume = sum(row["volume_mm3"] for row in feature.values())
    grams = volume / 1000.0 * st.density
    support = sum(feature[i]["volume_mm3"] for i in (SUPPORT, INTERFACE)) / 1000.0 * st.density
    job.totals = {
        "model_s": layers_s, "prepare_s": PREPARE_S, "total_s": layers_s + PREPARE_S,
        "travel_s": travel_s, "travel_m": travel_mm / 1000.0, "cooling_s": cooling,
        "filament_m": volume / FILAMENT_MM2 / 1000.0, "filament_cm3": volume / 1000.0, "filament_g": grams,
        "support_g": support, "cost": grams / 1000.0 * st.cost_per_kg if st.cost_per_kg else None,
        "features": [{"line_type": FEATURE_NAMES[i], "colour": "#%02x%02x%02x" % FEATURES[i][1], "time_s": round(row["time_s"], 1),
                      "length_m": round(row["length_mm"] / 1000.0, 3),
                      "filament_g": round(row["volume_mm3"] / 1000.0 * st.density, 2)}
                     for i, row in feature.items() if row["length_mm"] > 0],
    }


def duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60.0))
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def _notes(job: Job, dropped: int) -> None:
    st, size, bed = job.settings, job.size, job.settings.bed
    t = job.totals
    job.notes.append(f"{len(job.objects)} object{'s' if len(job.objects) != 1 else ''}, "
                     f"{sum(len(o.faces) for o in job.objects)} triangles, {size[0]:.1f} x {size[1]:.1f} x {size[2]:.1f} mm"
                     + (f" at 1:{st.scale:g}" if st.scale != 1 else "") + ", placed as modelled in the middle of the bed")
    job.notes.append(f"{st.printer_name}, {st.nozzle_mm:g} mm nozzle, {st.filament_name}: {len(job.layers)} layers of "
                     f"{st.layer_height_mm:g} mm (first {st.initial_layer_mm:g} mm)")
    job.notes.append(f"{st.wall_loops} wall{'s' if st.wall_loops != 1 else ''}, {st.top_layers} top and {st.bottom_layers} "
                     f"bottom layers, {st.infill_percent:g}% {st.infill_pattern} infill")
    grams = t["support_g"]
    if st.supports == "off":
        job.notes.append("supports: off")
    elif grams > 0.005 and st.supports == "tree":
        grown = job.tree
        ends = [f"{grown['trunks_on_bed']} trunk{'s' if grown['trunks_on_bed'] != 1 else ''} on the bed"] if grown["trunks_on_bed"] else []
        if grown["on_model"]:
            ends.append(f"{grown['on_model']} resting on the model")
        job.notes.append(f"supports: tree, {grown['contact_points']} contact points {grown['spacing_mm']:g} mm apart under "
                         f"overhangs flatter than {st.support_angle:g} degrees, joined into {' and '.join(ends)}: {grams:.1f} g")
    elif grams > 0.005:
        job.notes.append(f"supports: {'from the bed only' if st.supports == 'buildplate' else 'everywhere'}, under "
                         f"overhangs flatter than {st.support_angle:g} degrees: {grams:.1f} g")
    else:
        job.notes.append(f"supports: none needed (no overhang flatter than {st.support_angle:g} degrees)")
    job.notes.append("brim: " + (f"{st.brim_width_mm:g} mm" + (" (the part is tall for its footprint)" if st.brim == "auto" else "")
                                 if job.brim else "none"))
    over = [f"{axis} by {size[i] - bed[i]:.0f} mm" for i, axis in enumerate("XYZ") if size[i] > bed[i] + 1e-6]
    if over:
        fit = max(size[i] / bed[i] for i in range(3)) * st.scale
        job.flag(None, f"larger than the {st.printer_name} build volume ({bed[0]:g} x {bed[1]:g} x {bed[2]:g} mm): "
                       f"{', '.join(over)}. It fits at 1:{math.ceil(fit)} or smaller, or cut it into parts")
    if job.model_mm3 > 0 and job.thin_mm3 / job.model_mm3 > 0.005:
        job.flag(None, f"features thinner than one line ({st.width('outer_wall'):.2f} mm) are not printed: "
                       f"{100 * job.thin_mm3 / job.model_mm3:.0f}% of the model. Thicken them to at least "
                       f"{2 * st.width('outer_wall') * st.scale:.3g} mm in the model, or print at a larger scale")
    if st.supports == "off" and job.overhang_mm2 > 1.0:
        job.flag(None, f"{job.overhang_mm2:.0f} mm2 of overhang flatter than {st.support_angle:g} degrees has nothing "
                       "under it: turn supports on, or turn the model so that it rests on a flat face")
    if st.supports == "buildplate":
        missing = sum(1 for layer in job.layers if layer.support.is_empty) == len(job.layers) and job.overhang_mm2 > 1.0
        if missing:
            job.flag(None, "the overhangs are above the model itself, where supports from the bed cannot reach: "
                           "use supports=normal")
    if dropped:
        job.flag(None, f"{dropped} open contour{'s' if dropped != 1 else ''} in the slices were left out (gaps in a mesh)")


# --- files --------------------------------------------------------------------------------------

def write_stl(objects: list, path: Path) -> None:
    """Binary STL of all objects, in mm, as placed on the bed."""
    tri = np.concatenate([o.vertices[o.faces] for o in objects]).astype("<f4")
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-20)[:, None]
    rows = np.zeros(len(tri), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rows["n"], rows["v"] = normal, tri
    with open(path, "wb") as handle:
        handle.write(b"Almond 3D print export, millimetres".ljust(80, b" "))
        handle.write(struct.pack("<I", len(tri)))
        handle.write(rows.tobytes())


def write_3mf(objects: list, path: Path) -> None:
    """A core-specification 3MF (millimetres), one object per Rhino object."""
    def esc(text: str) -> str:
        return (str(text).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;"))

    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
             f' <metadata name="Application">Almond {esc(__version__)}</metadata>\n <resources>\n']
    for i, obj in enumerate(objects, 1):
        parts.append(f'  <object id="{i}" type="model" name="{esc(obj.title)}">\n   <mesh>\n    <vertices>\n')
        parts.append("".join(f'     <vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>\n' for x, y, z in obj.vertices))
        parts.append("    </vertices>\n    <triangles>\n")
        parts.append("".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in obj.faces))
        parts.append("    </triangles>\n   </mesh>\n  </object>\n")
    parts.append(" </resources>\n <build>\n")
    parts.extend(f'  <item objectid="{i}"/>\n' for i in range(1, len(objects) + 1))
    parts.append(" </build>\n</model>\n")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml",
                         '<?xml version="1.0" encoding="UTF-8"?>\n'
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                         ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                         ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                         '</Types>\n')
        package.writestr("_rels/.rels",
                         '<?xml version="1.0" encoding="UTF-8"?>\n'
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                         ' <Relationship Target="/3D/3dmodel.model" Id="rel0" '
                         'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
                         '</Relationships>\n')
        package.writestr("3D/3dmodel.model", "".join(parts))


def summary(job: Job) -> dict:
    st, t = job.settings, job.totals
    return {
        "printer": st.printer_name, "build_volume_mm": list(st.bed), "filament": st.filament_name,
        "nozzle_mm": st.nozzle_mm, "layer_height_mm": st.layer_height_mm, "layers": len(job.layers),
        "size_mm": [round(v, 2) for v in job.size], "scale": f"1:{st.scale:g}",
        "settings": {"wall_loops": st.wall_loops, "top_layers": st.top_layers, "bottom_layers": st.bottom_layers,
                     "infill_percent": st.infill_percent, "infill_pattern": st.infill_pattern,
                     "supports": st.supports, "support_angle": st.support_angle, "brim": job.brim,
                     "nozzle_temperature_c": FILAMENTS[st.filament][2], "bed_temperature_c": FILAMENTS[st.filament][3]},
        "time": {"total": duration(t["total_s"]), "total_s": round(t["total_s"]), "printing_s": round(t["model_s"]),
                 "prepare_s": round(t["prepare_s"]), "travel_s": round(t["travel_s"]), "cooling_s": round(t["cooling_s"])},
        "filament_use": {"grams": round(t["filament_g"], 1), "metres": round(t["filament_m"], 2),
                         "cm3": round(t["filament_cm3"], 2), "support_grams": round(t["support_g"], 1),
                         "cost": round(t["cost"], 2) if t["cost"] is not None else None},
        "line_types": t["features"],
        "objects": [{"object_id": o.id, "object": o.title, "triangles": int(len(o.faces)),
                     "closed": not (o.open_edges or o.odd_edges), "volume_cm3": round(o.volume / 1000.0, 2)}
                    for o in job.objects],
        "flags": job.flags, "decisions": job.notes,
        **({"tree_supports": dict(job.tree)} if job.tree else {}),
    }


def write_files(job: Job, folder: Path, stem: str = "almond_print", timeline: bool = True, gcode: bool = False,
                gcode_flavour: str = "marlin", written: dict | None = None) -> list:
    """The STL, the 3MF and the report, in ``folder``, with the timeline of the panel's viewer and,
    when asked, EXPERIMENTAL G-code (gcode.py); returns their paths. What the timeline and the
    G-code hold goes into ``written`` ("timeline", "gcode"); G-code that cannot be written for this
    job is said there and flagged, the other files are written all the same."""
    from almond_mcp.manufacture import gcode as gcode_writer, timeline as timeline_writer
    folder.mkdir(parents=True, exist_ok=True)
    written = {} if written is None else written
    stl, model, report = folder / f"{stem}.stl", folder / f"{stem}.3mf", folder / "print_report.json"
    write_stl(job.objects, stl)
    write_3mf(job.objects, model)
    files = [str(stl), str(model)]
    plans = list(plan(job)) if timeline or gcode else []
    if timeline:
        written["timeline"] = timeline_writer.write_timeline(job, folder / timeline_writer.NAME, plans)
        files.append(written["timeline"]["file"])
    if gcode:
        target = folder / f"{stem}.gcode"
        try:
            made = gcode_writer.write_gcode(job, target, gcode_flavour, plans)
        except ValueError as exc:
            target.unlink(missing_ok=True)
            written["gcode"] = {"written": False, "message": str(exc)}
            job.flag(None, str(exc)[0].lower() + str(exc)[1:].rstrip("."))
        else:
            check = gcode_writer.validate_gcode(target, job)
            written["gcode"] = {"written": True, "file": Path(made["file"]).name, "flavour": made["flavour"], "experimental": True,
                                "checked": check["ok"], "problems": check["problems"],
                                "time_s": check["time_s"], "filament_mm": check["filament_mm"],
                                "note": gcode_writer.DISCLAIMER}
            files.append(made["file"])
    report.write_text(json.dumps({**summary(job), **({"gcode": written["gcode"]} if "gcode" in written else {})},
                                 indent=1), encoding="utf-8")
    files.append(str(report))
    return files


# --- the preview for Rhino ----------------------------------------------------------------------

def _caps(geom) -> np.ndarray:
    """Triangles (n, 3, 2) covering a polygon set."""
    if geom.is_empty:
        return np.zeros((0, 3, 2))
    parts = shapely.get_parts(shapely.constrained_delaunay_triangles(geom))
    parts = parts[shapely.get_num_coordinates(parts) == 4]
    if not len(parts):
        return np.zeros((0, 3, 2))
    tri = shapely.get_coordinates(parts).reshape(-1, 4, 2)[:, :3]
    a, b = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    clockwise = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] < 0
    tri[clockwise] = tri[clockwise][:, ::-1]
    return tri


def _same(a, b) -> bool:
    """Two layer outlines that are the same shape (a vertical stretch of the model)."""
    if a.is_empty or b.is_empty:
        return False
    if a.equals_exact(b, 1e-6):
        return True
    if not np.allclose(a.bounds, b.bounds, atol=1e-4):
        return False
    return a.symmetric_difference(b).area < 1e-6 * max(a.area, 1e-9)


def stepped_mesh(regions: list, bottoms: list, tops: list, tolerance: float = 0.02, merge: bool = False,
                 quads: bool = False) -> tuple:
    """(vertices, faces) of stacked slabs: each region extruded over its layer, with the steps
    between them. This is the print as it comes off the bed, stair steps included.

    ``merge`` makes one slab of neighbouring layers with the same outline, so that a vertical wall
    is one face and only what really steps (a slope, a dome) is stepped. ``quads`` gives the sides
    as four-cornered faces, (n, 4) with -1 in the last place of a triangle."""
    vertices, faces, count = [], [], 0
    regions = [r if r.is_empty else _clean(r.simplify(tolerance)) for r in regions]
    if merge:
        kept, lows, highs = [], [], []
        for region, z0, z1 in zip(regions, bottoms, tops):
            if kept and abs(highs[-1] - z0) < 1e-6 and _same(kept[-1], region):
                highs[-1] = z1
            else:
                kept.append(region), lows.append(z0), highs.append(z1)
        regions, bottoms, tops = kept, lows, highs

    def pad(index: np.ndarray) -> np.ndarray:
        return np.column_stack((index, np.full(len(index), -1))) if quads else index

    def flat(geom, z: float, up: bool) -> None:
        nonlocal count
        tri = _caps(geom)
        if not len(tri):
            return
        points = np.column_stack((tri.reshape(-1, 2), np.full(len(tri) * 3, z)))
        index = np.arange(len(tri) * 3).reshape(-1, 3) + count
        vertices.append(points)
        faces.append(pad(index if up else index[:, ::-1]))
        count += len(points)

    for k, region in enumerate(regions):
        if region.is_empty:
            continue
        z0, z1 = bottoms[k], tops[k]
        for ring in _rings(MultiPolygon([orient(p, 1.0) for p in _polys(region)])):   # the solid on the left
            m = len(ring) - 1
            points = np.concatenate((np.column_stack((ring[:-1], np.full(m, z0))),
                                     np.column_stack((ring[:-1], np.full(m, z1)))))
            i = np.arange(m)
            j = (i + 1) % m
            sides = (np.column_stack((i, j, j + m, i + m)) if quads else
                     np.concatenate((np.column_stack((i, j, j + m)), np.column_stack((i, j + m, i + m))))) + count
            vertices.append(points)
            faces.append(sides)
            count += len(points)
        above = regions[k + 1] if k + 1 < len(regions) else EMPTY
        below = regions[k - 1] if k > 0 else EMPTY
        flat(region if above.is_empty else _clean(region.difference(above)), z1, True)
        flat(region if below.is_empty else _clean(region.difference(below)), z0, False)
    if not vertices:
        return np.zeros((0, 3), dtype="<f4"), np.zeros((0, 4 if quads else 3), dtype="<i4")
    return np.concatenate(vertices).astype("<f4"), np.concatenate(faces).astype("<i4")


def tube_mesh(rings: np.ndarray, pairs: np.ndarray, tips: np.ndarray, sides: int = 8) -> tuple:
    """(vertices, faces) of the branches of a tree: a tube between each pair of rings (x, y, z,
    radius), upper ring first, and a lid on the ring of each tip. Faces are (n, 4), -1 for none."""
    angle = np.linspace(0.0, 2 * math.pi, sides, endpoint=False)
    around = np.column_stack((np.cos(angle), np.sin(angle)))

    def circle(of: np.ndarray) -> np.ndarray:                   # (n, sides, 3)
        r = rings[of]
        flat = r[:, None, :2] + r[:, None, 3:4] * around[None]
        return np.concatenate((flat, np.broadcast_to(r[:, None, 2:3], (len(r), sides, 1))), axis=2)

    i = np.arange(sides)
    j = (i + 1) % sides
    upper, lower = circle(pairs[:, 0]), circle(pairs[:, 1])
    start = np.arange(len(pairs))[:, None] * 2 * sides
    walls = np.stack((start + i, start + sides + i, start + sides + j, start + j), axis=2).reshape(-1, 4)
    lids = circle(tips)
    centre = np.column_stack((rings[tips, :2], rings[tips, 2]))
    first = 2 * sides * len(pairs)
    start = first + np.arange(len(tips))[:, None] * sides
    hub = first + sides * len(tips) + np.arange(len(tips))[:, None]
    fans = np.stack((np.broadcast_to(hub, (len(tips), sides)), start + i, start + j,
                     np.full((len(tips), sides), -1)), axis=2).reshape(-1, 4)
    vertices = np.concatenate((np.concatenate((upper, lower), axis=1).reshape(-1, 3), lids.reshape(-1, 3), centre))
    return vertices.astype("<f4"), np.concatenate((walls, fans)).astype("<i4")


SKIN = (OUTER, TOP, BOTTOM, BRIDGE, BRIM)     # the lines seen on the outside of a print


def write_bake_file(path: Path, job: Job, toolpaths: str = "auto") -> dict:
    """The preview as one binary file for ``bake_script``; returns what went into it.

    The body is a mesh with the real steps of the layers, and the layer lines are drawn on it as
    curves (a mesh strip per layer would bury a wall under its own edges in a shaded view). Tool
    paths run inside the body, half a line in: with ``auto`` the lines of the skin are drawn on
    every layer and the lines inside (inner walls, infill, supports) on as many as keep Rhino light."""
    layers = job.layers
    every_skin = every_inside = 1
    if toolpaths == "none":
        every_skin = every_inside = 0
    elif toolpaths == "auto":
        points = sum(len(p) for layer in layers for items in layer.paths.values() for p in items)
        skin = sum(len(items) for layer in layers for index, items in layer.paths.items() if index in SKIN)
        inside = sum(len(items) for layer in layers for index, items in layer.paths.items() if index not in SKIN)
        every_skin = max(1, math.ceil(skin / (PREVIEW_CURVES // 2)))
        room = max(PREVIEW_CURVES - skin / every_skin, PREVIEW_CURVES / 4)
        every_inside = max(1, math.ceil(inside / room), math.ceil(points / PREVIEW_POINTS))
    ring_points = sum(len(r) for layer in layers for r in _rings(layer.outline))
    merge = max(1, math.ceil(2 * ring_points / PREVIEW_VERTICES))
    picked = layers[::merge]
    bottoms = [layer.z - layer.height for layer in picked]
    tops = [picked[i + 1].z - picked[i + 1].height if i + 1 < len(picked) else layers[-1].z for i in range(len(picked))]
    body = stepped_mesh([layer.outline for layer in picked], bottoms, tops, merge=True, quads=True)
    # a tree is drawn as tubes along its branches: stepped, it would be a ring of faces per branch per layer
    support = (tube_mesh(*job.tubes) if job.tubes else
               stepped_mesh([layer.support for layer in picked], bottoms, tops, tolerance=0.1, merge=True, quads=True))
    polylines = 0
    with open(path, "wb") as handle:
        handle.write(b"ALMP")
        chunks = []
        for layer in layers:
            for index, items in sorted(layer.paths.items()):
                step = every_skin if index in SKIN else every_inside
                if not step or layer.index % step:
                    continue
                for item in items:
                    data = np.asarray(item, dtype="<f4")
                    chunks.append(struct.pack("<iifi", index, layer.index, layer.z - layer.height / 2, len(data)))
                    chunks.append(data.tobytes())
                    polylines += 1
        handle.write(struct.pack("<i", polylines))
        handle.write(b"".join(chunks))
        # the layer lines: the outline of each layer at its top, which lies on the body
        count = sum(len(_rings(layer.outline)) for layer in layers)
        every_line = max(1, math.ceil(count / (PREVIEW_CURVES // 2)))
        chunks, lines = [], 0
        for layer in layers[::every_line]:
            # a hair outside the body, so that the surface never hides its own lines
            proud = layer.outline.simplify(0.02).buffer(0.04, join_style="mitre")
            for ring in _rings(proud):
                ring = np.asarray(ring, dtype="<f4")
                if len(ring) < 3:
                    continue
                chunks.append(struct.pack("<ifi", layer.index, layer.z, len(ring)))
                chunks.append(ring.tobytes())
                lines += 1
        handle.write(struct.pack("<i", lines))
        handle.write(b"".join(chunks))
        meshes = [(0, body), (1, support)]
        meshes = [(kind, mesh) for kind, mesh in meshes if len(mesh[1])]
        handle.write(struct.pack("<i", len(meshes)))
        for kind, (vertices, faces) in meshes:
            handle.write(struct.pack("<iii", kind, len(vertices), len(faces)))
            handle.write(vertices.tobytes())
            handle.write(faces.tobytes())                    # four corners each, -1 for none
    return {"polylines": polylines, "layer_lines": lines, "layer_lines_every": every_line,
            "path_layers_every": every_inside, "skin_layers_every": every_skin,
            "body_steps_merged": merge, "body_faces": int(len(body[1])), "support_faces": int(len(support[1]))}


def _nth(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _cs(value: str) -> str:
    """Text for a C# verbatim string literal."""
    return str(value).replace('"', '""')


_EXTRACT = r"""using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;

// Almond 3D print, step 1 (almond_mcp/manufacture/print_3d.py): meshes the chosen objects and
// writes the triangles in millimetres at print size. Changes nothing in the document.
public class Script
{
    static System.Globalization.CultureInfo inv = System.Globalization.CultureInfo.InvariantCulture;

    static string Esc(string s)
    {
        return (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\n", " ").Replace("\r", " ").Replace("\t", " ");
    }

    static string Num(double v) { return v.ToString("0.####", inv); }

    // the mesh of one piece of geometry, or null with the reason
    static Mesh MeshOf(GeometryBase geometry, MeshingParameters mp, out string why)
    {
        why = null;
        var mesh = geometry as Mesh;
        if (mesh != null) return mesh.DuplicateMesh();
        var brep = geometry as Brep;
        var extrusion = geometry as Extrusion;
        if (extrusion != null) brep = extrusion.ToBrep();
        var surface = geometry as Surface;
        if (brep == null && surface != null) brep = surface.ToBrep();
        var subd = geometry as SubD;
        if (subd != null) brep = subd.ToBrep(new SubDToBrepOptions());
        if (brep == null) { why = "not a surface, solid, SubD or mesh"; return null; }
        var parts = Mesh.CreateFromBrep(brep, mp);
        if (parts == null || parts.Length == 0) { why = "Rhino could not mesh it"; return null; }
        var joined = new Mesh();
        foreach (var part in parts) if (part != null) joined.Append(part);
        return joined;
    }

    static void Collect(RhinoObject obj, Transform xform, int depth, List<KeyValuePair<GeometryBase, Transform>> into)
    {
        var instance = obj as InstanceObject;
        if (instance == null || depth > 8) { into.Add(new KeyValuePair<GeometryBase, Transform>(obj.Geometry, xform)); return; }
        var definition = instance.InstanceDefinition;
        if (definition == null) return;
        foreach (var child in definition.GetObjects()) Collect(child, xform * instance.InstanceXform, depth + 1, into);
    }

    public static List<Guid> Run(RhinoDoc doc)
    {
        string[] ids = new string[] { @@IDS@@ };
        double k = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Millimeters);
        double scale = @@SCALE@@;
        double toPrint = k / scale;                       // model units -> millimetres at print size
        var objs = new List<RhinoObject>();
        if (ids.Length > 0)
        {
            foreach (var s in ids)
            {
                Guid g;
                if (!Guid.TryParse(s, out g)) throw new Exception("guid is not a GUID: " + s);
                var o = doc.Objects.FindId(g);
                if (o == null) throw new Exception("No object " + s + " in the document.");
                objs.Add(o);
            }
        }
        else objs = doc.Objects.GetSelectedObjects(false, false).ToList();
        objs = objs.Where(o => string.IsNullOrEmpty(o.Attributes.GetUserString("almond:print"))
                            && string.IsNullOrEmpty(o.Attributes.GetUserString("almond:laser"))).ToList();
        if (objs.Count == 0)
            throw new Exception("Nothing to print: select the solids or meshes in Rhino, or pass their guids.");
        if (objs.Count > @@MAX@@) throw new Exception(objs.Count + " objects is more than the @@MAX@@ this handles in one run.");

        var mp = MeshingParameters.QualityRenderMesh;
        mp.Tolerance = @@TOLERANCE_MM@@ / toPrint;
        mp.RelativeTolerance = 0;
        mp.MinimumEdgeLength = 0.05 / toPrint;
        mp.JaggedSeams = false;
        mp.SimplePlanes = true;
        mp.RefineGrid = true;

        var bb = BoundingBox.Empty;
        var meta = new StringBuilder();
        var skipped = new StringBuilder();
        long total = 0; int written = 0;
        using (var stream = new System.IO.MemoryStream())
        using (var bw = new System.IO.BinaryWriter(stream))
        {
            foreach (var obj in objs)
            {
                var pieces = new List<KeyValuePair<GeometryBase, Transform>>();
                Collect(obj, Transform.Identity, 0, pieces);
                var mesh = new Mesh(); string why = null;
                foreach (var piece in pieces)
                {
                    string reason;
                    var part = MeshOf(piece.Key, mp, out reason);
                    if (part == null) { why = why ?? reason; continue; }
                    if (!piece.Value.IsIdentity) part.Transform(piece.Value);
                    mesh.Append(part);
                }
                mesh.Faces.ConvertQuadsToTriangles();
                string name = obj.Attributes.Name ?? "";
                string layer = doc.Layers[obj.Attributes.LayerIndex].FullPath;
                string kind = obj.ObjectType.ToString().ToLowerInvariant();
                if (mesh.Faces.Count == 0)
                {
                    if (skipped.Length > 0) skipped.Append(",");
                    skipped.Append("{\"id\":\"" + obj.Id + "\",\"name\":\"" + Esc(name) + "\",\"kind\":\"" + kind
                        + "\",\"why\":\"" + Esc(why ?? "it has no surface to mesh") + "\"}");
                    continue;
                }
                total += mesh.Faces.Count;
                if (total > @@MAX_TRIANGLES@@)
                    throw new Exception("More than @@MAX_TRIANGLES@@ triangles: print fewer objects at a time, or reduce the meshes.");
                bb.Union(obj.Geometry.GetBoundingBox(true));
                bw.Write(mesh.Faces.Count);
                var v = mesh.Vertices.ToPoint3dArray();
                foreach (var face in mesh.Faces)
                {
                    foreach (int i in new int[] { face.A, face.B, face.C })
                    {
                        bw.Write((float)(v[i].X * toPrint)); bw.Write((float)(v[i].Y * toPrint)); bw.Write((float)(v[i].Z * toPrint));
                    }
                }
                if (written > 0) meta.Append(",");
                meta.Append("{\"id\":\"" + obj.Id + "\",\"name\":\"" + Esc(name) + "\",\"layer\":\"" + Esc(layer)
                    + "\",\"kind\":\"" + kind + "\",\"triangles\":" + mesh.Faces.Count + "}");
                written++;
            }
            bw.Flush();
            using (var file = new System.IO.FileStream(@"@@BIN@@", System.IO.FileMode.Create))
            using (var head = new System.IO.BinaryWriter(file))
            {
                head.Write(new byte[] { (byte)'A', (byte)'L', (byte)'M', (byte)'M' });
                head.Write(written);
                stream.WriteTo(file);
            }
        }
        string box = bb.IsValid
            ? "[" + string.Join(",", new double[] { bb.Min.X, bb.Min.Y, bb.Min.Z, bb.Max.X, bb.Max.Y, bb.Max.Z }.Select(x => Num(x * k))) + "]"
            : "null";
        System.IO.File.WriteAllText(@"@@OUT@@", "{\"unit_mm\":" + Num(k) + ",\"document_units\":\"" + doc.ModelUnitSystem
            + "\",\"bbox_mm\":" + box + ",\"objects\":[" + meta + "],\"skipped\":[" + skipped + "]}");
        return new List<Guid>();
    }
}
"""


def extract_script(out_path: str, bin_path: str, guids: list | tuple = (), scale: float = 1.0) -> str:
    """C# that meshes the chosen objects (``guids``, else the selection) and writes them."""
    ids = [str(g).strip() for g in guids if str(g).strip()]
    if any(not re.fullmatch(r"[0-9a-fA-F-]{36}", g) for g in ids):
        raise ValueError("guids must be Rhino object GUIDs.")
    script = _EXTRACT
    for key, value in {"@@IDS@@": ", ".join(f'"{g}"' for g in ids), "@@SCALE@@": repr(float(scale)),
                       "@@TOLERANCE_MM@@": repr(float(MESH_TOLERANCE_MM)), "@@MAX_TRIANGLES@@": str(MAX_TRIANGLES),
                       "@@MAX@@": str(MAX_OBJECTS), "@@OUT@@": _cs(out_path), "@@BIN@@": _cs(bin_path)}.items():
        script = script.replace(key, value)
    return script


_BAKE = r"""using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;

// Almond 3D print, step 3 (almond_mcp/manufacture/print_3d.py): adds the preview beside the model
// on @@ROOT@@ layers: the printed body with its layer steps, the supports, the bed with the build
// volume, and the tool paths by line type. Replaces the earlier print preview when asked.
public class Script
{
    static int Layer(RhinoDoc doc, string[] names, int r, int g, int b)
    {
        Guid parent = Guid.Empty; string path = ""; int index = -1;
        for (int i = 0; i < names.Length; i++)
        {
            path = i == 0 ? names[0] : path + "::" + names[i];
            index = doc.Layers.FindByFullPath(path, -1);
            if (index < 0)
            {
                var layer = new Layer { Name = names[i] };
                if (parent != Guid.Empty) layer.ParentLayerId = parent;
                if (i == names.Length - 1)
                {
                    layer.Color = System.Drawing.Color.FromArgb(r, g, b);
                    layer.PlotColor = System.Drawing.Color.FromArgb(r, g, b);
                }
                index = doc.Layers.Add(layer);
            }
            parent = doc.Layers[index].Id;
        }
        return index;
    }

    const double TEXT = 0.045;   // summary text height, as a share of the bed
@@CLEAR@@
    public static List<Guid> Run(RhinoDoc doc)
    {
        double k = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem) * @@SHOWN@@;   // print mm -> model units as shown
        var origin = new Point3d(@@X@@, @@Y@@, @@Z@@) * RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        string run = @"@@RUN@@";
        int deleted = 0;
        if (@@REPLACE@@)
        {
            // everything an earlier run added, also what has since been hidden, locked or put on a layer that is off
            var every = new ObjectEnumeratorSettings { NormalObjects = true, LockedObjects = true, HiddenObjects = true,
                                                       DeletedObjects = false, IncludeLights = false, VisibleFilter = false };
            var old = doc.Objects.GetObjectList(every)
                .Where(o => !string.IsNullOrEmpty(o.Attributes.GetUserString("almond:print"))).ToList();
            foreach (var o in old) if (doc.Objects.Delete(o, true, true)) deleted++;
        }
        // the print stands to the right of the model (the laser output goes in front): move it further right
        // until it is clear of what is already there, an earlier preview or another model
        double u = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        {
            double fx = @@BED_X@@ * k, fy = @@BED_Y@@ * k, fz = @@BED_Z@@ * k, ft = Math.Max(fx, fy) * TEXT;
            int count = new string[] { @@TEXT@@ }.Length;
            var foot = new BoundingBox(origin + new Vector3d(0, -(count + 1.5) * ft * 1.5, 0), origin + new Vector3d(fx, fy, fz));
            origin += ClearOf(doc, @@MODEL@@, foot, 1, @@GAP@@ * u);
        }
        string[] features = new string[] { @@FEATURES@@ };
        int[][] colours = new int[][] { @@COLOURS@@ };
        int group = doc.Groups.Add("Almond print " + run);
        var box = BoundingBox.Empty;
        Func<int, string, int, ObjectAttributes> attributes = (layer, name, printLayer) =>
        {
            var a = new ObjectAttributes { LayerIndex = layer, Name = name };
            a.SetUserString("almond:print", run);
            if (printLayer >= 0) a.SetUserString("almond:print_layer", printLayer.ToString());
            a.AddToGroup(group);
            return a;
        };

        // the bed and the build volume
        double bx = @@BED_X@@ * k, by = @@BED_Y@@ * k, bz = @@BED_Z@@ * k;
        int bedLayer = Layer(doc, new string[] { "@@ROOT@@", "BED" }, 130, 130, 130);
        var plate = new Rectangle3d(new Plane(origin, Vector3d.ZAxis), bx, by).ToNurbsCurve();
        doc.Objects.AddCurve(plate, attributes(bedLayer, "bed", -1));
        var top = new Rectangle3d(new Plane(origin + Vector3d.ZAxis * bz, Vector3d.ZAxis), bx, by).ToNurbsCurve();
        doc.Objects.AddCurve(top, attributes(bedLayer, "build volume", -1));
        foreach (var corner in new Point3d[] { origin, origin + Vector3d.XAxis * bx, origin + Vector3d.XAxis * bx + Vector3d.YAxis * by, origin + Vector3d.YAxis * by })
            doc.Objects.AddLine(corner, corner + Vector3d.ZAxis * bz, attributes(bedLayer, "build volume", -1));
        double text = Math.Max(bx, by) * TEXT;
        string[] lines = new string[] { @@TEXT@@ };
        for (int i = 0; i < lines.Length; i++)
        {
            // the title line larger; dark text, readable at any scale (the bed's grey is for its lines)
            double h = i == 0 ? text * 1.4 : text;
            // text hangs from its point: the lines under the larger title start lower
            var at = new Plane(origin + Vector3d.YAxis * (-(i + 1.0) * text * 1.5 - (i > 0 ? 0.6 * text : 0.0)), Vector3d.XAxis, Vector3d.YAxis);
            var ta = attributes(bedLayer, "print summary", -1);
            ta.ColorSource = ObjectColorSource.ColorFromObject;
            ta.ObjectColor = System.Drawing.Color.FromArgb(40, 40, 40);
            doc.Objects.AddText(lines[i], at, h, "Arial", i == 0, false, ta);
        }
        box.Union(origin); box.Union(origin + new Vector3d(bx, by, bz));

        int curves = 0, meshes = 0, layerLines = 0;
        var layers = new Dictionary<int, int>();
        using (var reader = new System.IO.BinaryReader(System.IO.File.OpenRead(@"@@IN@@")))
        {
            reader.ReadBytes(4);
            int count = reader.ReadInt32();
            for (int n = 0; n < count; n++)
            {
                int feature = reader.ReadInt32(), printLayer = reader.ReadInt32();
                double z = reader.ReadSingle() * k;
                int points = reader.ReadInt32();
                var line = new Polyline(points);
                for (int i = 0; i < points; i++)
                {
                    double x = reader.ReadSingle() * k, y = reader.ReadSingle() * k;
                    line.Add(origin.X + x, origin.Y + y, origin.Z + z);
                }
                if (points < 2) continue;
                if (!layers.ContainsKey(feature))
                    layers[feature] = Layer(doc, new string[] { "@@ROOT@@", "PATHS", features[feature] },
                                            colours[feature][0], colours[feature][1], colours[feature][2]);
                if (doc.Objects.AddPolyline(line, attributes(layers[feature], features[feature], printLayer)) != Guid.Empty) curves++;
            }
            int lineCount = reader.ReadInt32(), lineLayer = -1;
            for (int n = 0; n < lineCount; n++)
            {
                int printLayer = reader.ReadInt32();
                double z = reader.ReadSingle() * k;
                int points = reader.ReadInt32();
                var line = new Polyline(points);
                for (int i = 0; i < points; i++)
                {
                    double x = reader.ReadSingle() * k, y = reader.ReadSingle() * k;
                    line.Add(origin.X + x, origin.Y + y, origin.Z + z);
                }
                if (points < 3) continue;
                if (lineLayer < 0) lineLayer = Layer(doc, new string[] { "@@ROOT@@", "LAYER LINES" }, @@LINE_COLOUR@@);
                if (doc.Objects.AddPolyline(line, attributes(lineLayer, "layer line", printLayer)) != Guid.Empty) layerLines++;
            }
            int meshCount = reader.ReadInt32();
            for (int n = 0; n < meshCount; n++)
            {
                int kind = reader.ReadInt32(), vertices = reader.ReadInt32(), faces = reader.ReadInt32();
                var mesh = new Mesh();
                mesh.Vertices.Capacity = vertices;
                for (int i = 0; i < vertices; i++)
                {
                    double x = reader.ReadSingle() * k, y = reader.ReadSingle() * k, z = reader.ReadSingle() * k;
                    mesh.Vertices.Add(origin.X + x, origin.Y + y, origin.Z + z);
                }
                for (int i = 0; i < faces; i++)
                {
                    int a = reader.ReadInt32(), b = reader.ReadInt32(), c = reader.ReadInt32(), d = reader.ReadInt32();
                    if (d < 0) mesh.Faces.AddFace(a, b, c); else mesh.Faces.AddFace(a, b, c, d);
                }
                mesh.Faces.CullDegenerateFaces();               // one face without area and Rhino refuses the whole mesh
                mesh.Unweld(RhinoMath.ToRadians(30.0), true);   // keep the layer steps crisp
                mesh.Normals.ComputeNormals();
                mesh.Compact();
                int layer = kind == 0
                    ? Layer(doc, new string[] { "@@ROOT@@", "PRINT" }, @@FILAMENT_COLOUR@@)
                    : Layer(doc, new string[] { "@@ROOT@@", "SUPPORT" }, 60, 180, 75);
                if (doc.Objects.AddMesh(mesh, attributes(layer, kind == 0 ? "printed body" : "supports", -1)) != Guid.Empty) meshes++;
            }
        }
        if (@@REPLACE@@)
        {
            // an earlier run leaves layers of line types it no longer has: remove the empty ones, deepest first
            foreach (var layer in doc.Layers.Where(l => !l.IsDeleted && (l.FullPath == "@@ROOT@@" || l.FullPath.StartsWith("@@ROOT@@::")))
                                            .OrderByDescending(l => l.FullPath.Length).ToList())
            {
                var on = doc.Objects.FindByLayer(layer);
                if (on != null && on.Length > 0) continue;
                if (doc.Layers.Any(l => !l.IsDeleted && l.ParentLayerId == layer.Id)) continue;
                doc.Layers.Delete(layer.Index, true);
            }
        }
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        string bb = "[" + string.Join(",", new double[] { box.Min.X, box.Min.Y, box.Min.Z, box.Max.X, box.Max.Y, box.Max.Z }
            .Select(v => v.ToString("0.###", inv))) + "]";
        System.IO.File.WriteAllText(@"@@REPORT@@", "{\"curves\":" + curves + ",\"layer_lines\":" + layerLines + ",\"meshes\":" + meshes
            + ",\"replaced\":" + deleted + ",\"preview_bbox\":" + bb + "}");
        doc.Views.Redraw();
        return new List<Guid>();
    }
}
"""


def bake_script(in_path: str, report_path: str, run_id: str, job: Job, origin_mm: tuple,
                shown: float, text: list, replace: bool = True, model_mm=None, gap_mm: float = 0.0) -> str:
    """C# that adds the ``write_bake_file`` preview to the document, ``shown`` times print size."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", run_id):
        raise ValueError("run_id must be letters, digits and dashes.")
    st = job.settings
    script = _BAKE
    for key, value in {
        "@@ROOT@@": LAYER_ROOT, "@@RUN@@": run_id, "@@SHOWN@@": repr(float(shown)),
        "@@X@@": repr(float(origin_mm[0])), "@@Y@@": repr(float(origin_mm[1])), "@@Z@@": repr(float(origin_mm[2])),
        "@@BED_X@@": repr(st.bed[0]), "@@BED_Y@@": repr(st.bed[1]), "@@BED_Z@@": repr(st.bed[2]),
        "@@REPLACE@@": "true" if replace else "false",
        "@@CLEAR@@": placement.CLEAR_OF_CS,
        "@@MODEL@@": placement.box_cs(model_mm, "u") if model_mm else "BoundingBox.Empty",
        "@@GAP@@": repr(float(gap_mm)),
        "@@FEATURES@@": ", ".join(f'"{name}"' for name in FEATURE_NAMES),
        "@@COLOURS@@": ", ".join("new int[] { %d, %d, %d }" % f[1] for f in FEATURES),
        "@@FILAMENT_COLOUR@@": "%d, %d, %d" % st.colour,
        "@@LINE_COLOUR@@": "%d, %d, %d" % tuple(int(c * 0.5) for c in st.colour),   # dark enough to read on the body
        "@@TEXT@@": ", ".join('@"' + _cs(line) + '"' for line in text),
        "@@IN@@": _cs(in_path), "@@REPORT@@": _cs(report_path)}.items():
        script = script.replace(key, value)
    return script


# --- the whole job against a Rhino that runs scripts --------------------------------------------

PROTOCOL = 1   # of the ``almond-mcp print`` conversation with the Rhino command
_REQUEST = ("guids", "printer", "filament", "layer_height_mm", "wall_loops", "top_layers", "bottom_layers",
            "infill_percent", "infill_pattern", "supports", "support_angle", "brim", "scale", "nozzle_mm",
            "cost_per_kg", "toolpaths", "add_to_rhino", "replace", "output_dir", "gcode", "gcode_flavour")


def run(execute, *, guids: list | None = None, printer: str = "A1", filament: str = "PLA",
        layer_height_mm: float = 0.2, wall_loops: int = 2, top_layers: int | None = None,
        bottom_layers: int | None = None, infill_percent: float = 15.0, infill_pattern: str = "grid",
        supports: str = "normal", support_angle: float = 30.0, brim: str = "auto", scale: float = 1.0,
        nozzle_mm: float = 0.4, cost_per_kg: float = 0.0, toolpaths: str = "auto", add_to_rhino: bool = True,
        replace: bool = True, output_dir: str = "", gcode: bool = False, gcode_flavour: str = "marlin") -> dict:
    """Mesh, slice, write the files and add the preview to Rhino; returns the reply.

    ``gcode`` also writes EXPERIMENTAL G-code for a Marlin or Klipper printer (``gcode_flavour``),
    checked by reading it back; see gcode.py.

    ``execute(script, what)`` runs one C# script in Rhino and returns its result
    ({"status": "success"}, or another status with a message). Never raises: what goes wrong
    comes back as {"status": "error", "message": ...}.
    """
    def error(message: str, **more) -> dict:
        return {"status": "error", "message": message, **more}

    try:
        st = settings(printer=printer, filament=filament, layer_height_mm=layer_height_mm, wall_loops=wall_loops,
                      top_layers=top_layers, bottom_layers=bottom_layers, infill_percent=infill_percent,
                      infill_pattern=infill_pattern, supports=supports, support_angle=support_angle, brim=brim,
                      scale=scale, nozzle_mm=nozzle_mm, cost_per_kg=cost_per_kg)
        shown = _choice(toolpaths, "toolpaths", ("auto", "all", "none"))
        if guids is not None and not isinstance(guids, (list, tuple)):
            raise ValueError("guids must be a list.")
        if not isinstance(output_dir, str):
            raise ValueError("output_dir must be text.")
        if not isinstance(gcode, bool):
            raise ValueError("gcode must be true or false.")
        flavour = _choice(gcode_flavour, "gcode_flavour", ("marlin", "klipper"))
        ids = [str(g).strip() for g in guids or [] if str(g).strip()]
        work = Path(tempfile.gettempdir()) / f"almond_print_{uuid.uuid4().hex[:12]}"
        export, blob, bake_in, bake_report = (work.with_suffix(s) for s in (".meshes.json", ".meshes.bin", ".bake.bin", ".bake.json"))
        extract = extract_script(str(export), str(blob), ids, st.scale)
    except ValueError as exc:
        return error(str(exc))
    try:
        try:
            result = execute(extract, "Meshing the objects")
        except Exception as exc:
            return error(f"Reading the objects from Rhino failed: {exc}")
        if result.get("status") != "success":
            return error(result.get("message") or "Reading the objects failed.")
        try:
            data = json.loads(export.read_text(encoding="utf-8"))
            objects = read_export(data, blob.read_bytes())
        except (OSError, ValueError):
            return error("Rhino ran the export but wrote no meshes.")
        skipped = [{"object_id": row.get("id"), "object": row.get("name") or f"{row.get('kind', 'object')} {str(row.get('id', ''))[:8]}",
                    "part": None, "fix": f"left out: {row.get('why', 'no mesh')}"} for row in data.get("skipped") or []]
        try:
            job = slice_job(objects, st)
        except ValueError as exc:
            return error(str(exc), flags=skipped, document_units=data.get("document_units"))
        job.flags[:0] = skipped
        try:
            folder = Path(output_dir) if output_dir.strip() else (
                paths.user_data_dir() / "print" / datetime.now().strftime("%Y%m%d-%H%M%S"))
            written = {}
            files = write_files(job, folder, gcode=gcode, gcode_flavour=flavour, written=written)
        except OSError as exc:
            return error(f"Writing the print files failed: {exc}")
        report = summary(job)
        if "timeline" in written:
            report["timeline"] = {"file": Path(written["timeline"]["file"]).name, "points": written["timeline"]["points"],
                                  "thinned_mm": written["timeline"]["thinned_mm"], "bytes": written["timeline"]["bytes"]}
        if "gcode" in written:
            report["gcode"] = written["gcode"]
        baked, placed = None, None
        if add_to_rhino:
            placed = write_bake_file(bake_in, job, shown)
            box = data.get("bbox_mm") or [0, 0, 0, 0, 0, 0]
            bed = st.bed
            gap = 0.15 * max(box[3] - box[0], box[4] - box[1]) + 0.1 * bed[0] * st.scale
            # the bed is put beside the model so that the print stands level with it, at model size
            origin = (box[3] + gap, (box[1] + box[4]) / 2 - bed[1] * st.scale / 2, box[2])
            use = report["filament_use"]
            text = ["3D print preview",
                    f"{st.printer_name}  |  {st.filament_name}  |  {st.layer_height_mm:g} mm layers",
                    f"{report['time']['total']}  |  {use['grams']:g} g  |  {use['metres']:g} m"
                    + (f"  |  cost {use['cost']:g}" if use["cost"] is not None else ""),
                    f"printed size {job.size[0]:.0f} x {job.size[1]:.0f} x {job.size[2]:.0f} mm"
                    + (f" (shown at model size, 1:{st.scale:g})" if st.scale != 1 else "")]
            try:
                result = execute(bake_script(str(bake_in), str(bake_report), uuid.uuid4().hex[:8], job, origin,
                                             st.scale, text, replace=bool(replace), model_mm=box, gap_mm=gap),
                                 "Adding the preview")
            except Exception as exc:
                return error(f"Adding the preview to Rhino failed: {exc}", files=files)
            if result.get("status") != "success":
                return error(result.get("message") or "Adding the preview failed.", files=files)
            try:
                baked = json.loads(bake_report.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                baked = {}
    finally:
        for path in (export, blob, bake_in, bake_report):
            path.unlink(missing_ok=True)
    reply = {"status": "success", **report, "document_units": data.get("document_units"),
             "folder": str(folder), "files": files}
    reply["decisions"] = report["decisions"][:60]
    if baked is not None:
        reply["rhino"] = {
            "layers": f"{LAYER_ROOT}::PRINT (the printed body), LAYER LINES, SUPPORT, BED, PATHS::<line type>",
            "path_curves": baked.get("curves"), "layer_lines": baked.get("layer_lines"), "meshes": baked.get("meshes"),
            "replaced_objects": baked.get("replaced"), "preview_bbox": baked.get("preview_bbox"),
            "shown_at": f"model size (1:{st.scale:g} print)" if st.scale != 1 else "print size",
            "path_layers_every": placed["path_layers_every"], "skin_layers_every": placed["skin_layers_every"],
            "body_steps_merged": placed["body_steps_merged"],
        }
        every, skin = placed["path_layers_every"], placed["skin_layers_every"]
        if every > 1:
            outside = ("outer walls and top, bottom and bridge lines are drawn on "
                       + ("every layer" if skin == 1 else f"every {_nth(skin)} layer"))
            reply["rhino"]["note"] = (f"{outside}, the lines inside (inner walls, infill, supports) on every "
                                      f"{_nth(every)} layer to keep the model light; toolpaths 'all' draws every layer")
    return reply


def main(stdin, stdout) -> int:
    """``almond-mcp print``: the engine behind the AlmondPrint3D command in Rhino (see manufacture.serve)."""
    from almond_mcp.manufacture import serve
    return serve(run, _REQUEST, PROTOCOL, "3D-print preparation", stdin, stdout)
