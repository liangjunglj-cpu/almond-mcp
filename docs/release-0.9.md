# Almond 0.9.0 (in preparation)

**almondbridge 0.9.0** (Yak, Rhino 8 / Windows) and **almond-mcp 0.9.0** (PyPI wheel). Built from `539c1d8` and checked in
Rhino on 2026-12-24; not published yet when this was written.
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

## Build and Rhino smoke test, first round (2026-12-18): NOT ready

`tools/prepare_release.ps1` on `7f5a3ed`, exit 0: 2211 passed, 11 skipped, 10 xfailed; clean wheel install fetched all
160 models from the staged release files; both Yaks verified (Windows 898 routes; Mac net7.0, 898 routes).
`almondbridge-0.9.0-rh8_0-win.yak` sha256 `8bb8e51f08675b0a4e9f5fa7ff962bc199f771f32293c32f716e344449502087`
(rhp `06183627…`), Mac beta `7550f7bf818882d13196d2c2377653b415fdbc2e815faa7b9e9d7c111c9d1fbe`. Installed with
`Yak.exe install` in Rhino 8.34.26223.11001 (SR34), Windows 10.0.26200; engine = the release wheel through
`ALMOND_SOLVER_COMMAND`; tools driven with `almond-mcp read/edit` from the same wheel.

Passed: `doctor` (protocol 2, token accepted); check 5 (model downloaded on a fresh data folder and placed at
catalogue size); checks 6-7 (`draw_clean_block` AAA at 1:20, Make2D of the block gives lines; `light_section_v1`
makes 40 ALMOND-DRAW layers, ALMOND linetypes and hatches). [scene-sync.md](scene-sync.md): 1 (clean block: one Undo
takes back block, tags, definitions and its DocumentText entry), 2, 3, 4, 5, 6, 7, 10, 11, 13, 14, 16, 17, and 18 for
metres (13 and the Undo of 14).

**Failed (blockers):**

- **9: a sync of scene A with another document open was not refused.** The pasted object kept its Rhino GUID and
  scene A's tags, so `scene_document.holds()` took the second document for A's: the sync marked every item of A as
  removed and wrote A's scene entries into the second document. Fix: when the open document holds scene records of
  other scenes but not this one, it is not this scene's document, whatever tags or GUIDs its objects carry.
- **8: a chair pasted into a document with its own scene was not `added` with `pasted_from`.** `plan_sync` counts it as
  "belongs to another scene" because Rhino keeps the GUID on paste and that GUID is in scene A's ledger
  (`other_guids`). Same root cause as 9: GUIDs are only unique within one document.

**Failed (smaller), to decide:**

- 1: `place_generated_asset` is two Undo steps (first Undo removes only the tags, the second the mesh); the checklist
  expects one. `place_clean_block` is one.
- 15: a layer lock does not stop `commit_scene_edit`: Rhino moved the item on a locked layer. An object lock is
  refused up front ("locked in Rhino"). After that refusal the document's Undo printed "Nothing to undo" and did not
  take back later script changes (not reproduced yet in a clean document).
- `place_generated_asset` reports `unknown_material_ids: ["foliage-pine"]` for gen-potted-plant-terracotta-1.

Not run: 12 (needs the 0.8 bridge); Redo of 14 in metres, 18 in feet; checks 1-4 (panel: Models, Structure,
Supports, Environment) and 8 (icon in the Package Manager): someone else was using the computer.

**Fixed after this round** (8 and 9; repeated in Rhino in the second round below): only the scene record
in the document, or the same file, now makes a document the scene's. Pasted objects do not, whatever tags or ids they
carry. The same mistake was possible in a document without any scene, where `sync_scene()` now starts a new scene
(`added`, `pasted_from`). A pasted object gets a ledger id of its own, so it cannot take over the row it was copied
from. The stand-in for Rhino in the tests gave pasted objects a new id, which hid all this; it keeps the id now.
Only the Python package changed, and the script it sends. With an almondbridge older than 0.9 the record cannot be
read, so there the mistake remains possible ([scene-sync.md](scene-sync.md)).

## Build and Rhino smoke test, second round (2026-12-22): passed

Built from `08beb4a` with the steps of `tools/prepare_release.ps1`, run in parts: the test suite in six groups with the
locked build environment (2236 tests: 2215 passed, 11 skipped, 10 xfailed), then build, clean install, Yaks and checksums.
The clean install first stopped on a certificate error (`UnknownIssuer`); it was resumed from there with
`UV_SYSTEM_CERTS=1`, same commit and same artifacts, and fetched all 160 models from the staged release files. Both Yaks
verified (898 routes). **These files were not published:** the third build below replaces them.

| File | SHA-256 |
|---|---|
| `almondbridge-0.9.0-rh8_0-win.yak` | `a08d7bb8bac76c039ed6fff92929c1afda1142b93bf0e6c5b7d52fecad3196fb` |
| `almondbridge-0.9.0-beta.1-rh8_0-mac.yak` | `b299609bac3f73c281a21d3078f097fcb78eb6beaa1c76c0761ab2fce4bad3b0` |
| `almond_mcp-0.9.0-py3-none-any.whl` | `138cd6c08aea626afd17792cb4c15a032018aedf7feff235a22e0cd0bac48fdf` |
| `almond_mcp-0.9.0.tar.gz` | `0aa4957b9c95f2a27768404a5b9c1e9080ca456f83d694583f46749e036f4acd` |
| `almondbridge-0.9.0-food4rhino.zip` | `2ce66fe188c55ed5e102fc1171c0a900c3bf497979917f7afbbf69f8722b8970` |

