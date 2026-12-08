using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
// Builds two cleaned variants of every asset under BASELINE::<id>:
//   WELDED::<id>   same triangles, UV seams welded, creases kept above 30 deg
//   REBUILT::<id>  native geometry fitted per disjoint part (strategy by asset)
public static class S {
  const string OUT = @"__OUT__";
  const double YOFF = 2500;   // rebuilt variants sit behind the baseline in Y
  static Dictionary<string,string> Strategy = new Dictionary<string,string>{
    {"gen-dining-table-rect-1","box"}, {"gen-dining-chair-1","box"},
    {"gen-sofa-3-seat-1","fillet"}, {"gen-lounge-chair-bent-plywood-1","subd"} };

  static int Sub(RhinoDoc doc, string parent, string name) {
    int p = doc.Layers.FindByFullPath(parent, -1);
    if (p < 0) p = doc.Layers.Add(parent, System.Drawing.Color.Gray);
    int e = doc.Layers.FindByFullPath(parent + "::" + name, -1);
    if (e >= 0) return e;
    return doc.Layers.Add(new Layer{ Name = name, ParentLayerId = doc.Layers[p].Id });
  }

  // Minimum-volume box over a coarse rotation search (Z yaw, then X/Y tilt).
  static Box FitBox(Point3d[] pts) {
    double best = double.MaxValue; Box bestBox = Box.Unset;
    for (int z = 0; z < 90; z += 3)
    for (int x = -24; x <= 24; x += 2)
    for (int y = -24; y <= 24; y += 2) {
      var pl = Plane.WorldXY;
      pl.Rotate(RhinoMath.ToRadians(z), pl.ZAxis);
      pl.Rotate(RhinoMath.ToRadians(x), pl.XAxis);
      pl.Rotate(RhinoMath.ToRadians(y), pl.YAxis);
      var toPl = Transform.ChangeBasis(Plane.WorldXY, pl);
      var bb = BoundingBox.Empty;
      foreach (var p in pts) { var q = p; q.Transform(toPl); bb.Union(q); }
      double v = bb.Volume;
      if (v < best * 0.995) { best = v; bestBox = new Box(pl, bb); }
    }
    return bestBox;
  }

