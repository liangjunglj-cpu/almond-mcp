# Tool surface audit (0.9)

The 0.9 development branch listed 96 tools. Many were near copies, which makes the right one hard for an AI model to
choose. This audit read every implementation and sorted the tools by what they give a model:

- **fact**: measured dimensions, provenance, licence, loads, library content, saved state;
- **computation**: structure, daylight, thermal, geometry checks;
- **action**: changes Rhino, saved data or files, or publishes;
- **judgement**: advice that stands in for a weak model. Merge it, drop it from the list, or return its evidence;
- **housekeeping**: diagnostics.

The aim is a list a model can choose from correctly, not a low number. Two tools stay two when their arguments
really differ.

| | Tools listed | Tokens up front |
| --- | --- | --- |
| Before, normal | 96 | 31,200 |
| After, normal | 82 | 30,000 |
| Before, compact mode | 15 | 3,800 |
| After, compact mode | 15 | 3,900 |

Tokens are characters / 4 of names, descriptions and argument schemas (FastMCP 3.0.2). The saving is small because
the merged tools were the short ones; the aim is fewer wrong choices, which has not been measured with a model. Ten
tools (`validate_structure`, `analyze_thermal`, `prepare_laser_cut` and others) hold 44 % of the tokens; shortening
them is a separate job.

## Old names

Every merged name can still be called, with its old arguments and the same answer, from any MCP client, through
compact mode's run tools and with `almond-mcp read` / `edit`. It is only missing from `tools/list`, from the menus
and from `find_tools` searches. Known differences: the model cards of `list_generated_assets` have a new key
`drawing_ready`, `place_diagram_asset` refuses a scale above 100, and the text of `get_logic_by_id`'s "not found"
error names the new tool.

Most AI apps let the model call only tools they were shown. There an old prompt or skill that names an old tool
relies on the model taking the new one. `almond-mcp serve --old-tools`, or `ALMOND_OLD_TOOLS=1` in the server's
environment, lists the old names again.

| Old name | Call now |
| --- | --- |
| `list_generated_assets` | `search_generated_assets(category, limit, offset)` with no query (its default limit is 10, not 20) |
| `get_generated_asset` | `get_generated_asset_passport(asset_id)`; file names and checksums are in the resource `almond://repository/{asset_id}` |
| `get_generation_sources` | `get_generated_asset_passport(asset_id, include_sources=true)`, key `sources` |
| `search_asset_repository` | `search_generated_assets(query)` for models (`drawing_ready` in each card) or `search_drawing_assets(query)` |
| `list_drawing_assets` | `search_drawing_assets(category, limit, offset)` with no query |
| `list_diagram_assets` | `search_drawing_assets(category, limit, offset, library="diagram")` with no query |
| `search_diagram_assets` | `search_drawing_assets(..., library="diagram")` |
| `get_diagram_asset` | `get_drawing_asset(asset_id)` |
| `place_diagram_asset` | `place_drawing_asset(asset_id, x, y, z, rotation_degrees, scale)` |
| `list_drawing_recipes` | `get_drawing_recipe()` |
| `list_library` | `get_grasshopper_example()` |
| `get_logic_by_id` | `get_grasshopper_example(logic_id)` |
| `publish_objects_to_chestnut` | `publish_to_chestnut(guids, asset_name, behavior, asset_id, collider, preserve_scale, mass)`; `body_type` static is behavior `architecture`, dynamic `object`, kinematic `animated` |
| `create_generation_plan` | none: the model plans its own steps |
| `get_generation_plan` | none |
| `update_generation_step` | none |
| `import_drawing_hatch_patterns` | `apply_drawing_style(recipe_id)` for a recipe's own hatches; Almond's library has no `.pat` asset, so it only serves a library of your own |

Added after the audit: `propose_scene_edit` and `commit_scene_edit`, about 1,000 tokens together. The list now has 83 tools.

Added with the wind study: `wind_rose`, `analyze_wind`, `stop_wind` and `clear_wind_view`. Each does something no other
tool does. The list now has 87 tools.

Tools that kept their name changed only by additions: `search_drawing_assets` now also finds the diagram library
unless `library="drawing"`, `get_drawing_asset` and `place_drawing_asset` accept ids from both, and
`place_drawing_asset`'s scale limit (100) now applies to diagram assets.

