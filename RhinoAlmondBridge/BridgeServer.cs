using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// TCP Server that listens for incoming requests from the MCP server, on 127.0.0.1 only.
    /// Protocol: 4-byte big-endian length + UTF-8 JSON (at most MaxMessageBytes), one request per connection.
    /// Every request carries "token" (BridgeAuth: this Rhino session's token from
    /// %LOCALAPPDATA%\Almond\bridge.token) and an explicit "type"; anything else is refused before it
    /// reaches Rhino.
    /// Supported request types:
    ///   {"type": "ping"}  -> {"status": "ok", "bridge": "almondbridge", "version": ..., "protocol": 2}
    ///   {"type": "execute", "script": "C# code..."}
    ///   {"type": "validate", "guids": [...], "structure_type": "beam", ...}
    ///   {"type": "run_definition", "capsule_id": "...", "manifest_path": "...", ...}
    ///   {"type": "export_glb", "guids": [...], "output_path": "..."}
    ///   {"type": "place_furniture", "asset_id": "...", "file_path": "...", ...}
    ///   {"type": "place_drawing_asset", "asset_id": "...", "file_path": "...", ...}
    ///   {"type": "scene_state", "guids": [...]}  (read-only: tagged objects, rooms and the scene record)
    ///   {"type": "import_hatch_patterns", "file_path": "..."}
    ///   {"type": "apply_drawing_style", "recipe_id": "...", "layers": [...]}
    /// Runs on a background thread, marshals execution to Rhino UI thread.
    /// </summary>
    public class BridgeServer
    {
        private readonly int _port;
        internal const int MaxMessageBytes = 64 * 1024 * 1024;     // a model export is a few MB; refuse anything absurd
        private const int SocketTimeoutMs = 15000;                  // a silent client must not hold the listener
        internal const int Protocol = 2;                            // 2: token required, explicit type
        private Thread _listenerThread;
        private volatile bool _running;
        private StructuralValidator _validator;
        private GhDefinitionRunner _definitionRunner;
        private FurnitureAssetManager _drawingAssetManager;
        private DrawingStyleManager _drawingStyleManager;

        public BridgeServer(int port = 5000)
        {
            _port = port;
        }

        /// <summary>What AlmondMCPStatus reports: whether the listener really has the port.</summary>
        internal static volatile string Status = "starting";

        public void Start()
        {
            if (_running) return;
            _running = true;

            // Resolve the Grasshopper library directory from environment or default
            string libDir = Environment.GetEnvironmentVariable("RHINO_MCP_LIBRARY_DIR")
                ?? FindLibraryDirectory();
            string capsuleDir = Environment.GetEnvironmentVariable("RHINO_MCP_CAPSULE_DIR")
                ?? FindCapsuleDirectory();
            _validator = new StructuralValidator(libDir, capsuleDir);
            _definitionRunner = new GhDefinitionRunner(libDir, capsuleDir);
            string drawingAssetDir = Environment.GetEnvironmentVariable("RHINO_MCP_DRAWING_ASSET_DIR")
                ?? FindDrawingAssetDirectory();
            _drawingAssetManager = new FurnitureAssetManager(
                drawingAssetDir,
                "ALMOND-DRAW::ASSETS",
                "DRAWING",
                "drawing_asset",
                "drawing asset",
                new[] { ".skp", ".3dm", ".dwg", ".dxf", ".svg", ".png" }
            );
            _drawingStyleManager = new DrawingStyleManager();

            _listenerThread = new Thread(ListenLoop)
            {
                IsBackground = true,
                Name = "AlmondBridge_Listener"
            };
            _listenerThread.Start();
        }

        // Resolve a library dir the same way the Python server does:
        // env var (handled by callers) -> dev checkout near the assembly ->
        // per-user data dir (AlmondPlatform.UserDataDir\<name>, scaffolded by
        // `almond-mcp` on first run) -> legacy pre-0.2 location.
        private string FindDataDirectory(string name, string legacySubdir)
        {
            string directory = Path.GetDirectoryName(typeof(BridgeServer).Assembly.Location);
            for (int i = 0; i < 6 && directory != null; i++)
            {
                string candidate = Path.Combine(directory, name);
                if (Directory.Exists(candidate)) return candidate;
                directory = Path.GetDirectoryName(directory);
            }

            string userData = Path.Combine(AlmondPlatform.UserDataDir, name);
            if (Directory.Exists(userData)) return userData;

            return Path.Combine(
                AlmondPlatform.DocumentsDir,
                "Almond",
                legacySubdir,
                name
            );
        }

        private string FindLibraryDirectory() => FindDataDirectory("Grasshopperfiles", "");


        private string FindCapsuleDirectory() => FindDataDirectory("capsules", "mcp-rhino-plugin");

        private string FindDrawingAssetDirectory() => FindDataDirectory("DrawingAssetfiles", "mcp-rhino-plugin");

        public void Stop()
        {
            _running = false;
            BridgeAuth.Revoke();          // now, not when the listener thread next wakes: Rhino may exit first
        }

        private void ListenLoop()
        {
            var listener = new TcpListener(IPAddress.Loopback, _port);

            try
            {
                listener.Start();
                AlmondPlatform.KeepFromChildren(listener.Server);
            }
            catch (Exception ex)
            {
                Status = $"off, port {_port} is not available ({ex.Message})" + AlmondPlatform.PortHint;
                RhinoApp.WriteLine($"RhinoAlmondBridge: Failed to bind port {_port}: {ex.Message}" + AlmondPlatform.PortHint);
                _running = false;
                return;
            }

            listener.Server.ReceiveTimeout = 1000;
            try { BridgeAuth.Issue(); Status = $"listening on 127.0.0.1:{_port}"; }
            catch (Exception ex)
            {
                // without a token file no client can authenticate: say why, and do not serve unauthenticated
                Status = $"off, the bridge token could not be written ({ex.Message})";
                RhinoApp.WriteLine($"RhinoAlmondBridge: Could not write the bridge token ({ex.Message}); the bridge is off.");
                listener.Stop();
                _running = false;
                return;
            }
            RhinoApp.InvokeOnUiThread(new Action(() =>
            {
                RhinoApp.WriteLine($"RhinoAlmondBridge: TCP listener started on port {_port}.");
                RhinoApp.WriteLine("RhinoAlmondBridge: Ready to receive C# scripts from MCP server.");
            }));

            while (_running)
            {
                try
                {
                    if (!listener.Pending())
                    {
                        Thread.Sleep(100);
                        continue;
                    }

                    using (var client = listener.AcceptTcpClient())
                    using (var stream = client.GetStream())
                    {
                        client.ReceiveTimeout = SocketTimeoutMs;
                        client.SendTimeout = SocketTimeoutMs;
                        // Read length-prefixed message: 4-byte big-endian length + payload
                        var headerBytes = ReadExact(stream, 4);
                        if (headerBytes == null) continue;

                        long msgLength = ((long)headerBytes[0] << 24) | ((long)headerBytes[1] << 16) |
                                         ((long)headerBytes[2] << 8) | headerBytes[3];
                        if (msgLength <= 0 || msgLength > MaxMessageBytes)
                        {
                            Reply(stream, Refusal($"Message length {msgLength} bytes is outside 1..{MaxMessageBytes}."));
                            continue;
                        }

                        var payloadBytes = ReadExact(stream, (int)msgLength);
                        if (payloadBytes == null) continue;

                        string json = Encoding.UTF8.GetString(payloadBytes);
                        // authenticate before anything touches Rhino
                        string refusal = Authenticate(json);
                        if (refusal != null)
                        {
                            Reply(stream, refusal);
                            continue;
                        }

                        // Route based on request type
                        string responseJson = null;
                        var resetEvent = new ManualResetEventSlim(false);

                        RhinoApp.InvokeOnUiThread(new Action(() =>
                        {
                            responseJson = HandleRequest(json);
                            resetEvent.Set();
                        }));

                        // Wait up to 60 seconds (validation can take longer than
                        // scripts); run_definition requests may declare a larger
                        // timeout_s, honored here with a small grace margin.
                        double waitSeconds = 60;
                        try
                        {
                            var peek = JObject.Parse(json);
                            double? requested = peek.Value<double?>("timeout_s");
                            if (requested.HasValue && requested.Value > 0)
                                waitSeconds = Math.Max(waitSeconds, requested.Value + 10);
                        }
                        catch { /* malformed JSON is reported by HandleRequest */ }

                        if (!resetEvent.Wait(TimeSpan.FromSeconds(waitSeconds)))
                        {
                            var timeout = new { status = "error", message = $"Execution timed out ({waitSeconds:F0}s)." };
                            responseJson = JsonConvert.SerializeObject(timeout);
                        }

                        Reply(stream, responseJson);
                    }
                }
                catch (Exception ex)
                {
                    if (_running)
                        RhinoApp.WriteLine($"RhinoAlmondBridge: Connection error: {ex.Message}");
                }
            }

            listener.Stop();
            BridgeAuth.Revoke();
        }

        /// <summary>Length-prefixed UTF-8 reply.</summary>
        private static void Reply(NetworkStream stream, string json)
        {
            byte[] respBytes = Encoding.UTF8.GetBytes(json ?? "");
            byte[] respHeader = new byte[4];
            respHeader[0] = (byte)((respBytes.Length >> 24) & 0xFF);
            respHeader[1] = (byte)((respBytes.Length >> 16) & 0xFF);
            respHeader[2] = (byte)((respBytes.Length >> 8) & 0xFF);
            respHeader[3] = (byte)(respBytes.Length & 0xFF);
            stream.Write(respHeader, 0, 4);
            stream.Write(respBytes, 0, respBytes.Length);
            stream.Flush();
        }

        private static string Refusal(string message) =>
            JsonConvert.SerializeObject(new { status = "error", code = "refused", message });

        /// <summary>Null when the request is well formed and carries this session's token; else the refusal.</summary>
        internal static string Authenticate(string json)
        {
            JObject jobj;
            try { jobj = JObject.Parse(json); }
            catch (Exception) { return Refusal("The request is not a JSON object."); }
            if (!BridgeAuth.Verify(jobj.Value<string>("token")))
                return JsonConvert.SerializeObject(new
                {
                    status = "error", code = "unauthorized",
                    message = "The Almond bridge refused a request without this Rhino session's token. The MCP server reads it " +
                        "from " + BridgeAuth.TokenPath + ", which almondbridge writes when Rhino starts: update almond-mcp to the " +
                        "version matching almondbridge (uvx almond-mcp@latest), then restart your MCP client.",
                });
            if (string.IsNullOrWhiteSpace(jobj.Value<string>("type")))
                return Refusal("The request has no \"type\".");
            return null;
        }

        /// <summary>
        /// {"type": "wind_view", "action": "show" | "clear" | "status", "dir": frames folder}. The folder must lie
        /// in %TEMP%\almond-wind, where the wind engine writes its frames (an MCP server inside a packaged app
        /// writes to %LOCALAPPDATA% through a private copy Rhino cannot see): the view only reads the engine's files.
        /// </summary>
        private static string HandleWindView(JObject jobj)
        {
            string action = (jobj.Value<string>("action") ?? "show").ToLowerInvariant();
            if (action == "clear")
            {
                WindViewHost.Clear();
                return JsonConvert.SerializeObject(new { status = "success", action });
            }
            if (action == "status")
            {
                var v = WindViewHost.Current;
                return JsonConvert.SerializeObject(new { status = "success", action, showing = v != null, dir = v?.Folder, state = v?.State, done = v?.Done });
            }
            if (action != "show") return Refusal($"Unknown wind_view action '{action}'.");
            string dir = jobj.Value<string>("dir") ?? "";
            string root = System.IO.Path.GetFullPath(System.IO.Path.Combine(System.IO.Path.GetTempPath(), "almond-wind"));
            string full;
            try { full = System.IO.Path.GetFullPath(dir); } catch (Exception) { return Refusal("Not a folder path."); }
            if (!full.StartsWith(root + System.IO.Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                return Refusal("The wind view reads frames only from %TEMP%\\almond-wind.");
            if (!System.IO.Directory.Exists(full)) return Refusal("The frames folder does not exist.");
            WindViewHost.Show(full);
            return JsonConvert.SerializeObject(new { status = "success", action, dir = full });
        }

        /// <summary>
        /// Routes a JSON request to the appropriate handler based on the "type" field.
        /// </summary>
        private string HandleRequest(string json)
        {
            try
            {
                var jobj = JObject.Parse(json);
                string requestType = jobj.Value<string>("type") ?? "";

                switch (requestType.ToLower())
                {
                    case "place_drawing_asset":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Placing indexed drawing asset...");
                        var drawingAssetRequest = jobj.ToObject<FurniturePlacementRequest>();
                        var drawingAssetResult = _drawingAssetManager.Place(drawingAssetRequest);
                        return JsonConvert.SerializeObject(drawingAssetResult);

                    case "import_hatch_patterns":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Importing hatch patterns...");
                        string hatchFilePath = jobj.Value<string>("file_path") ?? "";
                        var hatchResult = _drawingAssetManager.ImportHatchPatterns(hatchFilePath);
                        return JsonConvert.SerializeObject(hatchResult);

                    case "apply_drawing_style":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Applying drawing layer style...");
                        var drawingStyleRequest = jobj.ToObject<DrawingStyleRequest>();
                        var drawingStyleResult = _drawingStyleManager.Apply(drawingStyleRequest);
                        return JsonConvert.SerializeObject(drawingStyleResult);

                    case "export_glb":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Exporting linked GLB...");
                        var exportRequest = jobj.ToObject<GlbExportRequest>();
                        var exportResult = new GlbExporter().Export(exportRequest);
                        return JsonConvert.SerializeObject(exportResult);

                    case "run_definition":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Running capsule definition...");
                        return HandleRunDefinition(jobj);

                    case "validate":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Running structural validation...");
                        var valRequest = jobj.ToObject<ValidationRequest>();
                        var valResult = _validator.Validate(valRequest);
                        RhinoApp.WriteLine($"RhinoAlmondBridge: Validation {valResult.Status}: {valResult.Verdict}");
                        return JsonConvert.SerializeObject(valResult);

                    case "structure_model":
                        return StructureModelExport.Handle(jobj);

                    case "set_support":
                        return SupportSpec.HandleSet(jobj);

                    case "structure_draw":
                        return StructureView.HandleDraw(jobj);

                    case "asset_placements":
                        return AssetPlacementExport.Handle(jobj);

                    case "scene_inventory":
                        return SceneMetadata.Inventory(jobj);

                    case "scene_state":
                        return SceneState.Handle(jobj);

                    case "scene_audit_overlay":
                        return SceneMetadata.Overlay(jobj);

                    case "structure_view":
                        RhinoApp.WriteLine("RhinoAlmondBridge: Structure view (Karamba live)...");
                        return StructureView.Handle(jobj);

                    case "wind_view":
                        return HandleWindView(jobj);

                    case "ping":
                        return JsonConvert.SerializeObject(new
                        {
                            status = "ok", bridge = "almondbridge", protocol = Protocol,
                            version = NativeSolver.PluginVersion, python_package = NativeSolver.PackageFor(NativeSolver.PluginVersion),
                        });

                    case "execute":
                        string script = jobj.Value<string>("script") ?? "";
                        var executor = new ScriptExecutor();
                        var execResult = executor.Execute(script);
                        return JsonConvert.SerializeObject(execResult);

                    default:
                        return Refusal($"Unknown request type '{requestType}'.");
                }
            }
            catch (Exception ex)
            {
                var error = new { status = "error", message = ex.Message, error_trace = ex.ToString() };
                return JsonConvert.SerializeObject(error);
            }
        }

        /// <summary>
        /// Handles {"type": "run_definition", "capsule_id": "...",
        ///          "manifest_path": "...", "inputs": {...},
        ///          "seed": 42, "timeout_s": 60}
        /// and answers with the exact payload contract from IMPLEMENTATION_PLAN.md:
        /// {"status": "ok|error", "capsule_id": "...", "outputs": {...},
        ///  "baked_guids": [], "analysis_method": "api|template|rule_based",
        ///  "confidence": "high|medium|low", "warnings": [], "error": null}
        /// </summary>
        private string HandleRunDefinition(JObject jobj)
        {
            string capsuleId = jobj.Value<string>("capsule_id");
            string manifestPath = jobj.Value<string>("manifest_path");
            var inputs = jobj["inputs"] as JObject;
            int? seed = jobj.Value<int?>("seed");
            double timeoutS = jobj.Value<double?>("timeout_s") ?? 60.0;

            string Respond(string status, string cid, Dictionary<string, object> outputs,
                List<string> bakedGuids, string method, string confidence,
                List<string> warnings, string error)
            {
                return JsonConvert.SerializeObject(new
                {
                    status = status,
                    capsule_id = cid,
                    outputs = outputs ?? new Dictionary<string, object>(),
                    baked_guids = bakedGuids ?? new List<string>(),
                    analysis_method = method,
                    confidence = confidence,
                    warnings = warnings ?? new List<string>(),
                    error = error,
                });
            }

            // Resolve the manifest: explicit path wins, else look up by capsule_id.
            if (string.IsNullOrEmpty(manifestPath) && !string.IsNullOrEmpty(capsuleId))
                manifestPath = _definitionRunner.FindManifestPath(capsuleId);

            if (string.IsNullOrEmpty(manifestPath))
            {
                return Respond("error", capsuleId, null, null, "template", "medium", null,
                    $"No manifest found for capsule_id '{capsuleId}' and no manifest_path given.");
            }

            // Manifest confidence drives the reported method/confidence pair:
            // api → high, template → medium, rule_based → low.
            string loadError;
            var manifest = GhDefinitionRunner.LoadManifest(manifestPath, out loadError);
            string analysisMethod = manifest?.Confidence ?? "template";
            string confidenceLevel =
                analysisMethod == "api" ? "high" :
                analysisMethod == "rule_based" ? "low" : "medium";

            if (manifest == null)
            {
                return Respond("error", capsuleId, null, null, analysisMethod,
                    confidenceLevel, null, loadError);
            }

            var runResult = _definitionRunner.Run(manifestPath, inputs, timeoutS, seed);

            return Respond(
                runResult.Status == "ok" ? "ok" : "error",
                runResult.CapsuleId ?? manifest.CapsuleId ?? capsuleId,
                runResult.Outputs,
                runResult.BakedGuids,
                analysisMethod,
                confidenceLevel,
                runResult.Warnings,
                runResult.Error);
        }

        /// <summary>
        /// Read exactly 'count' bytes from the stream, blocking until all bytes arrive.
        /// </summary>
        private byte[] ReadExact(NetworkStream stream, int count)
        {
            byte[] buffer = new byte[count];
            int offset = 0;
            while (offset < count)
            {
                int read = stream.Read(buffer, offset, count - offset);
                if (read == 0) return null; // Connection closed
                offset += read;
            }
            return buffer;
        }
    }
}
