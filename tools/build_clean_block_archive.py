"""Build the Rhino plug-in's library archive with the clean blocks in it.

Builds the ordinary archive, then gives every asset with a clean block a 3dm the panel places and a GLB its viewer
shows. Needs Rhino 8: it runs a windowless one, and an open Rhino is not touched.

    python tools/build_clean_block_archive.py DESTINATION
"""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "GeneratedAssetfiles"
EXPORT = ROOT / "tools" / "clean_block_export"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def glb(mesh: dict, material: dict, name: str) -> bytes:
    """The viewer's convention: numeric millimetres, Y up (x, z, -y)."""
    turn = lambda a: np.stack([a[:, 0], a[:, 2], -a[:, 1]], 1).astype("<f4")
    v, n = turn(np.asarray(mesh["v"], float)), turn(np.asarray(mesh["n"], float))
    f = np.asarray(mesh["f"], "<u4").ravel()
    blobs = [v.tobytes(), n.tobytes(), f.tobytes()]
    views, at = [], 0
    for blob, target in zip(blobs, (34962, 34962, 34963)):
        views.append({"buffer": 0, "byteOffset": at, "byteLength": len(blob), "target": target})
        at += len(blob)
    r, g, b = (((c / 255 + 0.055) / 1.055) ** 2.4 if c > 10 else c / 255 / 12.92 for c in material["base_color"])
    opacity = float(material.get("opacity", 1))
    head = {"asset": {"version": "2.0", "generator": "almond clean block"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "name": name}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "material": 0}]}],
            "materials": [{"name": "ALMOND::" + material["material_id"], "doubleSided": True,
                           "alphaMode": "BLEND" if opacity < 1 else "OPAQUE",
                           "pbrMetallicRoughness": {"baseColorFactor": [r, g, b, opacity],
                                                    "metallicFactor": material["metallic"], "roughnessFactor": material["roughness"]}}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3",
                           "min": v.min(0).tolist(), "max": v.max(0).tolist()},
                          {"bufferView": 1, "componentType": 5126, "count": len(n), "type": "VEC3"},
                          {"bufferView": 2, "componentType": 5125, "count": len(f), "type": "SCALAR"}],
            "bufferViews": views, "buffers": [{"byteLength": at}]}
    text = json.dumps(head, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(text) + at) + struct.pack("<I4s", len(text), b"JSON") + text
            + struct.pack("<I4s", at, b"BIN\0") + b"".join(blobs))


def main(destination: Path) -> None:
    from almond_mcp import clean_blocks
    from build_archive_bundle import build_bundle

    plans = clean_blocks.load_library_plans(LIBRARY)
    stale = clean_blocks.stale_plans(LIBRARY, plans)
    if stale:
        raise SystemExit(f"stale clean-block plans: {stale}")
    roles = {r: {"color": list(c), "plot_weight": w} for r, (c, w) in clean_blocks.ROLE_STYLE.items()}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        job = []
        for aid in plans["eligible"]:
            plan = plans["assets"][aid]
            (tmp / f"{aid}.cs").write_text(clean_blocks.placement_script(
                plan, x_mm=0, y_mm=0, z_mm=0, rotation_degrees=0, layer="EXPORT", report_path=str(tmp / "report.json"),
                cage_path=str(LIBRARY / plan["cage_file"]) if plan.get("cage_file") else ""), encoding="utf-8")
            job.append({"id": aid, "script": str(tmp / f"{aid}.cs"), "block": str(tmp / f"{aid}.3dm"),
                        "mesh": str(tmp / f"{aid}.mesh.json"), "roles": roles})
        (tmp / "job.json").write_text(json.dumps(job))
        subprocess.run(["dotnet", "run", "--project", str(EXPORT), "-c", "Release", "--", str(tmp / "job.json")], check=True)

        build_bundle(destination)
        bundle = json.loads((destination / "bundle.json").read_text(encoding="utf-8"))
        catalogue = json.loads((destination / "api/catalogue.json").read_text(encoding="utf-8"))
        materials = {m["material_id"]: m for m in json.loads((ROOT / "Materialfiles/manifest.json").read_text(encoding="utf-8"))["materials"]}

        def write(route, payload, mime, relative=None):
            relative = relative or route.lstrip("/")
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
            bundle["routes"][route] = {"path": relative, "sha256": hashlib.sha256(payload).hexdigest(), "mime": mime}
            return route

        records = {a["id"]: a for a in catalogue["assets"]}
        for aid in plans["eligible"]:
            plan, record = plans["assets"][aid], records[aid]
            if plan["source_sha256"].lower() != record["metadata"]["sha256"].lower():
                raise SystemExit(f"{aid}: its clean block was made from a different mesh")
            payload = (tmp / f"{aid}.3dm").read_bytes()
            mesh = json.loads((tmp / f"{aid}.mesh.json").read_text())
            record["clean_block"] = {
                "file": write(f"/files/clean-blocks/{aid}.3dm", payload, "application/octet-stream"),
                "preview_model": write(f"/files/clean-blocks/{aid}.glb",
                                       glb(mesh, materials[record["metadata"]["render_material_id"]], aid), "model/gltf-binary"),
                "sha256": hashlib.sha256(payload).hexdigest(), "roles": roles,
                "deviation_mm": plan["deviation"], "plan_sha256": plan["plan_sha256"]}
            write(record["record_url"], json.dumps(record, ensure_ascii=False, indent=2).encode(), "application/json")
        catalogue["counts"]["clean_blocks"] = len(plans["eligible"])
        write("/api/catalogue", json.dumps(catalogue, ensure_ascii=False).encode(), "application/json", "api/catalogue.json")
        bundle["counts"] = catalogue["counts"]
        (destination / "bundle.json").write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"counts": catalogue["counts"], "routes": len(bundle["routes"])}, indent=1))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]).resolve())
