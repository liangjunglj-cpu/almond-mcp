"""Files the MCP server writes for Rhino to read must not live under paths.user_data_dir().

An MSIX-packaged client (Claude Desktop) redirects the server's writes under %LOCALAPPDATA% to a
private per-app copy that Rhino cannot see; reads fall through to the real folder. So every
Python-writes / Rhino-reads hand-off goes through the temp folder (paths.exchange_dir), and
library files under user_data_dir are staged there (paths.rhino_readable) before Rhino opens them.
Rhino-writes / Python-reads hand-offs keep their paths, but Rhino makes its own output folders.
"""
import json
import re
import shutil
import tempfile
from pathlib import Path

import pytest

from almond_mcp import conditioning, paths
from almond_mcp.environment import rhino as env_rhino
from tests.test_capsules import BridgeMock, _call, _load_server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """user_data_dir and the temp folder laid out as on Windows: %LOCALAPPDATA%\\Almond and %LOCALAPPDATA%\\Temp."""
    local = tmp_path / "Local"
    data, temp = local / "Almond", local / "Temp"
    data.mkdir(parents=True)
    temp.mkdir()
    monkeypatch.setattr(paths, "user_data_dir", lambda: data)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    return data, temp


def _within(path, root) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def _script_paths(script: str) -> list[str]:
    """Absolute file paths in a C# script, in verbatim @"..." or escaped "..." literals."""
    pattern = r'((?:[A-Za-z]:)?[\\/][^"\n]*?\.(?:glb|ghx|txt|json|png))(?=\\?")'
    return [p.replace("\\\\", "\\") for p in re.findall(pattern, script)]


def test_exchange_dir_is_in_temp_not_user_data(dirs):
    data, temp = dirs
    ex = paths.exchange_dir()
    assert ex.is_dir() and _within(ex, temp) and not _within(ex, data)


def test_rhino_readable_stages_user_data_files_once(dirs, tmp_path):
    data, temp = dirs
    lib = data / "GeneratedAssetfiles" / "releases" / "9.9.9" / "models"
    lib.mkdir(parents=True)
    glb = lib / "bench.glb"
    glb.write_bytes(b"glTF" + b"\0" * 64)
    staged = paths.rhino_readable(glb)
    assert staged != glb and staged.name == "bench.glb" and staged.read_bytes() == glb.read_bytes()
    assert _within(staged, temp) and not _within(staged, data)
    assert paths.rhino_readable(str(glb)) == staged                 # unchanged: copied once
    glb.write_bytes(b"glTF" + b"\1" * 80)
    assert paths.rhino_readable(glb).read_bytes() == glb.read_bytes()   # changed: staged again
    elsewhere = tmp_path / "repo" / "x.glb"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b"x")
    assert paths.rhino_readable(elsewhere) == elsewhere           # a dev checkout's library is used in place
    assert paths.rhino_readable(lib / "missing.glb") == lib / "missing.glb"


def test_rhino_readable_stages_a_file_that_resolves_into_the_msix_copy(dirs, tmp_path, monkeypatch):
    """Live finding: under the MSIX redirect Path.resolve() maps a redirected file to
    ...\\Packages\\<app>\\LocalCache\\Local\\..., so a resolve()-based check never staged it."""
    data, temp = dirs
    glb = data / "lib" / "bench.glb"
    glb.parent.mkdir()
    glb.write_bytes(b"glTF")
    private = tmp_path / "Packages" / "Claude_x" / "LocalCache" / "Local" / "Almond"
    real_resolve = Path.resolve

    def msix_resolve(self, strict=False):
        p = real_resolve(self, strict)
        try:
            return private / p.relative_to(real_resolve(data))
        except ValueError:
            return p

    monkeypatch.setattr(Path, "resolve", msix_resolve)
    staged = paths.rhino_readable(glb)
    assert staged != glb and _within(staged, temp) and staged.read_bytes() == b"glTF"


# ── environment: show_environment_result's draw file ─────────────────────────

class _DrawBridge:
    """Records the draw file the script names while it still exists (it is deleted afterwards)."""

    def __init__(self):
        self.files: list[tuple[str, bool]] = []

    def __call__(self, payload_bytes: bytes, timeout: float = 60.0) -> str:
        script = json.loads(payload_bytes.decode("utf-8"))["script"]
        self.files += [(p, Path(p).is_file()) for p in _script_paths(script) if "draw-" in p]
        return json.dumps({"status": "success", "guids": []})


