"""Place library assets in Rhino and export their Make2D linework for drawing_qa.py.

Needs Rhino 8 with almondbridge running (talks to the bridge directly, like the MCP server).

    python drawset.py place      [OUT [ID ...]]  # eligible clean blocks (all, or these) on layer ALMOND-DRAWSET (cleared first)
    python drawset.py place-mesh [OUT]      # every asset without a clean block, as its welded library mesh,
                                            # on layer ALMOND-DRAWMESH (cleared first)
    python drawset.py draw       [OUT]      # Make2D (block_drawing.make2d_script) per placement -> OUT/<id>.json
    python drawing_qa.py grade  OUT         # grade against docs/clean-block-drawing-standard.md
    python drawing_qa.py sheets OUT sheets  # A3 sheets (SVG + PNG): ACB-* for blocks, ACM-* for meshes

OUT defaults to almond_drawset in the system temp directory. Use a separate OUT for meshes.
Rhino finishes a script even after the bridge reply has timed out, so ``draw`` stops at the
first timeout rather than queueing every later Make2D behind a slow one.
"""
import json
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from almond_mcp import block_drawing, bridge_client, clean_blocks  # noqa: E402

OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir()) / "almond_drawset"
ONLY = sys.argv[3:]
LIB = REPO / "GeneratedAssetfiles"
Y0 = 600000.0  # a row well away from the user's model
Y_MESH = 800000.0

CLEAR = r'''
using System; using System.Collections.Generic; using Rhino; using Rhino.DocObjects;
public class Script { public static List<Guid> Run(RhinoDoc doc) {
  int li = doc.Layers.FindByFullPath("@@LAYER@@", -1);
  if (li >= 0) foreach (var o in doc.Objects.FindByLayer(doc.Layers[li])) doc.Objects.Delete(o, true);
  return new List<Guid>(); } }
'''


def send(script: str, timeout: int = 580) -> dict:
    reply = bridge_client.send(json.dumps({"type": "execute", "script": script, "timeout_s": timeout}).encode(),
                               timeout=timeout + 30)
    return json.loads(reply)


def place() -> None:
    plans = clean_blocks.load_library_plans(LIB)
    r = send(CLEAR.replace("@@LAYER@@", "ALMOND-DRAWSET"))
    print("clear", r.get("status"), r.get("message", "")[:200])
    x = 0.0
    report = Path(tempfile.gettempdir()) / "almond_drawset_report.json"
    rows = []
    for asset_id in [a for a in plans["eligible"] if not ONLY or a in ONLY]:
        plan = plans["assets"][asset_id]
        width = float(plan["dimensions_mm"][0])
        cage = str(LIB / plan["cage_file"]) if plan.get("cage_file") else ""
        report.unlink(missing_ok=True)
        script = clean_blocks.placement_script(plan, x_mm=x + width / 2, y_mm=Y0, z_mm=0, rotation_degrees=0,
                                               layer="ALMOND-DRAWSET", report_path=str(report), cage_path=cage)
        t = time.time()
        r = send(script)
        info = json.loads(report.read_text()) if report.is_file() else {}
        rows.append({"asset": asset_id, "status": r.get("status"), "message": r.get("message", "")[:300],
                     "seconds": round(time.time() - t, 1), **info})
        print(asset_id, r.get("status"), info.get("width"), info.get("depth"), info.get("height"),
              f"{time.time() - t:.1f}s", r.get("message", "")[:200] if r.get("status") != "success" else "")
        x += width + 1500
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "placed.json").write_text(json.dumps(rows, indent=1))


def place_mesh() -> None:
    from almond_mcp import server

    plans = clean_blocks.load_library_plans(LIB)
    r = send(CLEAR.replace("@@LAYER@@", "ALMOND-DRAWMESH"))
    print("clear", r.get("status"), r.get("message", "")[:200])
    x, rows = 0.0, []
    for asset_id in sorted(a for a in plans["assets"] if a not in plans["eligible"]):
        asset = server.generated_asset_indexer.get(asset_id) or {}
        width = float((asset.get("dimensions_mm") or {}).get("width") or 2000)
        t = time.time()
        result = json.loads(server.place_generated_asset(asset_id, x_mm=x + width / 2, y_mm=Y_MESH,
                                                         layer="ALMOND-DRAWMESH", weld_mesh=True))
        ids = result.get("imported_guids") or []
        rows.append({"asset": asset_id, "status": result.get("status"), "message": str(result.get("message", ""))[:300],
                     "seconds": round(time.time() - t, 1), "objects": ids})
        print(asset_id, result.get("status"), len(ids), "objects", f"{time.time() - t:.1f}s",
              str(result.get("message", ""))[:200] if result.get("status") != "success" else "")
        x += width + 1500
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "placed.json").write_text(json.dumps(rows, indent=1))


def draw() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for row in json.loads((OUT / "placed.json").read_text()):
        if row["status"] != "success":
            continue
        out = OUT / f"{row['asset']}.json"
        out.unlink(missing_ok=True)
        t = time.time()
        r = send(block_drawing.make2d_script(str(out), instance_id=row.get("instance", ""),
                                             object_ids=row.get("objects", ()),
                                             views=("plan", "front", "side", "axon")), timeout=900)
        print(row["asset"], r.get("status"), f"{time.time() - t:.1f}s",
              r.get("message", "")[:200] if r.get("status") != "success" else "", flush=True)
        if "timed out" in str(r.get("message", "")):
            print("Stopping: Rhino is still busy with that Make2D; later ones would queue behind it.")
            return


if __name__ == "__main__":
    {"place": place, "place-mesh": place_mesh, "draw": draw}[sys.argv[1]]()
