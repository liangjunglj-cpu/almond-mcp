"""Architectural drawings of placed clean blocks: Make2D in Rhino, clean-up and grading here.

The pipeline (docs/clean-block-drawing-standard.md):

1. ``make2d_script`` runs Rhino's HiddenLineDrawing on one placed clean block in its own frame
   (plan, front, side, back, axon). SubD parts go in as packed Breps, and visible pieces are
   joined in Rhino per source layer and outline/inner edge. It writes polylines (mm, view plane).
2. ``clean`` does what a draughtsperson does after Make2D: duplicates removed, linework
   generalised for the plotting scale (ISO 128-20 minimum spacing), and each curve put on the
   PROFILE / VISIBLE / DETAIL layer.
3. ``grade`` scores the result A / AA / AAA against the rubric.
4. ``layout`` arranges the views in third-angle projection, and ``bake_script`` adds them to the
   document on ALMOND-DRAW::* layers with per-object plot weights for the drawing's scale.

Numpy and Pillow only; no Rhino needed for steps 2 and 3.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

# ISO 128-20: parallel lines at least 0.7 mm apart on paper
MIN_PAPER_GAP_MM = 0.7
DOUBLED_MM = 1.0          # two visible lines closer than this (real size) are one edge drawn twice
SHORT_MM = 2.0            # a visible curve shorter than this is a fragment
SPECKLE_MM = 0.5          # paper mm: a curve smaller than this across is left out of the drawing
SIZE_TOLERANCE = (10.0, 0.02)  # mm, share: block size vs measured passport size
OUTLINE = {"Projecting", "TangentProjects", "Tangent", "Crease", "Boundary", "SectionCut", "Outline"}
GRADED_VIEWS = ("plan", "front", "side")
ALL_VIEWS = ("plan", "front", "side", "back", "axon")
SCALES = (5, 10, 20, 25, 50, 100)  # ISO 5455
DRAWING_LAYERS = ("PROFILE", "VISIBLE", "DETAIL")
LAYER_ROOT = "ALMOND-DRAW"  # the technical_axon_v1 recipe's layer names

# Plot widths (mm on paper) per scale, from the ISO 128-20 series. Finer scales get heavier
# pens so the hierarchy still reads; set on each object, so drawings at different scales can
# share the ALMOND-DRAW layers.
PLOT_WEIGHTS = {
    5: {"PROFILE": 0.5, "VISIBLE": 0.25, "DETAIL": 0.18, "ANNOTATION": 0.25},
    10: {"PROFILE": 0.5, "VISIBLE": 0.25, "DETAIL": 0.18, "ANNOTATION": 0.25},
    20: {"PROFILE": 0.35, "VISIBLE": 0.18, "DETAIL": 0.13, "ANNOTATION": 0.18},
    25: {"PROFILE": 0.35, "VISIBLE": 0.18, "DETAIL": 0.13, "ANNOTATION": 0.18},
    50: {"PROFILE": 0.25, "VISIBLE": 0.18, "DETAIL": 0.13, "ANNOTATION": 0.18},
    100: {"PROFILE": 0.25, "VISIBLE": 0.13, "DETAIL": 0.13, "ANNOTATION": 0.18},
}
VIEW_TITLES = {"plan": "PLAN", "front": "FRONT ELEVATION", "side": "SIDE ELEVATION",
               "back": "BACK ELEVATION", "axon": "AXONOMETRIC"}


# --- Make2D export -----------------------------------------------------------------------

def parse_export(data: dict) -> dict:
    """Export JSON (as written by make2d_script) -> views of (role, kind, points[n, 2])."""
    views = {}
    for name, view in data["views"].items():
        curves = []
        for c in view["curves"]:
            if len(c) > 1 and isinstance(c[1], str):
                role, kind, xy = c[0], c[1], c[2:]
            else:
                role, kind, xy = c[0], "Unknown", c[1:]
            pts = np.array(xy, dtype=float).reshape(-1, 2)
            if len(pts) >= 2:
                curves.append((role, kind, pts))
        views[name] = curves
    return {**data, "views": views}


def load(path: Path) -> dict:
    return parse_export(json.loads(Path(path).read_text(encoding="utf-8")))


def _cs(value: str) -> str:
    """Text for a C# verbatim string literal."""
    return str(value).replace('"', '""')


