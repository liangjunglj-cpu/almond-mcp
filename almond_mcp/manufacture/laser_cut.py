"""Laser-cut preparation: Rhino solids -> flat, labelled, nested cut sheets.

The pipeline (docs/laser-cut.md):

1. ``extract_script`` has Rhino write every chosen solid as faces: plane and boundary loops for
   planar faces, surface samples and loops for curved ones (mm, model space).
2. ``prepare`` turns that into parts, with no layer setup and no cleaned-up model needed:

   * every pair of opposite parallel faces of a solid is a *board* (so one box is one board, and
     a whole building booleaned into one polysurface is its walls and slabs);
   * a board as thick as several sheets is laminated from that many layers;
   * where boards meet, the one modelled running through keeps the joint and the other is
     trimmed, or extended, to the real sheet thickness, so the parts fit;
   * the board that runs through is scored with where the others land on it;
   * a ruled curved wall is unrolled flat and gets living-hinge cuts sized to each bend;
   * storeys are found from the floor slabs and parts are numbered in assembly order per level and
     type (L1-S01, L1-W03, L3-R01, L1-C01);
   * parts are nested per material (``laser_nest``: several packing orders, part-empty shapes
     paired head to tail, small parts in the openings of big ones, optional grain lock) and get a
     single-stroke label that fits inside them, or a number, or a label on the offcut with a leader.

   Every decision is listed, and whatever could not be made into a part is flagged with what to
   change in the model.
3. ``write_dxf`` / ``write_svg`` write each sheet in millimetres in LightBurn's palette colours
   (CUT red, SCORE blue, LABEL black); ``write_docs`` writes the printable cut list, CSV, sheet maps
   and a label per sheet with the suggested laser settings (``laser_settings``); ``bake_script``
   adds the sheets and a 3D copy of the cut boards, tinted by level or material, to the Rhino
   document on ALMOND-LASER::* layers.

``run`` is the three steps against anything that runs the scripts in Rhino: the bridge for the
prepare_laser_cut MCP tool, the AlmondLaserCut Rhino command for ``main`` (``almond-mcp laser``).
Part of Almond's manufacture tools, with ``print_3d`` (docs/manufacture.md).

numpy, shapely and ezdxf only; no Rhino needed for step 2, which is what the tests exercise.
An independent implementation: it shares no code or data with any other laser-prep plug-in.
"""
from __future__ import annotations

import json
import math
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring, unary_union

from almond_mcp import __version__, paths
from almond_mcp.manufacture import laser_settings, placement
from almond_mcp.manufacture.laser_nest import Placement, Sheet, rotate_geom, rotate_xy
from almond_mcp.manufacture.laser_nest import nest as _nest

LAYER_ROOT = "ALMOND-LASER"
# The process layers of the sheets, in the colours of LightBurn's palette (C02 red, C01 blue, C00 black,
# C08 grey) so the files open with one layer per process in LightBurn and RDWorks, which sort by colour:
# CUT through, SCORE a light line (where parts land), LABEL a vector-engraved label, SHEET not output.
KINDS = ("CUT", "SCORE", "LABEL", "SHEET")
COLOURS = {"CUT": (255, 0, 0), "SCORE": (0, 0, 255), "LABEL": (0, 0, 0), "SHEET": (180, 180, 180),
           "ASSEMBLY": (196, 160, 110)}
DXF_COLOURS = {"CUT": 1, "SCORE": 5, "LABEL": 7, "SHEET": 8}
PROCESS = {"CUT": "cut through", "SCORE": "score: a light line, not through", "LABEL": "engrave the labels (vector line)",
           "SHEET": "do not output: sheet edge and title"}
# Pale tints to tell boards apart by level (or material) in the assembly, the sheet maps and the cut list
TINTS = ((207, 227, 245), (246, 220, 194), (214, 236, 210), (234, 215, 240), (247, 239, 192), (211, 236, 233),
         (240, 212, 212), (222, 222, 236), (236, 228, 214), (220, 238, 200))
LABEL_MODES = ("engrave", "score", "off")
LABEL_FORMATS = ("auto", "level", "type", "number")
ROTATIONS = ("free", "grain")
COLOUR_BY = ("level", "material")
ELEMENTS = {"S": "slab", "W": "wall", "R": "roof", "C": "curved wall"}
POLYLINE_TOLERANCE_MM = 0.02   # chord error of exported curves, at cut size
MAX_OBJECTS = 2000

_PARALLEL = math.cos(math.radians(1.0))   # |cos| above this: same axis
_PERPENDICULAR = math.sin(math.radians(0.5))  # |cos| below this: at right angles
_THIN = 0.1            # mm: slab used to ask "what touches this plane"
_SNAP = 1e-3           # mm: overlap given to shapes that should share an edge
_CLAIM = 0.9           # a board passing this far through another's thickness runs through it
_EXPLAINED = 0.6       # below this share of a solid's volume in parts, the solid is flagged
_COVERED = 0.85        # a face pair this much inside accepted boards is their edge, not a board

# Sheet materials, to name the sheets and to warn early. Rules of thumb for a CO2 laser, not a
# material database: (name on the sheet, typical kerf in mm, how a curved wall is made, thickest
# sheet usually cut in one pass in mm). "cut" = living-hinge cuts, "bend" = flexes as it is,
# "rigid" = neither. The kerf is only reported: compensation is what kerf_mm says.
MATERIAL_TYPES = {
    "board": ("board", None, "cut", None),
    "plywood": ("plywood", 0.15, "cut", 6.0),
    "mdf": ("MDF", 0.15, "cut", 6.0),
    "basswood": ("basswood", 0.15, "cut", 6.0),
    "balsa": ("balsa", 0.2, "rigid", 6.0),
    "acrylic": ("acrylic", 0.2, "rigid", 10.0),
    "greyboard": ("greyboard", 0.1, "rigid", 3.0),
    "cardboard": ("cardboard", 0.15, "rigid", 6.0),
    "foamboard": ("foam board", 0.4, "rigid", 10.0),
    "card": ("card", 0.1, "bend", 1.0),
}


# --- options ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Material:
    name: str
    thickness_mm: float
    sheet_mm: tuple
    layers: tuple = ()
    guids: tuple = ()
    kind: str = "board"      # a key of MATERIAL_TYPES
    kerf_mm: float = 0.0

    @property
    def label(self) -> str:
        return MATERIAL_TYPES[self.kind][0]

    @property
    def typical_kerf_mm(self) -> float | None:
        return MATERIAL_TYPES[self.kind][1]

    @property
    def curves_by(self) -> str:
        return MATERIAL_TYPES[self.kind][2]

    def notes(self) -> list:
        """What the material type says about this sheet (flags start with FLAG)."""
        out = []
        limit = MATERIAL_TYPES[self.kind][3]
        if limit is not None and self.thickness_mm > limit + 1e-9:
            out.append(f"FLAG {self.thickness_mm:g} mm {self.label} is thicker than a laser usually cuts in one "
                       f"pass (about {limit:g} mm): check the machine, or laminate thinner sheets")
        if self.typical_kerf_mm is not None and self.kerf_mm == 0:
            out.append(f"kerf not compensated; a laser takes about {self.typical_kerf_mm:g} mm out of "
                       f"{self.label} (measure yours and pass kerf_mm for a tight fit)")
        return out


@dataclass
class Options:
    thickness_mm: float = 3.0
    scale: float = 1.0
    sheet_mm: tuple = (600.0, 300.0)
    spacing_mm: float = 2.0
    margin_mm: float = 5.0
    kerf_mm: float = 0.0
    max_layers: int = 4
    living_hinges: bool = True
    engrave_marks: bool = True
    hinge_degrees: float = 6.0
    material_name: str = "board"
    material_kind: str = "board"
    materials: list = field(default_factory=list)
    labels: str = "engrave"          # engrave | score | off
    label_format: str = "auto"       # auto | level | type | number
    label_prefix: str = ""
    label_sheet: bool = False        # add the sheet number to each label: L1-W03/2
    rotation: str = "free"           # free | grain (parts keep their direction: plywood grain)
    laser_power_w: float = 60.0
    colour_by: str = "level"         # level | material

    @property
    def default_material(self) -> Material:
        return Material(self.material_name, self.thickness_mm, tuple(self.sheet_mm), kind=self.material_kind,
                        kerf_mm=self.kerf_mm)

    @property
    def all_materials(self) -> list:
        return [self.default_material, *self.materials]


def _finite(value, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number.")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}.")
    return float(value)


def material_name(value: str) -> str:
    """A material name that is safe as a layer and file name."""
    name = re.sub(r"[^A-Za-z0-9 ._-]+", " ", str(value or "")).strip()
    name = re.sub(r"\s+", " ", name)
    if not name or len(name) > 40:
        raise ValueError("A material name must be 1-40 letters, digits, spaces, dots, dashes or underscores.")
    return name


def material_kind(value) -> str:
    """The key of a material type: "MDF", "foam board" and "Foamboard" are all found."""
    key = re.sub(r"[^a-z0-9]+", "", str(value or "board").lower())
    if key not in MATERIAL_TYPES:
        raise ValueError(f"Unknown material {value!r}. Known: {', '.join(MATERIAL_TYPES)}.")
    return key


def _choice(value, name: str, allowed: tuple) -> str:
    key = str(value or "").strip().lower().replace("-", "")
    for option in allowed:
        if key == option.replace("-", ""):
            return option
    raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")


def options(thickness_mm: float = 3.0, scale: float = 1.0, sheet_width_mm: float = 600.0,
            sheet_height_mm: float = 300.0, spacing_mm: float = 2.0, margin_mm: float = 5.0,
            kerf_mm: float = 0.0, max_layers: int = 4, living_hinges: bool = True,
            engrave_marks: bool = True, materials: list | None = None, material: str = "board",
            labels: str = "engrave", label_format: str = "auto", label_prefix: str = "",
            label_sheet_number: bool = False, rotation: str = "free", laser_power_w: float = 60.0,
            colour_by: str = "level") -> Options:
    """Checked options; raises ValueError with a message for the tool reply."""
    out = Options(
        thickness_mm=_finite(thickness_mm, "thickness_mm", 0.2, 50.0),
        scale=_finite(scale, "scale", 0.01, 10000.0),
        sheet_mm=(_finite(sheet_width_mm, "sheet_width_mm", 20.0, 10000.0),
                  _finite(sheet_height_mm, "sheet_height_mm", 20.0, 10000.0)),
        spacing_mm=_finite(spacing_mm, "spacing_mm", 0.0, 100.0),
        margin_mm=_finite(margin_mm, "margin_mm", 0.0, 500.0),
        kerf_mm=_finite(kerf_mm, "kerf_mm", 0.0, 2.0),
        living_hinges=bool(living_hinges), engrave_marks=bool(engrave_marks),
        labels=_choice(labels, "labels", LABEL_MODES), label_format=_choice(label_format, "label_format", LABEL_FORMATS),
        label_sheet=bool(label_sheet_number), rotation=_choice(rotation, "rotation", ROTATIONS),
        laser_power_w=_finite(laser_power_w, "laser_power_w", 10.0, 400.0),
        colour_by=_choice(colour_by, "colour_by", COLOUR_BY))
    prefix = str(label_prefix or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9.-]{0,6}", prefix):
        raise ValueError("label_prefix must be up to 6 letters, digits, dots or dashes.")
    out.label_prefix = prefix
    if isinstance(max_layers, bool) or not isinstance(max_layers, int) or not 1 <= max_layers <= 200:
        raise ValueError("max_layers must be a whole number from 1 to 200.")
    out.max_layers = max_layers
    if 2 * out.margin_mm >= min(out.sheet_mm) - 1.0:
        raise ValueError("margin_mm leaves no room on the sheet.")
    out.material_kind = material_kind(material)
    out.material_name = material_name(f"{out.thickness_mm:g}mm {MATERIAL_TYPES[out.material_kind][0]}")
    names = {out.material_name.lower()}
    for row in materials or []:
        if not isinstance(row, dict):
            raise ValueError("Each material must be an object with name and thickness_mm.")
        unknown = set(row) - {"name", "type", "thickness_mm", "kerf_mm", "layers", "guids", "sheet_width_mm",
                              "sheet_height_mm"}
        if unknown:
            raise ValueError(f"Unknown material field(s): {', '.join(sorted(unknown))}.")
        kind = material_kind(row.get("type", out.material_kind))
        thickness = _finite(row.get("thickness_mm"), "thickness_mm", 0.2, 50.0)
        name = material_name(row.get("name") or f"{thickness:g}mm {MATERIAL_TYPES[kind][0]}")
        if name.lower() in names:
            raise ValueError(f"Material name {name!r} is used twice.")
        names.add(name.lower())
        layers = tuple(str(v).strip().lower() for v in row.get("layers") or [] if str(v).strip())
        guids = tuple(str(v).strip().lower() for v in row.get("guids") or [] if str(v).strip())
        if not layers and not guids:
            raise ValueError(f"Material {name!r} needs layers or guids saying which solids are made of it.")
        sheet = (_finite(row.get("sheet_width_mm", out.sheet_mm[0]), "sheet_width_mm", 20.0, 10000.0),
                 _finite(row.get("sheet_height_mm", out.sheet_mm[1]), "sheet_height_mm", 20.0, 10000.0))
        if 2 * out.margin_mm >= min(sheet) - 1.0:
            raise ValueError(f"margin_mm leaves no room on the {name} sheet.")
        out.materials.append(Material(name, thickness, sheet, layers, guids, kind=kind,
                                      kerf_mm=_finite(row.get("kerf_mm", out.kerf_mm), "kerf_mm", 0.0, 2.0)))
    return out


def material_for(opts: Options, guid: str, layer: str) -> Material:
    """The material of one solid: by guid, then by layer (full path, a parent path or the leaf name)."""
    guid, layer = str(guid).lower(), str(layer).lower()
    for mat in opts.materials:
        if guid in mat.guids:
            return mat
    leaf = layer.split("::")[-1]
    for mat in opts.materials:
        if any(layer == name or leaf == name or layer.startswith(name + "::") for name in mat.layers):
            return mat
    return opts.default_material


# --- small geometry helpers -------------------------------------------------------------------

def _frame(n) -> np.ndarray:
    """Rows U, V, N: a right-handed frame with N the given normal, U horizontal, V up where it can be."""
    n = np.asarray(n, dtype=float)
    n = n / np.linalg.norm(n)
    u = np.cross((0.0, 0.0, 1.0), n)
    if np.linalg.norm(u) < 1e-6:
        u = np.array((1.0, 0.0, 0.0))
    u = u / np.linalg.norm(u)
    return np.array((u, np.cross(n, u), n))


