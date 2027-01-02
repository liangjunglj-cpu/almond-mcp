# Wind around buildings (live airflow study) (BETA)

> **(BETA)** Indicative design-stage results: where wind speeds up and where it is sheltered, for one wind
> direction at a time. Not a wind-comfort assessment and not a substitute for a wind-tunnel test or a
> certified CFD wind study.

Almond simulates the wind over a site in 3D: buildings and terrain from Rhino (or simple massing blocks),
wind speed and direction from a weather file or set by hand. The result is drawn live in every Rhino
viewport while the solver runs: a coloured plane at pedestrian height (1.5 m above the ground) with wind
arrows, refreshing a few times a second. The solver runs on the GPU outside Rhino's UI thread, so Rhino
stays responsive, and a run can be stopped at any time.

![Wind speed ratio at 1.5 m around five blocks, wind from the south-west at 6 m/s (preview, 17 s on a laptop GPU)](images/wind/demo-wind-ratio.png)

*Five massing blocks (60 m tower, podium, three slabs), wind from the south-west at 6 m/s (station wind,
suburban terrain), preview resolution: 3.3 m cells, 2.5 M cells, converged in 17 s. The windward corners
and the gaps between the blocks run up to 2.3 times the open-ground speed; the wake to the north-east is
sheltered.*

## Clean-room statement

Written from the published methods listed under References. No code was taken from ClimateStudio, Eddy3D,
Ladybug Tools / Butterfly, OpenFOAM, Palabos (AGPL), OpenLB (GPL), waLBerla (GPL) or FluidX3D (whose licence
forbids commercial use). They are named only to say what this is not.

## Tools

| Tool | What it does |
| --- | --- |
| `analyze_wind` | Run a study. Geometry: `geometry_guids` (empty = every visible object) plus `terrain_guids`, or `blocks=[{x, y, width, depth, height, rotation_deg}]` (metres) without Rhino. Wind: `speed` + `direction` (degrees from north the wind comes **from**), or `epw_path` + `wind_mode`. Returns a `job_id` at once (`background=True`); the live view updates meanwhile. |
| `stop_wind` | Stop a running study early. It is saved with the mean so far and marked as not converged. |
| `clear_wind_view` | Remove the live view (it never enters the document). |
| `wind_rose` | 16-sector rose from an EPW (hours, frequency, mean and 95th-percentile speed) and the case a study would use. |
| `get_environment_run` | Poll a job (`progress` shows the state, fraction and flow-throughs) or read a saved run. |
| `show_environment_result(run_id, metric="wind_ratio")` | Bake a finished run into the document (`wind_ratio` or `wind_speed`). |

From a shell: `almond-mcp wind` reads one JSON request on stdin and streams JSON lines (protocol 1):
`{"action": "devices" | "plan" | "rose" | "run", ...}`. A `{"step": "stop"}` line stops a run. With
`"stop_on_eof": true`, the end of stdin stops it too.

**Install:** the solver needs the `wind` extra (`numba`, `pyopencl`):
`uvx --from "almond-mcp[wind]" almond-mcp`. pyopencl uses the graphics driver's own OpenCL, so nothing
else needs installing on a PC with an NVIDIA, AMD or Intel GPU. Without a GPU it falls back to the CPU
(numba), with smaller presets.

### In the Almond panel

Run `AlmondWind` in Rhino, or open **Wind (BETA)** from the panel's home or Environment page.

1. **The wind.** Choose a weather file (.epw) to see the wind rose and take the most frequent or the strongest
   wind from it, or set direction and speed by hand. The weather file is shared with the Environment workspace.
2. **The buildings.** Everything visible, or only the selection. Objects on a layer named terrain or ground, or
   marked with *Use selection as ground*, are ground. *Check the site* shows the building count, cell size, graphics
   card and run time without running anything. The layer "Ground Floor" is part of a building, not ground; every result
   lists what counted as ground.
3. **Run.** The flow is drawn in the viewport while it is solved. *Stop* keeps the average so far and marks it
   provisional. The result can be added to the model as one undoable step; until then the model is not changed.

Direction, height and space around the site are under *Advanced*. North is the north of Rhino's Sun panel. A release
panel starts the solver with `uvx --from "almond-mcp[wind]==<version>" almond-mcp wind`, so the first run downloads
the wind packages.

