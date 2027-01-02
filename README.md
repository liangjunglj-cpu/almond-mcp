# Almond MCP for Rhino

https://github.com/user-attachments/assets/5daf3403-3199-4536-b17d-eb1e557ec84d

<p align="center"><sub>Almond in 93 seconds, with sound: Claude builds a flat in Rhino, furnishes it from the library, checks the structure, then reads a real hall from its site. Recorded with Almond 0.7 in October 2026.</sub></p>

Almond lets an AI assistant such as Claude work in Rhino 8 with you: it places
furniture and other 3D models at their real sizes, checks whether a structure
will stand up, and studies sunlight and climate on your design.

## See it in action

<p align="center"><img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/almond-live-structure.webp" width="900" alt="Rhino 8 with the Almond panel: a Grasshopper rib roof is changed, checked with Almond's built-in structural solver, and passes at 1.9 mm deflection"></p>
<p align="center"><sub>Live in Rhino 8: change a Grasshopper roof, check it with Almond's built-in solver from the panel, and read the result on the model.</sub></p>

<a href="https://github.com/liangjunglj-cpu/almond-mcp/releases/download/v0.8.0/almond-0.8-reel.mp4"><img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/reel-poster.jpg" width="240" align="right" alt="Almond 0.8 reel, 46 seconds: play"></a>

