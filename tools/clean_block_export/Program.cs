using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.DocObjects;
using Rhino.FileIO;
using Rhino.Geometry;
using RhinoAlmondBridge;

// CleanBlockExport JOB.json: [{ "id", "script", "block" (3dm to write), "mesh" (json to write), "roles" }]
internal static class Program
{
    static readonly string RhinoSystemDir = System.Environment.GetEnvironmentVariable("RHINO_SYSTEM_DIR")
        ?? Path.Combine(System.Environment.GetFolderPath(System.Environment.SpecialFolder.ProgramFiles), "Rhino 8", "System");

    [STAThread]
    static int Main(string[] args)
    {
        AppDomain.CurrentDomain.AssemblyResolve += (s, e) => {
            string path = Path.Combine(RhinoSystemDir, new AssemblyName(e.Name).Name + ".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        };
        try { return Inside(args[0]); }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Inside(string job)
    {
        int failures = 0;
        using (new Rhino.Runtime.InProcess.RhinoCore(new[] { "/nosplash" }, Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            foreach (var row in JArray.Parse(File.ReadAllText(job)).OfType<JObject>())
            {
                try { Console.WriteLine("OK   " + (string)row["id"] + " " + Export(row) + Check(row)); }
                catch (Exception ex) { failures++; Console.WriteLine("FAIL " + (string)row["id"] + " " + ex); }
                Console.Out.Flush();
            }
        return failures == 0 ? 0 : 1;
    }

    static RhinoDoc NewDoc(UnitSystem units)
    {
        var doc = RhinoDoc.CreateHeadless(null);
        doc.AdjustModelUnitSystem(units, false);
        if (units == UnitSystem.Millimeters) doc.ModelAbsoluteTolerance = 0.01;
        return doc;
    }

    // Build the block with its own placement script, then keep its exploded parts.
    static string Export(JObject row)
    {
        using (var doc = NewDoc(UnitSystem.Millimeters))
        {
            var result = new ScriptExecutor().Execute(File.ReadAllText((string)row["script"]), doc);
            if (result.Status != "success") throw new Exception(result.Status + ": " + result.Message);
            var instance = doc.Objects.OfType<InstanceObject>().Single();
            instance.Explode(true, out RhinoObject[] parts, out ObjectAttributes[] attributes, out Transform[] moves);
            var mesh = new Mesh();
            using (var file = new File3dm())
            {
                file.Settings.ModelUnitSystem = UnitSystem.Millimeters;
                file.Settings.ModelAbsoluteTolerance = doc.ModelAbsoluteTolerance;
                for (int i = 0; i < parts.Length; i++)
                {
                    var g = parts[i].Geometry.Duplicate();
                    if (g is Extrusion x) g = x.ToBrep();
                    g.Transform(moves[i]);
                    if (!g.IsValid) throw new Exception("invalid part " + i);
                    string role = attributes[i].GetUserString("almond:part_role") ?? parts[i].Attributes.GetUserString("almond:part_role");
                    var a = new ObjectAttributes { Name = role.ToLowerInvariant() };
                    a.SetUserString("almond:part_role", role);
                    file.Objects.Add(g, a);
                    foreach (var m in Shade(g)) mesh.Append(m);
                }
                if (!file.Write((string)row["block"], 7)) throw new Exception("could not write the 3dm");
            }
            mesh.Faces.ConvertQuadsToTriangles();
            if (mesh.Normals.Count != mesh.Vertices.Count) mesh.Normals.ComputeNormals();
            File.WriteAllText((string)row["mesh"], JsonConvert.SerializeObject(new {
                v = mesh.Vertices.Select(p => new[] { p.X, p.Y, p.Z }), n = mesh.Normals.Select(p => new[] { p.X, p.Y, p.Z }),
                f = mesh.Faces.Select(f => new[] { f.A, f.B, f.C }) }));
            return parts.Length + " parts " + mesh.Faces.Count + " triangles ";
        }
    }

    static IEnumerable<Mesh> Shade(GeometryBase g)
    {
        if (g is SubD s) return new[] { Mesh.CreateFromSubD(s, s.Faces.Count > 2000 ? 0 : 1) };
        // A preview only: fine enough to read as smooth, light enough for the panel.
        var p = new MeshingParameters { GridAngle = RhinoMath.ToRadians(12), RefineGrid = true, SimplePlanes = true, JaggedSeams = false, MinimumEdgeLength = 0.5 };
        return Mesh.CreateFromBrep((Brep)g, p);
    }

    // What the panel does on Place: read the 3dm, make the block, place it, and recognise it again.
    static string Check(JObject row)
    {
        byte[] bytes = File.ReadAllBytes((string)row["block"]);
        var sizes = new List<string>();
        foreach (var units in new[] { UnitSystem.Millimeters, UnitSystem.Meters, UnitSystem.Inches })
            using (var doc = NewDoc(units))
            {
                var geometry = new List<GeometryBase>(); var attributes = new List<ObjectAttributes>();
                CleanBlockPlacement.Parts(doc, bytes, (JObject)row["roles"], (string)row["id"], -1, geometry, attributes);
                string before = CleanBlockPlacement.Fingerprint(geometry);
                int index = doc.InstanceDefinitions.Add("test", "", Point3d.Origin, geometry, attributes);
                if (index < 0) throw new Exception("block refused in " + units);
                var id = doc.Objects.AddInstanceObject(index, Transform.Translation(5, 7, 0));
                if (id == Guid.Empty) throw new Exception("instance refused in " + units);
                var objects = doc.InstanceDefinitions[index].GetObjects();
                if (CleanBlockPlacement.Fingerprint(objects.Select(o => o.Geometry)) != before) throw new Exception("fingerprint changed in " + units);
                string saved = Path.GetTempFileName() + ".3dm";
                try
                {
                    // a saved and reopened drawing must still recognise the block it holds
                    if (!doc.WriteFile(saved, new FileWriteOptions())) throw new Exception("could not save in " + units);
                    using (var again = RhinoDoc.OpenHeadless(saved))
                        if (CleanBlockPlacement.Fingerprint(again.InstanceDefinitions.Find("test").GetObjects().Select(o => o.Geometry)) != before)
                            throw new Exception("fingerprint changed after saving in " + units);
                }
                finally { File.Delete(saved); }
                geometry[0].Translate(new Vector3d(0.001, 0, 0));
                if (CleanBlockPlacement.Fingerprint(geometry) == before) throw new Exception("an edited part was not noticed");
                var box = BoundingBox.Empty;
                foreach (var o in objects) box.Union(o.Geometry.GetBoundingBox(true));
                double k = RhinoMath.UnitScale(units, UnitSystem.Millimeters);
                sizes.Add(string.Join("x", new[] { box.Max.X - box.Min.X, box.Max.Y - box.Min.Y, box.Max.Z - box.Min.Z }.Select(v => (v * k).ToString("F0"))));
                if (objects.Any(o => !doc.Layers[o.Attributes.LayerIndex].FullPath.StartsWith("ALMOND-PARTS::"))) throw new Exception("part off its role layer");
            }
        if (sizes.Distinct().Count() != 1) throw new Exception("size differs by units: " + string.Join(" ", sizes));
        return sizes[0] + " mm";
    }
}
