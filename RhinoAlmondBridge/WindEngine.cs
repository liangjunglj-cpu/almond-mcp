using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// One conversation with the live wind engine, run out of process: <c>almond-mcp wind</c> (the command line of
    /// <see cref="NativeSolver"/>, with the optional wind packages). One request goes in; {"step":"started"} and
    /// {"step":"frame"} lines come back while it runs, {"step":"done"} ends it. Unlike the other engines this one
    /// works beside Rhino for a minute or more, so it is read on its own thread and can be stopped. No Rhino types
    /// here, so the conversation is tested without Rhino (tests/archive_host).
    /// </summary>
    internal sealed class WindEngine
    {
        internal const int Protocol = 1;
        private readonly Process _process;
        private readonly string _label;
        private readonly object _write = new object();
        private Task _written = Task.CompletedTask;     // what has been sent so far
        private DateTime? _stopped;

        private WindEngine(Process process, string label) { _process = process; _label = label; }

        /// <summary>
        /// The uvx arguments with the wind packages: "almond-mcp@0.9.1 wind" has neither pyopencl nor numba, which
        /// are the optional extra [wind]. Any other command line (ALMOND_SOLVER_COMMAND) is used as it is.
        /// </summary>
        internal static string Arguments(string arguments)
        {
            var m = Regex.Match(arguments, @"^almond-mcp(?:@(\S+))? wind$");
            if (!m.Success) return arguments;
            return "--from \"almond-mcp[wind]" + (m.Groups[1].Success ? "==" + m.Groups[1].Value : "") + "\" almond-mcp wind";
        }

        /// <summary>
        /// Start one request. <paramref name="onStep"/> gets every line before the last, <paramref name="onDone"/> the
        /// last one or {"status":"error","message":...}, exactly once; both are called on the reading thread. The
        /// time limit is for silence between lines: the first run downloads the solver, which can take minutes.
        /// Returns null when the engine could not start (onDone has then been called).
        /// </summary>
        internal static WindEngine Start(JObject request, Action<JObject> onStep, Action<JObject> onDone,
                                         int firstLineMs = 900000, int nextLineMs = 300000, int stopMs = 60000)
        {
            var command = NativeSolver.Resolve(out string reason, "wind");
            if (command == null) { onDone(Error(reason)); return null; }
            request["protocol"] = Protocol;
            request["stop_on_eof"] = true;                     // a closed Rhino ends the run
            var info = new ProcessStartInfo(command.File, Arguments(command.Arguments))
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            };
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            // as NativeSolver: let uv use the system certificate store unless the user chose otherwise
            if (!info.EnvironmentVariables.ContainsKey("UV_NATIVE_TLS") && !info.EnvironmentVariables.ContainsKey("UV_SYSTEM_CERTS"))
            {
                info.EnvironmentVariables["UV_SYSTEM_CERTS"] = "1";
                info.EnvironmentVariables["UV_NATIVE_TLS"] = "1";
            }
            Process process;
            try { process = Process.Start(info); }
            catch (Exception ex) { onDone(Error("Could not start the wind engine (" + command.Label + "): " + ex.Message)); return null; }
            var engine = new WindEngine(process, command.Label);
            engine.Send(request);                              // before anybody can ask for a stop
            var thread = new Thread(() =>
            {
                JObject last;
                try { last = engine.Converse(onStep, firstLineMs, nextLineMs, stopMs); }
                catch (Exception ex) { last = Error("The wind engine failed (" + command.Label + "): " + ex.GetBaseException().Message); }
                finally { engine.End(); }
                onDone(last);
            }) { IsBackground = true, Name = "Almond wind engine" };
            thread.Start();
            return engine;
        }

        /// <summary>Ask a run to finish with the mean so far; it still answers with its result.</summary>
        internal void Stop()
        {
            if (_stopped.HasValue) return;
            _stopped = DateTime.UtcNow;
            Send(new JObject { ["step"] = "stop" });
        }

        private JObject Converse(Action<JObject> onStep, int firstLineMs, int nextLineMs, int stopMs)
        {
            var stderr = _process.StandardError.ReadToEndAsync();
            bool first = true;
            while (true)
            {
                var read = Task.Run(() => _process.StandardOutput.ReadLine());
                var waited = Stopwatch.StartNew();
                while (!read.Wait(200))
                {
                    if (_stopped.HasValue && (DateTime.UtcNow - _stopped.Value).TotalMilliseconds > stopMs)
                        return Error("The wind study was stopped before it had a result.");
                    if (waited.ElapsedMilliseconds > (first ? firstLineMs : nextLineMs))
                        return Error($"The wind engine did not answer within {(first ? firstLineMs : nextLineMs) / 1000} s ({_label}). " +
                                     "The first run downloads it; try again once that finishes.");
                }
                string line = read.Result;
                if (line == null)
                {
                    _process.WaitForExit(2000);
                    string tail = stderr.Wait(2000) ? Tail(stderr.Result) : "";
                    if (tail.Contains("invalid choice: 'wind'"))
                        return Error("The installed Almond solver is too old for the wind study (" + _label + "). Update almondbridge and almond-mcp together.");
                    return Error("The wind engine returned no result (" + _label + ", exit " +
                                 (_process.HasExited ? _process.ExitCode.ToString() : "?") + ")." + (tail.Length > 0 ? " " + tail : ""));
                }
                JObject message = null;
                try { message = JObject.Parse(line); } catch (Newtonsoft.Json.JsonException) { }
                string step = (string)message?["step"];
                if (step == null) continue;                        // not ours: a stray line on stdout
                if ((int?)message["protocol"] != Protocol)
                    return Error($"Wind protocol mismatch: the plugin speaks {Protocol}, the engine {(string)message["protocol"] ?? "?"}. " +
                                 "Update almondbridge and almond-mcp together.");
                first = false;
                if (step == "done") return message;
                onStep(message);
            }
        }

        // Written in order on a background thread, never by the caller: while uvx downloads the solver nobody reads, and
        // a request with many objects fills the pipe. A Stop that waited for it would freeze Rhino until the download ends.
        private void Send(JObject message)
        {
            // bytes, not StandardInput.Write: .NET Framework would encode in the console code page
            byte[] payload = new UTF8Encoding(false).GetBytes(message.ToString(Newtonsoft.Json.Formatting.None) + "\n");
            lock (_write)
            {
                _written = _written.ContinueWith(_ => {
                    try
                    {
                        _process.StandardInput.BaseStream.Write(payload, 0, payload.Length);
                        _process.StandardInput.BaseStream.Flush();
                    }
                    catch (Exception) { /* the process has ended: its last line or its stderr says why */ }
                }, TaskScheduler.Default);
            }
        }

        // Close stdin first: the engine ends itself on that (stop_on_eof), also when uvx runs it as a child process.
        private void End()
        {
            // A process that has not even read its request is ended at once: closing a pipe that is being written waits too.
            Task written;
            lock (_write) written = _written;
            bool read = written.Wait(500);
            try { if (read) _process.StandardInput.Close(); } catch (Exception) { }
            try { if (!read || !_process.WaitForExit(5000)) AlmondPlatform.Kill(_process); } catch (Exception) { }
            _process.Dispose();
        }

        private static string Tail(string text)
        {
            var lines = (text ?? "").Split('\n').Select(l => l.Trim()).Where(l => l.Length > 0).ToList();
            return string.Join(" ", lines.Skip(Math.Max(0, lines.Count - 3)));
        }

        private static JObject Error(string message) =>
            new JObject { ["protocol"] = Protocol, ["step"] = "done", ["status"] = "error", ["message"] = message };
    }
}
