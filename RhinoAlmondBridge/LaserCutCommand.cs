using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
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
    /// line, and a printable cut list (cut_list.html) with a label per sheet and the suggested laser
    /// settings. The same preparation as the prepare_laser_cut MCP tool (docs/laser-cut.md), run through
    /// <see cref="ManufactureEngine"/>, so it needs no MCP client. One Undo removes the result.
    /// </summary>
    public sealed class AlmondLaserCutCommand : Command
    {
        public override string EnglishName => "AlmondLaserCut";

        /// <summary>What the command line asks for; the limits are those of laser_cut.options.</summary>
        internal sealed class Job
        {
            /// <summary>The material types of laser_cut.MATERIAL_TYPES, as the command line shows them.</summary>
            internal static readonly string[] Materials = ManufacturePanel.Materials;

            public string Material = "Board";
            public double Thickness = 3.0, Scale = 1.0, SheetWidth = 600.0, SheetHeight = 300.0, Spacing = 2.0, Kerf = 0.0;
            public bool Hinges = true, Marks = true, Assembly = true, Grain = false;
            public double LaserPower = 60.0;

            /// <summary>laser_cut.LABEL_MODES, LABEL_FORMATS and COLOUR_BY as the command line shows them.</summary>
            internal static readonly string[] LabelModes = { "Engrave", "Score", "Off" };
            internal static readonly string[] LabelFormats = { "Auto", "Level", "Type", "Number" };
            internal static readonly string[] ColourBys = { "Level", "Material" };
            public string Labels = "Engrave", LabelFormat = "Auto", ColourBy = "Level";

            public JObject Request(IEnumerable<Guid> ids) => new JObject
            {
                ["guids"] = new JArray(ids.Select(id => id.ToString())),
                ["material"] = Material,
                ["thickness_mm"] = Thickness, ["scale"] = Scale,
                ["sheet_width_mm"] = SheetWidth, ["sheet_height_mm"] = SheetHeight,
                ["spacing_mm"] = Spacing, ["kerf_mm"] = Kerf,
                ["living_hinges"] = Hinges, ["engrave_marks"] = Marks, ["assembly_preview"] = Assembly,
                ["labels"] = Labels.ToLowerInvariant(), ["label_format"] = LabelFormat.ToLowerInvariant(),
                ["rotation"] = Grain ? "grain" : "free", ["laser_power_w"] = LaserPower,
                ["colour_by"] = ColourBy.ToLowerInvariant(),
                ["replace"] = true,
            };
        }

        protected override Result RunCommand(RhinoDoc doc, RunMode mode)
        {
            // not our own sheets
            List<Guid> ids = ManufactureJob.Select("Select solids to prepare for laser cutting", new[] { "almond:laser" }, out Result picked);
            if (picked != Result.Success) return picked;
            if (ids.Count == 0) return Result.Nothing;

            var job = Load();
            var result = Ask(job);
            if (result != Result.Success) return result;
            Save(job);

            RhinoApp.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Almond laser cut: preparing {0} object{1} in {2} mm {3} at 1:{4}. Esc cancels.",
                ids.Count, ids.Count == 1 ? "" : "s", Text(job.Thickness), job.Material == "Board" ? "sheet" : job.Material, Text(job.Scale)));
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
            var grain = new OptionToggle(job.Grain, "No", "Yes");
            var power = new OptionDouble(job.LaserPower, 10.0, 400.0);
            int labels = Math.Max(0, Array.IndexOf(Job.LabelModes, job.Labels));
            int format = Math.Max(0, Array.IndexOf(Job.LabelFormats, job.LabelFormat));
            int colourBy = Math.Max(0, Array.IndexOf(Job.ColourBys, job.ColourBy));
            int material = Math.Max(0, Array.IndexOf(Job.Materials, job.Material));
            using (var get = new GetOption())
            {
                get.SetCommandPrompt("Laser-cut settings in millimetres. Press Enter to make the sheets");
                get.AcceptNothing(true);
                while (true)
                {
                    // added again every time, so that the list shows the material just picked
                    get.ClearCommandOptions();
                    int materialOption = get.AddOptionList("Material", Job.Materials, material);
                    get.AddOptionDouble("Thickness", ref thickness, "Sheet thickness in mm");
                    get.AddOptionDouble("Scale", ref scale, "Model scale 1 to (100 makes a 1:100 model; 1 cuts at the size drawn)");
                    get.AddOptionDouble("SheetWidth", ref width, "Sheet width in mm");
                    get.AddOptionDouble("SheetHeight", ref height, "Sheet height in mm");
                    get.AddOptionDouble("Spacing", ref spacing, "Gap between parts in mm");
                    get.AddOptionDouble("Kerf", ref kerf, "Laser kerf in mm");
                    get.AddOptionToggle("Hinges", ref hinges);
                    get.AddOptionToggle("Marks", ref marks);
                    get.AddOptionToggle("Assembly", ref assembly);
                    int labelsOption = get.AddOptionList("Labels", Job.LabelModes, labels);
                    int formatOption = get.AddOptionList("LabelFormat", Job.LabelFormats, format);
                    get.AddOptionToggle("Grain", ref grain);
                    get.AddOptionDouble("LaserPower", ref power, "Laser tube power in W, for the suggested settings");
                    int colourOption = get.AddOptionList("ColourBy", Job.ColourBys, colourBy);
                    var answer = get.Get();
                    if (answer == GetResult.Option)
                    {
                        int picked = get.OptionIndex();
                        if (picked == materialOption) material = get.Option().CurrentListOptionIndex;
                        else if (picked == labelsOption) labels = get.Option().CurrentListOptionIndex;
                        else if (picked == formatOption) format = get.Option().CurrentListOptionIndex;
                        else if (picked == colourOption) colourBy = get.Option().CurrentListOptionIndex;
                        continue;
                    }
                    if (answer == GetResult.Nothing) break;
                    return get.CommandResult() == Result.Success ? Result.Cancel : get.CommandResult();
                }
            }
            job.Material = Job.Materials[material];
            job.Thickness = thickness.CurrentValue; job.Scale = scale.CurrentValue;
            job.SheetWidth = width.CurrentValue; job.SheetHeight = height.CurrentValue;
            job.Spacing = spacing.CurrentValue; job.Kerf = kerf.CurrentValue;
            job.Hinges = hinges.CurrentValue; job.Marks = marks.CurrentValue; job.Assembly = assembly.CurrentValue;
            job.Labels = Job.LabelModes[labels]; job.LabelFormat = Job.LabelFormats[format];
            job.ColourBy = Job.ColourBys[colourBy]; job.Grain = grain.CurrentValue; job.LaserPower = power.CurrentValue;
            return Result.Success;
        }

        // the last settings used come back as the defaults of the next run
        private Job Load()
        {
            var job = new Job();
            try
            {
                string material = Settings.GetString("Material", job.Material);
                if (Job.Materials.Contains(material)) job.Material = material;
                job.Thickness = Clamp(Settings.GetDouble("Thickness", job.Thickness), 0.2, 50.0);
                job.Scale = Clamp(Settings.GetDouble("Scale", job.Scale), 0.01, 10000.0);
                job.SheetWidth = Clamp(Settings.GetDouble("SheetWidth", job.SheetWidth), 20.0, 10000.0);
                job.SheetHeight = Clamp(Settings.GetDouble("SheetHeight", job.SheetHeight), 20.0, 10000.0);
                job.Spacing = Clamp(Settings.GetDouble("Spacing", job.Spacing), 0.0, 100.0);
                job.Kerf = Clamp(Settings.GetDouble("Kerf", job.Kerf), 0.0, 2.0);
                job.Hinges = Settings.GetBool("Hinges", job.Hinges);
                job.Marks = Settings.GetBool("Marks", job.Marks);
                job.Assembly = Settings.GetBool("Assembly", job.Assembly);
                job.Grain = Settings.GetBool("Grain", job.Grain);
                job.LaserPower = Clamp(Settings.GetDouble("LaserPower", job.LaserPower), 10.0, 400.0);
                string labels = Settings.GetString("Labels", job.Labels);
                if (Job.LabelModes.Contains(labels)) job.Labels = labels;
                string format = Settings.GetString("LabelFormat", job.LabelFormat);
                if (Job.LabelFormats.Contains(format)) job.LabelFormat = format;
                string colourBy = Settings.GetString("ColourBy", job.ColourBy);
                if (Job.ColourBys.Contains(colourBy)) job.ColourBy = colourBy;
            }
            catch { return new Job(); }
            return job;
        }

        private void Save(Job job)
        {
            try
            {
                Settings.SetString("Material", job.Material);
                Settings.SetDouble("Thickness", job.Thickness); Settings.SetDouble("Scale", job.Scale);
                Settings.SetDouble("SheetWidth", job.SheetWidth); Settings.SetDouble("SheetHeight", job.SheetHeight);
                Settings.SetDouble("Spacing", job.Spacing); Settings.SetDouble("Kerf", job.Kerf);
                Settings.SetBool("Hinges", job.Hinges); Settings.SetBool("Marks", job.Marks);
                Settings.SetBool("Assembly", job.Assembly);
                Settings.SetBool("Grain", job.Grain); Settings.SetDouble("LaserPower", job.LaserPower);
                Settings.SetString("Labels", job.Labels); Settings.SetString("LabelFormat", job.LabelFormat);
                Settings.SetString("ColourBy", job.ColourBy);
            }
            catch { /* the run does not depend on remembering */ }
        }

        private static double Clamp(double value, double low, double high) =>
            double.IsNaN(value) ? low : Math.Max(low, Math.Min(high, value));

        // --- the run ------------------------------------------------------------------------

        /// <summary>The whole job for these objects (see <see cref="ManufactureJob.Run"/>). Never throws.</summary>
        internal static JObject Prepare(RhinoDoc doc, IEnumerable<Guid> ids, Job job, Action<string> log) =>
            ManufactureJob.Run("laser", "laser-cut", doc, job.Request(ids), log);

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
                ManufactureJob.AddFlags(lines, flags);
                AddScaleHint(lines, reply);
                if (reply["files"] is JArray written && written.Count > 0)
                    lines.Add("The sheet files were written before this failed: " + (string)reply["report"]);
                return lines;
            }
            var decisions = reply["decisions"] as JArray ?? new JArray();
            if (decisions.Count > 0) lines.Add("Almond laser cut, what was decided:");
            foreach (var decision in decisions) lines.Add("  " + (string)decision);
            if (reply["truncated"] != null) lines.Add("  ... " + (string)reply["truncated"]);
            ManufactureJob.AddFlags(lines, flags);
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
            if (reply["totals"] is JObject totals)
                lines.Add(string.Format(CultureInfo.InvariantCulture, "  Material: {0:0.000} m2 of sheet, {1:0.000} m2 in parts, {2:0}% used.",
                    (double?)totals["sheet_area_m2"] ?? 0, (double?)totals["parts_area_m2"] ?? 0, 100.0 * ((double?)totals["utilisation"] ?? 0)));
            foreach (var material in reply["materials"] as JArray ?? new JArray())
            {
                if (!(material["settings"] is JObject set)) continue;
                lines.Add(string.Format(CultureInfo.InvariantCulture, "  Start settings for {0} ({1}): cut {2}, score {3}, labels {4}.",
                    (string)material["name"], (string)set["laser_class"] ?? "", Setting(set["cut"]), Setting(set["score"]), Setting(set["engrave"])));
            }
            if (reply["laser"] is JObject laser && laser["caveat"] != null) lines.Add("  " + (string)laser["caveat"]);
            if (reply["folder"] != null) lines.Add("DXF and SVG files, in millimetres: " + (string)reply["folder"]);
            if (reply["cut_list"]?["html"] != null)
                lines.Add("Cut list to print, with a label for each sheet: " + (string)reply["cut_list"]["html"]);
            int parts = (int?)reply["parts"] ?? 0, pieces = (int?)reply["pieces_to_cut"] ?? 0;
            lines.Add(string.Format(CultureInfo.InvariantCulture,
                "Almond laser cut: {0} part{1}, {2} piece{3} to cut, on {4} sheet{5} at {6}{7}. Red is cut, blue is scored, black " +
                "is the labels. The sheets are in front of the model on ALMOND-LASER layers; Undo removes them.",
                parts, parts == 1 ? "" : "s", pieces, pieces == 1 ? "" : "s", sheets.Count, sheets.Count == 1 ? "" : "s",
                (string)reply["scale"] ?? "1:1", flags.Count > 0 ? ", " + flags.Count + " flagged above" : ""));
            return lines;
        }

        private static void AddScaleHint(List<string> lines, JObject reply)
        {
            if (reply["scale_hint"] == null || reply["scale_hint"].Type == JTokenType.Null) return;
            lines.Add("Most solids are far thicker than the sheet. If the model is drawn at full size, run again and set Scale " +
                      "(Scale=100 for a 1:100 model).");
        }

        private static string Text(double value) => ManufactureJob.Text(value);

        /// <summary>One suggested setting as "12 mm/s 65%" (with passes when more than one).</summary>
        internal static string Setting(JToken setting)
        {
            if (!(setting is JObject s)) return "-";
            int passes = (int?)s["passes"] ?? 1;
            return string.Format(CultureInfo.InvariantCulture, "{0} mm/s {1:0}%{2}", Text((double?)s["speed_mm_s"] ?? 0),
                (double?)s["power_pct"] ?? 0, passes > 1 ? " x" + passes : "");
        }
    }
}
