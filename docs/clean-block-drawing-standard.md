# Clean-block drawing standard (A / AA / AAA)

How Almond judges whether a clean block's Make2D output can go straight into an
architectural drawing set. "AAA" is Almond's own top grade, not a published
standard. Each check below is tied to a published convention, and every threshold
was fixed before the first grading run.

The clean-up and the grader are in `almond_mcp/block_drawing.py`. They read the
visible curves of a Rhino `HiddenLineDrawing` of a placed block in plan, front and
side elevation, each with its source layer and silhouette type. The
`draw_clean_block` MCP tool runs the whole pipeline on one block (see
[Using it](#using-it)); `examples/clean_blocks/drawset.py` and `drawing_qa.py`
run it over the whole library and render the catalogue sheets.

## Conventions it follows

| Topic | Convention | Used for |
|---|---|---|
| Line widths | ISO 128-20 width series (0.13, 0.18, 0.25, 0.35, 0.5, 0.7 mm, ratio √2) | Pens for profile, visible edge, detail and dimension lines |
| Line hierarchy | ISO 128-23 (construction drawings: narrow / wide / extra-wide, 1:2:4); layer names from Almond's `technical_axon_v1` recipe (`ALMOND-DRAW::PROFILE / VISIBLE / DETAIL`) | Outer profile heavier than inner silhouettes, which are heavier than inner edges. Widths per scale: see [Using it](#using-it) |
| Minimum spacing | ISO 128-20: parallel lines at least 0.7 mm apart on paper | Crowding check (14 mm real at 1:20, 35 mm at 1:50) |
| Scales | ISO 5455 (1:10, 1:20, 1:25, 1:50, 1:100) | Sheet scale; crowding judged at 1:20 |
| Sheet | ISO 5457 (A3, 20 mm filing margin, 10 mm borders), ISO 7200 (title block fields), ISO 5456-2 (projection symbol) | Catalogue sheets |
| Dimensions and lettering | ISO 129-1 (linear dimensions; architectural ticks), ISO 3098 (2.5 / 3.5 mm text) | Overall W × D × H on each sheet |
| Layers | ISO 13567 / AIA CAD Layer Guidelines (furniture: `I-FURN`) | Output layers map one to one to these names (see below) |
| CAD hygiene | Common office practice: no duplicate or overlapping lines (SelDup / Overkill), joined curves, no slivers | Doubled-line and fragment checks |

## Checks

All shares are measured per view (plan, front, side), and the worst view counts.
Linework is sampled every 1 mm along each curve.

| Check | Measure | AA | AAA |
|---|---|---|---|
| Fidelity | Block passes the plan's deviation gates (10 mm p95, 25 mm max, each direction, each part) | required | required |
| Size | Overall W, D and H within max(10 mm, 2 %) of the passport's measured size | required | required |
| Doubled lines | Share of linework that has another parallel line within 1 mm alongside it | ≤ 1 % | ≤ 0.1 % |
| Fragments | Share of curves shorter than 2 mm | ≤ 5 % | ≤ 1 % |
| Crowding | Share of linework with a parallel line 1–14 mm away (closer than 0.7 mm at 1:20) | ≤ 25 % | ≤ 10 % |
| Closed plan outline | Area enclosed by the plan linework with 2 px gap tolerance ÷ area with 8 px tolerance | — | ≥ 0.95 |
| Line hierarchy | Each view has a `PROFILE` layer and at least one other drawing layer | — | required |

Grade **A** means fidelity and size pass. It's usable after manual cleanup.

## Make2D clean-up

Raw Make2D output of the blocks fails the AA checks: the dining chair has 21 %
doubled lines and 23 % fragments. A draughtsperson fixes this by hand. The
drawing step does the same.

**In Rhino** (`block_drawing.make2d_script`):

1. **SubD parts go in as packed Breps.** Make2D skips SubD objects, and an
   unpacked conversion cuts every silhouette into one piece per quad. The sofa's
   front view had 1,990 pieces before this change.
2. **Visible pieces are joined.** They are grouped by source layer and by
   outline vs inner edge, then joined with `Curve.JoinCurves` at 0.2 mm.

**Then** (`block_drawing.clean()`):

3. **Duplicates removed.** A stretch of a curve is dropped if it lies within
   0.1 mm on paper (2 mm at 1:20) of a longer, already-kept curve running beside
   it the same way. Outlines are kept first. This works for curves too: Make2D
   draws a smooth silhouette once per face it crosses, with different
   tessellation each time. Brief crossings don't count as duplicates, and neither
   does a line that continues another end to end.
4. **Generalised for the plotting scale.** ISO 128-20 asks for at least 0.7 mm
   between parallel lines. Of two parallel lines closer than that on paper, one
   is drawn: the outer profile first, then the longer. So a thin board, a glass
   pane or a slat joint reads as one line at that scale.
   - Curves are split where they pass between the outer profile and the inside,
     so the profile wins stretch by stretch.
   - A leftover shorter than three times the spacing is dropped with the rest of
     its line, so a line is drawn whole or not at all, never dashed.
   - Curves under 0.1 mm on paper are finer than the finest pen and are deleted.
5. **Profile hierarchy:**
   - Segments with open background on one side form the outer profile (`PROFILE`).
   - Other Make2D silhouettes, including `Tangent`, the silhouette of a smooth surface, go to `VISIBLE`.
   - Inner creases go to `DETAIL`.
   - A curve is split only where a run of at least 5 mm changes layer.

Overkill (merging collinear segments) and endpoint chaining were tried first and
dropped. Both moved points: chained clustering dragged curved silhouettes by
hundreds of mm, and splitting joined curves into segments re-created fragments.
Rhino's join plus coverage-based de-duplication does the job without moving
anything.

### Corrections made after the first grading run

These fix the measurement, not the drawings. Each is recorded here because it
changed grades.

- **Hierarchy:** the check required at least two drawing layers per view. A plain
  cylinder or a tabletop seen from above has only its profile. It now requires a
  `PROFILE` layer only.
- **"Parallel":** for the doubled and crowding checks this was 10°, so two edges
  meeting at a shallow angle counted near their junction. It is now 3°.
- **"Alongside":** this meant within 1 sample step along the line, so two
  collinear pieces meeting end to end counted as doubled at the joint. It is now
  0.6 of a step, beside it rather than end to end.
- **Closed plan outline:** this is judged on the CAD linework before scale
  generalisation. Fills and wipeouts use the full-detail lines; the generalised
  set only serves the plot.
- **Closed plan outline, wide gaps:** a plan whose outline has a gap wider than
  the loose tolerance encloses nothing at either tolerance, and the check scored
  that as closed (1.0). It now scores 0. Found by a unit test when the grader
  moved into the package; no graded block was affected.

### Corrections to the clean-up (second round)

Found when the clean-up moved into the MCP tool and was run at 1:50 and on more
blocks. Each changed drawings, not the measurement:

- **End-to-end lines trimmed:** where one outline continued another in a straight
  line, the first 2 mm of the second counted as a duplicate of the first one's end
  and was cut. That opened the corner, the outer-profile flood fill leaked in, and
  inner edges were taken for profile. This is why the sofa's and lounge chair's
  plan outlines read as open, and it dropped the shelving's outer panel edge.
  Coverage now needs a kept line beside the point, not just ending near it.
- **Profile protected curve by curve:** one long curve can run along the profile
  and then inside a board that stands proud of it. Curves are now split at that
  change before generalisation.
- **Brief crossings at 1:50:** these were judged at the generalisation spacing
  (35 mm at 1:50), so short parallel stretches survived as doubled lines and the
  sofa graded A at 1:50. They are now judged at 0.1 mm on paper.
- **Dashed lines:** the two faces of a bent plywood seat run 13–16 mm apart, in and
  out of the 14 mm spacing at 1:20, and left a dashed line. Leftovers shorter than
  three times the spacing now go.

### Corrections for SubD blocks (third round)

Found when the pipeline ran on the 30 eligible blocks, 19 of them with SubD parts
fitted at up to 10,000 quads:

- **Grading weighted by vertices:** Make2D of a SubD writes a vertex every ~0.15 mm.
  Shares were counted per sample, and every segment got at least one, so a 1 mm stub
  at a corner weighed as much as 50 mm of box edge. The shares of doubled and crowded
  linework are now weighted by length, and the polylines are thinned to 0.02 mm on
  paper (Douglas–Peucker) before the clean-up. That is far below the finest pen, and it
  also makes the clean-up much faster on dense exports.
- **Lines drawn out and back:** Make2D joins the edges round a thin rim into one curve
  that runs along a line and back along it. Coverage only compared different curves,
  so the return pass survived; the final layer split then cut it into separate curves
  (the kitchen range graded A). A curve now covers its own earlier stretch once it is
  more than three spacings further along.
- **Small gaps:** a SubD silhouette can stop a few mm short of the next edge, so a
  fill or hatch leaks out of the plan (the 2-seat sofa: closure 0.14). Loose curve
  ends within 0.4 mm on paper of another curve are extended to meet it; wider
  openings are kept.
- **Make2D time:** each SubD part was converted to a packed Brep once per view. It is
  now converted once. A cage fitted with hard edges on a textured surface (woven
  webbing) had a crease along every fold of the texture: 11,000 curves per view and
  4¾ hours of Make2D. Hard-edge cages are now welded below 30° before the SubD is
  built, so only real corners stay creased.

Layer mapping for offices that use AIA/NCS names:

| Almond | AIA / NCS |
|---|---|
| `PROFILE` | `I-FURN-OTLN` |
| `VISIBLE` | `I-FURN` |
| `DETAIL` | `I-FURN-IDEN` |

## Regularisation (plan version 5)

Crowding mostly comes from fitted members that are a degree or two off square, or
a few mm out of line. Examples: a back slat tilted 2°, front and back legs 3 mm
apart. A professional block is squared up. The fitter now:
- snaps members within 4° of the world axes, or of a larger member's frame, to that frame;
- snaps faces within 3 mm of each other to one plane.

It keeps each change only when that part still passes its gates. A leg that really
splays stays splayed.

## Results (2026-12-08, plan version 5, all 46 clean blocks)

Graded at 1:20. Sheets are `examples/clean_blocks/sheets/ACB-001…023` (PNG), each at the scale that fits; the grades are in
`examples/clean_blocks/sheets/grades.json`.

| | AAA | AA | A | Fails |
|---|---|---|---|---|
| 28 blocks fitted to meshes, raw Make2D | 0 | 2 | 25 | 1 |
| The 23 of those still fitted, after clean-up | **23** | 0 | 0 | 0 |
| 23 blocks modelled by hand, after clean-up | **23** | 0 | 0 | 0 |

The 23 are 16 pieces of common furniture and seven remodelled blocks (see the research doc):
the webbed armchair and leather lounge chair, whose meshes cannot be fitted; the cantilever
armchair, whose fitted side elevation had broken lines; the bollard, whose fit had lost
its 190 mm cap and failed the size check; and the square column, birch stool and kitchen range,
whose fits graded AAA but drew stray and ragged lines. The webbed armchair's Make2D went from 4¾ hours to 3 seconds, and the lounge chair's takes 19 seconds.

Four lessons from them:

- **Dome every soft face a little.** A dead-flat SubD face seen edge-on has no one outline:
  Make2D drew it twice in elevation and lost edges in the axonometric, which the grade does
  not cover. A few mm of crown fixed both, and the corner sofa's Make2D went from 86 s to 8 s.
- **Let tops overhang their pulls.** At 1:20 a pull that sticks out less than 14 mm past a
  worktop is generalised away in plan, so the drawn depth is short and the size check fails.
- **Give edges a clear gap or none.** The range's grate rim stood 6 mm above the hob, its arms
  ended part-way across the rim, and the stool's legs met the seat at a grazing angle: each time one
  of two close lines was dropped and the other left open. Dead level is no better, as Make2D hid
  both edges of the grate and upstand. The grade saw none of this, so look at every drawing.
- **Keep thin parts at least 14 mm thick.** The cantilever armchair's 12 mm arm loops are under
  the 0.7 mm paper gap at 1:20. Both edges merged into one line and the seat was drawn across
  it, yet the grade was AAA: look at the drawing as well as the grade.

### Bugs the drawing check found that the fidelity gates did not

Each of these produced plans that passed every offline gate.

- **Pipe rails:** `Curve.Fit` bent a bike-rack rail about 300 mm off its polyline. Smoothing is now checked with `GetDistancesBetweenCurves`, and falls back to the polyline.
- **Placement report:** it used the instance's bounding box, which came back wrong (555 mm against 591 mm actual). It now measures the exploded parts, each moved into place first: `GetBoundingBox(Transform)` under-measured the bollard's turned cap (165 mm against 190 mm).
- **Pipe spurs:** a skeleton spur made a hairpin pipe path, which Rhino builds as a self-intersecting spike. Spurs are now pruned, and paths that bend tighter than half the tube radius are refused.
- **Regularisation:** refitting one member from few points could collapse it into slivers. A refit may now only adjust a member by up to 10 %.

## Drawings of library meshes (2026-11-29, 18 assets without a clean block)

The 20 library assets with no clean block were placed as welded meshes
(`place_generated_asset`) and drawn the same way: Make2D with `make2d_script(object_ids=...)`,
the same clean-up, the same rubric. A drawing of the source mesh needs no fidelity gate, so
only the size check applies. Sheets are `examples/clean_blocks/mesh_sheets/ACM-001…009`
(drawn locally by `drawset.py`, not in the repository); the grades are in `mesh_sheets/grades.json`.

| | AAA | AA | A | Fails |
|---|---|---|---|---|
| 18 meshes, after clean-up (regraded 2026-12-08) | **13** | 5 | 0 | 0 |

**AAA (13):** bed, bicycle, car, driftwood, three people, shower enclosure, shell side
chair, street lamp, tea trolley, boulder, modular shelving. The shelving's grade flatters it:
its torn mesh draws ragged posts and stray triangles, which no check measures.

**AA (5):** folded throw, moulded-plywood lounge chair (plan closure 0.95), wire side
table, mesh task chair, task lamp. All have 0.1-0.4 % doubled
lines; the task lamp's thin arm keeps some mesh texture at 1:5.

**Not drawn (2):** the two trees. The conifer's Make2D ran past 30 minutes (80,000
triangles of loose foliage); trees belong in drawings as plan and elevation symbols.

Make2D of a welded mesh takes seconds for most assets, 1-2 minutes for an 80,000-triangle
chair or lamp, 7 minutes for the modular shelving and 23 minutes for the tea trolley.

Two clean-up rules were added for mesh linework (they apply to blocks too; the 28 block
drawings kept their grades):

- **Ends that face each other are joined.** A mesh silhouette breaks where Make2D loses it
  for a facet or two (the shell chair's plan outline did not close). Two loose ends within
  1 mm on paper whose connector carries on both lines' direction are joined, including a
  curve's own start and end. Two ends that both stop on another line are not: a part in front
  hides the line between them (added 2026-12-08, when a seat was drawn across an arm loop).
- **Speckle is left out.** A mesh weave or noisy surface draws as dozens of tiny loops (the
  task chair's back). Curves under 0.5 mm across on paper, inside the outline, are dropped
  from the drawing (not from the closure check). "Inside" is judged with 1 mm lines, so a
  break in the outline does not let the outside in; small parts on the outer profile, such
  as a shelving post in plan, stay.

## Using it

```text
place_clean_block(asset_id="gen-dining-chair-1", x_mm=0, y_mm=0, rotation_degrees=30)
draw_clean_block(instance_id="<instance_guid>", scale=20)
```

`draw_clean_block` draws one placed block into the document:

- **Which block:** `instance_id`, else the one selected clean block, else the
  only clean block of `asset_id`. It refuses, and lists the matches, when more
  than one fits.
- **Views:** plan, front and side by default; `back` and `axon` on request. Views
  are taken in the block's own frame, so a rotated block still gets its front
  elevation.
- **Layout:** third-angle projection (ISO 5456-2) at true size in model space,
  front elevation's lower left 1 m right of the block (or at `x_mm`, `y_mm`), plan
  above it, side and back to its right, axon right of the plan. Views are 20 mm
  apart on paper, more where a title is wider than its view. Each view is one
  group with a 2.5 mm title (`PLAN  1:20`).
- **Layers and pens:** `ALMOND-DRAW::PROFILE`, `::VISIBLE`, `::DETAIL` and
  `::ANNOTATION`, created if missing. Plot widths are set on each curve for the
  drawing's scale, so drawings at different scales can share the layers, and
  the layer settings (for example from `apply_drawing_style`) are left alone:

  | Scale | PROFILE | VISIBLE | DETAIL |
  |---|---|---|---|
  | 1:5, 1:10 | 0.5 | 0.25 | 0.18 |
  | 1:20, 1:25 | 0.35 | 0.18 | 0.13 |
  | 1:50 | 0.25 | 0.18 | 0.13 |
  | 1:100 | 0.25 | 0.13 | 0.13 |

- **Redrawing:** with `replace=True` (the default) the block's earlier drawing is
  deleted first. Every drawing object carries `almond:drawing_of` (the instance
  id), `almond:view` and `almond:drawing_scale`. The whole drawing is one undo step.
- **Grade:** when plan, front and side are drawn, the reply grades them at the
  drawing's scale. At 1:20 this is the rubric above; at other scales crowding is
  judged against 0.7 mm on paper at that scale.

A box block takes about 25 s. A block with SubD parts fitted at up to 10,000 quads
takes 3-10 minutes, most of it Make2D in Rhino. Rhino finishes a script even after the
MCP call has timed out, so a slow drawing keeps Rhino busy. Dimensions are not
added; the reply gives the measured size error against the passport.
