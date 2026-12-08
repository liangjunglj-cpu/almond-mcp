# Clean, Make2D-ready blocks for the Almond library (research + test runs, 2026-11-26)

Goal: take Almond's library models beyond embedded metadata, to native Rhino
blocks with clean topology that give clean Make2D linework.

## 1. The target

What commercial Rhino block packs advertise, from their public product pages:
native, editable geometry (polysurfaces, SubDs) at real-world scale, a consistent
level of detail, and Make2D that works from any angle. How such packs are built
(layers, naming, insertion points, nesting, attributes) is not published.
Everything below is general Rhino practice that was tested here, and no
commercial file was opened or copied.

## 2. Why imported/generated assets draw badly

Baseline from four Almond generated assets imported into Rhino 8 (SR 8.34):

| asset | faces | vertices | disjoint pieces | naked edges |
| --- | --- | --- | --- | --- |
| dining table | 4,347 | 9,868 | 9 | 35 |
| dining chair | 4,295 | 10,551 | 12 | 104 (5 non-manifold) |
| 3-seat sofa | 4,087 | 11,685 | 14 | 137 |
| bent-plywood lounge chair | 79,999 | 40,942 | 142 | 3,358 |

Three separate defects produce Make2D clutter, and each has its own fix:

1. **UV-seam splits.** A welded triangle mesh has about 0.5 vertices per face; these
   have about 2.3, because every texture seam splits vertices. Rhino's
   hidden-line engine draws every unwelded edge as a `NonSilhouetteCrease`.
   On the table's axon view, 953 of the 1,039 segments are this kind.
