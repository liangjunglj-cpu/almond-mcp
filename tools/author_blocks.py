"""Build the hand-modelled clean blocks (tools/authored_blocks) into the generated library.

    python tools/author_blocks.py               # everything
    python tools/author_blocks.py --only ID ... # some of it

Two kinds:

* rebuilds of library meshes that fit badly or not at all (chairs.py): the plan and cage are replaced;
  the GLB is untouched, and the block must pass the usual gates against it;
* new assets (furniture.py): the GLB, contract, manifest, catalogue, provenance and structural
  load are written too, all from the same parts as the block.

Run tools/document_generation_sources.py and render the previews afterwards (see
GeneratedAssetfiles/README.md).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "tools")]
import build_generated_assets as library_builder  # noqa: E402
from almond_mcp import clean_blocks, drafting, exchange  # noqa: E402
from authored_blocks import chairs, core, fixtures, furniture  # noqa: E402

LIBRARY = REPO / "GeneratedAssetfiles"
REBUILDS = [chairs.webbed_armchair, chairs.leather_lounge_chair, chairs.cantilever_armchair, chairs.bollard,
            chairs.birch_stool, fixtures.square_column, fixtures.kitchen_range]
DIMENSION_BASIS = "Ordinary nominal sizes from general practice; no standard, catalogue or product was consulted."


def read(name: str) -> dict:
    return json.loads((LIBRARY / name).read_text(encoding="utf-8"))


def write_glb(block: core.Block, path: Path) -> None:
    """The block's tessellation as a metre, Y-up GLB: one mesh per material, vertices welded."""
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
            "materials": [], "accessors": [], "bufferViews": [], "buffers": [{}]}
    blob = b""

    def view(data: bytes, target: int) -> int:
        nonlocal blob
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob += data + b"\0" * (-len(data) % 4)
        return len(gltf["bufferViews"]) - 1

    for k, (material, tris) in enumerate(sorted(block.by_material().items())):
        points = np.round(tris.reshape(-1, 3) / 1000.0, 6)[:, [0, 2, 1]] * [1, 1, -1]
        verts, index = np.unique(points, axis=0, return_inverse=True)
        index = np.asarray(index).reshape(-1, 3)
        index = index[(index[:, 0] != index[:, 1]) & (index[:, 1] != index[:, 2]) & (index[:, 2] != index[:, 0])]
        verts32 = verts.astype("<f4")
        gltf["accessors"] += [
            {"bufferView": view(verts32.tobytes(), 34962), "componentType": 5126, "count": len(verts), "type": "VEC3",
             "min": [float(v) for v in verts32.min(axis=0)], "max": [float(v) for v in verts32.max(axis=0)]},
            {"bufferView": view(index.astype("<u4").tobytes(), 34963), "componentType": 5125, "count": int(index.size), "type": "SCALAR"}]
        gltf["materials"].append({"name": exchange.material_name(material)})
        gltf["meshes"].append({"primitives": [{"attributes": {"POSITION": 2 * k}, "indices": 2 * k + 1, "material": k}]})
        gltf["nodes"].append({"mesh": k})
        gltf["scenes"][0]["nodes"].append(k)
    gltf["buffers"][0]["byteLength"] = len(blob)
    text = json.dumps(gltf, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<III", 0x46546C67, 2, 28 + len(text) + len(blob)) + struct.pack("<II", len(text), 0x4E4F534A)
                     + text + struct.pack("<II", len(blob), 0x004E4942) + blob)


def add_load(aid: str, self_kg: float, use_kg: float, use: str) -> None:
    """One line in structural-loads.json, which is laid out by hand."""
    path = LIBRARY / "structural-loads.json"
    text = path.read_text(encoding="utf-8")
    line = '    %-37s {"self_kg": %-4s "use_kg": %-4s "use": %s}' % (json.dumps(aid) + ":", f"{self_kg},", f"{use_kg},", json.dumps(use))
    rows = text.split("\n")
    found = next((i for i, row in enumerate(rows) if row.strip().startswith(json.dumps(aid) + ":")), None)
    if found is not None:
        rows[found] = line + ("," if rows[found].rstrip().endswith(",") else "")
    else:
        last = max(i for i, row in enumerate(rows) if row.startswith('    "gen-'))
        rows[last] = rows[last].rstrip().rstrip(",") + ","
        rows.insert(last + 1, line)
    text = "\n".join(rows)
    json.loads(text)
    path.write_text(text, encoding="utf-8")