def _polys(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if hasattr(geom, "geoms"):
        return [p for g in geom.geoms for p in _polys(g)]
    return []


def _lines(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type in ("LineString", "LinearRing"):
        return [LineString(geom.coords)]
    if hasattr(geom, "geoms"):
        return [l for g in geom.geoms for l in _lines(g)]
    return []


def _clean(geom):
    """A valid polygonal geometry (possibly empty)."""
    if geom is None or geom.is_empty:
        return Polygon()
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    parts = [p for p in _polys(geom) if p.area > 1e-9]
    return unary_union(parts) if parts else Polygon()


def _ring_area(xy: np.ndarray) -> float:
    x, y = xy[:, 0], xy[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _polygon(rings: list):
    """Polygon from 2D rings: the largest is the outline, the rest are holes."""
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return Polygon()
    rings = sorted(rings, key=lambda r: -abs(_ring_area(r)))
    outer = _clean(Polygon(rings[0]))
    holes = [_clean(Polygon(r)) for r in rings[1:]]
    holes = [h for h in holes if not h.is_empty]
    return _clean(outer.difference(unary_union(holes))) if holes else outer


def _map(geom, src: np.ndarray, w: float, dst: np.ndarray):
    """A shape drawn in frame ``src`` at height ``w``, as seen in the plane of frame ``dst``."""
    m = dst[:2] @ src[:2].T
    off = w * (dst[:2] @ src[2])
    return affinity.affine_transform(geom, [m[0, 0], m[0, 1], m[1, 0], m[1, 1], off[0], off[1]])


def _strip(geom, a: float, b: float, lo: float, hi: float):
    """The part of ``geom`` with lo <= a*x + b*y <= hi."""
    s = math.hypot(a, b)
    if s < 1e-12 or geom.is_empty:
        return Polygon()
    g = np.array((a, b)) / s
    h = np.array((-g[1], g[0]))
    x0, y0, x1, y1 = geom.bounds
    centre = np.array(((x0 + x1) / 2, (y0 + y1) / 2))
    reach = math.hypot(x1 - x0, y1 - y0) + 1.0
    mid = float(h @ centre)
    corners = [g * (t / s) + h * (mid + side * reach)
               for t, side in ((lo, -1), (hi, -1), (hi, 1), (lo, 1))]
    return _clean(geom.intersection(Polygon(corners)))


# --- stroke font ------------------------------------------------------------------------------

# Single-stroke capitals on a 4 x 6 grid, so labels are vectors a laser can engrave.
_GLYPHS = {
    "0": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(0, 0), (4, 6)]],
    "1": [[(1, 5), (2, 6), (2, 0)], [(1, 0), (3, 0)]],
    "2": [[(0, 5), (1, 6), (3, 6), (4, 5), (4, 4), (0, 0), (4, 0)]],
    "3": [[(0, 6), (4, 6), (4, 0), (0, 0)], [(1, 3), (4, 3)]],
    "4": [[(3, 0), (3, 6), (0, 2), (4, 2)]],
    "5": [[(4, 6), (0, 6), (0, 3), (4, 3), (4, 0), (0, 0)]],
    "6": [[(4, 6), (0, 6), (0, 0), (4, 0), (4, 3), (0, 3)]],
    "7": [[(0, 6), (4, 6), (1, 0)]],
    "8": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(0, 3), (4, 3)]],
    "9": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 3), (4, 3)]],
    "A": [[(0, 0), (2, 6), (4, 0)], [(1, 3), (3, 3)]],
    "B": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)], [(3, 3), (4, 2), (4, 1), (3, 0), (0, 0)]],
    "C": [[(4, 6), (0, 6), (0, 0), (4, 0)]],
    "D": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 1), (3, 0), (0, 0)]],
    "E": [[(4, 6), (0, 6), (0, 0), (4, 0)], [(0, 3), (3, 3)]],
    "F": [[(4, 6), (0, 6), (0, 0)], [(0, 3), (3, 3)]],
    "G": [[(4, 6), (0, 6), (0, 0), (4, 0), (4, 3), (2, 3)]],
    "H": [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    "I": [[(2, 0), (2, 6)], [(1, 0), (3, 0)], [(1, 6), (3, 6)]],
    "J": [[(4, 6), (4, 0), (0, 0), (0, 2)]],
    "K": [[(0, 0), (0, 6)], [(4, 6), (0, 3), (4, 0)]],
    "L": [[(0, 6), (0, 0), (4, 0)]],
    "M": [[(0, 0), (0, 6), (2, 3), (4, 6), (4, 0)]],
    "N": [[(0, 0), (0, 6), (4, 0), (4, 6)]],
    "O": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)]],
    "P": [[(0, 0), (0, 6), (4, 6), (4, 3), (0, 3)]],
    "Q": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(2, 2), (4, 0)]],
    "R": [[(0, 0), (0, 6), (4, 6), (4, 3), (0, 3)], [(2, 3), (4, 0)]],
    "S": [[(4, 6), (0, 6), (0, 3), (4, 3), (4, 0), (0, 0)]],
    "T": [[(0, 6), (4, 6)], [(2, 6), (2, 0)]],
    "U": [[(0, 6), (0, 0), (4, 0), (4, 6)]],
    "V": [[(0, 6), (2, 0), (4, 6)]],
    "W": [[(0, 6), (1, 0), (2, 4), (3, 0), (4, 6)]],
    "X": [[(0, 0), (4, 6)], [(0, 6), (4, 0)]],
    "Y": [[(0, 6), (2, 3), (4, 6)], [(2, 3), (2, 0)]],
    "Z": [[(0, 6), (4, 6), (0, 0), (4, 0)]],
    "-": [[(1, 3), (3, 3)]],
    ".": [[(2, 0), (2, 0.6)]],
    "/": [[(0, 0), (4, 6)]],
}
_ADVANCE = 6.0  # grid units per character


def text_width(text: str, height: float) -> float:
    return max(0.0, (len(text) * _ADVANCE - 2.0)) * height / 6.0


def text_strokes(text: str, x: float, y: float, height: float) -> list:
    """Polylines of ``text`` (capitals, digits, - . /) with its lower-left corner at (x, y)."""
    k = height / 6.0
    out = []
    for i, char in enumerate(str(text).upper()):
        for stroke in _GLYPHS.get(char, []):
            out.append(np.array([(x + (i * _ADVANCE + px) * k, y + py * k) for px, py in stroke]))
    return out


# --- solids from the Rhino export -------------------------------------------------------------

@dataclass
class _Face:
    n: np.ndarray
    c: float           # n . p for points p of the face
    loops: list        # [(k, 3)]
    area: float


@dataclass
class _Curved:
    d: np.ndarray      # ruling direction
    plan: np.ndarray   # (k, 3) points along the surface across the rulings
    loops: list        # [(k, 3)], outline first
    area: float


@dataclass
class Solid:
    index: int
    id: str
    name: str
    layer: str
    kind: str
    closed: bool
    volume: float
    planar: list
    curved: list
    unruled: int = 0   # curved faces that are not ruled in one direction (domes, cones, twisted)

    @property
    def title(self) -> str:
        return self.name or f"{self.kind} {self.id[:8]}"


def _loops(raw: list, scale: float) -> list:
    out = []
    for flat in raw or []:
        pts = np.asarray(flat, dtype=float).reshape(-1, 3) / scale
        if len(pts) > 1 and np.linalg.norm(pts[0] - pts[-1]) < 1e-6:
            pts = pts[:-1]
        if len(pts) >= 3:
            out.append(pts)
    return out


def _curved_face(raw: dict, scale: float) -> _Curved | None:
    normals = np.asarray(raw.get("normals") or [], dtype=float).reshape(-1, 3)
    loops = _loops(raw.get("loops"), scale)
    if len(normals) < 4 or not loops:
        return None
    normals = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    values, vectors = np.linalg.eigh(normals.T @ normals / len(normals))
    # ruled in one direction (a general cylinder): every normal is square to that direction
    if values[1] < 1e-9 or values[0] > max(1e-8, 0.01 * values[1]):
        return None
    d = vectors[:, 0]
    if d[int(np.argmax(np.abs(d)))] < 0:
        d = -d
    frame = _frame(d)
    best, best_length = None, 0.0
    for key in ("iso_u", "iso_v"):
        pts = np.asarray(raw.get(key) or [], dtype=float).reshape(-1, 3) / scale
        if len(pts) < 2:
            continue
        flat = pts @ frame[:2].T
        length = float(np.linalg.norm(np.diff(flat, axis=0), axis=1).sum())
        if length > best_length:
            best, best_length = pts, length
    if best is None or best_length < 1e-3:
        return None
    outline = loops[0] @ frame.T
    height = float(outline[:, 2].max() - outline[:, 2].min())
    return _Curved(d=d, plan=best, loops=loops, area=best_length * height)


def parse_extract(data: dict, scale: float = 1.0) -> list:
    """Solids of the export JSON at cut size: model millimetres divided by ``scale``."""
    solids = []
    for index, raw in enumerate(data.get("objects") or []):
        planar, curved, unruled = [], [], 0
        for face in raw.get("faces") or []:
            if face.get("planar"):
                loops = _loops(face.get("loops"), scale)
                n = np.asarray(face.get("n") or (0, 0, 0), dtype=float)
                if not loops or np.linalg.norm(n) < 1e-9:
                    continue
                n = n / np.linalg.norm(n)
                frame = _frame(n)
                area = _polygon([loop @ frame[:2].T for loop in loops]).area
                if area > 1e-6:
                    planar.append(_Face(n=n, c=float(np.mean(loops[0] @ n)), loops=loops, area=area))
            else:
                face_c = _curved_face(face, scale)
                if face_c is None:
                    unruled += 1
                else:
                    curved.append(face_c)
        solids.append(Solid(index=index, id=str(raw.get("id") or ""), name=str(raw.get("name") or ""),
                            layer=str(raw.get("layer") or ""), kind=str(raw.get("kind") or "object"),
                            closed=bool(raw.get("closed")),
                            volume=float(raw.get("volume_mm3") or 0.0) / scale ** 3,
                            planar=planar, curved=curved, unruled=unruled))
    return solids


# --- boards -----------------------------------------------------------------------------------

@dataclass
class Board:
    solid: Solid
    material: Material
    frame: np.ndarray
    w_lo: float            # modelled extent along the normal
    w_hi: float
    profile: object        # modelled outline in the frame's plane
    layers: int = 1
    kind: str = "planar"   # planar | curved (curved: a prism of the wall's plan band, frame normal = ruling)
    final: object = None   # outline after joints (planar)
    grow: list = field(default_factory=list)
    cuts: list = field(default_factory=list)
    marks: dict = field(default_factory=dict)   # +1 / -1 face -> geometry
    flat: object = None    # unrolled outline (curved)
    slits: list = field(default_factory=list)
    band: object = None    # plan band at the real sheet thickness (curved)
    notes: list = field(default_factory=list)
    label: str = ""
    level: int = 1

    @property
    def modelled(self) -> float:
        return self.w_hi - self.w_lo

    @property
    def thickness(self) -> float:
        return self.layers * self.material.thickness_mm

    @property
    def a_lo(self) -> float:
        if self.kind == "curved":
            return self.w_lo
        return (self.w_lo + self.w_hi) / 2 - self.thickness / 2

    @property
    def a_hi(self) -> float:
        if self.kind == "curved":
            return self.w_hi
        return (self.w_lo + self.w_hi) / 2 + self.thickness / 2

    @property
    def real_profile(self):
        """Outline of the prism this board really occupies."""
        if self.kind == "curved":
            return self.band
        return self.final if self.final is not None else self.profile

    @property
    def horizontal(self) -> bool:
        return abs(self.frame[2][2]) > 0.5

    def centre(self) -> np.ndarray:
        shape = self.real_profile
        c = shape.centroid if not shape.is_empty else Point(0, 0)
        return self.frame.T @ np.array((c.x, c.y, (self.w_lo + self.w_hi) / 2))


def _footprint(src: np.ndarray, profile, lo_s: float, hi_s: float,
               dst: np.ndarray, lo: float, hi: float):
    """Where the prism (``profile`` in frame ``src``, from lo_s to hi_s along its normal) lies inside
    the slab lo..hi of frame ``dst``, projected on that frame's plane, and how far through the slab it
    reaches (0..1). A laser cuts square, so the projection is everything the prism touches."""
    empty = (Polygon(), 0.0)
    if profile is None or profile.is_empty or hi - lo <= 0:
        return empty
    nb, nt = src[2], dst[2]
    c = float(nb @ nt)
    if abs(c) > _PARALLEL:
        a, b = sorted((c * lo_s, c * hi_s))
        overlap = min(b, hi) - max(a, lo)
        if overlap <= 1e-6:
            return empty
        return _clean(_map(profile, src, (lo_s + hi_s) / 2, dst)), min(1.0, overlap / (hi - lo))
    a, b = float(nt @ src[0]), float(nt @ src[1])
    if abs(c) < _PERPENDICULAR:
        clip = _strip(profile, a, b, lo, hi)
        pieces = [p for p in _polys(clip) if p.area > 1e-7]
        if not pieces:
            return empty
        line = np.cross(nt, nb)
        line = line / np.linalg.norm(line)
        along = np.array((line @ src[0], line @ src[1]))
        across = np.array((a, b))
        d_dir = np.array((line @ dst[0], line @ dst[1]))
        b_dir = np.array((nb @ dst[0], nb @ dst[1]))
        rects, reach = [], []
        for piece in pieces:
            xy = np.asarray(piece.exterior.coords)
            s = xy @ along
            reach.extend(xy @ across)
            s0, s1 = float(s.min()), float(s.max())
            if s1 - s0 < 1e-6:
                continue
            rects.append(Polygon([d_dir * s0 + b_dir * lo_s, d_dir * s1 + b_dir * lo_s,
                                  d_dir * s1 + b_dir * hi_s, d_dir * s0 + b_dir * hi_s]))
        if not rects:
            return empty
        through = (min(max(reach), hi) - max(min(reach), lo)) / (hi - lo)
        return _clean(unary_union(rects)), max(0.0, min(1.0, through))
    # oblique: slices through the prism's thickness
    slices, reach = [], []
    steps = np.linspace(lo_s, hi_s, 9)
    for w in steps:
        clip = _strip(profile, a, b, lo - c * w, hi - c * w)
        for piece in _polys(clip):
            if piece.area > 1e-7:
                slices.append(_map(piece, src, float(w), dst))
                reach.extend(np.asarray(piece.exterior.coords) @ np.array((a, b)) + c * w)
    if not slices:
        return empty
    close = (hi_s - lo_s) / 8 + _SNAP
    shape = _clean(unary_union(slices).buffer(close, join_style="mitre").buffer(-close, join_style="mitre"))
    through = (min(max(reach), hi) - max(min(reach), lo)) / (hi - lo)
    return shape, max(0.0, min(1.0, through))