_MAKE2D = r"""using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;

// Almond block drawing, step 1 (almond_mcp/block_drawing.py): Make2D of one placed clean block
// in the block's own frame. SubD parts go in as packed Breps (Make2D skips SubD, and unpacked
// faces cut every silhouette into hundreds of pieces). Visible pieces are grouped by source
// layer and outline/inner edge, joined in Rhino, and written as polylines in mm.
public class Script
{
    static bool IsBlock(RhinoObject o)
    {
        return o is InstanceObject && !string.IsNullOrEmpty(o.Attributes.GetUserString("almond:block_strategy"));
    }

    static string Esc(string s) { return (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\""); }

    public static List<Guid> Run(RhinoDoc doc)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        string wanted = @"@@ID@@";
        string asset = @"@@ASSET@@";
        string[] names = new string[] { @@VIEWS@@ };
        string[] objectIds = new string[] { @@OBJECTS@@ };
        RhinoObject[] pieces; ObjectAttributes[] attrs; Transform[] xforms;
        Transform xf; string drawnAsset; Guid drawnId;
        if (objectIds.Length > 0)
        {
            // a placed mesh (place_generated_asset): its objects as they lie, in the world frame
            var objs = new List<RhinoObject>();
            foreach (var s in objectIds)
            {
                Guid g;
                if (!Guid.TryParse(s, out g)) throw new Exception("object id is not a GUID: " + s);
                var o = doc.Objects.FindId(g);
                if (o == null) throw new Exception("No object " + s + " in the document.");
                objs.Add(o);
            }
            pieces = objs.ToArray();
            attrs = objs.Select(o => o.Attributes).ToArray();
            xforms = objs.Select(o => Transform.Identity).ToArray();
            xf = Transform.Identity;
            drawnAsset = objs.Select(o => o.Attributes.GetUserString("almond:asset_id")).FirstOrDefault(a => !string.IsNullOrEmpty(a)) ?? "";
            drawnId = objs[0].Id;
        }
        else
        {
        var found = new List<RhinoObject>();
        if (wanted.Length > 0)
        {
            Guid g;
            if (!Guid.TryParse(wanted, out g)) throw new Exception("instance_id is not a GUID: " + wanted);
            var o = doc.Objects.FindId(g);
            if (o == null) throw new Exception("No object " + wanted + " in the document.");
            if (!IsBlock(o)) throw new Exception(wanted + " is not an Almond clean block; place one with place_clean_block.");
            found.Add(o);
        }
        else
        {
            found = doc.Objects.GetSelectedObjects(false, false).Where(IsBlock).ToList();
            if (asset.Length > 0)
            {
                found = found.Where(o => o.Attributes.GetUserString("almond:asset_id") == asset).ToList();
                if (found.Count == 0)
                    found = doc.Objects.GetObjectList(ObjectType.InstanceReference).Where(IsBlock)
                        .Where(o => o.Attributes.GetUserString("almond:asset_id") == asset).ToList();
            }
        }
        if (found.Count != 1)
        {
            string what = asset.Length > 0 ? "clean blocks of " + asset : "selected clean blocks";
            string list = string.Join(", ", found.Take(8).Select(o => o.Id.ToString()));
            throw new Exception(found.Count == 0
                ? "No " + what + " found. Pass instance_id, or select one clean block."
                : found.Count + " " + what + " match (" + list + "); pass instance_id.");
        }
        var io = (InstanceObject)found[0];
        io.Explode(true, out pieces, out attrs, out xforms);
        xf = io.InstanceXform;  // the block's own frame, so a rotated block still gets its front elevation
        drawnAsset = io.Attributes.GetUserString("almond:asset_id");
        drawnId = io.Id;
        }
        var bb = BoundingBox.Empty;
        for (int i = 0; i < pieces.Length; i++)
        {
            var moved = pieces[i].Geometry.Duplicate();  // GetBoundingBox(Transform) under-measures some revolves
            moved.Transform(xforms[i]);
            bb.Union(moved.GetBoundingBox(true));
        }
        if (!bb.IsValid) throw new Exception("The block has no geometry to draw.");
        Vector3d ax = Vector3d.XAxis, ay = Vector3d.YAxis, az = Vector3d.ZAxis;
        ax.Transform(xf); ay.Transform(xf); az.Transform(xf);
        ax.Unitize(); ay.Unitize(); az.Unitize();
        double k = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Millimeters);
        // SubD -> packed Brep once per part, not once per view (a fine cage takes minutes)
        var geoms = new GeometryBase[pieces.Length];
        for (int i = 0; i < pieces.Length; i++)
        {
            var sd = pieces[i].Geometry as SubD;
            geoms[i] = sd != null ? sd.ToBrep(SubDToBrepOptions.DefaultPacked) : pieces[i].Geometry;  // fewer, larger faces
        }
        var outlineKinds = new HashSet<SilhouetteType> { SilhouetteType.Projecting, SilhouetteType.TangentProjects,
            SilhouetteType.Tangent, SilhouetteType.Crease, SilhouetteType.Boundary, SilhouetteType.SectionCut };
        var sb = new StringBuilder();
        sb.Append("{\"asset\":\"" + Esc(drawnAsset) + "\",\"instance\":\"" + drawnId
                  + "\",\"source\":\"" + (objectIds.Length > 0 ? "mesh" : "block")
                  + "\",\"parts\":" + pieces.Length + ",\"subd\":" + pieces.Count(p => p.Geometry is SubD)
                  + ",\"bbox_mm\":[" + string.Join(",", new[] { bb.Min.X, bb.Min.Y, bb.Min.Z, bb.Max.X, bb.Max.Y, bb.Max.Z }
                      .Select(v => (v * k).ToString("F2", inv))) + "],\"views\":{");
        bool firstView = true;
        foreach (var name in names)
        {
            Vector3d dir, up;
            if (name == "plan") { dir = -az; up = ay; }
            else if (name == "front") { dir = ay; up = az; }
            else if (name == "side") { dir = -ax; up = az; }
            else if (name == "back") { dir = -ay; up = az; }
            else
            {
                dir = -ax + ay - 0.8 * az; dir.Unitize();
                up = Vector3d.CrossProduct(Vector3d.CrossProduct(dir, az), dir);
            }
            var vp = new ViewportInfo();
            vp.ChangeToParallelProjection(true);
            vp.SetCameraLocation(bb.Center - dir * (bb.Diagonal.Length * 10 + 1000));
            vp.SetCameraDirection(dir);
            vp.SetCameraUp(up);
            vp.DollyExtents(bb, 1.1);
            var hp = new HiddenLineDrawingParameters { AbsoluteTolerance = doc.ModelAbsoluteTolerance,
                IncludeTangentEdges = false, IncludeHiddenCurves = false };
            hp.SetViewport(vp);
            for (int i = 0; i < pieces.Length; i++)
                hp.AddGeometry(geoms[i], xforms[i], attrs[i].LayerIndex);
            var hld = HiddenLineDrawing.Compute(hp, true);
            if (hld == null) throw new Exception("Make2D failed for the " + name + " view.");
            var groups = new Dictionary<string, List<Curve>>();
            foreach (var seg in hld.Segments)
            {
                if (seg == null || seg.ParentCurve == null || seg.SegmentVisibility != HiddenLineDrawingSegment.Visibility.Visible) continue;
                var c = seg.CurveGeometry;
                if (c == null) continue;
                int layer = seg.ParentCurve.SourceObject.Tag is int ? (int)seg.ParentCurve.SourceObject.Tag : -1;
                string role = layer >= 0 && layer < doc.Layers.Count ? doc.Layers[layer].Name : "";
                string key = role + "|" + (outlineKinds.Contains(seg.ParentCurve.SilhouetteType) ? "Outline" : "Inner");
                if (!groups.ContainsKey(key)) groups[key] = new List<Curve>();
                groups[key].Add(c.DuplicateCurve());
            }
            if (!firstView) sb.Append(",");
            firstView = false;
            sb.Append("\"" + name + "\":{\"curves\":[");
            bool first = true;
            foreach (var kv in groups)
            {
                var parts = kv.Key.Split('|');
                var joined = Curve.JoinCurves(kv.Value, 0.2 / k, false) ?? kv.Value.ToArray();
                foreach (var c in joined)
                {
                    var pl = c.ToPolyline(0.2 / k, RhinoMath.ToRadians(3), 0, 0);
                    Point3d[] pts = pl != null && pl.PointCount >= 2
                        ? Enumerable.Range(0, pl.PointCount).Select(i => pl.Point(i)).ToArray()
                        : new[] { c.PointAtStart, c.PointAtEnd };
                    if (!first) sb.Append(",");
                    first = false;
                    sb.Append("[\"" + Esc(parts[0]) + "\",\"" + parts[1] + "\"");
                    foreach (var q in pts) sb.Append("," + (q.X * k).ToString("F2", inv) + "," + (q.Y * k).ToString("F2", inv));
                    sb.Append("]");
                }
            }
            sb.Append("]}");
        }
        sb.Append("}}");
        System.IO.File.WriteAllText(@"@@OUT@@", sb.ToString());
        return new List<Guid>();
    }
}
"""