How it works: `almond_mcp/old_tools.py` registers the old functions on the server and adds a FastMCP middleware that
filters `tools/list` only. To retire another tool, add it to `OLD` there and take it out of `GROUPS` in
`tool_catalogue.py`.

## Every tool

"Later" marks a recommendation that was not carried out: those tools were being changed by other work, or the change
needs more care than a merge.

### Rhino

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `execute_rhino_script` | action | every Rhino action | Keep: the general way to model. |
| `assign_material` | action | `assign_construction` (thermal layers, not looks) | Keep: PBR material and metadata in one step. |
| `list_materials` | fact | `list_environment_materials` | Keep: the ids `assign_material` takes. |
| `capture_conditioning_pass` | action | none | Keep: camera-path frames for video generation. |

### Furniture and 3D models

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `search_generated_assets` | fact | the three below | Keep: the one way to look models up; now also lists, and says which have drawings. |
| `list_generated_assets` | fact | the same query with no words | Merged into `search_generated_assets`. |
| `search_asset_repository` | fact | searches the model and drawing libraries again, by other matching rules | Merged into the two library searches; its records stay as `almond://repository/{asset_id}`. |
| `recommend_generated_assets` | judgement + computation | `search_generated_assets` | Keep, with evidence: its fit test (rectangle, clearances, two rotations, triangle budget) has other arguments than a search. Each result now gives measured-size basis, clearances, where each word matched, words that matched nothing, and which parts are heuristic. |
| `get_generated_asset_passport` | fact | the two below | Keep: the record a model needs, 40 % shorter than `get_generated_asset`; now also the sources. |
| `get_generated_asset` | fact | contains the passport plus the same facts again | Merged into `get_generated_asset_passport`. |
| `get_generation_sources` | fact | provenance of the same asset | Merged into `get_generated_asset_passport`. |
| `evaluate_generated_asset_fit` | computation | `recommend_generated_assets` (many models, 0 and 90 degrees) | Keep: one known model at any angle. |
| `place_generated_asset` | action | `place_clean_block` | Keep: places the mesh, works for every model. |
| `place_clean_block` | action | `place_generated_asset` | Keep: another result (native parts, clean Make2D), for eligible models only. |
| `draw_clean_block` | action | `generate_asset_drawing_views` (files, silhouettes, no Rhino) | Keep: linework in the document, graded. |

### Drawings

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `get_drawing_recipe` | fact | list and get of two recipes | Keep: with no id it lists them. |
| `list_drawing_recipes` | fact | `get_drawing_recipe` | Merged into `get_drawing_recipe`. |
| `apply_drawing_style` | action | none | Keep: sets up layers, pens, linetypes and hatches. |
| `search_drawing_assets` | fact | the same query on two libraries | Keep: one search for both, with `library` to choose one. |
| `list_drawing_assets` | fact | a search with no words | Merged into `search_drawing_assets`. |
| `list_diagram_assets` | fact | a search with no words | Merged into `search_drawing_assets`. |
| `search_diagram_assets` | fact | same function, other library | Merged into `search_drawing_assets`. |
| `get_drawing_asset` | fact | `get_diagram_asset` | Keep: finds the id in either library. This also fixes two ids that are in both libraries and that the old tool reported as unknown. |
| `get_diagram_asset` | fact | `get_drawing_asset` | Merged into `get_drawing_asset`. |
| `place_drawing_asset` | action | `place_diagram_asset` | Keep: both sent Rhino the same message. |
| `place_diagram_asset` | action | `place_drawing_asset` | Merged into `place_drawing_asset`. |
| `import_drawing_hatch_patterns` | action | `apply_drawing_style` imports its recipe's own hatches | Retired: the library has no `.pat` asset, so no id could succeed. |
| `get_asset_drawing` | fact | `generate_asset_drawing_views` | Keep: ready-made and read-only, for ten models. Later: let the generator return the ready-made package. |
| `generate_asset_drawing_views` | computation | `get_asset_drawing`, `draw_clean_block` | Keep: files for any model or GLB without Rhino. |
| `audit_asset_drawing` | computation | none | Keep: checks exported files against their source. |