def _model_footprint(board: Board, dst: np.ndarray, lo: float, hi: float):
    return _footprint(board.frame, board.profile, board.w_lo, board.w_hi, dst, lo, hi)


def _box3(shape, frame: np.ndarray, lo: float, hi: float) -> tuple:
    """World bounding box of the prism ``shape`` (in ``frame``'s plane) from lo to hi along its normal."""
    x0, y0, x1, y1 = shape.bounds
    corners = np.array([(x, y, w) for x in (x0, x1) for y in (y0, y1) for w in (lo, hi)]) @ frame
    return corners.min(axis=0), corners.max(axis=0)


def _apart(a: tuple, b: tuple, reach: float = 0.05) -> bool:
    return bool(np.any(a[0] > b[1] + reach) or np.any(b[0] > a[1] + reach))


def _coverage(region, frame: np.ndarray, lo: float, hi: float, boards: list) -> float:
    if region.is_empty or region.area <= 0:
        return 1.0
    here = _box3(region, frame, lo, hi)
    boards = [b for b in boards if not _apart(here, _box3(b.profile, b.frame, b.w_lo, b.w_hi))]
    shapes = [_model_footprint(b, frame, lo, hi)[0] for b in boards]
    shapes = [s for s in shapes if not s.is_empty]
    if not shapes:
        return 0.0
    return region.intersection(unary_union(shapes)).area / region.area


def _planar_candidates(solid: Solid) -> list:
    """Opposite parallel face pairs of one solid, as (thickness, frame, w_lo, w_hi, profile, region)."""
    faces = solid.planar
    links = []
    flat: dict = {}     # (frame key, face) -> the face drawn in that frame: faces of one direction share it

    def drawn(k: int, frame: np.ndarray, key: tuple):
        if (key, k) not in flat:
            flat[(key, k)] = _polygon([loop @ frame[:2].T for loop in faces[k].loops])
        return flat[(key, k)]

    for i, f in enumerate(faces):
        frame = _frame(f.n)
        key = tuple(np.round(f.n, 6))
        pf = drawn(i, frame, key)
        fx0, fy0, fx1, fy1 = pf.bounds
        partners = []
        for j, g in enumerate(faces):
            if i == j or float(f.n @ g.n) > -_PARALLEL:
                continue
            d = f.c + g.c   # g lies this far behind f
            if d <= 1e-3:
                continue
            pg = drawn(j, frame, key)
            gx0, gy0, gx1, gy1 = pg.bounds
            if gx0 > fx1 or fx0 > gx1 or gy0 > fy1 or fy0 > gy1:
                continue
            overlap = pf.intersection(pg)
            if overlap.area > 1e-3:
                partners.append((d, j, overlap))
        claimed = Polygon()
        for d, j, overlap in sorted(partners, key=lambda p: p[0]):
            seen = overlap.difference(claimed)   # a nearer face hides the ones behind it
            if seen.area > max(1e-3, 0.02 * overlap.area) and not seen.buffer(-0.02).is_empty:
                links.append((d, i, j))
            claimed = claimed.union(overlap)
    # faces linked at the same distance are the two sides of one board
    groups: list = []
    for d, i, j in sorted(links):
        for group in groups:
            if abs(group["d"] - d) <= 0.02 and (i in group["faces"] or j in group["faces"]):
                group["faces"].update((i, j))
                break
        else:
            groups.append({"d": d, "faces": {i, j}})
    merged = True
    while merged:
        merged = False
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                if abs(groups[a]["d"] - groups[b]["d"]) <= 0.02 and groups[a]["faces"] & groups[b]["faces"]:
                    groups[a]["faces"] |= groups.pop(b)["faces"]
                    merged = True
                    break
            if merged:
                break
    out = []
    for group in groups:
        members = sorted(group["faces"], key=lambda k: -faces[k].area)
        n0 = faces[members[0]].n
        frame = _frame(n0)
        front = [k for k in members if float(faces[k].n @ n0) > 0]
        back = [k for k in members if float(faces[k].n @ n0) < 0]
        if not front or not back:
            continue
        shape = {side: unary_union([_polygon([loop @ frame[:2].T for loop in faces[k].loops]) for k in ks])
                 for side, ks in (("front", front), ("back", back))}
        w_hi = max(faces[k].c for k in front)
        out.append({"d": group["d"], "frame": frame, "w_lo": w_hi - group["d"], "w_hi": w_hi,
                    "profile": _clean(shape["front"].union(shape["back"])),
                    "region": _clean(shape["front"].intersection(shape["back"]))})
    # one wall whose faces were split by a seam is still one board
    merged = True
    while merged:
        merged = False
        for a in range(len(out)):
            for b in range(a + 1, len(out)):
                A, B = out[a], out[b]
                same = (abs(float(A["frame"][2] @ B["frame"][2])) > _PARALLEL and abs(A["d"] - B["d"]) <= 0.02)
                if not same:
                    continue
                sign = 1.0 if float(A["frame"][2] @ B["frame"][2]) > 0 else -1.0
                b_hi = max(sign * B["w_lo"], sign * B["w_hi"])
                if abs(b_hi - A["w_hi"]) > 0.02:
                    continue
                other = _clean(_map(B["profile"], B["frame"], 0.0, A["frame"]))
                if A["profile"].distance(other) > _SNAP:
                    continue
                region = _clean(_map(B["region"], B["frame"], 0.0, A["frame"]))
                A["profile"] = _clean(A["profile"].buffer(_SNAP).union(other.buffer(_SNAP)).buffer(-_SNAP))
                A["region"] = _clean(A["region"].union(region))
                out.pop(b)
                merged = True
                break
            if merged:
                break
    return out


def _curved_boards(solid: Solid, material: Material, opts: Options) -> list:
    """Ruled curved walls of one solid: the two offset faces of each, as a prism of the plan band."""
    boards = []
    faces = sorted(solid.curved, key=lambda f: -f.area)
    used: set = set()
    t = material.thickness_mm
    for i, f in enumerate(faces):
        if i in used:
            continue
        frame = _frame(f.d)
        plan = f.plan @ frame[:2].T
        keep = np.r_[True, np.linalg.norm(np.diff(plan, axis=0), axis=1) > 1e-6]
        plan = plan[keep]
        if len(plan) < 3:
            continue
        line = LineString(plan)
        samples = [line.interpolate(k, normalized=True) for k in np.linspace(0.1, 0.9, 17)]
        best = None
        for j, g in enumerate(faces):
            if j == i or j in used or abs(float(f.d @ g.d)) < _PARALLEL:
                continue
            other = LineString(g.plan @ frame[:2].T)
            dist = np.array([other.distance(p) for p in samples])
            if dist.mean() < 0.05 or dist.std() > 0.05 + 0.05 * dist.mean():
                continue   # not a constant offset: not the other side of this wall
            if best is None or dist.mean() < best[0]:
                best = (float(dist.mean()), j, other)
        if best is None:
            continue
        d_model, j, other = best
        if round(d_model / t) > max(opts.max_layers, 1) or d_model > 0.5 * line.length:
            continue
        used.update((i, j))
        outline = f.loops[0] @ frame.T
        s_all = np.array([line.project(Point(p[:2])) for p in outline])
        closed = bool(np.linalg.norm(plan[0] - plan[-1]) < 0.05)
        if not closed and s_all.max() - s_all.min() > 1.0:
            line = substring(line, float(s_all.min()), float(s_all.max()))
        mid = None
        for side in (1.0, -1.0):
            candidate = max(_lines(line.offset_curve(side * d_model / 2)), key=lambda l: l.length, default=None)
            if candidate is None:
                continue
            gap = np.mean([other.distance(candidate.interpolate(k, normalized=True)) for k in (0.25, 0.5, 0.75)])
            if mid is None or gap < mid[0]:
                mid = (gap, candidate)
        if mid is None:
            continue
        mid = mid[1]
        if mid.project(Point(line.coords[0])) > mid.length / 2:
            mid = LineString(list(mid.coords)[::-1])
        h0, h1 = float(outline[:, 2].min()), float(outline[:, 2].max())
        board = Board(solid=solid, material=material, frame=frame, w_lo=h0, w_hi=h1,
                      profile=_clean(mid.buffer(d_model / 2, cap_style="flat")), kind="curved")
        board.band = _clean(mid.buffer(t / 2, cap_style="flat"))
        length = mid.length

        def unroll(loop: np.ndarray, is_outline: bool) -> np.ndarray:
            local = loop @ frame.T
            s = np.array([mid.project(Point(p[:2])) for p in local])
            if closed:
                for k in range(1, len(s)):
                    while s[k] - s[k - 1] > length / 2:
                        s[k] -= length
                    while s[k] - s[k - 1] < -length / 2:
                        s[k] += length
                s -= (s.min() if is_outline else math.floor(s.mean() / length) * length)
            return np.column_stack((s, local[:, 2] - h0))

        board.flat = _polygon([unroll(loop, k == 0) for k, loop in enumerate(f.loops)])
        if board.flat.is_empty or board.flat.area < t * t:
            used.difference_update((i, j))
            continue
        board.notes.append(f"curved wall unrolled flat: {length:.1f} x {h1 - h0:.1f} mm"
                           + (" (closed: the two ends meet)" if closed else ""))
        if abs(d_model - t) > 0.05:
            layers = max(1, round(d_model / t))
            board.notes.append(f"modelled {d_model:.2f} mm thick, cut from one {t:g} mm sheet"
                               + (" (a curved wall is not laminated)" if layers > 1 else ""))
        if opts.living_hinges and material.curves_by == "cut":
            _living_hinge(board, mid, closed, opts)
        elif material.curves_by == "bend":
            board.notes.append(f"no hinge cuts: {material.label} bends as it is")
        elif opts.living_hinges:
            board.notes.append(f"FLAG {material.label} does not bend and a living hinge in it breaks: no hinge "
                               f"cuts were added. Facet the wall, or cut it from a material that bends")
        boards.append(board)
    return boards


def _radius(mid: LineString, s: float, span: float, closed: bool) -> float:
    """Bend radius of the plan curve at arc length s (inf where straight)."""
    length = mid.length
    if length < 2.5 * span:
        span = length / 2.5
    if closed:
        pts = [mid.interpolate((s + k * span) % length) for k in (-1, 0, 1)]
    else:
        s = min(max(s, span), length - span)
        pts = [mid.interpolate(s + k * span) for k in (-1, 0, 1)]
    a, b, c = (np.array((p.x, p.y)) for p in pts)
    ab, bc, ca = np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)
    area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    if area2 < 1e-9 * max(ab * bc, 1e-9) or area2 < 1e-12:
        return math.inf
    return ab * bc * ca / (2 * area2)


def _living_hinge(board: Board, mid: LineString, closed: bool, opts: Options) -> None:
    """Staggered cuts across the bends of an unrolled wall. Each column of cuts takes about
    ``hinge_degrees`` of the bend, so a tighter radius gets closer columns."""
    t = board.material.thickness_mm
    length = mid.length
    x0, y0, x1, y1 = board.flat.bounds
    height = y1 - y0
    step = max(0.5, t / 4)
    span = max(2 * t, length / 200)
    angle = math.radians(opts.hinge_degrees)
    pitch_min, pitch_max = max(1.2, 0.5 * t), 4 * t
    free = 150 * t          # a gentler bend than this flexes without cuts
    bridge = max(2.0, t)
    slit = min(max(12 * t, 15.0), 45.0)
    count = max(1, round((height + bridge) / (slit + bridge)))
    slit = (height - (count + 1) * bridge) / count
    if slit < 3.0:
        if any(_radius(mid, s, span, closed) < free for s in np.arange(0, length, step * 4)):
            board.notes.append("too low for living-hinge cuts")
        return
    columns, tightest, too_tight = [], math.inf, False
    s = pitch_min
    while s < length - pitch_min / 2:
        r = _radius(mid, s, span, closed)
        if r >= free:
            s += step
            continue
        tightest = min(tightest, r)
        if angle * r < pitch_min:
            too_tight = True
        columns.append(s)
        s += min(max(angle * r, pitch_min), pitch_max)
    if not columns:
        return
    inner = board.flat.buffer(-0.75 * bridge)
    cuts = []
    for k, x in enumerate(columns):   # the unrolled x is the arc length along the wall
        if k % 2 == 0:
            spans = [(y0 + bridge + i * (slit + bridge), y0 + bridge + i * (slit + bridge) + slit) for i in range(count)]
            region = inner
        else:
            centres = [y0 + bridge / 2 + i * (slit + bridge) for i in range(count + 1)]
            spans = [(max(y0 - 1.0, c - slit / 2), min(y1 + 1.0, c + slit / 2)) for c in centres]
            region = board.flat
        for a, b in spans:
            for piece in _lines(LineString([(x, a), (x, b)]).intersection(region)):
                if piece.length >= 3.0:
                    cuts.append(piece)
    board.slits = cuts
    board.notes.append(f"living hinge: {len(columns)} columns of cuts, tightest bend radius {tightest:.1f} mm "
                       f"(a rule of thumb of {opts.hinge_degrees:g} degrees per column: try it on an offcut first)")
    if too_tight:
        board.notes.append(f"FLAG bend radius {tightest:.1f} mm is tighter than {t:g} mm sheet hinges well "
                           f"(about {pitch_min / angle:.0f} mm): use thinner sheet or a larger radius")


