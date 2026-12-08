using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.Display;
// Make2D straight from block instances, keeping each part's source layer, then capture images.
public static class S {
  const string OUT = @"__OUT__";
  static System.Drawing.Color Col(string role) {
    switch (role) { case "TOP": case "SEAT": return System.Drawing.Color.FromArgb(200,40,40);
      case "LEG": case "REAR_LEG": return System.Drawing.Color.FromArgb(30,90,200);
      case "RAIL": return System.Drawing.Color.FromArgb(20,140,60);
      default: return System.Drawing.Color.FromArgb(160,90,0); }
  }
  public static List<Guid> Run(RhinoDoc doc) {
    var rows = new List<string>();
    int root = doc.Layers.FindByFullPath("MAKE2D", -1);
    double yb = -36000;
    foreach (var io in doc.Objects.FindByLayer(doc.Layers[doc.Layers.FindByFullPath("ALMOND-BLOCK::gen-dining-chair-1", -1)])
                       .Concat(doc.Objects.FindByLayer(doc.Layers[doc.Layers.FindByFullPath("ALMOND-BLOCK::gen-dining-table-rect-1", -1)]))
                       .OfType<InstanceObject>()) {
      var parts = new List<Tuple<GeometryBase, Transform, string>>();
      // Explode(true) recurses through nested blocks and returns world transforms
      io.Explode(true, out RhinoObject[] pieces, out ObjectAttributes[] attrs, out Transform[] xforms);
      for (int i = 0; i < pieces.Length; i++) parts.Add(Tuple.Create(pieces[i].Geometry, xforms[i], doc.Layers[attrs[i].LayerIndex].Name));
      var bb = BoundingBox.Empty; foreach (var p in parts) { var g = p.Item1.Duplicate(); g.Transform(p.Item2); bb.Union(g.GetBoundingBox(true)); }
      var dir = new Vector3d(-1, 1, -1); dir.Unitize();
      var vp = new ViewportInfo(); vp.ChangeToParallelProjection(true);
      vp.SetCameraLocation(bb.Center - dir * 20000); vp.SetCameraDirection(dir);
      vp.SetCameraUp(Vector3d.CrossProduct(Vector3d.CrossProduct(dir, Vector3d.ZAxis), dir));
      vp.DollyExtents(bb, 1.1);
      var hp = new HiddenLineDrawingParameters{ AbsoluteTolerance = doc.ModelAbsoluteTolerance, IncludeTangentEdges = false, IncludeHiddenCurves = false };
      hp.SetViewport(vp);
      foreach (var p in parts) hp.AddGeometry(p.Item1, p.Item2, p.Item3);
      var hld = HiddenLineDrawing.Compute(hp, true);
      var flatten = Transform.PlanarProjection(Plane.WorldXY);
      var pb = hld.BoundingBox(true);
      var place = Transform.Translation(new Vector3d(bb.Min.X - pb.Min.X, yb - pb.Min.Y, 0));
      int n = 0; var roles = new Dictionary<string,int>();
      foreach (var seg in hld.Segments) {
        if (seg?.ParentCurve == null || seg.SegmentVisibility != HiddenLineDrawingSegment.Visibility.Visible) continue;
        string role = seg.ParentCurve.SourceObject?.Tag as string ?? "?";
        var c = seg.CurveGeometry.DuplicateCurve(); c.Transform(flatten); c.Transform(place);
        string path = "MAKE2D::BLOCKS::" + role;
        int li = doc.Layers.FindByFullPath(path, -1);
        if (li < 0) {
          int bl = doc.Layers.FindByFullPath("MAKE2D::BLOCKS", -1);
          if (bl < 0) bl = doc.Layers.Add(new Layer{ Name = "BLOCKS", ParentLayerId = doc.Layers[root].Id });
          li = doc.Layers.Add(new Layer{ Name = role, ParentLayerId = doc.Layers[bl].Id, Color = Col(role), PlotWeight = (role == "TOP" || role == "SEAT") ? 0.35 : 0.18 });
        }
        doc.Objects.AddCurve(c, new ObjectAttributes{ LayerIndex = li });
        n++; roles[role] = roles.ContainsKey(role) ? roles[role] + 1 : 1;
      }
      rows.Add(string.Format("{{\"instance\":\"{0}\",\"parts\":{1},\"segments\":{2},\"by_layer\":\"{3}\"}}", io.Attributes.Name, parts.Count, n, string.Join(" ", roles.Select(k => k.Key + "=" + k.Value))));
    }
    File.WriteAllText(OUT + "block_make2d.json", string.Join("\n", rows));
    // captures
    Directory.CreateDirectory(OUT + "img");
    var top = doc.Views.Find("Top", false); doc.Views.ActiveView = top;
    var m2 = BoundingBox.Empty;
    foreach (var l in doc.Layers.Where(l => l.FullPath.StartsWith("MAKE2D::BLOCKS::"))) foreach (var o in doc.Objects.FindByLayer(l)) m2.Union(o.Geometry.GetBoundingBox(true));
    m2.Inflate(150); top.ActiveViewport.ZoomBoundingBox(m2); top.Redraw();
    using (var bmp = top.CaptureToBitmap(new System.Drawing.Size(1400, 600))) bmp.Save(OUT + "img\\block_make2d.png");
    var per = doc.Views.Find("Perspective", false); doc.Views.ActiveView = per;
    var tech = DisplayModeDescription.FindByName("Technical"); if (tech != null) per.ActiveViewport.DisplayMode = tech;
    var bb3 = BoundingBox.Empty;
    foreach (var l in doc.Layers.Where(l => l.FullPath.StartsWith("ALMOND-BLOCK::") && l.FullPath.Split(new[]{"::"}, StringSplitOptions.None).Length == 2))
      foreach (var o in doc.Objects.FindByLayer(l)) bb3.Union(o.Geometry.GetBoundingBox(true));
    bb3.Inflate(200);
    var dir3 = new Vector3d(-1, 1, -0.8); dir3.Unitize();
    per.ActiveViewport.SetCameraLocations(bb3.Center, bb3.Center - dir3 * 20000);
    per.ActiveViewport.ZoomBoundingBox(bb3); per.Redraw();
    using (var bmp = per.CaptureToBitmap(new System.Drawing.Size(1400, 700))) bmp.Save(OUT + "img\\block_3d.png");
    return new List<Guid>();
  }
}