**[Watch the 0.8 reel](https://github.com/liangjunglj-cpu/almond-mcp/releases/download/v0.8.0/almond-0.8-reel.mp4)** (46 s, with sound): a market hall modelled in Rhino,
furnished from the library, checked for structure and studied for sun, all from one
conversation with Claude.

Everything below was made with Almond in Rhino 8. Structural and climate numbers are
indicative design checks, not certified calculations.

<br clear="right">

### Place real-sized models from the library

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/library-scene.jpg" alt="A balcony inside a steel shed, furnished with library chairs, tables and people at their real sizes">

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/library-cards.jpg" alt="Library models placed by Claude in a market hall: 90 people, 18 street pieces, 4 bikes and 4 trees; a walking person and a deciduous tree from the generated library">

Claude searches the generated model library, checks each model's real dimensions and
clearances, and places it in your Rhino file. Above: furniture and people in a riverside
shed, and a market hall with 90 people, 18 street pieces, 4 bikes and 4 trees placed by
Claude.

### Check a structure, then right-size it

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/structure-resize.jpg" alt="The same timber frame three times: too thin fails at 32.8 mm deflection, right-sized passes at 4.3 mm, with 46 % less glulam than as drawn">

Almond's built-in frame solver checks the members you modelled: the undersized frame fails
(32.8 mm deflection against a 16 mm limit), Claude resizes it, and the right-sized frame
passes at 4.3 mm while using 46 % less glulam than the version as drawn.

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/construction-detail.jpg" alt="Construction details built through the bridge: a steel column shoe, a beam-column joint with bolted plates, and a glulam vault rib">

Models can go down to the joint: the market hall has 10,005 parts, built in Rhino through
Almond's bridge.

### Sun and climate on the same model

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/climate.jpg" alt="Sun study at 14:00, annual radiation on the roofs, and hours of sun on the floors of the market hall">

Sun position, annual radiation on the roofs and hours of sun on the floors, from an EPW
weather file.

### Learn and explore Grasshopper

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/grasshopper-canopy.webp" width="900" alt="An annotated Grasshopper definition: four sliders rebuild a timber canopy roof">

The parametric teaching library opens annotated Grasshopper definitions in Rhino; here four
sliders rebuild a timber canopy.

### Work from a terminal

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/cli.jpg" width="720" alt="A terminal running almond-mcp read and edit commands that place 40 library models">

`almond-mcp read` and `almond-mcp edit` call Almond's tools from a terminal,
for AI apps that work best with short commands.

### In development (not in a release yet)

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/wind-live.webp" width="900" alt="Live wind study: wind speed at pedestrian height around a long steel shed, updating in the Rhino viewport">

**Live wind study.** A GPU wind solver (lattice-Boltzmann) runs beside Rhino and draws wind
speed 1.5 m above the ground in the viewport while it runs. It is checked against the AIJ
wind-tunnel case for a single building.

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/wind-street.jpg" alt="Wind speed at pedestrian height along the street inside the shed">

<img src="https://raw.githubusercontent.com/liangjunglj-cpu/almond-mcp/master/assets/media/laser-stack-guide.jpg" width="560" alt="Stacking guide for a laser-cut topographic model: 19 numbered layers and a 3D view of the stacked model">

**Stacked layers for laser cutting.** Topographic models cut as numbered layers, with a
stacking guide. Laser-cut sheets and the 3D-print preview are already released: see
[Manufacture](#manufacture-laser-cut-and-3d-print).

## What Almond is

Most Rhino MCP servers give the model a single power: *run a script*. That
demos well, but generation is blind — the model has no memory of what is
already in the scene, no real-world dimensions, no constraints, and no way
to check its own work. The result is geometry that looks plausible and
measures wrong.

Almond is a **semantic layer around Rhino**, built so a language model can
design with spatial awareness and produce high-detail, high-fidelity output:

- **A persistent scene ledger** (SQLite) — scenes, rooms, placed instances,
  delta-based revisions. The model *queries* the current state instead of
  guessing it. The scene itself is kept in the `.3dm`; `sync_scene` follows what
  was moved, copied or deleted in Rhino, and `propose_scene_edit` checks a set of
  changes before `commit_scene_edit` makes them as one undo step ([docs/scene-sync.md](docs/scene-sync.md)).
- **Curated asset libraries with spatial contracts** — every furniture and
  drawing asset carries its real catalogue dimensions plus an authored
  contract: anchor point, floor footprint, functional clearances (e.g.
  900 mm in front of a bookcase), collision shape, placement priority.
  Placement respects ergonomics, not just bounding boxes.
- **Structured retrieval** — FTS5 natural-language search and R-tree spatial
  indexes, isolated per library, returning compact asset cards sized for a
  model's context window.
- **Layout validation** — an R-tree broad-phase overlap and room-containment
  check the model can run *before* committing a layout.
- **Audited Karamba capsules** — typed input/output contracts
  (`ALMOND_IN_*`/`ALMOND_OUT_*`) over structural Grasshopper definitions, so
  generated structures get real displacement/utilization feedback.
- **Drawing recipes** — layer hierarchies, plot weights, and linetype
  standards applied as one command, so output reads as an architectural
  drawing rather than raw curves.
- **Script execution and GLB publishing** — the raw `execute_rhino_script`
  power is still there, plus one-call publishing of selected geometry into
  Chestnut with physics metadata.

The design goal: the model composes from **verified parts and validated
layouts** instead of hallucinating geometry.

Two pieces work together:

- **`almond-mcp`** (this Python package, on PyPI) — the MCP server Claude
  talks to. Holds the semantic layer; needs no Rhino SDK.
- **`almondbridge`** (a Rhino 8 plugin, on the Rhino Package Manager) —
  listens on `127.0.0.1:5000` (local only) inside Rhino and executes what
  the server sends. Starts automatically with Rhino.

## What's new

### 0.9.1

- **Fixed: structural references could get a wrong verdict in Rhino.** Their loads were spread evenly over the joints, so
  a diagrid that fails at 113 % passed at 7 %. The loads are now drawn on the members and used by the AI tools and by
  **Run** in the panel. Place references again that were drawn with an older version, and update both Almond in Rhino
  and `almond-mcp`. Any curve can carry such a load: see [docs/structural-tutorial.md](docs/structural-tutorial.md).

### 0.9.0

- **Rhino 8 for Mac, as a beta.** `almondbridge 0.9.0-beta.1` in the Package Manager, with *Include pre-releases* ticked.
- **Manufacture workspace.** Laser-cut sheets and a sliced 3D-print preview, made from your model.

- **Fewer overlapping tools.** Seventeen tools that repeated others or gave fixed advice are no longer listed: listing
  and searching are one tool in each library, and drawing and diagram assets share theirs. The old names can still
  be called with their old arguments; `almond-mcp serve --old-tools` lists them again. The mapping and the reasons
  are in [docs/tool-surface-audit.md](docs/tool-surface-audit.md).
- **Suggestions show their evidence.** `recommend_generated_assets` returns measured dimensions, clearances and
  which words matched where; `publish_to_chestnut` says how it guessed fixed or movable.
- **The Rhino file is the source of truth for furnished scenes.** `sync_scene` follows what you moved, copied or deleted
  in Rhino. See [docs/scene-sync.md](docs/scene-sync.md).
- **Edits you can check first.** `propose_scene_edit` shows new collisions before anything changes;
  `commit_scene_edit` does the whole edit as one undo step, or none of it.
- **Thermal and façade radiation results change.** Ground-reflected light was uneven between wall directions. Thermal
  results now also say how the engine did against the BESTEST benchmark: cooling reads high, most in heavy buildings.
- **Fixed:** the arch reference failed in every AI app; room daylight maps were far too small in millimetre documents.
  Everything: [docs/release-0.9.md](docs/release-0.9.md).

### 0.8.1

Not published on its own: it is part of 0.9.0.

- **Compact mode: far fewer tokens in AI apps that load every tool.** `almond-mcp serve --compact` lists 15
  tools instead of 94 and lets the AI look up the rest: about 4,000 to 5,000 tokens instead of 27,000.
- **Almond on the command line.** AIs that work in a terminal can skip the MCP server and run
  `almond-mcp read` / `almond-mcp edit`. See [docs/compact-mode-and-command-line.md](docs/compact-mode-and-command-line.md).
- **More tools are marked read-only** (50 of 94, was 25), so apps can tell look-ups from changes.
- **Clean blocks for drawings.** `place_clean_block` places 46 library objects as native Rhino
  blocks (closed parts on shared, lineweighted layers) instead of meshes, so Make2D gives clean
  lines. `draw_clean_block` draws a placed block as plan and elevations at a chosen scale.
  See [GeneratedAssetfiles/README.md](GeneratedAssetfiles/README.md#clean-blocks-for-drawings).
- **16 new furniture models** (beds, wardrobes, kitchen units, sofas, tables), modelled by
  Almond's own scripts: the library is now 160 models.
- **Light section drawing style.** `apply_drawing_style("light_section_v1")` sets up layers whose
  lines get thinner and greyer behind the cut, with only the cut in solid black, plus dashed
  linetypes and hatch patterns. A Claude skill in `skills/light-section-drawing` explains how to
  make such a section.
- **Works under Claude Desktop.** Files the server hands to Rhino (environment results, placed
  models, clean-block cages, Grasshopper definitions) now go through the temp folder. Before,
  Claude Desktop's sandbox hid them from Rhino and, for example, `show_environment_result`
  failed with "Could not find a part of the path".
- **New icon**, and a README with a live capture and pictures of what Almond does.

### 0.8.0

> **Structural Validation (native engine) is stable from 0.8.0; Climate, Rooms & Comfort
> (environmental analysis) and the Karamba route are in beta (BETA).** The beta tools, panel workspace and
> viewport legends are labelled (BETA). Treat every result as a design-stage check, not certification or
> code compliance. **Place tutorial model** in either workspace (or the `place_simulation_tutorial` tool) puts
> an annotated example in Rhino that shows what each analysis needs. Status per feature:
> [docs/simulation-stable-readiness.md](docs/simulation-stable-readiness.md).

- **Structural checks.** EN 1993-1-1 shear (6.2.6, 6.2.8), lateral-torsional buckling of
  I-sections (6.3.2), local bow imperfections (5.3.2(6)) and Table B.3 C_m read from each
  member's own moment diagram. Deflection is measured relative to what holds each member (a
  column floor to floor, sway checked as storey drift, h/300) and judged against the member's
  own span, the governing member named; `visualize_structure` and the panel overlay give the
  same verdict as `validate_structure`. Curved members are analysed as chords, and oversize
  models are coarsened or refused instead of running out of memory.
- **Generated asset library: 144 models** (Ginkgo props, Daxi harbour boats, Project Y2K kits),
  each labelled by how it was made. The wheel carries no model files: they download from the
  GitHub release on first use (`almond-mcp fetch-assets --generated` prefetches them).
- **Structural reference library.** Twelve benchmarked building typologies (moment
  frame, braced tower, Pratt truss, portal, warehouse, space grid, arch, L-bracket,
  canopy, diagrid, Vierendeel girder, a frame on six support types) as parametric
  line models: `list_structural_references`, `get_structural_reference`,
  `analyze_structural_reference` (solved with their benchmark loads, no Rhino needed,
  compared with the textbook closed form where one exists) and
  `place_structural_reference` (drawn in Rhino with section, release and support user
  text, ready for `validate_structure`). See
  [StructuralReferences/README.md](StructuralReferences/README.md).
- **Native solver.** Support types per support point (fixed, pinned, rollers, springs
  and the horizontal-only `lateral-x` / `lateral-y`), the release words `bar` and
  `hinged`, and explicit G/Q loads carried in the model. Fixes from a typology stress
  test (false mechanisms, dropped floor bays, tower deflection failures), with the
  typologies checked against closed forms in CI and cross-checked against OpenSees.
  The Rhino bridge reads `almond:support` user text on support points (and splits members
  there; the Supports tab and `set_support_type` write it); it does not export G/Q loads
  yet, so drawn geometry uses `load_kn`, floor loads and placed-model loads.
- **Parametric teaching library (Grasshopper).** Ten openly licensed architectural
  definitions by other authors (facades, a shell roof, towers, terrain, paving),
  annotated to read left to right, with their upstream logic and licences unchanged:
  `list_parametric_definitions`, `get_parametric_definition`,
  `open_parametric_definition`. The shell roof also ships as a harnessed capsule,
  not yet audited. See [ParametricLibrary/README.md](ParametricLibrary/README.md).
- **Environmental analysis.** A native engine on EPW weather files: climate summary
  and sun path, annual daylight (sDA, ASE, UDI, EN 17037), daylight factor, solar
  radiation, ISO 13790 thermal zones and comfort, plus user-defined rooms, layered
  constructions and envelope code packs. In Rhino it is the Almond panel's
  **Environment** workspace (Site, Rooms, Constructions, Study, Results). See
  [docs/environmental-analysis.md](docs/environmental-analysis.md).
- **Scene metadata audit (pilot).** `capture_scene_metadata_snapshot` records chosen
  Rhino objects as a local baseline; `audit_scene_metadata` reports what was deleted,
  moved, resized or had its Almond user text changed since, and
  `show_scene_metadata_issues` marks them temporarily in the viewport. Read-only on
  the model. See [docs/scene-metadata-audit.md](docs/scene-metadata-audit.md).
- **Bridge security.** The bridge accepts only requests that carry the current Rhino
  session's token (`%LOCALAPPDATA%\Almond\bridge.token`), with explicit request types
  and size and read limits. Update `almond-mcp` and `almondbridge` together: an older
  server gets `unauthorized` from a newer bridge.
- **Undo after a failed script.** A script that fails and is rolled back no longer
  leaves Rhino's Undo stuck (issue #35).

### Earlier releases

**0.7.0-rc.2 — structural analysis pre-release.** The Structure workspace now runs
Almond's own 3D frame solver: floor and placed-model loads, EN 1990 combinations,
rigid/simple joints, stability (αcr, sway imperfections, P-Δ), EN 1993-1-1 member
checks, per-curve sections (`almond:section`) and the **Almond Results** panel for
every member, support and combination. Concrete, timber and aluminium are indicative.
Start with the [Structure workspace tutorial](docs/structural-tutorial.md); release
notes and the pre-release checklist are in [docs/release-0.7.md](docs/release-0.7.md).
Install from Rhino's Package Manager with **Include pre-releases** ticked; the
stable release remains 0.6.0.

**0.6.0 — Almond workspace release.** Run **Almond** in Rhino
for a dockable Neo Swiss menu with **Models** and **Structural Validation**.
**AlmondLibrary** opens models directly; **AlmondStructure** (or **AlmondKaramba**)
opens the analysis workspace. Models retain compact tiles, Light/Original detail and
shared-block viewport placement. The structural workspace runs Almond's built-in
native solver (no Karamba needed: floor and placed-model loads, EN 1990
combinations, rigid/simple connections, stability, a live viewport overlay) or,
optionally, Karamba3D; both add selection capture, explicit assumptions,
support/load diagram toggles, mapped utilization and an exportable result record.
See [docs/native-solver.md](docs/native-solver.md#in-the-almond-panel).

The active IKEA catalogue, source links and four supplier-specific MCP tools
are retired. Existing local downloads and historical scene records are retained.
Karamba and the generated model/source libraries remain available.
See the [Rhino quickstart](docs/rhino-archive-quickstart.md) and
[release infrastructure](docs/release-0.6.md). Viewport dragging was confirmed
by the user on rc.6. Stable 0.6.0 passed its Rhino smoke test and is published
on Rhino Package Manager (`almondbridge`) and PyPI (`almond-mcp`).

Run
`almond-mcp library --open` for the local Neo Swiss interface: 47 Meshy models,
7 drawing elements, linked SVG/DXF views, downloads, and source evidence in
one searchable catalogue. An AI reads the same records as
`almond://repository/{asset_id}` resources and searches them with
`search_generated_assets` (models) and `search_drawing_assets` (drawing elements).
See the [Object Archive guide](docs/object-archive-0.6-rc3.md).

All 160 generated
models now carry embedded asset passports. The Python package ships their
catalogue and previews; each model file (GLB + sidecar contract) downloads from
the matching GitHub release the first time it is used. MCP tools recommend assets
with their evidence and check rotated clearance envelopes before placement. See
[the release guide](docs/semantic-assets-0.6.md) for the workflow, packaging,
verification and remaining Rhino integration checks. The
[drafting update](docs/drafting-0.6-rc2.md) adds a ten-model SVG/DXF pilot,
custom GLB drawing generation, source discovery and drawing revision checks.

## Setting up with an AI assistant?

Paste this to your assistant (Claude, Codex, etc.) — it prevents the two
most common failure modes (installing a different "Rhino MCP" product, and
needlessly upgrading Rhino):

> Install **Almond MCP** from https://github.com/liangjunglj-cpu/almond-mcp
> by following that repo's `AGENTS.md` exactly. The Rhino plugin is
> **almondbridge** on the Rhino 8 Package Manager
> (`& "C:\Program Files\Rhino 8\System\Yak.exe" install almondbridge`);
> the server is **almond-mcp** on PyPI, registered as `uvx almond-mcp`.
> Do not install any other "Rhino MCP" implementation, and do not upgrade
> Rhino — every Rhino 8 service release is supported.

## Setup, step by step

Fresh machine to working in about five minutes. You need Rhino 8 on Windows
and a Claude that supports MCP (Claude Desktop or Claude Code). For Rhino 8
for Mac (beta), see [macOS](#macos-rhino-8-for-mac-beta) below.

1. **Install the bridge.** In Rhino 8 run `_PackageManager`, search
   `almondbridge`, install, restart Rhino. You should see
   `RhinoAlmondBridge: TCP listener started on port 5000` in the command
   history — no command needed. (`AlmondMCPStatus` checks it any time.)
2. **Install [uv](https://docs.astral.sh/uv/)** (Python not required —
   uv manages everything):

   ```powershell
   winget install astral-sh.uv
   ```

3. **Register the server with Claude.**
   - *Claude Desktop:* edit `%APPDATA%\Claude\claude_desktop_config.json`:

     ```json
     {
       "mcpServers": {
         "Almond": {
           "command": "uvx",
           "args": ["almond-mcp"]
         }
       }
     }
     ```

   - *Claude Code:* `claude mcp add Almond -- uvx almond-mcp`
4. **Restart Claude.** The Almond tools (`execute_rhino_script`,
   `search_generated_assets`, `create_design_scene`, …) appear in the tool
   list. First run creates `%LOCALAPPDATA%\Almond` with the library
   manifests and the scene database.
5. **Check the plumbing** (Rhino open):

   ```powershell
   uvx almond-mcp doctor
   ```

6. **Populate the asset libraries** (optional — everything except model
   *placement* works without it). The manifests ship with the package, but
   the model files are 3D Warehouse content that cannot legally be
   redistributed (see `THIRD-PARTY-NOTICES.md`), so each user downloads
   them from the original source pages:

   ```powershell
   uvx almond-mcp fetch-assets --open   # opens each missing model's source page
   uvx almond-mcp fetch-assets          # re-run to verify sha256 checksums
   ```

   Save each download into the library's `models/` folder under the exact
   file name shown; the command verifies every checksum.

   The generated (CC BY 4.0) library needs none of this: the first placement
   of a generated model downloads it from the GitHub release and checks its
   sha256. To fetch all of them now, e.g. before working offline, run
   `uvx almond-mcp fetch-assets --generated`.
7. **Optional extras:** Karamba3D 3.1 enables `validate_structure` (found at
   runtime — never bundled); point `RHINO_MCP_LIBRARY_DIR` at your own
   Grasshopper definition library to let the AI read it with `get_grasshopper_example`.

### macOS (Rhino 8 for Mac, beta)

**The Mac version is a beta.** almondbridge for Mac is published as a
pre-release (`0.9.1-beta.1`): its build, engine and command line are tested
on a Mac by CI, but nobody has yet worked through it in Rhino for Mac by hand
([docs/macos-test-checklist.md](docs/macos-test-checklist.md)). Please report
what you find in [GitHub issues](https://github.com/liangjunglj-cpu/almond-mcp/issues).
It becomes a normal release once that checklist passes. On macOS the
Karamba3D path is Windows only (the native solver works), and dragging a
thumbnail into a viewport becomes a click to pick the insertion point.

1. **Install the bridge.** In Rhino 8 for Mac run `_PackageManager`, tick
   **Include pre-releases**, search `almondbridge`, install the beta, and
   restart Rhino.
2. **Install uv:** `brew install uv` (or the standalone installer from
   [docs.astral.sh/uv](https://docs.astral.sh/uv/)).
3. **Register the server.** For Claude Desktop, add the same `"Almond"` entry
   as above to `~/Library/Application Support/Claude/claude_desktop_config.json`.
   If Claude reports `spawn uvx ENOENT`, use the full path from `which uvx`
   as `"command"`. For Claude Code, run `claude mcp add Almond -- uvx almond-mcp`.
4. **Quit Claude completely (⌘Q) and reopen it.** The data folder is
   `~/Library/Application Support/Almond` (for example the session token
   `bridge.token`, the scene database and the library manifests).
5. **Check:** `uvx almond-mcp doctor` with Rhino open. It also lists where it
   found Rhino 8 and almondbridge, and the full `uvx` path to use if Claude
   Desktop would not find a bare `uvx`. If it says port 5000 answered with
   HTTP (or names ControlCenter), turn off *AirPlay Receiver* in *System
   Settings → General → AirDrop & Handoff*: it uses port 5000 on macOS 12 and
   later. Then restart Rhino.

You never need the large `almond_mcp-<version>.tar.gz` on the GitHub release page:
the steps above install from the Rhino Package Manager and PyPI. It is the source
archive, and its size (well over 100 MB) is expected; the release notes say why.

## CLI

```text
almond-mcp               start the MCP server (also: almond-mcp serve)
almond-mcp serve --compact   the same with a short tool list, for AI apps that load every tool
almond-mcp serve --old-tools   also list the tool names 0.9 merged away (docs/tool-surface-audit.md)
almond-mcp tools         find one of Almond's tools and run it from a terminal, with almond-mcp describe,
                         read and edit (docs/compact-mode-and-command-line.md)
almond-mcp fetch-assets  download generated models; report missing/invalid model files and their sources
                         (--generated: only the generated models, to prefetch for offline use)
almond-mcp doctor        check directories, manifests, state DB, bridge port
almond-mcp paths         print every resolved directory
```

Directory resolution order: `RHINO_MCP_*` environment variable → repository
checkout (development) → `%LOCALAPPDATA%\Almond` (installed). Overridable
locations:

| Environment variable | Default folder |
| --- | --- |
| `RHINO_MCP_LIBRARY_DIR` | `Grasshopperfiles` (your GH/Karamba definitions) |
| `RHINO_MCP_DRAWING_ASSET_DIR` | `DrawingAssetfiles` |
| `RHINO_MCP_DIAGRAM_ASSET_DIR` | `DiagramAssetfiles` |
| `RHINO_MCP_DRAWING_RECIPE_DIR` | `DrawingRecipes` |
| `RHINO_MCP_GENERATED_ASSET_DIR` | `GeneratedAssetfiles` |
| `RHINO_MCP_CAPSULE_DIR` | `capsules` |
| `RHINO_MCP_STRUCTURAL_REFERENCE_DIR` | `StructuralReferences` |
| `RHINO_MCP_PARAMETRIC_DIR` | `ParametricLibrary` |
| `RHINO_MCP_STATE_DB` | `%LOCALAPPDATA%\Almond\almond_state.sqlite3` |

## Rhino to Chestnut

After `execute_rhino_script` returns the GUIDs it created, publish only those
objects with:

```text
publish_to_chestnut(
  guids=[...],
  asset_name="Timber Pavilion"
)
```

By default it guesses from the name whether the object is fixed or movable, and
the reply says what it chose and why. To decide yourself, give the `behavior`
(`architecture`, `object` or `animated`) and, when needed, the physics:

```text
publish_to_chestnut(
  guids=[...],
  asset_name="Timber Chair",
  asset_id="timber-chair-01",
  behavior="object",
  collider="convex",
  mass=6
)
```

The tool:

1. asks Rhino 8 to export the supplied GUIDs as GLB;
2. explicitly maps Rhino Z-up to glTF Y-up;
3. uploads the GLB and its source/physics metadata to Chestnut;
4. creates or updates the stable `asset_id`; and
5. removes the temporary GLB after publishing.

Reusing an `asset_id` updates the geometry while Chestnut placements continue
to reference the same asset URL.

Chestnut defaults to the deployed service at
`https://chestnut-mnvo.onrender.com`. Override it before starting the MCP
server when local development is required:

```powershell
$env:CHESTNUT_URL = "http://127.0.0.1:3000"
almond-mcp
```


## Architectural drawing asset library

Representation-only entourage and graphic proxies live in the independent
drawing asset library, with 2D diagram symbols beside it. One search covers both
(`library="drawing"` or `"diagram"` for one of them):

```text
search_drawing_assets(query="landscape tree")
get_drawing_asset(asset_id="context-tree-chinese-elm-a708cff4")
place_drawing_asset(
  asset_id="context-tree-chinese-elm-a708cff4",
  x=12000,
  y=8000
)
```

Audited drawing recipes are stored separately in `DrawingRecipes`. Applying one
creates its Rhino layers with plot weights, linetypes and hatch patterns:

| Recipe | For | Look |
| --- | --- | --- |
| `technical_axon_v1` | Axonometrics | Heavier outlines, hidden and overhead lines |
| `light_section_v1` | Sections, section perspectives | Light pens by distance, solid black only in the cut |

Both use the `ALMOND-DRAW` layers, so applying one restyles what the other drew.
The Claude skill in [skills/light-section-drawing](skills/light-section-drawing/SKILL.md)
explains how to make a whole section drawing in the light style.

```text
get_drawing_recipe()                                 # lists the recipes
get_drawing_recipe(recipe_id="light_section_v1")
apply_drawing_style(recipe_id="light_section_v1")
```

## Parametric teaching library (Grasshopper)

`ParametricLibrary/` holds ten openly licensed architectural Grasshopper
definitions (facades, a shell roof, towers, terrain, paving) by other authors,
annotated so a student can read the canvas left to right: README, named
inputs, numbered explained steps, result. The upstream logic is unchanged and
each file keeps its licence. Use `list_parametric_definitions`,
`get_parametric_definition` and `open_parametric_definition` (opens it in
Grasshopper). Definitions with a lesson `harness` block also ship as runnable
capsules (`ALMOND_IN_*`/`ALMOND_OUT_*` sockets, `run_gh_definition`); the first
is the shell roof, `parametric_shell_roof_ribs_v1`, not yet audited.
See [ParametricLibrary/README.md](ParametricLibrary/README.md).

## Generated asset library (open, redistributable)

The optional drawing library describes community models that each user
must download themselves. `GeneratedAssetfiles/` is different: 47 (and
growing) architectural models generated with Meshy from Almond's own
prompts, owned by the project and released under **CC BY 4.0**, so they ship
with the repository, the Rhino plugin and the GitHub release (the PyPI package
downloads each model from that release on first use). Categories:

| Group | Assets |
| --- | --- |
| Entourage | standing / walking / sitting person, deciduous and conifer tree, sedan car, bicycle |
| Site furniture | park bench, street lamp, bollard, bike hoop, litter bin |
| Building components | round and square column, glass balustrade (doors, windows and stairs are deliberately excluded: they need exact dimensions, so model them directly) |
| Fixtures and appliances | toilet, pedestal basin, bathtub, shower enclosure, range cooker, fridge-freezer |
| Generic furniture | three-seat sofa, dining table and chair, double bed, desk, office chair |
| Design-idiom furniture | bent-birch stool, table, trolley, webbed and cantilevered armchairs; moulded-plywood, shell and leather lounge chairs with ottoman; freeform coffee table, slatted bench, mesh task chair; loose-cover sofa, cube and track shelving, wire side table |
| Lighting | spherical pendant, arc floor lamp, balanced-arm task lamp |

Every GLB is normalised by `tools/build_generated_assets.py`: scaled to its
catalogue height, bottom-centre on the origin, measured (never nominal)
bounds in the manifest, one `ALMOND::<material_id>` material so
`import_asset_contract`'s restore step gives it the canonical Almond
material, and a `.almond.json` contract beside it.

```text
search_generated_assets(query="bench", max_height_mm=1000)
get_generated_asset_passport(asset_id="gen-park-bench-1")
place_generated_asset(asset_id="gen-park-bench-1", x_mm=2400, y_mm=800, rotation_degrees=90,
                      scene_id=...)  # registers it too; then validate_scene_layout
```

To extend the library, add an entry to `GeneratedAssetfiles/catalogue.json`
(prompt, nominal size, material, clearances), generate it with Meshy
(the recipe is recorded in the catalogue: nano-banana concept image →
meshy-t2 smart-topology mesh, untextured), save the GLB as
`GeneratedAssetfiles/raw/<asset_id>.glb`, record the task ids in
`provenance.json`, and run the build script. Provenance and licensing are
documented in `docs/licensing-audit.md`.

## Structural validation with reports

`validate_structure(guids, structure_type, load_kn, material)` checks
generated geometry through three pathways in strict order of confidence —
real **Karamba 3.1 FEA** (api, high), audited capsule templates (medium),
or span-rule heuristics (rule_based, low) — and always labels which one
ran. Pass criteria: deflection ≤ span/250 and utilization below yield.
Every run is recorded in the local state database;
`export_structural_report()` renders the history to a Markdown report
(inputs, loads and design settings, pathway, span/deflection/utilization/
reactions, warnings, PASS/FAIL/INDICATIVE). Details: `docs/structural-validation.md`.

Start from a verified model: `list_structural_references`,
`analyze_structural_reference` and `place_structural_reference` expose twelve
benchmarked typologies as parametric line models, analysed with their benchmark
loads (closed forms and OpenSees agree) or drawn in Rhino ready for
`validate_structure`. See `StructuralReferences/README.md`.

On top of the solver, a **construction knowledge layer**
(`get_construction_guidance`, `Constructionfiles/manifest.json`) grounds
generated structures in real building assemblies: 23 curated systems (wood
joist floors to precast tees, platform framing to steel rigid frames) with
span ranges, depth rules of thumb, member spacings, and element roles
distilled from Ching's *Building Construction Illustrated* (4th ed.). Call
it before generating to pick a system and size members like a builder
would; `validate_structure` then appends a `construction_check` that flags
spans no real system covers — so geometry that merely solves numerically
but could not be constructed as drawn is caught too. Details:
`docs/construction-guidance.md`.

## Environmental analysis: climate, daylight, radiation, thermal comfort (BETA)

Point any analysis at an EPW weather file (`.epw`), the standard typical-year format for building simulation.
The engine is native: there is no Radiance or EnergyPlus to install, and it is a clean-room
implementation of the published methods, not a copy of any plugin.

* `climate_summary` / `sun_path`: monthly climate, degree days, wind rose, outdoor comfort,
  bioclimatic strategy hours, psychrometric bins, sun paths.
* `analyze_daylight`: annual sDA / ASE (IES LM-83, with dynamic shades), DA, cDA, UDI,
  EN 17037, daylight factor, point-in-time illuminance, simplified glare (DGPs).
* `analyze_solar_radiation`: kWh/m² and direct-sun hours on roofs, facades and sites.
* `analyze_thermal`: ISO 13790 hourly zones with ray-traced solar gains, giving heating/cooling
  kWh/m², adaptive comfort (ASHRAE 55, EN 16798-1), CIBSE TM52 and PMV.
* `thermal_comfort`: PMV/PPD, adaptive limits and psychrometrics for one condition.
* `wind_rose` / `analyze_wind`: wind around buildings for one direction, simulated on the graphics card and
  drawn live in the viewport (`docs/wind-analysis.md`). In Rhino, **AlmondWind** opens it as a panel page.
  For the AI tools, start the server with the wind packages: `uvx --from "almond-mcp[wind]" almond-mcp`.

Each tool takes Rhino geometry (classified by layer names, and every result lists the material
assignment so you can check it) or a parametric `shoebox` room for studies without Rhino. Results are
saved with PNG plans and can be drawn in Rhino as coloured meshes (`show_environment_result`).
Install the `fast` extra for compiled ray casting: `uvx --from "almond-mcp[fast]" almond-mcp`.
Methods, validation and limits: `docs/environmental-analysis.md`.

## Manufacture: laser cut and 3D print

Type **AlmondManufacture** in Rhino to open the Manufacture workspace of the Almond panel (settings,
a run button and the result for both tools), or ask the assistant. Both tools leave the
model untouched, take the model scale as a setting, add their result beside the model on their own
layers, report every decision, and flag what cannot be made with what to change.
Overview: `docs/manufacture.md`.

### Laser-cut preparation

**AlmondLaserCut**, or `prepare_laser_cut`: no layer setup and no cleaned-up model needed.

* Settings are the stock: material type (plywood, MDF, acrylic, card, foam board and more),
  sheet thickness, sheet size, spacing and kerf. The type decides how curved walls are handled
  and flags a sheet too thick to cut.
* Walls and slabs become flat parts in the real sheet thickness, also when the whole building is
  one polysurface; thick ones are laminated from several layers.
* Butt joints are trimmed or extended to the sheet thickness so the parts fit, and the board that
  runs through is engraved with where the others land.
* Evenly thick curved walls are unrolled flat with living-hinge cuts sized to each bend.
* Parts are labelled, nested on sheets per material, written as DXF and SVG in millimetres and
  added to Rhino on `ALMOND-LASER::*` layers with a 3D copy of the cut boards.

Rules and limits: `docs/laser-cut.md`.

### 3D-print preparation

**AlmondPrint3D**, or `prepare_3d_print`: a slicer preview inside Rhino for any solid, surface,
SubD or mesh.

* Settings as in a desktop slicer: printer (Bambu Lab A1 mini to H2D, or a generic bed), filament
  (PLA, PETG, ABS, TPU), layer height, walls, top and bottom layers, infill density and pattern
  (17 patterns, from concentric and grid to gyroid, honeycomb, Hilbert curve and lightning),
  supports (normal, from the bed only, or tree) and threshold angle, brim, scale.
* The preview is added on `ALMOND-PRINT::*` layers: the printed body with its layer lines, the
  supports, the tool paths coloured by line type, the bed and the build volume.
* Print time and filament (grams, metres, optional cost) are estimated per line type from the
  stock speeds, accelerations and flow limit.
* An STL and a 3MF in millimetres are written to open in the printer's own slicer.
* In the Almond panel, a tool-path viewer plays the print forward in time, layer by layer, with a
  layer-range slider and colours by line type, speed or layer time.

Almond's slicer is its own: it is for seeing and estimating before the model goes to the
printer's software. It can also write G-code for Marlin and Klipper printers, off by default,
experimental and uncalibrated; Bambu Lab printers print the 3MF from Bambu Studio. Rules and limits: `docs/3d-print.md`; background:
`docs/research-2026-12-fdm-slicers.md`.

## Materials and cross-application exchange

Almond carries a curated PBR material library (`list_materials`) and stamps
geometry with machine-readable material metadata (`assign_material`): a
physically-based Rhino material plus `almond:*` user text (material_id,
`ue_material_slot`, base colour, metallic, roughness, opacity — and, for
structural members, `structural_role` / `construction_system` /
`structural_material`, declaring in construction terms what each object
is). GLB export
then carries real PBR channels, and Datasmith imports the user text as
Unreal asset metadata — so imports remap to your master materials by slot
name instead of being guessed from display colours.

The same metadata makes assets portable between applications:

```text
export_asset_contract(guids=[...], asset_id="canopy-01")   # GLB + .almond.json
import_asset_contract(contract_path="...", x_mm=0, y_mm=0) # into any Rhino doc
get_blender_helper_script(action="export", asset_id="bench-01")
```

An *asset contract* travels beside the GLB carrying what the file format
drops — real dimensions, anchor, clearances, and each object's Almond
`material_id`. On import Almond collapses the duplicate materials glTF
creates, restores canonical colours (glTF round trips shift them), re-attaches
the metadata, places the asset by its anchor, and verifies the measured size
against the contract. `get_blender_helper_script` returns Python to run in
Blender (through blender-mcp) so Blender joins the workflow without a
dedicated bridge. Background and measurements:
`docs/cross-app-blender.md`.

## Karamba capsules

Audited capsule manifests (`capsules/*.capsule.json`) declare typed
input/output contracts for structural Grasshopper definitions using reserved
`ALMOND_IN_*` / `ALMOND_OUT_*` nicknames — beams, trusses, frames, shells,
gridshells, membranes, canopies, and high-rises. See `capsules/AUTHORING.md`
to bind your own definitions. Karamba3D itself is user-installed; the bridge
finds it at runtime via reflection.

## Structured retrieval and scene state

Almond builds a local SQLite database from the asset manifests at startup.
The database provides:

- library-isolated dimensional and category filters;
- FTS5 natural-language retrieval;
- R-tree asset and scene-instance spatial indexes;
- stable scene, room, asset, and instance handles; and
- delta-based scene revisions.

Searches return compact asset cards. Footprints, clearances, loads, licence and
provenance come from `get_generated_asset_passport` (`include_sources=true` adds how
the model was made). Geometry and Grasshopper files remain local.

Useful tools:

```text
get_retrieval_status()
create_design_scene(name="Apartment test")
upsert_design_room(
  scene_id="scene_...",
  name="Living room",
  bounds_mm=[0, 0, 0, 6000, 4500, 2800]
)
register_scene_instance(
  scene_id="scene_...",
  room_id="room_...",
  asset_id="gen-sofa-3-seat-1",
  x_mm=3000,
  y_mm=3900
)
validate_scene_layout(scene_id="scene_...")   # as drawn, when Rhino has the document open
sync_scene(scene_id="scene_...")              # after edits in Rhino
propose_scene_edit(scene_id="scene_...", edits=[   # nothing changes yet
  {"action": "move", "instance_id": "instance_...", "dx_mm": 300}])
commit_scene_edit(proposal_id="edit_...")      # all of it, one undo step
```

The current spatial validator is an R-tree world-AABB broad phase plus room
containment. Oriented-footprint, functional-clearance, and automatic
resolution passes can build on the same persistent scene ledger.

## Development

```powershell
git clone <repo> almond-mcp
cd almond-mcp
uv run pytest          # 23 tests, no Rhino required
uv run almond-mcp doctor
```

On OneDrive-synced folders set `UV_LINK_MODE=copy` (OneDrive rejects uv's
hardlinks). Licensing: `LICENSE` (MIT), `THIRD-PARTY-NOTICES.md`, and
`docs/licensing-audit.md` for what may and may not be distributed.
# Drawing pilot — 0.6.0rc2

Almond now exports traceable mesh silhouettes as scaled SVG, full-size DXF and
A3 SVG sheets. Ten generated models have bundled plan/front/right views;
other library models and custom static GLBs can be processed on demand.
Generation evidence and geometry hashes travel with the drawings, and an audit
detects changed outputs or stale source geometry. Six architectural reference
directories are searchable without DETAIL access.

See [drafting workflow and limits](docs/drafting-0.6-rc2.md) and open
[the pilot gallery](Draftingfiles/index.html). These are mesh outlines for
layout/entourage; section assemblies and hidden-line drafting remain future work.

### Compact Rhino library placement (0.6.0rc13)

The docked archive now uses small, two-column thumbnails. Drag a model into a
viewport, or choose Place and pick an insertion point. Light detail targets
20,000 triangles on heavier models; Original retains the source mesh.
Repeated objects share Rhino blocks and materials. Source records and
transformation/reduction metadata stay attached to each placed object.
The prepared candidate requires an interactive Rhino placement check before
publication; see docs/rhino-archive-quickstart.md.