def find_boards(solid: Solid, material: Material, opts: Options) -> tuple:
    """Boards of one solid, and the notes for the report (flags start with FLAG)."""
    notes = []
    if solid.kind not in ("Brep", "Extrusion"):
        return [], [f"FLAG is a {solid.kind}, not a solid: model it as a closed polysurface or extrusion"]
    if not solid.closed:
        return [], ["FLAG is not a closed solid, so it has no thickness to cut: close it (Cap, Join) "
                    "or give the surface a thickness (OffsetSrf with Solid)"]
    t = material.thickness_mm
    boards = _curved_boards(solid, material, opts)
    too_thick = []
    candidates = _planar_candidates(solid)
    candidates.sort(key=lambda c: (round(c["d"], 2), -abs(c["frame"][2][2]), -c["profile"].area))
    for cand in candidates:
        frame = cand["frame"]
        covered = max(_coverage(cand["region"], frame, cand["w_hi"] - _THIN, cand["w_hi"], boards),
                      _coverage(cand["region"], frame, cand["w_lo"], cand["w_lo"] + _THIN, boards))
        if covered > _COVERED:
            continue   # the edge of boards already found, not a board of its own
        layers = max(1, round(cand["d"] / t))
        if layers > opts.max_layers:
            too_thick.append((cand, layers))
            continue
        duplicate = False
        here = _box3(cand["profile"], frame, cand["w_lo"], cand["w_hi"])
        for other in boards:
            if other.kind != "planar" or abs(float(other.frame[2] @ frame[2])) < _PARALLEL:
                continue
            if _apart(here, _box3(other.profile, other.frame, other.w_lo, other.w_hi)):
                continue
            shape, share = _model_footprint(other, frame, cand["w_lo"], cand["w_hi"])
            if share > 0.25 and shape.intersection(cand["profile"]).area > 0.9 * cand["profile"].area:
                duplicate = True
        if duplicate:
            continue
        board = Board(solid=solid, material=material, frame=frame, w_lo=cand["w_lo"], w_hi=cand["w_hi"],
                      profile=cand["profile"], layers=layers)
        if layers > 1:
            board.notes.append(f"modelled {cand['d']:.2f} mm thick: laminated from {layers} layers of "
                               f"{t:g} mm ({board.thickness:g} mm)")
        elif abs(cand["d"] - t) > 0.05:
            board.notes.append(f"modelled {cand['d']:.2f} mm thick, cut from {t:g} mm sheet "
                               f"({t - cand['d']:+.2f} mm, kept centred)")
        boards.append(board)
    explained = None
    if solid.volume > 0:
        explained = min(1.0, sum(b.profile.area * b.modelled for b in boards) / solid.volume)
    if not boards:
        if too_thick:
            cand, layers = min(too_thick, key=lambda c: c[1])
            notes.append(f"FLAG is a solid block {cand['d']:.1f} mm thick at this scale, {layers} layers of "
                         f"{t:g} mm sheet (max_layers is {opts.max_layers}): raise max_layers to stack it, "
                         "check the scale, or model it as walls and slabs")
        elif solid.unruled or solid.curved:
            notes.append("FLAG has no flat or evenly thick curved walls (double-curved, conical or tapered): "
                         "it cannot be cut from sheet")
        else:
            notes.append("FLAG has no pair of parallel faces to cut a board from")
    elif explained is not None and explained < _EXPLAINED:
        why = "is double-curved, tapered or" if (solid.unruled or solid.curved) else "is"
        notes.append(f"FLAG only {explained:.0%} of this solid became parts: the rest {why} too thick for "
                     f"{opts.max_layers} layers of {t:g} mm sheet")
    return boards, notes


# --- joints -----------------------------------------------------------------------------------

def _bounds3(board: Board) -> tuple:
    x0, y0, x1, y1 = board.profile.bounds
    corners = np.array([(x, y, w) for x in (x0, x1) for y in (y0, y1) for w in (board.w_lo, board.w_hi)])
    world = corners @ board.frame
    return world.min(axis=0), world.max(axis=0)


def _rank(board: Board, index: int) -> tuple:
    return (1 if board.horizontal else 0, round(board.profile.area, 3), -index)


def _extension(grown, win: Board, lose: Board, reach: float):
    """The part of ``grown`` (what the board that runs through occupies, in the plane of the one that
    stops) that extends the stopping board: only as wide, along the joint line, as that board is where
    it meets the joint. Without this a wall meeting a full-height wall grows a thin strip up the whole
    height of the other wall."""
    line = np.cross(lose.frame[2], win.frame[2])
    if np.linalg.norm(line) < 1e-9:
        return grown
    line = line / np.linalg.norm(line)
    a, b = float(line @ lose.frame[0]), float(line @ lose.frame[1])
    near = _clean(lose.profile.intersection(grown.buffer(reach + 0.05, join_style="mitre")))
    if near.is_empty:
        return Polygon()
    xy = np.vstack([np.asarray(p.exterior.coords) for p in _polys(near)])
    s = xy @ np.array((a, b))
    return _strip(grown, a, b, float(s.min()), float(s.max()))


def resolve_joints(boards: list, opts: Options) -> list:
    """Decide every joint between flat boards and set each board's final outline.
    Returns the joints as (board that runs through, board that stops, how it was decided)."""
    flat = [b for b in boards if b.kind == "planar"]
    boxes = [_bounds3(b) for b in flat]
    joints = []
    for i, A in enumerate(flat):
        for j in range(i + 1, len(flat)):
            B = flat[j]
            reach = 0.5 * min(A.material.thickness_mm, B.material.thickness_mm)
            if np.any(boxes[i][0] > boxes[j][1] + reach) or np.any(boxes[j][0] > boxes[i][1] + reach):
                continue
            if abs(float(A.frame[2] @ B.frame[2])) > _PARALLEL:
                shape, share = _model_footprint(A, B.frame, B.w_lo, B.w_hi)
                share = max(share, _model_footprint(B, A.frame, A.w_lo, A.w_hi)[1])
                if share > 0.25 and shape.intersection(B.profile).area > 0.5:
                    win, lose = (A, B) if _rank(A, i) > _rank(B, j) else (B, A)
                    lose.cuts.append(_clean(_map(win.profile, win.frame, 0.0, lose.frame)))
                    joints.append((win, lose, "overlap"))
                continue
            a_in_b, a_through = _model_footprint(A, B.frame, B.w_lo, B.w_hi)
            b_in_a, b_through = _model_footprint(B, A.frame, A.w_lo, A.w_hi)
            a_near = not a_in_b.is_empty and a_in_b.distance(B.profile) <= reach
            b_near = not b_in_a.is_empty and b_in_a.distance(A.profile) <= reach
            if not a_near and not b_near:
                continue
            a_claims, b_claims = a_near and a_through >= _CLAIM, b_near and b_through >= _CLAIM
            if a_claims != b_claims:
                win, lose, how = (A, B, "as modelled") if a_claims else (B, A, "as modelled")
            else:
                win, lose = (A, B) if _rank(A, i) > _rank(B, j) else (B, A)
                how = "both ran through: slabs before walls, then the larger"
            grown = a_in_b if win is A else b_in_a
            lose.grow.extend(_extension(p, win, lose, reach) for p in _polys(grown) if p.distance(lose.profile) <= reach)
            cut, _ = _footprint(win.frame, win.profile, win.a_lo, win.a_hi, lose.frame, lose.a_lo, lose.a_hi)
            if not cut.is_empty:
                lose.cuts.append(cut)
            joints.append((win, lose, how))
    for board in flat:
        shape = board.profile
        grow = [g for g in board.grow if not g.is_empty]
        if grow:
            shape = shape.union(unary_union([g.buffer(_SNAP, join_style="mitre") for g in grow]))
        if board.cuts:
            shape = shape.difference(unary_union([c.buffer(_SNAP, join_style="mitre") for c in board.cuts]))
        t = board.material.thickness_mm
        pieces, slivers = [], 0
        for piece in _polys(_clean(shape)):
            if piece.area < t * t or piece.buffer(-0.25 * t).is_empty:
                slivers += 1
                continue
            pieces.append(piece.simplify(2 * _SNAP))
        board.final = _clean(unary_union(pieces)) if pieces else Polygon()
        change = board.final.area - board.profile.area
        if abs(change) > 0.5:
            board.notes.append(f"outline {'extended' if change > 0 else 'trimmed'} by {abs(change):.1f} mm2 at its joints")
        if slivers:
            board.notes.append(f"{slivers} sliver(s) narrower than {0.5 * t:g} mm left out")
        if board.final.is_empty:
            board.notes.append("FLAG nothing is left of this board after its joints: it lies inside other boards")
    return joints


def add_marks(boards: list, joints: list) -> None:
    """Engraving on each board that runs through: where the boards stopping at it land."""
    pairs = {(id(win), id(lose)): (win, lose) for win, lose, how in joints if how != "overlap"}
    flat = [b for b in boards if b.kind == "planar" and b.final is not None and not b.final.is_empty]
    for board in boards:   # a curved wall lands on the slabs it stands on
        if board.kind == "curved":
            for target in flat:
                if abs(float(target.frame[2] @ board.frame[2])) > _PARALLEL:
                    pairs[(id(target), id(board))] = (target, board)
    for win, lose in pairs.values():
        if win.final is None or win.final.is_empty or lose.real_profile is None or lose.real_profile.is_empty:
            continue
        reach = min(0.5, 0.5 * lose.material.thickness_mm)
        for side, lo, hi in ((1, win.a_hi, win.a_hi + reach), (-1, win.a_lo - reach, win.a_lo)):
            shape, _ = _footprint(lose.frame, lose.real_profile, lose.a_lo, lose.a_hi, win.frame, lo, hi)
            shape = _clean(shape.intersection(win.final))
            if shape.area > 0.25:
                win.marks.setdefault(side, []).append(shape)


# --- parts ------------------------------------------------------------------------------------

@dataclass
class Part:
    label: str
    board: Board
    shape: object               # outline to cut, lower-left of its bounds at the origin
    engrave: list               # LineStrings: where other parts land (the SCORE layer)
    slits: list                 # LineStrings cut through (living hinge)
    quantity: int = 1
    notes: list = field(default_factory=list)
    label_strokes: list = field(default_factory=list)   # the label as placed on its first copy, part mm
    level: int = 1
    letter: str = "S"           # S slab, W wall, R roof or ramp, C curved
    number: int = 1             # within its level and letter (or the job, label_format "number")
    order: int = 0              # assembly order: by level from the bottom, then slabs, walls, roofs, curved
    short: str = ""             # the shortest label that still tells it apart on its sheet

    @property
    def size(self) -> tuple:
        x0, y0, x1, y1 = self.shape.bounds
        return x1 - x0, y1 - y0

    @property
    def element(self) -> str:
        return ELEMENTS[self.letter]


def _lay_flat(shape, extras: list) -> tuple:
    """Turn a part so its bounding box is as small as it gets, lower-left corner at the origin."""
    box = shape.minimum_rotated_rectangle
    x0, y0, x1, y1 = shape.bounds
    if box.geom_type == "Polygon" and box.area < 0.98 * (x1 - x0) * (y1 - y0):
        xy = np.asarray(box.exterior.coords)
        edges = np.diff(xy, axis=0)
        longest = edges[int(np.argmax(np.linalg.norm(edges, axis=1)))]
        angle = -math.degrees(math.atan2(longest[1], longest[0]))
        shape = affinity.rotate(shape, angle, origin=(0, 0))
        extras = [affinity.rotate(e, angle, origin=(0, 0)) for e in extras]
        x0, y0, x1, y1 = shape.bounds
    return (affinity.translate(shape, -x0, -y0), [affinity.translate(e, -x0, -y0) for e in extras])


def _z_range(board: Board) -> tuple:
    """Lowest and highest point of the board as cut, in model z (cut size)."""
    shape = board.real_profile
    if shape is None or shape.is_empty:
        shape = board.profile
    x0, y0, x1, y1 = shape.bounds
    corners = np.array([(x, y, w) for x in (x0, x1) for y in (y0, y1) for w in (board.a_lo, board.a_hi)])
    z = (corners @ board.frame)[:, 2]
    return float(z.min()), float(z.max())


def assign_levels(boards: list) -> list:
    """Storeys from the bottom: each large horizontal board (a floor or roof slab, not a stair tread or a
    shelf) starts a level. Every board gets the level it stands on. Returns the levels' heights."""
    flat = [b for b in boards if b.kind == "planar" and abs(b.frame[2][2]) > 0.98 and b.real_profile is not None
            and not b.real_profile.is_empty]
    if not flat:
        for b in boards:
            b.level = 1
        return []
    largest = max(b.real_profile.area for b in flat)
    thick = max(b.material.thickness_mm for b in boards)
    tol = max(3 * thick, 1.0)
    heights: list = []
    floors = {id(b) for b in flat if b.real_profile.area >= 0.2 * largest}
    for z in sorted(sum(_z_range(b)) / 2 for b in flat if id(b) in floors):
        if not heights or z - heights[-1][-1] > tol:
            heights.append([z])
        else:
            heights[-1].append(z)
    levels = [float(np.mean(h)) for h in heights]
    gaps = np.diff(levels) if len(levels) > 1 else np.array([0.0])
    # a wall stands on the slab it starts at, give or take the slab's own thickness; an eave may hang lower
    slack = max(1.5 * thick, 0.05 * float(np.median(gaps)))
    for b in boards:
        z0, z1 = _z_range(b)
        sloped = b.kind == "planar" and 0.02 < abs(b.frame[2][2]) <= 0.98
        bottom = (z0 + z1) / 2 if id(b) in floors else z0 + (0.1 * (z1 - z0) if sloped else 0.0)
        b.level = 1 + max([k for k, z in enumerate(levels) if z <= bottom + slack], default=0)
    return levels


def _label_text(part: Part, opts: Options, levels: int, sheet: int | None = None, short: bool = False) -> str:
    fmt = opts.label_format
    if fmt == "auto":
        fmt = "level" if levels > 1 else "type"
    if short:
        text = f"{part.number}"
    elif fmt == "level":
        text = f"L{part.level}-{part.letter}{part.number:02d}"
    elif fmt == "type":
        text = f"{part.letter}{part.number}"
    else:
        text = f"{part.number}"
    if not short:
        text = opts.label_prefix + text
        if opts.label_sheet and sheet is not None:
            text += f"/{sheet}"
    return text


