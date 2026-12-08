using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.Display;
public static class S {
  const string OUT = @"__OUT__img\";
  static BoundingBox LayerBox(RhinoDoc doc, string path) {
    var bb = BoundingBox.Empty; int li = doc.Layers.FindByFullPath(path, -1);
    if (li < 0) return bb;
    foreach (var o in doc.Objects.FindByLayer(doc.Layers[li])) bb.Union(o.Geometry.GetBoundingBox(true));
    return bb;
  }
  static void Shot(RhinoView view, BoundingBox bb, string file, int w, int h) {
    var b = bb; b.Inflate(bb.Diagonal.Length * 0.04);
    view.ActiveViewport.ZoomBoundingBox(b);
    view.Redraw();
    using (var bmp = view.CaptureToBitmap(new System.Drawing.Size(w, h))) bmp.Save(OUT + file, System.Drawing.Imaging.ImageFormat.Png);
  }
  public static List<Guid> Run(RhinoDoc doc) {
    Directory.CreateDirectory(OUT);
    var ids = new[]{"gen-dining-table-rect-1","gen-dining-chair-1","gen-sofa-3-seat-1","gen-lounge-chair-bent-plywood-1"};
    int wl = doc.Layers.FindByFullPath("WELDED", -1); if (wl >= 0) { doc.Layers[wl].IsVisible = false; }
    // 2D: Top view, Pen mode
    var top = doc.Views.Find("Top", false);
    doc.Views.ActiveView = top;
    var pen = DisplayModeDescription.FindByName("Pen");
    if (pen != null) top.ActiveViewport.DisplayMode = pen;
    foreach (var id in ids)
      foreach (var v in new[]{"BASELINE","WELDED","REBUILT"})
        foreach (var view in new[]{"axon","front"}) {
          var bb = LayerBox(doc, "MAKE2D::" + v + "::" + id + "_" + view);
          if (bb.IsValid) Shot(top, bb, "m2d_" + id + "_" + v + "_" + view + ".png", 900, 700);
        }
    // 3D: Perspective, Shaded; baseline (y=0) vs rebuilt (y=+2500)
    var per = doc.Views.Find("Perspective", false);
    doc.Views.ActiveView = per;
    var shaded = DisplayModeDescription.FindByName("Shaded");
    if (shaded != null) per.ActiveViewport.DisplayMode = shaded;
    foreach (var id in ids) {
      var bb = LayerBox(doc, "BASELINE::" + id); bb.Union(LayerBox(doc, "REBUILT::" + id));
      var vp = per.ActiveViewport;
      vp.ChangeToParallelProjection(true);
      var dir = new Vector3d(-1, 1, -0.8); dir.Unitize();
      vp.SetCameraLocations(bb.Center, bb.Center - dir * 20000);
      Shot(per, bb, "3d_" + id + ".png", 1200, 700);
    }
    if (wl >= 0) doc.Layers[wl].IsVisible = true;
    return new List<Guid>();
  }
}
