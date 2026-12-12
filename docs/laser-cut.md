# Laser-cut preparation

Almond turns the solids selected in Rhino into laser-cut sheets: flat parts in the real sheet
thickness, organised by storey and type, numbered, and nested, as DXF and SVG files in
millimetres and as curves in the document, with a printable cut list, a label for each sheet and
suggested laser settings to start from. There is no layer setup and the model does not have to be cleaned up first. The model
itself is never changed.

It is one of Almond's Manufacture tools (`docs/manufacture.md`), beside the 3D print.

There are two ways in, and both run the same preparation.

**In Rhino, with no assistant:** select the solids, type `AlmondLaserCut`, press Enter.

```
Command: AlmondLaserCut
Laser-cut settings in millimetres. Press Enter to make the sheets
( Material=Board  Thickness=3  Scale=1  SheetWidth=600  SheetHeight=300  Spacing=2  Kerf=0
  Hinges=Yes  Marks=Yes  Assembly=Yes  Labels=Engrave  LabelFormat=Auto  Grain=No  LaserPower=60
  ColourBy=Level ):
```

`Material`, `Thickness`, `SheetWidth` and `SheetHeight` describe the stock: what it is, how thick,
and how large a sheet the laser takes. `Scale` is the model scale: 50 makes a 1:50 model of a building drawn at full size, 1 cuts the
model at the size drawn. `Labels`, `LabelFormat`, `Grain`, `LaserPower` and `ColourBy` are
described below. The settings of the last run come back as the defaults. Every decision
and every flagged part is listed in the command history, followed by the sheets and the folder
with the DXF and SVG files (`laser` in the Almond data folder). Esc cancels, and one Undo removes
the sheets. `-AlmondLaserCut` takes the same options in a macro. `AlmondManufacture` opens the same
tool as a page of the Almond panel, with the settings as fields and the sheets as a table
(`docs/manufacture.md`).

**From the assistant** (`prepare_laser_cut`), with the solids selected in Rhino:

> Prepare the selected model for laser cutting in 3 mm plywood at 1:50, sheets 600 x 300.

The command cuts everything from one material. Several materials in one run (`materials`),
`max_layers`, a label prefix and the sheet number in labels (`label_prefix`,
`label_sheet_number`) and a folder of your choice are options of the tool.

## The material

| Type | Curved walls | Usually cut up to | Typical kerf |
| --- | --- | --- | --- |
| `board` (default: no assumptions) | living-hinge cuts | any | not stated |
| `plywood`, `mdf`, `basswood` | living-hinge cuts | 6 mm | 0.15 mm |
| `balsa` | flagged: a hinge in it breaks | 6 mm | 0.2 mm |
| `acrylic` | flagged: does not bend | 10 mm | 0.2 mm |
| `greyboard` | flagged | 3 mm | 0.1 mm |
| `cardboard` | flagged | 6 mm | 0.15 mm |
| `foamboard` | flagged | 10 mm | 0.4 mm |
| `card` | bends as it is, no cuts | 1 mm | 0.1 mm |

The type does three things:

* it names the sheets, the layers and the files (`3mm plywood`);
* it decides what happens to a curved wall: hinge cuts, nothing because the material bends, or a
  flag because it would break;
* it flags a sheet thicker than a laser usually cuts in that material, and reports the typical kerf
  when none is compensated.

The kerf figures are typical values for hobby and school lasers, reported as a reminder. Nothing
is compensated unless `kerf_mm` is given: measure the kerf of your machine and material.

With the tool, each row of `materials` has its own `type`, `thickness_mm`, sheet size and
`kerf_mm`, and takes solids by layer or guid:

```json
{"material": "plywood", "thickness_mm": 3,
 "materials": [{"type": "card", "thickness_mm": 1, "layers": ["Roof"],
                "sheet_width_mm": 210, "sheet_height_mm": 297}]}
```

The reply lists the materials used (`materials`: name, type, thickness, sheet, kerf, typical kerf,
sheet count).

## What it does