def make_parts(boards: list, opts: Options, levels: list | None = None) -> list:
    """Parts to cut, in assembly order (by level from the bottom, then slabs, walls, roofs, curved walls,
    each from low to high and left to right), numbered per level and type: L1-S01, L1-W03, L2-R01."""
    if levels is None:
        levels = assign_levels(boards)
    items = []
    for board in boards:
        if board.kind == "curved":
            if board.flat is not None and not board.flat.is_empty:
                items.append(("C", board, board.flat, [], list(board.slits), False))
            continue
        if board.final is None or board.final.is_empty:
            continue
        up = max((1, -1), key=lambda side: sum(m.area for m in board.marks.get(side, [])))
        marks = board.marks.get(up, []) if opts.engrave_marks else []
        hidden = sum(len(board.marks.get(side, [])) for side in (1, -1) if side != up)
        if hidden and opts.engrave_marks:
            board.notes.append(f"{hidden} mark(s) on its other face are not scored")
        tilt = abs(board.frame[2][2])
        prefix = "S" if tilt > 0.98 else ("W" if tilt < 0.02 else "R")
        for piece in _polys(board.final):
            lines = []
            for mark in marks:
                hit = _clean(mark.intersection(piece))
                if hit.is_empty:
                    continue
                edge = hit.boundary.difference(piece.boundary.buffer(0.05))
                lines.extend(l for l in _lines(edge) if l.length > 0.5)
            items.append((prefix, board, piece, lines, [], up < 0))

    def where(it) -> tuple:
        c = it[1].centre()
        return (it[1].level, "SWRC".index(it[0]), round(float(c[2]), 1), round(float(c[0]), 1),
                round(float(c[1]), 1), it[2].bounds)

    items.sort(key=where)
    counts: dict = {}
    parts = []
    by_level = opts.label_format == "level" or (opts.label_format == "auto" and len(levels) > 1)
    for order, (prefix, board, shape, lines, slits, mirror) in enumerate(items, 1):
        key = (board.level if by_level else 0, prefix) if opts.label_format != "number" else ()
        counts[key] = counts.get(key, 0) + 1
        extras = lines + slits
        if mirror:   # seen from the other face
            shape = affinity.scale(shape, xfact=-1, origin=(0, 0))
            extras = [affinity.scale(e, xfact=-1, origin=(0, 0)) for e in extras]
        if board.material.kerf_mm > 0:
            shape = _clean(shape.buffer(board.material.kerf_mm / 2, join_style="mitre"))
            shape = max(_polys(shape), key=lambda p: p.area)
        if opts.rotation == "free":
            shape, extras = _lay_flat(shape, extras)
        else:   # the grain: the board keeps its direction (a wall's length along the sheet's width)
            x0, y0, _, _ = shape.bounds
            shape = affinity.translate(shape, -x0, -y0)
            extras = [affinity.translate(e, -x0, -y0) for e in extras]
        part = Part(label="", board=board, shape=shape, engrave=extras[:len(lines)], slits=extras[len(lines):],
                    quantity=board.layers if board.kind == "planar" else 1, level=board.level, letter=prefix,
                    number=counts[key], order=order)
        part.label = _label_text(part, opts, len(levels))
        board.label = f"{board.label}, {part.label}" if board.label else part.label
        parts.append(part)
    return parts


# --- labels on the sheets ---------------------------------------------------------------------

_MIN_LABEL_MM = 1.5     # a full label lower than this is not legible after engraving
_MIN_SHORT_MM = 1.2


def _fit_label(shape, busy: list, text: str, low: float):
    """Strokes of ``text`` inside ``shape`` (sheet orientation), clear of ``busy`` lines and of every cut
    by at least 0.6 mm, as large as fits up to 6 mm; None when it does not fit at ``low`` mm."""
    clear = shape.buffer(-0.6, join_style="mitre")
    if busy:
        clear = clear.difference(unary_union([l.buffer(1.0) for l in busy]))
    pieces = _polys(_clean(clear))
    if not pieces:
        return None
    ratio = text_width(text, 6.0) / 6.0
    best = None
    for piece in sorted(pieces, key=lambda p: -p.area)[:3]:
        circle = shapely.maximum_inscribed_circle(piece, tolerance=0.1)
        centre, radius = Point(circle.coords[0]), circle.length
        height = min(6.0, 1.9 * radius / math.hypot(ratio, 1.0))
        if best is None or height > best[0]:
            best = (height, centre, piece)
        # a long thin part: the text along its length fits better than in the inscribed circle
        x0, y0, x1, y1 = piece.bounds
        tall = min(6.0, (y1 - y0) * 0.8, (x1 - x0) * 0.9 / max(ratio, 1e-6))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        w = text_width(text, tall)
        if tall > best[0] and piece.contains(shapely.box(cx - w / 2, cy - tall / 2, cx + w / 2, cy + tall / 2)):
            best = (tall, Point(cx, cy), piece)
    height, centre, piece = best
    if height < low:
        return None
    width = text_width(text, height)
    strokes = text_strokes(text, centre.x - width / 2, centre.y - height / 2, height)
    if not piece.buffer(1e-6).contains(shapely.box(centre.x - width / 2, centre.y - height / 2,
                                                   centre.x + width / 2, centre.y + height / 2)):
        return None
    return strokes


def _fit_upright(part, angle: int, text: str, low: float):
    """The label as large as it fits on the part as placed at ``angle``: reading left to right on the
    sheet, or bottom to top when the part stands on end and that fits larger. Strokes in the placed
    part's frame (before its move on the sheet)."""
    best = None
    for turn in (0, 90):
        local = rotate_geom(part.shape, angle - turn)
        busy = [rotate_geom(l, angle - turn) for l in part.engrave + part.slits]
        strokes = _fit_label(local, busy, text, low)
        if strokes is None:
            continue
        height = max(float(np.ptp(np.vstack(strokes)[:, 1])), 1e-9)
        if best is None or height > best[0] * 1.15:
            best = (height, [rotate_xy(s, turn) for s in strokes])
    return best[1] if best else None


def _off_part_label(p: Placement, text: str, free) -> list | None:
    """The label engraved on the offcut beside a part too small to carry it, with a leader line that
    stops 0.6 mm short of the part. Strokes in sheet mm, or None when there is no room nearby."""
    if free is None or free.is_empty:
        return None
    height = 2.0
    width = text_width(text, height)
    outline = p.shape
    x0, y0, x1, y1 = outline.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for reach in (1.0, 4.0, 10.0):
        spots = [(x1 + reach, cy - height / 2), (x0 - reach - width, cy - height / 2), (cx - width / 2, y1 + reach),
                 (cx - width / 2, y0 - reach - height)]
        for sx, sy in spots:
            box = shapely.box(sx - 0.5, sy - 0.5, sx + width + 0.5, sy + height + 0.5)
            if not free.contains(box):
                continue
            strokes = text_strokes(text, sx, sy, height)
            tx, ty = sx + width / 2, sy + height / 2
            near = outline.exterior.interpolate(outline.exterior.project(Point(tx, ty)))
            d = math.hypot(near.x - tx, near.y - ty)
            if d > 1.4:
                start = shapely.box(sx, sy, sx + width, sy + height).exterior
                a = start.interpolate(start.project(near))
                ux, uy = (near.x - a.x) / max(d, 1e-9), (near.y - a.y) / max(d, 1e-9)
                end = (near.x - 0.6 * ux, near.y - 0.6 * uy)
                lead = LineString([(a.x, a.y), end])
                if lead.length > 0.3 and outline.distance(lead) >= 0.5:
                    strokes.append(np.asarray(lead.coords))
            return strokes
    return None


def label_parts(sheets: list, opts: Options, levels: int) -> None:
    """Every placed part gets its label, upright on the sheet: the full label in the largest clear space
    of the part, else its number alone, else on the offcut beside it with a leader; else none (it is on
    the sheet map of the cut list)."""
    if opts.labels == "off":
        return
    for sheet in sheets:
        cache: dict = {}
        margin = opts.margin_mm
        usable = shapely.box(margin * 0.5, margin * 0.5, sheet.size[0] - margin * 0.5, sheet.size[1] - margin * 0.5)
        taken = unary_union([p.shape.buffer(1.0, join_style="mitre") for p in sheet.placed])
        free = _clean(usable.difference(taken))
        for p in sheet.placed:
            part = p.part
            text = _label_text(part, opts, levels, sheet.index)
            key = (id(part), p.angle, text)
            if key not in cache:
                strokes, said = _fit_upright(part, p.angle, text, _MIN_LABEL_MM), text
                if strokes is None:
                    said = _label_text(part, opts, levels, sheet.index, short=True)
                    strokes = _fit_upright(part, p.angle, said, _MIN_SHORT_MM) if said != text else None
                cache[key] = (strokes, said)
            strokes, said = cache[key]
            if strokes is not None:
                p.label_strokes = [s + (p.dx, p.dy) for s in strokes]
                p.label_text = said
                if said != text and f"labelled {said} only (too small for {text})" not in part.notes:
                    part.notes.append(f"labelled {said} only (too small for {text})")
            else:
                lead = _off_part_label(p, text, free)
                if lead is not None:
                    p.leader = lead
                    p.label_text = text
                    used = unary_union([LineString(s).buffer(0.8) for s in lead if len(s) > 1])
                    free = _clean(free.difference(used))
                    if "label engraved beside it on the offcut, with a leader" not in part.notes:
                        part.notes.append("label engraved beside it on the offcut, with a leader")
                elif "too small for a label: find it on the sheet map of the cut list" not in part.notes:
                    part.notes.append("too small for a label: find it on the sheet map of the cut list")
            if p.copy == 1 and not part.label_strokes and p.label_strokes:
                back = {0: 0, 90: 270, 180: 180, 270: 90}[p.angle % 360]
                part.label_strokes = [rotate_xy(s - (p.dx, p.dy), back) for s in p.label_strokes]


# --- nesting ----------------------------------------------------------------------------------

def nest(parts: list, opts: Options) -> list:
    """Sheets per material, each part (and each layer of a laminated one) placed on one (laser_nest)."""
    sheets, _ = _nest(parts, opts.margin_mm, opts.spacing_mm, grain=opts.rotation == "grain")
    return sheets


def sheet_curves(sheet: Sheet, opts: Options) -> list:
    """Everything on one sheet as (kind, part label, closed, points[n, 2]) in sheet millimetres,
    in cutting order: scoring, labels, inner cuts, then outlines."""
    rows = {"SCORE": [], "LABEL": [], "INNER": [], "OUTER": []}
    label_kind = "SCORE" if opts.labels == "score" else "LABEL"
    for p in sheet.placed:
        part = p.part
        for line in part.engrave:
            rows["SCORE"].append(("SCORE", part.label, False, p.place(line.coords)))
        for stroke in p.label_strokes + p.leader:
            rows[label_kind].append((label_kind, part.label, False, np.asarray(stroke, dtype=float)))
        for line in part.slits:
            rows["INNER"].append(("CUT", part.label, False, p.place(line.coords)))
        for hole in part.shape.interiors:
            rows["INNER"].append(("CUT", part.label, True, p.place(hole.coords)[:-1]))
        rows["OUTER"].append(("CUT", part.label, True, p.place(part.shape.exterior.coords)[:-1]))
    out = rows["SCORE"] + rows["LABEL"] + rows["INNER"] + rows["OUTER"]
    w, h = sheet.size
    out.append(("SHEET", "", True, np.array(((0, 0), (w, 0), (w, h), (0, h)), dtype=float)))
    title = sheet_title(sheet)
    size = min(5.0, max(2.0, 0.9 * w / max(1.0, text_width(title, 1.0))))
    for stroke in text_strokes(title, 0.0, h + 2.0, size):
        out.append(("SHEET", "", False, stroke))
    return out


def sheet_title(sheet: Sheet) -> str:
    name = re.sub(r"[^A-Z0-9 ./-]", "-", sheet.material.name.upper())
    return f"{name} - SHEET {sheet.index}" + (" - OVERSIZE" if sheet.oversize else "")


def sheet_file_stem(sheet: Sheet) -> str:
    return f"{re.sub(r'[^A-Za-z0-9._-]+', '-', sheet.material.name)}_sheet{sheet.index:02d}"


def tint(index: int) -> tuple:
    return TINTS[(index - 1) % len(TINTS)]


# --- the job ----------------------------------------------------------------------------------

def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(rgb)


