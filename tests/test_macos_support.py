"""macOS paths shared by almond-mcp and the almondbridge net7.0 build (runs on any OS)."""
from pathlib import Path
import re
import tempfile
import threading
import time

from almond_mcp import bridge_client, conditioning, paths

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "RhinoAlmondBridge"


def test_user_data_dir_on_macos(monkeypatch, tmp_path):
    monkeypatch.setattr(paths.sys, "platform", "darwin")
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    assert paths.user_data_dir() == tmp_path / "Library" / "Application Support" / "Almond"
    assert bridge_client.token_path() == tmp_path / "Library" / "Application Support" / "Almond" / "bridge.token"


def test_bridge_resolves_the_same_macos_folder():
    # The bridge must not use SpecialFolder.LocalApplicationData on macOS (~/.local/share before .NET 8).
    source = (BRIDGE / "AlmondPlatform.cs").read_text(encoding="utf-8")
    assert '"Library", "Application Support", "Almond"' in source
    for name in ("BridgeAuth.cs", "BridgeServer.cs", "AnalysisWorkspace.cs", "EnvironmentWorkspace.cs"):
        text = (BRIDGE / name).read_text(encoding="utf-8")
        assert "SpecialFolder.LocalApplicationData" not in text, name
        assert "AlmondPlatform.UserDataDir" in text, name


def test_windows_only_calls_are_guarded():
    placement = (BRIDGE / "LibraryPlacement.cs").read_text(encoding="utf-8")
    assert "if (drag && !DragSupported) drag = false;" in placement
    assert "if (!DragSupported) drag = false;" in placement
    karamba = (BRIDGE / "KarambaAdapter.cs").read_text(encoding="utf-8")
    guard = karamba.index("if (!AlmondPlatform.IsWindows)")
    assert guard < karamba.index("SetDllDirectory(dllDir);")
    platform_cs = (BRIDGE / "AlmondPlatform.cs").read_text(encoding="utf-8")
    assert '"/opt/homebrew/bin"' in platform_cs and '"/usr/local/bin"' in platform_cs
    assert 'AlmondPlatform.FindUvTool("uvx")' in (BRIDGE / "NativeSolver.cs").read_text(encoding="utf-8")
    assert 'AlmondPlatform.FindUvTool("uv")' in (BRIDGE / "Commands.cs").read_text(encoding="utf-8")
    for path in BRIDGE.glob("*.cs"):
        if path.name != "AlmondPlatform.cs":
            text = path.read_text(encoding="utf-8")
            assert "explorer.exe" not in text, path.name
            assert "rocess.Kill()" not in text, path.name          # AlmondPlatform.Kill also ends uvx's child


def test_bridge_targets_both_frameworks_on_the_80_sdk():
    project = (BRIDGE / "RhinoAlmondBridge.csproj").read_text(encoding="utf-8")
    assert "<TargetFrameworks>net48;net7.0</TargetFrameworks>" in project
    # The yak distribution tag follows the RhinoCommon the plug-in compiles against: keep rh8_0.
    assert re.search(r'Include="RhinoCommon" Version="8\.0\.23304\.9001"', project)
    assert re.search(r'Include="Grasshopper" Version="8\.0\.23304\.9001"', project)


def test_ffmpeg_found_in_homebrew_on_macos(monkeypatch):
    monkeypatch.delenv("ALMOND_FFMPEG", raising=False)
    monkeypatch.setattr(conditioning.sys, "platform", "darwin")
    monkeypatch.setattr(conditioning.shutil, "which", lambda name: None)
    monkeypatch.setattr(conditioning.os.path, "isfile", lambda p: p == "/opt/homebrew/bin/ffmpeg")
    assert conditioning.find_ffmpeg() == "/opt/homebrew/bin/ffmpeg"


def test_ffmpeg_homebrew_paths_ignored_on_windows(monkeypatch):
    monkeypatch.delenv("ALMOND_FFMPEG", raising=False)
    monkeypatch.setattr(conditioning.sys, "platform", "win32")
    monkeypatch.setattr(conditioning.shutil, "which", lambda name: None)
    monkeypatch.setattr(conditioning.os.path, "isfile", lambda p: p.startswith("/opt/homebrew"))
    assert conditioning.find_ffmpeg() is None


def test_bridge_text_and_folders_have_macos_fallbacks():
    # Consolas ships with Windows only; .NET 7's MyDocuments is $HOME on macOS. Both go through AlmondPlatform.
    for path in BRIDGE.glob("*.cs"):
        if path.name == "AlmondPlatform.cs":
            continue
        text = path.read_text(encoding="utf-8")
        assert '"Consolas"' not in text, path.name
        assert "SpecialFolder.MyDocuments" not in text, path.name
    platform_cs = (BRIDGE / "AlmondPlatform.cs").read_text(encoding="utf-8")
    assert 'IsWindows ? "Consolas" : "Menlo"' in platform_cs
    assert '"Documents")' in platform_cs


