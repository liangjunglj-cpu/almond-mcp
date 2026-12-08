"""Fit native block plans for the generated library.

    python tools/build_clean_blocks.py               # offline: boxes, cylinders, boards, bars (no Rhino)
    python tools/build_clean_blocks.py --check       # fail if any plan or cage is stale
    python tools/build_clean_blocks.py --subd [ID ...]   # Rhino running: SubD plans for soft assets

The offline pass rewrites GeneratedAssetfiles/clean_blocks.json, keeping SubD plans whose
GLB and cage still match. The --subd pass asks the Rhino bridge to QuadRemesh each part of
an asset the offline pass could not fit and to make an interpolated SubD; plans that pass
the same deviation gates store their quad cages in GeneratedAssetfiles/clean_blocks/.
place_clean_block builds eligible plans as Rhino blocks; see
docs/research-2026-11-clean-blocks.md for the method and the gates.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from almond_mcp import clean_blocks  # noqa: E402


def _write_atomic(target: Path, data: bytes) -> None:
    """Write beside the target, then swap it in: the server and tests never read half a file."""
    temp = target.with_name(target.name + ".tmp")
    temp.write_bytes(data)
    os.replace(temp, target)


def _save(target: Path, plans: dict) -> None:
    plans["eligible"] = sorted(a for a, p in plans["assets"].items() if p.get("eligible"))
    plans["plan_version"], plans["fitter"] = clean_blocks.PLAN_VERSION, clean_blocks.fitter_fingerprint()
    _write_atomic(target, (json.dumps(plans, indent=1) + "\n").encode("utf-8"))


def gate_exception(plan: dict, parts: list[dict], failed: int, allow_mm: float, reason: str) -> dict:
    """Make an ineligible SubD plan eligible under a recorded, approved exception to the max
    deviation gate only: every p95 gate (pooled and per part) must still hold, nothing may have
    failed to remesh, and the worst deviation must stay within ``allow_mm``."""
    dev = plan.get("deviation") or {}
    worst = max(dev.get("mesh_to_block", {}).get("max_mm", 0), dev.get("block_to_mesh", {}).get("max_mm", 0))
    p95_ok = (dev.get("p95_mm", 1e9) <= clean_blocks.MAX_P95_MM
              and all(max(q["to_p95"], q["back_p95"]) <= clean_blocks.MAX_P95_MM for q in parts))
    only_max = all("max deviation" in r or "miss the gates on their own" in r for r in plan["reason"].split("; "))
    if plan.get("eligible") or failed or not p95_ok or not only_max or worst > allow_mm:
        return plan
    plan["gate_exception"] = {"max_deviation_mm": allow_mm, "standard_mm": clean_blocks.MAX_DEVIATION_MM,
                              "measured_max_mm": worst, "reason": reason, "approved": "user, " + time.strftime("%Y-%m-%d")}
    plan["eligible"] = True
    plan["reason"] = (f"passes with a recorded gate exception: max deviation {worst} mm <= {allow_mm} "
                      f"(standard {clean_blocks.MAX_DEVIATION_MM}); {reason}")
    return plan


def fit_subd(library: Path, ids: list[str], edges: tuple[float, ...], wrap: bool = False,
             max_quads: int | None = None, hard_edges: bool = True,
             allow_max_mm: float | None = None, exception_reason: str = "") -> int:
    from almond_mcp import bridge_client

    if bridge_client.ping().get("status") != "ok":
        print("The Rhino bridge is not reachable: start Rhino 8 with almondbridge loaded.", file=sys.stderr)
        return 1
    target = library / "clean_blocks.json"
    plans = clean_blocks.load_library_plans(library)
    manifest = {a["asset_id"]: a for a in json.loads((library / "manifest.json").read_text(encoding="utf-8"))["assets"]}
    if not ids:
        ids = sorted(a for a, p in plans["assets"].items()
                     if not p.get("eligible") and manifest.get(a, {}).get("category") in clean_blocks.SUBD_CATEGORIES)
    (library / clean_blocks.SUBD_DIR).mkdir(exist_ok=True)
    work = Path(tempfile.gettempdir())

    def fit_one(asset_id: str) -> None:
        asset = manifest[asset_id]
        model = library / (asset.get("file") or f"models/{asset_id}.glb")
        split = clean_blocks.wrap_split(model) if wrap else clean_blocks.split_parts(model)
        wrap_mm = round(max(3.0, float((split["span"] ** 2).sum() ** 0.5) / 250), 1) if wrap else 0.0
        if not split["failing"] or len(split["failing"]) > clean_blocks.MAX_SUBD_PARTS:
            reason = "no part needs SubD" if not split["failing"] else f"{len(split['failing'])} soft parts (max {clean_blocks.MAX_SUBD_PARTS})"
            print(f"-- {asset_id} (SubD): skipped, {reason}")
            return
        attempts = []
        quads = max_quads or (10000 if wrap else 2000)
        # hard edges (creases) as the last resort; off when they follow surface texture
        for edge, hard in [(e, False) for e in edges] + ([(edges[0], True)] if hard_edges else []):
            source, out = work / f"almond_subd_in_{asset_id}.txt", work / f"almond_subd_out_{asset_id}.txt"
            out.unlink(missing_ok=True)
            clean_blocks.write_subd_input(source, split["failing"], split["every"])
            script = clean_blocks.subd_fit_script(str(source), edge, hard, str(out), wrap_mm=wrap_mm,
                                                  max_quads=quads)
            reply = json.loads(bridge_client.send(json.dumps({"type": "execute", "script": script, "timeout_s": 1200}).encode(), timeout=1260))
            if reply.get("status") != "success" or not out.is_file():
                attempts.append({"edge_mm": edge, "hard_edges": hard, "reason": f"Rhino: {reply.get('message', 'no output')}"})
                continue
            parts, to_mesh, from_mesh, failed = clean_blocks.parse_subd_result(out.read_text(encoding="utf-8"))
            plan, cage = clean_blocks.plan_with_subd(split, asset_id, asset.get("category", ""), parts, to_mesh,
                                                     from_mesh, failed, edge_mm=edge, hard_edges=hard,
                                                     wrap_mm=wrap_mm)
            if quads != 2000:  # the QuadRemesh cap the cage was fitted with (recorded when not the default)
                clean_blocks.record_subd_setting(plan, "max_quads", quads)
            if hard:  # hard-edge cages are welded below this angle before the SubD (texture folds)
                clean_blocks.record_subd_setting(plan, "crease_weld_deg", 30.0)
            if allow_max_mm is not None:
                plan = gate_exception(plan, parts, failed, allow_max_mm, exception_reason)
            attempts.append({"edge_mm": edge, "hard_edges": hard, "reason": plan["reason"], "deviation": plan.get("deviation")})
            print(f"   {asset_id}: edge {edge} hard {hard}{f' wrap {wrap_mm}' if wrap else ''} -> {plan['reason']}")
            if plan["eligible"]:
                _write_atomic(library / plan["cage_file"], cage.encode("utf-8"))
                plans["assets"][asset_id] = plan
                break
        else:
            plans["assets"][asset_id] = {**plans["assets"].get(asset_id, {}), "subd_attempts": attempts}
        verdict = "OK" if plans["assets"][asset_id].get("eligible") else "--"
        print(f"{verdict} {asset_id} (SubD): {attempts[-1]['reason']}")
        _save(target, plans)

    for asset_id in ids:
        for attempt in (1, 2):  # Rhino's remeshing can briefly exhaust memory: retry once, then skip
            try:
                fit_one(asset_id)
                break
            except MemoryError:
                print(f"!! {asset_id} (SubD): out of memory{', retrying' if attempt == 1 else ', skipped'}")
    print(f"{len(plans['eligible'])}/{len(plans['assets'])} assets eligible -> {target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--library", type=Path, default=REPO / "GeneratedAssetfiles")
    parser.add_argument("--check", action="store_true", help="only verify the plans match the GLBs and cages")
    parser.add_argument("--subd", nargs="*", metavar="ASSET_ID",
                        help="fit SubD plans in Rhino (all failing soft assets when no ids are given)")
    parser.add_argument("--wrap", action="store_true",
                        help="with --subd: ShrinkWrap the whole asset (fragments included) before the SubD fit")
    parser.add_argument("--edge", type=float, nargs="+", default=list(clean_blocks.SUBD_EDGES_MM),
                        help="SubD quad edge lengths to try in order, mm")
    parser.add_argument("--max-quads", type=int, default=None,
                        help="QuadRemesh quad cap per fit (default 2000, 10000 with --wrap); raise it when "
                             "finer --edge values give identical results")
    parser.add_argument("--allow-max-mm", type=float, default=None,
                        help="with --subd: accept a fit that fails only the max deviation gate, up to this many mm, "
                             "as a recorded exception (needs --exception-reason; only with the library owner's OK)")
    parser.add_argument("--exception-reason", default="",
                        help="why the exception is acceptable; stored in the plan")
    parser.add_argument("--no-hard-edges", action="store_true",
                        help="with --subd: never fall back to a creased (hard-edge) fit; for assets whose "
                             "creases follow surface texture (woven webbing) rather than real edges")
    args = parser.parse_args()
    target = args.library / "clean_blocks.json"
    if args.check:
        stale = clean_blocks.stale_plans(args.library, clean_blocks.load_library_plans(args.library))
        if stale:
            print(f"{len(stale)} stale clean-block plans: {', '.join(stale)}. "
                  "Run python tools/build_clean_blocks.py", file=sys.stderr)
            return 1
        print("Every plan in clean_blocks.json matches its generated GLB.")
        return 0
    if args.allow_max_mm is not None and not args.exception_reason:
        parser.error("--allow-max-mm needs --exception-reason")
    if args.subd is not None:
        return fit_subd(args.library, args.subd, tuple(args.edge), wrap=args.wrap, max_quads=args.max_quads,
                        hard_edges=not args.no_hard_edges, allow_max_mm=args.allow_max_mm,
                        exception_reason=args.exception_reason)
    plans = clean_blocks.build_library_plans(args.library, previous=clean_blocks.load_library_plans(args.library))
    _save(target, plans)
    for asset_id, plan in plans["assets"].items():
        mark = "OK" if plan.get("eligible") else "--"
        print(f"{mark} {asset_id}: {plan.get('reason')}")
    print(f"{len(plans['eligible'])}/{len(plans['assets'])} assets eligible -> {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
