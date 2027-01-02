using System;
using System.Threading;
using System.IO;
using Newtonsoft.Json;
using RhinoAlmondBridge;

class Program
{
    static void Main(string[] args)
    {
        if (args[0] == "--settings")
        {
            try { Console.WriteLine(AnalysisSettings.Parse(File.ReadAllText(args[1])).ToJson().ToString(Formatting.None)); }
            catch(Exception ex) { Console.Error.WriteLine(ex.Message); Environment.ExitCode=1; }
            return;
        }
        if (args[0] == "--package")
        {
            Console.WriteLine(NativeSolver.PackageFor(args[1]));
            return;
        }
        if (args[0] == "--solve")
        {
            // the panel's process boundary: request file -> almond-mcp solve -> reply on stdout
            var reply = NativeSolver.RunAsync(Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[1])), 120000).GetAwaiter().GetResult();
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(reply.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--laser")
        {
            // the AlmondLaserCut command's process boundary: request file -> almond-mcp laser -> reply on stdout.
            // Standing in for Rhino, each script "runs" by writing the file it would write: the solids
            // (args[2]) for the export, a count of the rows it was handed for the bake.
            string solids = args.Length > 2 ? File.ReadAllText(args[2]) : null;
            var ran = new Newtonsoft.Json.Linq.JArray();
            var reply = ManufactureEngine.Run("laser", "laser-cut", Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[1])), (script, what) =>
            {
                ran.Add(what);
                if (solids == null) return new Newtonsoft.Json.Linq.JObject { ["status"] = "runtime_error", ["message"] = "Nothing to prepare: sélection vide." };
                string target = System.Text.RegularExpressions.Regex.Match(script, @"File\.WriteAllText\(@""([^""]+)""").Groups[1].Value;
                var source = System.Text.RegularExpressions.Regex.Match(script, @"ReadAllLines\(@""([^""]+)""");
                if (!source.Success) File.WriteAllText(target, solids);
                else
                {
                    var rows = File.ReadAllLines(source.Groups[1].Value);
                    int curves = 0, boards = 0;
                    foreach (var row in rows) { if (row.StartsWith("C")) curves++; else if (row.StartsWith("B")) boards++; }
                    File.WriteAllText(target, "{\"curves\":" + curves + ",\"solids\":" + boards + ",\"failed_solids\":0,\"replaced\":0,\"sheets_bbox\":null}");
                }
                return new Newtonsoft.Json.Linq.JObject { ["status"] = "success" };
            }, null, () => false, 120000);
            reply["ran"] = ran;
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(reply.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--print")
        {
            // the AlmondPrint3D command's process boundary: request file -> almond-mcp print -> reply on stdout.
            // Standing in for Rhino: the export "runs" by copying the meshes (args[2] json, args[3] binary) to
            // where the script would write them, the bake by counting what it was handed.
            var ran = new Newtonsoft.Json.Linq.JArray();
            var reply = ManufactureEngine.Run("print", "3D-print", Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[1])), (script, what) =>
            {
                ran.Add(what);
                if (args.Length < 4) return new Newtonsoft.Json.Linq.JObject { ["status"] = "runtime_error", ["message"] = "Nothing to print: sélection vide." };
                string target = System.Text.RegularExpressions.Regex.Match(script, @"File\.WriteAllText\(@""([^""]+)""").Groups[1].Value;
                var source = System.Text.RegularExpressions.Regex.Match(script, @"File\.OpenRead\(@""([^""]+)""");
                if (!source.Success)
                {
                    File.Copy(args[2], target, true);
                    File.Copy(args[3], System.Text.RegularExpressions.Regex.Match(script, @"FileStream\(@""([^""]+)""").Groups[1].Value, true);
                }
                else
                {
                    using (var reader = new BinaryReader(File.OpenRead(source.Groups[1].Value)))
                    {
                        reader.ReadBytes(4);
                        File.WriteAllText(target, "{\"curves\":" + reader.ReadInt32() + ",\"meshes\":1,\"replaced\":0,\"preview_bbox\":null}");
                    }
                }
                return new Newtonsoft.Json.Linq.JObject { ["status"] = "success" };
            }, null, () => false, 120000);
            reply["ran"] = ran;
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(reply.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--panel")
        {
            // the Manufacture workspace's checks (ManufacturePanel): what the page sent (args[2], a JSON file) as
            // the engine request, or an engine reply as the page is told it. A refusal is {"error": its sentence}.
            Newtonsoft.Json.Linq.JToken result;
            try
            {
                var input = Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[2]));
                switch (args[1])
                {
                    case "laser": result = RhinoAlmondBridge.ManufacturePanel.Laser(input); break;
                    case "print": result = RhinoAlmondBridge.ManufacturePanel.Print(input); break;
                    case "kind": result = RhinoAlmondBridge.ManufacturePanel.Kind(input); break;
                    case "shown": result = Newtonsoft.Json.Linq.JObject.FromObject(RhinoAlmondBridge.ManufacturePanel.Shown(input)); break;
                    case "reply-laser": result = RhinoAlmondBridge.ManufacturePanel.Reply("laser", input); break;
                    case "reply-print": result = RhinoAlmondBridge.ManufacturePanel.Reply("print", input); break;
                    case "upto": result = RhinoAlmondBridge.ManufacturePanel.UpTo(input); break;
                    case "timeline":
                    {
                        // {"file": path} -> the messages that carry it to the page, with each piece's length
                        var path = (string)input["file"];
                        var data = path == null ? null : File.ReadAllBytes(path);
                        var told = RhinoAlmondBridge.ManufacturePanel.TimelineMessages(data, "run");
                        result = new Newtonsoft.Json.Linq.JArray(told);
                        break;
                    }
                    default: throw new InvalidOperationException("unknown check " + args[1]);
                }
            }
            catch (InvalidOperationException ex) { result = new Newtonsoft.Json.Linq.JObject { ["error"] = ex.Message }; }
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(result.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--platform")
        {
            // The bridge's OS-dependent answers, for tests/test_macos_runtime.py on a real Mac.
            var info = new Newtonsoft.Json.Linq.JObject
            {
                ["is_windows"] = AlmondPlatform.IsWindows,
                ["is_mac"] = AlmondPlatform.IsMac,
                ["user_data_dir"] = AlmondPlatform.UserDataDir,
                ["token_path"] = BridgeAuth.TokenPath,
                ["documents_dir"] = AlmondPlatform.DocumentsDir,
                ["temp_dir"] = Path.GetTempPath(),
                ["mono_font"] = AlmondPlatform.MonoFont,
                ["uvx"] = AlmondPlatform.FindUvTool("uvx"),
                ["uv"] = AlmondPlatform.FindUvTool("uv"),
                ["install_uv_hint"] = AlmondPlatform.InstallUvHint,
                ["framework"] = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
            };
            Console.WriteLine(info.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--token")
        {
            // A Rhino session's token lifecycle: issue, re-issue (replaces the file), then revoke on a stdin line.
            // Writes to the real per-user folder, so tests run it only with HOME pointed at a scratch folder.
            BridgeAuth.Issue();
            string first = File.ReadAllText(BridgeAuth.TokenPath).Trim();
            BridgeAuth.Issue();
            string second = File.ReadAllText(BridgeAuth.TokenPath).Trim();
            var issued = new Newtonsoft.Json.Linq.JObject
            {
                ["path"] = BridgeAuth.TokenPath,
                ["replaced"] = first != second,
                ["verifies"] = BridgeAuth.Verify(second),
                ["old_rejected"] = !BridgeAuth.Verify(first),
                ["temp_left"] = File.Exists(BridgeAuth.TokenPath + ".tmp"),
            };
            Console.WriteLine(issued.ToString(Formatting.None));
            Console.Out.Flush();
            Console.ReadLine();
            BridgeAuth.Revoke();
            Console.WriteLine(File.Exists(BridgeAuth.TokenPath) ? "still-present" : "revoked");
            return;
        }
        if (args[0] == "--kill-tree")
        {
            // Cancelling a run: args[1] args[2] starts a process that starts another and prints its id.
            var info = new System.Diagnostics.ProcessStartInfo(args[1], args[2]) { UseShellExecute = false, RedirectStandardOutput = true };
            using (var parent = System.Diagnostics.Process.Start(info))
            {
                Console.WriteLine(parent.StandardOutput.ReadLine());
                AlmondPlatform.Kill(parent);
                parent.WaitForExit();
            }
            return;
        }
        if (args[0] == "--open-folder")
        {
            try { AlmondPlatform.OpenFolder(args[1]); Console.WriteLine("opened"); }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); Environment.ExitCode = 1; }
            return;
        }
        if (args[0] == "--port-probe")
        {
            // the bridge's listener, then a child that outlives this process: does the child hold the port?
            var listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0);
            listener.Start();
            if (args.Length < 4) AlmondPlatform.KeepFromChildren(listener.Server);       // a 4th argument: as it was before
            var child = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(args[1], args[2])
                { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true });
            Console.WriteLine(((System.Net.IPEndPoint)listener.LocalEndpoint).Port + " " + child.Id);
            return;
        }
        if (args[0] == "--wind-arguments")
        {
            Console.WriteLine(WindEngine.Arguments(args[1]));
            return;
        }
        if (args[0] == "--wind")
        {
            // the Wind workspace's process boundary: request file -> almond-mcp wind -> every line on stdout as the
            // workspace gets it. args[2] stops the run at the first frame in that state, as does a line "stop" on stdin.
            string stopAt = args.Length > 2 ? args[2] : null;
            int dones = 0;
            var ended = new ManualResetEventSlim();
            var output = new StreamWriter(Console.OpenStandardOutput(), new System.Text.UTF8Encoding(false)) { AutoFlush = true };
            WindEngine engine = null;
            engine = WindEngine.Start(Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[1])), step =>
            {
                lock (output) output.WriteLine(step.ToString(Formatting.None));
                if (stopAt != null && (string)step["state"] == stopAt) engine?.Stop();
            }, done => { dones++; lock (output) output.WriteLine(done.ToString(Formatting.None)); ended.Set(); });
            if (stopAt == null)
                new Thread(() => { string line; while ((line = Console.In.ReadLine()) != null) if (line.Trim() == "stop")
                {
                    var took = System.Diagnostics.Stopwatch.StartNew();
                    engine?.Stop();                                // Rhino's UI thread calls this: it must return at once
                    Console.Error.WriteLine("stop returned after " + took.ElapsedMilliseconds + " ms");
                } }) { IsBackground = true }.Start();
            ended.Wait();
            Thread.Sleep(100);
            Environment.ExitCode = dones == 1 ? 0 : 1;             // the workspace counts on exactly one answer
            return;
        }
        if (args[0] == "--wind-panel")
        {
            // the Wind workspace's checks (WindPanel), as --panel does for the Manufacture workspace
            Newtonsoft.Json.Linq.JToken told;
            try
            {
                var input = Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[2]));
                switch (args[1])
                {
                    case "study": told = WindPanel.Study(input); break;
                    case "scope": told = WindPanel.Scope(input); break;
                    case "run_id": told = WindPanel.RunId(input); break;
                    case "live_folder": told = WindPanel.NewLiveFolder(); break;
                    case "metric": told = WindPanel.Metric(input); break;
                    case "result": told = WindPanel.Result(input); break;
                    case "message": told = WindPanel.Message(input); break;
                    case "folder": told = WindPanel.NewLiveFolder(); break;
                    default: throw new InvalidOperationException("unknown check " + args[1]);
                }
            }
            catch (InvalidOperationException ex) { told = new Newtonsoft.Json.Linq.JObject { ["error"] = ex.Message }; }
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(told.ToString(Formatting.None));
            return;
        }
        if (args[0] == "--mesh")
        {
            try
            {
                var mesh = ArchiveMeshData.Decode(File.ReadAllBytes(args[1]), args[2]);
                Console.OutputEncoding = new System.Text.UTF8Encoding(false);   // names may be non-ASCII
                Console.WriteLine(JsonConvert.SerializeObject(mesh));
            }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); Environment.ExitCode = 1; }
            return;
        }
        using (var server = new ArchiveHttpServer(args[0]))
        {
            server.Start();
            Console.WriteLine(server.Url);
            Console.Out.Flush();
            if (args.Length > 1 && args[1] == "--serve") new ManualResetEvent(false).WaitOne();
            else Console.ReadLine();
        }
    }
}
