using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.DocObjects;
using Rhino.Geometry;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// "scene_state": everything the scene ledger needs from the open document, in one read-only request.
    /// Tagged objects with their transform and world box, the scene record kept in the document's user text
    /// ("almond:scene:*"), and the objects that bound a room ("almond:room"). Lengths are physical mm.
    /// Optional "guids" adds objects the ledger knows but that carry no Almond tag; the ones that are gone
    /// come back in missing_ids. Format and meaning: docs/scene-sync.md.
    /// </summary>
    public static class SceneState
    {
        private const string RecordPrefix = "almond:scene:";

        // Both key styles ("almond:asset_id", "Almond.AssetId"), compared without prefix, case or underscores.
        private static readonly HashSet<string> Wanted = new HashSet<string>
        {
            "assetid", "assettype", "sceneid", "instanceid", "instanceguid", "roomid", "locked", "poseref",
            "partrole", "drawingof",
        };
        private static readonly string[] Tracked = { "assetid", "sceneid", "instanceid" };

        // An own error code, so a client can tell "cannot read this document" from "unknown request" (older bridge).
        private static string Error(string message) =>
            JsonConvert.SerializeObject(new { status = "error", code = "scene_state", message });

        public static string Handle(JObject request) => Read(RhinoDoc.ActiveDoc, request);

        internal static string Read(RhinoDoc doc, JObject request)
        {
            if (doc == null) return Error("No active Rhino document.");
            double mm = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Millimeters);
            if (doc.ModelUnitSystem == UnitSystem.None || doc.ModelUnitSystem == UnitSystem.CustomUnits ||
                double.IsNaN(mm) || double.IsInfinity(mm) || mm <= 0)
                return Error("Set a standard Rhino unit system (mm, cm, m, inches, feet) first: the document has none.");

            var asked = new HashSet<Guid>();
            foreach (var value in request["guids"]?.ToObject<List<string>>() ?? new List<string>())
                if (Guid.TryParse(value, out var id) && id != Guid.Empty) asked.Add(id);

            var objects = new List<object>();
            var rooms = new List<object>();
            var unreadable = new List<string>();
            var found = new HashSet<Guid>();
            var settings = new ObjectEnumeratorSettings
            {
                NormalObjects = true, LockedObjects = true, HiddenObjects = true, DeletedObjects = false,
                IncludeLights = false, IncludeGrips = false,
            };
            foreach (var o in doc.Objects.GetObjectList(settings))
            {
                string room = o.Attributes.GetUserString("almond:room");
                var tags = Tags(o.Attributes);
                bool tracked = asked.Contains(o.Id) || tags.Keys.Any(k => Tracked.Contains(Bare(k)));
                if (!tracked && string.IsNullOrWhiteSpace(room)) continue;
                var box = o.Geometry == null ? BoundingBox.Empty : o.Geometry.GetBoundingBox(true);
                if (!box.IsValid) { unreadable.Add(o.Id.ToString()); continue; }
                var bounds = new[] { box.Min.X * mm, box.Min.Y * mm, box.Min.Z * mm, box.Max.X * mm, box.Max.Y * mm, box.Max.Z * mm };
                if (!string.IsNullOrWhiteSpace(room))
                    rooms.Add(new
                    {
                        id = o.Id.ToString(), name = room.Trim(), bounds_mm = bounds, is_curve = o.Geometry is Curve,
                        height_m = o.Attributes.GetUserString("almond:room_height") ?? "",
                    });
                if (!tracked) continue;
                found.Add(o.Id);
                double[] transform = null;
                if (o is InstanceObject instance)
                {
                    var t = instance.InstanceXform;
                    transform = new[] { t.M00, t.M01, t.M02, t.M03 * mm, t.M10, t.M11, t.M12, t.M13 * mm, t.M20, t.M21, t.M22, t.M23 * mm };
                }
                objects.Add(new
                {
                    id = o.Id.ToString(), kind = o.ObjectType.ToString(), bounds_mm = bounds, transform, metadata = tags,
                    ref_points_mm = ReferencePoints(o, tags, mm), visible = o.Visible, locked = o.IsLocked,
                });
            }

            var record = new SortedDictionary<string, string>(StringComparer.Ordinal);
            for (int i = 0; i < doc.Strings.Count; i++)
            {
                string key = doc.Strings.GetKey(i);
                if (key != null && key.StartsWith(RecordPrefix, StringComparison.Ordinal)) record[key] = doc.Strings.GetValue(i) ?? "";
            }

            return JsonConvert.SerializeObject(new
            {
                status = "ok", schema = 1, document_key = SceneMetadata.DocumentKey(doc),
                document_name = string.IsNullOrWhiteSpace(doc.Path) ? "unsaved document" : Path.GetFileName(doc.Path),
                units = doc.ModelUnitSystem.ToString(), unit_scale_to_mm = mm,
                objects, room_objects = rooms, record, nested_instance_ids = Nested(doc), unreadable_ids = unreadable,
                missing_ids = asked.Where(id => !found.Contains(id)).Select(id => id.ToString()).ToArray(),
            });
        }

        private static string Bare(string key) =>
            key != null && key.Length > 7 && key.StartsWith("almond", StringComparison.OrdinalIgnoreCase) && (key[6] == ':' || key[6] == '.')
                ? key.Substring(7).Replace("_", "").ToLowerInvariant() : "";

        private static SortedDictionary<string, string> Tags(ObjectAttributes attributes)
        {
            var tags = new SortedDictionary<string, string>(StringComparer.Ordinal);
            var text = attributes.GetUserStrings();
            foreach (var key in text.AllKeys)
                if (key != null && Wanted.Contains(Bare(key))) tags[key] = text[key] ?? "";
            return tags;
        }

        // A loose mesh has no transform. Placement stored four of its vertices in the asset's own frame
        // ("1|vertex count|i,i,i,i|..."); where those vertices are now gives the transform back.
        private static double[] ReferencePoints(RhinoObject o, IDictionary<string, string> tags, double mm)
        {
            var mesh = o.Geometry as Mesh;
            string reference = mesh == null ? null : tags.Where(t => Bare(t.Key) == "poseref").Select(t => t.Value).FirstOrDefault();
            var parts = reference?.Split('|');
            if (parts == null || parts.Length < 4 || !int.TryParse(parts[1], out int count) || count != mesh.Vertices.Count) return null;
            var points = new List<double>();
            foreach (var text in parts[2].Split(','))
            {
                if (!int.TryParse(text, out int i) || i < 0 || i >= count) return null;
                var p = mesh.Vertices.Point3dAt(i);
                points.AddRange(new[] { p.X * mm, p.Y * mm, p.Z * mm });
            }
            return points.Count == 12 ? points.ToArray() : null;
        }

        // Placed items the user grouped into a block of their own: still in the model, but with no transform of
        // their own in the document, so they must not be taken for deleted.
        private static string[] Nested(RhinoDoc doc)
        {
            var ids = new SortedSet<string>(StringComparer.Ordinal);
            foreach (var definition in doc.InstanceDefinitions.GetList(true))
            {
                if (definition == null || !definition.InUse(1)) continue;
                foreach (var o in definition.GetObjects() ?? new RhinoObject[0])
                {
                    string id = o?.Attributes.GetUserString("almond:instance_id");
                    if (!string.IsNullOrWhiteSpace(id)) ids.Add(id);
                }
            }
            return ids.ToArray();
        }
    }
}
