"""The bridge's macOS code paths, run for real on a Mac (the macos-bridge CI job).

The .NET archive host (tests/archive_host, built for net7.0 there) compiles the bridge's own AlmondPlatform.cs and
BridgeAuth.cs, so these tests exercise the code Rhino 8 for Mac would run, minus Rhino itself. Every test points
HOME at a scratch folder: the token tests write a real bridge.token and must never touch a live Rhino's.
"""
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from almond_mcp import bridge_client, cli, paths, rhino_host

HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")
pytestmark = [
    pytest.mark.skipif(not HOST, reason="Build the .NET archive host and set ALMOND_ARCHIVE_TEST_HOST"),
    pytest.mark.skipif(sys.platform != "darwin", reason="macOS runtime checks (the macos-bridge CI job)"),
]
# Rhino 8 for Mac runs plug-ins on .NET 7 (8.0), 8 (from 8.20) or 10 (from 8.36). CI runs these tests on the first
# and, with DOTNET_ROLL_FORWARD=LatestMajor, on the last.
DOTNET = os.environ.get("ALMOND_TEST_DOTNET", "7")
LAUNCHD_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch HOME for this process and the host: Path.home() and .NET's UserProfile both read $HOME."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ALMOND_BRIDGE_TOKEN", raising=False)
    assert Path.home() == tmp_path
    return tmp_path


def _host(*args, env=None, **kw):
    return subprocess.run([HOST, *args], capture_output=True, text=True, timeout=60, env=env or os.environ.copy(), **kw)


def _platform(env=None):
    run = _host("--platform", env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    return json.loads(run.stdout)


def test_bridge_and_server_agree_on_the_data_folder(home):
    info = _platform()
    assert info["is_mac"] and not info["is_windows"], info
    assert info["framework"].startswith(f".NET {DOTNET}."), info["framework"]
    assert Path(info["user_data_dir"]) == paths.user_data_dir() == home / "Library" / "Application Support" / "Almond"
    assert Path(info["token_path"]) == bridge_client.token_path()
    assert Path(info["documents_dir"]) == home / "Documents"
    assert info["mono_font"] == "Menlo" and info["install_uv_hint"] == "brew install uv"


def test_token_lifecycle_is_owner_only_and_read_by_the_server(home):
    with subprocess.Popen([HOST, "--token"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=os.environ.copy()) as proc:
        issued = json.loads(proc.stdout.readline())
        token_file = Path(issued["path"])
        assert token_file == bridge_client.token_path()
        assert issued["replaced"] and issued["verifies"] and issued["old_rejected"] and not issued["temp_left"], issued
        mode = stat.S_IMODE(token_file.stat().st_mode)
        assert mode == 0o600, oct(mode)                                     # UnixCreateMode, kept across File.Replace
        token = bridge_client.token()
        assert token and len(token) == 64 and token == token_file.read_text(encoding="utf-8").strip()
        proc.stdin.write("\n")
        proc.stdin.flush()
        assert proc.stdout.readline().strip() == "revoked", proc.stderr.read()
    assert not token_file.exists() and bridge_client.token() is None


def test_uv_tools_found_with_launchds_minimal_path(home):
    # A Dock-launched Rhino gets launchd's PATH. uv's standalone installer puts uvx in ~/.local/bin.
    local_bin = home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    for name in ("uv", "uvx"):
        tool = local_bin / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    env = dict(os.environ, PATH=LAUNCHD_PATH)
    info = _platform(env)
    homebrew = [Path(d) / "uvx" for d in ("/opt/homebrew/bin", "/usr/local/bin") if (Path(d) / "uvx").exists()]
    # ~/.local/bin is searched before Homebrew's folders, after PATH.
    assert Path(info["uvx"]) == local_bin / "uvx", (info, homebrew)
    assert Path(info["uv"]) == local_bin / "uv"


def test_solver_reports_the_brew_hint_when_uvx_is_missing(home, tmp_path_factory):
    request = tmp_path_factory.mktemp("req") / "request.json"
    request.write_text(json.dumps({"ping": True}), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "ALMOND_SOLVER_COMMAND"}
    env["PATH"] = LAUNCHD_PATH
    if any((Path(d) / "uvx").exists() for d in ("/opt/homebrew/bin", "/usr/local/bin")):
        pytest.skip("this Mac has uvx in a Homebrew folder, so the solver would find it")
    run = _host("--solve", str(request), env=env)
    reply = json.loads(run.stdout)
    assert reply["status"] == "error" and "brew install uv" in reply["message"], reply


def test_open_folder_uses_open(home):
    folder = home / "run folder with spaces"
    folder.mkdir()
    run = _host("--open-folder", str(folder))
    assert run.returncode == 0 and run.stdout.strip() == "opened", run.stdout + run.stderr


def test_doctor_on_this_mac(home, capsys):
    """doctor runs end to end on macOS: the Rhino 8 section prints notes, lsof works, nothing raises."""
    cli.cmd_doctor(None)
    out = capsys.readouterr().out
    assert "Rhino 8:" in out and "Rhino bridge:" in out
    assert "~/Library" not in out  # paths are expanded
    assert str(home / "Library" / "Application Support" / "McNeel" / "Rhinoceros" / "packages" / "8.0") in out
    print(out)
    owner = rhino_host.port_owner(cli.BRIDGE_PORT)
    print(f"port {cli.BRIDGE_PORT} owner on this runner: {owner!r}")  # records whether AirPlay Receiver is on


def test_server_without_tmpdir_shares_rhinos_temp_folder():
    """MCP clients start the server without TMPDIR; Rhino, started from the Dock, has the login session's."""
    bare = {k: v for k, v in os.environ.items() if k not in ("TMPDIR", "TEMP", "TMP")}
    login = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True).stdout.strip()
    run = subprocess.run([sys.executable, "-c", "import tempfile, almond_mcp.paths; print(tempfile.gettempdir())"],
                         capture_output=True, text=True, env=bare, cwd=Path(__file__).resolve().parents[1])
    assert run.returncode == 0, run.stderr
    server = Path(run.stdout.strip()).resolve()
    rhino = Path(_platform(dict(bare, TMPDIR=login))["temp_dir"]).resolve()
    assert server == rhino == Path(login).resolve()
    assert server != Path("/tmp").resolve()


def test_cancelling_a_run_also_ends_uvxs_child():
    # .NET splits the argument string by Windows rules on every OS: double quotes, not single
    run = _host("--kill-tree", "/bin/sh", '-c "sleep 120 & echo $!; wait"')
    assert run.returncode == 0, run.stdout + run.stderr
    child = int(run.stdout.strip())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(child, 9)
    pytest.fail("the child outlived the process that was killed")