def save_plan(plans: dict, block: core.Block, model: Path, basis: str) -> bool:
    mesh = drafting.load_triangles(model, "mm", "y")
    deviation, reasons = core.measure(block, mesh)
    plan = block.plan(model, deviation, reasons, basis)
    print(f"{'OK' if plan['eligible'] else '--'} {block.asset_id}: {len(block.parts)} parts, p95 {deviation['p95_mm']} mm, "
          f"max {deviation['max_mm']} mm: {plan['reason']}", flush=True)
    if not plan["eligible"]:
        return False  # keep whatever plan the asset had
    cage = LIBRARY / clean_blocks.SUBD_DIR / f"{block.asset_id}.cage"
    if block.cage():
        cage.write_bytes(block.cage().encode("utf-8"))
    else:
        cage.unlink(missing_ok=True)
    plans["assets"][block.asset_id] = plan
    return True


def add_asset(entry: dict, block: core.Block, records: dict, catalogue: dict, provenance: dict) -> Path:
    """Write one new asset's GLB and contract, and its records."""
    aid = block.asset_id
    size = np.ptp(block.triangles().reshape(-1, 3), axis=0)
    dims = {k: round(float(v), 1) for k, v in zip(("width", "depth", "height"), size)}
    geometry = json.dumps(block.groups(), sort_keys=True) + block.cage()
    previous = provenance["assets"].get(aid, {})
    evidence = {
        "generator": "almond_parametric", "definition": f"tools/authored_blocks/furniture.py#{entry['build'].__name__}",
        "definition_sha256": hashlib.sha256(geometry.encode()).hexdigest(), "dimension_basis": DIMENSION_BASIS,
    }
    same = all(previous.get(k) == v for k, v in evidence.items())
    evidence["generated_at"] = previous["generated_at"] if same else datetime.date.today().isoformat()
    provenance["assets"][aid] = evidence
    card = {
        "asset_id": aid, "category": block.category, "product": entry["product"], "variant": entry["variant"],
        "dimensions_mm": dims, "render_material_id": block.material, "generator": "almond_parametric",
        "prompt": f"{entry['product']}: {entry['variant']}.", "tags": entry["tags"], "drawing_roles": entry["roles"],
        "geometry_mode": entry["mode"], "support_plane": entry["plane"], "clearance_mm": entry["clearance_mm"],
        "placement_priority": entry["priority"], "lod": "medium",
        **({"mount_height_mm": entry["mount"]} if entry["mount"] is not None else {}),
    }
    others = [a for a in catalogue["assets"] if a["asset_id"] != aid]
    at = next((i for i, a in enumerate(catalogue["assets"]) if a["asset_id"] == aid), len(others))
    catalogue["assets"] = others[:at] + [card] + others[at:]
    add_load(aid, *entry["kg"])
    with tempfile.TemporaryDirectory() as work:
        raw = Path(work) / f"{aid}.glb"
        write_glb(block, raw)
        records[aid] = library_builder.normalise(card, raw, LIBRARY / "models", library_builder.load_material_colours(),
                                                 provenance["assets"])
    return LIBRARY / "models" / f"{aid}.glb"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="*", default=[], metavar="ASSET_ID")
    args = parser.parse_args()
    wanted = lambda aid: not args.only or aid in args.only
    manifest, catalogue, provenance = (read(n) for n in ("manifest.json", "catalogue.json", "provenance.json"))
    plans = clean_blocks.load_library_plans(LIBRARY)
    records = {a["asset_id"]: a for a in manifest["assets"]}
    failed = []

    for build in REBUILDS:
        block = build()
        if wanted(block.asset_id) and not save_plan(
                plans, block, LIBRARY / "models" / f"{block.asset_id}.glb",
                f"modelled by hand (tools/authored_blocks/{build.__module__.rpartition('.')[2]}.py#{build.__name__}) to dimensions measured from the library mesh"):
            failed.append(block.asset_id)
    for entry in furniture.CATALOGUE:
        block = entry["build"]()
        if not wanted(block.asset_id):
            continue
        model = add_asset(entry, block, records, catalogue, provenance)
        if not save_plan(plans, block, model, f"modelled from exact parts (tools/authored_blocks/furniture.py#{entry['build'].__name__}); the GLB is the same parts, tessellated"):
            failed.append(block.asset_id)

    manifest["assets"] = list(records.values())
    manifest.update(license_note=library_builder.ASSET_LICENSE_NOTE, catalogue_region=library_builder.CATALOGUE_REGION)
    for name, data in (("manifest.json", manifest), ("catalogue.json", catalogue), ("provenance.json", provenance)):
        (LIBRARY / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    plans["eligible"] = sorted(a for a, p in plans["assets"].items() if p.get("eligible"))
    (LIBRARY / "clean_blocks.json").write_text(json.dumps(plans, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(plans['eligible'])}/{len(manifest['assets'])} assets have clean blocks")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
