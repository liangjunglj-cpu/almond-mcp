"""Resolve Almond's library, capsule, and state locations.

Resolution order for every library directory:

1. the explicit ``RHINO_MCP_*`` environment variable;
2. a directory of the same name at the repository root (development
   checkout — the directory sits next to the ``almond_mcp`` package);
3. the per-user data directory (``%LOCALAPPDATA%\\Almond`` on Windows),
   scaffolded on first use from the manifests bundled inside the wheel.

Third-party downloaded geometry is never bundled. The generated library's
manifest, catalogue and previews are bundled and scaffolded into a versioned
directory so upgrades cannot reuse an old manifest or overwrite a user's
previous asset pack; its model files download into that same directory on
first use (almond_mcp/model_store.py).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
from importlib import resources
from pathlib import Path
from almond_mcp import __version__

APP_NAME = "Almond"

# One name drives all three locations: the repo directory, the wheel's
# bundled almond_mcp/data/<name>, and the user data directory.
LIBRARY_DIRS = {
    "RHINO_MCP_LIBRARY_DIR": "Grasshopperfiles",
    "RHINO_MCP_DRAWING_ASSET_DIR": "DrawingAssetfiles",
    "RHINO_MCP_DIAGRAM_ASSET_DIR": "DiagramAssetfiles",
    "RHINO_MCP_GENERATED_ASSET_DIR": "GeneratedAssetfiles",
    "RHINO_MCP_DRAWING_RECIPE_DIR": "DrawingRecipes",
    "RHINO_MCP_DRAFTING_DIR": "Draftingfiles",
    "RHINO_MCP_CAPSULE_DIR": "capsules",
    "RHINO_MCP_MATERIAL_DIR": "Materialfiles",
    "RHINO_MCP_CONSTRUCTION_DIR": "Constructionfiles",
    "RHINO_MCP_HISTORY_DIR": "Historyfiles",
    "RHINO_MCP_STRUCTURAL_REFERENCE_DIR": "StructuralReferences",
    "RHINO_MCP_PARAMETRIC_DIR": "ParametricLibrary",
}

# Bundled in full and scaffolded per release, so an upgrade never mixes versions.
VERSIONED_LIBRARIES = {"GeneratedAssetfiles", "Draftingfiles", "ParametricLibrary", "StructuralReferences"}

STATE_DB_ENV = "RHINO_MCP_STATE_DB"
STATE_DB_NAME = "almond_state.sqlite3"


def user_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / APP_NAME


def _use_login_temp_folder() -> None:
    """On macOS, make this process use the temp folder that Rhino uses.

    Every app started from the Dock has a private TMPDIR (/var/folders/.../T). MCP clients start servers with a
    short list of variables that leaves TMPDIR out, and Python then falls back to /tmp: files Rhino puts in its
    temp folder would not be found, and what this server writes would sit in a folder every user shares.
    confstr gives the private folder without the variable."""
    if sys.platform != "darwin" or os.environ.get("TMPDIR"):
        return
    try:
        folder = os.confstr(65537)  # _CS_DARWIN_USER_TEMP_DIR
    except (AttributeError, OSError, ValueError):
        return
    if folder and os.path.isdir(folder):
        os.environ["TMPDIR"] = folder
        tempfile.tempdir = None  # forget a /tmp that was looked up earlier


_use_login_temp_folder()


EXCHANGE_DIR_NAME = "almond-exchange"


def exchange_dir() -> Path:
    """Folder for files this server writes for Rhino to read (draw files, staged copies).

    Not under user_data_dir(): when an MSIX-packaged client such as Claude Desktop starts this
    server, Windows redirects its writes under %LOCALAPPDATA% to a private per-app copy that
    Rhino cannot see (reads fall through to the real folder, so Rhino-writes/Python-reads
    hand-offs still work). The temp folder is shared both ways."""
    target = Path(tempfile.gettempdir()) / EXCHANGE_DIR_NAME
    target.mkdir(parents=True, exist_ok=True)
    return target


def _is_within(path: Path, root: Path) -> bool:
    """Whether *path* lies under *root*, compared as written (absolute, normalised).

    Never through Path.resolve(): under the MSIX redirect it maps a redirected file to the
    package's private copy (...\\Packages\\<app>\\LocalCache\\Local\\...), which no longer looks
    like it is under user_data_dir()."""
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
    return p == r or p.startswith(r + os.sep)


def rhino_readable(path: str | Path) -> Path:
    """A path Rhino can read for *path*.

    A file under user_data_dir() may exist only in this process's private MSIX copy (see
    exchange_dir), so it is copied into exchange_dir()/staged/<key>/<name>, keyed by its path,
    size and modification time so an unchanged file is copied once. Any other path is
    returned unchanged, as is a missing file (so the caller reports it as before)."""
    source = Path(path)
    if not source.is_file() or not _is_within(source, user_data_dir()):
        return source
    stat = source.stat()
    key = hashlib.sha256(f"{os.path.abspath(source)}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8")).hexdigest()[:16]
    target = exchange_dir() / "staged" / key / source.name
    if target.is_file() and target.stat().st_size == stat.st_size:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_name(f".{target.name}.{os.getpid()}.part")
    try:
        shutil.copy2(source, pending)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return target


def _repo_dir(name: str) -> Path | None:
    candidate = Path(__file__).resolve().parents[1] / name
    return candidate if candidate.is_dir() else None


def _bundled_data(name: str):
    """Return the wheel-bundled data directory for *name*, or None in a
    development checkout (where data/ is assembled only at build time)."""
    candidate = resources.files("almond_mcp").joinpath("data", name)
    return candidate if candidate.is_dir() else None


def _copy_missing(source, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        dest = target / entry.name
        if entry.is_dir():
            _copy_missing(entry, dest)
        elif not dest.exists():
            with resources.as_file(entry) as src:
                # Replace atomically; interruption cannot leave half a model.
                with tempfile.NamedTemporaryFile(dir=target, delete=False) as handle:
                    pending = Path(handle.name)
                try:
                    shutil.copy2(src, pending)
                    os.replace(pending, dest)
                finally:
                    pending.unlink(missing_ok=True)


def _scaffold(name: str, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    bundled = _bundled_data(name)
    if bundled is None:
        return
    if name in VERSIONED_LIBRARIES:
        _copy_missing(bundled, target)
        return
    for entry in bundled.iterdir():
        dest = target / entry.name
        if dest.exists():
            continue
        if entry.is_dir():
            with resources.as_file(entry) as src:
                shutil.copytree(src, dest)
        else:
            with resources.as_file(entry) as src:
                shutil.copy2(src, dest)


def resolve_dir(env_var: str) -> str:
    """Resolve one of the LIBRARY_DIRS locations to an existing directory."""
    name = LIBRARY_DIRS[env_var]
    explicit = os.environ.get(env_var)
    if explicit:
        return explicit
    repo = _repo_dir(name)
    if repo is not None:
        return str(repo)
    target = user_data_dir() / name
    if name in VERSIONED_LIBRARIES:
        target = target / "releases" / __version__
    _scaffold(name, target)
    return str(target)


def resolve_state_db() -> str:
    explicit = os.environ.get(STATE_DB_ENV)
    if explicit:
        return explicit
    target = user_data_dir()
    target.mkdir(parents=True, exist_ok=True)
    return str(target / STATE_DB_NAME)
