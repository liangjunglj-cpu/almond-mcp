using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.Commands;
using Rhino.DocObjects;
using Rhino.Input;
using Rhino.Input.Custom;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// What the manufacture commands (AlmondLaserCut, AlmondPrint3D) share: running one job of the
    /// out-of-process engine inside the command, and the report on the command line.
    /// </summary>
    internal static class ManufactureJob
    {
        /// <summary>
        /// The whole job, on the calling (UI) thread: the engine process prepares, its scripts run in
        /// <paramref name="doc"/>. The message loop is pumped while waiting, and Esc cancels.
        /// Returns the engine's reply; never throws.
        /// </summary>
        internal static JObject Run(string subcommand, string name, RhinoDoc doc, JObject request, Action<string> log)
        {
            bool escape = false, started = false, told = false;
            var waited = Stopwatch.StartNew();
            EventHandler onEscape = (sender, e) => escape = true;
            RhinoApp.EscapeKeyPressed += onEscape;
            try
            {
                return ManufactureEngine.Run(subcommand, name, request,
                    (script, what) =>
                    {
                        started = true;
                        if (what.Length > 0) log("  " + what + " ...");
                        return RunScript(script, doc);
                    },
                    () =>
                    {
                        RhinoApp.Wait();
                        if (!started && !told && waited.ElapsedMilliseconds > 6000)
                        {
                            told = true;
                            log("  Starting Almond's engine (the first run downloads it, which can take a minute) ...");
                        }
                    },
                    () => escape, 300000);
            }
            catch (Exception ex) { return new JObject { ["status"] = "error", ["message"] = ex.Message }; }
            finally { RhinoApp.EscapeKeyPressed -= onEscape; }
        }

        /// <summary>
        /// The objects to make: what is selected when the command starts, or what is then picked. Objects
        /// carrying one of <paramref name="ownTags"/> (an earlier result of these tools) cannot be picked.
        /// </summary>
        internal static List<Guid> Select(string prompt, string[] ownTags, out Result result)
        {
            using (var get = new GetObject())
            {
                get.SetCommandPrompt(prompt);
                // meshes, SubDs and blocks are accepted everywhere, so that the report can say why one is left out
                get.GeometryFilter = ObjectType.Brep | ObjectType.Extrusion | ObjectType.Surface | ObjectType.Mesh |
                                     ObjectType.SubD | ObjectType.InstanceReference;
                get.SetCustomGeometryFilter((obj, geometry, index) =>
                    obj == null || ownTags.All(tag => string.IsNullOrEmpty(obj.Attributes.GetUserString(tag))));
                get.SubObjectSelect = false;
                get.GroupSelect = true;
                get.GetMultiple(1, 0);
                result = get.CommandResult();
                if (result != Result.Success) return new List<Guid>();
                return get.Objects().Select(r => r.ObjectId).Distinct().ToList();
            }
        }

        /// <summary>
        /// Compile and run one engine script in the document. Unlike <see cref="ScriptExecutor.Execute"/>
        /// this is inside a running command, so Rhino's own undo record for the command covers it.
        /// </summary>
        internal static JObject RunScript(string code, RhinoDoc doc)
        {
            MethodInfo run;
            try
            {
                var assembly = new ScriptExecutor().CompileScript(code);
                run = assembly.GetTypes().Select(t => t.GetMethod("Run", BindingFlags.Public | BindingFlags.Static))
                              .FirstOrDefault(m => m != null);
            }
            catch (Exception ex) { return new JObject { ["status"] = "compile_error", ["message"] = ex.Message }; }
            if (run == null) return new JObject { ["status"] = "error", ["message"] = "The script has no Run(RhinoDoc) method." };
            try { run.Invoke(null, new object[] { doc }); }
            catch (TargetInvocationException ex)
            {
                return new JObject { ["status"] = "runtime_error", ["message"] = (ex.InnerException ?? ex).Message };
            }
            catch (Exception ex) { return new JObject { ["status"] = "runtime_error", ["message"] = ex.Message }; }
            return new JObject { ["status"] = "success" };
        }

        internal static void AddFlags(List<string> lines, JArray flags)
        {
            if (flags.Count == 0) return;
            lines.Add("Needs attention (" + flags.Count + "):");
            foreach (var flag in flags)
            {
                string part = (string)flag["part"];
                lines.Add("  " + ((string)flag["object"] ?? "object") + (string.IsNullOrEmpty(part) ? "" : " (" + part + ")") +
                          ": " + (string)flag["fix"]);
            }
        }

        internal static string Text(double value) => value.ToString("0.###", CultureInfo.InvariantCulture);
    }

    /// <summary>
    /// Rhino command: AlmondManufacture. The way in to making the model: opens the Manufacture
    /// workspace of the Almond panel (laser cut and 3D print, with their settings). In a macro
    /// (-AlmondManufacture), or when the panel cannot open, it asks on the command line whether to
    /// laser cut or to 3D print, and runs AlmondLaserCut or AlmondPrint3D on the selection.
    /// </summary>
    [CommandStyle(Style.ScriptRunner)]
    public sealed class AlmondManufactureCommand : Command
    {
        public override string EnglishName => "AlmondManufacture";

        protected override Result RunCommand(RhinoDoc doc, RunMode mode)
        {
            if (mode == RunMode.Interactive)
            {
                try
                {
                    AlmondLibraryCommand.OpenPanel(doc, "manufacture");
                    RhinoApp.WriteLine("Almond Manufacture: laser-cut sheets and a 3D-print preview of the selected objects, with the settings " +
                                       "in the Almond panel. AlmondLaserCut and AlmondPrint3D are the same tools on the command line.");
                    return Result.Success;
                }
                catch (Exception ex) { RhinoApp.WriteLine("Almond Manufacture: the panel could not open ({0}).", ex.Message); }
            }
            using (var get = new GetOption())
            {
                get.SetCommandPrompt("Make the selected objects by");
                int laser = get.AddOption("LaserCut");
                int print = get.AddOption("Print3D");
                if (get.Get() != GetResult.Option) return get.CommandResult() == Result.Success ? Result.Cancel : get.CommandResult();
                int picked = get.OptionIndex();
                if (picked != laser && picked != print) return Result.Cancel;
                return RhinoApp.RunScript(picked == laser ? "_AlmondLaserCut" : "_AlmondPrint3D", true) ? Result.Success : Result.Failure;
            }
        }
    }
}