| Step | Rule |
| --- | --- |
| Boards | Every pair of opposite parallel faces of a solid is a board. A box is one part; a building joined into one polysurface is its walls and slabs. A square post is one strip. |
| Thickness | A board is cut from the sheet thickness you give, kept centred on the modelled one. A board several sheets thick is laminated from that many layers (`max_layers`, default 4). |
| Joints | Butt joints. The board modelled running through keeps the joint; the other is trimmed, or extended, to the real sheet thickness so the parts fit. When both run through (overlapping solids, mitres, one polysurface), slabs and roofs win over walls, then the larger board. |
| Marks | The board that runs through is engraved with where the others land on it, on the face with more of them. A door leaves a gap in the mark. |
| Curved walls | A wall ruled in one direction and evenly thick is unrolled flat along its centre line, openings included. |
| Living hinges | In a material that takes them, unrolled walls get staggered cuts across each bend, one column per 6 degrees of bend, so tighter bends get closer columns. Bends gentler than 150 sheet thicknesses get none. |
| Storeys | Levels are found from the floor slabs: horizontal boards at least a fifth the size of the largest, grouped by height. Stair treads and shelves are not storeys. A wall belongs to the storey it stands on; a pitched roof and its gables to the top one. |
| Order and labels | Parts are numbered in assembly order: by storey from the bottom, then slabs, walls, roofs, curved walls, then by height and position. `label_format` `auto` (default) gives `L1-S01`, `L1-W03`, `L3-R01`, `L1-C01` when the model has storeys and `S1`, `W1` when it has one; `level`, `type` and `number` (1, 2, 3 in assembly order) force one style. `label_prefix` (up to 6 letters or digits, say a building `A-`) goes in front, `label_sheet_number` adds `/2`. |
| Labels on the sheet | A single-stroke font, as large as fits (up to 6 mm) inside the part, clear of openings, hinge cuts and marks, turned along a part that stands on end. When the label does not fit, the part gets its number alone; when that does not fit either, the label goes on the offcut beside it with a leader line, and the cut list notes it. `labels` `engrave` (default) puts them on the LABEL layer, `score` on the SCORE layer with the marks (one setting fewer), `off` leaves them out. |
| Sheets | Parts are nested per material, `spacing_mm` apart. The packer (`laser_nest.py`) tries five sort orders (longest side, area, height, width, perimeter) with four placement rules of maximal-rectangles packing, keeps the fewest sheets and then the emptiest last sheet, and stops after a time budget. Parts turn by 0, 90, 180 or 270 degrees. Part-empty shapes (gables, triangles, L shapes) are paired head to tail when the pair takes less room. Small parts are packed into the window and door openings of large ones. `rotation` `grain` keeps every part's length along the sheet (0 or 180 degrees), for plywood grain. |
| Materials | `materials` puts solids on other sheets by layer or guid, each material with its own type, thickness, sheet size and kerf. |
| Kerf | `kerf_mm` grows outlines and shrinks openings by half the kerf, per material. |

Every decision is one line in `decisions`. Whatever could not be made into a part is in `flags`
with what to change in the model:

* a mesh, SubD, block instance or curve: not a solid;
* an open polysurface: no thickness to cut;
* a sphere, cone or tapered wall: not flat and not evenly thick;
* a block thicker than `max_layers` sheets (and a hint to pass `scale` when most of the model is);
* a bend tighter than the sheet hinges well, or a curved wall in a material that does not bend;
* a sheet thicker than a laser usually cuts in that material;
* a part larger than the sheet (it is put on its own oversize sheet).

## In Rhino

Layers, per material:

| Layer | Colour | Meaning |
| --- | --- | --- |
| `ALMOND-LASER::<material>::CUT` | red 255,0,0 | cut through (outlines, openings, hinge cuts) |
| `ALMOND-LASER::<material>::SCORE` | blue 0,0,255 | score, a light line: where other boards land (and the labels with `labels="score"`) |
| `ALMOND-LASER::<material>::LABEL` | black 0,0,0 | engrave the labels as vector lines |
| `ALMOND-LASER::<material>::SHEET` | grey 180,180,180 | sheet edge and title, not output |
| `ALMOND-LASER::<material>::ASSEMBLY` | pale tints | the cut boards as solids, tinted by storey or material |