def test_panel_css_falls_back_to_the_macos_system_font():
    ui = ROOT / "almond_mcp" / "library_ui"
    for name in ("panel.css", "environment.css", "style.css"):
        css = (ui / name).read_text(encoding="utf-8")
        assert 'var(--ui-font,"Segoe UI"),Arial' not in css, name
        if 'var(--ui-font,"Segoe UI")' in css:
            # Segoe UI stays first, so Windows renders exactly as before.
            assert 'var(--ui-font,"Segoe UI"),-apple-system,' in css, name


def test_panels_never_run_a_script_the_blocking_way():
    # On macOS Eto's ExecuteScript runs a nested event loop; PanelWebView.RunScript picks the call per platform.
    for path in BRIDGE.glob("*.cs"):
        text = path.read_text(encoding="utf-8")
        if path.name == "PanelWebView.cs":
            assert "if (!AlmondPlatform.IsMac) { view.ExecuteScript(script); return; }" in text
            assert "view.ExecuteScriptAsync(script)" in text
        else:
            assert ".ExecuteScript(" not in text and ".ExecuteScriptAsync(" not in text, path.name


def _login_temp(monkeypatch, confstr, platform="darwin", tmpdir=None):
    monkeypatch.setattr(paths.sys, "platform", platform)
    monkeypatch.setattr(paths.os, "confstr", confstr, raising=False)
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setenv("TMPDIR", tmpdir or "")
    if tmpdir is None:
        monkeypatch.delenv("TMPDIR")
    paths._use_login_temp_folder()
    return paths.os.environ.get("TMPDIR")


def test_server_started_without_tmpdir_uses_rhinos_temp_folder(monkeypatch, tmp_path):
    asked = []
    assert _login_temp(monkeypatch, lambda name: asked.append(name) or str(tmp_path)) == str(tmp_path)
    assert asked == [65537]
    assert Path(tempfile.gettempdir()) == tmp_path
    assert paths.exchange_dir().is_relative_to(tmp_path)


def test_temp_folder_is_left_alone_when_set_or_unknown(monkeypatch, tmp_path):
    def unknown(name):
        raise ValueError("unrecognized configuration name")
    assert _login_temp(monkeypatch, lambda name: str(tmp_path), tmpdir="/chosen") == "/chosen"
    assert _login_temp(monkeypatch, lambda name: str(tmp_path), platform="win32") is None
    assert _login_temp(monkeypatch, unknown) is None
    assert _login_temp(monkeypatch, lambda name: str(tmp_path / "gone")) is None


def test_scripts_for_rhino_name_their_report_files_in_full():
    # GetTempPath() inside Rhino and gettempdir() here can differ; the server decides and tells the script.
    for path in (ROOT / "almond_mcp").rglob("*.py"):
        assert "GetTempPath()" not in path.read_text(encoding="utf-8"), path.name


def test_background_studies_take_turns_in_the_compiled_kernel(monkeypatch):
    # numba on macOS has no thread-safe layer: two parallel calls at once end the process.
    import numpy as np
    from almond_mcp.environment import raytrace
    inside, most = [], []

    class Kernels:
        @staticmethod
        def intersect(*args):
            inside.append(1)
            most.append(len(inside))
            time.sleep(0.02)
            inside.pop()

    monkeypatch.setattr(raytrace, "_kernels", Kernels)
    scene = raytrace.BVH([[0.0, 0, 0]], [[1.0, 0, 0]], [[0, 1.0, 0]])
    threads = [threading.Thread(target=scene.intersect, args=([[0.2, 0.2, 1]], [[0, 0, -1.0]])) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(most) == 4 and max(most) == 1


def test_compiled_kernel_survives_two_studies_at_once():
    import numpy as np
    import pytest
    from almond_mcp.environment import raytrace
    if raytrace.backend() != "numba":
        pytest.skip("numba not installed")
    rng = np.random.default_rng(3)
    v0 = rng.uniform(-5, 5, (200, 3))
    scene = raytrace.BVH(v0, v0 + rng.normal(0, 1, (200, 3)), v0 + rng.normal(0, 1, (200, 3)))
    o, d = rng.uniform(-6, 6, (50000, 3)), rng.normal(size=(50000, 3))
    expected, got = scene.intersect(o, d)[1], []
    threads = [threading.Thread(target=lambda: got.append(scene.intersect(o, d)[1])) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 6 and all((g == expected).all() for g in got)
