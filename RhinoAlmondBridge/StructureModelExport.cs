using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.DocObjects;
using Rhino.Geometry;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// "structure_model": the conditioned line model as plain JSON (meters), for Almond's
    /// native solver in the MCP server. Uses the same ModelConditioner and the same
    /// straightening of curved axes as the Karamba path, so both engines analyse
    /// identical geometry. No Karamba dependency.
    /// </summary>
    public static class StructureModelExport
    {
        private static readonly string[] ReleaseKeys = { "almond:release", "Almond.Release" };
        private static readonly string[] LoadKeys = { "almond:load", "Almond.Load" };

        /// <summary>The loads a curve carries as user text (read by almond_mcp/drawn_loads.py), or null.</summary>
        internal static string DrawnLoad(RhinoObject obj) =>
            LoadKeys.Select(k => obj?.Attributes.GetUserString(k)).FirstOrDefault(v => !string.IsNullOrWhiteSpace(v))?.Trim();

        public static string Handle(JObject jobj)
        {
            var guids = jobj["guids"]?.ToObject<List<string>>() ?? new List<string>();
            var doc = RhinoDoc.ActiveDoc;
            if (doc == null)
                return JsonConvert.SerializeObject(new { status = "error", message = "No active Rhino document." });

            var cond = new ModelConditioner().Condition(doc, guids);
            try
            {
                double s = cond.UnitScaleToMeters;
                Func<Point3d, double[]> M = p => new[] { p.X * s, p.Y * s, p.Z * s };
                var warnings = new List<string>(cond.Warnings);
                var members = new List<object>();
                foreach (var beam in cond.Beams)
                {
                    List<Point3d> pts;
                    if (beam.Axis.IsLinear(cond.Tolerance))
                        pts = new List<Point3d> { beam.Axis.PointAtStart, beam.Axis.PointAtEnd };
                    else
                    {
                        var poly = beam.Axis.ToPolyline(cond.Tolerance, 0.1, 0, beam.Axis.GetLength())?.ToPolyline();
                        if (poly == null)
                        {
                            warnings.Add("A curved beam axis could not be polygonized; skipped. GUIDs: " +
                                string.Join(",", beam.SourceGuids));
                            continue;
                        }
                        pts = poly.ToList();
                    }
                    var sec = beam.Section ?? SectionSpec.DefaultBeam(s);
                    // designer's connection intent on the source curve, and that curve's own ends
                    string release = null, load = null, name = null, layer = null;
                    double[] curveStart = null, curveEnd = null;
                    Guid gid;
                    var src = beam.SourceGuids.Count > 0 && Guid.TryParse(beam.SourceGuids[0], out gid) ? doc.Objects.FindId(gid) : null;
                    if (src != null)
                    {
                        release = ReleaseKeys.Select(k => src.Attributes.GetUserString(k)).FirstOrDefault(v => !string.IsNullOrWhiteSpace(v))?.Trim();
                        load = DrawnLoad(src);
                        if (src.Geometry is Curve crv) { curveStart = M(crv.PointAtStart); curveEnd = M(crv.PointAtEnd); }
                        name = string.IsNullOrWhiteSpace(src.Attributes.Name) ? null : src.Attributes.Name.Trim();
                        layer = src.Attributes.LayerIndex >= 0 && src.Attributes.LayerIndex < doc.Layers.Count
                            ? doc.Layers[src.Attributes.LayerIndex].FullPath : null;
                    }
                    members.Add(new
                    {
                        source_guids = beam.SourceGuids,
                        points = pts.Select(M).ToList(),
                        release,
                        load,
                        name,
                        layer,
                        curve_start_m = curveStart,
                        curve_end_m = curveEnd,
                        section = new
                        {
                            shape = sec.Shape, source = sec.Source,
                            diameter = sec.Diameter * s, wall = sec.WallThickness * s,
                            width = sec.Width * s, height = sec.Height * s,
                        },
                    });
                }
                return JsonConvert.SerializeObject(new
                {
                    status = "ok",
                    members,
                    shells = cond.Shells.Count,
                    anchor_points = cond.AnchorPoints.Select(M).ToList(),
                    // each support point with the designer's almond:support type (null = the analysis default)
                    supports = cond.Supports.Select(sp => new { point_m = M(sp.Location), spec = sp.Spec, source_guid = sp.SourceGuid }).ToList(),
                    tolerance_m = cond.Tolerance * s,
                    max_span_m = cond.MaxSpan * s,
                    max_member_span_m = cond.MaxMemberSpan * s,
                    unit_scale_to_m = s,
                    warnings,
                });
            }
            finally
            {
                foreach (var b in cond.Beams) b.Axis.Dispose();
                foreach (var sh in cond.Shells) sh.Mesh.Dispose();
            }
        }
    }
}
