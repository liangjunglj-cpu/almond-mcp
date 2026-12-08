using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.DocObjects;
using Rhino.FileIO;
using Rhino.Geometry;

namespace RhinoAlmondBridge
{
    // Clean blocks: a library object as native Rhino parts (polysurfaces and SubDs) instead of a mesh, so
    // plans, sections and Make2D draw its real edges. The archive holds each one as a small 3dm in mm, origin
    // at the bottom centre, every part carrying its role. No panel or plug-in types: testable without a window.
    internal static class CleanBlockPlacement
    {
        internal const string LayerRoot = "ALMOND-PARTS";

        // The block's parts in document units, each on ALMOND-PARTS::<role> (shared by every clean block, so one
        // layer sets the lineweight of, say, every leg). The caller owns (and disposes) what is added to geometry.
        internal static void Parts(RhinoDoc doc, byte[] file, JObject roles, string assetId, int materialIndex,
            List<GeometryBase> geometry, List<ObjectAttributes> attributes)
        {
            double scale = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
            using (var model = File3dm.FromByteArray(file))
            {
                if (model == null || model.Settings.ModelUnitSystem != UnitSystem.Millimeters)
                    throw new InvalidDataException("Unreadable clean block.");
                foreach (var item in model.Objects)
                {
                    string role = item.Attributes.GetUserString("almond:part_role");
                    var style = role == null ? null : roles[role] as JObject;
                    if (style == null) throw new InvalidDataException("Clean block part without a known role.");
                    var part = item.Geometry.Duplicate();
                    geometry.Add(part);
                    if (!(part is Brep || part is SubD)) throw new InvalidDataException("Clean block part is not native geometry.");
                    if (!part.Transform(Transform.Scale(Point3d.Origin, scale)) || !part.IsValid)
                        throw new InvalidDataException("Clean block part is invalid in these document units.");
                    var a = new ObjectAttributes { LayerIndex = RoleLayer(doc, role, style), Name = role.ToLowerInvariant(),
                        MaterialIndex = materialIndex, MaterialSource = ObjectMaterialSource.MaterialFromObject };
                    a.SetUserString("almond:part_role", role);
                    a.SetUserString("almond:asset_id", assetId);
                    attributes.Add(a);
                }
            }
            if (geometry.Count == 0) throw new InvalidDataException("Empty clean block.");
        }

        private static int RoleLayer(RhinoDoc doc, string role, JObject style)
        {
            int root = doc.Layers.FindByFullPath(LayerRoot, -1);
            if (root < 0) root = doc.Layers.Add(new Layer { Name = LayerRoot });
            int index = doc.Layers.FindByFullPath(LayerRoot + ModelComponent.NamePathSeparator + role, -1);
            if (index >= 0) return index;
            var c = (JArray)style["color"];
            return doc.Layers.Add(new Layer { Name = role, ParentLayerId = doc.Layers[root].Id,
                Color = Color.FromArgb((int)c[0], (int)c[1], (int)c[2]), PlotWeight = (double)style["plot_weight"] });
        }

        // Changes when a part is added, removed, moved or reshaped; order does not matter.
        internal static string Fingerprint(IEnumerable<GeometryBase> geometry)
        {
            var lines = geometry.Select(Describe).OrderBy(s => s, StringComparer.Ordinal);
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(string.Join("\n", lines)))).Replace("-", "").ToLowerInvariant();
        }

        private static string Describe(GeometryBase g)
        {
            var text = new StringBuilder(g.ObjectType.ToString());
            Action<Point3d> add = p => { foreach (double v in new[] { p.X, p.Y, p.Z }) text.Append(' ').Append(BitConverter.DoubleToInt64Bits(v == 0 ? 0.0 : v)); };
            if (g is Brep brep)
            {
                text.Append(' ').Append(brep.Faces.Count).Append(' ').Append(brep.Edges.Count);
                foreach (var v in brep.Vertices) add(v.Location);
                foreach (var e in brep.Edges) add(e.PointAt(e.Domain.Mid));
                foreach (var f in brep.Faces) add(f.PointAt(f.Domain(0).Mid, f.Domain(1).Mid));
            }
            else if (g is SubD subd)
                for (var v = subd.Vertices.First; v != null; v = v.Next) add(v.ControlNetPoint);
            else return g.ObjectType + " edited " + Guid.NewGuid();
            return text.ToString();
        }
    }
}