### Inputs

- **reference**: `station` (default) means the speed is a weather-file or met-mast speed at
  `reference_height` in open terrain (z0 = 0.03 m). It is carried to the site's roughness through a 60 m
  blending height (Wieringa). `site` means the speed is the site's own at that height.
- **terrain**: site roughness, an EN 1991-1-4 category: 0 (sea, z0 = 0.003 m), I (0.01), II (0.05),
  III (suburb, 0.3, the default), IV (city centre, 1.0), or z0 in metres.
- **wind_mode** (with `epw_path`): `prevailing` (most frequent direction at its mean speed), `strong`
  (direction with the highest 95th-percentile speed, at that speed) or `annual_mean`.
- **resolution**: `preview`, `standard` or `fine`. Cell counts are 2.5 M / 10 M / 22 M on a GPU and
  0.4 M / 1.2 M / 2.5 M on the CPU, capped by the GPU's memory.
- **margins**: `compact` (default; 3H upstream, 8H downstream, 3H lateral, 4H above, H = tallest
  building) or `guideline` (5H / 15H / 5H / 6H, as in COST 732 and the AIJ guidelines).
- **display**: `ratio` (default) or `speed`.

### Outputs

- `wind_ratio` is the mean speed at 1.5 m divided by the undisturbed approach-flow speed at the same
  height. Above 1 is windier than open ground (corners, gaps, downwash); below 1 is sheltered (wakes).
- `wind_speed` is the mean speed in m/s at 1.5 m.
- `headline`: max and mean ratio; share of the plane above 1.0 and 1.2 and below 0.5; plane area.
- `confidence`: method, limits and warnings, worded for this run (see Limits).
- `images`: plan PNGs of both metrics.

## Method

**Solver.** Lattice Boltzmann method, D3Q19, single precision; populations stored as deviations from
the weights for accuracy. Fused pull-scheme stream-and-collide, one GPU thread per cell (OpenCL), or a
parallel numba loop on the CPU. The two backends run the same algorithm and agree to 2e-5 (tested).

- **Collision**: regularised BGK (Latt & Chopard 2006). It carries a first-moment correction so that
  the Guo forcing stays exact.
- **Forcing**: Guo, Zheng & Shi 2002.
- **Turbulence**: an eddy viscosity in the relaxation time, after Hou et al. 1996, with a mixing length
  l = κ(z + z0)·√(1 − z/H_top). The length is capped by κ × the distance to the nearest building and
  floored at a Smagorinsky length of 0.17 cells. This is an algebraic, RANS-type closure, so the run
  settles to a steady mean flow. Mean speeds are the aim; gusts are not predicted.
- **Boundary layer**:
  - log-law inlet profile;
  - ground stress from the log law on the first cell above rough ground (wall function);
  - a uniform driving force u*²/H_top that holds the profile in an empty domain (Richards & Hoxey 1993;
    Blocken et al. 2007).
- **Boundaries**:
  - velocity inlet with non-equilibrium extrapolation (Guo et al. 2002);
  - pressure outlet;
  - slip sides and lid;
  - bounce-back on buildings.
- **Geometry**: closed or open meshes are turned into cells by vertical ray parity. Terrain fills down to
  the domain floor and counts as rough ground; buildings count as smooth walls. An exact Euclidean
  distance transform gives the wall distance.
- **Wind direction**: the domain is turned so the wind blows along its long axis. The Rhino model is
  never moved; results are turned back into world coordinates.
- **Convergence**: averaging starts after one flow-through. The run stops when the plane mean changes
  by less than 1 % twice in a row (checked every quarter flow-through), or at 4 flow-throughs, a time
  limit, or a stop.
