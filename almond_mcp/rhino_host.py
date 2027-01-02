"""Where Rhino 8, its Yak CLI, installed packages and MCP client configs live on Windows and macOS.

Used by ``almond-mcp doctor`` only, to tell a user what it found and what to run next. Every function takes the
platform from ``sys.platform`` at call time, so tests can switch it. Nothing here installs or changes anything.

Locations (macOS ones still need confirming on a Mac, see docs/macos-test-checklist.md):

========================  ==============================================  ==========================================================
                          Windows                                         macOS
========================  ==============================================  ==========================================================
Rhino 8                   %ProgramFiles%\\Rhino 8\\System\\Rhino.exe      /Applications/Rhino 8.app (or ~/Applications)
Yak CLI                   %ProgramFiles%\\Rhino 8\\System\\Yak.exe        Rhino 8.app/Contents/Resources/bin/yak
Installed packages        %APPDATA%\\McNeel\\Rhinoceros\\packages\\8.0    ~/Library/Application Support/McNeel/Rhinoceros/packages/8.0
Claude Desktop config     %APPDATA%\\Claude\\claude_desktop_config.json   ~/Library/Application Support/Claude/claude_desktop_config.json
========================  ==============================================  ==========================================================
"""
from __future__ import annotations

import json
import os
import posixpath
import shutil
import subprocess
import sys
from pathlib import Path

BRIDGE_PACKAGE = "almondbridge"
# The PATH a macOS app started from the Dock or Finder gets from launchd. A bare "uvx" in an MCP client config only
# resolves if uvx is in one of these, which Homebrew's /opt/homebrew/bin and uv's ~/.local/bin are not.
LAUNCHD_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


def is_windows() -> bool:
    return sys.platform == "win32"


def is_mac() -> bool:
    return sys.platform == "darwin"


def supported() -> bool:
    """Rhino 8 runs on Windows and macOS only."""
    return is_windows() or is_mac()


def _program_files() -> Path:
    return Path(os.environ.get("ProgramFiles") or r"C:\Program Files")


def _roaming() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))


def _mac_app_support() -> Path:
    return Path.home() / "Library" / "Application Support"


def rhino_app_candidates() -> list[Path]:
    """Standard install locations: Rhino.exe on Windows, the Rhino 8.app bundle on macOS."""
    if is_windows():
        return [_program_files() / "Rhino 8" / "System" / "Rhino.exe"]
    if is_mac():
        return [Path("/Applications/Rhino 8.app"), Path.home() / "Applications" / "Rhino 8.app"]
    return []


def find_rhino() -> Path | None:
    return next((p for p in rhino_app_candidates() if p.exists()), None)


def yak_for(rhino: Path) -> Path:
    """The Yak CLI that ships with a Rhino install (found by ``find_rhino``)."""
    if rhino.suffix.lower() == ".exe":
        return rhino.with_name("Yak.exe")
    return rhino / "Contents" / "Resources" / "bin" / "yak"


def find_yak() -> Path | None:
    rhino = find_rhino()
    if rhino is None:
        return None
    yak = yak_for(rhino)
    return yak if yak.exists() else None


def yak_install_command(yak: Path | None = None) -> str:
    """The headless install command to show the user (a shell line for their platform)."""
    if yak is None:
        rhino = find_rhino() or (rhino_app_candidates() or [None])[0]
        yak = yak_for(rhino) if rhino is not None else None
    if yak is None:
        return f"_PackageManager in Rhino, search {BRIDGE_PACKAGE}"
    if is_windows():
        return f'& "{yak}" install {BRIDGE_PACKAGE}'
    return f'"{yak}" install {BRIDGE_PACKAGE}'


def packages_dir() -> Path | None:
    """The folder where Rhino 8's Package Manager installs packages, one subfolder per package and version."""
    if is_windows():
        return _roaming() / "McNeel" / "Rhinoceros" / "packages" / "8.0"
    if is_mac():
        return _mac_app_support() / "McNeel" / "Rhinoceros" / "packages" / "8.0"
    return None


def installed_bridge_versions() -> list[str]:
    """almondbridge versions in the package folder (Rhino loads the newest unless told otherwise)."""
    root = packages_dir()
    folder = root / BRIDGE_PACKAGE if root is not None else None
    if folder is None or not folder.is_dir():
        return []
    return sorted(entry.name for entry in folder.iterdir() if entry.is_dir())


def claude_desktop_config() -> Path | None:
    if is_windows():
        return _roaming() / "Claude" / "claude_desktop_config.json"
    if is_mac():
        return _mac_app_support() / "Claude" / "claude_desktop_config.json"
    return None


def claude_desktop_almond_command(config: Path | None = None) -> str | None:
    """The ``command`` of the Almond entry in Claude Desktop's config, or None when there is no such entry."""
    config = config or claude_desktop_config()
    if config is None:
        return None
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return None
    for name, entry in servers.items():
        if isinstance(entry, dict) and (name.lower() == "almond" or "almond-mcp" in " ".join(map(str, entry.get("args") or []))):
            command = entry.get("command")
            return command if isinstance(command, str) else None
    return None


def bare_command_unreachable_from_dock(command: str) -> str | None:
    """On macOS, where a bare command (``uvx``) resolves in this shell when a Dock-launched app cannot find it.

    Returns the full path to put in the config instead, or None when there is no problem (not macOS, already a
    path, not installed, or installed in launchd's PATH).
    """
    if not is_mac() or not command or "/" in command:
        return None
    found = shutil.which(command)
    if found is None:
        return None
    return None if posixpath.dirname(found) in LAUNCHD_PATH else found  # macOS paths are POSIX


def port_owner(port: int) -> str | None:
    """The name of the process listening on 127.0.0.1:<port>, on macOS (via lsof); None when unknown.

    macOS 12+ AirPlay Receiver (process ControlCenter) listens on port 5000, the bridge's port.
    """
    if not is_mac():
        return None
    try:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fc"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    names = [line[1:] for line in out.splitlines() if line.startswith("c") and len(line) > 1]
    return ", ".join(dict.fromkeys(names)) or None


def describe_port_owner(owner: str | None) -> str:
    if not owner:
        return ""
    if "ControlCenter" in owner or "AirPlay" in owner:
        return (f"port is held by {owner} (AirPlay Receiver): turn it off in System Settings > General > "
                "AirDrop & Handoff, then restart Rhino")
    return f"port is held by {owner}"