Tested on that Windows Yak in Rhino 8.34.26223.11001, Windows 10.0.26300, with the release wheel as engine. Passed:

- `doctor`: all checks, protocol 2.
- Scene sync **8 and 9**, 16 of 16 assertions with a chair copied through the clipboard (Rhino kept its id and tags): the
  sync of A is refused with B open and with an empty document open, nothing is written to either document or to A's
  record; in B the chair is `added` with `pasted_from`; `sync_scene()` in the empty document starts a new scene; A is
  complete when opened again.
- Scene sync **18 in feet**, 13 and 14 with Undo **and Redo** (9 of 9 assertions). Undo also works after an edit refused
  because of a locked object, so the "Nothing to undo" of the first round did not come back.
- Check 1, Models: 167 objects (160 models, 7 drawing elements), search, preview rotation, Place, drag. Meshy (office
  chair), Tripo (vending machine) and Scripted (vending machine row) at catalogue size; the light version of the Tripo
  model is 3 mm narrower.
- Check 2, Structure: native engine v0.9.0 ready; tutorial frame 0.46 mm, 3 %, overlay and Results tab; no (BETA) on
  the native engine, (BETA) on Karamba. The overlay goes when a new document opens.
- Check 3, Supports: pinned, roller and fixed drawn with their own symbols, numbered as in the table, written to the
  points as `almond:support`.
- Check 4, Environment, (BETA) shown: tutorial rooms with a Helsinki weather file; thermal study with cooling, plan
  headed "Hours above 28 °C"; mean daylight factor 13.2 %, weighted by area. The weather file is kept in a new document.
- Check 8: icon and version 0.9.0 in the Package Manager.

Not repeated from the first round, because their code did not change: check 5, checks 6-7, and
scene sync 1-7, 10, 11, 16, 17. Not run in either round: scene sync 12 (needs the 0.8 bridge); Redo in metres.

Small things to fix after 0.9.0, besides the "smaller" ones above:

- The message of **Place tutorial model** also appears on the other workspace ("placed on Almond Tutorial::Structure" on
  the Environment page).
- `place_clean_block` reuses the block definition already in the document. After the units of a document with furniture
  are changed *without* scaling, new pieces come out at the wrong size, like the old ones. `sync_scene` flags them
  (`differs_from_library`), but the placement itself does not warn.

## Third build (2026-12-24): corrected texts

The code is the same as in the second build. The texts that ship with the packages were out of date and cannot be changed
once a version is published:

- The Yak description said 50 models (since 0.6.0) and did not mention the climate and manufacture workspaces.
- The quickstart in the Yak told people to install `almondbridge 0.8.1` and `almond-mcp==0.8.1`, which were never published.
- The README, which is the PyPI page, called 0.9 the next release and gave 144 models in one place.

`tests/test_release_texts.py` now compares the model counts and versions in these texts with the catalogue and the
package version.

Built from `539c1d8`, with `UV_SYSTEM_CERTS=1`. Tag **`539c1d8`** as `v0.9.0`: later commits on the branch change this
file only. Model files: the same 320 as in the second build.

| File | SHA-256 |
|---|---|
| `almondbridge-0.9.0-rh8_0-win.yak` | `6d5876b678f1e39b355f95c68d11aa82984a7f8b0cdfb2df0e9da59b0c377635` |
| `almondbridge-0.9.0-beta.1-rh8_0-mac.yak` | `25114d4fecfc626d656076bad71ebd1e74da86742ea177691caab171f6722a40` |
| `almond_mcp-0.9.0-py3-none-any.whl` | `194c9bcc62028a2d2ddcf09052907bc533b59d7bb83a2109babf46eab9360514` |
| `almond_mcp-0.9.0.tar.gz` | `26bb67f8cf3ec9cc6efff635988211aaa80068942d91c2d62300488e36b1062f` |
| `almondbridge-0.9.0-food4rhino.zip` | `5c0799db034327d20a2e2b4b4aff362839392d712c3418f35d7e1db7a69096e7` |

- **Tests:** 2245, of which 2223 passed, 11 skipped, 10 xfailed and **1 failed**:
  `test_changed_settings_restart_it_and_it_closes_when_idle`. It passed when repeated: four times alone, once with its
  whole file (32 of 32). It gives the background process 1.2 s of idle time (30 minutes in real use), so on a loaded
  machine the process can close before the command reaches it. Give the test more time after 0.9.0.
- Clean wheel install with all 160 models from the staged files, and both Yaks (898 routes): verified.
- **Rhino** 8.34, on this Windows Yak with this wheel: `doctor`; scene sync 8 and 9 (16 of 16 assertions); 18 in feet, 13,
  14 with Undo and Redo, 15 for a locked object (9 of 9); the installed description names 160 models and
  `almond-mcp==0.9.0`. The panel checks 1-4 and 8 were done on the second build and not repeated.

## Before publishing

1. Done: version 0.9.0 in `pyproject.toml`, `almond_mcp/__init__.py`, `uv.lock`, `RhinoAlmondBridge.csproj`, `yak/manifest.yml` (two places).
2. `integrate/0.9` pushed and its CI green, the macOS job included. (Green on `0844450`; also needed on the commit with the third build.)
3. Done on `539c1d8` (third build above): `tools/prepare_release.ps1`, then on that exact Yak in Rhino 8: checks 1-5 of [release-0.8.md](release-0.8.md), 6-8 of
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
