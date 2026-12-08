using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
public static class S {
  const string OUT = @"__OUT__";
  const string VAR = "__VAR__";      // parent layer holding one sub-layer per asset
  const double YBAND = __YBAND__;     // where to draw this variant's 2D output
  public static List<Guid> Run(RhinoDoc doc) {
    var views = new[]{
      new object[]{"top",   new Vector3d(0,0,-1), new Vector3d(0,1,0)},
      new object[]{"front", new Vector3d(0,1,0),  new Vector3d(0,0,1)},
      new object[]{"right", new Vector3d(-1,0,0), new Vector3d(0,0,1)},
      new object[]{"axon",  new Vector3d(-1,1,-1),new Vector3d(0,0,1)} };
    int parent = doc.Layers.FindByFullPath(VAR, -1);
    var rows = new List<string>();
    int outRoot = doc.Layers.FindByFullPath("MAKE2D", -1);
    if (outRoot < 0) outRoot = doc.Layers.Add("MAKE2D", System.Drawing.Color.Black);
    var vl = new Layer{ Name = VAR, ParentLayerId = doc.Layers[outRoot].Id };
    int outVar = doc.Layers.FindByFullPath("MAKE2D::" + VAR, -1);
    if (outVar < 0) outVar = doc.Layers.Add(vl);
    foreach (var layer in doc.Layers.Where(l => l.ParentLayerId == doc.Layers[parent].Id && !l.IsDeleted)) {
      var objs = new List<RhinoObject>();
      foreach (var lay in doc.Layers.Where(l => !l.IsDeleted && (l.Index == layer.Index || l.IsChildOf(layer))))
        objs.AddRange(doc.Objects.FindByLayer(lay));
      var bb = BoundingBox.Empty; foreach (var o in objs) bb.Union(o.Geometry.GetBoundingBox(true));
      int vi = 0;
      foreach (var v in views) {
        string vname = (string)v[0]; var dir = (Vector3d)v[1]; dir.Unitize(); var up = (Vector3d)v[2];
        var vp = new ViewportInfo();
        vp.ChangeToParallelProjection(true);
        vp.SetCameraLocation(bb.Center - dir * 20000);
        vp.SetCameraDirection(dir);
        vp.SetCameraUp(Vector3d.CrossProduct(Vector3d.CrossProduct(dir, up), dir));
        vp.DollyExtents(bb, 1.1);
        var p = new HiddenLineDrawingParameters{ AbsoluteTolerance = doc.ModelAbsoluteTolerance, IncludeTangentEdges = false, IncludeHiddenCurves = false };
        p.SetViewport(vp);
        foreach (var o in objs) { GeometryBase g = o.Geometry; if (g is SubD sd) g = sd.ToBrep(SubDToBrepOptions.Default); p.AddGeometry(g, Transform.Identity, o.Id); }
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var hld = HiddenLineDrawing.Compute(p, true);
        sw.Stop();
        if (hld == null) { rows.Add("{\"asset\":\"" + layer.Name + "\",\"view\":\"" + vname + "\",\"error\":\"hld null\"}"); continue; }
        var flatten = Transform.PlanarProjection(Plane.WorldXY);
        var pb = hld.BoundingBox(true);
        var place = Transform.Translation(new Vector3d(bb.Min.X - pb.Min.X + vi * 0, YBAND - vi * 2600 - pb.Min.Y, 0));
        var vis = new List<Curve>();
        var bytype = new Dictionary<string,int>();
        foreach (var seg in hld.Segments) {
          if (seg == null || seg.ParentCurve == null || seg.SegmentVisibility != HiddenLineDrawingSegment.Visibility.Visible) continue;
          if (seg.ParentCurve.SilhouetteType == SilhouetteType.None && seg.ParentCurve.SourceObject == null) continue;
          var c = seg.CurveGeometry.DuplicateCurve(); c.Transform(flatten); c.Transform(place);
          vis.Add(c);
          string k = seg.ParentCurve.SilhouetteType.ToString();
          bytype[k] = bytype.ContainsKey(k) ? bytype[k] + 1 : 1;
        }
        double total = vis.Sum(c => c.GetLength());
        int shortSeg = vis.Count(c => c.GetLength() < 2.0);
        var joined = Curve.JoinCurves(vis, 0.01);
        int cps = 0; foreach (var c in vis) { var nc = c.ToNurbsCurve(); if (nc != null) cps += nc.Points.Count; }
        var vlay = new Layer{ Name = layer.Name + "_" + vname, ParentLayerId = doc.Layers[outVar].Id };
        int li = doc.Layers.Add(vlay);
        var attr = new ObjectAttributes{ LayerIndex = li };
        foreach (var c in joined) doc.Objects.AddCurve(c, attr);
        rows.Add(string.Format("{{\"variant\":\"{0}\",\"asset\":\"{1}\",\"view\":\"{2}\",\"visible_segments\":{3},\"joined_curves\":{4},\"short_lt2mm\":{5},\"total_len_mm\":{6:F0},\"control_points\":{7},\"ms\":{8},\"by_type\":\"{9}\"}}",
          VAR, layer.Name, vname, vis.Count, joined.Length, shortSeg, total, cps, sw.ElapsedMilliseconds,
          string.Join(" ", bytype.Select(kv => kv.Key + "=" + kv.Value))));
        vi++;
      }
    }
    File.WriteAllText(OUT + "make2d_" + VAR + ".json", "[" + string.Join(",\n", rows) + "]");
    return new List<Guid>();
  }
}