@dataclass
class Job:
    opts: Options
    solids: list
    boards: list
    joints: list
    parts: list
    sheets: list
    solid_notes: dict   # solid index -> notes
    levels: list = field(default_factory=list)     # height of each level (cut size, mm), from the bottom
    nesting: list = field(default_factory=list)    # what the nesting tried and kept, per material

    def used_materials(self) -> list:
        named = {b.material.name for b in self.boards} | {s.material.name for s in self.sheets}
        return [m for m in self.opts.all_materials if m.name in named]

    def colour(self, part: Part) -> tuple:
        """The pale tint of a part: by level, or by material (opts.colour_by)."""
        if self.opts.colour_by == "material":
            names = [m.name for m in self.used_materials()]
            return tint(1 + names.index(part.board.material.name)) if part.board.material.name in names else tint(1)
        return tint(part.level)

    def legend(self) -> list:
        """What the tints mean: [{"key", "name", "colour", "parts"}]."""
        rows = []
        if self.opts.colour_by == "material":
            for k, m in enumerate(self.used_materials(), 1):
                rows.append({"key": m.name, "name": f"{m.name}", "colour": _hex(tint(k)),
                             "parts": sum(1 for p in self.parts if p.board.material.name == m.name)})
            return rows
        for level in sorted({p.level for p in self.parts}):
            z = self.levels[level - 1] if 0 < level <= len(self.levels) else None
            # the height in the model, not at cut size (a slab at -100 mm is -2 mm at 1:50); one storey needs none
            height = f" (at {z * self.opts.scale / 1000:+.2f} m)" if z is not None and len(self.levels) > 1 else ""
            rows.append({"key": f"L{level}", "name": f"Level {level}" + height,
                         "colour": _hex(tint(level)), "parts": sum(1 for p in self.parts if p.level == level)})
        return rows

    def settings(self, mat: Material) -> dict | None:
        return laser_settings.suggest(mat.kind, mat.thickness_mm, self.opts.laser_power_w)

    def sheets_of(self, part: Part) -> list:
        return sorted({(s.material.name, s.index) for s in self.sheets for p in s.placed if p.part is part},
                      key=lambda k: k[1])

    def flags(self) -> list:
        out = []
        for mat in self.used_materials():
            for note in mat.notes():
                if note.startswith("FLAG "):
                    out.append({"object_id": None, "object": mat.name, "part": None, "fix": note[5:]})
        for solid in self.solids:
            for note in self.solid_notes.get(solid.index, []):
                if note.startswith("FLAG "):
                    out.append({"object_id": solid.id, "object": solid.title, "part": None, "fix": note[5:]})
        seen = set()
        for board in self.boards:
            for note in board.notes:
                if note.startswith("FLAG ") and (id(board), note) not in seen:
                    seen.add((id(board), note))
                    out.append({"object_id": board.solid.id, "object": board.solid.title,
                                "part": board.label or None, "fix": note[5:]})
        for part in self.parts:
            for note in part.notes:
                if note.startswith("FLAG "):
                    out.append({"object_id": part.board.solid.id, "object": part.board.solid.title,
                                "part": part.label, "fix": note[5:]})
        return out

    def totals(self) -> dict:
        sheet_area = sum(s.size[0] * s.size[1] for s in self.sheets)
        parts_area = sum(s.parts_area for s in self.sheets)
        return {"sheets": len(self.sheets), "sheet_area_m2": round(sheet_area / 1e6, 4),
                "parts_area_m2": round(parts_area / 1e6, 4), "waste_m2": round((sheet_area - parts_area) / 1e6, 4),
                "utilisation": round(parts_area / sheet_area, 3) if sheet_area else 0.0}

    def decisions(self) -> list:
        """One line per decision taken, in reading order."""
        out = []
        power = laser_settings.CLASS_NAMES[laser_settings.laser_class(self.opts.laser_power_w)]
        for mat in self.used_materials():
            out.append(f"{mat.name}: {mat.label}, {mat.thickness_mm:g} mm, sheets {mat.sheet_mm[0]:g} x "
                       f"{mat.sheet_mm[1]:g} mm" + (f", kerf {mat.kerf_mm:g} mm" if mat.kerf_mm else ""))
            for note in mat.notes():
                out.append("  " + note.removeprefix("FLAG "))
            setting = self.settings(mat)
            if setting:
                out.append(f"  start the test grid at ({power}): cut {laser_settings.describe(setting, 'cut')}, "
                           f"score {laser_settings.describe(setting, 'score')}, "
                           f"labels {laser_settings.describe(setting, 'engrave')}")
        if len(self.levels) > 1:
            out.append(f"{len(self.levels)} levels from the bottom, at "
                       + ", ".join(f"{z:.0f}" for z in self.levels) + " mm (cut size): parts are numbered per level")
        for solid in self.solids:
            mine = [b for b in self.boards if b.solid is solid]
            labels = ", ".join(b.label for b in mine if b.label)
            mat = mine[0].material.name if mine else material_for(self.opts, solid.id, solid.layer).name
            head = f"{solid.title}: " + (f"{labels} in {mat}" if labels else "no parts")
            out.append(head)
            for note in self.solid_notes.get(solid.index, []):
                out.append("  " + note.removeprefix("FLAG "))
            for board in mine:
                for note in board.notes:
                    out.append(f"  {board.label or 'board'}: " + note.removeprefix("FLAG "))
        for win, lose, how in self.joints:
            if win.label and lose.label:
                verb = "overlaps and is cut out of" if how == "overlap" else "stops at"
                out.append(f"joint: {lose.label} {verb} {win.label} ({how})")
        for row in self.nesting:
            extra = []
            if row["pairs"]:
                extra.append(f"{row['pairs']} pair(s) of parts turned into each other")
            if row["in_openings"]:
                extra.append(f"{row['in_openings']} part(s) packed inside openings")
            out.append(f"nesting {row['material']}: kept {row['kept']} of {row['tried']} packings"
                       + (" (" + ", ".join(extra) + ")" if extra else "")
                       + (", rotation locked to the grain" if self.opts.rotation == "grain" else ""))
        for part in self.parts:
            for note in part.notes:
                out.append(f"  {part.label}: " + note.removeprefix("FLAG "))
        return out

    def summary(self) -> dict:
        parts = []
        for part in self.parts:
            board = part.board
            parts.append({
                "label": part.label, "order": part.order, "level": part.level, "element": part.element,
                "object_id": board.solid.id, "object": board.solid.title,
                "material": board.material.name, "kind": board.kind,
                "size_mm": [round(v, 2) for v in part.size], "quantity": part.quantity,
                "sheets": [k for _, k in self.sheets_of(part)],
                "sheet_thickness_mm": board.material.thickness_mm,
                "modelled_thickness_mm": round(board.modelled, 3) if board.kind == "planar" else None,
                "area_mm2": round(part.shape.area, 1),
                "openings": len(part.shape.interiors), "engraved_marks": len(part.engrave),
                "hinge_cuts": len(part.slits)})
        sheets = [{"material": s.material.name, "sheet": s.index, "size_mm": [round(v, 1) for v in s.size],
                   "oversize": s.oversize, "used": round(s.used_share, 3), "parts_area_mm2": round(s.parts_area, 1),
                   "parts": s.labels} for s in self.sheets]
        materials = []
        for m in self.used_materials():
            own = [s for s in self.sheets if s.material.name == m.name]
            area = sum(s.size[0] * s.size[1] for s in own)
            used = sum(s.parts_area for s in own)
            materials.append({"name": m.name, "type": m.kind, "thickness_mm": m.thickness_mm,
                              "sheet_mm": [round(v, 1) for v in m.sheet_mm], "kerf_mm": m.kerf_mm,
                              "typical_kerf_mm": m.typical_kerf_mm, "sheets": len(own),
                              "parts": sum(p.quantity for p in self.parts if p.board.material.name == m.name),
                              "utilisation": round(used / area, 3) if area else 0.0,
                              "settings": self.settings(m)})
        return {"materials": materials, "parts": parts, "sheets": sheets, "joints": len(self.joints),
                "totals": self.totals(), "legend": self.legend(), "colour_by": self.opts.colour_by,
                "levels_mm": [round(z, 2) for z in self.levels], "nesting": self.nesting,
                "laser": {"power_w": self.opts.laser_power_w,
                          "class": laser_settings.CLASS_NAMES[laser_settings.laser_class(self.opts.laser_power_w)],
                          "caveat": laser_settings.CAVEAT, "safety": laser_settings.SAFETY},
                "labels": self.opts.labels,
                "layers": {k: {"colour": _hex(COLOURS[k]), "process": PROCESS[k]} for k in KINDS},
                "flags": self.flags(), "decisions": self.decisions(), "scale_hint": self.scale_hint()}

    def scale_hint(self) -> str | None:
        """When most solids are far too thick, the model is probably at full size."""
        thick = [n for notes in self.solid_notes.values() for n in notes if "solid block" in n or "became parts" in n]
        if len(thick) * 2 < max(1, len(self.solids)) or self.opts.scale != 1.0:
            return None
        return ("Most solids are far thicker than the sheet. If the model is drawn at full size, pass the "
                "model scale (scale=100 for a 1:100 model).")

    def sheet_maps(self, max_points: int = 40000) -> list:
        """Each sheet for a thumbnail: its size and every part's outline (simplified, SVG path data with y
        up), label and tint. Coarser when there are many points."""
        total = sum(len(p.part.shape.exterior.coords) + sum(len(h.coords) for h in p.part.shape.interiors)
                    for s in self.sheets for p in s.placed)
        tolerance = 0.3 if total < max_points else 0.3 * total / max_points
        out = []
        for s in self.sheets:
            rows = []
            for p in s.placed:
                shape = p.shape.simplify(tolerance)
                rings = [shape.exterior] + list(shape.interiors) if shape.geom_type == "Polygon" else []
                d = " ".join("M" + " ".join(f"{x:.1f},{y:.1f}" for x, y in list(r.coords)[:-1]) + "Z" for r in rings)
                c = p.shape.representative_point()
                rows.append({"label": p.part.label, "level": p.part.level, "colour": _hex(self.colour(p.part)),
                             "d": d, "at": [round(c.x, 1), round(c.y, 1)]})
            out.append({"material": s.material.name, "sheet": s.index, "size_mm": [round(v, 1) for v in s.size],
                        "used": round(s.used_share, 3), "parts": rows})
        return out


def prepare(data: dict, opts: Options | None = None) -> Job:
    """The whole preparation of an export (see module docstring). No Rhino needed."""
    opts = opts or Options()
    solids = parse_extract(data, opts.scale)
    if len(solids) > MAX_OBJECTS:
        raise ValueError(f"{len(solids)} objects is more than the {MAX_OBJECTS} this handles in one run.")
    boards, notes = [], {}
    for solid in solids:
        found, solid_notes = find_boards(solid, material_for(opts, solid.id, solid.layer), opts)
        boards.extend(found)
        if solid_notes:
            notes[solid.index] = solid_notes
    joints = resolve_joints(boards, opts)
    add_marks(boards, joints)
    levels = assign_levels(boards)
    parts = make_parts(boards, opts, levels)
    sheets, report = _nest(parts, opts.margin_mm, opts.spacing_mm, grain=opts.rotation == "grain")
    label_parts(sheets, opts, len(levels))
    return Job(opts=opts, solids=solids, boards=boards, joints=joints, parts=parts, sheets=sheets,
               solid_notes=notes, levels=levels, nesting=report)


# --- files ------------------------------------------------------------------------------------

def write_dxf(sheet: Sheet, opts: Options, path: Path) -> None:
    """One sheet as DXF in millimetres: layers CUT (red), SCORE (blue), LABEL (black), SHEET (grey)."""
    import ezdxf
    from ezdxf import units

    doc = ezdxf.new("R2010")
    doc.units = units.MM
    for kind in KINDS:
        layer = doc.layers.add(kind, color=DXF_COLOURS[kind])
        layer.rgb = COLOURS[kind]
    space = doc.modelspace()
    for kind, _label, closed, pts in sheet_curves(sheet, opts):
        # the true colour on every curve too: LightBurn makes its layers from the curves' colours
        space.add_lwpolyline([(float(x), float(y)) for x, y in pts], close=closed,
                             dxfattribs={"layer": kind, "color": DXF_COLOURS[kind],
                                         "true_color": ezdxf.rgb2int(COLOURS[kind])})
    doc.saveas(str(path))


def write_svg(sheet: Sheet, opts: Options, path: Path) -> None:
    """One sheet as SVG in millimetres, hairline strokes in the layer colours, one group per kind."""
    w, h = sheet.size
    top = h + 10.0
    groups = {kind: [] for kind in KINDS}
    for kind, _label, closed, pts in sheet_curves(sheet, opts):
        d = "M" + " L".join(f"{x:.3f},{top - y:.3f}" for x, y in pts) + (" Z" if closed else "")
        groups[kind].append(f'<path d="{d}"/>')
    body = []
    for kind in KINDS:
        r, g, b = COLOURS[kind]
        body.append(f'<g id="{kind}" fill="none" stroke="rgb({r},{g},{b})" stroke-width="0.05">'
                    + "".join(groups[kind]) + "</g>")
    Path(path).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.3f}mm" height="{top:.3f}mm" '
        f'viewBox="0 0 {w:.3f} {top:.3f}">' + "".join(body) + "</svg>\n", encoding="utf-8")


