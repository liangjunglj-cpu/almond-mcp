# Almond 0.9.0 (in preparation)

**almondbridge 0.9.0** (Yak, Rhino 8 / Windows) and **almond-mcp 0.9.0** (PyPI wheel). Not built, not published.
0.8.1 (PR #58) was prepared but never published; its contents are part of 0.9.0 ([release-0.8.1.md](release-0.8.1.md)).

## What is new

- **The Rhino file is the source of truth for furnished scenes.** `sync_scene` brings Almond's scene record in line with
  the open document after furniture was moved, copied or deleted there. `validate_scene_layout` checks the furniture where
  it stands now and says which it checked. Scenes travel inside the `.3dm`. ([scene-sync.md](scene-sync.md))
- **Edits you can check first.** `propose_scene_edit` shows poses and new collisions without changing anything;
  `commit_scene_edit` carries all of it out as one undo step, or none of it.
- **Fewer, clearer tools.** 83 listed tools instead of 96; 17 old names still work but are not listed
  ([tool-surface-audit.md](tool-surface-audit.md)). Every parameter is described, with its allowed values
  ([tool-parameters.md](tool-parameters.md)).
- **Manufacture**: laser-cut preparation and a 3D-print preview ([tools list](compact-mode-and-command-line.md)).
- **Compact mode and a command line** for AI apps that load every tool.
- **Benchmarks**: the thermal engine against ASHRAE 140 / BESTEST, daylight against closed forms, frame buckling against a
  mesh-free reference ([environmental-analysis.md](environmental-analysis.md), [native-solver.md](native-solver.md)).

## Results that change

- **Façade radiation and thermal results** differ from 0.8: ground-reflected light was spread unevenly over the wall
  directions, up to 35 % too much on one wall of the benchmark building and 33 % too little on the opposite one. Daylight
  factors move by less than 1 %.
- `validate_scene_layout` counts every collision, also those beyond the listed ones.

## Fixed

- `analyze_structural_reference("arch")` failed in every MCP client, and so did arches with fixed ends.
- The map of a room daylight study was drawn 1000 times too small in millimetre documents.
- `assign_material` named structural tags it had not written.

## What stays (BETA), and known limits

- **Environment tools.** Heating is inside the BESTEST range. Cooling is above it: 8 % for the light building, 77 % for the
  heavy one; summer peaks read 2-5 K high. Every thermal result says so. Daylight has no comparison with Radiance.
- Karamba route.
- **`commit_scene_edit` places only the 46 models that have a clean block**; others go through `place_generated_asset` first.
- Invalid parameter values now fail as validation errors of the MCP layer, not as Almond's `{"status": "error"}`.
- Collision checks use bounding boxes.
- **Mac**: the code is prepared, no Mac package is published until [macos-test-checklist.md](macos-test-checklist.md) is done.

## Tests

Full suite on `6ab61f8` (2026-12-17): 2191 passed, 11 skipped (8 runtime and 1 web view check for macOS only, 2 need numba), 10 expected
failures (the BESTEST results out of range). The changes after it were tested with their own test files.

## Before publishing

1. Done: version 0.9.0 in `pyproject.toml`, `almond_mcp/__init__.py`, `uv.lock`, `RhinoAlmondBridge.csproj`, `yak/manifest.yml` (two places).
2. `integrate/0.9` pushed and its CI green, the macOS job included.
3. `tools/prepare_release.ps1`, then on that exact Yak in Rhino 8: checks 1-5 of [release-0.8.md](release-0.8.md), 6-8 of
   [release-0.8.1.md](release-0.8.1.md), and all 18 steps of [scene-sync.md](scene-sync.md).
4. Model files on the v0.9.0 GitHub release **before** the wheel goes to PyPI: installs download from the release of their version.
5. Order: GitHub release, PyPI, Yak, Food4Rhino.
6. The skills in `skills/agensi` that name old tools, updated.
