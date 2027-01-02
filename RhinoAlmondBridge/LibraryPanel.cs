using System;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Eto.Drawing;
using Eto.Forms;
using Rhino;
using Rhino.ApplicationSettings;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace RhinoAlmondBridge
{
    // Stable panel identity: Rhino remembers the user's dock position across sessions.
    [Guid("dfe280c6-7e79-4afd-9f3d-729034d5b9b1")]
    public class AlmondLibraryPanel : Panel
    {
        public static Guid PanelId => typeof(AlmondLibraryPanel).GUID;
        private WebView _view;
        private readonly Panel _body = new Panel();
        private Uri _archive;
        private readonly string _session = Guid.NewGuid().ToString("N");
        private bool _ready;
        internal static string StartPage = "home";
        private string _page = StartPage;
        private readonly AnalysisWorkspace _analysis;
        private readonly EnvironmentWorkspace _environment;
        private readonly ManufactureWorkspace _manufacture;
        private readonly WindWorkspace _wind;
        private bool _disposed;
        private string _lastPalette;
        private string _lastDisplay;
        private readonly UITimer _displayTimer;

        public AlmondLibraryPanel()
        {
            _analysis = new AnalysisWorkspace(reply => {
                if (_ready && _view != null) _view.RunScript("window.almondAnalysisReceive && window.almondAnalysisReceive(" +
                    JsonConvert.SerializeObject(reply,new JsonSerializerSettings{StringEscapeHandling=StringEscapeHandling.EscapeHtml}) + ");");
            });
            // Replies are posted, never sent inline: several environment requests answer from inside DocumentLoading,
            // and a synchronous ExecuteScript there deadlocks the web view.
            _environment = new EnvironmentWorkspace(reply => {
                string script = "window.almondEnvironmentReceive && window.almondEnvironmentReceive(" +
                    JsonConvert.SerializeObject(reply,new JsonSerializerSettings{StringEscapeHandling=StringEscapeHandling.EscapeHtml}) + ");";
                Eto.Forms.Application.Instance.AsyncInvoke(() => { if (_ready && _view != null && !_disposed) _view.RunScript(script); });
            });
            // Posted for the same reason; progress lines also arrive while a job pumps Rhino's message loop.
            _manufacture = new ManufactureWorkspace(reply => {
                string script = "window.almondManufactureReceive && window.almondManufactureReceive(" +
                    JsonConvert.SerializeObject(reply,new JsonSerializerSettings{StringEscapeHandling=StringEscapeHandling.EscapeHtml}) + ");";
                Eto.Forms.Application.Instance.AsyncInvoke(() => { if (_ready && _view != null && !_disposed) _view.RunScript(script); });
            });
            _wind = new WindWorkspace(reply => {
                string script = "window.almondWindReceive && window.almondWindReceive(" +
                    JsonConvert.SerializeObject(reply,new JsonSerializerSettings{StringEscapeHandling=StringEscapeHandling.EscapeHtml}) + ");";
                Eto.Forms.Application.Instance.AsyncInvoke(() => { if (_ready && _view != null && !_disposed) _view.RunScript(script); });
            });
            MinimumSize = new Size(280, 240);
            Content = _body;
            RhinoApp.AppSettingsChanged += AppearanceChanged;
            // Eto's UI timer also catches detail-viewport activation and document switches.
            // Read only: never change a viewport, document material, or render settings.
            _displayTimer = new UITimer { Interval = 0.5 };
            _displayTimer.Elapsed += (s, e) => SendDisplayMode();
            _displayTimer.Start();
            LoadArchive();
        }

        protected override void Dispose(bool disposing)
        {
            _disposed = true;
            if (disposing) {
                RhinoApp.AppSettingsChanged -= AppearanceChanged;
                _displayTimer.Stop();
                _displayTimer.Dispose();
                _wind.Dispose();
            }
            base.Dispose(disposing);
        }

        private string Palette()
        {
            string palette = HostPalette(out Color background);
            BackgroundColor = _body.BackgroundColor = background;
            return palette;
        }

        // Rhino's panel colours and font as the JSON the pages' panel-theme.js reads.
        internal static string HostPalette(out Color background)
        {
            Func<PaintColor,string> colour = key => {
                var c = AppearanceSettings.GetPaintColor(key, true);
                return $"#{c.R:X2}{c.G:X2}{c.B:X2}";
            };
            var bg = AppearanceSettings.GetPaintColor(PaintColor.PanelBackground, true);
            background = Color.FromArgb(bg.R, bg.G, bg.B);
            return JsonConvert.SerializeObject(new {
                paper = colour(PaintColor.PanelBackground), ink = colour(PaintColor.TextEnabled),
                control = colour(PaintColor.NormalStart), field = colour(PaintColor.EditBoxBackground),
                line = colour(PaintColor.NormalBorder), hover = colour(PaintColor.HotStart),
                accent = colour(PaintColor.PressedEnd), tab = colour(PaintColor.InactiveTabBackground),
                font = AppearanceSettings.DefaultFontFaceName
            }, new JsonSerializerSettings { StringEscapeHandling = StringEscapeHandling.EscapeHtml });
        }

        private Uri PanelUrl() => new Uri(_archive, "?panel=1&bridge=" + _session +
            "&palette=" + Uri.EscapeDataString(Palette()) + "#" + _page);

        private void SendDisplayMode()
        {
            if (_disposed || !_ready || _view == null || !Visible) return;
            var viewport = RhinoDoc.ActiveDoc?.Views.ActiveView?.ActiveViewport;
            var mode = viewport?.DisplayMode;
            string style = "material";
            bool supported = false;
            if (mode != null) {
                if (mode.Id == Rhino.Display.DisplayModeDescription.GhostedId) { style = "ghosted"; supported = true; }
                else if (mode.Id == Rhino.Display.DisplayModeDescription.AmbientOcclusionId) { style = "arctic"; supported = true; }
                else if (mode.Id == Rhino.Display.DisplayModeDescription.RenderedId || mode.Id == Rhino.Display.DisplayModeDescription.RenderedShadowsId) { style = "rendered"; supported = true; }
                else if (mode.Id == Rhino.Display.DisplayModeDescription.ShadedId) { style = "shaded"; supported = true; }
            }
            var payload = JsonConvert.SerializeObject(new {
                style, supported, name = mode?.LocalName ?? "No active viewport",
                id = mode?.Id.ToString() ?? "", viewport = viewport?.Id.ToString() ?? ""
            }, new JsonSerializerSettings { StringEscapeHandling = StringEscapeHandling.EscapeHtml });
            if (payload == _lastDisplay) return;
            _view.RunScript("window.almondDisplayReceive && window.almondDisplayReceive(" + payload + ");");
            _lastDisplay = payload;
        }

        private void AppearanceChanged(object sender, EventArgs e)
        {
            // Defer until Rhino has applied its colours. No global appearance is changed.
            Application.Instance.AsyncInvoke(() => {
                if (_disposed || !_ready || _view == null) return;
                var palette = Palette();
                if (palette == _lastPalette) return;
                _view.RunScript("window.almondThemeReceive && window.almondThemeReceive(" + palette + ");");
                _lastPalette = palette;
            });
        }

        private void LoadArchive()
        {
            try
            {
                _archive = new Uri(AlmondLibraryCommand.ArchiveUrl);
                _ready = false;
                var view = new WebView(); // Edge WebView2 on Windows, WKWebView on macOS.
                view.DocumentLoaded += (s, e) => {
                    _ready = e.Uri != null && e.Uri.Scheme == _archive.Scheme && e.Uri.Authority == _archive.Authority && e.Uri.AbsolutePath == "/";
                    if (_ready) {
                        _lastPalette = null; _lastDisplay = null; AppearanceChanged(s, EventArgs.Empty); SendDisplayMode();
                        // requests are taken from here on: a page that asks Rhino for something as it opens waits for this
                        Application.Instance.AsyncInvoke(() => {
                            if (_ready && _view != null && !_disposed) _view.RunScript("window.dispatchEvent(new Event('almond-rhino-ready'));");
                        });
                    }
                };
                view.DocumentLoading += (s, e) =>
                {
                    if (!e.IsMainFrame || e.Uri == null) return;
                    bool local = e.Uri.Scheme == _archive.Scheme && e.Uri.Authority == _archive.Authority;
                    if (local && e.Uri.AbsolutePath.StartsWith("/almond-action/", StringComparison.Ordinal))
                    {
                        e.Cancel = true;
                        // The capability exists only in this panel's URL; the HTTP host
                        // has no placement endpoint and continues to accept GET/HEAD only.
                        var action = Regex.Match(e.Uri.AbsolutePath, "^/almond-action/" + _session + "/(drag|place)/(clean|light|original)/(gen-[a-z0-9-]{1,100})$");
                        if (_ready && action.Success)
                            LibraryPlacement.Request(action.Groups[3].Value, action.Groups[1].Value == "drag", action.Groups[2].Value);
                        var analysis = Regex.Match(e.Uri.AbsolutePath,"^/almond-action/"+_session+"/karamba/(status|capture|analyze|highlight|export|clear_view|results|set_support)$");
                        if (_ready && analysis.Success)
                        {
                            try {
                                string query=e.Uri.Query;
                                if(!query.StartsWith("?data=",StringComparison.Ordinal) || query.Length>12000) return;
                                _analysis.Request(analysis.Groups[1].Value,Uri.UnescapeDataString(query.Substring(6)));
                            } catch(Exception ex) { RhinoApp.WriteLine("Almond analysis: {0}",ex.Message); }
                        }
                        var environment = Regex.Match(e.Uri.AbsolutePath,"^/almond-action/"+_session+"/environment/(catalogue|construction|browse_epw|site|climate|setpoints|define_room|remove_room|assign|clear_construction|select_room|clear_view|rooms|run|charts|compare|open_folder|tutorial)$");
                        if (_ready && environment.Success)
                        {
                            try {
                                string query=e.Uri.Query;
                                if(!query.StartsWith("?data=",StringComparison.Ordinal) || query.Length>12000) return;
                                _environment.Request(environment.Groups[1].Value,Uri.UnescapeDataString(query.Substring(6)));
                            } catch(Exception ex) { RhinoApp.WriteLine("Almond environment: {0}",ex.Message); }
                        }
                        var manufacture = Regex.Match(e.Uri.AbsolutePath,"^/almond-action/"+_session+"/manufacture/(laser|print|clear|show|show_upto|open_folder)$");
                        if (_ready && manufacture.Success)
                        {
                            try {
                                string query=e.Uri.Query;
                                if(!query.StartsWith("?data=",StringComparison.Ordinal) || query.Length>12000) return;
                                _manufacture.Request(manufacture.Groups[1].Value,Uri.UnescapeDataString(query.Substring(6)));
                            } catch(Exception ex) { RhinoApp.WriteLine("Almond manufacture: {0}",ex.Message); }
                        }
                        var wind = Regex.Match(e.Uri.AbsolutePath,"^/almond-action/"+_session+"/wind/(hello|browse_epw|set_ground|clear_ground|plan|run|stop|bake|clear_view|open_folder)$");
                        if (_ready && wind.Success)
                        {
                            try {
                                string query=e.Uri.Query;
                                if(!query.StartsWith("?data=",StringComparison.Ordinal) || query.Length>12000) return;
                                _wind.Request(wind.Groups[1].Value,Uri.UnescapeDataString(query.Substring(6)));
                            } catch(Exception ex) { RhinoApp.WriteLine("Almond wind: {0}",ex.Message); }
                        }
                        return;
                    }
                    // Keep the archive in the panel. Downloads and source pages use the browser.
                    if (local && e.Uri.AbsolutePath == "/") return;
                    e.Cancel = true;
                    OpenExternal(e.Uri.AbsoluteUri);
                };
                view.OpenNewWindow += (s, e) => { if (e.Uri != null) OpenExternal(e.Uri.AbsoluteUri); };
                _body.Content = view;
                _view = view;
                view.Url = PanelUrl();
            }
            catch (Exception ex)
            {
                _view?.Dispose();
                _view = null;
                var fallback = new DynamicLayout { Padding = new Padding(8), Spacing = new Size(4, 4) };
                var browser = new Button { Text = "Open in browser" };
                browser.Click += (s, e) => OpenExternal(null);
                var reload = new Button { Text = "Reload" };
                reload.Click += (s, e) => LoadArchive();
                fallback.AddSeparateRow(browser, reload);
                fallback.Add(new Label { Text = "The embedded archive could not start.\n\n" + ex.Message, Wrap = WrapMode.Word });
                _body.Content = fallback;
                RhinoApp.WriteLine("Almond Library panel: {0}", ex.Message);
            }
        }
        internal void ShowPage(string page)
        {
            if (page!="home" && page!="library" && page!="karamba" && page!="environment" && page!="manufacture" && page!="wind") return;
            _page=page;
            if(_ready) _view.RunScript("location.hash="+JsonConvert.SerializeObject(page)+";");
            else if(_view!=null) _view.Url=PanelUrl();
        }

        private void OpenExternal(string url)
        {
            try { AlmondLibraryCommand.OpenBrowser(url); }
            catch (Exception ex) { RhinoApp.WriteLine("Almond Library browser: {0}", ex.Message); }
        }
    }
}