def make2d_script(out_path: str, instance_id: str = "", asset_id: str = "",
                  views: tuple | list = GRADED_VIEWS, object_ids: list | tuple = ()) -> str:
    """C# that writes the Make2D linework of one placed clean block to ``out_path``.
    The block is ``instance_id``, else the one selected clean block (of ``asset_id`` if given),
    else the only clean block of ``asset_id`` in the document. With ``object_ids`` it draws
    those objects instead (a mesh placed with place_generated_asset), in the world frame."""
    bad = [v for v in views if v not in ALL_VIEWS]
    if bad or not views:
        raise ValueError(f"views must be among {', '.join(ALL_VIEWS)}")
    ids = [str(i).strip() for i in object_ids if str(i).strip()]
    if any(not re.fullmatch(r"[0-9a-fA-F-]{36}", i) for i in ids):
        raise ValueError("object_ids must be GUIDs")
    script = _MAKE2D
    for key, value in {"@@ID@@": _cs(instance_id.strip()), "@@ASSET@@": _cs(asset_id.strip()),
                       "@@OBJECTS@@": ", ".join(f'"{i}"' for i in ids),
                       "@@VIEWS@@": ", ".join(f'"{v}"' for v in views), "@@OUT@@": _cs(out_path)}.items():
        script = script.replace(key, value)
    return script


# --- measuring linework --------------------------------------------------------------------

def _length(pts: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())


def sample_lengths(curves: list, step: float) -> np.ndarray:
    """The length of line each ``densify`` sample stands for. Every segment gets at least one
    sample, so a densely tessellated curve has many more samples per mm than a box edge;
    shares of linework are weighted by these lengths, not counted in samples."""
    out = []
    for _, _, poly in curves:
        length = np.linalg.norm(np.diff(poly, axis=0), axis=1)
        length = length[length > 1e-9]
        n = np.maximum(1, np.ceil(length / step)).astype(int)
        out.append(np.repeat(length / n, n))
    return np.concatenate(out) if out else np.zeros(0)


