# Laser-cut preparation

Almond turns the solids selected in Rhino into laser-cut sheets: flat parts in the real sheet
thickness, labelled and nested, as DXF and SVG files in millimetres and as curves in the
document. There is no layer setup and the model does not have to be cleaned up first. The model
itself is never changed.

It is one of Almond's Manufacture tools (`docs/manufacture.md`), beside the 3D print.

There are two ways in, and both run the same preparation.

**In Rhino, with no assistant:** select the solids, type `AlmondLaserCut`, press Enter.

```
Command: AlmondLaserCut
Laser-cut settings in millimetres. Press Enter to make the sheets
( Material=Board  Thickness=3  Scale=1  SheetWidth=600  SheetHeight=300  Spacing=2  Kerf=0
  Hinges=Yes  Marks=Yes  Assembly=Yes ):
```

`Material`, `Thickness`, `SheetWidth` and `SheetHeight` describe the stock: what it is, how thick,
and how large a sheet the laser takes. `Scale` is the model scale: 50 makes a 1:50 model of a building drawn at full size, 1 cuts the
model at the size drawn. The settings of the last run come back as the defaults. Every decision
and every flagged part is listed in the command history, followed by the sheets and the folder
with the DXF and SVG files (`laser` in the Almond data folder). Esc cancels, and one Undo removes
the sheets. `-AlmondLaserCut` takes the same options in a macro. `AlmondManufacture` opens the same
tool as a page of the Almond panel, with the settings as fields and the sheets as a table
(`docs/manufacture.md`).

**From the assistant** (`prepare_laser_cut`), with the solids selected in Rhino:

> Prepare the selected model for laser cutting in 3 mm plywood at 1:50, sheets 600 x 300.

The command cuts everything from one material. Several materials in one run (`materials`),
`max_layers` and a folder of your choice are options of the tool.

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
| Labels | `S` slab, `W` wall, `R` roof or ramp, `C` curved, numbered, in a single-stroke font the laser can score. |
| Sheets | Parts are packed on sheets per material (rectangle packing, 0 or 90 degrees), `spacing_mm` apart. |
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
| `ALMOND-LASER::<material>::CUT` | red | cut through (outlines, openings, hinge cuts) |
| `ALMOND-LASER::<material>::ENGRAVE` | blue | score: where other boards land |
| `ALMOND-LASER::<material>::LABEL` | green | score: part labels |
| `ALMOND-LASER::<material>::SHEET` | grey | sheet edge and title, not cut |
| `ALMOND-LASER::<material>::ASSEMBLY` | tan | the cut boards as solids |

The sheets are laid out in front of the model at cut size, one group per part. The assembly is a
copy of the cut boards at model size beside the model, each named after its part, to check how
they go together. `replace` (default) deletes the earlier laser output first (also what has been
hidden, locked or switched off), and the layers of a material that is no longer used with it; objects carry
`almond:laser` (the run), `almond:laser_material` and `almond:laser_part`, and the assembly
solids `almond:laser_source` (the solid they were cut from).

The DXF and SVG files hold the same curves in millimetres, whatever the document's units, in
cutting order: engraving, labels, openings, then outlines.

## Limits

* Joints are butt joints. There are no finger joints or tabs.
* Boards that meet at an angle other than 90 degrees are cut square through everything the other
  board touches; sand the edge to the bevel.
* Curves are written as polylines within 0.02 mm of the model at cut size.
* A curved wall is one sheet thick, is not trimmed at its joints, and appears in the assembly
  without its openings. Cones and double curvature are flagged, not unrolled.
* The living hinge is a rule of thumb, not a material model: cut one on an offcut first.
* Nesting packs bounding rectangles; it does not put parts inside one another's openings.

## How it is built

`almond_mcp/manufacture/laser_cut.py`: Rhino exports the faces of each solid (`extract_script`), the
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