Everything goes in front of the model (-y; the 3D-print preview goes to its right), so the two
previews never land on each other. If something is already there (an earlier print preview,
another model), the laser output moves further forward until it is clear; objects that overlap the
model itself, such as its furniture or the site, do not count. The assembly comes first: a copy of
the cut boards at model size, each named after its part, to check how they go together. Each board
has a pale tint of its storey (`colour_by="level"`, default) or its material (`colour_by="material"`),
and a square of each tint with its name under the assembly says what each tint is ("Level 2 (at +3.10 m): 14
parts"; the height is the storey's in the model, and a single storey has none). The sheets come
under that, one group per part, drawn at model size too (cut size times the scale), so a part on a
sheet is as large as its board in the assembly and a 600 x 300 mm sheet at 1:50 is not a speck
next to the building. A title says so: the DXF and SVG files are at cut size, so cut from those,
not from the curves in Rhino. At scale 1 the sheets are drawn at cut size. `replace` (default) deletes the earlier laser output first (also what has been
hidden, locked or switched off), and the layers of a material that is no longer used with it; objects carry
`almond:laser` (the run), `almond:laser_material` and `almond:laser_part`, and the assembly
solids `almond:laser_source` (the solid they were cut from).

The DXF and SVG files hold the same curves in millimetres, whatever the document's units, in
cutting order: scoring, labels, openings, then outlines.

### Colours for the laser software

The colours are the first entries of LightBurn's layer palette: `00` black, `01` blue, `02` red
([LightBurn: layer colours](https://docs.lightburnsoftware.com/legacy/LayerColors),
[colour palette](https://docs.lightburnsoftware.com/2.1/Reference/UI/ColorPalette/)). LightBurn
makes one layer per colour when it imports a DXF or SVG (it drops DXF layer names and goes by
colour), so the three processes land on three layers to give their own speed and power. Every DXF
entity carries its colour as a true colour (and the layers the nearest AutoCAD index: CUT 1, SCORE 5,
LABEL 7, SHEET 8), so the colours survive in software that reads only one of them. RDWorks
(Ruida) also sorts by colour; its layer list holds 32 colours, far more than the three used. The
grey SHEET layer is the sheet edge for placing the parts: switch its output off, or delete it, before
cutting. Scoring and labels come first in the files, so a part is marked before it is cut free and
cannot drop or shift.

## The cut list, the sheet labels and the settings

Each run writes, beside the DXF and SVG files:

* `cut_list.html`: one page to print (no scripts, no web fonts). The boards to buy (material,
  type, thickness, sheet size, number of sheets, parts, how much is used), the laser settings to
  start from per board and layer, a legend of the tints, every part in assembly order grouped by
  storey (label, element, board, size, quantity, sheet, notes such as "labelled 3 only"), what
  needs attention, a map of each sheet, and a label for each sheet;
* `cut_list.csv`: the same part list for a spreadsheet (UTF-8 with a BOM, so Excel reads it);
* `<material>_sheetNN_map.svg`: the sheet map, parts in their tint with thin outlines and labels;
* `<material>_sheetNN_label.svg`: a 100 x 70 mm label to print at 100 % and tape on the sheet
  before cutting: sheet n of m, thickness, material, size, how much is used, a thumbnail, the
  parts on it and the settings to start from.

The drawings follow the light drawing standard: thin lines, pale tints, black only for text and
outlines, no dark fills. The panel shows the same sheet maps, legend, settings and totals.

### Suggested laser settings

`laser_power_w` (default 60) picks one of three CO2 laser classes, the nearest one at or below it:
40 W (K40 / hobby desktop), 60 W (school / fab-lab), 100 W (production). For a known material type
the settings give speed in mm/s, power in % and passes for cutting, scoring (three times the
cutting speed at 40 % of its power) and labels (twice the cutting speed at half its power). The
cutting speed scales with thickness from the reference sheet; when that would be slower than the
class's slowest sensible speed it is split into passes. Power is capped below 100 % (75 to 85 % by class),
as tube life asks. The generic `Board` has no settings: pick a material type.

| Material | Reference | 40 W cut | 60 W cut | 100 W cut | 60 W score | 60 W labels |
| --- | --- | --- | --- | --- | --- | --- |
| Plywood (birch/poplar) | 3 mm | 6 mm/s, 80 % | 12 mm/s, 65 % | 22 mm/s, 55 % | 36 mm/s, 25 % | 24 mm/s, 30 % |
| MDF | 3 mm | 6 mm/s, 80 % | 13 mm/s, 65 % | 20 mm/s, 55 % | 39 mm/s, 25 % | 26 mm/s, 30 % |
| Basswood | 3 mm | 8 mm/s, 70 % | 15 mm/s, 60 % | 25 mm/s, 50 % | 45 mm/s, 25 % | 30 mm/s, 30 % |
| Balsa | 3 mm | 12 mm/s, 50 % | 20 mm/s, 40 % | 30 mm/s, 30 % | 60 mm/s, 15 % | 40 mm/s, 20 % |
| Acrylic (cast) | 3 mm | 7 mm/s, 80 % | 14 mm/s, 70 % | 25 mm/s, 50 % | 42 mm/s, 30 % | 28 mm/s, 35 % |
| Greyboard / chipboard | 2 mm | 10 mm/s, 60 % | 20 mm/s, 50 % | 35 mm/s, 40 % | 60 mm/s, 20 % | 40 mm/s, 25 % |
| Corrugated cardboard | 3 mm | 20 mm/s, 45 % | 35 mm/s, 35 % | 50 mm/s, 30 % | 105 mm/s, 15 % | 70 mm/s, 20 % |
| Foam board (PVC-free) | 5 mm | 15 mm/s, 40 % | 25 mm/s, 30 % | 40 mm/s, 25 % | 75 mm/s, 12 % | 50 mm/s, 15 % |
| Card | 0.5 mm | 30 mm/s, 30 % | 50 mm/s, 25 % | 80 mm/s, 15 % | 120 mm/s, 12 % | 100 mm/s, 12 % |

**These are starting points, not tested settings.** They come from published rules of thumb and
were not cut on any machine. Run a test grid (a few speeds by a few powers) on an offcut of the
same sheet first: every machine, tube age, lens, focus and batch of material differs. Never laser
PVC, vinyl, polycarbonate, ABS or a material you cannot identify (chlorine and cyanide fumes,
fire); run extraction and air assist, and never leave a laser while it cuts.

The numbers are Almond's own table (`almond_mcp/manufacture/laser_settings.py`), set from these
public sources; no settings database was copied:

* Ace Makerspace, [laser cutter power settings](https://wiki.acemakerspace.org/laser-cutter-power-settings/)
  (100 W: 3 mm birch cut and score, 3 mm acrylic, card);
* NC State College of Design, [recommended laser settings](https://design.ncsu.edu/operations/527/laser-cutter-recommended-settings);
* Fizzpop makerspace, [laser settings](https://wiki.fizzpop.org.uk/Digital_Manufacturing/Laser_Cutting/Settings);
* TinkerMill, [laser cutter settings](https://wiki.tinkermill.org/index.php/Laser_Cutter_Settings);
* Penn MEAM, [laser cutting materials](https://medesign.seas.upenn.edu/index.php/Guides/LaserCuttingMaterials);
* Waag Fablab Amsterdam, [material list](https://fablab.waag.org/Laser%20Cutter/Material%20list%20for%20lasercutting/);
* Kitronik, [guide to laser materials](https://kitronik.co.uk/blogs/resources/guide-using-laser-materials);
* UT Austin School of Architecture, [chipboard settings](https://cloud.wikis.utexas.edu/wiki/spaces/SOAdigitech/pages/75235676);
* GWK, [CO2 laser cutting parameters](https://www.gwklaser.com/co2-laser-cutting-parameters-guide.html)
  (the ratio between the 40, 60 and 100 W classes);
* LightBurn, [speed vs power](https://docs.lightburnsoftware.com/2.1/Explainers/SpeedVsPower/);
* Emory, [prohibited laser materials](https://ats.emory.edu/sdl/student-resources/prohibited-laser-cutter-materials.html);
* kerf: Ponoko, [figuring out kerf](https://www.ponoko.com/blog/ponoko/figuring-out-kerf-for-precision-parts/).

No public source gave mm/s figures for greyboard, foam board at 10 mm, or balsa and basswood at
1.5 or 6 mm, or for vector-engraved text: those rows are scaled from the nearest material and are
the least certain.

## Limits

* Joints are butt joints. There are no finger joints or tabs.
* Boards that meet at an angle other than 90 degrees are cut square through everything the other
  board touches; sand the edge to the bevel.
* Curves are written as polylines within 0.02 mm of the model at cut size.
* A curved wall is one sheet thick, is not trimmed at its joints, and appears in the assembly
  without its openings. Cones and double curvature are flagged, not unrolled.
* The living hinge is a rule of thumb, not a material model: cut one on an offcut first.
* Nesting packs rectangles: a part's bounding box (or a pair's), and free rectangles inside large
  openings. It does not interlock irregular outlines (true-shape nesting), and openings that are
  not roughly rectangular are used only by their largest inner rectangle.
* Storeys are found from horizontal slabs. A model with no floor slabs, split-level floors or a
  sloping site may get levels that need checking; `label_format="type"` or `"number"` avoids them.
* The laser settings are starting points from public rules of thumb, not measured on any machine.

## How it is built

`almond_mcp/manufacture/laser_cut.py` (with `laser_nest.py` for the nesting, `laser_docs.py` for the
cut list and labels, and `laser_settings.py` for the settings): Rhino exports the faces of each solid (`extract_script`), the
preparation is numpy and shapely with no Rhino (`prepare`), and Rhino adds the result
(`bake_script`). The exporter asks the solid itself which way each face points, because
`BrepFace.NormalAt` already allows for reversed faces and a boolean result has every face reversed.

`laser_cut.run` is the whole job against anything that can run those two scripts in Rhino. The
MCP tool sends them through the bridge. The command (`RhinoAlmondBridge/LaserCutCommand.cs`)
needs no MCP client and does not use the bridge's socket: like the structure panel's solver it
starts `uvx almond-mcp@<the plug-in's version> laser` (or `ALMOND_SOLVER_COMMAND` in a
development checkout) and the two talk in JSON lines on the process's stdin and stdout
(`ManufactureEngine.cs`, `manufacture.serve`, shared with the 3D print: `docs/manufacture.md`): one request in, each script to run handed back and
answered with one line, then the reply. The command pumps Rhino's message loop while it waits, so
the first run, which downloads the engine, does not freeze Rhino.

Checked by:

* `tests/test_laser_boards.py`: a two-storey house booleaned into one polysurface with doors,
  windows, partitions, a pitched roof with gables, a stair of stacked treads and a curved garden
  wall (`tests/laser_models.py`): storeys and labels, label options and modes, labels inside their
  parts, nesting without overlap, parts in openings, pairs, grain lock, 169 parts under 10 s, the
  colours, the settings, the cut list, CSV and sheet labels;
* `tests/test_laser_cut.py`: synthetic solids, the files, the tool against a fake bridge, the
  command's conversation against a fake command, and, with the .NET test host built
  (`ALMOND_ARCHIVE_TEST_HOST`), the real `ManufactureEngine` against a real `almond-mcp laser` process and
  both scripts compiled against the RhinoCommon 8.0 SDK the bridge pins;
* a run of the tool in Rhino 8 on 2026-12-02: one polysurface of four walls with boolean-cut
  openings, a slab, a roof, an extrusion partition modelled thicker than the sheet, a curved wall
  with a window, a pitched board, and a sphere, mesh, massing block and open surface that are flagged;
* a run of the command's job (`AlmondLaserCutCommand.Prepare`) inside Rhino 8 without a window
  (Rhino.Inside) on 2026-12-03: a slab and four walls drawn in metres at 1:50, a flagged mesh, the
  scale hint at 1:1, and a second run replacing the first;
* the command typed in a Rhino 8 window on 2026-12-03, with a development build of the plug-in and
  the engine from this checkout (`ALMOND_SOLVER_COMMAND`): steps 1 to 4 below. Solids selected
  first, then the command and Enter: nine parts on one 600 x 300 sheet in about ten seconds. One
  Undo removed the sheets and the assembly and Redo brought them back. With nothing selected it
  asked for the solids and `SelAll` picked only the model. A run at another thickness replaced the
  sheets and their layers, Undo brought the earlier ones back, and the next run offered the new
  values. Steps 5 and 6 (Esc, and the first download of the engine) have not been tried in a window;
* the material types, after the move into `almond_mcp/manufacture`: the command's job inside Rhino 8
  without a window on 2026-12-07 (plywood names the layers and files, 12 mm acrylic is flagged, sheets
  on layers that are off are replaced). The `Material` option itself has not been typed in a window.

To check in a Rhino window with a build of this plug-in, before a release:

1. Select a few solids, run `AlmondLaserCut`, press Enter: sheets appear in front of the model and
   the history ends with the part count and the files' folder.
2. Run it with nothing selected: it asks for the solids; the sheets of step 1 cannot be picked.
3. Change `Thickness` and `Scale`, run again: the earlier sheets and their layers are replaced, and
   the next run offers the new values.
4. Ctrl+Z once: the sheets and the assembly are gone, the model is as it was.
5. Press Esc while it prepares: "cancelled", nothing added.
6. On a profile where `uvx` has never fetched this version: the "Starting Almond's engine" line
   appears and Rhino stays responsive while it downloads.

A development build needs the engine from the same checkout: start Rhino with
`ALMOND_SOLVER_COMMAND` set to `"<venv>\Scripts\python.exe" -P -m almond_mcp`. `-P` matters: Rhino
inherits the folder it was started from, and without it Python would import an `almond_mcp` found
there instead of the one installed in that environment.

## Background

The request that started this was a short video of LaserPrep3D, a commercial Rhino plug-in. Only
its public one-paragraph package description was read, as a list of what such a tool is expected
to do. This is an independent implementation: no code, files or assets of that or any other
plug-in were downloaded, opened or used, and the nesting is Almond's own rather than OpenNest.
