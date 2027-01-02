using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using Rhino;
using Rhino.Display;
using Rhino.Geometry;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// Live wind view: draws the pedestrian-level wind field of a running (or finished) wind study in every
    /// viewport, refreshed while the solver runs. The solver is the Python engine (almond-mcp wind, or the MCP
    /// server's wind study); it writes a frames folder (almond_mcp/environment/wind/frames.py) and this conduit
    /// polls it on a thread-pool timer, so Rhino's UI thread only redraws. Nothing enters the document: bake a
    /// finished run with show_environment_result / the panel's Bake button.
    ///
    /// Plain RhinoCommon only (no Newtonsoft): the same source is compiled by the bridge's execute for
    /// development builds (almond_mcp/environment/wind/rhino_view.py).
    /// </summary>
    public class WindView : DisplayConduit
    {
        private static readonly Color[] Stops =
        {
            Color.FromArgb(30, 70, 255), Color.FromArgb(0, 180, 255), Color.FromArgb(0, 220, 180), Color.FromArgb(80, 220, 80),
            Color.FromArgb(200, 230, 0), Color.FromArgb(255, 220, 0), Color.FromArgb(255, 140, 0), Color.FromArgb(240, 40, 32),
        };

        private readonly string _dir;
        private uint _doc;                       // the model it was started over: it is drawn over no other one
        private Timer _timer;
        private int _busy;
        private int _grid = -1, _index = -1, _rows, _cols;
        private Point3d[] _points;
        private bool[] _valid;
        private volatile Mesh _mesh;
        private volatile Mesh _context;
        private volatile Line[] _contextEdges = new Line[0];
        private static readonly DisplayMaterial ContextMaterial = MakeContextMaterial();

        private static DisplayMaterial MakeContextMaterial()
        {
            var c = Color.FromArgb(236, 236, 232);
            // emission lifts the faces turned away from the viewport's light, which a plain material leaves black
            var m = new DisplayMaterial(c, 0.0)
            {
                IsTwoSided = true, BackDiffuse = c,
                Emission = Color.FromArgb(120, 120, 118), BackEmission = Color.FromArgb(120, 120, 118),
            };
            return m;
        }
        private volatile Line[] _arrows = new Line[0];
        private BoundingBox _box = BoundingBox.Empty;
        private volatile string _title = "Wind", _unit = "", _label = "", _state = "starting", _message = "";
        private double _vmin, _vmax = 2, _progress, _flowThroughs;
        private volatile bool _done;
        private bool _silent;
        public bool ShowArrows = true;
        public string Folder => _dir;
        public bool Done => _done;
        public string State => _state;

        public WindView(string folder)
        {
            _dir = folder;
        }

        public void Start()
        {
            _doc = RhinoDoc.ActiveDoc?.RuntimeSerialNumber ?? 0;
            Enabled = true;
            _timer = new Timer(_ => Poll(), null, 0, 150);
        }

        public void Stop()
        {
            _timer?.Dispose();
            _timer = null;
            Enabled = false;
            RhinoApp.InvokeOnUiThread(new Action(() => RhinoDoc.ActiveDoc?.Views.Redraw()));
        }

        public static Color Ramp(double t)
        {
            if (double.IsNaN(t)) return Color.FromArgb(160, 160, 160);
            t = Math.Max(0, Math.Min(1, t));
            double x = t * (Stops.Length - 1);
            int i = Math.Min(Stops.Length - 2, (int)x);
            double f = x - i;
            Color a = Stops[i], b = Stops[i + 1];
            return Color.FromArgb((int)(a.R + (b.R - a.R) * f), (int)(a.G + (b.G - a.G) * f), (int)(a.B + (b.B - a.B) * f));
        }

        // --- the frames folder ---------------------------------------------------------------------------

        private static string Field(string json, string key)
        {
            var m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*(\"((?:[^\"\\\\]|\\\\.)*)\"|[-0-9.eE+]+|true|false|null)");
            if (!m.Success) return null;
            return m.Groups[2].Success && m.Groups[1].Value.StartsWith("\"") ? Regex.Unescape(m.Groups[2].Value) : m.Groups[1].Value;
        }

        private static double Num(string json, string key, double fallback)
        {
            double v;
            var s = Field(json, key);
            return s != null && double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out v) ? v : fallback;
        }

        private static byte[] ReadShared(string path)
        {
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                var buf = new byte[fs.Length];
                int off = 0;
                while (off < buf.Length) { int n = fs.Read(buf, off, buf.Length - off); if (n <= 0) break; off += n; }
                return buf;
            }
        }

        private void Poll()
        {
            if (Interlocked.Exchange(ref _busy, 1) == 1) return;
            try
            {
                string statusPath = Path.Combine(_dir, "status.json");
                if (!File.Exists(statusPath)) return;
                string json;
                try { json = System.Text.Encoding.UTF8.GetString(ReadShared(statusPath)); } catch (IOException) { return; }
                int grid = (int)Num(json, "grid", -1), index = (int)Num(json, "index", -1);
                _state = Field(json, "state") ?? _state;
                _title = Field(json, "title") ?? _title;
                _unit = Field(json, "unit") ?? _unit;
                _label = Field(json, "label") ?? _label;
                _message = Field(json, "message") ?? "";
                _vmin = Num(json, "vmin", _vmin);
                _vmax = Num(json, "vmax", _vmax);
                _progress = Num(json, "progress", _progress);
                _flowThroughs = Num(json, "flow_throughs", _flowThroughs);
                bool done = Field(json, "done") == "true";
                bool changed = done != _done;
                // the solver writes several times a second; building the site can take it a minute or two
                bool silent = !done && DateTime.UtcNow - File.GetLastWriteTimeUtc(statusPath) > TimeSpan.FromMinutes(3);
                if (silent) _state = "no news from the solver, it has probably ended";
                changed |= silent != _silent;
                _silent = silent;
                _done = done;
                if (grid != _grid && grid >= 0 && LoadGrid()) { _grid = grid; _index = -1; changed = true; }
                if (index != _index && index > 0 && _points != null && LoadFrame()) { _index = index; changed = true; }
                if (done && _timer != null) _timer.Change(1000, 1000);       // finished: keep an eye out for a rerun only
                if (changed) RhinoApp.InvokeOnUiThread(new Action(() => RhinoDoc.ActiveDoc?.Views.Redraw()));
            }
            catch (Exception ex)
            {
                _message = ex.Message;
            }
            finally
            {
                Interlocked.Exchange(ref _busy, 0);
            }
        }

        private bool LoadGrid()
        {
            byte[] b;
            try { b = ReadShared(Path.Combine(_dir, "grid.bin")); } catch (IOException) { return false; }
            if (b.Length < 12 || b[0] != 'A' || b[1] != 'W' || b[2] != 'G' || b[3] != '1') return false;
            int rows = BitConverter.ToInt32(b, 4), cols = BitConverter.ToInt32(b, 8), n = rows * cols;
            if (rows <= 0 || cols <= 0 || b.Length < 12 + n * 13) return false;
            var pts = new Point3d[n];
            var valid = new bool[n];
            var box = BoundingBox.Empty;
            for (int i = 0; i < n; i++)
            {
                int o = 12 + i * 12;
                pts[i] = new Point3d(BitConverter.ToSingle(b, o), BitConverter.ToSingle(b, o + 4), BitConverter.ToSingle(b, o + 8));
                valid[i] = b[12 + n * 12 + i] != 0;
                if (valid[i]) box.Union(pts[i]);
            }
            _context = LoadContext(ref box);
            _rows = rows; _cols = cols; _points = pts; _valid = valid; _box = box;
            _mesh = null; _arrows = new Line[0];
            return true;
        }

        /// <summary>Optional massing that is not in the document (studies of blocks=...).</summary>
        private Mesh LoadContext(ref BoundingBox box)
        {
            string path = Path.Combine(_dir, "context.bin");
            if (!File.Exists(path)) return null;
            byte[] b;
            try { b = ReadShared(path); } catch (IOException) { return null; }
            if (b.Length < 8 || b[0] != 'A' || b[1] != 'W' || b[2] != 'C' || b[3] != '1') return null;
            int n = BitConverter.ToInt32(b, 4);
            if (n <= 0 || b.Length < 8 + n * 36) return null;
            var m = new Mesh();
            for (int t = 0; t < n; t++)
            {
                for (int k = 0; k < 3; k++)
                {
                    int o = 8 + (t * 9 + k * 3) * 4;
                    var p = new Point3d(BitConverter.ToSingle(b, o), BitConverter.ToSingle(b, o + 4), BitConverter.ToSingle(b, o + 8));
                    m.Vertices.Add(p);
                    box.Union(p);
                }
                m.Faces.AddFace(3 * t, 3 * t + 1, 3 * t + 2);
            }
            m.Normals.ComputeNormals();
            // outline: edges where the faces either side meet at an angle (no triangulation diagonals)
            var w = m.DuplicateMesh();
            w.Vertices.CombineIdentical(true, true);
            w.FaceNormals.ComputeFaceNormals();
            var edges = new List<Line>();
            var te = w.TopologyEdges;
            for (int i = 0; i < te.Count; i++)
            {
                int[] f = te.GetConnectedFaces(i);
                if (f.Length != 2 || Vector3d.VectorAngle(w.FaceNormals[f[0]], w.FaceNormals[f[1]]) > 0.35)
                    edges.Add(te.EdgeLine(i));
            }
            _contextEdges = edges.ToArray();
            return m;
        }

        private bool LoadFrame()
        {
            byte[] b;
            try { b = ReadShared(Path.Combine(_dir, "frame.bin")); } catch (IOException) { return false; }
            int n = _rows * _cols;
            if (b.Length < 8 + n * 12 || b[0] != 'A' || b[1] != 'W' || b[2] != 'F' || b[3] != '1') return false;
            var vals = new float[n];
            for (int i = 0; i < n; i++) vals[i] = BitConverter.ToSingle(b, 8 + i * 4);
            var mesh = new Mesh();
            double span = Math.Max(1e-9, _vmax - _vmin);
            var colors = new Color[n];
            for (int i = 0; i < n; i++)
            {
                mesh.Vertices.Add(_points[i]);
                colors[i] = Ramp(float.IsNaN(vals[i]) ? double.NaN : (vals[i] - _vmin) / span);
            }
            for (int r = 0; r + 1 < _rows; r++)
                for (int c = 0; c + 1 < _cols; c++)
                {
                    int a = r * _cols + c, bb = a + 1, d = a + _cols, e = d + 1;
                    if (_valid[a] && _valid[bb] && _valid[d] && _valid[e])
                        mesh.Faces.AddFace(a, bb, e, d);
                }
            mesh.VertexColors.SetColors(colors);
            mesh.Normals.ComputeNormals();
            // arrows on a sub-grid: direction of the mean wind, length by speed
            var arrows = new List<Line>();
            int stride = Math.Max(1, Math.Max(_rows, _cols) / 22);
            double cell = _cols > 1 ? _points[0].DistanceTo(_points[1]) : 1.0;
            double vmaxSpeed = 1e-9;
            for (int i = 0; i < n; i++)
            {
                double vx = BitConverter.ToSingle(b, 8 + n * 4 + i * 8), vy = BitConverter.ToSingle(b, 8 + n * 4 + i * 8 + 4);
                double s = Math.Sqrt(vx * vx + vy * vy);
                if (!double.IsNaN(s) && s > vmaxSpeed) vmaxSpeed = s;
            }
            for (int r = stride / 2; r < _rows; r += stride)
                for (int c = stride / 2; c < _cols; c += stride)
                {
                    int i = r * _cols + c;
                    if (!_valid[i]) continue;
                    double vx = BitConverter.ToSingle(b, 8 + n * 4 + i * 8), vy = BitConverter.ToSingle(b, 8 + n * 4 + i * 8 + 4);
                    double s = Math.Sqrt(vx * vx + vy * vy);
                    if (double.IsNaN(s) || s < 1e-6) continue;
                    double len = 0.85 * stride * cell * Math.Min(1.0, s / vmaxSpeed + 0.15);
                    var dir = new Vector3d(vx / s, vy / s, 0);
                    var p0 = _points[i] + new Vector3d(0, 0, 0.05 * cell) - dir * (0.5 * len);
                    var p1 = p0 + dir * len;
                    var side = Vector3d.CrossProduct(dir, Vector3d.ZAxis);
                    arrows.Add(new Line(p0, p1));
                    arrows.Add(new Line(p1, p1 - dir * (0.35 * len) + side * (0.2 * len)));
                    arrows.Add(new Line(p1, p1 - dir * (0.35 * len) - side * (0.2 * len)));
                }
            _mesh = mesh;
            _arrows = arrows.ToArray();
            return true;
        }

        // --- drawing -------------------------------------------------------------------------------------

        private bool Elsewhere(RhinoDoc doc) => _doc != 0 && doc != null && doc.RuntimeSerialNumber != _doc;

        protected override void CalculateBoundingBox(CalculateBoundingBoxEventArgs e)
        {
            if (_box.IsValid && !Elsewhere(e.RhinoDoc)) e.IncludeBoundingBox(_box);
        }

        // Zoom Extents asks here: a study of blocks has nothing in the model to zoom to
        protected override void CalculateBoundingBoxZoomExtents(CalculateBoundingBoxEventArgs e)
        {
            if (_box.IsValid && !Elsewhere(e.RhinoDoc)) e.IncludeBoundingBox(_box);
        }

        protected override void PostDrawObjects(DrawEventArgs e)
        {
            if (Elsewhere(e.RhinoDoc)) return;
            var ctx = _context;
            if (ctx != null)
            {
                e.Display.DrawMeshShaded(ctx, ContextMaterial);
                var ce = _contextEdges;
                if (ce.Length > 0) e.Display.DrawLines(ce, Color.FromArgb(90, 90, 90), 1);
            }
            var mesh = _mesh;
            if (mesh == null) return;
            e.Display.DrawMeshFalseColors(mesh);
            var arrows = _arrows;
            if (ShowArrows && arrows.Length > 0) e.Display.DrawLines(arrows, Color.FromArgb(40, 40, 48), 1);
        }

        protected override void DrawForeground(DrawEventArgs e)
        {
            if (Elsewhere(e.RhinoDoc)) return;
            var vp = e.Viewport.Bounds;
            int x = 18, y = 36, w = 16, h = Math.Min(220, Math.Max(90, vp.Height / 3));
            const int steps = 32;
            for (int i = 0; i < steps; i++)
            {
                double t = 1.0 - (i + 0.5) / steps;
                int y0 = y + i * h / steps, y1 = y + (i + 1) * h / steps;
                var c = Ramp(t);
                e.Display.Draw2dRectangle(new Rectangle(x, y0, w, Math.Max(1, y1 - y0)), c, 0, c);
            }
            var ink = Color.FromArgb(30, 30, 34);
            e.Display.Draw2dRectangle(new Rectangle(x, y, w, h), ink, 1, Color.Transparent);
            for (int k = 0; k <= 4; k++)
            {
                double v = _vmin + (_vmax - _vmin) * k / 4.0;
                int ty = y + h - k * h / 4;
                e.Display.Draw2dLine(new System.Drawing.Point(x + w, ty), new System.Drawing.Point(x + w + 4, ty), ink, 1);
                e.Display.Draw2dText(v.ToString(_vmax - _vmin <= 4 ? "0.0" : "0", CultureInfo.InvariantCulture) + (k == 4 && _unit != "-" ? " " + _unit : ""),
                                     ink, new Point2d(x + w + 7, ty - 7), false, 12);
            }
            e.Display.Draw2dText(_title, ink, new Point2d(x, y - 22), false, 13);
            string line = _state == "error" ? "Error: " + _message
                : _done ? (_label + " - " + _state)
                : (_label + " - " + _state + string.Format(CultureInfo.InvariantCulture, " - {0:0.0} flow-throughs - {1:0}%", _flowThroughs, _progress * 100));
            e.Display.Draw2dText(line, ink, new Point2d(x, y + h + 8), false, 12);
            e.Display.Draw2dText("Almond wind (BETA) - indicative, not a certified wind study", Color.FromArgb(110, 110, 118),
                                 new Point2d(x, y + h + 26), false, 11);
        }
    }

    /// <summary>One wind view at a time per Rhino session.</summary>
    public static class WindViewHost
    {
        private static WindView _view;

        public static WindView Current => _view;

        public static void Show(string folder)
        {
            Clear();
            _view = new WindView(folder);
            _view.Start();
        }

        public static void Clear()
        {
            _view?.Stop();
            _view = null;
        }
    }
}