2. **Faceting.** Flat parts come out as wavy triangle fans, so even true
   silhouettes are polylines that wobble. Tangent and crease edges break into
   short pieces (234 segments under 2 mm across the table's four views).
3. **Fragments without structure.** Parts are loose shells, not closed solids,
   and the file doesn't say which shell is a leg and which is the top. Freeform
   models break further: the lounge chair is 142 shells, which become dotted
   specks in Make2D.

## 3. How clean blocks are built (the practice)

- **Native primitives per part**: boxes, extrusions, swept or lofted
  polysurfaces, made as closed solids with coplanar faces merged. Each true
  edge is one exact NURBS edge, so Make2D emits one line per edge.
- **SubD for soft parts** such as cushions and shells, with creases only where a
  drawn line is wanted. Make2D sees a smooth limit surface and draws a smooth silhouette.
- **Meshes only where nothing else is practical** (people, plants). Even then
  they are welded, without seams, and lightweight.
- **Rounded edges as fillets, not facets**, with tangent edges hidden in Make2D.
- **Block hygiene**: insertion point at a meaningful anchor (bottom-centre),
  sub-layers per part or material, repeated parts as nested blocks, consistent LOD.
- **Make2D checked from several views** (plan, elevations, axon) as a QA step.

## 4. Test runs

Scripts: [`examples/clean_blocks/`](../examples/clean_blocks/). They run C#
through the Almond bridge with `run_cs.py`; the raw JSON is in
`examples/clean_blocks/results/`. Make2D ran through RhinoCommon
`HiddenLineDrawing`, the engine behind the Make2D command, with
hidden and tangent lines off, in four views: top, front, right and axon.

Variants:

- **BASELINE**: the library GLB as imported.
- **WELDED**: the same triangles, with UV coordinates dropped, identical vertices
  combined, and a weld at a 30° crease angle (automatic, about 50 ms).
- **REBUILT**: native geometry fitted per disjoint part, using a minimum-volume
  oriented box search per part. Table and chair become boxes, the sofa becomes
  filleted boxes, and the lounge chair goes through QuadRemesh to SubD.

### Make2D results

| asset | variant | visible segments (top/front/right/axon) | joined curves | < 2 mm bits | Make2D time, 4 views |
| --- | --- | --- | --- | --- | --- |
| table | baseline | 810 / 489 / 576 / 1,039 | 881 | 234 | 9.6 s |
| table | welded | 56 / 278 / 396 / 79 | 290 | 133 | 3.5 s |
| table | **rebuilt** | **4 / 17 / 19 / 34** | **20** | **3** | 2.1 s |
| chair | baseline | 576 / 812 / 521 / 929 | 956 | 506 | 9.0 s |
| chair | welded | 205 / 268 / 242 / 140 | 312 | 212 | 2.8 s |
| chair | **rebuilt** | **33 / 61 / 28 / 74** | **63** | **14** | 2.0 s |
| sofa | baseline | 1,539 / 1,630 / 394 / 1,435 | 1,155 | 103 | 16.8 s |
| sofa | welded | 162 / 269 / 156 / 104 | 270 | 37 | 3.8 s |
| sofa | rebuilt | 72 / 93 / 73 / 119 | 69 | 22 | 5.2 s |
| lounge chair | baseline | 1,283 / 1,191 / 5,211 / 2,046 | 3,754 | 6,653 | 45.8 s |
| lounge chair | welded | unchanged | 3,759 | 6,651 | 46.4 s |
| lounge chair | rebuilt (SubD) | 888 / 1,028 / 5,778 / 1,106 | 2,173 | 4,530 | 103.7 s |

![Axon Make2D: baseline vs welded vs rebuilt](images/clean-blocks/make2d-axon-comparison.png)

(The crops overlap a little because the assets sat next to each other in the
test file.)

### Rebuild fidelity

Fidelity is measured as the distance from the original welded vertices to the rebuilt surface:

| asset | parts | rebuilt faces | closed solids | mean / p95 / max deviation |
| --- | --- | --- | --- | --- |
| table (boxes) | 9 | 54 | 9/9 | 2.1 / 4.5 / 7.5 mm |
| chair (boxes) | 12 | 72 | 12/12 | 1.4 / 4.4 / 14.9 mm |
| sofa (filleted boxes) | 14 | 364 | 14/14 | 10.3 / 36.7 / 62.5 mm |
| lounge chair (SubD) | 1 of 142 kept | 10,801 | 0 | 1.6 / 3.2 / 24.1 mm |

File size did **not** improve in this test. The rebuilt table is 159 KB against
133 KB for the mesh, and the filleted sofa grew to 978 KB. Clean linework is
the gain here, not lighter files.

![Topology: mesh soup vs rebuilt parts](images/clean-blocks/topology-mesh-vs-rebuilt.png)

### Block packaging

`blockify.cs` turns the rebuilt table and chair into blocks:

- `almond_<asset_id>`, with the insertion point at bottom-centre (the Almond contract anchor).
- Parts classified relative to the seat or top plate (`TOP`/`SEAT`, `LEG`,
  `REAR_LEG`, `RAIL`, `BACK_SLAT`) onto `ALMOND-BLOCK::<id>::<role>` layers.
- Repeated parts (box sizes within 8 mm of each other) become **one nested block, instanced**:
  the table's four legs are one definition, and so are the chair's three slats.
- `almond:*` user text on both the definition and the instance (asset id,
  units, anchor, geometry kind, dimensions, licence).

Make2D straight from the block instances gives 32 segments (table) and 70
(chair). Each segment carries its source part layer, so lineweights can come
from the part (heavier top/seat, lighter legs and rails):

![Block Make2D keeping source part layers](images/clean-blocks/block-make2d-source-layers.png)

## 5. Findings

1. **Welding is free and fixes most of the clutter on hard-surface meshes.**
   It cuts axon linework 6–14× (table 1,039 → 79, chair 929 → 140, sofa
   1,435 → 104) and Make2D time about 3–4×, with no change to the shape. It doesn't help a model whose
   problem is fragmentation (the lounge chair).
2. **Fitting native parts gives drafter-grade linework for rectilinear
   furniture**: 15–45× fewer joined curves than the raw mesh (table 881 → 20,
   chair 956 → 63), exact straight edges, closed solids,
   and about 2 mm mean deviation. This is the target result.
3. **Box-fitting is the wrong primitive for upholstery.** The sofa's linework
   was clean but its form lost up to 62 mm; the cushions need a fitted SubD.
4. **Automatic remeshing doesn't rescue freeform generated meshes.**
   QuadRemesh to SubD on the lounge chair kept 1 of 142 shells, left open
   boundaries, and made Make2D 2× slower. These need a different route (§6).
5. **Block structure is the other half.** Part layers plus nested repeats are
   what let Make2D output map to lineweights and stay editable, which embedded
   metadata alone can't give you.

## 6. Recommendations for the Almond library

Recommendations by asset class:

| class (library examples) | route | effort |
| --- | --- | --- |
| Rectilinear furniture: tables, desks, chairs, benches, shelving, beds, cabinets | Auto-fit parts to boxes and extrusions, blockify, then review by hand. Better long-term: author them as **parametric native templates** driven by the catalogue's measured dimensions | Low to medium |
| Upholstery: sofas, ottomans, cushions | SubD authored per part (filleted box as the seed, then shaped to the mesh); creases only at seams you want drawn | Medium |
| Freeform: bent-plywood lounge chairs, shells, lamps | Rebuild by hand in SubD, or ship a **precomputed 2D linework block** (plan/elevations) next to the mesh | High |
| Organic: people, trees, boulders, textiles | Don't rebuild. Weld, drop fragments, and pair with 2D symbol blocks (the `DrawingAssetfiles` 2D route) | Low |

Pipeline changes, cheapest first:

1. **Weld on import.** Drop UVs, combine identical vertices, weld at 30°, and
   cull fragments under 2% of the bounding diagonal, in the library build or in
   `place_generated_asset`. That alone gives most hard-surface assets usable
   Make2D, at no cost to fidelity.
2. **A `rebuild_asset_block` step** (an MCP tool or build script) that runs the
   §4 fit-and-blockify pipeline per category and writes a `.3dm` block library
   next to the GLBs. It should record the measured deviation in the passport
   and fail an asset whose p95 deviation exceeds a threshold (for example 10 mm).
3. **A block spec** to adopt across all libraries: `almond_<id>` naming,
   bottom-centre base point, `ALMOND-BLOCK::<id>::<role>` part layers,
   nested repeats, `almond:*` user text, and a Make2D QA pass over four views
   with segment counts stored in the passport.
4. **Provenance.** Rebuilt blocks are *derived* from Meshy outputs. Per
   `docs/generation-source-documentation.md`, record the source GLB, the
   rebuild method and parameters, and the deviation as generation inputs.
   Keep the CC BY 4.0 attribution.

## 7. Implemented: the library step (2026-11-27)

Recommendations 1–3 are now in the codebase:

- **Weld on import.** `place_generated_asset(weld_mesh=True)` is the default.
  Import drops the unused UVs, combines vertices and welds at 30°. Live in
  Rhino, the sofa went from 11,685 to 2,130 vertices with an unchanged size check.
  `import_asset_contract` exposes the same option, off by default, because a
  foreign GLB may need its UVs for textures.
- **Fitting offline** (`almond_mcp/clean_blocks.py`, numpy only, no Rhino):
  1. Exact weld, then split into parts by shared edges (parts that only touch
     at a corner stay separate).
  2. Drop fragments under 2% of the asset diagonal.
  3. Fit a minimum-volume oriented box per part.
  4. Split slender parts that miss the gates at their kink.
  5. Classify each part's role, with geometric names for non-furniture.
  6. Group repeats.
- **Two-sided gates.** p95 ≤ 10 mm and max ≤ 25 mm, from mesh to box *and*
  from box surface to mesh, using exact point-to-triangle distance. The
  one-sided check used in §4 let through the stool, whose arch-shaped legs
  were boxed as solid slabs, and the shower enclosure, with a 506 mm overshoot.
- **`tools/build_clean_blocks.py`** writes `GeneratedAssetfiles/clean_blocks.json`
  (shipped in the wheel). `--check` fails when a plan was fitted to a
  different GLB.
- **`place_clean_block`** builds the block from the plan:
  - closed box polysurfaces, with nested definitions for repeats;
  - shared `ALMOND-PARTS::<role>` layers with plot weights;
  - the Almond material, and the passport plus `almond:*` metadata on the instance;
  - insertion point at the bottom centre, and an existing definition is reused
    when its plan hash matches.
  
  It refuses ineligible assets and points to the welded-mesh fallback.

### Plan version 2: more primitives, stricter coverage (2026-11-27)

- **Cylinders.** A part whose cross-section is square in its box may become a
  cylinder along that axis. The radius is the median radial distance of the
  side points, and the cylinder is kept when it beats the box.
- **Boards from panel parts.** A hollow carcass is one connected mesh, and a
  single box fills its void. Opposite flat faces 2–60 mm apart along a box axis
  become one board, sized by the overlap of the two faces. The boards are kept
  only if, together, they pass the gates.
- **Clipped kink splits.** The kink split now clips the surface at the cut, so
  both halves reach it. Before, it divided the part's vertices, which made the
  dining chair's back legs **floating segments with gaps**. A bar with
  vertices only near its ends gave each half a box that stopped short of the cut.
- **Coverage measured on the surface.** Mesh to primitive is now measured on
  vertices, edge midpoints and face centres, each to the *nearest* primitive.
  The old per-piece vertex check could not see the gaps above.
- **Whole-asset surface check.** Each primitive's surface is compared against
  the whole asset (exact up to 100 mm, reported as 100 beyond that). A cap that
  meets the neighbouring part, such as a stacked bollard segment, is no longer
  counted as a gap.

A general volume-reducing split, BSP style, was also tried and dropped: it
admitted nothing new and made the chair worse. Cutting a hollow carcass never
reduces its enclosed volume, which is why boards were needed instead.

Eligible after plan version 2 (8 of 50; version 3 adds the park bench below):

| asset | parts (definitions) | primitives | mesh to primitive p95 / max | primitive to mesh p95 / max | Make2D axon, placed block |
| --- | --- | --- | --- | --- | --- |
| dining table | 9 (4) | boxes | 4.5 / 7.5 mm | 4.7 / 6.8 mm | 32 segments |
| dining chair | 16 (10) | boxes, back legs split twice each | 3.2 / 8.0 mm | 5.2 / 12.7 mm | 99 |
| desk | 5 (2) | boxes | 5.1 / 6.4 mm | 5.5 / 7.4 mm | 37 |
| slatted bench | 19 (9) | boxes | 2.0 / 5.9 mm | 3.0 / 7.2 mm | 408 (many slats) |
| glass balustrade | 9 (5) | boxes | 3.5 / 6.9 mm | 4.6 / 6.9 mm | 27 |
| **shelving cube 2×4** | 11 (4) | boards from the carcass | 1.8 / 4.0 mm | 2.9 / 4.5 mm | 120 |
| **round column** | 1 | cylinder | 5.8 / 11.2 mm | 4.5 / 6.2 mm | 7 |
| **bollard** | 2 | cylinders | 7.3 / 10.3 mm | 16.6 / 21.0 mm | 12 |

The bollard passes the deviation gates, but its size check reports 10.8%. The
mesh has a thin top flange about 10 mm wider than the median-radius cylinders,
and it is not modelled.

### Plan version 3: flat frames into bars (2026-11-27)

The park bench's end frames are each one connected mesh: a ring of tube with
an angled top rail and angled legs. A box fills the ring, and boards find no
face pairs. **Plate decomposition** handles flat parts (thin side ≤ 0.3 × middle):

1. Rasterise the part's outline in its own plane, about 160 px across.
2. Cover it greedily with the largest rectangles. Each step tries 21
   orientations (0 and ±1.5° to ±15°), then refines ±1.25° in 0.25° steps,
   so an angled leg becomes one oriented bar rather than a staircase.
3. Extend each bar along its length through the *whole* outline, so a leg
   runs on through a crossing instead of stopping at it.
4. Stop when only pixel-thin edge noise is left (nothing survives a 1-pixel
   erosion); give up past 14 bars.
5. Give every bar the part's full thickness, and keep the set only if it
   passes the gates.

Sets of primitives (boards or bars) are then **pruned for redundancy**: a
primitive is dropped only if everything it covers stays within 2 mm of another.
A first version pruned whatever the gates tolerated. That left a visible
30 mm gap in a bench leg: the gates allow a 25 mm deviation, so a gap that size
in the middle of a leg passes even though the drawing shows a broken leg.

Result: **park bench eligible**, at 52 parts (slats, aprons, arms, and the end
frames as 9 + 11 bars). Deviation is 5.2 / 14.0 mm (p95 / max), Make2D axon is
385 lines, and the size check reports 2.1% (577 vs 565 mm depth, from the angled
legs). Small jogs remain where a leg's upper and lower bars differ slightly in width.

A first full rebuild also passed the **bike rack**: its round bent tube came out
as 11 square bars, with overlapping duplicates along one leg and stepped bends.
That was within the gates, but wrong in the drawing. Plate bars now require
genuinely flat members: faces parallel to the plane must cover at least 1.2 ×
the outline area (about 2 for square bars or boards; the round tube has almost none).
The bike rack is ineligible again, and needs a pipe primitive.

Fitting the whole library now takes about half an hour (it was about 2
minutes at version 1), mostly in the rectangle search. That's acceptable for
an offline build step, but worth speeding up if the library grows.

Still out after plan version 3:
- **Refrigerator**: 25.8 mm max. The worst point is a 28 mm sag in the middle
  of its flat door, a flaw in the generated mesh rather than a feature.
- **Kitchen range**: a 55-face body shell around a modelled oven cavity, plus
  the cooktop's burner recess.
- **Square column**: not tapered. Its corners are sharp, but its faces
  undulate 15–38 mm, again mesh noise.
- **Round birch table**: its X base is one splayed piece.

### SubD for upholstery: mixed plans (2026-11-27)

Rounded boxes were tried first and are not enough. The cushions are domed, so on
the 3-seat sofa only 8 of 14 parts fit (worst 51 mm), and the bed fails at 160 mm.
Upholstery needs SubD, and fitting SubD needs Rhino.

**Prototype findings:**
- **Plain smooth SubD shrinks.** Catmull-Clark limit surfaces sit inside their
  cage, so every sofa part came out 20–40 mm undersized.
- **`SubDCreationOptions.InterpolateMeshVertices` fixes it.** The limit surface
  passes through the QuadRemesh vertices. On the 3-seat sofa that took the
  SubD-to-mesh distance to 3.5 mm p95, and the drawing is smooth, continuous
  outlines.
- **QuadRemesh fails outright on some parts**, such as the ottoman's thin plywood
  shells. A pure-SubD asset would then miss those parts.

**Mixed plans** fix that last problem:
1. `split_parts` runs the offline fitter part by part.
2. Parts that pass with primitives keep them: feet, frames and plywood.
3. Only the failing parts go to Rhino, as raw triangles in a text file, so no
   part correspondence is needed. The `--subd` build mode tries a 30 mm quad
   edge, then 22 mm, then hard edges with interior creases.
4. Each passing fit's quad cages are written to
   `GeneratedAssetfiles/clean_blocks/<id>.cage`, with a SHA in the plan.
5. `place_clean_block` rebuilds the same SubDs from the cage, using the same
   cage and options, and adds them to the block next to the primitives.
6. The gates are the same, measured over all parts: coverage and
   primitive-to-mesh for primitive parts, mesh-to-SubD and SubD-to-mesh for SubD
   parts. A SubD whose surface leaves its part's bounds after interpolation
   falls back to the plain cage.

**Results:**

| asset | plan | SubD parts | Make2D axon |
| --- | --- | --- | --- |
| 3-seat sofa | mixed, 30 mm edge | 8 of 14 | 628 segments |
| 2-seat sofa | mixed, 30 mm | 5 of 15 | 331 |
| ottoman | mixed, 22 mm | 2 of 25 (cushions; plywood shell as primitives) | 339 |

All three placed in Rhino within 0.3% of their contract size. **Armchair**
(cantilever bentwood): 28.8 mm at best. **Bed**: 69–75 mm with every setting.

The `--subd` pass over the other 23 soft candidates added six more:

| asset | plan | SubD parts | Make2D axon |
| --- | --- | --- | --- |
| toilet | mixed, 22 mm | 2 of 21 | 355 |
| washbasin (pedestal) | mixed, 22 mm | 4 of 9 | 252 |
| bathtub | mixed, 30 mm | 1 of 5 | 223 |
| 3-leg bent-birch stool | mixed, 30 mm | 2 of 10 | 103 |
| round birch table | mixed, 22 mm (top SubD, X base as primitives) | 1 of 2 | 390 |
| freeform glass coffee table | SubD only, 30 mm | 1 | 138 |

All six placed and matched their meshes. Five pass the size check; the stool
reads 2.1% against the 2% tolerance.

**Failed, with their best attempt:**

| asset | best max deviation | note |
| --- | --- | --- |
| bent-birch webbed armchair | 27.8 mm | |
| bent-plywood lounge chair | 29.8 mm | |
| task lamp | 33.1 mm | |
| shower enclosure | 34.2 mm | |
| office chair | 37.2 mm | |
| leather-plywood lounge chair | 41.6 mm | |
| boulder | 47.0 mm | |
| mesh task chair | 48.0 mm | |
| moulded-plywood lounge chair | 49.9 mm | |
| driftwood | 50.4 mm | p95 12 mm |
| throw | 41.6 mm | p95 14 mm |
| side chair (shell, wire base) | 57 mm | |
| tea trolley | 57.8 mm | 54% of its surface is fragments |
| floor lamp | 77 mm | |
| modular shelving | 94 mm | |
| wire side table | 250 mm | |
| pendant lamp | — | 2 parts can't be remeshed |

Thin bent plywood, wire and fabric are the hard cases: their surfaces are
open, thin or fragmented. **18 of 50 assets now had clean blocks** (30 after the run below).

Fitting all 23 took about two hours, and Rhino crashed and recovered once
during the run. Each asset's fit is self-contained and the results were
checked afterwards (`--check` passes). A long `--subd` run is still worth
supervising.

One placement bug only showed up live: two C# locals both named `inv` stopped
the script compiling. The unit tests check the generated C# as text and can't
compile it, so every new script path needs a live run.

### More Rhino operations: revolve, pipe, ShrinkWrap (2026-11-27)

Each of the remaining failures was matched to a Rhino operation that suits it.

**Revolve** (`RevSurface.Create` + `Brep.CreateFromRevSurface`, offline fit) handles
lathe-turned parts.
- **Profile:** the outer radius in slices along a square-section axis, simplified
  to 1 mm, capped where the mesh reaches the axis.
- **Hollow loop:** rings, tubes and open shades use an outer-then-inner loop,
  but only when most *measured* slices show two separate walls. Interpolated
  empty slices and nearly flat dome tops gave false "hollow" results until then.
- **Solid vs hollow:** both profiles are built and the closer one is kept.
- **Distance:** exact 2D distance in the half-plane.
- **In Rhino:** the profile is curve-fitted (corners over 25° kept), so Make2D
  draws rings only at real corners.

**Pipe** (`Brep.CreatePipe` with round caps, offline fit) handles round tubes
lying in a plane.
1. Rasterise the outline in the part's plane.
2. Close pinholes (dilate, then erode by 2 px).
3. Thin it to a skeleton (Zhang–Suen).
4. Walk the skeleton as one path when it is one continuous tube (jumping up
   to two diameters across messy bends). Otherwise trace branches by crossing
   number, so diagonal staircase steps are not taken for junctions.
5. Use the part thickness as the diameter, and the capsule distance for the gates.

Two things that went wrong on the way: three-neighbour staircase pixels split a
bent tube into spurs and gaps, and pinholes from tessellation made loops in
the skeleton.

**ShrinkWrap** (`Mesh.ShrinkWrap`, Rhino step) handles fragmented, thin and open
geometry. With `--subd --wrap` the whole asset, fragments included, is
shrink-wrapped into a watertight mesh. Then it is QuadRemeshed and turned into
an interpolated SubD, judged against the *original* mesh.
- **Quad cap:** the default 2,000-quad cap made 22 mm and 30 mm edges give
  identical results. Wrapped fits get up to 10,000 quads and a 15 mm edge.
- **Lounge chair:** the bent-plywood lounge chair passes at a 5 mm wrap and
  15 mm edge (5.1 mm p95, 18.9 mm max). It's one 9,360-quad SubD: a 410 KB cage,
  31 s to place, and Make2D in 22 s (670 lines).
- **Tea trolley:** fails even wrapped (158 mm p95). Its wicker is 26,810
  fragments and wraps into a blob.

**New this round:** the **bike rack** (one pipe, 3.9 mm p95), the **pendant lamp**
(two revolved shells plus its elliptical hoops as pipes, 3.2 mm p95; a circular
revolve can't follow the squashed hoops) and the **bent-plywood lounge chair**
(ShrinkWrap + SubD).

### Plan version 4: pipeline audit fixes (2026-11-28)

An independent review of the whole pipeline found nine problems. All are fixed
in plan version 4; the numbers below are from the rebuilt library.

| # | Problem | Fix |
|---|---|---|
| 1 | Placement C# used `InstanceDefinition.Get/SetUserString` (Rhino 8.9+), so it failed on 8.0–8.8; ShrinkWrap's `InflateVerticesAndPoints` is 8.3+ | Build key kept in `doc.Strings` (Rhino 6+); the ShrinkWrap option is set by reflection. `tools/check_clean_block_scripts.py` compiles every generated script against the pinned 8.0 SDK (in `prepare_release.ps1`) |
| 2 | The p95 gate pooled both directions, so thousands of mesh samples hid a failing primitive → mesh p95 | Each direction is gated on its own, then each part on its own |
| 3 | Fitter changes did not make stored plans stale | `PLAN_VERSION` 4 and a fitter fingerprint (hash of the fitting code and constants, comments and docstrings ignored) in every plan; a test refits two assets and compares them with the stored plans |
| 4 | Curved flat outlines became staircases of 3 mm sliver bars (toilet, stool) | Bars narrower than 8 mm (and than half the plate thickness) are never added; the gates then judge the bars found so far |
| 5 | A box was accepted for small round members before a cylinder was tried | Box and cylinder are both fitted and the closer one wins (a box only within 0.5 mm); a single primitive should also be within 15% of the part's width, otherwise bars, boards or pipes are tried |
| 6 | Near-coincident boxes (each glass pane drawn twice) | Primitives of one shape whose surfaces lie within 6 mm of each other both ways are drawn once |
| 7 | Box faces were sampled on a fixed 7 × 7 grid, missing holes up to 200 mm | Samples about every 20 mm (up to 60 per side), and the mesh search runs per spatial cell |
| 8 | Repeat groups are placed at their mean size, which was never gated | The gates measure the primitives exactly as placed (rounded frames, shared size) |
| 9 | Orphaned nested definitions, `-0.0` in the JSON, `MemoryError` aborting a rebuild, non-atomic writes, revolve caps found only from vertices | Unused nested definitions are deleted; `+ 0.0` rounding; out-of-memory assets are marked and the rebuild continues; files are swapped in atomically; caps use the whole surface |

Effects on the library:
- **Balustrade:** 2 duplicate panes dropped.
- **Desk:** legs are now cylinders.
- **Stool:** now passes offline (bars, a pipe and a cylinder; thinnest bar 8.8 mm) instead of as a mixed plan with a 3 mm sliver.
- **Bike rack and pendant lamp:** now in the plan file. They passed with the version-3 fitter but had never been rebuilt, which is the gap finding 3 describes.
- **Bollard:** the reviewer's 16.6 mm block → mesh p95 came from the 7-ring grid putting too many samples on the caps. Area-uniform sampling gives 2.0 mm, which spacing-based sampling matches.
- **Park bench:** the first sliver rule refused the whole bar set of one end frame, so the bench failed. Stopping at the first sliver instead fixed it (4.8 mm p95).

### Plan version 5 and the drawing check (2026-11-28)

The blocks were then judged as drawings, not only as fits. See
`docs/clean-block-drawing-standard.md` for the full A/AA/AAA rubric and results.

**Method:** every eligible block was placed in Rhino and Make2D'd in plan, front
and side. Each view was graded against ISO 128 line conventions, with fixed
thresholds, and catalogue A3 sheets were rendered.

**Raw Make2D:** 0 of 17 blocks reached AAA. The output had doubled edges at part
joints, Make2D fragments, members a degree or two off square, and hundreds of
pieces per SubD silhouette.

**Fixes:**
- **Fitter version 5:** regularisation squares up members and aligns their faces where the gates still pass.
- **Exporter:** packed SubD conversion and joining in Rhino.
- **Clean-up step:** de-duplication, generalisation for scale per ISO 128, and a profile / visible / detail line hierarchy.

**Result:** 11 AAA, 4 AA, 1 A, 1 fail.

**Bugs found:** the drawing check found four that the offline gates could not:
- a pipe rail bent by `Curve.Fit`;
- a wrong instance box in the placement report;
- hairpin pipes;
- regularisation collapsing a member.

### The drawing tool (2026-11-28)

The clean-up and grader moved into `almond_mcp/block_drawing.py`, and the
`draw_clean_block` MCP tool runs them on one placed block. It draws the block in
its own frame, cleans the linework for the chosen scale, lays out third-angle
views with titles next to the block on `ALMOND-DRAW::*` layers (plot widths per
curve), and returns the grade. The catalogue scripts in `examples/clean_blocks/`
use the same module, and regrading the 17 saved exports gave the same grades.
Live tests: a dining chair rotated 30° (AAA, all five views) and the mixed SubD
sofa rotated 90° (AA at 1:20 and, after a clean-up fix, at 1:50; 1.5-2 minutes each).

### The rest of the library (2026-11-28)

The pipeline (fit, place, Make2D, clean, grade) was run over the library assets that
had no clean block. The entourage (car, two trees, boulder, driftwood, three people,
the throw) was left out on purpose: it is drawn as mesh or as symbols.

**Fitting.** The QuadRemesh quad cap was the bottleneck: at the default 2,000
quads, finer `--edge` values gave identical cages. With `--max-quads 10000`, twelve
more assets pass the gates: toilet, refrigerator, kitchen range, floor lamp, litter
bin, office chair, cantilever and webbed armchairs, leather-plywood lounge chair,
2-seat sofa, freeform coffee table and square column. **30 of 50 assets now have
clean blocks.** The cap is recorded in each plan that used it. ShrinkWrap
(`--wrap`) did not help any of them (the armchair missed by 68 mm, the column by 146 mm).

Still mesh-only: bed, bicycle (remesh fails), moulded-plywood lounge chair,
modular shelving, shower enclosure (one part at 13 mm p95), shell side chair,
wire side table, street lamp (a whole part lost, 222 mm), mesh task chair, task
lamp (42 mm) and tea trolley (over 80 parts).

**Drawing.** 28 of the 30 were placed, drawn at four views and graded: **27 AAA**
and one fail (the bollard, a fitting gap: see the drawing standard). Getting there
took four clean-up corrections for SubD linework (length-weighted grading,
lines drawn out and back, gap closing, polyline thinning), described in
[clean-block-drawing-standard.md](clean-block-drawing-standard.md). Make2D takes
seconds for box blocks and 3-10 minutes for a 10,000-quad SubD block.

**Problems found, and what changed:**
- **Textured webbing.** The webbed armchair only passed with a hard-edge fit, which
  creased every fold of the woven straps: 11,000 curves per view and 4¾ hours of
  Make2D. Its drawing graded A. Hard-edge cages are now welded below 30° before the
  SubD is built (`crease_weld_deg` in the plan). For woven seats the right block is
  a smooth seat, and the user approved a recorded exception to the 25 mm max gate
  (`--allow-max-mm 30 --exception-reason …`, stored as `gate_exception` in the plan;
  every p95 gate must still hold). The 22 mm smooth fit came in at 29.3 mm once and
  78 mm on a rerun (QuadRemesh is not repeatable), so the armchair kept its
  creased plan until it was remodelled (below), which needed no exception.
- **SubD interpolation blow-up.** The leather-plywood lounge chair's cage (one part,
  45,876 faces) interpolated in the fit but blew up to a 10¹⁴ mm box when the
  placement rebuilt it from the stored cage (coordinates rounded to 0.001 mm). The
  placement now applies the fit's guard: an interpolated SubD that leaves the
  cage's box is rebuilt as a plain SubD of the cage, and `place_clean_block`
  warns that its deviation is not covered. The chair then places at the right size
  (878 × 896 × 839 mm), but took 17 minutes; it has since been remodelled (below).
- **Make2D converted each SubD part once per view.** It is now converted once.
- **The bridge keeps running a script after the client times out.** A drawing run
  whose first block took hours queued every later one behind it. Long runs should
  check results before sending the next script.

### Drawings of the mesh-only assets (2026-11-29)

The 20 assets that have no clean block were drawn from their welded meshes with the same
pipeline (`examples/clean_blocks/drawset.py place-mesh` / `draw`, `make2d_script(object_ids=...)`).
18 drawn: 12 AAA, 6 AA, none worse (13 and 5 since 2026-12-08); the two trees were left out (Make2D over 30 minutes on
loose foliage; trees are drawn as symbols). Two clean-up rules came out of it (joining ends
that face each other, leaving out speckle under 0.5 mm on paper); see
[clean-block-drawing-standard.md](clean-block-drawing-standard.md). Welded meshes draw far
better than the raw GLBs did in §4: the people, bicycle, bed and car read as clean outlines.

### Blocks modelled by hand (2026-12-07)

**Why the two chairs would not fit.** The webbed armchair and the leather lounge chair
have torn meshes: 57,398 and 44,188 open edges, where a sound mesh has none. Welding does
not heal them (47,173 and 34,434 remain at 0.5 mm). QuadRemesh outlined every tear, which is
where the 45,000-53,000-quad cages, the creases and the hours of Make2D came from. Finer
edges, ShrinkWrap and crease welding were treating the symptom.

**What was done instead.** `tools/authored_blocks` models a block from exact parts, as a
person would. The armchair is two bent loops, two L-shaped rails, a webbing sheet and two
cross rails, all extrusions whose outlines (lines and arcs) were least-squares fitted to the
mesh's side view: the loops match it to 0.6 mm (median). The lounge chair is three plywood
shells with cushions, lofted as low SubD cages through cross-sections measured from the
mesh, plus extruded arm pads and a five-star base. Both pass the ordinary gates:

| chair | before | now | p95 / max |
| --- | --- | --- | --- |
| webbed armchair | one 53,474-quad SubD | 7 extrusions, no SubD | 4.9 / 14.2 mm |
| leather lounge chair | one 45,876-quad SubD | 31 parts, 1,728 quads | 9.5 / 23.7 mm |

The armchair's approved gate exception was not needed. The block's buried faces (a cushion's
underside) are left out of the block-to-mesh measurement: no drawing can show them.

**Two more remodelled (2026-12-08).** The cantilever armchair had fitted, and graded AAA, but as
10,000-quad SubDs whose side elevation came out with broken lines. The bollard's fit had dropped
its flared cap, so it was 21 mm too narrow. Both are now modelled by hand:

| block | before | now | p95 / max |
| --- | --- | --- | --- |
| cantilever armchair | six fitted SubDs | 2 extrusions, 4 SubDs (844 quads) | 4.9 / 12.3 mm |
| bollard | two cylinders, 170 mm wide | cylinder and turned cap, 190 mm wide | 6.6 / 7.4 mm |

The armchair's first drawing passed every check and was still wrong: its 12 mm arm loops are
0.6 mm wide on paper at 1:20, under the 0.7 mm the clean-up keeps apart, so their two edges were
drawn as one and the seat lines were joined across them. The loops are now 15 mm thick, and the
clean-up no longer joins a line across a part that hides it. All 46 block drawings grade AAA.

**Three more remodelled (2026-12-08).** The square column, birch stool and kitchen range had
fitted and graded AAA, but drew stray and ragged lines:

| block | now | p95 / max |
| --- | --- | --- |
| square column | 1 box | 9.4 / 11.3 mm |
| birch stool | seat and 3 bent strips (four legs) | 2.3 / 13.7 mm |
| kitchen range | 48 parts | 6.3 / 23.7 mm |

The stool has four legs because its mesh does, although its id says `3leg`. The column and range
meshes are hollow shells, with a second skin a few centimetres inside the outer one. Those two
blocks are solid, so mesh faces that no plan, elevation or axonometric shows are left out of the
measurement, as is any inside that shows only through a tear in the mesh. The column's top is torn
that way. `gates.applied` in the plan says so.

**New furniture.** The same builder models 16 common pieces the library lacked: single and
queen beds, bedside table, wardrobe, dresser, upholstered armchair, corner sofa, coffee table,
bookcase, bar stool, meeting table, four kitchen units and a vanity basin. The block and the
GLB come from one set of parts, so they agree within 0.9 mm. No generator, vendor model or
cited standard is involved: sizes are ordinary nominal ones, recorded as such in the source
register. **46 of 66 assets now have clean blocks.**

In Rhino, each of the 18 places in under a second at its planned size, and all 18
drawings grade AAA.

Placement gained two shapes, the extrusion and the turned part (a revolve with true arcs).
Authored plans are kept by a library rebuild, and
do not go stale when the fitter changes.

## 8. Limits of this test

- One sample per class (four assets). The part-role heuristic was tuned on the
  table and chair, and the role names are a first guess.
- The box fit makes legs straight and square. Tapered or turned legs and the chair's
  slightly bent rear posts are simplified (worst case 14.9 mm on the chair).
- Make2D ran through RhinoCommon `HiddenLineDrawing`, not the interactive
  command. Section cuts and hidden-line styles were not tested.
- The generated C# (placement and SubD fit) is compiled against the pinned
  Rhino 8.0 SDK by `tools/check_clean_block_scripts.py` (part of the release
  pipeline), but it only runs in Rhino, so a live placement is still the real test.
- SubD plans need Rhino to build (`--subd`); the offline rebuild keeps them
  while their GLB and cage still match.

## Sources

- McNeel forum, Make2D on meshes (unwelding gives all edges; MeshToNURB gives facets):
  <https://discourse.mcneel.com/t/make2d-on-mesh-objects/5134>,
  <https://discourse.mcneel.com/t/how-to-make-2d-drawing-of-mesh/178030>
- McNeel forum, bad polysurface faces breaking Make2D:
  <https://discourse.mcneel.com/t/problem-with-make2d/52889>
- Make2D and blocks (hidden block layers leaking into output):
  <https://discourse.mcneel.com/t/make2d-creates-lines-from-hidden-layers-of-blocks-crashes-if-source-layers-selected-rhino-6/57190>
- Rhino geometry types: <https://www.rhino3d.com/docs/guides/modeling/rhino-geometry-types/>