def test_draw_file_is_written_outside_user_data_dir(dirs, tmp_path, monkeypatch):
    data, temp = dirs
    from almond_mcp.environment import studies
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    (tmp_path / "capsules").mkdir()
    server = _load_server(monkeypatch, tmp_path, tmp_path / "capsules")
    run = _call(server.analyze_daylight, study="daylight_factor", shoebox={"width": 4, "depth": 4},
                quality="draft", grid_spacing_m=1.0)
    assert run["status"] == "success", run
    bridge = _DrawBridge()
    monkeypatch.setattr(server, "_send_and_receive", bridge)
    shown = _call(server.show_environment_result, run_id=run["run_id"])
    assert shown["status"] == "success", shown
    (path, existed), = bridge.files
    assert existed, "the draw file must exist when Rhino is asked to read it"
    assert not _within(path, data) and _within(path, temp)
    assert not Path(path).exists()                                  # cleaned up afterwards


# ── generated assets: the GLB Rhino imports ──────────────────────────────────

def test_receive_contract_imports_a_staged_glb(dirs, tmp_path, monkeypatch):
    data, temp = dirs
    (tmp_path / "capsules").mkdir()
    server = _load_server(monkeypatch, tmp_path, tmp_path / "capsules")
    glb = data / "GeneratedAssetfiles" / "releases" / "9.9.9" / "bench.glb"
    glb.parent.mkdir(parents=True)
    glb.write_bytes(b"glTF" + b"\0" * 32)
    mock = BridgeMock(json.dumps({"status": "success", "guids": []}))
    monkeypatch.setattr(server, "_send_and_receive", mock)
    contract = {"asset_id": "gen-bench", "_resolved_file": str(glb), "materials": []}
    server._receive_contract(contract, 0, 0, 0, 0, "ALMOND-GEN")
    script = mock.payloads[0][0]["script"]
    imported = [p for p in _script_paths(script) if p.endswith(".glb")]
    assert imported and all(Path(p).is_file() and not _within(p, data) for p in imported)


# ── parametric library: the .ghx Grasshopper opens ───────────────────────────

@pytest.mark.skipif(not (ROOT / "ParametricLibrary").is_dir(), reason="ParametricLibrary not in this checkout")
def test_open_parametric_definition_opens_a_staged_copy(dirs, tmp_path, monkeypatch):
    data, temp = dirs
    library = data / "ParametricLibrary" / "releases" / "9.9.9"
    shutil.copytree(ROOT / "ParametricLibrary", library)
    monkeypatch.setenv("RHINO_MCP_PARAMETRIC_DIR", str(library))
    (tmp_path / "capsules").mkdir()
    server = _load_server(monkeypatch, tmp_path, tmp_path / "capsules")
    mock = BridgeMock(json.dumps({"status": "success", "guids": []}))
    monkeypatch.setattr(server, "_send_and_receive", mock)
    result = _call(server.open_parametric_definition, definition_id="facade-diagrid-on-surface")
    assert result["status"] == "success", result
    opened = [p for p in _script_paths(mock.payloads[0][0]["script"]) if p.endswith(".ghx")]
    assert opened and all(Path(p).is_file() and not _within(p, data) and _within(p, temp) for p in opened)


# ── Rhino-writes hand-offs: Rhino makes the folders it writes into ───────────

def test_rhino_scripts_create_their_own_output_folders():
    guid = "00000000-0000-0000-0000-000000000001"
    assert "Directory.CreateDirectory" in env_rhino.export_script([guid], "C:/x/exports/a.json")
    assert "Directory.CreateDirectory" in env_rhino.sun_views_script([(30.0, 180.0, "C:/x/run/a.png")], "Perspective")
    capture = conditioning.render_capture_script([{"frame": 0, "camera": [0, -10, 2], "target": [0, 0, 0], "lens_mm": 35}],
                                                 "C:/x/pass", 64, 64, ("rgb", "edge", "depth"), "Shaded", "Pen", False)
    assert 'Directory.CreateDirectory(Path.Combine(outDir, pass))' in capture