def densify(curves: list, step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Samples about ``step`` apart along every curve: points, unit directions, curve ids."""
    pts, dirs, ids = [], [], []
    for cid, (_, _, poly) in enumerate(curves):
        a, b = poly[:-1], poly[1:]
        seg = b - a
        length = np.linalg.norm(seg, axis=1)
        keep = length > 1e-9
        a, seg, length = a[keep], seg[keep], length[keep]
        n = np.maximum(1, np.ceil(length / step)).astype(int)
        t = np.concatenate([(np.arange(k) + 0.5) / k for k in n]) if len(n) else np.zeros(0)
        rep = np.repeat(np.arange(len(a)), n)
        pts.append(a[rep] + seg[rep] * t[:, None])
        dirs.append((seg / length[:, None])[rep])
        ids.append(np.full(len(rep), cid))
    if not pts:
        return np.zeros((0, 2)), np.zeros((0, 2)), np.zeros(0, dtype=int)
    return np.concatenate(pts), np.concatenate(dirs), np.concatenate(ids)


def parallel_gap(p: np.ndarray, d: np.ndarray, cid: np.ndarray, radius: float, step: float,
                 cos_min: float = math.cos(math.radians(3))) -> np.ndarray:
    """Per sample: perpendicular distance to the nearest parallel line of another curve running
    alongside it (within ``radius``), inf if none. Spatial hash, numpy only."""
    best = np.full(len(p), np.inf)
    if not len(p):
        return best
    k = np.floor(p / radius).astype(np.int64)
    key = k[:, 0] * 2_000_003 + k[:, 1]
    order = np.argsort(key, kind="stable")
    skey = key[order]
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            q = (k[:, 0] + dx) * 2_000_003 + (k[:, 1] + dy)
            lo, hi = np.searchsorted(skey, q, "left"), np.searchsorted(skey, q, "right")
            for start in range(0, len(p), 1000):
                sl = slice(start, start + 1000)
                cnt = hi[sl] - lo[sl]
                if not cnt.sum():
                    continue
                i = np.repeat(np.arange(start, start + len(cnt)), cnt)
                first = np.repeat(np.cumsum(cnt) - cnt, cnt)
                j = order[np.arange(cnt.sum()) - first + np.repeat(lo[sl], cnt)]
                m = (cid[i] != cid[j]) & (np.abs((d[i] * d[j]).sum(1)) >= cos_min)
                i, j = i[m], j[m]
                rel = p[j] - p[i]
                along = np.abs((rel * d[i]).sum(1))
                perp = np.abs(rel[:, 0] * d[i][:, 1] - rel[:, 1] * d[i][:, 0])
                m = along <= 0.6 * step  # beside it, not just end to end at a joint
                np.minimum.at(best, i[m], perp[m])
    return best


def closure(curves: list, px: float = 1.0) -> float:
    """How closed the outline is: area enclosed with ~2 px gap tolerance over area enclosed with
    ~8 px tolerance (1.0 = no gaps; a gap lets the outside flood in at the tight tolerance).
    0.0 when even the loose tolerance encloses nothing (a gap wider than 8 px)."""
    from PIL import Image, ImageDraw

    pts = np.concatenate([c[2] for c in curves])
    lo = pts.min(axis=0) - 20
    size = np.ceil((pts.max(axis=0) + 20 - lo) / px).astype(int) + 1
    if size.prod() > 40_000_000:
        px *= math.sqrt(size.prod() / 40_000_000)
        size = np.ceil((pts.max(axis=0) + 20 - lo) / px).astype(int) + 1

    def enclosed(width: int) -> int:
        image = Image.new("L", (int(size[0]), int(size[1])), 0)
        draw = ImageDraw.Draw(image)
        for _, _, c in curves:
            draw.line([tuple(v) for v in (c - lo) / px], fill=255, width=width)
        ImageDraw.floodfill(image, (0, 0), 128)
        return int((np.asarray(image) == 0).sum())

    tight, loose = enclosed(2), enclosed(8)
    return 0.0 if loose == 0 else min(1.0, tight / loose)


# --- clean-up: what a draughtsperson does after Make2D --------------------------------------

def _to_segments(curves: list) -> tuple[np.ndarray, np.ndarray, list, np.ndarray]:
    a, b, roles, outline = [], [], [], []
    for role, kind, pts in curves:
        a.append(pts[:-1])
        b.append(pts[1:])
        roles += [role] * (len(pts) - 1)
        outline += [kind in OUTLINE] * (len(pts) - 1)
    a, b = np.concatenate(a), np.concatenate(b)
    keep = np.linalg.norm(b - a, axis=1) > 1e-6
    return a[keep], b[keep], [r for r, k in zip(roles, keep) if k], np.array(outline)[keep]


def _flip_short(mask: np.ndarray, value: bool, span: int) -> np.ndarray:
    """Runs of ``value`` shorter than ``span`` samples become ``not value`` (unless the run is
    the whole curve)."""
    k = 0
    while k < len(mask):
        if mask[k] != value:
            k += 1
            continue
        j = k
        while j + 1 < len(mask) and mask[j + 1] == value:
            j += 1
        if j - k + 1 < span and not (k == 0 and j == len(mask) - 1):
            mask[k:j + 1] = not value
        k = j + 1
    return mask


def dedupe(curves: list, tol: float, degrees: float = 15.0, keep_span: float | None = None,
           protected: set | None = None, crossing_span: float | None = None) -> list:
    """Drop every stretch of a curve that already lies within ``tol`` of another, kept curve
    running the same way (within ``degrees``). Make2D draws a smooth silhouette once per face
    it crosses, each time with different tessellation, so straight-line merging (Overkill)
    cannot match them. Protected curves first, then outlines, then longest first; a curve
    covers its own stretches only more than ``3 * tol`` back along it (the return pass of a
    curve that runs out and back round a thin rim). Covered runs shorter than ``crossing_span``
    (default ``tol``) are a curve briefly crossing another and are kept."""
    step = max(tol / 2, 0.25)
    beside = 0.6 * step
    cos_min = math.cos(math.radians(degrees))
    protected = protected or set()
    order = sorted(range(len(curves)), key=lambda i: (i not in protected, curves[i][1] not in OUTLINE,
                                                      -_length(curves[i][2])))
    cells: dict = {}
    out = []
    for cid in order:
        role, kind, poly = curves[cid]
        p, d, _ = densify([curves[cid]], step)
        if len(p) == 0:
            continue
        p = np.vstack([poly[:1], p, poly[-1:]])
        d = np.vstack([d[:1], d, d[-1:]])
        covered = np.zeros(len(p), dtype=bool)
        keys = np.floor(p / tol).astype(np.int64)
        # A curve may also cover its own earlier stretch, once it is far enough along: Make2D
        # joins the edges round a thin rim into one curve that runs out and back on one line.
        arc = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
        own: dict = {}
        for k in range(len(p)):
            cx, cy = keys[k]
            hit = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    near = [(q, dq) for (j, q, dq) in own.get((cx + dx, cy + dy), ()) if arc[k] - arc[j] > 3 * tol]
                    for (q, dq) in (*cells.get((cx + dx, cy + dy), ()), *near):
                        if abs(d[k] @ dq) < cos_min:
                            continue
                        rx, ry = p[k, 0] - q[0], p[k, 1] - q[1]
                        # beside the kept line, not just past its end (a collinear continuation
                        # meeting it end to end is not a duplicate)
                        if abs(rx * dq[0] + ry * dq[1]) <= beside and abs(rx * dq[1] - ry * dq[0]) <= tol:
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    break
            covered[k] = hit
            if not hit:
                own.setdefault((int(cx), int(cy)), []).append((k, p[k], d[k]))
        if covered.any():
            sample_step = max(_length(poly) / max(len(p) - 1, 1), 1e-9)
            leftover = max(2, int(math.ceil((3 * tol if keep_span is None else keep_span) / sample_step)))
            crossing = max(2, int(math.ceil((tol if crossing_span is None else crossing_span) / sample_step)))
            covered = _flip_short(covered, True, crossing)    # a brief crossing is not a duplicate
            covered = _flip_short(covered, False, leftover)   # a short leftover beside a duplicate goes
        if not covered.any():
            runs = [poly]
        else:
            runs, k = [], 0
            while k < len(p):
                if covered[k]:
                    k += 1
                    continue
                j = k
                while j + 1 < len(p) and not covered[j + 1]:
                    j += 1
                if j > k:
                    runs.append(p[k:j + 1])
                k = j + 1
        for run in runs:
            out.append((role, kind, run))
            rp, rd, _ = densify([(role, kind, run)], step)
            for q, dq, key in zip(rp, rd, map(tuple, np.floor(rp / tol).astype(np.int64))):
                cells.setdefault(key, []).append((q, dq))
    return out


def join_ends(curves: list, tol: float, touch: float, degrees: float = 30.0) -> list:
    """Join two curve ends (a curve's own start and end too) that face each other across a gap
    up to ``tol``: the connector must carry on both lines' direction (within ``degrees``). A
    mesh silhouette breaks where Make2D loses it for a facet or two; two ends heading at each
    other are unambiguous, so a wider gap is closed than ``close_gaps`` closes. Two ends that
    each stop on another curve are left alone: something in front hides the line between them."""
    if not curves:
        return curves
    segs = [(np.full(len(p) - 1, i), p[:-1], np.diff(p, axis=0)) for i, (_, _, p) in enumerate(curves) if len(p) > 1]
    owner, start, span = (np.concatenate(x) for x in zip(*segs)) if segs else (np.empty(0), np.empty((0, 2)), np.empty((0, 2)))

    def rests(point, *but) -> bool:  # on a curve other than these (both were thinned to ``touch``)
        t = np.clip(((point - start) * span).sum(1) / np.maximum((span * span).sum(1), 1e-12), 0, 1)
        near = np.linalg.norm(start + span * t[:, None] - point, axis=1) <= 2 * touch
        return bool(near[~np.isin(owner, but)].any())

    ends = []  # (curve, at_start, point, outward direction)
    for i, (_, _, poly) in enumerate(curves):
        if len(poly) < 2:
            continue
        for at_start, a, b in ((True, poly[0], poly[1]), (False, poly[-1], poly[-2])):
            d = a - b
            n = float(np.linalg.norm(d))
            if n > 1e-9:
                ends.append((i, at_start, a, d / n))
    cos_min = math.cos(math.radians(degrees))
    cells: dict = {}
    for k, e in enumerate(ends):
        cells.setdefault(tuple(np.floor(e[2] / tol).astype(np.int64)), []).append(k)
    used, links = set(), {}
    for k, (i, at_start, a, da) in enumerate(ends):
        if k in used:
            continue
        cx, cy = np.floor(a / tol).astype(np.int64)
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for m in cells.get((cx + dx, cy + dy), ()):
                    if m == k or m in used:
                        continue
                    j, _, b, db = ends[m]
                    gap = float(np.linalg.norm(b - a))
                    if not touch < gap <= tol:
                        continue
                    link = (b - a) / gap
                    if (np.dot(link, da) >= cos_min and np.dot(-link, db) >= cos_min and (best is None or gap < best[0])
                            and not (rests(a, i, j) and rests(b, i, j))):
                        best = (gap, m)
        if best:
            used.update((k, best[1]))
            links[k] = best[1]
    out = [list(c) for c in curves]
    for k, m in links.items():
        i, at_start, a, _ = ends[k]
        b = ends[m][2]
        poly = out[i][2]
        out[i][2] = np.vstack([b, poly]) if at_start else np.vstack([poly, b])
    return [tuple(c) for c in out]


def close_gaps(curves: list, tol: float, touch: float) -> list:
    """Extend each loose curve end (nothing within ``touch``) to the nearest point of another
    curve within ``tol``: Make2D leaves small gaps where a SubD silhouette stops short of the
    next edge, and a gap lets a fill or hatch run out of the outline."""
    if len(curves) < 2:
        return curves
    step = max(touch, tol / 8)
    p, _, cid = densify(curves, step)
    ends = [(i, poly[0]) for i, (_, _, poly) in enumerate(curves)] + [(i, poly[-1]) for i, (_, _, poly) in enumerate(curves)]
    met = set()  # ends another end already reached (a gap is bridged once, not from both sides)
    p = np.vstack([p] + [e[1][None] for e in ends])
    cid = np.concatenate([cid, [e[0] for e in ends]])
    keys = np.floor(p / tol).astype(np.int64)
    cells: dict = {}
    for k, key in enumerate(map(tuple, keys)):
        cells.setdefault(key, []).append(k)
    out = [list(c) for c in curves]
    for n, (i, end) in enumerate(ends):
        if n in met:
            continue
        kx, ky = np.floor(end / tol).astype(np.int64)
        near = [k for dx in (-1, 0, 1) for dy in (-1, 0, 1) for k in cells.get((kx + dx, ky + dy), ()) if cid[k] != i]
        if not near:
            continue
        # exact closest point on the nearby curves' segments (the samples are only an index)
        best, target, via_end, along, hit = np.inf, None, None, None, -1
        segs = {}
        for c in {int(cid[k]) for k in near}:
            poly = curves[c][2]
            a, ab = poly[:-1], np.diff(poly, axis=0)
            segs[c] = (a, ab)
            t = np.clip(((end - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-12), 0, 1)
            q = a + ab * t[:, None]
            dq = np.linalg.norm(q - end, axis=1)
            m = int(np.argmin(dq))
            if dq[m] < best:
                best, target, along, hit = dq[m], q[m], ab[m] / max(float(np.linalg.norm(ab[m])), 1e-12), c
                via_end = next((e for e in (c, c + len(curves)) if np.linalg.norm(ends[e][1] - q[m]) < 1e-9), None)
        if not touch < best <= tol:  # touching already, or too far to read as meant to meet
            continue
        link = (target - end) / best
        # a line that runs in alongside another and stops short is not a gap: a connector
        # along the other line would draw it twice
        if via_end is None and abs(float(np.dot(link, along))) > math.cos(math.radians(20)):
            continue
        # nor is a connector that would lie beside a third line, parallel to it
        mid, doubled = (end + target) / 2, False
        for c, (a, ab) in segs.items():
            if c == hit:
                continue
            t = np.clip(((mid - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-12), 0, 1)
            dq = np.linalg.norm(a + ab * t[:, None] - mid, axis=1)
            cos = np.abs((ab @ link) / np.maximum(np.linalg.norm(ab, axis=1), 1e-12))
            if ((dq <= DOUBLED_MM) & (cos > math.cos(math.radians(20)))).any():
                doubled = True
                break
        if not doubled:
            poly = out[i][2]
            out[i][2] = np.vstack([poly, target]) if n >= len(curves) else np.vstack([target, poly])
            if via_end is not None:
                met.add(via_end)
    return [tuple(c) for c in out]


def _outer(a: np.ndarray, b: np.ndarray, line_mm: float = 0.0) -> np.ndarray:
    """Segments on the outer profile: one side of them is open background (flood fill).
    ``line_mm`` draws the lines that wide first, sealing breaks narrower than it."""
    from PIL import Image, ImageDraw

    pts = np.concatenate([a, b])
    lo = pts.min(axis=0)
    span = float(np.ptp(pts, axis=0).max())
    px = max(0.5, span / 2500)
    width = max(3, int(math.ceil(line_mm / px)))
    probe = max(4, width // 2 + 2)
    size = (np.ptp(pts, axis=0) / px).astype(int) + 2 * (20 + probe) + 1
    image = Image.new("L", (int(size[0]), int(size[1])), 0)
    draw = ImageDraw.Draw(image)
    for p, q in zip((a - lo) / px + 20 + probe, (b - lo) / px + 20 + probe):
        draw.line([tuple(p), tuple(q)], fill=255, width=width)
    ImageDraw.floodfill(image, (0, 0), 128)
    grid = np.asarray(image)
    d = b - a
    n = np.column_stack([-d[:, 1], d[:, 0]]) / np.maximum(np.linalg.norm(d, axis=1), 1e-9)[:, None]
    hits = np.zeros(len(a), dtype=int)
    for f in (0.25, 0.5, 0.75):
        mid = (a + d * f - lo) / px + 20 + probe
        for side in (1, -1):
            q = np.round(mid + side * probe * n).astype(int)
            q[:, 0] = np.clip(q[:, 0], 0, grid.shape[1] - 1)
            q[:, 1] = np.clip(q[:, 1], 0, grid.shape[0] - 1)
            hits += (grid[q[:, 1], q[:, 0]] == 128)
    return hits >= 2


def _runs(layers: list, lengths: list, minimum: float) -> list:
    """Per-segment layers along one curve with runs shorter than ``minimum`` given to the
    longer neighbouring run (a curved silhouette is not chopped between layers)."""
    layers = list(layers)
    while True:
        runs, start = [], 0
        for i in range(1, len(layers) + 1):
            if i == len(layers) or layers[i] != layers[start]:
                runs.append((start, i, sum(lengths[start:i])))
                start = i
        short = [r for r in runs if r[2] < minimum]
        if len(runs) == 1 or not short:
            return layers
        k = runs.index(min(short, key=lambda r: r[2]))
        neighbours = [runs[j] for j in (k - 1, k + 1) if 0 <= j < len(runs)]
        donor = max(neighbours, key=lambda r: r[2])
        for i in range(runs[k][0], runs[k][1]):
            layers[i] = layers[donor[0]]


def clean(curves: list, scale: int = 20, generalize: bool = True) -> list:
    """Make2D output (already joined in Rhino) -> drawing at 1:``scale``: duplicates within
    0.1 mm on paper removed, parallel lines closer than 0.7 mm on paper drawn once
    (``generalize``), curves under 0.1 mm on paper dropped, and each curve on the PROFILE (outer
    profile) / VISIBLE (other silhouettes) / DETAIL (inner edges) layer, split only where a run
    of at least 5 mm changes layer."""
    if not curves:
        return []
    base = max(0.5, 0.1 * scale)
    # Make2D of a SubD tessellates every silhouette into vertices ~0.15 mm apart; thin them to
    # 0.02 mm on paper (far below the finest pen) before the per-sample clean-up below.
    curves = [(role, kind, simplify(poly, 0.02 * scale)) for role, kind, poly in curves]
    curves = dedupe(curves, tol=base)
    if generalize and curves:
        # Split each curve where it passes between the outer profile and the inside, so the
        # profile is protected stretch by stretch: one long curve can run along the profile
        # and then inside a board that stands proud of it.
        a0, b0, _, _ = _to_segments(curves)
        outer0 = _outer(a0, b0)
        pieces, protected, k0 = [], set(), 0
        for role, kind, poly in curves:
            pts = poly[np.concatenate([[True], np.linalg.norm(np.diff(poly, axis=0), axis=1) > 1e-6])]
            n = len(pts) - 1
            if n < 1:
                continue
            flags = _runs(list(outer0[k0:k0 + n]), list(np.linalg.norm(np.diff(pts, axis=0), axis=1)),
                          minimum=5.0)
            k0 += n
            start = 0
            for j in range(1, n + 1):
                if j == n or flags[j] != flags[start]:
                    if flags[start]:
                        protected.add(len(pieces))
                    pieces.append((role, kind, pts[start:j + 1]))
                    start = j
        curves = pieces
        # Of two parallel lines closer than 0.7 mm on paper, draw one (profile first, then the
        # longer): a thin board, a glass pane or a slat joint reads as one line at this scale.
        # A "brief crossing" is still judged at the base tolerance: at 0.7 mm on paper (35 mm
        # at 1:50) short parallel stretches would survive as doubled lines. Leftovers shorter
        # than three times the spacing go: two faces of a bent board that run in and out of
        # the spacing would otherwise leave a dashed line.
        gen_tol = MIN_PAPER_GAP_MM * scale
        curves = dedupe(curves, tol=gen_tol, degrees=5.0, keep_span=3 * gen_tol,
                        protected=protected, crossing_span=base)
    curves = [c for c in curves if _length(c[2]) >= base]  # finer than the finest pen
    if not curves:
        return []
    # gaps under 0.4 mm on paper read as a joint that is meant to meet: close them
    curves = join_ends(curves, tol=1.0 * scale, touch=0.02 * scale)  # ends heading at each other
    curves = close_gaps(curves, tol=0.4 * scale, touch=0.02 * scale)
    # junction clutter the gaps closed into overlapping pieces: draw it once
    curves = [c for c in dedupe(curves, tol=base) if _length(c[2]) >= base]
    a, b, _, outline = _to_segments(curves)
    outer = _outer(a, b)
    # for speckle, the outside as seen with 1 mm (on paper) lines: breaks narrower than that in
    # an outline do not let the outside in
    sealed = _outer(a, b, line_mm=1.0 * scale) if generalize else outer
    out, k = [], 0
    for role, kind, poly in curves:
        n = int((np.linalg.norm(np.diff(poly, axis=0), axis=1) > 1e-6).sum())
        seg_outer, seg_outline = outer[k:k + n], outline[k:k + n]
        k += n
        # speckle: a feature under 0.5 mm across on paper inside the outline cannot be drawn
        # at this scale (mesh texture, a weave, screw heads); ISO 128 generalisation leaves it
        # out. On the outer profile it stays: a thin post in plan is still the object's edge.
        if generalize and not sealed[k - n:k].any() and float(np.ptp(poly, axis=0).max()) < SPECKLE_MM * scale:
            continue
        pts = poly[np.concatenate([[True], np.linalg.norm(np.diff(poly, axis=0), axis=1) > 1e-6])]
        if len(pts) < 2:
            continue
        layers = ["PROFILE" if o else "VISIBLE" if s_ else "DETAIL" for o, s_ in zip(seg_outer, seg_outline)]
        lengths = list(np.linalg.norm(np.diff(pts, axis=0), axis=1))
        layers = _runs(layers, lengths, minimum=5.0)
        start = 0
        for j in range(1, len(layers) + 1):
            if j == len(layers) or layers[j] != layers[start]:
                piece = pts[start:j + 1]
                if _length(piece) >= base:
                    out.append((layers[start], "joined", piece))
                start = j
    return out


# --- grading -------------------------------------------------------------------------------

def view_metrics(curves: list, scale: int = 20) -> dict:
    """Linework statistics of one view. ``crowded_share``: share of linework with a parallel
    line closer than 0.7 mm on paper at 1:``scale`` (but not doubled)."""
    lengths = np.array([_length(c[2]) for c in curves]) if curves else np.zeros(0)
    step = 1.0
    p, d, cid = densify(curves, step)
    w = sample_lengths(curves, step)
    gap = parallel_gap(p, d, cid, radius=MIN_PAPER_GAP_MM * max(scale, 50), step=step)
    total = max(float(w.sum()), 1e-9)
    share = lambda m: round(float(w[m].sum() / total), 4)
    crowded = lambda s: share((gap > DOUBLED_MM) & (gap < MIN_PAPER_GAP_MM * s))
    return {
        "curves": len(curves), "length_m": round(float(lengths.sum()) / 1000, 2),
        "fragments": int((lengths < SHORT_MM).sum()),
        "fragment_share": round(float((lengths < SHORT_MM).mean()) if len(lengths) else 0.0, 4),
        "doubled_share": share(gap <= DOUBLED_MM),
        "crowded_share": crowded(scale),
        "crowded_1_20_share": crowded(20),
        "crowded_1_50_share": crowded(50),
        "drawing_layers": sorted({c[0] for c in curves if c[0] in DRAWING_LAYERS}),
        "extent_mm": [round(float(v), 1) for v in (np.ptp(np.concatenate([c[2] for c in curves]), axis=0)
                                                    if curves else (0, 0))],
    }


def grade(data: dict, passport: dict, plan: dict | None, cleaned: bool = True, scale: int = 20,
          drawn: dict | None = None) -> dict:
    """A / AA / AAA grade of a block's plan, front and side views (docs/clean-block-drawing-
    standard.md), at 1:``scale``. ``drawn`` may hold the views already cleaned at that scale.
    ``plan`` is the clean-block plan; an export of a placed mesh (``source`` "mesh") needs none."""
    if drawn is None:
        drawn = {name: (clean(data["views"][name], scale) if cleaned else data["views"][name])
                 for name in GRADED_VIEWS if name in data["views"]}
    missing_views = [name for name in GRADED_VIEWS if name not in drawn]
    if missing_views:
        raise ValueError(f"grading needs the {', '.join(missing_views)} view(s)")
    views = {name: view_metrics(drawn[name], scale) for name in GRADED_VIEWS}
    # closure is a property of the CAD linework (fills, wipeouts), so it is judged before the
    # scale generalization that only serves the plot
    plan_cad = clean(data["views"]["plan"], scale, generalize=False) if cleaned else data["views"]["plan"]
    views["plan"]["closure"] = round(closure(plan_cad), 3) if plan_cad else 0.0
    dims = passport.get("dimensions_mm", {})
    measured = {"width": views["plan"]["extent_mm"][0], "depth": views["plan"]["extent_mm"][1],
                "height": views["front"]["extent_mm"][1]}
    size_errors = {k: round(measured[k] - float(dims[k]), 1) for k in measured if k in dims}
    size_ok = all(abs(e) <= max(SIZE_TOLERANCE[0], SIZE_TOLERANCE[1] * float(dims[k])) for k, e in size_errors.items())
    worst = lambda key: max(v[key] for v in views.values())
    checks = {
        # a drawing of the source mesh itself (no clean block) is faithful by definition
        "fidelity": data.get("source") == "mesh" or bool((plan or {}).get("eligible")),
        "size": size_ok,
        "doubled_aa": worst("doubled_share") <= 0.01, "doubled_aaa": worst("doubled_share") <= 0.001,
        "fragments_aa": worst("fragment_share") <= 0.05, "fragments_aaa": worst("fragment_share") <= 0.01,
        "crowding_aa": worst("crowded_share") <= 0.25, "crowding_aaa": worst("crowded_share") <= 0.10,
        "closed_plan": views["plan"].get("closure", 0) >= 0.95,
        "hierarchy": all("PROFILE" in v["drawing_layers"] for v in views.values()),
    }
    if not (checks["fidelity"] and checks["size"]):
        level = "-"
    elif not (checks["doubled_aa"] and checks["fragments_aa"] and checks["crowding_aa"]):
        level = "A"
    elif not (checks["doubled_aaa"] and checks["fragments_aaa"] and checks["crowding_aaa"]
              and checks["closed_plan"] and checks["hierarchy"]):
        level = "AA"
    else:
        level = "AAA"
    return {"asset": data["asset"], "grade": level, "scale": f"1:{scale}", "cleaned": cleaned,
            "failed_checks": [k for k, ok in checks.items() if not ok], "size_error_mm": size_errors,
            "parts": data.get("parts"), "subd": data.get("subd"), "views": views}


GRADE_MEANING = {
    "AAA": "usable as drawn for presentation at this scale",
    "AA": "usable as drawn; a few lines may want a manual touch-up",
    "A": "needs manual cleanup before it goes into a drawing set",
    "-": "the block does not match its source model or measured size; do not use it for drawings",
}


# --- into the document ---------------------------------------------------------------------

def simplify(pts: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker: drop polyline vertices within ``tol`` of the simplified line."""
    if len(pts) <= 2:
        return pts
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        a, b = pts[i], pts[j]
        ab = b - a
        length = float(np.hypot(*ab))
        rel = pts[i + 1:j] - a
        dist = (np.abs(rel[:, 0] * ab[1] - rel[:, 1] * ab[0]) / length if length > 1e-12
                else np.hypot(rel[:, 0], rel[:, 1]))
        m = int(np.argmax(dist))
        if dist[m] > tol:
            keep[i + 1 + m] = True
            stack += [(i, i + 1 + m), (i + 1 + m, j)]
    return pts[keep]


def _extent(curves: list) -> tuple[np.ndarray, np.ndarray]:
    pts = np.concatenate([c[2] for c in curves])
    return pts.min(axis=0), pts.max(axis=0)


TITLE_MM = 2.5        # ISO 3098 lettering height on paper
TITLE_CHAR_MM = 1.9   # generous average character width of 2.5 mm sans-serif capitals


def view_title(name: str, scale: int) -> str:
    return VIEW_TITLES[name] + ("" if name == "axon" else f"  1:{scale}")


def layout(drawn: dict, scale: int, origin: tuple[float, float]) -> tuple[list, list, dict]:
    """Third-angle arrangement (ISO 5456-2) in model space, true size: front elevation with its
    lower left at ``origin`` (mm), plan above it, side and back elevations to its right, axon
    right of the plan. Views are 20 mm apart on paper, more where a view's title (left-aligned
    under it) is wider than the view. Returns curves (layer, view, points), labels (view, x, y,
    height, text) and each view's placed box."""
    ext = {name: _extent(curves) for name, curves in drawn.items() if curves}
    size = {name: hi - lo for name, (lo, hi) in ext.items()}
    gap = 20.0 * scale

    def after(names: tuple, width: float) -> float:
        """Gap after a column of views ``width`` wide whose titles must clear the next column."""
        title = max((len(view_title(n, scale)) for n in names if n in size), default=0)
        return max(gap, (title * TITLE_CHAR_MM + 4.0) * scale - width)

    x0, y0 = origin
    width = max((size[n][0] for n in ("front", "plan") if n in size), default=0.0)
    row_h = max((size[n][1] for n in ("front", "side", "back") if n in size), default=0.0)
    top = y0 + (row_h + gap if row_h else 0.0)
    corner, x = {}, x0
    if width:
        corner["front"] = (x0, y0)
        corner["plan"] = (x0, top)
        x = x0 + width + after(("front", "plan"), width)
    corner["side"] = (x, y0)
    corner["axon"] = (x, top)
    if "side" in size:
        x += size["side"][0] + after(("side",), size["side"][0])
    corner["back"] = (x, y0)
    curves, labels, boxes = [], [], {}
    for name, curves_in in drawn.items():
        if name not in ext:
            continue
        lo = ext[name][0]
        cx, cy = corner[name]
        for layer, _, pts in curves_in:
            curves.append((layer, name, simplify(pts - lo + (cx, cy), 0.05)))
        boxes[name] = [round(cx, 1), round(cy, 1), round(cx + size[name][0], 1), round(cy + size[name][1], 1)]
        labels.append((name, cx, cy - 8.0 * scale, TITLE_MM * scale, view_title(name, scale)))
    return curves, labels, boxes


def write_bake_file(path: Path, curves: list, labels: list, scale: int) -> None:
    """Tab-separated input for bake_script: C rows are polylines, T rows are view titles."""
    weights = PLOT_WEIGHTS[scale]
    rows = []
    for layer, view, pts in curves:
        rows.append(f"C\t{layer}\t{view}\t{weights[layer]}\t" + ";".join(f"{x:.3f},{y:.3f}" for x, y in pts))
    for view, x, y, height, text in labels:
        rows.append(f"T\t{view}\t{x:.3f}\t{y:.3f}\t{height:.3f}\t{weights['ANNOTATION']}\t{text}")
    Path(path).write_text("\n".join(rows) + "\n", encoding="utf-8")


_BAKE = r"""using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;

// Almond block drawing, step 4 (almond_mcp/block_drawing.py): adds the cleaned views to the
// document on ALMOND-DRAW::* layers, one group per view, with per-object plot weights for the
// drawing's scale. Replaces an earlier drawing of the same block when asked.
public class Script
{
    static int Layer(RhinoDoc doc, string child, int r, int g, int b)
    {
        int parent = doc.Layers.FindByFullPath("@@ROOT@@", -1);
        if (parent < 0) parent = doc.Layers.Add(new Layer { Name = "@@ROOT@@" });
        int index = doc.Layers.FindByFullPath("@@ROOT@@::" + child, -1);
        if (index >= 0) return index;
        return doc.Layers.Add(new Layer { Name = child, ParentLayerId = doc.Layers[parent].Id,
            Color = System.Drawing.Color.FromArgb(r, g, b), PlotColor = System.Drawing.Color.Black });
    }

    public static List<Guid> Run(RhinoDoc doc)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        double k = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        string instance = @"@@INSTANCE@@", asset = @"@@ASSET@@", scale = @"@@SCALE@@";
        double z = @@Z@@ * k;
        int deleted = 0;
        if (@@REPLACE@@)
        {
            var old = new List<Guid>();
            foreach (var o in doc.Objects)
                if (o.Attributes.GetUserString("almond:drawing_of") == instance) old.Add(o.Id);
            foreach (var id in old) if (doc.Objects.Delete(id, true)) deleted++;
        }
        var layers = new Dictionary<string, int> {
            { "PROFILE", Layer(doc, "PROFILE", 0, 0, 0) },
            { "VISIBLE", Layer(doc, "VISIBLE", 35, 35, 35) },
            { "DETAIL", Layer(doc, "DETAIL", 70, 70, 70) },
            { "ANNOTATION", Layer(doc, "ANNOTATION", 0, 0, 0) } };
        var groups = new Dictionary<string, int>();
        int curves = 0, texts = 0;
        foreach (var line in System.IO.File.ReadAllLines(@"@@IN@@"))
        {
            var f = line.Split('\t');
            if (f.Length < (f[0] == "C" ? 5 : 7)) continue;
            string view = f[f[0] == "C" ? 2 : 1];
            if (!groups.ContainsKey(view))
            {
                int gi = doc.Groups.Add("ALMOND-DRAW " + asset + " " + view + " " + instance.Substring(0, 8));
                groups[view] = gi >= 0 ? gi : doc.Groups.Add();
            }
            var a = new ObjectAttributes();
            a.SetUserString("almond:drawing_of", instance);
            a.SetUserString("almond:asset_id", asset);
            a.SetUserString("almond:view", view);
            a.SetUserString("almond:drawing_scale", scale);
            a.AddToGroup(groups[view]);
            a.PlotWeightSource = ObjectPlotWeightSource.PlotWeightFromObject;
            if (f[0] == "C")
            {
                a.LayerIndex = layers[f[1]];
                a.PlotWeight = double.Parse(f[3], inv);
                var pts = f[4].Split(';').Select(s => { var xy = s.Split(',');
                    return new Point3d(double.Parse(xy[0], inv) * k, double.Parse(xy[1], inv) * k, z); }).ToList();
                if (pts.Count < 2) continue;
                if (doc.Objects.AddPolyline(pts, a) != Guid.Empty) curves++;
            }
            else if (f[0] == "T")
            {
                a.LayerIndex = layers["ANNOTATION"];
                a.PlotWeight = double.Parse(f[5], inv);
                var plane = new Plane(new Point3d(double.Parse(f[2], inv) * k, double.Parse(f[3], inv) * k, z), Vector3d.ZAxis);
                var te = TextEntity.Create(f[6], plane, doc.DimStyles.Current, false, 0, 0);
                te.TextHeight = double.Parse(f[4], inv) * k;
                if (doc.Objects.AddText(te, a) != Guid.Empty) texts++;
            }
        }
        System.IO.File.WriteAllText(@"@@REPORT@@", "{\"curves\":" + curves + ",\"texts\":" + texts
            + ",\"groups\":" + groups.Count + ",\"replaced\":" + deleted + "}");
        doc.Views.Redraw();
        return new List<Guid>();
    }
}
"""


def bake_script(in_path: str, report_path: str, instance_id: str, asset_id: str, scale: int,
                z_mm: float = 0.0, replace: bool = True) -> str:
    """C# that adds the ``write_bake_file`` rows to the document (see module docstring)."""
    script = _BAKE
    for key, value in {"@@ROOT@@": LAYER_ROOT, "@@INSTANCE@@": _cs(instance_id), "@@ASSET@@": _cs(asset_id),
                       "@@SCALE@@": f"1:{int(scale)}", "@@Z@@": repr(float(z_mm)),
                       "@@REPLACE@@": "true" if replace else "false", "@@IN@@": _cs(in_path),
                       "@@REPORT@@": _cs(report_path)}.items():
        script = script.replace(key, value)
    return script


def summary(result: dict) -> dict:
    """Compact grade for a tool reply."""
    views = result["views"]
    return {
        "grade": result["grade"],
        "meaning": GRADE_MEANING[result["grade"]],
        "scale": result["scale"],
        "failed_checks": result["failed_checks"],
        "size_error_mm": result["size_error_mm"],
        "worst_view": {
            "doubled_share": max(v["doubled_share"] for v in views.values()),
            "fragment_share": max(v["fragment_share"] for v in views.values()),
            "crowded_share": max(v["crowded_share"] for v in views.values()),
        },
        "plan_closure": views["plan"].get("closure"),
        "standard": "docs/clean-block-drawing-standard.md",
    }
