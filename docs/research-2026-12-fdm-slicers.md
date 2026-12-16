# Research: FDM slicers, and what Almond's 3D-print preview takes from them (December 2026)

The request was a Bambu-Studio-like slicer inside Rhino: take any polysurface or mesh, adjust
slicer settings, and preview the print with time, supports and layer lines. This note records
what was read, what it means for Almond, and where each number in
`almond_mcp/manufacture/print_3d.py` comes from.

Source tags: **[O]** vendor or specification document, **[C]** community or third-party page,
**[D]** derived here from cited figures. Web research only. The Bambu wiki and store pages refused
direct fetches, so facts from them come from search-result summaries and are lower confidence.

## 1. The decision: Almond's own slicer, written from public documentation

Every mainstream slicer engine is AGPL-3.0:

* Slic3r, then PrusaSlicer, then Bambu Studio, then OrcaSlicer are one lineage, all AGPL-3.0. The
  Bambu Studio README states that using any part of it requires releasing under the same licence.
  [O] <https://raw.githubusercontent.com/bambulab/BambuStudio/master/README.md>,
  <https://raw.githubusercontent.com/SoftFever/OrcaSlicer/main/README.md>
* CuraEngine is AGPL-3.0; the Cura front end is LGPL-3.0.
  [O] <https://raw.githubusercontent.com/Ultimaker/CuraEngine/main/README.md>

Almond is MIT. Per the FSF's GPL FAQ (general information, not legal advice)
[O] <https://www.gnu.org/licenses/gpl-faq.html>:

* copying slicer code, or linking to it, would put the whole of Almond under the AGPL;
* starting the user's own separately installed slicer as a separate program, with files and
  command-line arguments, is normally aggregation and is allowed; bundling its binaries is not free of duties.

So "reverse engineer" was done the only way that keeps Almond's licence: **no slicer source code,
profile JSON or binary was opened, copied or linked.** The engine is a clean-room implementation
of the publicly documented *behaviour* (what a wall, a shell, a support and a time estimate are),
with default numbers taken from published guides. Two consequences follow, both deliberate:

* Almond's numbers are estimates, and a print is meant to be sliced in the printer's own software
  from Almond's STL or 3MF. (Amended 2026-12-12: Almond can now also write **experimental**
  G-code for Marlin and Klipper printers, off by default, from its own tool paths and the public
  G-code references of those firmwares; still no slicer code. No Bambu `.gcode.3mf`, nothing is
  sent to a printer. See `docs/3d-print.md`.)
* Handing the model to an installed Bambu Studio as a separate process is possible later (section 6)
  and would give that slicer's exact time, but its command line is reported unreliable with
  external presets, so it is not what the feature rests on.

## 2. How a slicer works, and what Almond does at each stage

| Stage | Documented behaviour | Almond |
| --- | --- | --- |
| Perimeters | Classic: constant-width lines offset from the contour. Arachne varies the width to fill thin features. [O] <https://help.prusa3d.com/article/arachne-perimeter-generator_352769> | Classic. Features under one line are dropped and flagged. |
| Top and bottom shells | A layer count, raised to reach a minimum thickness; the surface pattern only on the outermost layer, internal solid infill beneath. [O] <https://github.com/OrcaSlicer/OrcaSlicer/wiki/strength_settings_top_bottom_shells> | The same. How the regions are found from neighbouring layers is not in public docs; Almond intersects the outlines of the layers above and below, the standard method. |
| Supports | Normal supports project straight down; tree supports branch. A threshold angle decides what is an overhang. [O] <https://github.com/OrcaSlicer/OrcaSlicer/wiki/support_settings_support> | Normal supports, everywhere or from the bed only, and tree supports by Almond's own rules: the docs name the tree settings (branch angle, distance, diameter, taper) and say that branches merge and avoid the model, but give no values and no method. [O] <https://github.com/OrcaSlicer/OrcaSlicer/wiki/support_settings_tree> |
| Bridges and flow | A bridge is a round thread of nozzle diameter. A line's cross-section is a rectangle with round ends: A = h(w - h) + pi (h/2)^2. [O] <https://manual.slic3r.org/advanced/flow-math> | Both, as given. |
| Time | A trapezoid per move (accelerate, cruise, slow down) with a junction speed at corners. [O] <https://www.klipper3d.org/Kinematics.html> | The trapezoid per segment, a corner speed that falls with the sharpness of the turn, a flow limit, travel, retraction, a minimum layer time and a fixed start-up time. |
| Seam, ironing, arc fitting, elephant-foot compensation, mesh repair | Documented per setting in the OrcaSlicer wiki. | Not done. |