### Scene ledger (recommendations only)

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `create_design_scene` | action | none | Leave for later: saved state other tools need. |
| `get_design_scene` | fact | none | Keep: the summary, and with `list_items` the ids that edits need. |
| `upsert_design_room` | action | `define_room` (rooms for climate studies, tagged in Rhino) | Leave for later: two kinds of room confuse a model. Let one read the other. |
| `register_scene_instance` | action | every placement tool asks for it next | Leave for later: the placement tools now register when given a `scene_id`; this remains for planned items. |
| `remove_design_room` | action | `remove_scene_instance` | Leave for later: one `remove_from_scene(scene_id, room_id or instance_id)` would do. |
| `remove_scene_instance` | action | `remove_design_room` | Leave for later: as above. |
| `sync_scene` | action | none | New in 0.9: makes the ledger match the open document, which is the source of truth. |
| `propose_scene_edit` | computation | `validate_scene_layout` (the layout as it is) | New in 0.9: poses and collisions of a set of changes before they are made. |
| `commit_scene_edit` | action | `place_clean_block` (one item, checked afterwards), a script that moves objects | New in 0.9: does a proposal as one undo step or not at all. Apart from proposing, which is read-only. |
| `validate_scene_layout` | computation | none | Leave for later: bounding boxes only, and it says so. Checks the open document when there is one. |
| `capture_scene_metadata_snapshot` | action | none | Leave for later. |
| `audit_scene_metadata` | computation | `show_scene_metadata_issues` runs the same audit | Leave for later. |
| `show_scene_metadata_issues` | action | `audit_scene_metadata` | Leave for later: keep apart, because the audit is read-only and this draws. |

### Planning

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `create_generation_plan` | judgement | the model's own planning | Demoted: returns one of four fixed step lists whatever the goal says; nothing else in Almond reads the plan. |
| `get_generation_plan` | judgement | as above | Demoted with it. |
| `update_generation_step` | judgement | as above | Demoted with it. |

### Structure

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `validate_structure` | computation | `visualize_structure` (same solve) | Keep: the recorded verdict, with method and confidence. |
| `visualize_structure` | computation + action | `validate_structure` | Keep: draws the result. Later: move the shared loads and settings into one argument; together they take about 4,300 tokens. |
| `set_support_type` | action | none | Keep. |
| `list_design_codes` | fact | none | Keep: values with clause and verified flag. |
| `list_structural_references` | fact | `get_structural_reference` | Keep both: a filtered search, and a model built from parameters. |
| `get_structural_reference` | fact | `list_structural_references` | Keep: as above. |
| `analyze_structural_reference` | computation | `validate_structure` | Keep: needs no Rhino and compares with the closed form. |
| `place_structural_reference` | action | none | Keep. |
| `export_structural_report` | action | none | Keep. |

### Construction guidance

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `get_construction_guidance` | fact + judgement | none | Keep, with evidence: spans and details from a cited book. Suggested depths already gave their span/depth rule and are now marked heuristic. |
| `get_typology_narrative` | fact | `get_construction_guidance` by topic | Keep: cited precedents, marked as narration only. |
| `check_egress` | computation | none | Keep: each check gives required, provided and basis. |
| `search_detail_sources` | fact | none | Keep for now: six links. Later: make it a resource. |

