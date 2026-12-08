using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
// Turns REBUILT::<id> parts into a drawing-ready block:
//   * insertion point = bottom centre (Almond contract anchor)
//   * parts classified (top/seat, leg, rail, back) onto ALMOND-BLOCK::<id>::<part> layers
//   * repeated parts (same box size within TOL) become ONE nested block, instanced
//   * almond:* user text on the definition + instance
public static class S {
  const string OUT = @"__OUT__";
  const string ID = "__ID__";
  const double TOL = 8.0;
  static int Lay(RhinoDoc doc, string path) {
    int li = doc.Layers.FindByFullPath(path, -1); if (li >= 0) return li;
    var parts = path.Split(new[]{"::"}, StringSplitOptions.None);
    Guid parent = Guid.Empty; string acc = "";
    foreach (var p in parts) {
      acc = acc == "" ? p : acc + "::" + p;
      int i = doc.Layers.FindByFullPath(acc, -1);
      if (i < 0) i = doc.Layers.Add(new Layer{ Name = p, ParentLayerId = parent });
      parent = doc.Layers[i].Id;
    }
    return doc.Layers.FindByFullPath(path, -1);
  }
  // A brep box's frame and size, recovered from its bounding box in its own frame.
  static Box BoxOf(Brep b) {
    var f = b.Faces[0]; f.TryGetPlane(out Plane pl, 0.01);
    // use the brep's longest-edge directions to build a frame
    var e = b.Edges.Select(x => x.PointAtEnd - x.PointAtStart).ToList();
    var ax = e.OrderByDescending(v => v.Length).First(); ax.Unitize();
    var ay = e.Where(v => Math.Abs(v * ax) < 0.05 * v.Length).OrderByDescending(v => v.Length).First(); ay.Unitize();
    var frame = new Plane(b.GetBoundingBox(true).Center, ax, ay);
    var bb = b.GetBoundingBox(frame, out Box box);
    return box;
  }
  public static List<Guid> Run(RhinoDoc doc) {
    var log = new List<string>();
    var src = doc.Objects.FindByLayer(doc.Layers[doc.Layers.FindByFullPath("REBUILT::" + ID, -1)]).ToList();
    var all = BoundingBox.Empty; foreach (var o in src) all.Union(o.Geometry.GetBoundingBox(true));
    var anchor = new Point3d(all.Center.X, all.Center.Y, all.Min.Z);
    var toLocal = Transform.Translation(Point3d.Origin - anchor);
    double H = all.Max.Z - all.Min.Z;
    // classify
    var raw = new List<Tuple<Brep, Box, BoundingBox>>();
    foreach (var o in src) {
      var b = (o.Geometry as Brep).DuplicateBrep(); b.Transform(toLocal);
      raw.Add(Tuple.Create(b, BoxOf(b), b.GetBoundingBox(true)));
    }
    // the plate = thin part with the largest footprint (table top / chair seat)
    Func<Box, double[]> dims = x => new[]{ x.X.Length, x.Y.Length, x.Z.Length }.OrderBy(v => v).ToArray();
    var plate = raw.Where(r => dims(r.Item2)[0] < 0.12 * dims(r.Item2)[1])
                   .OrderByDescending(r => dims(r.Item2)[1] * dims(r.Item2)[2]).First();
    double plateZ = plate.Item3.Max.Z;
    var parts = new List<Tuple<Brep, Box, string>>();
    foreach (var r in raw) {
      var bb = r.Item3; double dz = bb.Max.Z - bb.Min.Z, dxy = Math.Max(bb.Max.X - bb.Min.X, bb.Max.Y - bb.Min.Y);
      string role;
      if (r == plate) role = plateZ > 0.75 * H ? "TOP" : "SEAT";
      else if (dz > dxy) role = bb.Min.Z < 0.05 * H ? (bb.Max.Z > plateZ + 0.1 * H ? "REAR_LEG" : "LEG") : "BACK_POST";
      else role = bb.Min.Z > plateZ - 1 ? "BACK_SLAT" : "RAIL";
      parts.Add(Tuple.Create(r.Item1, r.Item2, role));
    }
    // group repeated parts by sorted size
    var groups = new List<List<int>>();
    for (int i = 0; i < parts.Count; i++) {
      var di = new[]{ parts[i].Item2.X.Length, parts[i].Item2.Y.Length, parts[i].Item2.Z.Length }.OrderBy(v => v).ToArray();
      var g = groups.FirstOrDefault(gr => {
        var j = gr[0]; if (parts[j].Item3 != parts[i].Item3) return false;
        var dj = new[]{ parts[j].Item2.X.Length, parts[j].Item2.Y.Length, parts[j].Item2.Z.Length }.OrderBy(v => v).ToArray();
        return Enumerable.Range(0, 3).All(k => Math.Abs(di[k] - dj[k]) < TOL); });
      if (g != null) g.Add(i); else groups.Add(new List<int>{ i });
    }
    var geoms = new List<GeometryBase>(); var attrs = new List<ObjectAttributes>();
    int nested = 0;
    foreach (var g in groups) {
      string role = parts[g[0]].Item3;
      int li = Lay(doc, "ALMOND-BLOCK::" + ID + "::" + role);
      if (g.Count == 1) {
        geoms.Add(parts[g[0]].Item1); attrs.Add(new ObjectAttributes{ LayerIndex = li, Name = role.ToLower() });
        continue;
      }
      // one canonical part, averaged size, defined in its own frame at the origin
      var proto = parts[g[0]].Item2;
      double sx = g.Average(i => parts[i].Item2.X.Length), sy = g.Average(i => parts[i].Item2.Y.Length), sz = g.Average(i => parts[i].Item2.Z.Length);
      var protoBox = new Box(Plane.WorldXY, new Interval(-sx/2, sx/2), new Interval(-sy/2, sy/2), new Interval(-sz/2, sz/2));
      string defName = "almond_" + ID + "__" + role.ToLower() + "_" + (nested + 1);
      int existing = doc.InstanceDefinitions.Find(defName) is InstanceDefinition ed ? ed.Index : -1;
      if (existing >= 0) doc.InstanceDefinitions.Delete(existing, true, true);
      int sub = doc.InstanceDefinitions.Add(defName, "Repeated part of " + ID, Point3d.Origin, new GeometryBase[]{ protoBox.ToBrep() }, new[]{ new ObjectAttributes{ LayerIndex = li } });
      foreach (var i in g) {
        var bx = parts[i].Item2;
        // map proto frame -> this part's frame (keep its own axis order by matching lengths)
        var axes = new[]{ bx.Plane.XAxis * bx.X.Length, bx.Plane.YAxis * bx.Y.Length, bx.Plane.ZAxis * bx.Z.Length };
        var sorted = axes.OrderBy(a => Math.Abs(a.Length - sx) ).ToList();
        var pl = new Plane(bx.Center, bx.Plane.XAxis, bx.Plane.YAxis);
        geoms.Add(new InstanceReferenceGeometry(doc.InstanceDefinitions[sub].Id, Transform.PlaneToPlane(Plane.WorldXY, pl)));
        attrs.Add(new ObjectAttributes{ LayerIndex = li, Name = role.ToLower() });
      }
      nested++;
    }
    string name = "almond_" + ID;
    var old = doc.InstanceDefinitions.Find(name); if (old != null) doc.InstanceDefinitions.Delete(old.Index, true, true);
    int def = doc.InstanceDefinitions.Add(name, "Almond clean block (prototype)", Point3d.Origin, geoms, attrs);
    var idef = doc.InstanceDefinitions[def];
    var meta = new Dictionary<string,string>{
      {"almond:asset_id", ID}, {"almond:units","mm"}, {"almond:anchor","bottom_center"},
      {"almond:geometry","native_polysurface"}, {"almond:make2d","clean"},
      {"almond:source","rebuilt from gen mesh by OBB part fitting (prototype)"},
      {"almond:dimensions_mm", string.Format("{0:F0}x{1:F0}x{2:F0}", all.Max.X-all.Min.X, all.Max.Y-all.Min.Y, H)},
      {"almond:license","CC-BY-4.0"} };
    foreach (var kv in meta) idef.SetUserString(kv.Key, kv.Value);
    int topLayer = Lay(doc, "ALMOND-BLOCK::" + ID);
    var ia = new ObjectAttributes{ LayerIndex = topLayer, Name = ID };
    foreach (var kv in meta) ia.SetUserString(kv.Key, kv.Value);
    var place = new Point3d(anchor.X, anchor.Y + 5000, 0);
    var inst = doc.Objects.AddInstanceObject(def, Transform.Translation(place - Point3d.Origin), ia);
    // export the block alone to measure file size
    var f = new Rhino.FileIO.File3dm(); f.Settings.ModelUnitSystem = UnitSystem.Millimeters;
    foreach (var gg in geoms) { if (gg is Brep bb2) f.Objects.AddBrep(bb2); }
    log.Add(string.Format("{{\"block\":\"{0}\",\"parts\":{1},\"groups\":{2},\"nested_defs\":{3},\"roles\":\"{4}\",\"instance\":\"{5}\"}}",
      name, parts.Count, groups.Count, nested, string.Join(",", groups.Select(g => parts[g[0]].Item3 + "x" + g.Count)), inst));
    File.WriteAllText(OUT + "block_" + ID + ".json", string.Join("\n", log));
    return new List<Guid>();
  }
}
