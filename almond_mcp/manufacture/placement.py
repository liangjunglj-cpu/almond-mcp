"""Where the manufacture previews go in the Rhino document, shared by print_3d and laser_cut.

Each preview has its own side of the model, so the two never land on each other: the 3D print stands to the
right of the model (+x), the laser boards and sheets in front of it (-y). Inside Rhino the bake scripts then move
the preview further along its side until it is clear of everything already there: an earlier preview, other
models, the other manufacture preview. Objects whose box overlaps the model's own box (its furniture, the site
around it) are not obstacles, or a model on a site would be pushed off for ever.
"""

# C# members spliced into the bake scripts' class (needs System.Linq, Rhino.Geometry, Rhino.DocObjects).
CLEAR_OF_CS = r"""
    static bool OverlapXY(BoundingBox a, BoundingBox b, double margin)
    {
        return a.Min.X < b.Max.X + margin && b.Min.X < a.Max.X + margin
            && a.Min.Y < b.Max.Y + margin && b.Min.Y < a.Max.Y + margin;
    }

    // How far to move a footprint along +x (dir > 0) or -y (dir < 0) so it overlaps nothing in the document but
    // the model and what surrounds it, with a margin. All in model units.
    static Vector3d ClearOf(RhinoDoc doc, BoundingBox model, BoundingBox footprint, int dir, double margin)
    {
        if (!footprint.IsValid) return Vector3d.Zero;
        var every = new ObjectEnumeratorSettings { NormalObjects = true, LockedObjects = true, HiddenObjects = true,
                                                   DeletedObjects = false, IncludeLights = false, IncludeGrips = false,
                                                   VisibleFilter = false };
        var boxes = new List<BoundingBox>();
        foreach (var o in doc.Objects.GetObjectList(every))
        {
            if (o.Geometry == null) continue;
            var b = o.Geometry.GetBoundingBox(true);
            if (!b.IsValid || (model.IsValid && OverlapXY(b, model, 0.0))) continue;
            boxes.Add(b);
        }
        var shift = Vector3d.Zero;
        for (int i = 0; i < 400; i++)
        {
            var f = footprint;
            f.Transform(Transform.Translation(shift));
            double push = 0.0;
            foreach (var b in boxes)
            {
                if (!OverlapXY(b, f, margin)) continue;
                push = Math.Max(push, dir > 0 ? b.Max.X + margin - f.Min.X : f.Max.Y - (b.Min.Y - margin));
            }
            if (push <= 1e-9) break;
            shift += (dir > 0 ? Vector3d.XAxis : -Vector3d.YAxis) * push;
        }
        return shift;
    }
"""


def box_cs(bbox_mm, unit: str = "k") -> str:
    """A model-unit BoundingBox from six millimetre values, as a C# expression (``unit``: the C# variable that
    turns millimetres into model units)."""
    x0, y0, z0, x1, y1, z1 = (float(v) for v in bbox_mm)
    if x1 < x0 or y1 < y0:
        return "BoundingBox.Empty"
    return (f"new BoundingBox(new Point3d({x0!r} * {unit}, {y0!r} * {unit}, {z0!r} * {unit}), "
            f"new Point3d({x1!r} * {unit}, {y1!r} * {unit}, {z1!r} * {unit}))")
