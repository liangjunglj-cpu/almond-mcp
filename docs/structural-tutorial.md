# Almond in Rhino: the Structure workspace

> **Stable since 0.8.0** (the native engine). Its verdicts are design-stage checks, not certification or
> code compliance. The Karamba route (`engine="karamba"`, shells) is still **(BETA)**, under test.
> Status per feature: [simulation-stable-readiness.md](simulation-stable-readiness.md).

This tutorial shows how to check a structure inside Rhino 8 with Almond. You draw the frame, set the loads, run the analysis, and read where it bends, how hard each member works and whether it could buckle. Change a size and check again in seconds.

It covers the Rhino panel. Every step can also be driven by Claude or another MCP client (see [Use it from Claude](#use-it-from-claude)).

**Time for a first check:** about five minutes.
**Engine:** built in. Karamba3D is optional and needs its own licence.
**Basis:** EN 1990 load combinations and EN 1993-1-1 steel member checks, with the Eurocode recommended values by default (see [Design codes](design-codes.md)).

The screenshots show the A07 apartment mezzanine from the generated model library.

---

## Tutorial model

**Place tutorial model** at the top of the Structure workspace (or the `place_simulation_tutorial` MCP
tool with `part="structure"`) draws a 6 x 4 m single-bay frame beside your model on
`Almond Tutorial::Structure` layers: four columns and four beams as line axes, each with its section as
`almond:section` user text (beams `box 100x200x6`, columns `box 150x150x8`), a point at each column base,
numbered dots for members, supports, loads and how to run, and a notes block that explains each number.
Select the members and the support points, then **Use Rhino selection** and **Run native analysis**. With
the default 10 kN plus a 2.0 + 1.0 kN/m² floor load (Loads tab, **Floor loads and model loads**) it passes;
delete the `almond:section` text and the default CHS 114.3 × 4 fails (72 mm, 303 %).

Advanced options sit in collapsed sections on each tab (Section, Floor loads and model loads, Joints and
support locations, Combinations, stability and deflection): the defaults suit a first check.

## 0. Install

1. In Rhino 8, run `_PackageManager`, search **almondbridge** and install it. For a pre-release, tick **Include pre-releases** first.
2. Install uv once: `winget install astral-sh.uv`. The panel's native engine runs through it, as the MCP server does.
3. Restart Rhino.

The [Rhino quickstart](rhino-archive-quickstart.md) has the full install, including the optional MCP setup for Claude.

## 1. Draw the structure as lines

Almond analyses **centre lines**: one curve for each beam and each column, meeting at the joints. Keep them on their own layer.

| What you draw | What Almond does with it |
|---|---|
| Curves (lines, polylines, arcs) | Members. Crossing curves are split at every crossing, so a continuous arch or beam drawn as one curve becomes several members. |
| Rhino **point** objects | Supports. Without points, the lowest nodes become the supports. |
| Thin solids, surfaces, meshes | Shells (Karamba3D only). |
| Prismatic solids (columns and beams drawn as boxes or extrusions, at least 3× longer than wide) | Their centre line, with a solid rectangular section taken from the solid. |
| Any other solid (a truss modelled with its openings, a block) | Skipped, with a warning. Draw its centre lines instead. |

**Sections.** A curve gets the section inferred from its geometry, or the default steel tube CHS 114.3 × 4. To set it yourself, give the curve a user text (Properties ▸ Attribute User Text):

| Key | Value | Example |
|---|---|---|
| `almond:section` | `rect W x D`, `box W x D x t` or `chs D x t`, in mm unless a unit follows | `rect 300x640`, `rect 30x64 cm`, `chs 219.1x8` |
| `almond:release` | `pinned`, `pinned_start`, `pinned_end` or `rigid`; `bar` (a pin-jointed truss bar) or `hinged` (pinned in its vertical plane, continuous in plan) | `pinned` for a simply supported beam |
| `almond:load` | `G` (permanent) or `Q` (variable) and a load in world X Y Z: in kN/m along the curve, or in kN after `start` or `end`. Separate several with `;`. Added to the panel's total load; Almond's own engine only | `Q 0 0 -12`, `G 0 0 -5; Q end 0 0 -15` |

The panel's **Override beam section** sets one tube size for every member and takes precedence over both.

**Size limit.** One study takes at most **1,000 selected objects**; the solver also refuses a model too large for its memory and says by how much. For a big frame, draw arches, ties and beam lines as continuous curves rather than one curve per segment. For example, a 32 m concrete hall drawn as 84 continuous curves became 217 members.

## 2. Open the Structure workspace

Type `AlmondStructure` in Rhino's command line, or run `Almond` and click **Structure**. The panel opens beside the viewport, on the **Model** tab, and checks its engines. Wait for **Native engine ready** under the engine choice.

Leave **Engine** on **Almond native · built in**. Choose Karamba3D only for shells and surfaces.

![Rhino with the Almond panel docked on the right, showing Structural Validation](images/tutorial/open.jpg)

## 3. Capture the frame

1. Select the structural curves in Rhino, plus any support points.
2. On the **Model** tab, click **Use Rhino selection ↗**.

The line under the button confirms what it took (or, in red, why it could not), for example `29 objects · 20 beams · 0 shells · Millimeters`, and draws a small diagram of the frame under **The model**, further down the tab. If you edit the geometry later, capture it again: results never follow later edits.

## 4. Work through the tabs

The workspace is split into five tabs. **Run** and its status line stay in view below them, so you can run from any tab; the results open on the **Results** tab.

**Before you run.** Above Run, four chips show what a run needs: **Engine**, **Structure**, **Loads** and **Supports**. A green tick is ready; an amber triangle needs input, and the same tab shows a **!**. Click a chip to open its tab. Run stays disabled until all four are green.

**Status line.** Under Run, one line says what the panel is doing, with an icon and colour:

| Icon | Means |
|---|---|
| Blue spinner | Working: checking engines, capturing, solving |
| Green tick | Done: engines ready, selection captured, within the configured checks |
| Amber triangle | Needs attention: inputs changed (rerun), or an indicative result for concrete, timber or aluminium |
| Red cross | An error or a failed check, with a **How to fix** line under it |

| Tab | Setting | Start with | What it means |
|---|---|---|---|
| **Model** | Use Rhino selection | | Captures the selected curves and support points (step 3). |
| | Structure | Frame | *Beam* for a single member, *Truss assembly* for trusses. |
| | Material | Steel / S235 | S355, Concrete C30/37, Wood C24 and Aluminium are also listed. Concrete, timber and aluminium give **indicative** results (see [Limits](#7-know-the-limits)). |
| | Override beam section / CHS | Off, or e.g. 219.1 × 8 | One tube for every member, in mm. Below it, the model diagram previews members, supports and loads. |
| **Loads** | Total imposed load | 0 kN | One extra load shared over the free nodes. Use 0 when you give floor loads. |
| | Floor imposed load, build-up | 2.0 and 1.0 kN/m² | People and furniture (Q); the floor's own weight (G). |
| | Include self-weight | On | The members' own weight. |
| | Loads from placed Almond models | Off | Adds the real weight of placed library items, such as a filled bath. |
| **Supports** | Restraint | Pinned | The cautious choice; *Fixed* also restrains rotation. |
| | Connections | Rigid joints | *Simple · pinned beam ends* for typical bolted steel or timber. |
| | Support locations | Points, else lowest nodes | *Require selected points* refuses a model without support points. |
| **Code** | Design code, ULS expression | Eurocode, code default | A National Annex profile you added, or *Off* for unfactored comparisons. |
| | Stability | αcr, sway imperfection, P-Δ | *Off · first order* only for comparisons. |
| | Deflection span, limit | Blank: each member's own span between its supports, span/250 | One span to check every member against, or a stricter limit such as 300. |
| | Steel tubes | Cold-formed · EN 10219 | *Hot-finished* only when the tubes are specified as EN 10210. |
| **Results** | Viewport overlay | Deflected shape · utilization | Or *First buckling mode*. |

The **Code** tab's defaults suit a first check. When anything on it differs from the default, the tab shows a red dot and its first line names the change (*Changed: limit L/300*). The **Results** tab shows a dot when its numbers are out of date and need a rerun.

<img src="images/tutorial/panel-code.jpg" alt="The setup with Eurocode, floor loads 2.0 and 1.0, pinned restraint and rigid joints" width="300"> <img src="images/tutorial/panel-lower.jpg" alt="Lower part of the setup: deflection span, overlay, tube size and the frame diagram" width="300">

## 5. Run and read

Click **Run native analysis ↗**. After a few seconds (the very first run downloads the engine and takes longer):

- **In the viewport**, the frame is drawn bent, exaggerated so you can see it, and coloured by how hard each member works: blue is comfortable, yellow is close, red is overloaded. A card at the top shows the verdict.
- **In the panel**, the results appear.

![A passing frame drawn bent in blue and green with a PASS card](images/tutorial/result-pass.jpg)

| Result | How to read it |
|---|---|
| Verdict | *Within configured checks* (green), *Configured checks exceeded* (red), or *Indicative only* (amber) for concrete, timber and aluminium. |
| Maximum deflection | How far the structure sags, against the limit; L/250 means the span divided by 250. |
| Maximum utilization | How hard the weakest member works. Under 100% passes. Steel members are checked to EN 1993-1-1: cross-section, flexural buckling with the Annex B interaction factors, and the section class. |
| Stability · αcr | How many times the loads could grow before the frame buckles. Above 10 is comfortable; between 1 and 10 the analysis turns second-order on its own; 1 or less is unstable and fails. |
| Facts, warnings | The code, loads, joints and solver that were used. Read the warnings before trusting a pass. |

<img src="images/tutorial/panel-results.jpg" alt="Panel results: Configured checks exceeded, deflection, utilization and alpha cr" width="300">

Under the results:
- **Select worst members** highlights the weakest members in Rhino.
- **Save analysis JSON** keeps a record of the run: inputs, settings, geometry snapshot, warnings and timestamp.
- **Open full results ↗** opens the Results panel (step 6).
- **Clear viewport overlay** removes the drawing.

**Iterate.** After any change, the panel marks the old results *rerun required*. Change one thing and run again. For example, on the A07 mezzanine, switching the joints to *Simple* turns a pass into a fail, and one tube size up passes again. Set the overlay to *First buckling mode* to see the shape it would buckle into.

<img src="images/tutorial/result-fail.jpg" alt="The same frame with simple joints failing" width="49%"> <img src="images/tutorial/buckling.jpg" alt="The first buckling mode with its alpha cr card" width="49%">

## 6. Every member: the Results panel

Click **Open full results ↗**, or type `AlmondResults`. The **Almond Results** panel opens as a tab beside the Almond panel and refreshes after every run. Both panels have their own icon in Rhino's panel strip: the red **a** for Almond, and the sheet with three bars for Almond Results.

<img src="images/tutorial/strip.png" alt="Rhino's panel strip with the Almond and Almond Results icons" width="30">

![The Almond Results panel docked beside the deflected frame](images/tutorial/results-docked.jpg)

| Tab | What it lists |
|---|---|
| Members | Every member's role, section, Class (EN 1993 Table 5.2), length and utilization, with the check and combination that govern. Also its forces (N, V, M, T), shear utilization V/V_pl,Rd ("· web" marks a web too slender for these checks), lateral-torsional buckling M/M_b,Rd with M_cr and χ_LT (I-sections; hover for the segment working), stress, slenderness λ̄ and χ, buckling length, the 6.61/6.62 terms, its own sag and L/δ, and its end releases. |
| Supports | The reactions at each support (Fx, Fy, Fz, Mx, My, Mz) for the combination you pick, with totals. |
| Combinations | Each combination's factors, largest deflection and utilization, and the stability details: αcr, sway imperfection φ per direction with its column count m, local bow imperfections (applied, or why not), P-Δ iterations. |
| Loads | The settings used, the floor bays (and how many span one way, over 2:1), and every placed model counted as a load. |
| Notes | The verdict, suggestions, warnings and assumptions. |

- **Sort** by clicking a column heading. The table opens with the hardest-working member first.
- **Filter** with the chips (*Failing*: over 100% or outside the checks, *80–100%*, *Columns*, *Beams*, *Braces*) or type a member name, section or layer.
- **Click a row** to select that member in Rhino.
- **Save CSV** writes the member table for a spreadsheet or calculation report.

<img src="images/tutorial/results-members.jpg" alt="The Members tab sorted by utilization" width="49%"> <img src="images/tutorial/results-combinations.jpg" alt="The Combinations tab with the stability details" width="49%">

## 7. Know the limits

- **A design-stage tool.** It sizes and compares options early. It does not replace a structural engineer's design and sign-off.
- **Steel is the checked case.** Concrete, timber and aluminium are **indicative**: forces, deflection and stability are computed, but their own codes (EN 1992, EN 1995, EN 1999) are not applied, so there is no capacity pass/fail. Excess deflection and instability still fail.
- **Gravity loads only.** Self-weight, floors, people, placed items, and the code's sway imperfection. Wind is not checked yet. Snow is entered by you as an area or total load.
- **Not yet covered:** torsion. Class 4 (slender) sections and webs slender enough to buckle in shear (h_w/t_w > 72ε) fail as "not covered" rather than pass unchecked. Shear (EN 1993 6.2.6, 6.2.8), member bow imperfections (5.3.2(6), in sway-sensitive frames) and lateral-torsional buckling of I-section beams (6.3.2) are checked.
- **I-section beams are assumed unrestrained between their joints.** If a deck or slab holds the top flange, set `lateral_restraint` to `continuous` so lateral-torsional buckling is not checked against a restraint that exists.
- **National Annexes.** Only the Eurocode recommended values ship. A practice can add its country's annex as a profile file (`%LOCALAPPDATA%\Almond\design-codes`); unchecked values are flagged. See [Design codes](design-codes.md).

## 8. Use it from Claude

With the MCP server registered (`uvx almond-mcp`), Claude can run the same engine on the objects you name or select:

- `validate_structure`: solve and check. Pass `detail=True` for the per-member and per-support tables. `design_code`, `fabrication`, `floor_load_kn_m2` and `asset_loads` match the panel settings.
- `visualize_structure`: draw the deflected shape or a buckling mode (`view="buckling"`) in the viewport.
- `list_structural_references`, `analyze_structural_reference`, `place_structural_reference`: twelve benchmarked typologies (Pratt truss, portal, arch, moment frame, braced tower, canopy, ...) solved here with their benchmark loads, or drawn in Rhino with the section, release and support user text already set, so a user's frame can be compared with a verified one.

A typical request: *"Check the frame on layer Structure with 2 kN/m² imposed and 1 kN/m² build-up, simple joints. If it fails, find the lightest CHS that passes."*

## 9. Troubleshooting

| You see | Do this |
|---|---|
| Native engine unavailable | Install uv (`winget install astral-sh.uv`), restart Rhino, then click **Check engines**. The first run downloads the engine. |
| Native engine unavailable: *invalid peer certificate* / *UnknownIssuer* | Security software or a proxy on your network inspects HTTPS, and uv does not trust it. From 0.7.0-rc.2 the panel tells uv to use the Windows certificates itself (0.8.0 sets both `UV_SYSTEM_CERTS` and the older `UV_NATIVE_TLS`). For older versions and for the MCP server, run once in PowerShell: `[Environment]::SetEnvironmentVariable('UV_SYSTEM_CERTS','1','User')` (older uv versions read `UV_NATIVE_TLS` instead), then restart Rhino and your MCP client. |
| Nothing captured | The structural layer is probably hidden. Show it, select the curves, and capture again. |
| "Select at most 1,000 structural objects per study" | Join segments into continuous curves (step 1), or check part of the structure. |
| "The model changed" | You edited the geometry after capturing. Click **Use Rhino selection** again. |
| Unstable or mechanism | Part of the frame can swing freely. Add supports, choose fixed restraints, or use rigid joints. |
| Solid skipped | It is neither a prismatic member nor a thin plate. Draw its centre lines. |
| A shell will not run | The native engine checks line members. Switch the engine to Karamba3D. |
| A section looks wrong | Check the curve's `almond:section` text; an unreadable value is listed under warnings and the default is used instead. |