def write_files(job: Job, folder: Path) -> list:
    """DXF and SVG of every sheet in ``folder``; returns the paths written. The cut list and the sheet
    labels are ``write_docs``."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for sheet in job.sheets:
        stem = sheet_file_stem(sheet)
        write_dxf(sheet, job.opts, folder / f"{stem}.dxf")
        write_svg(sheet, job.opts, folder / f"{stem}.svg")
        out.extend((str(folder / f"{stem}.dxf"), str(folder / f"{stem}.svg")))
    return out


def write_docs(job: Job, folder: Path) -> dict:
    """The cut list (cut_list.html to print, cut_list.csv) and a label and a map per sheet (laser_docs)."""
    from almond_mcp.manufacture import laser_docs
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return laser_docs.write_docs(job, folder, {id(s): sheet_file_stem(s) for s in job.sheets})


# --- Rhino scripts ----------------------------------------------------------------------------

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

// Almond laser cut, step 1 (almond_mcp/manufacture/laser_cut.py): writes the chosen solids as faces in model
// millimetres. Planar faces: outward normal and boundary loops. Curved faces: surface normals on a
// grid, a line of points along each surface direction, and the loops. Changes nothing in the document.
public class Script
{
    static System.Globalization.CultureInfo inv = System.Globalization.CultureInfo.InvariantCulture;

    static string Esc(string s)
    {
        return (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\n", " ").Replace("\r", " ").Replace("\t", " ");
    }

    static string Num(double v) { return v.ToString("0.####", inv); }

    static void Points(StringBuilder sb, IEnumerable<Point3d> pts, double k)
    {
        bool first = true;
        foreach (var p in pts)
        {
            if (!first) sb.Append(",");
            first = false;
            sb.Append(Num(p.X * k) + "," + Num(p.Y * k) + "," + Num(p.Z * k));
        }
    }

    // Does the face normal Rhino reports point into the solid? Asked of the solid itself, at a point
    // inside the face's trims, so it does not depend on how a Rhino version treats reversed faces.
    static bool PointsInward(Brep brep, BrepFace face, double tol, bool fallback)
    {
        var du = face.Domain(0); var dv = face.Domain(1);
        for (int step = 0; step < 25; step++)
        {
            int i = (12 + step) % 25;
            double u = du.ParameterAt(((i % 5) + 0.5) / 5.0), v = dv.ParameterAt(((i / 5) + 0.5) / 5.0);
            if (face.IsPointOnFace(u, v) != PointFaceRelation.Interior) continue;
            var n = face.NormalAt(u, v);
            if (!n.Unitize()) continue;
            return brep.IsPointInside(face.PointAt(u, v) + n * (20 * tol), tol, true);
        }
        return fallback;
    }

    public static List<Guid> Run(RhinoDoc doc)
    {
        string[] ids = new string[] { @@IDS@@ };
        double k = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Millimeters);
        double tol = @@TOLERANCE_MM@@ / k;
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
        objs = objs.Where(o => string.IsNullOrEmpty(o.Attributes.GetUserString("almond:laser"))).ToList();
        if (objs.Count == 0)
            throw new Exception("Nothing to prepare: select the solids to cut in Rhino, or pass their guids.");
        if (objs.Count > @@MAX@@) throw new Exception(objs.Count + " objects is more than the @@MAX@@ this handles in one run.");
        var bb = BoundingBox.Empty;
        var sb = new StringBuilder();
        sb.Append("{\"unit_mm\":" + Num(k) + ",\"document_units\":\"" + doc.ModelUnitSystem + "\",\"objects\":[");
        bool firstObj = true;
        foreach (var o in objs)
        {
            var geom = o.Geometry;
            bb.Union(geom.GetBoundingBox(true));
            Brep brep = null;
            var ex = geom as Extrusion;
            if (ex != null) brep = ex.ToBrep(true);
            else if (geom is Brep) brep = ((Brep)geom).DuplicateBrep();
            string kind = brep != null ? (ex != null ? "Extrusion" : "Brep") : geom.ObjectType.ToString();
            bool closed = false; double volume = 0;
            if (!firstObj) sb.Append(",");
            firstObj = false;
            int layerIndex = o.Attributes.LayerIndex;
            string layer = layerIndex >= 0 && layerIndex < doc.Layers.Count ? doc.Layers[layerIndex].FullPath : "";
            sb.Append("{\"id\":\"" + o.Id + "\",\"name\":\"" + Esc(o.Attributes.Name) + "\",\"layer\":\"" + Esc(layer)
                      + "\",\"kind\":\"" + kind + "\",\"faces\":[");
            if (brep != null)
            {
                brep.Faces.SplitKinkyFaces(RhinoMath.DefaultAngleTolerance, true);
                brep.Faces.ShrinkFaces();
                closed = brep.IsSolid;
                bool flip = closed && brep.SolidOrientation == BrepSolidOrientation.Inward;
                if (closed)
                {
                    var mp = VolumeMassProperties.Compute(brep);
                    if (mp != null) volume = Math.Abs(mp.Volume) * k * k * k;
                }
                bool firstFace = true;
                foreach (var face in brep.Faces)
                {
                    bool rev = closed ? PointsInward(brep, face, doc.ModelAbsoluteTolerance, flip) : false;
                    var du = face.Domain(0); var dv = face.Domain(1);
                    Plane plane;
                    bool planar = face.TryGetPlane(out plane, doc.ModelAbsoluteTolerance);
                    var loops = new List<Point3d[]>();
                    foreach (var loop in face.Loops.OrderBy(l => l.LoopType == BrepLoopType.Outer ? 0 : 1))
                    {
                        var c = loop.To3dCurve();
                        if (c == null) continue;
                        var pl = c.ToPolyline(tol, 0.05, 0, 0);
                        if (pl == null || pl.PointCount < 3) continue;
                        loops.Add(Enumerable.Range(0, pl.PointCount).Select(i => pl.Point(i)).ToArray());
                    }
                    if (loops.Count == 0) continue;
                    if (!firstFace) sb.Append(",");
                    firstFace = false;
                    sb.Append("{\"planar\":" + (planar ? "true" : "false"));
                    if (planar)
                    {
                        var n = face.NormalAt(du.Mid, dv.Mid);
                        if (rev) n = -n;
                        sb.Append(",\"n\":[" + Num(n.X) + "," + Num(n.Y) + "," + Num(n.Z) + "]");
                    }
                    else
                    {
                        sb.Append(",\"normals\":[");
                        for (int i = 0; i < 7; i++)
                            for (int j = 0; j < 7; j++)
                            {
                                var n = face.NormalAt(du.ParameterAt((i + 0.5) / 7.0), dv.ParameterAt((j + 0.5) / 7.0));
                                if (rev) n = -n;
                                sb.Append((i + j > 0 ? "," : "") + n.X.ToString("0.#######", inv) + "," + n.Y.ToString("0.#######", inv) + "," + n.Z.ToString("0.#######", inv));
                            }
                        sb.Append("],\"iso_u\":[");
                        Points(sb, Enumerable.Range(0, 241).Select(i => face.PointAt(du.ParameterAt(i / 240.0), dv.Mid)), k);
                        sb.Append("],\"iso_v\":[");
                        Points(sb, Enumerable.Range(0, 241).Select(i => face.PointAt(du.Mid, dv.ParameterAt(i / 240.0))), k);
                        sb.Append("]");
                    }
                    sb.Append(",\"loops\":[");
                    for (int i = 0; i < loops.Count; i++)
                    {
                        sb.Append(i > 0 ? ",[" : "[");
                        Points(sb, loops[i], k);
                        sb.Append("]");
                    }
                    sb.Append("]}");
                }
            }
            sb.Append("],\"closed\":" + (closed ? "true" : "false") + ",\"volume_mm3\":" + volume.ToString("0.###", inv) + "}");
        }
        sb.Append("],\"bbox_mm\":[" + string.Join(",", new[] { bb.Min.X, bb.Min.Y, bb.Min.Z, bb.Max.X, bb.Max.Y, bb.Max.Z }
            .Select(v => Num(v * k))) + "]}");
        System.IO.File.WriteAllText(@"@@OUT@@", sb.ToString());
        return new List<Guid>();
    }
}
"""


def extract_script(out_path: str, guids: list | tuple = (), scale: float = 1.0) -> str:
    """C# that writes the chosen solids (``guids``, else the selection) to ``out_path``."""
    ids = [str(g).strip() for g in guids if str(g).strip()]
    if any(not re.fullmatch(r"[0-9a-fA-F-]{36}", g) for g in ids):
        raise ValueError("guids must be Rhino object GUIDs.")
    script = _EXTRACT
    for key, value in {"@@IDS@@": ", ".join(f'"{g}"' for g in ids),
                       "@@TOLERANCE_MM@@": repr(float(POLYLINE_TOLERANCE_MM * scale)),
                       "@@MAX@@": str(MAX_OBJECTS), "@@OUT@@": _cs(out_path)}.items():
        script = script.replace(key, value)
    return script


def _row_points(points) -> str:
    return ";".join(f"{x:.3f},{y:.3f}" for x, y in np.asarray(points, dtype=float)[:, :2])


def write_bake_file(path: Path, job: Job, bbox_mm: list, assembly: bool = True) -> dict:
    """Tab-separated input for bake_script, in model millimetres, all in front of the model (-y; the 3D print
    preview goes to its right). B rows: the cut boards as solids at model size, the model moved forward, with
    L rows (legend dots) and a T row (title) under them. C rows: the sheet curves under those, drawn at model
    size too (cut size times the scale), so each part on a sheet is as large as its board in the assembly; the
    DXF/SVG files stay at cut size. bake_script then moves it all further forward if something is in the way.
    Returns where it goes."""
    x0, y0, z0, x1, y1, _z1 = (float(v) for v in bbox_mm)
    dx, dy = max(x1 - x0, 0.0), max(y1 - y0, 0.0)
    span = max(dx, dy, 1.0)
    gap = max(50.0, 0.15 * span)
    scale = job.opts.scale
    shown = scale                                      # sheets at model size
    text = max(5.0, 0.08 * span)                       # title and legend height, model mm (text hangs from its point)
    rows = []
    foot = [x0, math.inf, x1, -math.inf]               # x0, y0, x1, y1 of everything added

    def reach(x_lo, y_lo, x_hi, y_hi):
        foot[0], foot[1] = min(foot[0], x_lo), min(foot[1], y_lo)
        foot[2], foot[3] = max(foot[2], x_hi), max(foot[3], y_hi)

    def title(kind, words, top, height):
        first = job.used_materials()[0].name if job.used_materials() else "board"
        rows.append("T\t" + "\t".join((first, kind, words, f"{x0:.4f},{top:.4f},{z0:.4f}", f"{height:.4f}")))
        reach(x0, top - 1.3 * height, x0 + 0.62 * height * len(words), top)

    cursor = y0 - gap
    shift = np.array((0.0, -(dy + gap), 0.0))
    solids = 0
    if assembly:
        colours = {}
        for part in job.parts:
            colours.setdefault(id(part.board), job.colour(part))
        for board in job.boards:
            shape = board.real_profile
            if shape is None or shape.is_empty:
                continue
            colour = ",".join(str(v) for v in colours.get(id(board), COLOURS["ASSEMBLY"]))
            frame = board.frame
            origin = frame[2] * board.a_lo * scale + shift
            for piece in _polys(shape):
                loops = [np.asarray(piece.exterior.coords)[:-1]] + [np.asarray(h.coords)[:-1] for h in piece.interiors]
                rows.append("B\t" + "\t".join((
                    board.material.name, board.label or "", board.solid.id,
                    ",".join(f"{v:.4f}" for v in origin), ",".join(f"{v:.6f}" for v in frame[0]),
                    ",".join(f"{v:.6f}" for v in frame[1]), ",".join(f"{v:.6f}" for v in frame[2]),
                    f"{(board.a_hi - board.a_lo) * scale:.4f}",
                    "|".join(_row_points(loop * scale) for loop in loops), colour)))
                solids += 1
        reach(x0, y0 + shift[1], x1, y1 + shift[1])
        cursor = y0 + shift[1] - 0.8 * text
        title("ASSEMBLY", "Laser cut: the boards as assembled, at model size", cursor, text)
        cursor -= 2.0 * text
        # what the tints mean: a square of each tint and its name, under the title
        first = job.used_materials()[0].name if job.used_materials() else "board"
        small = 0.8 * text
        for row in job.legend():
            rgb = ",".join(str(int(row["colour"][i:i + 2], 16)) for i in (1, 3, 5))
            parts = f"{row['parts']} part" + ("" if row["parts"] == 1 else "s")
            words = f"{row['name']}: {parts}"
            rows.append("L\t" + "\t".join((first, words, f"{x0:.4f},{cursor:.4f},{z0:.4f}", rgb, f"{small:.4f}")))
            reach(x0, cursor - small, x0 + 1.5 * small + 0.62 * small * len(words), cursor)
            cursor -= 1.6 * small
        cursor -= gap
    sheets_origin = None
    if job.sheets:
        words = ("Laser sheets, at model size (x" + f"{shown:g}" + "): cut from the DXF/SVG files, which are at cut size"
                 if shown != 1 else "Laser sheets, at cut size")
        # as large on the sheets as the assembly's title is on the assembly
        big = max(text, 0.02 * max(sh.size[0] for sh in job.sheets) * shown)
        title("SHEET", words, cursor, big)
        cursor -= 1.6 * big + 10.0 * shown         # and room for the sheet titles, a few mm over each sheet at cut size
        per_row = 4
        for start in range(0, len(job.sheets), per_row):
            row_sheets = job.sheets[start:start + per_row]
            tallest = max(s.size[1] for s in row_sheets) * shown
            x = x0
            for sheet in row_sheets:
                origin = np.array((x, cursor - tallest))
                sheets_origin = sheets_origin or [round(x, 2), round(cursor - tallest, 2), round(z0, 2)]
                for kind, label, closed, pts in sheet_curves(sheet, job.opts):
                    group = f"{sheet_file_stem(sheet)}:{label}" if label else f"{sheet_file_stem(sheet)}:sheet"
                    rows.append(f"C\t{sheet.material.name}\t{kind}\t{group}\t{label}\t{1 if closed else 0}\t"
                                + _row_points(pts * shown + origin))
                # the sheet title is drawn above the sheet, a few millimetres at cut size
                reach(x, cursor - tallest, x + sheet.size[0] * shown, cursor + 8.0 * shown)
                x += (sheet.size[0] + max(20.0, 0.05 * sheet.size[0])) * shown
            cursor -= tallest + max(20.0, 0.05 * tallest / shown) * shown + 10.0 * shown
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")
    if not math.isfinite(foot[1]):
        foot = [x0, y0, x1, y0]
    return {"sheets_origin_mm": sheets_origin,
            "assembly_offset_mm": [round(v, 2) for v in shift] if assembly else None,
            "assembly_solids": solids, "z_mm": z0, "sheets_shown_at": shown,
            "footprint_mm": [round(v, 2) for v in (foot[0], foot[1], z0, foot[2], foot[3], z0)],
            "gap_mm": round(gap, 2)}


