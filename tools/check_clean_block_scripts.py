"""Compile every generated clean-block C# script against the RhinoCommon SDK almondbridge pins.

    python tools/check_clean_block_scripts.py            # needs the .NET SDK (dotnet) and NuGet access

almondbridge supports every Rhino 8 service release, so the scripts the MCP server sends
must only use RhinoCommon API that exists in 8.0. This generates the placement script of
every eligible plan in GeneratedAssetfiles/clean_blocks.json, a synthetic plan that uses
every primitive shape, the SubD fit scripts, the block-drawing (Make2D and bake) scripts and
the scripts that tag placements and carry out edits for the scene ledger, and builds them all against the SDK version pinned in RhinoAlmondBridge/RhinoAlmondBridge.csproj.
Run by tools/prepare_release.ps1.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from almond_mcp import block_drawing, clean_blocks, scene_document  # noqa: E402

SYNTHETIC = {
    "asset_id": "check", "eligible": True, "strategy": "box", "plan_sha256": "0" * 64,
    "source_sha256": "0" * 64, "deviation": {"p95_mm": 1.0},
    "groups": [
        {"role": "TOP", "size_mm": [1600, 900, 40], "members": [{"center": [0, 0, 730], "x_axis": [1, 0, 0], "y_axis": [0, 1, 0]}]},
        {"role": "LEG", "shape": "cylinder", "size_mm": [710, 50, 50], "members": [
            {"center": [x, y, 355], "x_axis": [0, 0, 1], "y_axis": [1, 0, 0]} for x in (-700, 700) for y in (-400, 400)]},
        {"role": "BODY", "shape": "revolve", "size_mm": [400, 300, 300],
         "profile": [[-200, 0], [-200, 150], [200, 90], [200, 0]],
         "members": [{"center": [0, 0, 200], "x_axis": [0, 0, 1], "y_axis": [1, 0, 0]}]},
        {"role": "RAIL", "shape": "pipe", "size_mm": [600, 36, 700], "radius": 18.0,
         "path": [[-300, 0, 0], [-300, 0, 700], [300, 0, 700], [300, 0, 0]],
         "members": [{"center": [0, 0, 350], "x_axis": [1, 0, 0], "y_axis": [0, 1, 0]}]},
    ],
}


def pinned_version() -> str:
    csproj = (REPO / "RhinoAlmondBridge" / "RhinoAlmondBridge.csproj").read_text(encoding="utf-8")
    match = re.search(r'PackageReference Include="RhinoCommon" Version="([^"]+)"', csproj)
    if not match:
        raise SystemExit("RhinoAlmondBridge.csproj pins no RhinoCommon version")
    return match.group(1)


def scripts(library: Path) -> dict[str, str]:
    plans = clean_blocks.load_library_plans(library)
    out = {}
    material = {"base_color": [150, 110, 70], "metallic": 0.0, "roughness": 0.6, "opacity": 1.0}
    for asset_id in plans.get("eligible", []):
        plan = plans["assets"][asset_id]
        cage = str(library / plan["cage_file"]) if plan.get("cage_file") else ""
        out[asset_id] = clean_blocks.placement_script(
            plan, x_mm=1000.0, y_mm=-250.5, z_mm=0.0, rotation_degrees=90.0, layer='Check "layer"',
            report_path=r"C:\tmp\report.json", material=material, material_name="ALMOND::check",
            passport={"note": 'say "hi"'}, cage_path=cage)
    out["synthetic"] = clean_blocks.placement_script(SYNTHETIC, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0,
                                                     layer="L", report_path="r.json")
    for hard in (False, True):
        for wrap in (0.0, 5.0):
            out[f"subd_fit_{int(hard)}_{int(wrap)}"] = clean_blocks.subd_fit_script(
                r"C:\tmp\in.txt", 30.0, hard, r"C:\tmp\out.txt", wrap_mm=wrap)
    out["make2d"] = block_drawing.make2d_script(r"C:\tmp\out.json", instance_id="", asset_id='gen-"x"',
                                                views=block_drawing.ALL_VIEWS)
    out["bake"] = block_drawing.bake_script(r"C:\tmp\in.txt", r"C:\tmp\r.json", "0" * 36, "gen-x", 20,
                                            z_mm=-1.5, replace=True)
    pose = {"x_mm": 1.0, "y_mm": -2.5, "z_mm": 0.0, "rotation_degrees": 90.0, "scale": 1.0}
    row = {"instance_id": 'instance_"1"', "asset_id": "gen-x", "room_id": None, "locked": True, "pose": pose}
    entries = {**scene_document.scene_entry('Flat "A"\n', "mm"), **scene_document.planned_entry(row), "room:r": ""}
    out["scene_tags"] = scene_document.stamp_script("scene_1", entries, [
        {"guid": "0" * 36, "tags": scene_document.instance_tags("scene_1", row), "reference_pose": pose},
        {"guid": "0" * 36, "tags": scene_document.UNTRACK}], r"C:\tmp\r.txt", known_key="file:x")
    out["scene_block"] = clean_blocks.placement_script(
        SYNTHETIC, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="L", report_path="r.json",
        scene_cs=scene_document.placement_cs("new[] { id }", "scene_1", row, entries))
    box = [0.0, -300.0, 0.0, 500.0, 300.0, 900.0]
    matrix = [0.0, -1.0, 0.0, 1500.5, 1.0, 0.0, 0.0, -2.0, 0.0, 0.0, 1.0, 0.0]
    blocks = [("Placement0", SYNTHETIC)] + [(f"Placement{n}", plans["assets"][a]) for n, a in enumerate(plans["eligible"][:2], 1)]
    out["scene_edit"] = scene_document.edit_script(
        "scene_1", "file:x", r"C:\tmp\r.txt", removes=[{"guid": "0" * 36, "at": box}],
        moves=[{"guid": "1" * 36, "at": matrix, "matrix": matrix}],
        placements=[{"instance_id": f"instance_{name}", "name": name, "source": clean_blocks.placement_class(
            name, plan, x_mm=1.5, y_mm=0, z_mm=0, rotation_degrees=30.0, layer="L", report_path="r.json", material=material,
            material_name="ALMOND::check", passport={"note": "x"},
            cage_path=str(library / plan["cage_file"]) if plan.get("cage_file") else "",
            scene_cs=scene_document.placement_cs("new[] { id }", "scene_1", row, {}))} for name, plan in blocks],
        stamps=[{"guid": "1" * 36, "tags": scene_document.instance_tags("scene_1", row), "reference_pose": pose}],
        entries=entries)
    # the server opens its state database on import: never the user's own from a check
    os.environ["RHINO_MCP_STATE_DB"] = str(Path(tempfile.mkdtemp(prefix="almond_check_")) / "state.sqlite3")
    from almond_mcp import server
    out["scene_mesh"] = server._restore_and_place_script(
        {"asset_id": "gen-x", "asset_key": "x", "_imported_guids": ["0" * 36], "_imported_layer_ids": [], "materials": [],
         "placement": {}, "spatial": {}, "dimensions_mm": {"width": 1, "depth": 1, "height": 1}}, {}, 1.0, 2.0, 0.0, 90.0, "L",
        scene_cs=scene_document.placement_cs("imported.Select(o => o.Id).ToList()", "scene_1", row, entries))
    return out


def namespaced(source: str, index: int) -> str:
    """Each script declares `public class Script`; give each its own namespace."""
    head, sep, body = source.partition("public class Script")
    if not sep:
        raise ValueError("script has no Script class")
    return f"{head}namespace Check{index} {{\n{sep}{body}\n}}\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--library", type=Path, default=REPO / "GeneratedAssetfiles")
    parser.add_argument("--rhinocommon", default=None, help="RhinoCommon NuGet version (default: the bridge's pin)")
    args = parser.parse_args()
    if not shutil.which("dotnet"):
        print("dotnet (the .NET SDK) is needed to compile the scripts.", file=sys.stderr)
        return 2
    version = args.rhinocommon or pinned_version()
    generated = scripts(args.library)
    with tempfile.TemporaryDirectory(prefix="almond-cs-check-") as work:
        work = Path(work)
        (work / "Check.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net48</TargetFramework>
    <LangVersion>latest</LangVersion>
    <OutputType>Library</OutputType>
    <TreatWarningsAsErrors>false</TreatWarningsAsErrors>
    <NoWarn>CS0162;CS0168;CS0219</NoWarn>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="RhinoCommon" Version="{version}" ExcludeAssets="runtime" />
    <Reference Include="System.Drawing" />
  </ItemGroup>
</Project>
""", encoding="utf-8")
        names = sorted(generated)
        for i, name in enumerate(names):
            (work / f"s{i:03d}.cs").write_text(namespaced(generated[name], i), encoding="utf-8")
        result = subprocess.run(["dotnet", "build", str(work / "Check.csproj"), "-nologo", "-v", "q",
                                 "-clp:NoSummary;ErrorsOnly"], capture_output=True, text=True)
        if result.returncode != 0:
            errors = sorted({line.strip() for line in (result.stdout + result.stderr).splitlines() if "error" in line})
            for line in errors[:40]:
                match = re.search(r"s(\d{3})\.cs", line)
                where = names[int(match.group(1))] if match else "?"
                print(f"[{where}] {line}", file=sys.stderr)
            print(f"{len(errors)} compile errors against RhinoCommon {version}.", file=sys.stderr)
            return 1
    print(f"{len(generated)} generated scripts compile against RhinoCommon {version}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
