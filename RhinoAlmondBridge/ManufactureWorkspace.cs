using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.Commands;
using Rhino.DocObjects;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// The Manufacture workspace of the Almond panel: laser-cut sheets and the 3D-print preview, with
    /// the settings in the panel instead of on the command line. A run is the same job as
    /// AlmondLaserCut or AlmondPrint3D (<see cref="ManufactureJob.Run"/>), started inside the
    /// AlmondManufactureAction command so that one Undo removes its result. What the page may ask for
    /// is checked in <see cref="ManufacturePanel"/>.
    /// </summary>
    internal sealed class ManufactureWorkspace
    {
        private readonly Action<JObject> _send;
        private static Action<RhinoDoc> _pending;
        // where the last run of each process wrote its files: the only folders the page can open
        private readonly Dictionary<string, string> _folders = new Dictionary<string, string>();
        internal bool Busy { get; private set; }

        internal ManufactureWorkspace(Action<JObject> send) { _send = send; }

        internal void Request(string action, string json)
        {
            if (Busy) { Send("error", "The manufacture workspace is still working. Wait for it to finish, or press Esc in Rhino."); return; }
            Action<RhinoDoc> work;
            try
            {
                JObject input = string.IsNullOrWhiteSpace(json) ? new JObject() : JObject.Parse(json);
                switch (action)
                {
                    case "laser": { var request = ManufacturePanel.Laser(input); work = doc => Make(doc, "laser", request); break; }
                    case "print": { var request = ManufacturePanel.Print(input); work = doc => Make(doc, "print", request); break; }
                    case "clear": { string kind = ManufacturePanel.Kind(input); work = doc => Clear(doc, kind); break; }
                    case "show": { var shown = ManufacturePanel.Shown(input); work = doc => Show(doc, shown); break; }
                    case "show_upto": { int upto = ManufacturePanel.UpTo(input); work = doc => ShowUpTo(doc, upto); break; }
                    case "open_folder": OpenFolder(ManufacturePanel.Kind(input)); return;
                    default: Send("error", "Unknown action " + action); return;
                }
            }
            catch (InvalidOperationException ex) { Send("error", ex.Message); return; }
            catch (Newtonsoft.Json.JsonException ex) { Send("error", "Bad request: " + ex.Message); return; }
            if (Command.InCommand()) { Send("error", "Finish the current Rhino command first."); return; }
            Busy = true;
            // Posted, not run here: the request arrives inside the web view's navigation event.
            Eto.Forms.Application.Instance.AsyncInvoke(() =>
            {
                try
                {
                    _pending = doc =>
                    {
                        try { work(doc); }
                        catch (Exception ex) { Send("error", ex.Message); }
                        finally { Busy = false; }
                    };
                    PanelWebView.FocusRhino();
                    RhinoApp.RunScript("_AlmondManufactureAction", false);
                    if (_pending != null) { _pending = null; Busy = false; Send("error", "Rhino was busy. Try again."); }
                }
                catch (Exception ex) { _pending = null; Busy = false; Send("error", ex.Message); }
            });
        }

        internal static Result Run(RhinoDoc doc)
        {
            var action = _pending; _pending = null;
            if (action == null) return Result.Cancel;
            action(doc);
            return Result.Success;
        }

        private void Send(string kind, string message) => _send(new JObject { ["kind"] = kind, ["message"] = message });

        // One laser-cut or 3D-print job on the selection, reported in the panel and on the command line.
        private void Make(RhinoDoc doc, string kind, JObject request)
        {
            bool laser = kind == "laser";
            var ids = ManufactureJob.Select(laser ? "Select solids to prepare for laser cutting" : "Select solids or meshes to 3D print",
                                            laser ? new[] { "almond:laser" } : new[] { "almond:print", "almond:laser" }, out Result picked);
            if (picked != Result.Success || ids.Count == 0)
            {
                _send(new JObject { ["kind"] = "cancelled", ["message"] = "Nothing was selected. Nothing was added." });
                return;
            }
            request["guids"] = new JArray(ids.Select(id => id.ToString()));
            RhinoApp.WriteLine(string.Format(CultureInfo.InvariantCulture, "Almond {0}: {1} object{2} from the Almond panel. Esc cancels.",
                laser ? "laser cut" : "3D print", ids.Count, ids.Count == 1 ? "" : "s"));
            Action<string> log = line =>
            {
                RhinoApp.WriteLine(line);
                _send(new JObject { ["kind"] = "progress", ["message"] = line.Trim() });
            };
            JObject reply = ManufactureJob.Run(kind, laser ? "laser-cut" : "3D-print", doc, request, log);
            foreach (string line in laser ? AlmondLaserCutCommand.ReportLines(reply) : AlmondPrint3DCommand.ReportLines(reply))
                RhinoApp.WriteLine(line);
            string folder = (string)reply["folder"];
            if ((string)reply["status"] == "success" && !string.IsNullOrEmpty(folder)) _folders[kind] = folder;
            _send(ManufacturePanel.Reply(kind, reply));
            if (!laser && (string)reply["status"] == "success" && !string.IsNullOrEmpty(folder)) SendTimeline(folder);
            doc.Views.Redraw();
        }

        // The tool paths in print order with their times, for the page's viewer: the one file of that name in the
        // folder the engine just wrote, size-checked before it is read, sent in pieces (see ManufacturePanel).
        private void SendTimeline(string folder)
        {
            string run = Guid.NewGuid().ToString("N");
            byte[] data = null;
            try
            {
                var file = new FileInfo(Path.Combine(folder, ManufacturePanel.TimelineFile));
                if (file.Exists && file.Length <= ManufacturePanel.MaxTimelineBytes) data = File.ReadAllBytes(file.FullName);
                else if (file.Exists) data = new byte[ManufacturePanel.MaxTimelineBytes + 1];   // said to be too large
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            foreach (var message in ManufacturePanel.TimelineMessages(data, run)) _send(message);
        }

        // Remove what the runs of one process added: its tagged objects, also hidden or locked ones, and the
        // layers left empty. The files stay.
        private void Clear(RhinoDoc doc, string kind)
        {
            string tag = kind == "laser" ? "almond:laser" : "almond:print", root = kind == "laser" ? "ALMOND-LASER" : "ALMOND-PRINT";
            var every = new ObjectEnumeratorSettings { NormalObjects = true, LockedObjects = true, HiddenObjects = true,
                                                       DeletedObjects = false, IncludeLights = false, VisibleFilter = false };
            var old = doc.Objects.GetObjectList(every).Where(o => !string.IsNullOrEmpty(o.Attributes.GetUserString(tag))).ToList();
            int deleted = 0;
            foreach (var o in old) if (doc.Objects.Delete(o, true, true)) deleted++;
            foreach (var layer in doc.Layers.Where(l => !l.IsDeleted && (l.FullPath == root || l.FullPath.StartsWith(root + "::", StringComparison.Ordinal)))
                                            .OrderByDescending(l => l.FullPath.Length).ToList())
            {
                var on = doc.Objects.FindByLayer(layer);
                if (on != null && on.Length > 0) continue;
                if (doc.Layers.Any(l => !l.IsDeleted && l.ParentLayerId == layer.Id)) continue;
                doc.Layers.Delete(layer.Index, true);
            }
            doc.Views.Redraw();
            string what = kind == "laser" ? "laser-cut sheets" : "3D-print preview";
            _send(new JObject { ["kind"] = "notice", ["cleared"] = kind, ["message"] = deleted > 0
                ? $"Removed the {what} from Rhino ({deleted} object{(deleted == 1 ? "" : "s")}). Undo brings {(kind == "laser" ? "them" : "it")} back; the files stay in their folder."
                : $"There is no {what} in this document." });
        }

        // Switch parts of the print preview on and off (its layers); nothing is deleted.
        private void Show(RhinoDoc doc, Dictionary<string, bool> shown)
        {
            int found = 0;
            foreach (var pair in shown)
            {
                int index = doc.Layers.FindByFullPath(pair.Key, -1);
                if (index < 0) continue;
                found++;
                var layer = doc.Layers[index];
                if (layer.IsVisible != pair.Value) layer.IsVisible = pair.Value;
            }
            doc.Views.Redraw();
            Send(found > 0 ? "notice" : "error", found > 0 ? "Preview updated in Rhino." : "There is no 3D-print preview in this document. Slice again.");
        }

        // Show the print preview in Rhino up to one print layer: the tool paths and layer lines above it are hidden.
        // The printed body and the supports are one mesh each, so they are hidden while the preview is cut.
        private void ShowUpTo(RhinoDoc doc, int upto)
        {
            var every = new ObjectEnumeratorSettings { NormalObjects = true, LockedObjects = true, HiddenObjects = true,
                                                       DeletedObjects = false, IncludeLights = false, VisibleFilter = false };
            var preview = doc.Objects.GetObjectList(every).Where(o => !string.IsNullOrEmpty(o.Attributes.GetUserString("almond:print"))).ToList();
            if (preview.Count == 0) { Send("error", "There is no 3D-print preview in this document. Slice again."); return; }
            int last = -1;
            foreach (var o in preview)
                if (int.TryParse(o.Attributes.GetUserString("almond:print_layer"), NumberStyles.Integer, CultureInfo.InvariantCulture, out int n))
                    last = Math.Max(last, n);
            bool all = upto < 0 || upto >= last;
            foreach (var o in preview)
            {
                bool layered = int.TryParse(o.Attributes.GetUserString("almond:print_layer"), NumberStyles.Integer, CultureInfo.InvariantCulture, out int n);
                bool whole = !layered && (o.ObjectType == ObjectType.Mesh);
                bool show = all || (layered ? n <= upto : !whole);
                if (show && o.IsHidden) doc.Objects.Show(o, true);
                else if (!show && !o.IsHidden) doc.Objects.Hide(o, true);
            }
            doc.Views.Redraw();
            Send("notice", all ? "Rhino shows the whole print preview again."
                : string.Format(CultureInfo.InvariantCulture, "Rhino shows the print up to layer {0} of {1}. The printed body and supports are hidden until you show all layers.",
                                upto + 1, last + 1));
        }

        private void OpenFolder(string kind)
        {
            if (!_folders.TryGetValue(kind, out string folder) || !Directory.Exists(folder))
            {
                Send("error", "The folder of that run is not known any more. Run it again to write the files.");
                return;
            }
            AlmondPlatform.OpenFolder(folder);
            Send("notice", "Opened " + folder);
        }
    }

    /// <summary>The command a request of the Manufacture workspace runs in, so that Rhino records one Undo for it.</summary>
    public sealed class AlmondManufactureActionCommand : Command
    {
        public override string EnglishName => "AlmondManufactureAction";
        protected override Result RunCommand(RhinoDoc doc, RunMode mode) => ManufactureWorkspace.Run(doc);
    }
}
