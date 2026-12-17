using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// The engine behind the manufacture commands (AlmondLaserCut, AlmondPrint3D), run out of
    /// process: <c>almond-mcp laser</c> or <c>almond-mcp print</c> (the same command line as
    /// <see cref="NativeSolver"/>, so the same uvx pin and the same ALMOND_SOLVER_COMMAND for
    /// development checkouts). The two sides talk in JSON lines: one request goes in; each
    /// {"step":"run","script":...} line coming back is a C# script to run in Rhino, answered with
    /// one line; {"step":"done",...} is the reply. The preparation itself (almond_mcp/manufacture)
    /// is the one the MCP tools use. No Rhino types here, so the conversation is tested without
    /// Rhino (tests/archive_host).
    /// </summary>
    internal static class ManufactureEngine
    {
        internal const int Protocol = 1;

        /// <summary>
        /// Run one request of <paramref name="subcommand"/> ("laser", "print") on the calling thread;
        /// <paramref name="name"/> is what messages call it. <paramref name="runScript"/> gets (script, what)
        /// and returns {"status":"success"} or a message; <paramref name="idle"/> is called while
        /// waiting (pump the message loop there); <paramref name="cancelled"/> stops the run.
        /// Never throws: failures come back as {"status":"error"|"cancelled","message":...}.
        /// </summary>
        internal static JObject Run(string subcommand, string name, JObject request, Func<string, string, JObject> runScript,
                                    Action idle, Func<bool> cancelled, int stepTimeoutMs)
        {
            var command = NativeSolver.Resolve(out string reason, subcommand);
            if (command == null) return Error(reason);
            request["protocol"] = Protocol;
            var info = new ProcessStartInfo(command.File, command.Arguments)
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            };
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            // as NativeSolver: let uv use the Windows certificate store unless the user chose otherwise
            if (!info.EnvironmentVariables.ContainsKey("UV_NATIVE_TLS") && !info.EnvironmentVariables.ContainsKey("UV_SYSTEM_CERTS"))
            {
                info.EnvironmentVariables["UV_SYSTEM_CERTS"] = "1";
                info.EnvironmentVariables["UV_NATIVE_TLS"] = "1";
            }
            Process process;
            try { process = Process.Start(info); }
            catch (Exception ex) { return Error("Could not start the " + name + " engine (" + command.Label + "): " + ex.Message); }
            using (process)
            {
                var stderr = process.StandardError.ReadToEndAsync();
                try
                {
                    // An engine that answers without reading (a wrong version, a crash at start) may already be gone:
                    // what it printed explains that better than the broken pipe, so read on.
                    try { Send(process, request); } catch (IOException) { }
                    while (true)
                    {
                        var read = Task.Run(() => process.StandardOutput.ReadLine());
                        var waited = Stopwatch.StartNew();
                        while (!read.Wait(40))
                        {
                            idle?.Invoke();
                            if (cancelled != null && cancelled())
                                return new JObject { ["protocol"] = Protocol, ["status"] = "cancelled", ["message"] = "Cancelled." };
                            if (waited.ElapsedMilliseconds > stepTimeoutMs)
                                return Error($"The {name} engine did not answer within {stepTimeoutMs / 1000} s ({command.Label}). " +
                                             "The first run downloads it; try again once that finishes.");
                        }
                        string line = read.Result;
                        if (line == null)
                        {
                            process.WaitForExit(2000);
                            string tail = stderr.Wait(2000) ? Tail(stderr.Result) : "";
                            return Error("The " + name + " engine returned no result (" + command.Label + ", exit " +
                                         (process.HasExited ? process.ExitCode.ToString() : "?") + ")." + (tail.Length > 0 ? " " + tail : ""));
                        }
                        JObject message = null;
                        try { message = JObject.Parse(line); } catch { }
                        string step = (string)message?["step"];
                        if (step == null) continue;                    // not ours: a stray line on stdout
                        if ((int?)message["protocol"] != Protocol)
                            return Error($"{name} protocol mismatch: the plugin speaks {Protocol}, the engine " +
                                         $"{(string)message["protocol"] ?? "?"}. Update almondbridge and almond-mcp together.");
                        if (step == "run")
                        {
                            JObject answer;
                            try { answer = runScript((string)message["script"] ?? "", (string)message["what"] ?? ""); }
                            catch (Exception ex) { answer = new JObject { ["status"] = "error", ["message"] = ex.Message }; }
                            Send(process, answer ?? new JObject { ["status"] = "error", ["message"] = "The script returned no result." });
                        }
                        else if (step == "done")
                        {
                            message["engine"] = command.Label;
                            process.WaitForExit(2000);
                            return message;
                        }
                    }
                }
                catch (IOException ex)
                {
                    // the process went away mid-conversation: its stderr says why
                    string tail = stderr.Wait(2000) ? Tail(stderr.Result) : "";
                    return Error("The " + name + " engine stopped (" + command.Label + "): " + (tail.Length > 0 ? tail : ex.Message));
                }
                catch (Exception ex)
                {
                    return Error("The " + name + " engine failed (" + command.Label + "): " + ex.GetBaseException().Message);
                }
                finally
                {
                    try { if (!process.HasExited) AlmondPlatform.Kill(process); } catch { }
                }
            }
        }

        private static void Send(Process process, JObject message)
        {
            // bytes, not StandardInput.Write: .NET Framework would encode in the console code page
            byte[] payload = new UTF8Encoding(false).GetBytes(message.ToString(Newtonsoft.Json.Formatting.None) + "\n");
            process.StandardInput.BaseStream.Write(payload, 0, payload.Length);
            process.StandardInput.BaseStream.Flush();
        }

        private static string Tail(string text)
        {
            var lines = (text ?? "").Split('\n').Select(l => l.Trim()).Where(l => l.Length > 0).ToList();
            return string.Join(" ", lines.Skip(Math.Max(0, lines.Count - 3)));
        }

        private static JObject Error(string message) =>
            new JObject { ["protocol"] = Protocol, ["status"] = "error", ["message"] = message };
    }
}