### Climate, daylight and energy (recommendations only)

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `climate_summary` | computation | none | Leave for later: fine as it is. |
| `sun_path` | computation | `shadow_study` | Leave for later: angles, not shadows. |
| `shadow_study` | computation | `sun_path` | Leave for later. |
| `analyze_daylight` | computation | `analyze_rooms(study="daylight")` | Leave for later: 26 arguments. Split off the rare ones into a settings object, as `analyze_rooms` does with `thermal_settings`. |
| `compare_daylight_cases` | computation | `analyze_daylight` | Leave for later: case tables are another job. |
| `en17037_view_out` | computation | `analyze_daylight` reports the standard's daylight part | Leave for later: other arguments than the sunlight check. |
| `en17037_sunlight` | computation | `en17037_view_out` | Leave for later. |
| `analyze_solar_radiation` | computation | none | Leave for later. |
| `analyze_thermal` | computation | `analyze_rooms` (same engine) | Leave for later: 50 arguments, the hardest tool to call. Make `analyze_rooms` the normal way for Rhino models and move most arguments into a settings object. |
| `compare_thermal_cases` | computation | `analyze_thermal` | Leave for later. |
| `thermal_comfort` | computation | `comfort_setpoints` (the inverse) | Leave for later: both are clear. |
| `comfort_setpoints` | computation | `thermal_comfort` | Leave for later. |
| `define_room` | action | `upsert_design_room` | Leave for later: see the scene ledger. |
| `list_rooms` | computation | `analyze_rooms` runs the same enclosure check | Leave for later: cheap check before a long study. |
| `analyze_rooms` | computation | `analyze_thermal`, `analyze_daylight` | Leave for later: see `analyze_thermal`. |
| `assign_construction` | action | `assign_material` | Leave for later: say in both which is thermal and which is looks. |
| `list_constructions` | fact | `get_construction` | Leave for later: keep both, one filters and one evaluates your own build-up. |
| `get_construction` | fact + computation | `list_constructions` | Leave for later. |
| `list_code_packs` | fact | `check_envelope` needs its ids | Merge later: let `check_envelope` with no pack return the list. |
| `check_envelope` | computation | `analyze_rooms(envelope_pack=...)` | Leave for later. |
| `list_environment_materials` | fact | `list_materials` | Leave for later: optical values, another library. |
| `list_environment_runs` | fact | `get_environment_run` | Merge later: `get_environment_run` with no id could list. |
| `get_environment_run` | fact | `list_environment_runs` | Leave for later. |
| `show_environment_result` | action | none | Leave for later. |
| `place_simulation_tutorial` | action | none | Leave for later. |

### Manufacture (recommendations only)

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `prepare_laser_cut` | computation + action | none | Leave for later: 23 arguments and a long description. Group the label options. |
| `prepare_3d_print` | computation + action | none | Leave for later: 21 arguments; printer presets already cover most. |

### Grasshopper

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `list_parametric_definitions` | fact | `get_parametric_definition` | Keep both: a filtered search, and one long lesson. |
| `get_parametric_definition` | fact | `list_parametric_definitions` | Keep: as above. |
| `open_parametric_definition` | action | none | Keep. |
| `list_capsules` | fact | none | Keep: definitions that can run. |
| `run_gh_definition` | action | none | Keep. |
| `get_grasshopper_example` | fact | replaces the two below | New: says what it is. It lists the user's own files, or reads one. |
| `list_library` | fact | its name suggests every library | Merged into `get_grasshopper_example`. |
| `get_logic_by_id` | fact | `list_library` | Merged into `get_grasshopper_example`. |

### Exchange, publishing, diagnostics

| Tool | Class | Overlap | Decision and reason |
| --- | --- | --- | --- |
| `export_asset_contract` | action | `publish_to_chestnut` (uploads) | Keep: files for Blender, Unreal or another Rhino. |
| `import_asset_contract` | action | `place_generated_asset` (library only) | Keep. |
| `get_blender_helper_script` | fact | none | Keep: text to run in Blender. |
| `publish_to_chestnut` | action + judgement | `publish_objects_to_chestnut` | Keep: presets with optional physics. It returns the behavior it guessed and the words that decided it. |
| `publish_objects_to_chestnut` | action | `publish_to_chestnut` called it with three presets | Merged into `publish_to_chestnut`. |
| `get_retrieval_status` | housekeeping | `almond-mcp doctor` | Keep: short, and an AI can call it. |

## Considered and not done

- **One asset tool with an `action` or `library` argument.** The libraries differ in licence, files and placement;
  one tool would need about 20 arguments, half of them unused in any call.
- **`recommend_generated_assets` into `search_generated_assets`.** Thirteen arguments together, with two meanings of width
  (the model's and the space's) and two rankings.
- **`place_clean_block` into `place_generated_asset`.** The result differs, and only some models qualify.
- **List and get pairs with filters** (structural references, parametric lessons, constructions). The arguments
  differ and a model already chooses between them correctly.
