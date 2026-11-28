"""Rhino 8 / Yak / package / MCP-client discovery for doctor, with the platform mocked (runs on any OS)."""
import json
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from almond_mcp import bridge_client, cli, rhino_host


@pytest.fixture
def mac(monkeypatch, tmp_path):
    monkeypatch.setattr(rhino_host.sys, "platform", "darwin")
    monkeypatch.setattr(rhino_host.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


@pytest.fixture
def win(monkeypatch, tmp_path):
    monkeypatch.setattr(rhino_host.sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    return tmp_path


def test_windows_locations(win):
    rhino = win / "Program Files" / "Rhino 8" / "System" / "Rhino.exe"
    assert rhino_host.rhino_app_candidates() == [rhino]
    assert rhino_host.packages_dir() == win / "Roaming" / "McNeel" / "Rhinoceros" / "packages" / "8.0"
    assert rhino_host.claude_desktop_config() == win / "Roaming" / "Claude" / "claude_desktop_config.json"
    assert rhino_host.yak_for(rhino) == rhino.with_name("Yak.exe")
    assert rhino_host.yak_install_command() == f'& "{rhino.with_name("Yak.exe")}" install almondbridge'


def test_macos_locations(mac):
    assert rhino_host.rhino_app_candidates() == [Path("/Applications/Rhino 8.app"), mac / "Applications" / "Rhino 8.app"]
    support = mac / "Library" / "Application Support"
    assert rhino_host.packages_dir() == support / "McNeel" / "Rhinoceros" / "packages" / "8.0"
    assert rhino_host.claude_desktop_config() == support / "Claude" / "claude_desktop_config.json"
    app = Path("/Applications/Rhino 8.app")
    assert rhino_host.yak_for(app) == app / "Contents" / "Resources" / "bin" / "yak"


def test_rhino_found_in_user_applications_on_macos(mac):
    if Path("/Applications/Rhino 8.app").exists():  # a real Mac with Rhino installed
        pytest.skip("the system Rhino 8.app takes precedence")
    app = mac / "Applications" / "Rhino 8.app"
    yak = app / "Contents" / "Resources" / "bin" / "yak"
    yak.parent.mkdir(parents=True)
    yak.write_text("")
    assert rhino_host.find_rhino() == app
    assert rhino_host.find_yak() == yak
    assert rhino_host.yak_install_command(yak) == f'"{yak}" install almondbridge'


def test_linux_is_unsupported(monkeypatch):
    monkeypatch.setattr(rhino_host.sys, "platform", "linux")
    assert not rhino_host.supported()
    assert rhino_host.rhino_app_candidates() == [] and rhino_host.packages_dir() is None
    assert rhino_host.installed_bridge_versions() == [] and rhino_host.claude_desktop_config() is None


def test_installed_bridge_versions(mac):
    folder = rhino_host.packages_dir() / "almondbridge"
    assert rhino_host.installed_bridge_versions() == []
    (folder / "0.8.1").mkdir(parents=True)
    (folder / "0.8.0").mkdir()
    (folder / "manifest.txt").write_text("")
    assert rhino_host.installed_bridge_versions() == ["0.8.0", "0.8.1"]


def test_claude_desktop_entry(mac):
    config = rhino_host.claude_desktop_config()
    assert rhino_host.claude_desktop_almond_command() is None  # no config
    config.parent.mkdir(parents=True)
    config.write_text("{not json", encoding="utf-8")
    assert rhino_host.claude_desktop_almond_command() is None
    config.write_text(json.dumps({"mcpServers": {"other": {"command": "node"}}}), encoding="utf-8")
    assert rhino_host.claude_desktop_almond_command() is None
    config.write_text(json.dumps({"mcpServers": {"rhino": {"command": "/opt/homebrew/bin/uvx", "args": ["almond-mcp"]}}}))
    assert rhino_host.claude_desktop_almond_command() == "/opt/homebrew/bin/uvx"
    config.write_text(json.dumps({"mcpServers": {"Almond": {"command": "uvx", "args": ["almond-mcp"]}}}))
    assert rhino_host.claude_desktop_almond_command() == "uvx"


def test_bare_uvx_outside_launchd_path_is_flagged_on_macos(mac, monkeypatch):
    monkeypatch.setattr(rhino_host.shutil, "which", lambda c: "/opt/homebrew/bin/uvx")
    assert rhino_host.bare_command_unreachable_from_dock("uvx") == "/opt/homebrew/bin/uvx"
    assert rhino_host.bare_command_unreachable_from_dock("/opt/homebrew/bin/uvx") is None  # already a path
    monkeypatch.setattr(rhino_host.shutil, "which", lambda c: "/usr/bin/uvx")
    assert rhino_host.bare_command_unreachable_from_dock("uvx") is None
    monkeypatch.setattr(rhino_host.shutil, "which", lambda c: None)
    assert rhino_host.bare_command_unreachable_from_dock("uvx") is None


def test_bare_uvx_never_flagged_on_windows(win, monkeypatch):
    monkeypatch.setattr(rhino_host.shutil, "which", lambda c: r"C:\Users\me\.local\bin\uvx.exe")
    assert rhino_host.bare_command_unreachable_from_dock("uvx") is None


def test_port_owner_names_airplay(mac, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="p512\ncControlCenter\nf7\np512\ncControlCenter\n", stderr="")

    monkeypatch.setattr(rhino_host.subprocess, "run", fake_run)
    owner = rhino_host.port_owner(5000)
    assert owner == "ControlCenter" and calls[0][:3] == ["lsof", "-nP", "-iTCP:5000"]
    assert "AirPlay Receiver" in rhino_host.describe_port_owner(owner)
    assert rhino_host.describe_port_owner("node") == "port is held by node"
    assert rhino_host.describe_port_owner(None) == ""


def test_port_owner_tolerates_missing_lsof_and_other_platforms(mac, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("lsof")

    monkeypatch.setattr(rhino_host.subprocess, "run", boom)
    assert rhino_host.port_owner(5000) is None
    monkeypatch.setattr(rhino_host.sys, "platform", "win32")
    assert rhino_host.port_owner(5000) is None


class HttpSquatter:
    """Listens like macOS AirPlay Receiver does on port 5000: answers anything with an HTTP error."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    conn.recv(65536)
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nServer: AirTunes/695.5.1\r\n\r\n")
                except OSError:
                    pass

    def close(self):
        self.sock.close()


def test_http_on_the_bridge_port_is_reported_not_read_as_a_length(monkeypatch, tmp_path):
    monkeypatch.setattr(bridge_client.paths, "user_data_dir", lambda: tmp_path)
    squatter = HttpSquatter()
    try:
        with pytest.raises(bridge_client.NotBridgeError, match="AirPlay Receiver"):
            bridge_client.send(b'{"type": "ping"}', timeout=5, port=squatter.port)
        monkeypatch.setattr(bridge_client, "PORT", squatter.port)
        reply = bridge_client.ping(timeout=5)
        assert reply["code"] == "not_bridge" and "not almondbridge" in reply["message"]
    finally:
        squatter.close()


def test_doctor_on_macos_names_the_port_owner_and_host_notes_never_fail(mac, monkeypatch, capsys):
    monkeypatch.setattr(bridge_client.paths, "user_data_dir", lambda: mac / "data")
    monkeypatch.setattr(rhino_host, "port_owner", lambda port: "ControlCenter")
    monkeypatch.setattr(rhino_host.shutil, "which", lambda c: "/opt/homebrew/bin/uvx")
    config = rhino_host.claude_desktop_config()
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {"Almond": {"command": "uvx", "args": ["almond-mcp"]}}}))
    squatter = HttpSquatter()
    try:
        monkeypatch.setattr(cli, "BRIDGE_PORT", squatter.port)
        monkeypatch.setattr(bridge_client, "PORT", squatter.port)
        assert cli.cmd_doctor(None) == 1
    finally:
        squatter.close()
    out = capsys.readouterr().out
    assert "Rhino 8:" in out
    assert "note  no almondbridge in" in out
    assert '/Contents/Resources/bin/yak" install almondbridge' in out.replace("\\", "/")
    assert "spawn uvx ENOENT" in out and '"/opt/homebrew/bin/uvx"' in out
    assert "FAIL  bridge answers a ping" in out and "AirPlay Receiver" in out
    # Only the bridge check failed: the Rhino 8 section prints notes, never FAIL.
    fails = [line for line in out.splitlines() if "FAIL" in line]
    assert fails and all("bridge answers a ping" in line for line in fails)


def test_doctor_host_section_on_linux(monkeypatch, capsys):
    monkeypatch.setattr(rhino_host.sys, "platform", "linux")
    cli._doctor_host()
    assert "Rhino 8 runs on Windows and macOS" in capsys.readouterr().out