- **Live view**: the solver writes a frames folder under `%TEMP%\almond-wind\live\` (the 8 newest runs, and any still running
  are kept). The folder holds `grid.bin` (plane points), `frame.bin` (values and vectors), `status.json`
  and, for `blocks=` studies, `context.bin` (the massing, drawn light grey because it is not in the
  document). All are replaced atomically. Almondbridge's `WindView` display conduit polls the folder on a
  background timer and only asks Rhino to redraw when a new frame arrives. Bridges without the `wind_view`
  request get the same conduit source compiled through `execute`. The folder is in temp, not in Almond's
  data folder, on purpose. An MCP server started by a packaged app (Claude Desktop is one) writes to
  `%LOCALAPPDATA%` through a private copy that Rhino cannot read. The temp folder is shared.

**Tested in Rhino 8 (2026-12-13, almondbridge 0.8.0, so the `execute` fallback was used).** Five blocks
at standard resolution (10 M cells) converged in 49 s and streamed 193 frames to the viewport. Bridge
round-trips stayed at 87 ms median (126 ms max) during the solve, so Rhino's UI thread was free. Baking
with `show_environment_result` placed the plane at 1.5 m in the millimetre document, and
`clear_wind_view` removed the view.

![The live view in a Rhino perspective viewport: ratio plane, arrows, block massing, legend and progress line](images/wind/live-view-rhino.png)

## Validation (tests/test_wind.py, almond_mcp/environment/wind/validation.py)

| Case | Reference | Result |
| --- | --- | --- |
| Force-driven channel flow | Exact parabola | Max error 0.1 % (both backends) |
| Empty-site boundary layer, z0 = 0.3 m, 600 m fetch, 3 flow-throughs | Inlet profile must arrive unchanged (horizontal homogeneity, Blocken et al. 2007) | Within 1.9 % / 2.3 % / 2.4 % at inlet / middle / outlet |
| Schäfer–Turek 3D-1Z cylinder, Re = 20 | C_D = 6.05–6.25 | 6.46 (20 cells per D), 6.357 (30 cells per D); first-order extrapolation 6.15, inside the band |
| AIJ benchmark Case A: 1:1:2 building in a boundary layer, 60 pedestrian-level points at z = 0.125b, compact margins | Wind-tunnel data (Meng & Hibi 1998, AIJ) | See the table below |

AIJ Case A, mean speed at the measured points divided by U_H (the wind-tunnel speed at building height).
The inlet is a log-law fit to the measured profile. Hit rate: within 25 % or 0.05 U_H (VDI 3783-9 asks
for at least 0.66). The result changes little from 10 to 16 cells per width, so the remaining misses
come from the turbulence closure, not the grid.

| Cells per building width | Cell | Cells | Hit rate | FAC1.3 | R | Mean bias (U/U_H) | Run time (RTX 5070 Laptop) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 10 | 2.0 m at b = 20 m | 2.4 M | 0.83 | 0.82 | 0.94 | +0.008 | 13 s |
| 16 | 1.25 m | 9.8 M | 0.80 | 0.82 | 0.94 | +0.017 | 114 s |

The measurement file is not part of Almond. It is the AIJ's: download `CaseA(1_1_2).xls` from the AIJ
benchmark page and point `ALMOND_AIJ_CASE_A` at it, or save it as
`%LOCALAPPDATA%\Almond\wind\validation\CaseA_1_1_2.xls`. Then run
`ALMOND_WIND_SLOW=1 pytest tests/test_wind.py -k "aij or cylinder"`; those tests skip without a GPU or the file.

**Performance** on the development PC, measured:

- RTX 5070 Laptop (OpenCL): about 2,100 MLUPS (million cell updates per second) for the bare kernel,
  and 400–850 MLUPS inside a study with live frames;
- AMD Radeon 890M integrated GPU: about 350 MLUPS;
- 12-core CPU (numba): about 30 MLUPS.

A preview run of a three-block site (2.5 M cells, 2.45 m cells) converged in 34 s on the RTX 5070.

## Limits (read before trusting a number)

- **One case**: a single wind direction and speed, so this is not wind comfort. Lawson, NEN 8100 and
  similar criteria weight every direction by how often it blows. Run the main directions from
  `wind_rose` and compare. Studies started together run one after the other.
- **Mean flow only**: turbulence is modelled with an algebraic closure. Peak gusts, vortex shedding and
  the intermittent wake are not predicted. Mean speeds in the separated zones behind buildings and on
  the roof are the least reliable (in the AIJ comparison the misses sit in the wake and at the side
  corners).
- **Resolution**: the presets favour speed. At preview resolution the 1.5 m plane often lies inside the
  first cell above the ground, and the result says so. Its speed is then brought down from that cell's
  centre with the log law, so open ground still reads as 1. The AIJ guidelines ask for three or more cells
  below pedestrian height. That needs cells of 0.5 m or less, which `fine` reaches only on small sites.
- **Domain**: compact margins keep runs fast but can push blockage over 3 %, which is warned about. Use
  `margins="guideline"` for a final check.
- **Geometry**: buildings become blocks of cells (stair-stepped on curves and slopes) and smooth walls.
  Trees, hedges and porous screens are not modelled as porous: what is in the study is solid. A single surface
  with nothing under it (a canopy drawn as one face, a flat tree) is filled down to the ground, so give canopies a
  thickness and leave trees out.
- **Wind rose**: most stations report whole tens of degrees, so each value is shared between the sectors around it.
  Hours without a wind record are left out, not guessed. The strongest wind is taken from directions that blow at
  least 1 % of the time.
- **Weather**: EPW wind is a 10 m station reading. Its exposure is assumed to be open terrain
  (z0 = 0.03 m).

## Extending it

Each of these has one place, and `tests/test_wind_contract.py` fails when a list that depends on it is forgotten.

* **A new result** (gusts, a comfort class): one entry in `wind/metrics.py` and one in `studies.DISPLAY`. The live view,
  saved run, pictures, legend and drawing follow. Then offer its name in the tool, `WindPanel.Displays` and the page.
* **A new solver** (CUDA, Metal, a remote machine): the methods of `backends.Backend`, an entry in `backends.make` and a
  rule in `run.pick_backend`. `validation.py` checks its physics.
* **A new setting**: a parameter of `study.run_study`, read in `engine.run` (panel) and `tools.py` (AI apps).
* **Another viewer**: `frames.py` describes the live folder; anything that can read a file can draw it.

Several directions at once (wind comfort) should be a loop over `run_study` that combines saved runs, not a change to
the solver.

## References

- Latt, J. & Chopard, B. (2006). Lattice Boltzmann method with regularized pre-collision distribution
  functions. *Mathematics and Computers in Simulation* 72, 165–168.
- Guo, Z., Zheng, C. & Shi, B. (2002). Discrete lattice effects on the forcing term in the lattice
  Boltzmann method. *Physical Review E* 65, 046308.
- Guo, Z., Zheng, C. & Shi, B. (2002). Non-equilibrium extrapolation method for velocity and pressure
  boundary conditions in the lattice Boltzmann method. *Chinese Physics* 11, 366–374.
- Hou, S., Sterling, J., Chen, S. & Doolen, G. D. (1996). A lattice Boltzmann subgrid model for high
  Reynolds number flows. *Fields Institute Communications* 6, 151–166.
- Richards, P. J. & Hoxey, R. P. (1993). Appropriate boundary conditions for computational wind
  engineering models using the k-ε turbulence model. *J. Wind Eng. Ind. Aerodyn.* 46–47, 145–153.
- Blocken, B., Stathopoulos, T. & Carmeliet, J. (2007). CFD simulation of the atmospheric boundary
  layer: wall function problems. *Atmospheric Environment* 41, 238–252.
- Wieringa, J. (1986). Roughness-dependent geographical interpolation of surface wind speed averages.
  *Q. J. R. Meteorol. Soc.* 112, 867–889.
- Schäfer, M. & Turek, S. (1996). Benchmark computations of laminar flow around a cylinder. *Notes on
  Numerical Fluid Mechanics* 52, 547–566.
- Tominaga, Y. et al. (2008). AIJ guidelines for practical applications of CFD to pedestrian wind
  environment around buildings. *J. Wind Eng. Ind. Aerodyn.* 96, 1749–1761.
- Meng, Y. & Hibi, K. (1998). Turbulent measurements of the flow field around a high-rise building.
  *J. Wind Eng. Japan* 76, 55–64 (AIJ benchmark Case A data).
- VDI 3783 Part 9 (2017). Environmental meteorology: prognostic microscale wind field models,
  evaluation for flow around buildings and obstacles.
- Franke, J. et al. (2007). Best practice guideline for the CFD simulation of flows in the urban
  environment. COST Action 732.
- EN 1991-1-4:2005. Eurocode 1, Actions on structures, Part 1-4: Wind actions (terrain categories).
