using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.Commands;
using Rhino.DocObjects;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// The Wind workspace of the Almond panel (BETA): one wind over the buildings of the model, drawn live in the
    /// viewports while it is solved. The solver is <c>almond-mcp wind</c> (<see cref="WindEngine"/>), the same engine
    /// as the analyze_wind MCP tool; <see cref="WindView"/> draws its frames. Nothing enters the document until the
    /// result is added with one undoable action. What the page may ask for is checked in <see cref="WindPanel"/>.
    /// </summary>
    internal sealed class WindWorkspace : IDisposable
    {
        private readonly Action<JObject> _send;
        // the objects marked as ground, for this Rhino session (object ids belong to the document they came from)
        private readonly List<Guid> _ground = new List<Guid>();
        private uint _groundDoc;
        private WindEngine _run;
        private object _preparing;      // the run whose buildings are being read; replaced or emptied when it is stopped
        private JObject _last;
        private string _epw = "";
        private bool _busy, _disposed;

        internal WindWorkspace(Action<JObject> send)
        {
            _send = reply => { if (!_disposed) send(reply); };
            RhinoDoc.ActiveDocumentChanged += OnDocument;
        }

        // the marked ground belongs to one model: the page must not go on counting it in another
        private void OnDocument(object sender, DocumentEventArgs e) =>
            Eto.Forms.Application.Instance.AsyncInvoke(() => { if (!_disposed && !_busy) Ground(""); });

        /// <summary>A closed panel has nobody to show a result to: end the run. The view stays until it is cleared.</summary>
        public void Dispose()
        {
            _disposed = true;
            RhinoDoc.ActiveDocumentChanged -= OnDocument;
            _run?.Stop();
        }

        internal void Request(string action, string json)
        {
            JObject input;
            try { input = string.IsNullOrWhiteSpace(json) ? new JObject() : JObject.Parse(json); }
            catch (Newtonsoft.Json.JsonException ex) { Send("error", "Bad request: " + ex.Message); return; }
            if (action == "stop")
            {
                if (_preparing != null)
                {
                    _preparing = null; _busy = false;
                    Send("notice", "Stopped. The wind study had not started yet, so there is no result.");
                }
                else if (_run == null) Send("error", "No wind study is running.");
                else { _run.Stop(); Progress("Stopping: saving the average so far…"); }
                return;
            }
            if (action == "hello") { Hello(); return; }
            if (_busy) { Send("busy", "The wind workspace is still working. Wait for it to finish, or press Stop."); return; }
            // Posted, not run here: the request arrives inside the web view's navigation event.
            Eto.Forms.Application.Instance.AsyncInvoke(() => {
                try { Handle(action, input); }
                catch (Exception ex) { Fail(ex.Message); }
            });
        }

        private void Handle(string action, JObject input)
        {
            if (_busy) { Send("busy", "The wind workspace is still working. Wait for it to finish, or press Stop."); return; }
            if (Command.InCommand()) { Send("error", "Finish the current Rhino command first."); return; }
            var doc = RhinoDoc.ActiveDoc;
            if (doc == null && action != "browse_epw") { Send("error", "Open a Rhino model first."); return; }
            switch (action)
            {
                case "browse_epw": BrowseEpw(); break;
                case "set_ground": SetGround(doc); break;
                case "clear_ground": _ground.Clear(); Ground("Ground cleared. Only layers and names that say terrain or ground count now."); break;
                case "plan": Study(doc, input, false); break;
                case "run": Study(doc, input, true); break;
                case "bake": Bake(doc, input); break;
                case "clear_view": WindViewHost.Clear(); doc.Views.Redraw(); Send("notice", "Live view cleared. The result is kept and can still be added to the model."); break;
                case "open_folder": OpenFolder(input); break;
                default: Send("error", "Unknown action " + action); break;
            }
        }

        private void Send(string kind, string message) => _send(new JObject { ["kind"] = kind, ["message"] = message });
        private void Progress(string message) => _send(new JObject { ["kind"] = "progress", ["message"] = message });
        private void Fail(string message) { _busy = false; Send("error", message); }

        // The page asks for this each time it loads: a run may be going on, or the last result be there to show.
        private void Hello()
        {
            _send(new JObject { ["kind"] = "hello", ["running"] = _run != null || _preparing != null, ["busy"] = _busy, ["ground"] = CurrentGround().Count, ["result"] = _last });
            if (_busy) return;
            string epw = RememberedWeather();
            if (epw.Length > 0 && File.Exists(epw)) Eto.Forms.Application.Instance.AsyncInvoke(() => ReadWeather(epw));
        }

        // --- weather -------------------------------------------------------------------------------------

        // The same setting as the Environment workspace, so that a project needs its weather file chosen once.
        private const string WeatherKey = "EnvironmentWeatherFile";
        private static string RememberedWeather()
        {
            try { return RhinoAlmondBridgePlugin.Instance?.Settings.GetString(WeatherKey, "") ?? ""; }
            catch (Exception) { return ""; }
        }
        private static void RememberWeather(string path)
        {
            try { RhinoAlmondBridgePlugin.Instance?.Settings.SetString(WeatherKey, path ?? ""); }
            catch (Exception) { }
        }

        private void BrowseEpw()
        {
            var dialog = new Eto.Forms.OpenFileDialog { Title = "EnergyPlus weather file" };
            dialog.Filters.Add(new Eto.Forms.FileFilter("EnergyPlus weather (*.epw)", ".epw"));
            if (dialog.ShowDialog(Rhino.UI.RhinoEtoApp.MainWindow) != Eto.Forms.DialogResult.Ok) { Send("notice", "No weather file chosen."); return; }
            RememberWeather(dialog.FileName);
            ReadWeather(dialog.FileName);
        }

        private void ReadWeather(string path)
        {
            if (_busy) return;
            _epw = path;
            Ask(new JObject { ["action"] = "rose", ["epw_path"] = path }, "Reading the wind in the weather file…", reply => {
                reply["kind"] = "weather";
                reply["file"] = Path.GetFileName(_epw);
                _send(reply);
            });
        }

        // --- the site ------------------------------------------------------------------------------------

        private List<Guid> CurrentGround()
        {
            var doc = RhinoDoc.ActiveDoc;
            if (doc == null || doc.RuntimeSerialNumber != _groundDoc) return new List<Guid>();
            return _ground.Where(id => doc.Objects.FindId(id) is RhinoObject o && !o.IsDeleted).ToList();
        }

        private void Ground(string message) =>
            _send(new JObject { ["kind"] = "ground", ["count"] = CurrentGround().Count, ["message"] = message });

        private void SetGround(RhinoDoc doc)
        {
            var selected = doc.Objects.GetSelectedObjects(false, false).Select(o => o.Id).ToList();
            if (selected.Count == 0) { Send("error", "Select the ground surface or terrain in Rhino first, then press this again."); return; }
            _ground.Clear(); _ground.AddRange(selected); _groundDoc = doc.RuntimeSerialNumber;
            Ground($"{selected.Count} object{(selected.Count == 1 ? "" : "s")} will count as ground.");
        }

        private static string Temp(string ext)
        {
            string dir = Path.Combine(Path.GetTempPath(), "almond-wind", "panel");
            Directory.CreateDirectory(dir);
            return Path.Combine(dir, Guid.NewGuid().ToString("N") + ext);
        }

        // Export the chosen objects with the package's own script, then check the site or run the study.
        private void Study(RhinoDoc doc, JObject input, bool run)
        {
            var request = WindPanel.Study(input);
            var ground = CurrentGround();
            var guids = new List<Guid>();
            if (WindPanel.Scope(input) == "selected")
            {
                guids.AddRange(doc.Objects.GetSelectedObjects(false, false).Select(o => o.Id));
                if (guids.Count == 0) { Send("error", "Select the buildings in Rhino first, or study everything that is visible."); return; }
                guids = guids.Union(ground).ToList();
            }
            string exported = Temp(".json");
            _busy = true;
            object mine = run ? new object() : null;
            _preparing = mine;
            Progress("Reading the buildings…");
            Task.Run(async () => {
                JObject reply;
                try
                {
                    reply = await NativeSolver.RunAsync(new JObject { ["action"] = "export_script", ["guids"] = new JArray(guids.Select(g => g.ToString())),
                                                                      ["out"] = exported }, 900000, "environment").ConfigureAwait(false);
                }
                catch (Exception ex) { reply = new JObject { ["status"] = "error", ["message"] = ex.Message }; }
                Eto.Forms.Application.Instance.AsyncInvoke(() => {
                    // stopped meanwhile; another request may be using the workspace by now, so leave its state alone
                    if (run && !ReferenceEquals(_preparing, mine)) { Delete(exported); return; }
                    _preparing = null;
                    try
                    {
                        if (_disposed) { _busy = false; return; }
                        if ((string)reply["status"] != "ok") throw new InvalidOperationException(WindPanel.Message(reply));
                        var result = new ScriptExecutor().Execute((string)reply["script"]);
                        if (result.Status != "success") throw new InvalidOperationException("The model could not be read: " + result.Message);
                        request["export_path"] = exported;
                        request["terrain_guids"] = new JArray(ground.Select(g => g.ToString()));
                        if (run) Run(request, exported);
                        else Ask(With(request, "plan"), "Checking the site…", answer => { var plan = (JObject)answer["plan"]; plan["kind"] = "plan"; _send(plan); }, exported);
                    }
                    catch (Exception ex) { Delete(exported); Fail(ex.Message); }
                });
            });
        }

        private static JObject With(JObject request, string action) { request["action"] = action; return request; }
        private static void Delete(string path) { try { if (path != null) File.Delete(path); } catch (IOException) { } catch (UnauthorizedAccessException) { } }

        // One short question to the engine, answered on Rhino's UI thread.
        private void Ask(JObject request, string doing, Action<JObject> then, string scratch = null)
        {
            _busy = true;
            Progress(doing);
            WindEngine.Start(request, step => { }, reply => Eto.Forms.Application.Instance.AsyncInvoke(() => {
                _busy = false;
                try
                {
                    if ((string)reply["status"] != "success") { Send("error", WindPanel.Message(reply)); return; }
                    if (!_disposed) then(reply);
                }
                catch (Exception ex) { Send("error", ex.Message); }
                finally { Delete(scratch); }
            }));
        }

        // --- the run -------------------------------------------------------------------------------------

        private void Run(JObject request, string exported)
        {
            string frames = WindPanel.NewLiveFolder();
            With(request, "run");
            request["frames_dir"] = frames;
            request["image"] = true;
            Progress("Starting the wind solver. The first time, it is downloaded, which can take a few minutes…");
            _run = WindEngine.Start(request, step => Eto.Forms.Application.Instance.AsyncInvoke(() => {
                if (_disposed) return;
                if ((string)step["step"] == "started") { WindViewHost.Show(frames); Progress("Building the wind tunnel around the site…"); return; }
                _send(new JObject { ["kind"] = "frame", ["state"] = step["state"], ["progress"] = step["progress"] });
            }), reply => Eto.Forms.Application.Instance.AsyncInvoke(() => {
                _run = null; _busy = false;
                Delete(exported);
                if ((string)reply["status"] != "success")
                {
                    if (WindViewHost.Current?.Folder == frames) WindViewHost.Clear();
                    Send("error", WindPanel.Message(reply));
                    return;
                }
                _last = WindPanel.Result(reply);
                _send(_last);
            }));
        }

        private void Bake(RhinoDoc doc, JObject input)
        {
            string path = Temp(".txt");
            Ask(new JObject { ["action"] = "bake", ["run_id"] = WindPanel.RunId(input), ["metric"] = WindPanel.Metric(input), ["draw_path"] = path,
                                ["units_to_m"] = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Meters) },
                "Adding the result to the model…", reply => {
                    if (RhinoDoc.ActiveDoc?.RuntimeSerialNumber != doc.RuntimeSerialNumber) { Send("error", "Another model is open now. Nothing was added."); return; }
                    var drawn = new ScriptExecutor().Execute((string)reply["script"]);
                    if (drawn.Status != "success") { Send("error", "The result could not be drawn: " + drawn.Message); return; }
                    WindViewHost.Clear();            // the same plane drawn twice would flicker
                    doc.Views.Redraw();
                    Send("notice", $"Added to the model on layer {(string)reply["layer"]}. The colours show in a shaded view. Undo removes it.");
                }, path);
        }

        private void OpenFolder(JObject input)
        {
            Ask(new JObject { ["action"] = "run_dir", ["run_id"] = WindPanel.RunId(input) }, "Opening the folder…", reply => {
                string dir = (string)reply["run_dir"] ?? "";
                if (!Directory.Exists(dir)) { Send("error", "The folder of that run is gone."); return; }
                AlmondPlatform.OpenFolder(dir);
                Send("notice", "Opened the folder with the images and the numbers of this run.");
            });
        }
    }

    public sealed class AlmondWindCommand : Command
    {
        public override string EnglishName => "AlmondWind";
        protected override Result RunCommand(RhinoDoc doc, RunMode mode)
        {
            try
            {
                AlmondLibraryCommand.OpenPanel(doc, "wind");
                RhinoApp.WriteLine("Almond Wind (BETA): where the wind speeds up around your buildings and where it is sheltered. " +
                                   "Indicative, for one wind direction at a time; not a certified wind study.");
                return Result.Success;
            }
            catch (Exception ex) { RhinoApp.WriteLine(ex.Message); return Result.Failure; }
        }
    }
}
