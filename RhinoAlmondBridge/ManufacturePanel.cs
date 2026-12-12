using System;
using System.Collections.Generic;
using System.Globalization;
using Newtonsoft.Json.Linq;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// What the Manufacture workspace of the Almond panel may ask for, and what it is told. The page's
    /// settings are checked into an engine request here (the names and limits of laser_cut.run and
    /// print_3d.run, the same as the command lines of AlmondLaserCut and AlmondPrint3D), and the
    /// engine's reply is cut down to what the page shows. No Rhino types, so it is tested without
    /// Rhino (tests/archive_host).
    /// </summary>
    internal static class ManufacturePanel
    {
        // The choices as the command lines and the page show them; the engine reads them without case.
        internal static readonly string[] Materials =
            { "Board", "Plywood", "MDF", "Basswood", "Balsa", "Acrylic", "Greyboard", "Cardboard", "FoamBoard", "Card" };
        internal static readonly string[] Printers = { "A1mini", "A1", "P1S", "X1C", "P2S", "H2S", "H2D", "Generic" };
        internal static readonly string[] Filaments = { "PLA", "PETG", "ABS", "TPU" };
        internal static readonly string[] Patterns = { "Grid", "Lines", "Triangles", "Gyroid" };
        internal static readonly string[] SupportModes = { "Off", "Normal", "BuildPlate", "Tree" };
        internal static readonly string[] Brims = { "Auto", "On", "Off" };
        internal static readonly string[] PathModes = { "Auto", "All", "None" };

        /// <summary>The page's boxes under "Show in Rhino" and the preview layer each one switches.</summary>
        internal static readonly Dictionary<string, string> PreviewLayers = new Dictionary<string, string>
        {
            ["body"] = "ALMOND-PRINT::PRINT", ["lines"] = "ALMOND-PRINT::LAYER LINES", ["support"] = "ALMOND-PRINT::SUPPORT",
            ["paths"] = "ALMOND-PRINT::PATHS", ["bed"] = "ALMOND-PRINT::BED",
        };

        private static readonly string[] LaserKeys =
        {
            "parts", "pieces_to_cut", "sheets", "decisions", "truncated", "scale", "scale_hint", "materials", "totals",
            "legend", "colour_by", "laser", "sheet_maps",   // no paths: "Open folder" shows the cut list
        };
        // laser_cut.LABEL_MODES, LABEL_FORMATS, ROTATIONS and COLOUR_BY
        internal static readonly string[] LabelModes = { "engrave", "score", "off" };
        internal static readonly string[] LabelFormats = { "auto", "level", "type", "number" };
        internal static readonly string[] Rotations = { "free", "grain" };
        internal static readonly string[] ColourBys = { "level", "material" };
        private static readonly string[] PrintKeys =
        {
            "printer", "filament", "layer_height_mm", "layers", "size_mm", "scale", "settings", "time", "filament_use",
            "line_types", "decisions", "tree_supports",
        };
        private const int MaxFlags = 200;

        /// <summary>The laser-cut request for these settings, without the objects. Throws InvalidOperationException
        /// with a sentence for the user when a setting is not one the command line would take.</summary>
        internal static JObject Laser(JObject input) => new JObject
        {
            ["material"] = Choice(input, "material", "a material", Materials, "Board"),
            ["thickness_mm"] = Number(input, "thickness_mm", "Thickness", 0.2, 50.0, 3.0),
            ["scale"] = Number(input, "scale", "Model scale", 0.01, 10000.0, 1.0),
            ["sheet_width_mm"] = Number(input, "sheet_width_mm", "Sheet width", 20.0, 10000.0, 600.0),
            ["sheet_height_mm"] = Number(input, "sheet_height_mm", "Sheet height", 20.0, 10000.0, 300.0),
            ["spacing_mm"] = Number(input, "spacing_mm", "Gap between parts", 0.0, 100.0, 2.0),
            ["kerf_mm"] = Number(input, "kerf_mm", "Laser kerf", 0.0, 2.0, 0.0),
            ["living_hinges"] = Flag(input, "living_hinges", true),
            ["engrave_marks"] = Flag(input, "engrave_marks", true),
            ["assembly_preview"] = Flag(input, "assembly_preview", true),
            ["labels"] = Choice(input, "labels", "a label setting", LabelModes, "engrave"),
            ["label_format"] = Choice(input, "label_format", "a label format", LabelFormats, "auto"),
            ["rotation"] = Choice(input, "rotation", "a rotation setting", Rotations, "free"),
            ["laser_power_w"] = Number(input, "laser_power_w", "Laser power", 10.0, 400.0, 60.0),
            ["colour_by"] = Choice(input, "colour_by", "a colour setting", ColourBys, "level"),
            ["sheet_maps"] = true,   // the page draws the sheets from these outlines
            ["replace"] = true,
        };

        /// <summary>The 3D-print request for these settings, without the objects (see <see cref="Laser"/>).</summary>
        internal static JObject Print(JObject input)
        {
            double walls = Number(input, "wall_loops", "Wall loops", 1.0, 20.0, 2.0);
            if (walls != Math.Floor(walls)) throw new InvalidOperationException("Wall loops must be a whole number from 1 to 20.");
            return new JObject
            {
                ["printer"] = Choice(input, "printer", "a printer", Printers, "A1"),
                ["filament"] = Choice(input, "filament", "a filament", Filaments, "PLA"),
                ["layer_height_mm"] = Number(input, "layer_height_mm", "Layer height", 0.04, 0.32, 0.2),
                ["wall_loops"] = (int)walls,
                ["infill_percent"] = Number(input, "infill_percent", "Infill", 0.0, 100.0, 15.0),
                ["infill_pattern"] = Choice(input, "infill_pattern", "an infill pattern", Patterns, "Grid"),
                ["supports"] = Choice(input, "supports", "a support type", SupportModes, "Normal"),
                ["support_angle"] = Number(input, "support_angle", "Support angle", 0.0, 89.0, 30.0),
                ["brim"] = Choice(input, "brim", "a brim setting", Brims, "Auto"),
                ["scale"] = Number(input, "scale", "Model scale", 0.001, 100000.0, 1.0),
                ["toolpaths"] = Choice(input, "toolpaths", "a tool-path setting", PathModes, "Auto"),
                ["replace"] = true,
            };
        }

        /// <summary>"laser" or "print", for the requests about an earlier result.</summary>
        internal static string Kind(JObject input)
        {
            string kind = input["kind"]?.Type == JTokenType.String ? (string)input["kind"] : null;
            if (kind != "laser" && kind != "print") throw new InvalidOperationException("Unknown manufacture process.");
            return kind;
        }

        /// <summary>Preview layer path -> shown, for the boxes of "Show in Rhino" that the request names.</summary>
        internal static Dictionary<string, bool> Shown(JObject input)
        {
            var shown = new Dictionary<string, bool>();
            if (!(input["layers"] is JObject layers)) throw new InvalidOperationException("Nothing to show or hide.");
            foreach (var pair in layers)
            {
                if (!PreviewLayers.TryGetValue(pair.Key, out string path) || pair.Value.Type != JTokenType.Boolean)
                    throw new InvalidOperationException("Unknown preview part.");
                shown[path] = (bool)pair.Value;
            }
            return shown;
        }

        /// <summary>The engine's reply as the page is told it: its kind, and only the fields the page shows.</summary>
        internal static JObject Reply(string kind, JObject reply)
        {
            string status = (string)reply["status"];
            if (status == "cancelled") return new JObject { ["kind"] = "cancelled", ["message"] = "Cancelled. Nothing was added." };
            var flags = new JArray();
            foreach (var flag in reply["flags"] as JArray ?? new JArray())
            {
                if (flags.Count == MaxFlags) break;
                flags.Add(flag.DeepClone());
            }
            if (status != "success")
                return new JObject { ["kind"] = "error", ["message"] = (string)reply["message"] ?? "The engine returned no result.", ["flags"] = flags };
            var page = new JObject { ["kind"] = kind, ["flags"] = flags };
            foreach (string key in kind == "laser" ? LaserKeys : PrintKeys)
                if (reply[key] != null && reply[key].Type != JTokenType.Null) page[key] = reply[key].DeepClone();
            if (kind == "print" && reply["rhino"] is JObject rhino)
            {
                var preview = new JObject();
                foreach (string key in new[] { "note", "path_curves", "layer_lines" })
                    if (rhino[key] != null && rhino[key].Type != JTokenType.Null) preview[key] = rhino[key].DeepClone();
                page["rhino"] = preview;
            }
            return page;
        }

        private static string Choice(JObject input, string key, string what, string[] allowed, string fallback)
        {
            var token = input[key];
            if (token == null || token.Type == JTokenType.Null) return fallback;
            if (token.Type == JTokenType.String && Array.IndexOf(allowed, (string)token) >= 0) return (string)token;
            throw new InvalidOperationException("Pick " + what + " from the list.");
        }

        private static double Number(JObject input, string key, string label, double low, double high, double fallback)
        {
            var token = input[key];
            if (token == null || token.Type == JTokenType.Null) return fallback;
            if (token.Type == JTokenType.Integer || token.Type == JTokenType.Float)
            {
                double value = (double)token;
                if (!double.IsNaN(value) && value >= low && value <= high) return value;
            }
            throw new InvalidOperationException(string.Format(CultureInfo.InvariantCulture,
                "{0} must be a number from {1:0.###} to {2:0.###}.", label, low, high));
        }

        private static bool Flag(JObject input, string key, bool fallback)
        {
            var token = input[key];
            if (token == null || token.Type == JTokenType.Null) return fallback;
            if (token.Type == JTokenType.Boolean) return (bool)token;
            throw new InvalidOperationException("Tick or clear the option " + key + ".");
        }
    }
}
