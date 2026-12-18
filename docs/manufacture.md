# Manufacture: from the Rhino model to the workshop

Almond's Manufacture tools take what is selected in Rhino and prepare it for a machine. There
are two, and they work the same way.

| | Laser cut | 3D print |
| --- | --- | --- |
| Takes | closed solids (polysurfaces, extrusions) | solids, surfaces, SubDs, meshes, blocks |
| Settings | material type, sheet thickness and size, scale, spacing, kerf | printer, filament, layer height, walls, infill, supports, brim, scale |
| Makes | labelled, nested sheets as DXF and SVG | STL and 3MF, and a sliced preview with time and filament |
| In Rhino | `ALMOND-LASER::*` layers: sheets and a 3D copy of the cut boards | `ALMOND-PRINT::*` layers: the printed body, layer lines, supports, tool paths, the bed |
| Rhino command | `AlmondLaserCut` | `AlmondPrint3D` |
| Assistant tool | `prepare_laser_cut` | `prepare_3d_print` |
| Guide | `docs/laser-cut.md` | `docs/3d-print.md` |

`AlmondManufacture` opens the Manufacture workspace of the Almond panel, described below. In a
macro, `-AlmondManufacture` asks which of the two commands to run on the selection.

## In the Almond panel

The panel's fourth workspace (**Make** in its header, card 04 on its first page) holds both tools,
one tab each. The usual settings are on the page, the rest folded under "More settings"; the page
remembers them while Rhino stays open. The button at the foot of the page asks for the objects in Rhino (or takes
what is already selected), runs the tool, and shows the result on the page:

* **Laser cut**: parts, pieces and sheets, a map of each sheet with the parts tinted by storey or
  material and a legend, a table of the sheets, the material used and the offcut, the laser
  settings to start from, and what was flagged and decided. The folder also holds `cut_list.html`
  to print, with a label for each sheet.
* **3D print**: time, filament, layers and size, a table of the line types with their colours,
  and check boxes that switch the parts of the preview (body, layer lines, supports, tool paths,
  bed) on and off in Rhino.

Both results have **Open the folder** (the files of that run) and **Remove from Rhino** (the
objects and layers the tool added, also hidden or locked ones; the files stay, and Undo brings
the objects back). Progress is shown on the page and in the command history, and Esc in Rhino
cancels a run.

The page is the same engine with the same settings as the commands; it adds nothing of its own.

What they share:

* **The model is never changed.** The result is added beside it on its own layers, tagged with
  user strings, and one Undo removes it.
* **Scale is a setting.** A building drawn at full size is made at 1:50 by passing `Scale=50`;
  output files are always in millimetres at the size made, whatever the document's units.
* **A second run replaces the first**, also when its objects have been hidden, locked or their
  layers switched off, and removes the layers it no longer uses.
* **Every decision is reported** (`decisions`), and what cannot be made is flagged with what to
  change in the model (`flags`).
* **The settings of the last run come back** as the command's defaults.
* **No machine is driven.** The laser files go to the cutter's own software. The print files go
  to the printer's slicer: Almond's slicer is for seeing and estimating. It writes G-code for
  Marlin and Klipper printers only when asked, marked experimental and uncalibrated, and never
  sends anything to a printer (`docs/3d-print.md`).

## How it is built

`almond_mcp/manufacture/` holds one module per process (`laser_cut.py`, `print_3d.py`). Each is
pure Python (numpy and shapely) around three steps: a C# script that reads the selection out of
Rhino, the preparation itself with no Rhino, and a C# script that adds the result to the document.
`run(execute, ...)` in each module is the whole job against anything that can run those scripts.

There are two such runners:

* the MCP tools send the scripts through the bridge;
* the Rhino commands (`RhinoAlmondBridge/LaserCutCommand.cs`, `Print3DCommand.cs`) need no MCP
  client. `ManufactureEngine.cs` starts `uvx almond-mcp@<the plug-in's version> laser` or `print`
  (or `ALMOND_SOLVER_COMMAND` in a development checkout) and the two talk in JSON lines on the
  process's stdin and stdout (`manufacture.serve`): one request in, each script to run handed back
  and answered with one line, then the reply. `ManufactureJob` (in `ManufactureCommand.cs`) runs
  the scripts, keeps the whole job in one undo record, and pumps Rhino's message loop while it
  waits, so that the first run, which downloads the engine, does not freeze Rhino.

The panel's page (`almond_mcp/library_ui/manufacture.js`, `manufacture-view.mjs`, the
`manufacture-page` section of `index.html`) sends a request to the plug-in the way the other
workspaces do, as a navigation the panel intercepts. `ManufacturePanel.cs` checks every setting
against the same lists and limits as the engine and builds the request; what the page did not
send is left at the engine's default, and the page cannot name a folder or an object.
`ManufactureWorkspace.cs` runs the job in a command (one Undo), through the same
`ManufactureJob.Run`, and sends the page a reply cut down to what it shows: no file paths and no
object list. `tests/test_manufacture_panel.py` holds the page, the plug-in and the engines to the
same choices, limits and defaults.

A new process is one more module with a `run` and a `main`, a subcommand in `almond_mcp/cli.py`,
an MCP tool in `server.py`, a command that hands its request to `ManufactureJob.Run`, and a tab
on the panel's page with its settings in `ManufacturePanel.cs`.

A development build of the plug-in needs the engine from the same checkout: start Rhino with
`ALMOND_SOLVER_COMMAND` set to `"<venv>\Scripts\python.exe" -P -m almond_mcp`. `-P` matters: Rhino
inherits the folder it was started from, and without it Python would import an `almond_mcp` found
there instead of the one installed in that environment.