Cross-check of the flow formula [D]: at w 0.45 and h 0.2 the section is 0.0814 mm2, and a
21 mm3/s limit gives 258 mm/s, which matches a guide's statement that the A1's inner walls are
capped at 258 mm/s.

## 3. Defaults: the stock "0.20mm Standard" profile for a 0.4 mm nozzle

No official table of the profile was found. The values below are from one community guide to the
A1 preset in Bambu Studio 2.9.1. [C] <https://e-leora.com/guides/bambu-studio-settings>

| Group | Values | In Almond |
| --- | --- | --- |
| Layers | 0.2 mm, first layer 0.2 mm | yes |
| Line widths | outer wall 0.42, inner wall 0.45, sparse infill 0.45, internal solid 0.42, top surface 0.42, support 0.42, first layer 0.5 | yes, scaled with the nozzle |
| Strength | 2 walls, 5 top layers (at least 1.0 mm), 3 bottom layers, 15 percent grid infill | yes |
| Speed, mm/s | first layer 50, first-layer infill 105, outer wall 200, inner wall 300, sparse infill 270, internal solid 250, top surface 200, bridge 50, support 150, support interface 80, travel 700 | yes, except travel 500 (the A1's stated top speed) |
| Acceleration, mm/s2 | normal 6000, outer wall 5000, top surface 2000, first layer 500, travel 10000 | yes; 10000 normal for P1S, X1C, P2S, H2S and H2D, a figure seen only in a search summary |
| Support | off by default; threshold 30 degrees; Z distance 0.2; XY distance 0.35; base spacing 2.5; 2 interface layers at 0.5 spacing | yes, but **on** by default, because an architectural model with an overhang is the common case and the preview should show what it needs |
| Brim | auto, 5 mm | auto by Almond's own rule of thumb |

Vendor confirmation exists for only two of these: the 0.42 and 0.45 mm wall widths, and the
30 degree threshold. [O] <https://wiki.bambulab.com/en/filament/petg>,
<https://wiki.bambulab.com/en/software/bambu-studio/support>. Bottom layers for thinner profiles
(7 at 0.08 mm, 5 at 0.12, 4 at 0.16) are from the same guide and a forum thread.
[C] <https://forum.bambulab.com/t/bambu-studio-process-profiles-explanation/59945>

## 4. Filaments

| Filament | Nozzle / bed C | Flow limit mm3/s | Density g/cm3 | Source |
| --- | --- | --- | --- | --- |
| PLA | 220 / 55 | 21 | 1.24 | preset [C] <https://bambureviews.com/posts/bambu-filament-settings-guide/>; density [O] PLA Basic data sheet |
| PETG | 240 / 70 | 18 (A1) to 21 | 1.27 (typical for PETG; not found for the preset) | [C] same guide |
| ABS | 265 / 90 | 16 | 1.05 (typical for ABS; not found for the preset) | [C] same guide |
| TPU 95A | 230 / 35 | 12 | 1.22 | [C] same guide |

The PLA preset's density may be nearer 1.26 than the data sheet's 1.24: one published project
reports 3357.67 mm of filament as 10.18 g. [D] from
<https://nozzlenotes.com/articles/software/bambu-studio-export-and-3mf>

## 5. Printers

| Printer | Build volume mm | Source |
| --- | --- | --- |
| A1 mini | 180 x 180 x 180 | [O, summary] vendor specification page |
| A1 | 256 x 256 x 256 | [O] A1 specification sheet |
| P1S, X1 Carbon | 256 x 256 x 256 | [O] vendor pages, X1 quick-start guide |
| P2S | 256 x 256 x 256 | [O] <https://wiki.bambulab.com/en/p2s/manual/p2s-faq> |
| H2S | 340 x 320 x 340 | [O] <https://bambulab.com/en-gb/h2s> |
| H2D | 325 x 320 x 325 with one nozzle | [O] <https://eu.store.bambulab.com/products/h2d> |

Sources disagree on the newest models; check before adding more.

## 6. Handing off to the real slicer

* Bambu Studio has a command line: `--slice <plate>`, `--export-3mf <file>`,
  `--load-settings "machine.json;process.json"`, `--load-filaments`, `--outputdir`, `--arrange`,
  `--orient`. Settings files must be complete configurations.
  [O] <https://github.com/bambulab/BambuStudio/wiki/Command-Line-Usage>
* Community reports say external presets often fail to apply and that some Windows runs give no
  output. [C] <https://forum.bambulab.com/t/cli-cannot-apply-external-presets/197842>
* Bambu Studio opens STL and 3MF. A 3MF from another program loads as geometry only, which is all
  Almond needs. [O, summary] <https://wiki.bambulab.com/en/software/bambu-studio/studio-quick-start>
* 3MF core: a ZIP whose required part is the 3D model, root `<model unit="millimeter">`, objects as
  vertices and triangles, and a build list.
  [O] <https://github.com/3MFConsortium/spec_core/blob/master/3MF%20Core%20Specification.md>.
  Almond writes exactly that.

## 7. The preview

* Slicers colour the preview by line type and list time, length and weight per type.
  [O, summary] <https://wiki.bambulab.com/en/software/bambu-studio/view-slicing-information>;
  [O] <https://help.prusa3d.com/article/prusaslicer-g-code-viewer_193152>
* The line-type names (outer wall, inner wall, sparse infill, internal solid infill, top surface,
  bottom surface, bridge, support, support interface, brim) are the common vocabulary; several
  were seen as `; FEATURE:` comments in a published G-code sample.
  [C] <https://gist.github.com/andrewchumchal/d84925920bcdd889acfa0299e6d1e68f>
* The legend's colours are not in any public document, so Almond's palette is its own.

## 8. Rules of thumb used in the time model

| Rule | Value | Source |
| --- | --- | --- |
| Fixed start-up time | 6.5 min | [D] total minus model time in two published samples was 6 to 7 min |
| Minimum layer time | 6 s for PLA | [C] the profile guide |
| Retraction | 0.8 mm at 30 mm/s, about 0.03 s each way | [C]; data sheet range 0.6 to 1.0 mm at 20 to 40 mm/s [O] |
| No retraction across infill | on | the documented "reduce infill retraction" behaviour |
| Estimates that ignore acceleration | 1.3 to 2 times too short | [C] forum reports; the reason Almond times every segment with acceleration |

The estimate has **not** been calibrated against Bambu Studio or a real print. Doing so on a few
models is the obvious next step before anyone plans around the times.

## 9. Prior art

| Project | Licence | What it is |
| --- | --- | --- |
| compas_slicer | MIT | Python slicing with a Grasshopper viewer <https://pypi.org/project/compas-slicer/> |
| mandoline-py | BSD-2-Clause | a pure-Python STL-to-G-code slicer <https://github.com/revarbat/mandoline-py> |
| Kiri:Moto | MIT | a browser slicer <https://github.com/GridSpace/grid-apps> |
| FullControl | GPLv3 | explicit tool-path design, not a slicer |
| Slicelab Tools (Rhino) | AGPL-3.0 | avoided |

None of their code was read or used. Almond's engine uses numpy, shapely and contourpy, which it
already depends on.

## 10. What a fuller "slicer in Rhino" would still need

In rough order of value for architecture models: calibration of the time model;
automatic orientation and arrangement on the plate; variable-width walls for thin features; a
Manufacture tab in the Almond panel with a layer slider; an optional hand-off that runs the
installed slicer and reads back its time.
