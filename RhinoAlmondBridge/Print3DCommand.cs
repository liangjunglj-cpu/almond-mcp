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
    /// Rhino command: AlmondPrint3D. Select solids or meshes, choose the printer, filament and
    /// slicing settings on the command line, press Enter: the selection is sliced and the preview
    /// (the printed body with its layer steps, supports, the bed, the tool paths by line type) is
    /// added beside the model on ALMOND-PRINT layers, with the print time and filament on the
    /// command line and the STL and 3MF files written. The same preparation as the
    /// prepare_3d_print MCP tool (docs/3d-print.md), run through <see cref="ManufactureEngine"/>, so
    /// it needs no MCP client. One Undo removes the preview.
    /// </summary>
    public sealed class AlmondPrint3DCommand : Command
    {
        public override string EnglishName => "AlmondPrint3D";

        /// <summary>What the command line asks for; the names and limits are those of print_3d.settings.</summary>
        internal sealed class Job
        {
            internal static readonly string[] Printers = ManufacturePanel.Printers, Filaments = ManufacturePanel.Filaments,
                Patterns = ManufacturePanel.Patterns, SupportModes = ManufacturePanel.SupportModes,
                Brims = ManufacturePanel.Brims, PathModes = ManufacturePanel.PathModes, Flavours = ManufacturePanel.Flavours;

            public string Printer = "A1", Filament = "PLA", Pattern = "Grid", Supports = "Normal", Brim = "Auto", Paths = "Auto",
                Flavour = "Marlin";
            public bool GCode;
            public double LayerHeight = 0.2, Infill = 15.0, SupportAngle = 30.0, Scale = 1.0;
            public int Walls = 2;

            public JObject Request(IEnumerable<Guid> ids) => new JObject
            {
                ["guids"] = new JArray(ids.Select(id => id.ToString())),
                ["printer"] = Printer, ["filament"] = Filament, ["layer_height_mm"] = LayerHeight,
                ["wall_loops"] = Walls, ["infill_percent"] = Infill, ["infill_pattern"] = Pattern,
                ["supports"] = Supports, ["support_angle"] = SupportAngle, ["brim"] = Brim,
                ["scale"] = Scale, ["toolpaths"] = Paths, ["gcode"] = GCode, ["gcode_flavour"] = Flavour, ["replace"] = true,
            };
        }

        protected override Result RunCommand(RhinoDoc doc, RunMode mode)
        {
            // not our own preview, nor the laser sheets
            List<Guid> ids = ManufactureJob.Select("Select solids or meshes to 3D print", new[] { "almond:print", "almond:laser" }, out Result picked);
            if (picked != Result.Success) return picked;
            if (ids.Count == 0) return Result.Nothing;

            var job = Load();
            var result = Ask(job);
            if (result != Result.Success) return result;
            Save(job);

            RhinoApp.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "Almond 3D print: slicing {0} object{1} for the {2} in {3} at {4} mm layers, 1:{5}. Esc cancels.",
                ids.Count, ids.Count == 1 ? "" : "s", job.Printer, job.Filament, ManufactureJob.Text(job.LayerHeight),
                ManufactureJob.Text(job.Scale)));
            JObject reply = Prepare(doc, ids, job, RhinoApp.WriteLine);
            foreach (string line in ReportLines(reply)) RhinoApp.WriteLine(line);
            string status = (string)reply["status"];
            if (status == "cancelled") return Result.Cancel;
            if (status != "success") return Result.Failure;
            doc.Views.Redraw();
            return Result.Success;
        }

        /// <summary>The whole job for these objects (see <see cref="ManufactureJob.Run"/>). Never throws.</summary>
        internal static JObject Prepare(RhinoDoc doc, IEnumerable<Guid> ids, Job job, Action<string> log) =>
            ManufactureJob.Run("print", "3D-print", doc, job.Request(ids), log);

        // --- the command line ---------------------------------------------------------------

        private static Result Ask(Job job)
        {
            var layer = new OptionDouble(job.LayerHeight, 0.04, 0.32);
            var walls = new OptionInteger(job.Walls, 1, 20);
            var infill = new OptionDouble(job.Infill, 0.0, 100.0);
            var angle = new OptionDouble(job.SupportAngle, 0.0, 89.0);
            var scale = new OptionDouble(job.Scale, 0.001, 100000.0);
            var gcode = new OptionToggle(job.GCode, "Off", "Experimental");
            var lists = new[] { Job.Printers, Job.Filaments, Job.Patterns, Job.SupportModes, Job.Brims, Job.PathModes, Job.Flavours };
            var names = new[] { "Printer", "Filament", "Pattern", "Supports", "Brim", "Paths", "GCodeFlavour" };
            var current = new[]
            {
                Index(Job.Printers, job.Printer), Index(Job.Filaments, job.Filament), Index(Job.Patterns, job.Pattern),
                Index(Job.SupportModes, job.Supports), Index(Job.Brims, job.Brim), Index(Job.PathModes, job.Paths),
                Index(Job.Flavours, job.Flavour),
            };
            using (var get = new GetOption())
            {
                get.SetCommandPrompt("3D-print settings. Press Enter to slice");
                get.AcceptNothing(true);
                while (true)
                {
                    // added again every time, so that the lists show what was just picked
                    get.ClearCommandOptions();
                    var option = new int[lists.Length];
                    option[0] = get.AddOptionList(names[0], lists[0], current[0]);
                    option[1] = get.AddOptionList(names[1], lists[1], current[1]);
                    get.AddOptionDouble("LayerHeight", ref layer, "Layer height in mm");
                    get.AddOptionInteger("Walls", ref walls, "Wall loops");
                    get.AddOptionDouble("Infill", ref infill, "Sparse infill density in percent");
                    option[2] = get.AddOptionList(names[2], lists[2], current[2]);
                    option[3] = get.AddOptionList(names[3], lists[3], current[3]);
                    get.AddOptionDouble("SupportAngle", ref angle, "Overhangs flatter than this many degrees get supports");
                    option[4] = get.AddOptionList(names[4], lists[4], current[4]);
                    get.AddOptionDouble("Scale", ref scale, "Model scale 1 to (100 prints a 1:100 model; 1 prints at the size drawn)");
                    option[5] = get.AddOptionList(names[5], lists[5], current[5]);
                    // G-code for Marlin and Klipper printers, uncalibrated: off unless asked for
                    get.AddOptionToggle("GCode", ref gcode);
                    if (gcode.CurrentValue) option[6] = get.AddOptionList(names[6], lists[6], current[6]);
                    var answer = get.Get();
                    if (answer == GetResult.Option)
                    {
                        int which = Array.IndexOf(option, get.OptionIndex());
                        if (which >= 0) current[which] = get.Option().CurrentListOptionIndex;
                        continue;
                    }
                    if (answer == GetResult.Nothing) break;
                    return get.CommandResult() == Result.Success ? Result.Cancel : get.CommandResult();
                }
            }
            job.Printer = Job.Printers[current[0]]; job.Filament = Job.Filaments[current[1]];
            job.Pattern = Job.Patterns[current[2]]; job.Supports = Job.SupportModes[current[3]];
            job.Brim = Job.Brims[current[4]]; job.Paths = Job.PathModes[current[5]];
            job.Flavour = Job.Flavours[current[6]]; job.GCode = gcode.CurrentValue;
            job.LayerHeight = layer.CurrentValue; job.Walls = walls.CurrentValue; job.Infill = infill.CurrentValue;
            job.SupportAngle = angle.CurrentValue; job.Scale = scale.CurrentValue;
            return Result.Success;
        }

        private static int Index(string[] values, string value) => Math.Max(0, Array.IndexOf(values, value));

        private static string Known(string[] values, string value, string fallback) => values.Contains(value) ? value : fallback;

        // the last settings used come back as the defaults of the next run
        private Job Load()
        {
            var job = new Job();
            try
            {
                job.Printer = Known(Job.Printers, Settings.GetString("Printer", job.Printer), job.Printer);
                job.Filament = Known(Job.Filaments, Settings.GetString("Filament", job.Filament), job.Filament);
                job.Pattern = Known(Job.Patterns, Settings.GetString("Pattern", job.Pattern), job.Pattern);
                job.Supports = Known(Job.SupportModes, Settings.GetString("Supports", job.Supports), job.Supports);
                job.Brim = Known(Job.Brims, Settings.GetString("Brim", job.Brim), job.Brim);
                job.Paths = Known(Job.PathModes, Settings.GetString("Paths", job.Paths), job.Paths);
                job.Flavour = Known(Job.Flavours, Settings.GetString("GCodeFlavour", job.Flavour), job.Flavour);
                job.LayerHeight = Clamp(Settings.GetDouble("LayerHeight", job.LayerHeight), 0.04, 0.32);
                job.Infill = Clamp(Settings.GetDouble("Infill", job.Infill), 0.0, 100.0);
                job.SupportAngle = Clamp(Settings.GetDouble("SupportAngle", job.SupportAngle), 0.0, 89.0);
                job.Scale = Clamp(Settings.GetDouble("Scale", job.Scale), 0.001, 100000.0);
                job.Walls = (int)Clamp(Settings.GetInteger("Walls", job.Walls), 1, 20);
            }
            catch { return new Job(); }
            return job;
        }

        private void Save(Job job)
        {
            try
            {
                Settings.SetString("Printer", job.Printer); Settings.SetString("Filament", job.Filament);
                Settings.SetString("Pattern", job.Pattern); Settings.SetString("Supports", job.Supports);
                Settings.SetString("Brim", job.Brim); Settings.SetString("Paths", job.Paths);
                Settings.SetString("GCodeFlavour", job.Flavour);
                Settings.SetDouble("LayerHeight", job.LayerHeight); Settings.SetDouble("Infill", job.Infill);
                Settings.SetDouble("SupportAngle", job.SupportAngle); Settings.SetDouble("Scale", job.Scale);
                Settings.SetInteger("Walls", job.Walls);
            }
            catch { /* the run does not depend on remembering */ }
        }

        private static double Clamp(double value, double low, double high) =>
            double.IsNaN(value) ? low : Math.Max(low, Math.Min(high, value));

        // --- the report ---------------------------------------------------------------------

        /// <summary>The reply as command-line text: decisions, what needs attention, time, filament, files.</summary>
        internal static List<string> ReportLines(JObject reply)
        {
            var lines = new List<string>();
            string status = (string)reply["status"];
            if (status == "cancelled") { lines.Add("Almond 3D print: cancelled. Nothing was added."); return lines; }
            var flags = reply["flags"] as JArray ?? new JArray();
            if (status != "success")
            {
                lines.Add("Almond 3D print: " + ((string)reply["message"] ?? "the engine returned no result."));
                ManufactureJob.AddFlags(lines, flags);
                return lines;
            }
            var decisions = reply["decisions"] as JArray ?? new JArray();
            if (decisions.Count > 0) lines.Add("Almond 3D print, what was decided:");
            foreach (var decision in decisions) lines.Add("  " + (string)decision);
            ManufactureJob.AddFlags(lines, flags);
            foreach (var row in reply["line_types"] as JArray ?? new JArray())
                lines.Add(string.Format(CultureInfo.InvariantCulture, "  {0}: {1} m, {2} g, {3}", (string)row["line_type"],
                    ManufactureJob.Text((double?)row["length_m"] ?? 0), ManufactureJob.Text((double?)row["filament_g"] ?? 0),
                    Minutes((double?)row["time_s"] ?? 0)));
            string note = (string)reply["rhino"]?["note"];
            if (!string.IsNullOrEmpty(note)) lines.Add("  Preview: " + note.Replace("toolpaths 'all'", "Paths=All"));
            if (reply["folder"] != null) lines.Add("STL and 3MF files, in millimetres at print size: " + (string)reply["folder"]);
            if (reply["gcode"] is JObject gcode)
            {
                if ((bool?)gcode["written"] == true)
                    lines.Add("EXPERIMENTAL " + ((string)gcode["flavour"] ?? "") + " G-code: almond_print.gcode, " +
                              ((bool?)gcode["checked"] == true ? "read back and checked" : "check FAILED: " +
                               string.Join("; ", (gcode["problems"] as JArray ?? new JArray()).Select(p => (string)p))) +
                              ". Uncalibrated: for Marlin and Klipper printers, at your own risk. Bambu Lab printers: print the 3MF in Bambu Studio.");
                else lines.Add("No G-code: " + ((string)gcode["message"] ?? "it could not be written."));
            }
            var use = reply["filament_use"] as JObject ?? new JObject();
            double support = (double?)use["support_grams"] ?? 0;
            lines.Add(string.Format(CultureInfo.InvariantCulture,
                "Almond 3D print: about {0} and {1} g of {2} ({3} m{4}), {5} layers{6}. An estimate, not a promise: slice the " +
                "STL or 3MF in the printer's own software to print. The preview is beside the model on ALMOND-PRINT layers; Undo removes it.",
                (string)reply["time"]?["total"] ?? "?", ManufactureJob.Text((double?)use["grams"] ?? 0), (string)reply["filament"] ?? "filament",
                ManufactureJob.Text((double?)use["metres"] ?? 0), support > 0.05 ? ", " + ManufactureJob.Text(support) + " g of it supports" : "",
                (int?)reply["layers"] ?? 0, flags.Count > 0 ? ", " + flags.Count + " flagged above" : ""));
            return lines;
        }

        private static string Minutes(double seconds)
        {
            int minutes = (int)Math.Round(seconds / 60.0);
            if (minutes < 1) return "under a minute";
            return minutes >= 60 ? (minutes / 60) + "h " + (minutes % 60).ToString("00") + "m" : minutes + "m";
        }
    }
}
