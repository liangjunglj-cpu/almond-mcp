using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Newtonsoft.Json.Linq;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// What the Wind workspace of the Almond panel may ask for, and what it is told. The page's settings are
    /// checked into a request of <c>almond-mcp wind</c> here (the names and limits of
    /// almond_mcp/environment/wind), and the engine's reply is cut down to what the page shows. No Rhino types,
    /// so it is tested without Rhino (tests/archive_host).
    /// </summary>
    internal static class WindPanel
    {
        // EN 1991-1-4 terrain categories, the presets and the domain sizes of almond_mcp/environment/wind
        internal static readonly string[] Terrains = { "0", "I", "II", "III", "IV" };
        internal static readonly string[] Resolutions = { "preview", "standard", "fine" };
        internal static readonly string[] Margins = { "compact", "guideline" };
        internal static readonly string[] Displays = { "ratio", "speed" };
        internal static readonly string[] References = { "station", "site" };
        internal static readonly string[] Scopes = { "visible", "selected" };
        private static readonly Regex RunIdPattern = new Regex(@"^wind-[0-9]{8}-[0-9]{6}-[0-9a-f]{6}\z");
        private static readonly string[] ResultKeys =
        {
            "run_id", "label", "inputs", "domain", "approach_speed_at_plane_ms", "headline", "performance", "warnings", "image", "display", "vmax",
        };
        private const int KeepRuns = 8;

        /// <summary>The page's study settings as an engine request, without the geometry.</summary>
        internal static JObject Study(JObject input)
        {
            string display = Choice(input, "display", Displays, "ratio", "what to show");
            return new JObject
            {
                ["wind"] = new JObject
                {
                    ["speed"] = Number(input, "speed", 0.5, 60, null, "Wind speed"),
                    ["direction"] = Number(input, "direction", 0, 360, null, "Wind direction") % 360.0,
                    ["reference"] = Choice(input, "reference", References, "station", "where the speed was measured"),
                    ["reference_height"] = Number(input, "reference_height", 2, 200, 10, "Measuring height"),
                    ["terrain"] = Choice(input, "terrain", Terrains, "III", "the surroundings"),
                },
                ["resolution"] = Choice(input, "resolution", Resolutions, "preview", "the level of detail"),
                ["margins"] = Choice(input, "margins", Margins, "compact", "the space around the site"),
                ["pedestrian_height"] = Number(input, "pedestrian_height", 0.5, 20, 1.5, "Height above ground"),
                ["display"] = display,
            };
        }

        internal static string Scope(JObject input) => Choice(input, "scope", Scopes, "visible", "the objects to study");

        internal static string RunId(JObject input)
        {
            string id = input["run_id"]?.Type == JTokenType.String ? (string)input["run_id"] : "";
            if (!RunIdPattern.IsMatch(id)) throw new InvalidOperationException("Run a wind study first.");
            return id;
        }

        internal static string Metric(JObject input) => "wind_" + Choice(input, "display", Displays, "ratio", "what to show");

        /// <summary>A finished run as the page is told it: no paths and no stack trace.</summary>
        internal static JObject Result(JObject done)
        {
            var result = done["result"] as JObject ?? new JObject();
            var told = new JObject { ["kind"] = "result" };
            foreach (string key in ResultKeys) if (result[key] != null) told[key] = result[key];
            told["limits"] = result["confidence"]?["limits"] ?? new JArray();
            told["level"] = result["confidence"]?["level"] ?? "low";
            return told;
        }

        /// <summary>The sentence of a failed reply: the engine prefixes it with the Python exception type.</summary>
        internal static string Message(JObject reply)
        {
            string text = Regex.Replace((string)reply["message"] ?? "The wind engine failed.", @"^[A-Za-z]+(Error|Exception): ", "");
            return text.Length > 600 ? text.Substring(0, 600) + "…" : text;
        }

        /// <summary>
        /// A new folder for the live frames of one run, in the temp folder that WindView and the MCP tools use
        /// (almond_mcp/environment/wind/rhino_view.py); the oldest run folders beyond eight are removed.
        /// </summary>
        internal static string NewLiveFolder()
        {
            string root = Path.Combine(Path.GetTempPath(), "almond-wind", "live");
            Directory.CreateDirectory(root);
            foreach (var old in new DirectoryInfo(root).GetDirectories("run-*").OrderByDescending(d => d.LastWriteTimeUtc).Skip(KeepRuns - 1))
            {
                if (!Finished(old)) continue;
                try { old.Delete(true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            }
            string dir = Path.Combine(root, "run-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(dir);
            return dir;
        }

        // An AI app may be running studies of its own in the same place: a folder goes only when its study said that
        // it is done, or has not touched it for a day. The same rule as rhino_view.live_root.
        private static bool Finished(DirectoryInfo folder)
        {
            try
            {
                if ((bool?)JObject.Parse(File.ReadAllText(Path.Combine(folder.FullName, "status.json")))["done"] == true) return true;
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is Newtonsoft.Json.JsonException || ex is ArgumentException || ex is FormatException) { }
            return DateTime.UtcNow - folder.LastWriteTimeUtc > TimeSpan.FromDays(1);
        }

        private static string Choice(JObject input, string key, string[] allowed, string fallback, string what)
        {
            var token = input[key];
            if (token == null || token.Type == JTokenType.Null) return fallback;
            string value = token.Type == JTokenType.String ? (string)token : "";
            if (Array.IndexOf(allowed, value) < 0) throw new InvalidOperationException("Pick " + what + " from the list.");
            return value;
        }

        private static double Number(JObject input, string key, double low, double high, double? fallback, string what)
        {
            var token = input[key];
            if (token == null || token.Type == JTokenType.Null)
            {
                if (fallback.HasValue) return fallback.Value;
                throw new InvalidOperationException(what + " is missing: choose a weather file, or set the wind by hand.");
            }
            bool number = token.Type == JTokenType.Integer || token.Type == JTokenType.Float;
            double value = number ? (double)token : double.NaN;
            if (!(value >= low && value <= high))
                throw new InvalidOperationException(FormattableString.Invariant($"{what} must be a number from {low} to {high}."));
            return value;
        }
    }
}
