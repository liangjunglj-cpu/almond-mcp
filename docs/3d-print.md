# 3D-print preparation

Almond slices what is selected in Rhino for an FDM printer and shows the result in the document:
the printed body with its layer lines, the supports, the tool paths by line type, the bed and
build volume, and an estimate of the print time and the filament. It writes an STL and a 3MF in
millimetres to open in the printer's own slicer. The model itself is never changed.

It is one of Almond's Manufacture tools (`docs/manufacture.md`), beside the laser cut.

**This is a preview and an estimate, not a printer driver.** Almond's slicer is its own, written
from public documentation (`docs/research-2026-12-fdm-slicers.md`). To print, open the STL or 3MF
in the printer's slicer (Bambu Studio for a Bambu Lab printer) and slice there. Expect its time
and weight to differ somewhat from Almond's. Almond can also write G-code for Marlin and Klipper
printers, but only when asked: it is **experimental and uncalibrated** (see
[G-code](#g-code-experimental)), and Almond never sends anything to a printer.

## Using it

**In Rhino, with no assistant:** select the objects, type `AlmondPrint3D`, press Enter.

```
Command: AlmondPrint3D
3D-print settings. Press Enter to slice
( Printer=A1  Filament=PLA  LayerHeight=0.2  Walls=2  Infill=15  Pattern=Grid  Supports=Normal
  SupportAngle=30  Brim=Auto  Scale=1  Paths=Auto  GCode=Off ):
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

The tool also takes `top_layers`, `bottom_layers`, `nozzle_mm`, `cost_per_kg`, `guids`, a folder
of your choice, and `gcode=True` with `gcode_flavour` (`marlin` or `klipper`) for the experimental
G-code.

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
| Infill | 0 to 100 percent; 17 patterns (below) | 15 percent grid |
| Supports | off, normal (everywhere), build plate only, tree; threshold angle | normal, 30 degrees |
| Brim | auto, on, off; 5 mm wide | auto |
| Scale | 1 to N | 1 |
| Nozzle | 0.2 to 0.8 mm (line widths follow it) | 0.4 |
| Tool paths in Rhino | auto, all, none | auto |
| G-code | off, or Marlin / Klipper (experimental) | off |

Line widths, speeds and accelerations are those of the stock 0.20 mm profile for a 0.4 mm nozzle:
outer wall 0.42 mm at 200 mm/s, inner wall 0.45 at 300, sparse infill 0.45 at 270, solid infill
0.42 at 250, top surface 0.42 at 200, bridges at 50, supports at 150, first layer at 50.

## What it does

| Step | Rule |
| --- | --- |
| Slices | Every object is cut at the middle of each layer. Loops are filled even-odd, so a hole in a solid is a hole, and the objects are united. |
| Walls | The outer wall runs half a line inside the outline, the inner walls one line further each. Whatever is narrower than one line is not printed, and is flagged with how thick to make it. |
| Shells | A region with no model within the top (or bottom) layer count above (or below) it is solid. The outermost layer is top or bottom surface, the rest internal solid infill. Solid over air is a bridge. |
| Infill | The rest is sparse infill at the density asked, in the pattern asked, on a grid fixed to the bed so that layers line up. |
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

### Infill patterns

The density is the share of the inside that is filled, for every pattern: a pattern of line width
w at density d lays d / w mm of line on each mm2, on average over its own repeat in height. Each
pattern's spacing follows from its geometry; `tests/test_print_infill_gcode.py` lays every
pattern over a square at two densities and checks the length within 5 percent.

| Pattern | Laid as | Spacing for density d, line width w |
| --- | --- | --- |
| Concentric | rings parallel to the edge | w / d between rings |
| Rectilinear | one direction per layer, 45 and 135 degrees in turn, joined along the edge; moved half a step every second pair of layers | w / d |
| Aligned rectilinear | the same, never moved | w / d |
| Grid | both directions on every layer | 2 w / d |
| Line | one direction per layer, not joined | w / d |
| Cubic | three directions at 0, 60 and 120 degrees, moving with z (the cut of cubes standing on a corner) | 3 w / d |
| Adaptive cubic | cubic at twice the spacing, with the lines in between near walls and under tops (within two spacings) | 3 w / d where dense |
| Triangles | three directions through common points | 3 w / d |
| Tri-hexagon | three directions offset so that they leave hexagons between triangles | 3 w / d |
| Gyroid | the cut of a gyroid surface at each height | period 2.5 w / d |
| Honeycomb | flat-topped hexagons, the same cells every layer | side 8 w / (3 sqrt 3 d) |
| 3D honeycomb | waves whose flats grow and shrink with z, turning 90 degrees each cell height (truncated octahedra) | about 1.65 w / d |
| Hilbert curve | the Hilbert curve on a square grid from the bed's corner | w / d |
| Archimedean chords | a spiral about the bed's centre in 1.5 mm chords | w / d between turns |
| Octagram spiral | a spiral of eight-pointed stars about the bed's centre | from the star's perimeter |
| Cross hatch | lines that bend into zigzags until neighbours touch, then straighten, turning 90 degrees each cell | about 1.22 w / d |
| Lightning | lines at the density asked, only in the part of the inside that holds up a top surface, widening upwards a layer height per layer | w / d |

Lightning is simplified: it supports top surfaces only (not walls or overhangs) and is a fill
under them, not a tree of branches. With no top surfaces there is no infill at all.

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

The preview stands to the right of the model (+x), level with it, at model size (print millimetres
times the scale), so the two can be compared directly. The laser-cut output goes in front of the
model, so the two previews never land on each other: if something is already where the preview
would go (an earlier laser run, another model), the preview moves further right until it is clear.
Objects that overlap the model itself, such as its furniture or the site, do not count. A dark
summary under the bed gives the printer, time, filament and printed size.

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
`almond_print.3mf` (core 3MF, one object per Rhino object), `print_timeline.bin` (the tool paths
in time order, for the panel's viewer), `almond_print.gcode` when asked for, and
`print_report.json` (settings, decisions, flags, time, length and weight per line type, and the
G-code check).

## The tool-path viewer

The 3D print tab of the Almond panel (`AlmondManufacture`) shows the tool paths after a slice, in
the panel itself, the way a slicer's preview does:

* **Time slider and Play.** Drag the slider to play the print forward: the paths build up move by
  move in print order, the layer being printed is lit, and a marker shows the nozzle. The readout
  gives the elapsed and total time (with the 6.5 minutes of heating), the layer and its height,
  and the line type under the nozzle. Play runs the print in 20 s, 1 min, 3 min or real time.
* **Layer range.** The vertical slider at the right: its top handle is the last layer shown (and
  sets the time to that layer's end), its bottom handle hides the layers below it. Arrow keys,
  Page Up and Page Down, Home and End move a handle.
* **Colour by** line type (the legend below; a key hides or shows its line type), speed, or
  layer time (a scale from blue to red). Every second layer is a shade darker, and the lines are
  shaded as round threads, so layer lines read from any side. Travel moves can be shown.
* **Views.** Drag to turn, Shift-drag or right-drag to move, the wheel to zoom about the cursor;
  Axon, Top, Front and Fit.
* **Show in Rhino up to this layer** hides the preview's tool paths and layer lines above the
  layer in Rhino (the printed body and supports are one mesh each, so they are hidden while the
  preview is cut); **Show all layers** brings everything back.

The paths come from `print_timeline.bin`, which the engine writes beside the STL and 3MF: every
point of every path with the time the nozzle reaches it (the same plan the estimate is timed
from), its layer and line type. Large prints are thinned to a million points (points are dropped
along straight runs first, never the ends of a path; the decisions say so). The Rhino panel reads
that one file from the folder the engine just wrote, checks that it is a timeline and no larger
than 24 MB, and hands it to the page in pieces through the panel's own reply channel; the page
loads nothing from anywhere else. The viewer is plain WebGL 2 with no third-party code.

The infill pattern picker in the same tab shows one layer of each pattern, drawn from the
engine's own pattern code (`tools/build_infill_thumbnails.py`).

## G-code (experimental)

Off unless asked for (`gcode=True`, `GCode=Experimental` in the command, or the EXPERIMENTAL box
in the panel). Almond then also writes `almond_print.gcode` for a **Marlin** or **Klipper**
printer from its own tool paths:

* a minimal start: units and absolute positions, relative extrusion (`M83`), bed and nozzle
  heated to the filament's temperatures (and waited for), home (`G28`), fan off, a purge line at
  the front left of the bed, a retraction;
* per layer `;LAYER_CHANGE`, `;LAYER:n`, `;Z:` and `;HEIGHT:` comments, then the layer's paths in
  print order, each block with `;TYPE:` and its line type, its acceleration (`M204 S` for Marlin,
  `SET_VELOCITY_LIMIT ACCEL=` for Klipper) and its speed (slowed on a layer quicker than 6 s, as
  in the estimate);
* extrusion as the path length times the line's cross-section over the filament's (1.75 mm);
  travels with a retraction of 0.8 mm before a long move; the fan off on the first layer, then by
  filament (PLA full, PETG 40 percent, ABS off, TPU 80 percent);
* a minimal end: retract 2 mm, lift 10 mm above the print (within the build height), park at the
  back, heaters and fan off, motors off.

Every file is read back on its own before it is reported (`validate_gcode`): every move inside
the bed (0.5 mm margin) and above z = 0, nothing before homing or before `M83`, the filament never
pushed back further than it was pulled, the total extruded within 1 percent of the estimate's
filament, temperatures within the filament's limits, and the time of the moves within 10 percent
of the estimate. The reply says whether the check passed and lists any problem.

Safety limits: no G-code for a model larger than the build volume, and none when a temperature
would exceed the writer's own ceiling for the filament (nozzle and bed: PLA 235 and 70 C, PETG 260
and 90, ABS 280 and 110, TPU 245 and 65). The file then is not written and the job is flagged.

**It is uncalibrated, and at your own risk.** The start and end sequences are generic, nothing is
known about the printer except the bed size Almond has for it, and there is no pressure advance,
z offset, mesh levelling, wipe, or seam control. Read the file before printing. **Bambu Lab
printers** are printed from the 3MF in Bambu Studio: Almond does not write Bambu's
`.gcode.3mf`, and it never sends anything to any printer.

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
* The G-code is experimental (above). Printing is meant to be done from the STL or 3MF in the
  printer's own slicer.

## How it is built

`almond_mcp/manufacture/print_3d.py`: Rhino exports triangles (`extract_script`), the slicer is
numpy and shapely with no Rhino (`slice_job`), and Rhino adds the preview (`bake_script`). The
infill patterns are in `infill.py`. `plan()` lays out the print in order, layer by layer, with the
time of every move; the estimate, `timeline.py` (the viewer's file) and `gcode.py` all read that
one plan, so the viewer's clock, the estimate and the G-code agree.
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

* `tests/test_print_infill_gcode.py`: the line laid per area of every pattern, adaptive and
  lightning, the patterns' movement with z, the timeline (in time order, ending at the estimate,
  thinning that keeps path ends), the G-code read back for both flavours and a set of tampered
  files it must refuse; `tests/test_print_viewer.py` and `tests/print_viewer.test.mjs`: the page's
  reading of an engine-written timeline, the pieces the panel sends, the limits shared by the
  bridge and the page, and the shaders;
* the viewer in a browser on 2026-12-12, at 420 and 300 px wide: a tube with an overhanging bar
  (140 layers, 82 thousand points, 0.9 MB) loaded through the same messages the panel sends,
  scrubbed, played, with the layer range, the three colour modes and the views;
* the Manufacture page of the Almond panel on 2026-12-08: in a browser, with the replies Rhino
  would send (progress, a real engine result, an error with flagged parts, a cancelled run, a
  malformed reply), at the panel's widths down to 282 px; and its Rhino side (switching preview
  layers, removing a result with hidden and locked objects, the reply cut down for the page) in a
  windowless Rhino 8.

Not yet tried: `AlmondPrint3D` typed in a Rhino window (the option prompt, now with `GCode`), the
Manufacture page clicked inside a Rhino window (picking the objects from the page), the viewer
inside the panel's WebView2 with a timeline sent by the bridge, "Show in Rhino up to this layer"
in a Rhino window, the estimate against Bambu Studio's for the same model, and any of the G-code
on a real printer.
