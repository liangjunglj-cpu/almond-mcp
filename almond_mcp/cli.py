"""almond-mcp command line.

Subcommands:
  serve         start the MCP server (default when no subcommand is given)
  fetch-assets  download the generated models (the PyPI package ships none;
                they otherwise download on first use) and report which other
                library model files are missing, with source URL and sha256
  doctor        check directories, manifests, state DB, the Rhino 8 install,
                the MCP client config, and the Rhino bridge
  paths         print every resolved directory and the state DB location
  design-codes  list the design code profiles and any profile files that fail validation
  solve         one native structural study: JSON request on stdin, JSON reply
                on stdout (the Rhino panel's solver)
  environment   the Rhino panel's environment engine: rooms, constructions and
                studies, JSON request on stdin, JSON reply on stdout
  tools, describe, read, edit, guide, background
                Almond's tools on the command line (see tool_cli.py)
  wind          the live wind study engine: JSON lines on stdin and stdout, frames
                written to a folder that Rhino's wind view draws
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import webbrowser
from pathlib import Path

from almond_mcp import __version__, bridge_client, paths, rhino_host, tool_cli

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 5000

# Libraries whose manifests reference downloadable model files.
_MODEL_LIBRARIES = (
    ("RHINO_MCP_DRAWING_ASSET_DIR", "drawing assets"),
    ("RHINO_MCP_DIAGRAM_ASSET_DIR", "diagram assets"),
    ("RHINO_MCP_GENERATED_ASSET_DIR", "generated assets"),
)


def cmd_audit_assets(args: argparse.Namespace) -> int:
    """Verify the generated pack on disk, including embedded/sidecar agreement.
    Models not downloaded yet are listed, not failed, unless --require-models."""
    from almond_mcp.asset_passport import audit_library
    try:
        result = audit_library(Path(paths.resolve_dir("RHINO_MCP_GENERATED_ASSET_DIR")),
                               require_models=getattr(args, "require_models", False))
    except (OSError, ValueError, KeyError) as exc:
        result = {"status": "error", "message": str(exc)}
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "success" else 1


def _load_manifest(library_dir: Path) -> dict | None:
    manifest_path = library_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _asset_status(library_dir: Path, asset: dict) -> tuple[str, str]:
    """Return (status, detail) for one manifest asset."""
    rel = asset.get("file")
    if not rel:
        return "no-file", "manifest entry has no file field"
    target = library_dir / rel
    if not target.is_file():
        return "missing", str(target)
    expected = (asset.get("sha256") or "").upper()
    # Some entries carry non-hash markers like "placeholder"; only a real
    # 64-hex digest is verifiable.
    if len(expected) == 64 and _sha256(target) != expected:
        return "hash-mismatch", str(target)
    return "ok", str(target)


def cmd_fetch_assets(args: argparse.Namespace) -> int:
    """List every model file the manifests expect, and where to get it.

    3D Warehouse requires a Trimble sign-in, so downloads stay manual: the
    command prints (and with --open, opens) the source page for each missing
    file. Re-run afterwards to verify the sha256 of what you saved.
    """
    from almond_mcp import model_store
    missing_urls: list[str] = []
    problems = 0
    libraries = _MODEL_LIBRARIES
    if getattr(args, "generated", False):
        libraries = tuple(lib for lib in _MODEL_LIBRARIES if lib[0] == "RHINO_MCP_GENERATED_ASSET_DIR")
    for env_var, label in libraries:
        library_dir = Path(paths.resolve_dir(env_var))
        manifest = _load_manifest(library_dir)
        if manifest is None:
            print(f"[{label}] no manifest at {library_dir}")
            problems += 1
            continue
        print(f"\n[{label}] {library_dir}")
        for asset in manifest.get("assets", []):
            status, detail = _asset_status(library_dir, asset)
            generated = env_var == "RHINO_MCP_GENERATED_ASSET_DIR"
            if generated and status == "ok" and not model_store.is_local(asset, library_dir):
                status = "missing"  # the GLB is there but its contract is not
            # Generated assets are ours (CC BY 4.0), so - unlike 3D Warehouse
            # content - they are fetched directly: GLB + contract from this
            # version's GitHub release, sha256-verified (almond_mcp.model_store).
            if (generated and status in ("missing", "hash-mismatch")
                    and model_store.is_obtainable(asset) and not getattr(args, "no_download", False)):
                try:
                    model_store.ensure_generated_files(asset, library_dir)
                    print(f"  downloaded    {asset['asset_id']}")
                    continue
                except model_store.ModelUnavailable as exc:
                    print(f"  failed        {asset['asset_id']}\n                {exc}")
                    problems += 1
                    continue
            if status == "ok":
                if args.verbose:
                    print(f"  ok            {asset['asset_id']}")
                continue
            problems += 1
            url = asset.get("warehouse_url") or ""
            print(f"  {status:13} {asset['asset_id']}")
            print(f"                expected file: {asset.get('file')}")
            if asset.get("sha256"):
                print(f"                expected sha256: {asset['sha256']}")
            if url:
                print(f"                download from: {url}")
                if status == "missing":
                    missing_urls.append(url)
            else:
                print("                no recorded source URL - supply your own file")
    if problems == 0:
        print("\nAll manifest assets are present with matching hashes.")
        return 0
    print(f"\n{problems} asset(s) need attention.")
    if getattr(args, "generated", False):
        print("Generated models come from this version's GitHub release: re-run when online,")
        print(f"or set {model_store.BASE_URL_ENV} to a folder or mirror holding those files.")
        return 1
    print("Save each download into the library's models/ folder using the")
    print("expected file name, then re-run `almond-mcp fetch-assets` to verify.")
    if args.open and missing_urls:
        for url in missing_urls:
            webbrowser.open(url)
        print(f"Opened {len(missing_urls)} source page(s) in your browser.")
    return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True

    def check(label: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        mark = "ok  " if passed else "FAIL"
        print(f"  {mark}  {label}" + (f" - {detail}" if detail else ""))

    print(f"almond-mcp {__version__} doctor\n")
    print("Directories:")
    for env_var in paths.LIBRARY_DIRS:
        resolved = Path(paths.resolve_dir(env_var))
        check(f"{paths.LIBRARY_DIRS[env_var]}", resolved.is_dir(), str(resolved))

    print("Manifests:")
    for env_var, label in _MODEL_LIBRARIES:
        library_dir = Path(paths.resolve_dir(env_var))
        try:
            manifest = _load_manifest(library_dir)
        except json.JSONDecodeError as exc:
            check(label, False, f"manifest.json invalid: {exc}")
            continue
        if manifest is None:
            check(label, False, "manifest.json missing")
            continue
        assets = manifest.get("assets", [])
        present = sum(
            1 for asset in assets if _asset_status(library_dir, asset)[0] == "ok"
        )
        note = ""
        if env_var == "RHINO_MCP_GENERATED_ASSET_DIR" and present < len(assets):
            note = " (the rest download on first use; `almond-mcp fetch-assets --generated` prefetches)"
        check(label, True, f"{present}/{len(assets)} model files present{note}")

    print("State database:")
    db_path = Path(paths.resolve_state_db())
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        probe = db_path.parent / ".almond_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        check("state DB location writable", True, str(db_path))
    except OSError as exc:
        check("state DB location writable", False, str(exc))

    _doctor_host()

    print("Rhino bridge:")
    try:
        with socket.create_connection((BRIDGE_HOST, BRIDGE_PORT), timeout=2):
            listening = True
        check(f"bridge listening on {BRIDGE_HOST}:{BRIDGE_PORT}", True)
    except OSError:
        listening = False
        check(
            f"bridge listening on {BRIDGE_HOST}:{BRIDGE_PORT}",
            False,
            "start Rhino 8 with the RhinoAlmondBridge plugin loaded"
            + (" (Rhino > Settings > Plug-ins shows whether it loaded)" if rhino_host.is_mac() else ""),
        )
    if listening:
        reply = bridge_client.ping()
        if reply.get("status") == "ok" and reply.get("bridge") == "almondbridge":
            check("bridge accepts this client's session token", True,
                  f"almondbridge {reply.get('version')} (protocol {reply.get('protocol')})")
            expected = reply.get("python_package")
            if expected and expected != f"almond-mcp@{__version__}":
                print(f"  note  almondbridge {reply.get('version')} pairs with {expected}; this is almond-mcp {__version__}")
        elif reply.get("code") == "unauthorized":
            found = bridge_client.token()
            check("bridge accepts this client's session token", False,
                  ("the token in " if found else "no token at ") + str(bridge_client.token_path()) +
                  (" is not this Rhino session's: restart Rhino, or unset ALMOND_BRIDGE_TOKEN" if found else
                   ": restart Rhino with almondbridge loaded (it writes the token at startup)"))
        elif reply.get("code") in ("unreachable", "not_bridge"):
            owner = rhino_host.describe_port_owner(rhino_host.port_owner(BRIDGE_PORT))
            check("bridge answers a ping", False, "; ".join(x for x in (reply.get("message", ""), owner) if x))
        else:
            print("  note  this almondbridge predates session tokens (protocol 2): update it in Rhino's Package Manager")

    print("\nAll checks passed." if ok else "\nSome checks failed (see above).")
    return 0 if ok else 1


def _doctor_host() -> None:
    """Informational: where Rhino 8, the installed almondbridge and Claude Desktop's config are. Never fails the
    run (Rhino can be installed elsewhere, and Claude Code users have no Desktop config); the bridge check decides."""
    print("Rhino 8:")
    if not rhino_host.supported():
        print(f"  note  Rhino 8 runs on Windows and macOS; this is {sys.platform}, so only a remote bridge can work")
        return
    rhino = rhino_host.find_rhino()
    if rhino is not None:
        print(f"  ok    Rhino 8 found - {rhino}")
    else:
        where = " or ".join(str(p) for p in rhino_host.rhino_app_candidates())
        print(f"  note  Rhino 8 not at {where} (fine if it is installed elsewhere; do not upgrade or reinstall it)")
    versions = rhino_host.installed_bridge_versions()
    if versions:
        print(f"  ok    {rhino_host.BRIDGE_PACKAGE} installed - {', '.join(versions)} in {rhino_host.packages_dir()}")
    else:
        print(f"  note  no {rhino_host.BRIDGE_PACKAGE} in {rhino_host.packages_dir()}; install it with: "
              f"{rhino_host.yak_install_command(rhino_host.find_yak())}")
    command = rhino_host.claude_desktop_almond_command()
    if command is not None:
        print(f"  ok    Claude Desktop runs Almond with {command!r} ({rhino_host.claude_desktop_config()})")
        full = rhino_host.bare_command_unreachable_from_dock(command)
        if full:
            print(f"  note  Claude Desktop started from the Dock may not find {command!r} ({full} is outside launchd's "
                  f"PATH); if it reports 'spawn {command} ENOENT', set \"command\" to \"{full}\"")


def cmd_paths(args: argparse.Namespace) -> int:
    for env_var, name in paths.LIBRARY_DIRS.items():
        print(f"{name:20} {paths.resolve_dir(env_var)}   ({env_var})")
    print(f"{'state DB':20} {paths.resolve_state_db()}   ({paths.STATE_DB_ENV})")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    # Resolving before import scaffolds the user data dir on first run, so
    # the module-level indexers in server.py find their directories.
    for env_var in paths.LIBRARY_DIRS:
        paths.resolve_dir(env_var)
    from almond_mcp import compact, old_tools, server

    if getattr(args, "old_tools", False):
        os.environ[old_tools.LIST_ENV] = "1"
    if compact.wanted(getattr(args, "compact", False)):
        import asyncio
        from almond_mcp import tool_catalogue
        compact.enable(server.mcp, asyncio.run(tool_catalogue.records(server.mcp)))
    server.mcp.run()
    return 0


def cmd_design_codes(args: argparse.Namespace) -> int:
    from almond_mcp.design_codes import listing
    data = listing()
    if args.json:
        print(json.dumps(data, indent=2))
        return 1 if data["problems"] else 0
    print(f"Design code profiles (default: {data['default']}; user folder: {data['user_dir']})\n")
    for p in data["profiles"]:
        state = "verified" if p["verified"] else "UNVERIFIED: " + ", ".join(p["unverified"])
        print(f"  {p['id']:<16} {p['name']}  [{p['origin']}; {state}]")
    for problem in data["problems"]:
        print(f"  ! {problem}")
    return 1 if data["problems"] else 0


def cmd_solve(args: argparse.Namespace) -> int:
    import io
    from almond_mcp.structure_study import main as solve
    # utf-8-sig: .NET writes a byte-order mark to a child's stdin when the console encoding is UTF-8
    return solve(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8-sig"),
                 io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8"))


def cmd_environment(args: argparse.Namespace) -> int:
    import io
    from almond_mcp.environment.panel import main as environment
    return environment(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8-sig"),
                       io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8"))


def cmd_laser(args: argparse.Namespace) -> int:
    """`almond-mcp laser`: the laser-cut engine behind the AlmondLaserCut command in Rhino."""
    from almond_mcp.manufacture.laser_cut import main as laser
    return _converse(laser)


def cmd_print(args: argparse.Namespace) -> int:
    """`almond-mcp print`: the 3D-print engine behind the AlmondPrint3D command in Rhino."""
    from almond_mcp.manufacture.print_3d import main as slicer
    return _converse(slicer)


def _converse(engine) -> int:
    import io
    # a conversation in JSON lines with the Rhino command (see manufacture.serve); utf-8-sig as in cmd_solve
    return engine(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8-sig"),
                  io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n"))


def cmd_library(args: argparse.Namespace) -> int:
    from almond_mcp.asset_repository import serve_library
    return serve_library(args.port, args.open)


def cmd_wind(args: argparse.Namespace) -> int:
    import io
    from almond_mcp.environment.wind.engine import main as wind
    # stdin is left to the engine: it listens for "stop" during a run and needs the pipe on its own handle
    return wind(None, io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="almond-mcp",
        description="Almond MCP server for Rhino 8 (semantic scene layer, "
        "curated asset libraries, Karamba capsules).",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="start the MCP server (default)")
    serve.add_argument("--compact", action="store_true",
                       help="list only the most used tools; the AI looks up the rest (saves tokens)")
    serve.add_argument("--old-tools", action="store_true",
                       help="also list the tool names that 0.9 merged away (they can be called either way)")
    tool_handlers = tool_cli.add_parsers(sub)
    fetch = sub.add_parser(
        "fetch-assets", help="report missing/invalid model files and their sources"
    )
    fetch.add_argument("--no-download", action="store_true",
                     help="do not auto-download the generated (CC BY 4.0) models")
    fetch.add_argument("--generated", action="store_true",
                       help="only the generated library: download every model now (prefetch for offline use)")
    fetch.add_argument(
        "--open", action="store_true", help="open missing assets' source pages"
    )
    fetch.add_argument(
        "--verbose", action="store_true", help="also list assets that are ok"
    )
    sub.add_parser("doctor", help="check directories, manifests, DB, and bridge")
    sub.add_parser("paths", help="print resolved directories")
    audit = sub.add_parser("audit-assets", help="verify generated GLBs, embedded passports, contracts and previews offline")
    audit.add_argument("--require-models", action="store_true",
                       help="fail for models not downloaded yet (default: list them)")

    sub.add_parser("solve", help="native structural study: JSON on stdin, JSON on stdout")
    sub.add_parser("laser", help="laser-cut engine of the AlmondLaserCut command: JSON lines on stdin and stdout")
    sub.add_parser("print", help="3D-print engine of the AlmondPrint3D command: JSON lines on stdin and stdout")
    sub.add_parser("environment", help="environment workspace engine (rooms, constructions, studies): JSON on stdin, JSON on stdout")
    sub.add_parser("wind", help="live wind study engine: JSON lines on stdin and stdout, frames to a folder for Rhino")
    codes = sub.add_parser("design-codes", help="list and validate design code profiles")
    codes.add_argument("--json", action="store_true", help="machine-readable listing")

    library = sub.add_parser("library", help="open the unified model and drawing archive")
    library.add_argument("--port", type=int, default=8767, help="loopback HTTP port (default: 8767)")
    library.add_argument("--open", action="store_true", help="open the archive in your browser")

    args = parser.parse_args(argv)
    handlers = {
        None: cmd_serve,
        "serve": cmd_serve,
        "fetch-assets": cmd_fetch_assets,
        "doctor": cmd_doctor,
        "paths": cmd_paths,
        "library": cmd_library,
        "audit-assets": cmd_audit_assets,
        "solve": cmd_solve,
        "laser": cmd_laser,
        "print": cmd_print,
        "environment": cmd_environment,
        "wind": cmd_wind,
        "design-codes": cmd_design_codes,
        **tool_handlers,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