_BAKE = r"""using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;

// Almond laser cut, step 3 (almond_mcp/manufacture/laser_cut.py): adds the nested sheets (cut size) and the 3D
// copy of the cut boards (model size, tinted by level or material, with a legend of dots) on
// @@ROOT@@::<material>::CUT / SCORE / LABEL / SHEET / ASSEMBLY layers, one group per part. Replaces the
// earlier laser output when asked.
public class Script
{
    static int Layer(RhinoDoc doc, string material, string kind, int r, int g, int b)
    {
        string[] names = new string[] { "@@ROOT@@", material, kind };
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

    static Vector3d Vec(string s, System.Globalization.CultureInfo inv)
    {
        var f = s.Split(',');
        return new Vector3d(double.Parse(f[0], inv), double.Parse(f[1], inv), double.Parse(f[2], inv));
    }

@@CLEAR@@
    public static List<Guid> Run(RhinoDoc doc)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        double k = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        string run = @"@@RUN@@";
        double z = @@Z@@ * k;
        int deleted = 0;
        if (@@REPLACE@@)
        {
            // everything an earlier run added, also what has since been hidden, locked or put on a layer that is off
            var every = new ObjectEnumeratorSettings { NormalObjects = true, LockedObjects = true, HiddenObjects = true,
                                                       DeletedObjects = false, IncludeLights = false, VisibleFilter = false };
            var old = doc.Objects.GetObjectList(every)
                .Where(o => !string.IsNullOrEmpty(o.Attributes.GetUserString("almond:laser"))).ToList();
            foreach (var o in old) if (doc.Objects.Delete(o, true, true)) deleted++;
        }
        // in front of the model (the 3D print goes to its right): further forward if something is in the way
        var shift = ClearOf(doc, @@MODEL@@, @@FOOT@@, -1, @@GAP@@ * k);
        var colours = new Dictionary<string, int[]> { @@COLOURS@@ };
        var layers = new Dictionary<string, int>();
        var groups = new Dictionary<string, int>();
        int curves = 0, solids = 0, failed = 0, dots = 0, texts = 0;
        var box = BoundingBox.Empty;
        foreach (var line in System.IO.File.ReadAllLines(@"@@IN@@"))
        {
            var f = line.Split('\t');
            if (f.Length < 2) continue;
            string kind = f[0] == "B" || f[0] == "L" ? "ASSEMBLY" : f[2];
            string key = f[1] + "|" + kind;
            if (!layers.ContainsKey(key))
            {
                var c = colours[kind];
                layers[key] = Layer(doc, f[1], kind, c[0], c[1], c[2]);
            }
            var a = new ObjectAttributes();
            a.LayerIndex = layers[key];
            a.SetUserString("almond:laser", run);
            a.SetUserString("almond:laser_material", f[1]);
            if (f[0] == "C" && f.Length >= 7)
            {
                if (!groups.ContainsKey(f[3]))
                {
                    int gi = doc.Groups.Add("ALMOND-LASER " + f[3] + " " + run);
                    groups[f[3]] = gi >= 0 ? gi : doc.Groups.Add();
                }
                a.AddToGroup(groups[f[3]]);
                if (f[4].Length > 0) { a.SetUserString("almond:laser_part", f[4]); a.Name = f[4]; }
                var pts = f[6].Split(';').Select(s => { var xy = s.Split(',');
                    return new Point3d(double.Parse(xy[0], inv) * k + shift.X, double.Parse(xy[1], inv) * k + shift.Y, z); }).ToList();
                if (pts.Count < 2) continue;
                if (f[5] == "1") pts.Add(pts[0]);
                var id = doc.Objects.AddPolyline(pts, a);
                if (id != Guid.Empty) { curves++; foreach (var p in pts) box.Union(p); }
            }
            else if (f[0] == "L" && f.Length >= 5)
            {
                var rgb = f[4].Split(',');
                a.ColorSource = ObjectColorSource.ColorFromObject;
                a.ObjectColor = System.Drawing.Color.FromArgb(int.Parse(rgb[0], inv), int.Parse(rgb[1], inv), int.Parse(rgb[2], inv));
                a.SetUserString("almond:laser_legend", f[2]);
                var at = Vec(f[3], inv) * k + shift;
                var top = new Point3d(at.X, at.Y, at.Z);
                double h = f.Length >= 6 ? double.Parse(f[5], inv) * k : 0.0;
                if (h <= 0.0)
                {
                    if (doc.Objects.AddTextDot(f[2], top, a) != Guid.Empty) dots++;
                    continue;
                }
                // a square of the tint, at model size like the assembly (a text dot is screen size and covers it)
                var square = new Rectangle3d(new Plane(top - Vector3d.YAxis * h, Vector3d.ZAxis), h, h).ToNurbsCurve();
                var swatch = Brep.CreatePlanarBreps(square, doc.ModelAbsoluteTolerance);
                if (swatch != null && swatch.Length > 0 && doc.Objects.AddBrep(swatch[0], a) != Guid.Empty) dots++;
                else doc.Objects.AddCurve(square, a);
                var words = a.Duplicate();
                words.ObjectColor = System.Drawing.Color.FromArgb(40, 40, 40);
                doc.Objects.AddText(f[2], new Plane(top + Vector3d.XAxis * 1.5 * h, Vector3d.XAxis, Vector3d.YAxis), h, "Arial", false, false, words);
            }
            else if (f[0] == "T" && f.Length >= 6)
            {
                // a title, dark so that it reads on any background
                a.ColorSource = ObjectColorSource.ColorFromObject;
                a.ObjectColor = System.Drawing.Color.FromArgb(40, 40, 40);
                var at = Vec(f[4], inv) * k + shift;
                var plane = new Plane(new Point3d(at.X, at.Y, at.Z), Vector3d.XAxis, Vector3d.YAxis);
                if (doc.Objects.AddText(f[3], plane, double.Parse(f[5], inv) * k, "Arial", false, false, a) != Guid.Empty) texts++;
            }
            else if (f[0] == "B" && f.Length >= 10)
            {
                a.Name = f[2];
                a.SetUserString("almond:laser_part", f[2]);
                a.SetUserString("almond:laser_source", f[3]);
                if (f.Length >= 11)
                {
                    // the board's tint (by level or material), so the assembly shows which board is which
                    var rgb = f[10].Split(',');
                    a.ColorSource = ObjectColorSource.ColorFromObject;
                    a.ObjectColor = System.Drawing.Color.FromArgb(int.Parse(rgb[0], inv), int.Parse(rgb[1], inv), int.Parse(rgb[2], inv));
                }
                var o = Vec(f[4], inv) * k + shift;
                var plane = new Plane(new Point3d(o.X, o.Y, o.Z), Vec(f[5], inv), Vec(f[6], inv));
                var n = Vec(f[7], inv);
                double thick = double.Parse(f[8], inv) * k;
                var loops = new List<Curve>();
                foreach (var loop in f[9].Split('|'))
                {
                    var pts = loop.Split(';').Select(s => { var xy = s.Split(',');
                        return plane.PointAt(double.Parse(xy[0], inv) * k, double.Parse(xy[1], inv) * k); }).ToList();
                    if (pts.Count < 3) continue;
                    pts.Add(pts[0]);
                    loops.Add(new PolylineCurve(pts));
                }
                var faces = loops.Count > 0 ? Brep.CreatePlanarBreps(loops, doc.ModelAbsoluteTolerance) : null;
                if (faces == null || faces.Length == 0) { failed++; continue; }
                foreach (var face in faces)
                {
                    var path = new LineCurve(plane.Origin, plane.Origin + n * thick);
                    var solid = face.Faces[0].CreateExtrusion(path, true);
                    if (solid == null) { failed++; continue; }
                    if (doc.Objects.AddBrep(solid, a) != Guid.Empty) solids++;
                }
            }
        }
        if (@@REPLACE@@)
        {
            // an earlier run in another material leaves its layers empty: remove those, deepest first
            foreach (var layer in doc.Layers.Where(l => !l.IsDeleted && (l.FullPath == "@@ROOT@@" || l.FullPath.StartsWith("@@ROOT@@::")))
                                            .OrderByDescending(l => l.FullPath.Length).ToList())
            {
                var on = doc.Objects.FindByLayer(layer);
                if (on != null && on.Length > 0) continue;
                if (doc.Layers.Any(l => !l.IsDeleted && l.ParentLayerId == layer.Id)) continue;
                doc.Layers.Delete(layer.Index, true);
            }
        }
        string bb = box.IsValid
            ? "[" + string.Join(",", new[] { box.Min.X, box.Min.Y, box.Min.Z, box.Max.X, box.Max.Y, box.Max.Z }.Select(v => v.ToString("0.####", inv))) + "]"
            : "null";
        System.IO.File.WriteAllText(@"@@REPORT@@", "{\"curves\":" + curves + ",\"solids\":" + solids
            + ",\"failed_solids\":" + failed + ",\"legend\":" + dots + ",\"titles\":" + texts + ",\"replaced\":" + deleted
            + ",\"moved\":[" + (shift.X / k).ToString("0.##", inv) + "," + (shift.Y / k).ToString("0.##", inv) + "]"
            + ",\"sheets_bbox\":" + bb + "}");
        doc.Views.Redraw();
        return new List<Guid>();
    }
}
"""


def bake_script(in_path: str, report_path: str, run_id: str, z_mm: float = 0.0, replace: bool = True,
                model_mm=None, footprint_mm=None, gap_mm: float = 0.0) -> str:
    """C# that adds the ``write_bake_file`` rows to the document (see module docstring)."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", run_id):
        raise ValueError("run_id must be letters, digits and dashes.")
    colours = ", ".join(f'{{ "{kind}", new int[] {{ {r}, {g}, {b} }} }}' for kind, (r, g, b) in COLOURS.items())
    script = _BAKE
    for key, value in {"@@ROOT@@": LAYER_ROOT, "@@RUN@@": run_id, "@@Z@@": repr(float(z_mm)),
                       "@@REPLACE@@": "true" if replace else "false", "@@COLOURS@@": colours,
                       "@@CLEAR@@": placement.CLEAR_OF_CS,
                       "@@MODEL@@": placement.box_cs(model_mm) if model_mm else "BoundingBox.Empty",
                       "@@FOOT@@": placement.box_cs(footprint_mm) if footprint_mm else "BoundingBox.Empty",
                       "@@GAP@@": repr(float(gap_mm)),
                       "@@IN@@": _cs(in_path), "@@REPORT@@": _cs(report_path)}.items():
        script = script.replace(key, value)
    return script


# --- the whole job against a Rhino that runs scripts ---------------------------------------------

PROTOCOL = 1   # of the ``almond-mcp laser`` conversation with the Rhino command
_REQUEST = ("guids", "material", "thickness_mm", "scale", "sheet_width_mm", "sheet_height_mm", "spacing_mm", "kerf_mm",
            "materials", "max_layers", "living_hinges", "engrave_marks", "assembly_preview", "add_to_rhino",
            "replace", "output_dir", "labels", "label_format", "label_prefix", "label_sheet_number", "rotation",
            "laser_power_w", "colour_by", "sheet_maps")


def run(execute, *, guids: list | None = None, material: str = "board", thickness_mm: float = 3.0, scale: float = 1.0,
        sheet_width_mm: float = 600.0, sheet_height_mm: float = 300.0, spacing_mm: float = 2.0,
        kerf_mm: float = 0.0, materials: list | None = None, max_layers: int = 4, living_hinges: bool = True,
        engrave_marks: bool = True, assembly_preview: bool = True, add_to_rhino: bool = True,
        replace: bool = True, output_dir: str = "", labels: str = "engrave", label_format: str = "auto",
        label_prefix: str = "", label_sheet_number: bool = False, rotation: str = "free",
        laser_power_w: float = 60.0, colour_by: str = "level", sheet_maps: bool = False) -> dict:
    """Export, prepare, write the files and add the sheets to Rhino; returns the reply.

    ``execute(script, what)`` runs one C# script in Rhino and returns its result
    ({"status": "success"}, or another status with a message). The MCP tool sends it through the
    bridge; ``main`` hands it to the Rhino command that started it. Never raises: what goes wrong
    comes back as {"status": "error", "message": ...}.
    """
    def error(message: str, **more) -> dict:
        return {"status": "error", "message": message, **more}

    try:
        opts = options(thickness_mm=thickness_mm, scale=scale, sheet_width_mm=sheet_width_mm,
                       sheet_height_mm=sheet_height_mm, spacing_mm=spacing_mm, kerf_mm=kerf_mm,
                       max_layers=max_layers, living_hinges=living_hinges, engrave_marks=engrave_marks,
                       materials=materials, material=material, labels=labels, label_format=label_format,
                       label_prefix=label_prefix, label_sheet_number=label_sheet_number, rotation=rotation,
                       laser_power_w=laser_power_w, colour_by=colour_by)
        if guids is not None and not isinstance(guids, (list, tuple)):
            raise ValueError("guids must be a list.")
        if not isinstance(output_dir, str):
            raise ValueError("output_dir must be text.")
        ids = [str(g).strip() for g in guids or [] if str(g).strip()]
        work = Path(tempfile.gettempdir()) / f"almond_laser_{uuid.uuid4().hex[:12]}"
        export, bake_in, bake_report = (work.with_suffix(s) for s in (".solids.json", ".bake.txt", ".bake.json"))
        extract = extract_script(str(export), ids, opts.scale)
    except ValueError as exc:
        return error(str(exc))
    try:
        try:
            result = execute(extract, "Reading the solids")
        except Exception as exc:
            return error(f"Reading the solids from Rhino failed: {exc}")
        if result.get("status") != "success":
            return error(result.get("message") or "Reading the solids failed.")
        try:
            data = json.loads(export.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return error("Rhino ran the export but wrote no solids.")
        try:
            job = prepare(data, opts)
        except ValueError as exc:
            return error(str(exc))
        summary = job.summary()
        if not job.parts:
            return error("None of the chosen objects could be made into parts.", flags=summary["flags"],
                         scale_hint=summary["scale_hint"], document_units=data.get("document_units"))
        try:
            folder = Path(output_dir) if output_dir.strip() else (
                paths.user_data_dir() / "laser" / datetime.now().strftime("%Y%m%d-%H%M%S"))
            files = write_files(job, folder)
            docs = write_docs(job, folder)
            report_file = folder / "laser_report.json"
            report_file.write_text(json.dumps(summary, indent=1), encoding="utf-8")
        except OSError as exc:
            return error(f"Writing the sheet files failed: {exc}")
        baked, placed = None, None
        if add_to_rhino:
            model = data.get("bbox_mm") or [0, 0, 0, 0, 0, 0]
            placed = write_bake_file(bake_in, job, model, assembly=bool(assembly_preview))
            try:
                result = execute(bake_script(str(bake_in), str(bake_report), uuid.uuid4().hex[:8],
                                             z_mm=placed["z_mm"], replace=bool(replace), model_mm=model,
                                             footprint_mm=placed["footprint_mm"], gap_mm=placed["gap_mm"]),
                                 "Adding the sheets")
            except Exception as exc:
                return error(f"Adding the sheets to Rhino failed: {exc}", files=files, report=str(report_file))
            if result.get("status") != "success":
                return error(result.get("message") or "Adding the sheets failed.", files=files,
                             report=str(report_file))
            try:
                baked = json.loads(bake_report.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                baked = {}
    finally:
        for path in (export, bake_in, bake_report):
            path.unlink(missing_ok=True)
    limit = 60
    reply = {
        "status": "success",
        "parts": len(job.parts),
        "pieces_to_cut": sum(p.quantity for p in job.parts),
        "materials": summary["materials"],
        "sheets": summary["sheets"],
        "totals": summary["totals"],
        "legend": summary["legend"],
        "colour_by": summary["colour_by"],
        "laser": summary["laser"],
        "labels": summary["labels"],
        "layers": summary["layers"],
        "joints": summary["joints"],
        "flags": summary["flags"],
        "decisions": summary["decisions"][:limit],
        "part_list": summary["parts"][:limit],
        "scale": f"1:{opts.scale:g}",
        "document_units": data.get("document_units"),
        "folder": str(folder),
        "files": files,
        "report": str(report_file),
        "cut_list": docs,
    }
    if sheet_maps:
        reply["sheet_maps"] = job.sheet_maps()
    if len(summary["decisions"]) > limit or len(summary["parts"]) > limit:
        reply["truncated"] = f"The full part list and every decision are in {report_file}."
    if summary["scale_hint"]:
        reply["scale_hint"] = summary["scale_hint"]
    if baked is not None:
        reply["rhino"] = {
            "layers": f"{LAYER_ROOT}::<material>::CUT / SCORE / LABEL / SHEET"
                      + (" / ASSEMBLY" if assembly_preview else ""),
            "curves_added": baked.get("curves"),
            "assembly_solids": baked.get("solids"),
            "assembly_solids_failed": baked.get("failed_solids") or 0,
            "legend_dots": baked.get("legend") or 0,
            "replaced_objects": baked.get("replaced"),
            "sheets_bbox": baked.get("sheets_bbox"),
            "assembly_offset_mm": placed["assembly_offset_mm"],
            # in front of the model; "moved" is how much further forward it went to be clear of other objects
            "placed": "in front of the model" + (", moved clear of other objects" if any(baked.get("moved") or []) else ""),
            "moved_mm": baked.get("moved"),
            "sheets_shown_at": (f"model size (x{placed['sheets_shown_at']:g} cut size); the DXF/SVG files are at cut size"
                                if placed["sheets_shown_at"] != 1 else "cut size"),
        }
    return reply


def main(stdin, stdout) -> int:
    """``almond-mcp laser``: the engine behind the AlmondLaserCut command in Rhino (see manufacture.serve)."""
    from almond_mcp.manufacture import serve
    return serve(run, _REQUEST, PROTOCOL, "Laser-cut preparation", stdin, stdout)
