# 3D-print preparation

Almond slices what is selected in Rhino for an FDM printer and shows the result in the document:
the printed body with its layer lines, the supports, the tool paths by line type, the bed and
build volume, and an estimate of the print time and the filament. It writes an STL and a 3MF in
millimetres to open in the printer's own slicer. The model itself is never changed.

It is one of Almond's Manufacture tools (`docs/manufacture.md`), beside the laser cut.

**This is a preview and an estimate, not a printer driver.** Almond's slicer is its own, written
from public documentation (`docs/research-2026-12-fdm-slicers.md`), and it writes no G-code. To
print, open the STL or 3MF in the printer's slicer (Bambu Studio for a Bambu Lab printer) and
slice there. Expect its time and weight to differ somewhat from Almond's.

## Using it

**In Rhino, with no assistant:** select the objects, type `AlmondPrint3D`, press Enter.

```
Command: AlmondPrint3D
3D-print settings. Press Enter to slice
( Printer=A1  Filament=PLA  LayerHeight=0.2  Walls=2  Infill=15  Pattern=Grid  Supports=Normal
  SupportAngle=30  Brim=Auto  Scale=1  Paths=Auto ):
```

`Scale` is the model scale: 50 prints a 1:50 model of a building drawn at full size, 1 prints at
the size drawn. The settings of the last run come back as the defaults. The command history lists
what was decided, anything flagged, the length, weight and time of each line type, and the folder
with the files (`print` in the Almond data folder). Esc cancels, and one Undo removes the preview.
`-AlmondPrint3D` takes the same options in a macro. `AlmondManufacture` opens the same tool as a
page of the Almond panel, with the settings as fields, the result as a table and check boxes that
switch the parts of the preview on and off (`docs/manufacture.md`).

**From the assistant** (`prepare_3d_print`), with the objects selected in Rhino:

> Slice the selected model for the A1 in PLA at 1:50 with gyroid infill and tell me how long it prints.

The tool also takes `top_layers`, `bottom_layers`, `nozzle_mm`, `cost_per_kg`, `guids` and a folder
of your choice.

## What it takes

Polysurfaces, extrusions, surfaces, SubDs, meshes and block instances. Each is meshed at render
quality, within 0.01 mm at print size. Objects are printed where they stand relative to one
another, as one plate centred on the bed, resting on their lowest point. Almond does not turn or
arrange them.

## Settings

| Setting | Values | Default |
| --- | --- | --- |
| Printer | A1 mini (180 mm cube), A1, P1S, X1C, P2S (256 mm cube), H2S (340 x 320 x 340), H2D (325 x 320 x 325), Generic (220 x 220 x 250) | A1 |
| Filament | PLA, PETG, ABS, TPU 95A: density, temperatures and flow limit | PLA |
| Layer height | 0.04 mm to 0.8 of the nozzle | 0.2 |
| Wall loops | 1 to 20 | 2 |
| Top and bottom layers | given, or by layer height: at least 1 mm of top (5 layers at 0.2), 3 bottom layers at 0.2, more when thinner | by layer height |
| Infill | 0 to 100 percent; grid, lines, triangles, gyroid | 15 percent grid |
| Supports | off, normal (everywhere), build plate only, tree; threshold angle | normal, 30 degrees |
| Brim | auto, on, off; 5 mm wide | auto |
| Scale | 1 to N | 1 |
| Nozzle | 0.2 to 0.8 mm (line widths follow it) | 0.4 |
| Tool paths in Rhino | auto, all, none | auto |

Line widths, speeds and accelerations are those of the stock 0.20 mm profile for a 0.4 mm nozzle:
outer wall 0.42 mm at 200 mm/s, inner wall 0.45 at 300, sparse infill 0.45 at 270, solid infill
0.42 at 250, top surface 0.42 at 200, bridges at 50, supports at 150, first layer at 50.

## What it does