  public static List<Guid> Run(RhinoDoc doc) {
    var rows = new List<string>();
    int baseParent = doc.Layers.FindByFullPath("BASELINE", -1);
    var move = Transform.Translation(0, YOFF, 0);
    foreach (var layer in doc.Layers.Where(l => l.ParentLayerId == doc.Layers[baseParent].Id && !l.IsDeleted).ToList()) {
      string id = layer.Name;
      var src = doc.Objects.FindByLayer(layer).Select(o => o.Geometry as Mesh).Where(m => m != null).ToList();
      var sw = System.Diagnostics.Stopwatch.StartNew();
      // ---- WELDED
      var welded = new Mesh();
      foreach (var m in src) welded.Append(m);
      welded.TextureCoordinates.Clear();
      welded.Vertices.CombineIdentical(true, true);
      welded.Weld(RhinoMath.ToRadians(30));
      welded.Faces.CullDegenerateFaces();
      welded.Compact();
      welded.Normals.ComputeNormals();
      int wl = Sub(doc, "WELDED", id);
      var wm = welded.DuplicateMesh(); wm.Transform(move);
      doc.Objects.AddMesh(wm, new ObjectAttributes{ LayerIndex = wl });
      long weldMs = sw.ElapsedMilliseconds;

      // ---- REBUILT
      sw.Restart();
      int rl = Sub(doc, "REBUILT", id);
      var smooth = new Mesh(); foreach (var m in src) smooth.Append(m);
      smooth.TextureCoordinates.Clear(); smooth.Vertices.CombineIdentical(true, true); smooth.Weld(Math.PI);
      var pieces = smooth.SplitDisjointPieces();
      var diag = smooth.GetBoundingBox(true).Diagonal.Length;
      var rebuilt = new List<GeometryBase>();
      int skipped = 0; string note = "";
      string strat = Strategy.ContainsKey(id) ? Strategy[id] : "box";
      if (strat == "subd") {
        var qp = new QuadRemeshParameters{ TargetQuadCount = 3000, AdaptiveSize = 50, AdaptiveQuadCount = true, DetectHardEdges = true, PreserveMeshArrayEdgesMode = 0 };
        foreach (var piece in pieces) {
          if (piece.GetBoundingBox(true).Diagonal.Length < diag * 0.02) { skipped++; continue; }
          Mesh q = null;
          try { q = piece.QuadRemesh(qp); } catch (Exception ex) { note += ex.Message + ";"; }
          if (q == null || q.Faces.Count == 0) { skipped++; continue; }
          var sd = SubD.CreateFromMesh(q, SubDCreationOptions.Smooth);
          if (sd != null) rebuilt.Add(sd); else skipped++;
        }
      } else {
        foreach (var piece in pieces) {
          var pts = piece.Vertices.ToPoint3dArray();
          if (piece.GetBoundingBox(true).Diagonal.Length < diag * 0.02) { skipped++; continue; }
          var box = FitBox(pts);
          var brep = box.ToBrep();
          if (strat == "fillet") {
            double r = Math.Min(45.0, 0.22 * Math.Min(box.X.Length, Math.Min(box.Y.Length, box.Z.Length)));
            var edges = Enumerable.Range(0, brep.Edges.Count).ToList();
            var f = Brep.CreateFilletEdges(brep, edges, edges.Select(e => r), edges.Select(e => r), BlendType.Fillet, RailType.RollingBall, doc.ModelAbsoluteTolerance);
            if (f != null && f.Length == 1) brep = f[0]; else note += "fillet failed;";
          }
          rebuilt.Add(brep);
        }
      }
      long rebuildMs = sw.ElapsedMilliseconds;

      // deviation: original welded vertices -> rebuilt geometry
      var targets = new List<Mesh>();
      foreach (var g in rebuilt) {
        if (g is Brep b) { var ms = Mesh.CreateFromBrep(b, MeshingParameters.QualityRenderMesh); if (ms != null) targets.AddRange(ms); }
        if (g is SubD s) targets.Add(Mesh.CreateFromSubD(s, 3));
      }
      var tgt = new Mesh(); foreach (var t in targets) tgt.Append(t);
      var all = smooth.Vertices.ToPoint3dArray();
      var dev = new List<double>();
      int step = Math.Max(1, all.Length / 3000);
      for (int i = 0; i < all.Length; i += step) { var cp = tgt.ClosestPoint(all[i]); dev.Add(cp.DistanceTo(all[i])); }
      dev.Sort();

      Rhino.FileIO.File3dm f3 = new Rhino.FileIO.File3dm(); f3.Settings.ModelUnitSystem = UnitSystem.Millimeters;
      foreach (var g in rebuilt) { var d = g.Duplicate(); d.Transform(move); doc.Objects.Add(d, new ObjectAttributes{ LayerIndex = rl }); if (g is Brep bb3) f3.Objects.AddBrep(bb3); else if (g is SubD ss3) f3.Objects.AddSubD(ss3); }
      f3.Write(OUT + "rebuilt_" + id + ".3dm", 8);
      var f0 = new Rhino.FileIO.File3dm(); f0.Settings.ModelUnitSystem = UnitSystem.Millimeters;
      foreach (var m in src) f0.Objects.AddMesh(m);
      f0.Write(OUT + "baseline_" + id + ".3dm", 8);
      var fw = new Rhino.FileIO.File3dm(); fw.Settings.ModelUnitSystem = UnitSystem.Millimeters; fw.Objects.AddMesh(welded);
      fw.Write(OUT + "welded_" + id + ".3dm", 8);

      int faces = rebuilt.Sum(g => g is Brep b ? b.Faces.Count : (g is SubD s ? s.Faces.Count : 0));
      int solids = rebuilt.Count(g => (g is Brep b && b.IsSolid) || (g is SubD s && s.IsSolid));
      rows.Add(string.Format("{{\"asset\":\"{0}\",\"strategy\":\"{1}\",\"welded_faces\":{2},\"welded_verts\":{3},\"parts_found\":{4},\"parts_rebuilt\":{5},\"parts_skipped\":{6},\"rebuilt_faces\":{7},\"closed_solids\":{8},\"dev_mean_mm\":{9:F1},\"dev_p95_mm\":{10:F1},\"dev_max_mm\":{11:F1},\"weld_ms\":{12},\"rebuild_ms\":{13},\"kb_baseline\":{14},\"kb_welded\":{15},\"kb_rebuilt\":{16},\"note\":\"{17}\"}}",
        id, strat, welded.Faces.Count, welded.Vertices.Count, pieces.Length, rebuilt.Count, skipped, faces, solids,
        dev.Average(), dev[(int)(dev.Count * 0.95)], dev.Last(), weldMs, rebuildMs,
        new FileInfo(OUT + "baseline_" + id + ".3dm").Length / 1024, new FileInfo(OUT + "welded_" + id + ".3dm").Length / 1024,
        new FileInfo(OUT + "rebuilt_" + id + ".3dm").Length / 1024, note.Replace("\"", "'")));
    }
    File.WriteAllText(OUT + "rebuild.json", "[" + string.Join(",\n", rows) + "]");
    return new List<Guid>();
  }
}
