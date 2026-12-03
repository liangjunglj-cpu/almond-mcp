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
    /// Rhino command: AlmondLaserCut. Select solids, press Enter: the model becomes laser-cut
    /// sheets (flat parts in the real sheet thickness, labelled and nested) on ALMOND-LASER layers
    /// and as DXF and SVG files, with every decision and every flagged part listed on the command
    /// line. The same preparation as the prepare_laser_cut MCP tool (docs/laser-cut.md), run through
    /// <see cref="LaserCutEngine"/>, so it needs no MCP client. One Undo removes the result.
    /// </summary>
    public sealed class AlmondLaserCutCommand : Command
    {
        public override string EnglishName => "AlmondLaserCut";

        /// <summary>What the command line asks for; the limits are those of laser_cut.options.</summary>
        internal sealed class Job
        {
            public double Thickness = 3.0, Scale = 1.0, SheetWidth = 600.0, SheetHeight = 300.0, Spacing = 2.0, Kerf = 0.0;
            public bool Hinges = true, Marks = true, Assembly = true;

            public JObject Request(IEnumerable<Guid> ids) => new JObject
            {
                ["guids"] = new JArray(ids.Select(id => id.ToString())),
                ["thickness_mm"] = Thickness, ["scale"] = Scale,
                ["sheet_width_mm"] = SheetWidth, ["sheet_height_mm"] = SheetHeight,
                ["spacing_mm"] = Spacing, ["kerf_mm"] = Kerf,
                ["living_hinges"] = Hinges, ["engrave_marks"] = Marks, ["assembly_preview"] = Assembly,
                ["replace"] = true,
            };
        }

        protected override Result RunCommand(RhinoDoc doc, RunMode mode)
        {
            List<Guid> ids;
            using (var get = new GetObject())
            {
                get.SetCommandPrompt("Select solids to prepare for laser cutting");
                // meshes, SubDs and blocks are accepted so that the report can say why they are not cut
                get.GeometryFilter = ObjectType.Brep | ObjectType.Extrusion | ObjectType.Surface | ObjectType.Mesh |
                                     ObjectType.SubD | ObjectType.InstanceReference;
                get.SetCustomGeometryFilter((obj, geometry, index) =>
                    obj == null || string.IsNullOrEmpty(obj.Attributes.GetUserString("almond:laser")));   // not our own sheets
                get.SubObjectSelect = false;
                get.GroupSelect = true;
                get.GetMultiple(1, 0);
                if (get.CommandResult() != Result.Success) return get.CommandResult();
                ids = get.Objects().Select(r => r.ObjectId).Distinct().ToList();
            }
            if (ids.Count == 0) return Result.Nothing;

            var job = Load();
            var result = Ask(job);
            if (result != Result.Success) return result;
            Save(job);

            RhinoApp.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Almond laser cut: preparing {0} object{1} in {2} mm sheet at 1:{3}. Esc cancels.",
                ids.Count, ids.Count == 1 ? "" : "s", Text(job.Thickness), Text(job.Scale)));
            JObject reply = Prepare(doc, ids, job, RhinoApp.WriteLine);
            return Report(doc, reply);
        }

        // --- the command line ---------------------------------------------------------------

        private static Result Ask(Job job)
        {
            var thickness = new OptionDouble(job.Thickness, 0.2, 50.0);
            var scale = new OptionDouble(job.Scale, 0.01, 10000.0);
            var width = new OptionDouble(job.SheetWidth, 20.0, 10000.0);
            var height = new OptionDouble(job.SheetHeight, 20.0, 10000.0);
            var spacing = new OptionDouble(job.Spacing, 0.0, 100.0);
            var kerf = new OptionDouble(job.Kerf, 0.0, 2.0);
            var hinges = new OptionToggle(job.Hinges, "No", "Yes");
            var marks = new OptionToggle(job.Marks, "No", "Yes");
            var assembly = new OptionToggle(job.Assembly, "No", "Yes");
            using (var get = new GetOption())
            {
                get.SetCommandPrompt("Laser-cut settings in millimetres. Press Enter to make the sheets");
                get.AcceptNothing(true);
                get.AddOptionDouble("Thickness", ref thickness, "Sheet thickness in mm");
                get.AddOptionDouble("Scale", ref scale, "Model scale 1 to (100 makes a 1:100 model; 1 cuts at the size drawn)");
                get.AddOptionDouble("SheetWidth", ref width, "Sheet width in mm");
                get.AddOptionDouble("SheetHeight", ref height, "Sheet height in mm");
                get.AddOptionDouble("Spacing", ref spacing, "Gap between parts in mm");
                get.AddOptionDouble("Kerf", ref kerf, "Laser kerf in mm");
                get.AddOptionToggle("Hinges", ref hinges);
                get.AddOptionToggle("Marks", ref marks);
                get.AddOptionToggle("Assembly", ref assembly);
                while (true)
                {
                    var answer = get.Get();
                    if (answer == GetResult.Option) continue;
                    if (answer == GetResult.Nothing) break;
                    return get.CommandResult() == Result.Success ? Result.Cancel : get.CommandResult();
                }
            }
            job.Thickness = thickness.CurrentValue; job.Scale = scale.CurrentValue;
            job.SheetWidth = width.CurrentValue; job.SheetHeight = height.CurrentValue;
            job.Spacing = spacing.CurrentValue; job.Kerf = kerf.CurrentValue;
            job.Hinges = hinges.CurrentValue; job.Marks = marks.CurrentValue; job.Assembly = assembly.CurrentValue;
            return Result.Success;
        }

        // the last settings used come back as the defaults of the next run
        private Job Load()
        {
            var job = new Job();
            try
            {
                job.Thickness = Clamp(Settings.GetDouble("Thickness", job.Thickness), 0.2, 50.0);
                job.Scale = Clamp(Settings.GetDouble("Scale", job.Scale), 0.01, 10000.0);
                job.SheetWidth = Clamp(Settings.GetDouble("SheetWidth", job.SheetWidth), 20.0, 10000.0);
                job.SheetHeight = Clamp(Settings.GetDouble("SheetHeight", job.SheetHeight), 20.0, 10000.0);
                job.Spacing = Clamp(Settings.GetDouble("Spacing", job.Spacing), 0.0, 100.0);
                job.Kerf = Clamp(Settings.GetDouble("Kerf", job.Kerf), 0.0, 2.0);
                job.Hinges = Settings.GetBool("Hinges", job.Hinges);
                job.Marks = Settings.GetBool("Marks", job.Marks);
                job.Assembly = Settings.GetBool("Assembly", job.Assembly);
            }
            catch { return new Job(); }
            return job;
        }

        private void Save(Job job)
        {
            try
            {
                Settings.SetDouble("Thickness", job.Thickness); Settings.SetDouble("Scale", job.Scale);
                Settings.SetDouble("SheetWidth", job.SheetWidth); Settings.SetDouble("SheetHeight", job.SheetHeight);
                Settings.SetDouble("Spacing", job.Spacing); Settings.SetDouble("Kerf", job.Kerf);
                Settings.SetBool("Hinges", job.Hinges); Settings.SetBool("Marks", job.Marks);
                Settings.SetBool("Assembly", job.Assembly);
            }
            catch { /* the run does not depend on remembering */ }
        }

        private static double Clamp(double value, double low, double high) =>
            double.IsNaN(value) ? low : Math.Max(low, Math.Min(high, value));

        // --- the run ------------------------------------------------------------------------

        /// <summary>
        /// The whole job for these objects, on the calling (UI) thread: the engine process prepares,
        /// its scripts run in <paramref name="doc"/>. The message loop is pumped while waiting, and
        /// Esc cancels. Returns the engine's reply; never throws.
        /// </summary>
        internal static JObject Prepare(RhinoDoc doc, IEnumerable<Guid> ids, Job job, Action<string> log)
        {
            bool escape = false, started = false, told = false;
            var waited = Stopwatch.StartNew();
            EventHandler onEscape = (sender, e) => escape = true;
            RhinoApp.EscapeKeyPressed += onEscape;
            try
            {
                return LaserCutEngine.Run(job.Request(ids),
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

        // --- the report ---------------------------------------------------------------------

        private static Result Report(RhinoDoc doc, JObject reply)
        {
            foreach (string line in ReportLines(reply)) RhinoApp.WriteLine(line);
            string status = (string)reply["status"];
            if (status == "cancelled") return Result.Cancel;
            if (status != "success") return Result.Failure;
            doc.Views.Redraw();
            return Result.Success;
        }

        /// <summary>The reply as command-line text: decisions, what needs attention, sheets, files.</summary>
        internal static List<string> ReportLines(JObject reply)
        {
            var lines = new List<string>();
            string status = (string)reply["status"];
            if (status == "cancelled") { lines.Add("Almond laser cut: cancelled. Nothing was added."); return lines; }
            var flags = reply["flags"] as JArray ?? new JArray();
            if (status != "success")
            {
                lines.Add("Almond laser cut: " + ((string)reply["message"] ?? "the engine returned no result."));
                AddFlags(lines, flags);
                AddScaleHint(lines, reply);
                if (reply["files"] is JArray written && written.Count > 0)
                    lines.Add("The sheet files were written before this failed: " + (string)reply["report"]);
                return lines;
            }
            var decisions = reply["decisions"] as JArray ?? new JArray();
            if (decisions.Count > 0) lines.Add("Almond laser cut, what was decided:");
            foreach (var decision in decisions) lines.Add("  " + (string)decision);
            if (reply["truncated"] != null) lines.Add("  ... " + (string)reply["truncated"]);
            AddFlags(lines, flags);
            AddScaleHint(lines, reply);
            var sheets = reply["sheets"] as JArray ?? new JArray();
            foreach (var sheet in sheets)
            {
                var size = sheet["size_mm"] as JArray;
                lines.Add(string.Format(CultureInfo.InvariantCulture, "  {0} sheet {1}{2}, {3} x {4} mm, {5:0}% used: {6}",
                    (string)sheet["material"], (int?)sheet["sheet"] ?? 0, (bool?)sheet["oversize"] == true ? " (larger than the sheet)" : "",
                    Text((double?)size?[0] ?? 0), Text((double?)size?[1] ?? 0), 100.0 * ((double?)sheet["used"] ?? 0),
                    string.Join(" ", (sheet["parts"] as JArray ?? new JArray()).Select(p => (string)p))));
            }
            if (reply["folder"] != null) lines.Add("DXF and SVG files, in millimetres: " + (string)reply["folder"]);
            int parts = (int?)reply["parts"] ?? 0, pieces = (int?)reply["pieces_to_cut"] ?? 0;
            lines.Add(string.Format(CultureInfo.InvariantCulture,
                "Almond laser cut: {0} part{1}, {2} piece{3} to cut, on {4} sheet{5} at {6}{7}. Red is cut, blue and green are scored. " +
                "The sheets are in front of the model on ALMOND-LASER layers; Undo removes them.",
                parts, parts == 1 ? "" : "s", pieces, pieces == 1 ? "" : "s", sheets.Count, sheets.Count == 1 ? "" : "s",
                (string)reply["scale"] ?? "1:1", flags.Count > 0 ? ", " + flags.Count + " flagged above" : ""));
            return lines;
        }

        private static void AddFlags(List<string> lines, JArray flags)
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

        private static void AddScaleHint(List<string> lines, JObject reply)
        {
            if (reply["scale_hint"] == null || reply["scale_hint"].Type == JTokenType.Null) return;
            lines.Add("Most solids are far thicker than the sheet. If the model is drawn at full size, run again and set Scale " +
                      "(Scale=100 for a 1:100 model).");
        }

        private static string Text(double value) => value.ToString("0.###", CultureInfo.InvariantCulture);
    }
}
