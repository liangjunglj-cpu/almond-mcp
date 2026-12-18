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
- **Room daylight next to shading devices.** A fin, screen or canopy within 0.35 m of a room drawn as a closed volume
  made 0.8 treat the room as open: the daylight study ran without its walls and sDA read far too high, with no warning.
  The volume now stays the envelope unless the elements around it form walls and a roof; the reply says which elements
  were taken as shading, and `list_rooms` marks an envelope that could be read both ways (`envelope.ambiguous`). The
  new `almond:room_enclosure` tag (`define_room` `enclosure`: closed or open) settles it. A room drawn as a boundary
  curve with nothing around it now also gets its walls in the daylight study.

## Fixed

- `analyze_structural_reference("arch")` failed in every MCP client, and so did arches with fixed ends.
- The map of a room daylight study was drawn 1000 times too small in millimetre documents.
- `assign_material` named structural tags it had not written.
- A window drawn on the face of a room volume was reported as "on an opaque surface" (the room's own shell, cut at
  0.5 m cells); the shell is now cut at the window outline.
- Panel: the structure overlay stayed on screen in a new or opened document; the Site tab forgot the weather file when
  the panel reloaded or Rhino restarted (Rhino now keeps it in the plug-in's settings, and says when it has moved); a long overlay title shrank to 8 px; the mean daylight factor tile was a plain
  average over rooms (now weighted by area); storey drift had no Results card; support numbers in the diagram and the
  viewport now match the Supports table; library cards show the maker in the docked panel again.
- The structure panel takes up to 1,000 objects per study (was 200, and Rhino's picker stopped at 200 without a word);
  the solver's own memory check still refuses a model too large for it.

## What stays (BETA), and known limits

- **Environment tools.** Heating is inside the BESTEST range. Cooling is above it: 8 % for the light building, 77 % for the
  heavy one; summer peaks read 2-5 K high. Every thermal result says so. Daylight has no comparison with Radiance.
- Karamba route.
- **`commit_scene_edit` places only the 46 models that have a clean block**; others go through `place_generated_asset` first.
- Invalid parameter values now fail as validation errors of the MCP layer, not as Almond's `{"status": "error"}`.
- Collision checks use bounding boxes.
- **Rhino 8 for Mac is a beta.** Its package is the pre-release `almondbridge 0.9.0-beta.1` (Package Manager shows it
  with *Include pre-releases*). CI builds and tests it on a Mac; nobody has worked through
  [macos-test-checklist.md](macos-test-checklist.md) in Rhino for Mac yet. When that passes, the Mac package goes out
  as a plain version. Windows is the stable 0.9.0.

## Tests

Full suite on `6ab61f8` (2026-12-17): 2191 passed, 11 skipped (8 runtime and 1 web view check for macOS only, 2 need numba), 10 expected
failures (the BESTEST results out of range). The changes after it were tested with their own test files.

## Before publishing

1. Done: version 0.9.0 in `pyproject.toml`, `almond_mcp/__init__.py`, `uv.lock`, `RhinoAlmondBridge.csproj`, `yak/manifest.yml` (two places).
2. `integrate/0.9` pushed and its CI green, the macOS job included.
3. `tools/prepare_release.ps1`, then on that exact Yak in Rhino 8: checks 1-5 of [release-0.8.md](release-0.8.md), 6-8 of
   [release-0.8.1.md](release-0.8.1.md), and all 18 steps of [scene-sync.md](scene-sync.md).
4. Model files on the v0.9.0 GitHub release **before** the wheel goes to PyPI: installs download from the release of their version.
5. Order: GitHub release, PyPI, Yak, Food4Rhino. Yak: push `almondbridge-0.9.0-rh8_0-win.yak` and
   `almondbridge-0.9.0-beta.1-rh8_0-mac.yak`; the second is a separate pre-release version, so the Mac beta never
   reaches Mac users who have not asked for pre-releases. Food4Rhino: [food4rhino-listing.md](food4rhino-listing.md).

## GitHub release text (Mac part)

> **Rhino 8 for Mac: beta.** `almondbridge-0.9.0-beta.1-rh8_0-mac.yak` is a pre-release: tick *Include pre-releases*
> in Rhino's Package Manager to install it. It is built and its engine tested on a Mac, but has not been tried in
> Rhino for Mac by hand yet. Please report problems in the issues. Windows: `almondbridge-0.9.0-rh8_0-win.yak`, stable.
6. The skills in `skills/agensi` that name old tools, updated.
