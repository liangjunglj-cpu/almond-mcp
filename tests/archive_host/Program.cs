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
        if (args[0] == "--open-folder")
        {
            try { AlmondPlatform.OpenFolder(args[1]); Console.WriteLine("opened"); }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); Environment.ExitCode = 1; }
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
