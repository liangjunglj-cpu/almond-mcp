using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

namespace RhinoAlmondBridge
{
    /// <summary>
    /// The few places where Windows and macOS differ. On Windows every member returns what the plugin used
    /// before it gained a macOS build, so Windows behaviour is unchanged.
    /// </summary>
    internal static class AlmondPlatform
    {
        internal static bool IsWindows => RuntimeInformation.IsOSPlatform(OSPlatform.Windows);
        internal static bool IsMac => RuntimeInformation.IsOSPlatform(OSPlatform.OSX);

        /// <summary>
        /// Almond's per-user data folder, the one <c>almond_mcp.paths.user_data_dir</c> uses: %LOCALAPPDATA%\Almond on
        /// Windows, ~/Library/Application Support/Almond on macOS. Spelled out for macOS because .NET's
        /// SpecialFolder.LocalApplicationData there is ~/.local/share before .NET 8, so the bridge and the MCP server
        /// would disagree about where the session token lives.
        /// </summary>
        internal static string UserDataDir
        {
            get
            {
                if (IsMac)
                    return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                        "Library", "Application Support", "Almond");
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Almond");
            }
        }

        /// <summary>Show a folder in Explorer (Windows) or Finder (macOS).</summary>
        internal static void OpenFolder(string dir)
        {
            if (IsWindows) Process.Start("explorer.exe", "\"" + dir + "\"");
            else
            {
                var info = new ProcessStartInfo(IsMac ? "open" : "xdg-open") { UseShellExecute = false };
#if NETFRAMEWORK
                info.Arguments = "\"" + dir + "\"";
#else
                info.ArgumentList.Add(dir);
#endif
                Process.Start(info)?.Dispose();
            }
        }

        /// <summary>
        /// The user's Documents folder, for the legacy library fallbacks. .NET 7 on macOS and Linux returns $HOME for
        /// SpecialFolder.MyDocuments (~/Documents only from .NET 8), so spell it out there.
        /// </summary>
        internal static string DocumentsDir => IsWindows
            ? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Documents");

        /// <summary>
        /// Monospace font for viewport text. Consolas ships with Windows; on macOS it comes only with Microsoft Office,
        /// so use Menlo, which every macOS has.
        /// </summary>
        internal static string MonoFont => IsWindows ? "Consolas" : "Menlo";

        /// <summary>
        /// Full path of a uv tool ("uv" or "uvx"), or null. Looks on PATH, then where uv's installers put it. A Rhino
        /// started from the Dock or Finder inherits launchd's minimal PATH (/usr/bin:/bin:...), so on macOS this also
        /// looks where Homebrew (Apple silicon, then Intel) installs.
        /// </summary>
        internal static string FindUvTool(string name)
        {
            var dirs = new List<string>((Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator));
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            dirs.Add(Path.Combine(home, ".local", "bin"));
            dirs.Add(Path.Combine(home, ".cargo", "bin"));
            string executable;
            if (IsWindows)
            {
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                dirs.Add(Path.Combine(local, "Microsoft", "WinGet", "Links"));
                executable = name + ".exe";
            }
            else
            {
                dirs.Add("/opt/homebrew/bin");
                dirs.Add("/usr/local/bin");
                executable = name;
            }
            foreach (var d in dirs)
            {
                if (string.IsNullOrWhiteSpace(d)) continue;
                try
                {
                    string candidate = Path.Combine(d.Trim().Trim('"'), executable);
                    if (File.Exists(candidate)) return candidate;
                }
                catch (ArgumentException) { }
            }
            return null;
        }

        /// <summary>Added when the bridge cannot get its port. macOS 12+ has a service of its own on port 5000.</summary>
        internal static string PortHint => IsMac
            ? " On a Mac this is usually AirPlay Receiver: turn it off in System Settings > General > AirDrop & Handoff, then restart Rhino."
            : "";

        /// <summary>
        /// Stop a process with what it started. uvx runs the engine as its child: on Windows uv's job object ends the
        /// child too, on macOS it would run on alone until its calculation is done.
        /// </summary>
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);

        /// <summary>
        /// Keep a socket out of the programs started later. On .NET Framework they inherit it, so that a solver that is
        /// still downloading when Rhino closes would hold the bridge's port and the next Rhino could not open it.
        /// </summary>
        internal static void KeepFromChildren(System.Net.Sockets.Socket socket)
        {
#if NETFRAMEWORK
            SetHandleInformation(socket.Handle, 1 /* HANDLE_FLAG_INHERIT */, 0);
#endif
        }

        internal static void Kill(Process process)
        {
#if NETFRAMEWORK
            process.Kill();
#else
            process.Kill(entireProcessTree: true);
#endif
        }

        /// <summary>One-line install hint for uv on this platform.</summary>
        internal static string InstallUvHint => IsWindows ? "winget install astral-sh.uv" : "brew install uv";
    }
}
