"""macOS paths shared by almond-mcp and the almondbridge net7.0 build (runs on any OS)."""
from pathlib import Path
import re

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
    assert "explorer.exe" not in (BRIDGE / "EnvironmentWorkspace.cs").read_text(encoding="utf-8")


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