| Step | Rule |
| --- | --- |
| Slices | Every object is cut at the middle of each layer. Loops are filled even-odd, so a hole in a solid is a hole, and the objects are united. |
| Walls | The outer wall runs half a line inside the outline, the inner walls one line further each. Whatever is narrower than one line is not printed, and is flagged with how thick to make it. |
| Shells | A region with no model within the top (or bottom) layer count above (or below) it is solid. The outermost layer is top or bottom surface, the rest internal solid infill. Solid over air is a bridge. |
| Infill | The rest is sparse infill at the density asked, on a grid fixed to the bed so that layers line up. |
| Supports | Where a layer reaches further out than the one below by more than the threshold angle allows, the overhang is supported: straight down to the bed or to the model, 0.35 mm clear of the model sideways and one layer clear above and below, with two denser interface layers on top. |
| Brim | Auto adds one when the part is tall for its footprint or touches the bed with under 60 mm2. |
| Time | Every path is timed with a trapezoid speed profile (accelerate, cruise, slow down), slower through sharper corners, never faster than the filament's flow limit allows for that line. Paths are taken nearest first; travel, retraction and a layer change are added. A layer quicker than 6 s is slowed to cool. 6.5 minutes are added for heating and calibration. |
| Filament | Path length times the cross-section of the line (a rectangle with round ends), by the filament's density. |

Flags, each with what to change:

* larger than the build volume, with the scale at which it fits;
* features thinner than one line, with the thickness to model;
* overhangs with supports off, or above the model with build-plate-only supports;
* an object that starts above the bed with nothing under it;
* open edges in a mesh (gaps in the slices), and objects that could not be meshed.

### Tree supports

`Supports=Tree` grows branches instead of a block:

1. Contact points are set under every overhang, 4 mm apart: along its edge, then on a triangular
   grid that is the same in every layer, so that a slope is covered as evenly as a flat soffit.
2. Each point is a small pad under the surface (two interface layers, one layer clear of the
   model) that narrows to a branch 1.6 mm across.
3. Going down a layer at a time, a branch leans at most 40 degrees from upright: towards the open
   bed while the model is below it, otherwise towards the nearest branch within 12 mm. Branches
   that meet become one.
4. A branch keeps 0.35 mm clear of the model, thickens by 2 degrees on the way down and a little
   for every tip it carries, up to a trunk of 6 mm, and widens over its last 1.5 mm to hold on to
   the bed.
5. A branch that cannot lean far enough to pass the model ends on it, one layer clear.

Branches are printed as tubes of two lines with nothing inside, and drawn in Rhino as tubes
along the branches (a step per layer would be a ring of faces per branch per layer, which a
shaded view shows as one green mass). The decisions say how many
contact points there are, how many trunks stand on the bed and how many branches rest on the
model. These figures are Almond's own: the public slicer documentation names the settings (branch
angle, distance and diameter) but not their values, and no slicer's code was read.

A tree saves filament more than time: small circles print slowly and there is more travel
between them. In the test below the supports weigh 102 g as a tree and 250 g as blocks, and the
print takes the same 8 h 23 min either way.

## In Rhino

The preview stands beside the model, level with it, at model size (print millimetres times the
scale), so the two can be compared directly.

| Layer | Holds |
| --- | --- |
| `ALMOND-PRINT::PRINT` | the printed body in the filament's colour: a mesh with the real steps of the layers |
| `ALMOND-PRINT::LAYER LINES` | the outline of every layer on the body |
| `ALMOND-PRINT::SUPPORT` | the supports, green |
| `ALMOND-PRINT::PATHS::<line type>` | the tool paths: outer wall, inner wall, sparse infill, internal solid infill, top surface, bottom surface, bridge, support, support interface, brim, each in its own colour |
| `ALMOND-PRINT::BED` | the bed, the build volume, and the printer, filament, time, weight and size as text |

Switch `PRINT` and `SUPPORT` off to look inside at the tool paths. Every path and layer line
carries its layer number as `almond:print_layer`, so one layer can be picked out
(`SelKeyValue`, or a script), the way a slicer's layer slider does. With `Paths=Auto` the lines of
the skin (outer walls, top, bottom, bridges) are drawn on every layer and the lines inside on
every Nth layer when the model would otherwise be heavy; the history says so. `Paths=All` draws
everything, `Paths=None` only the body, layer lines, supports and bed.

