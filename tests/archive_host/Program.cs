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
            var reply = LaserCutEngine.Run(Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[1])), (script, what) =>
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