`replace` (default) deletes the earlier preview first. All objects carry `almond:print` (the run).

Files, in millimetres at print size: `almond_print.stl` (binary, all objects as placed),
`almond_print.3mf` (core 3MF, one object per Rhino object) and `print_report.json` (settings,
decisions, flags, and time, length and weight per line type).

## Limits

* Flat layers of one height. No variable layer height, no non-planar paths.
* Walls of constant width. Thin features are dropped, not printed with a narrower line.
* Supports are placed by the threshold angle only: no painted supports, no rafts. Tree supports
  follow Almond's own rules (below), so a tree in Bambu Studio will not be the same tree.
* No automatic orientation or arrangement, one plate, one filament.
* No seam placement, ironing, fuzzy skin or other finishing options.
* The time is a model, not a simulation of a given firmware, and has not yet been calibrated
  against a real slicer or a real print. The speeds are a community-documented stock profile
  (see the research note for which figures are confirmed by the vendor).
* No G-code. Printing is done from the STL or 3MF in the printer's own slicer.

## How it is built

`almond_mcp/manufacture/print_3d.py`: Rhino exports triangles (`extract_script`), the slicer is
numpy and shapely with no Rhino (`slice_job`), and Rhino adds the preview (`bake_script`).
`print_3d.run` is the whole job; the MCP tool and the command are two ways to run it
(`docs/manufacture.md`).

The body is not one mesh strip per layer: in a shaded view the edges of 300 strips bury a wall and
nothing is lit. Layers with the same outline are one slab, so only what really steps (a slope, a
dome) is stepped, and the layer lines are curves a hair outside the surface.

Checked by:

* `tests/test_print_3d.py`: settings, welding, slices, walls, shells and infill density per
  pattern, bridges, supports and their gaps, tree supports (clear of the model, standing on the
  layer below, within the lean, joined into trunks), flags, the time model, the STL and 3MF, the preview
  file, the tool against a fake Rhino, the command's conversation, and, with the .NET test host
  built (`ALMOND_ARCHIVE_TEST_HOST`), the bridge's `ManufactureEngine` against a real
  `almond-mcp print` process and both scripts compiled against the RhinoCommon 8.0 SDK the bridge pins;
* a run of the command's job (`AlmondPrint3DCommand.Prepare`) inside Rhino 8 without a window
  (Rhino.Inside) on 2026-12-07: a slab, four walls and a mesh sphere drawn in metres at 1:50,
  285 layers, the preview beside the model at model size, the build-volume flag, and later runs
  replacing earlier ones, including objects that had been hidden, locked or switched off;
* a run of the tool through the bridge in a Rhino 8 window on 2026-12-07: a pavilion with a door,
  a window, a canopy, a column and a mesh dome at 1:50 (160 x 140 x 60 mm, 300 layers) sliced and
  previewed in under 30 seconds, about 3 h 53 min and 139 g of PLA, looked at in shaded views;
* a run of the tool with `supports="tree"` through the bridge in a Rhino 8 window on 2026-12-08: a
  slab, a core, a roof reaching out on all sides, a balcony and a mesh ball on a post at 1:50
  (160 x 120 x 104 mm, 520 layers) sliced and previewed in 30 seconds: 943 contact points joined
  into 24 trunks on the bed and 4 branches resting on the model, 102 g of support against 250 g
  with normal supports. That comparison run also found that one face without area made Rhino
  refuse the whole support mesh; such faces are now culled before the mesh is added.

* the Manufacture page of the Almond panel on 2026-12-08: in a browser, with the replies Rhino
  would send (progress, a real engine result, an error with flagged parts, a cancelled run, a
  malformed reply), at the panel's widths down to 282 px; and its Rhino side (switching preview
  layers, removing a result with hidden and locked objects, the reply cut down for the page) in a
  windowless Rhino 8.

Not yet tried: `AlmondPrint3D` typed in a Rhino window (the option prompt), the Manufacture page
clicked inside a Rhino window (picking the objects from the page), and the estimate against Bambu
Studio's for the same model.
