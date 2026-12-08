---
name: light-section-drawing
description: "How to make an atelier-grade architectural section or section perspective, from a 3D model or only a description, in a light style: thin pens, solid black only in the cut, furnished rooms, people, planting, ground. Covers choosing the cut, furnishing with Almond blocks, Make2D in chunks, lineweights, linetypes, hatches, composing the sheet, printing and checking. Use whenever the user wants a section, cutaway, section perspective, detailed elevation or presentation board drawing, or wants Make2D linework, lineweights or hatches sorted out, even if they do not say 'section' or name a style. Also use it to restyle an existing architectural line drawing. Not for rendered images, maps, charts, UI, or single furniture drawings."
---

# Light section drawing

The target is `references/example-sheet.png`. Look at it before starting. If `references/approved-sheet.png` is there too, it comes first: it is a larger sheet that the user approved, after rejecting a darker version of it.

## What makes it work

**Only the cut is black.** A section says where you are by what it slices. If soil, hair, leaves or glass are also black, the cut stops being the first thing seen. So everything else is line on white.

**Distance chooses the pen.** Lines get thinner, then greyer, with distance behind the cut. That gives depth without shading.

**The most detailed parts get the thinnest lines.** Trees, books, tiles and railings are thousands of lines. At 0.05 to 0.07 mm they read as texture; any thicker and they turn into grey patches.

A few small dark accents are fine, such as grass at the ground line or a lamp shade. That is the limit, not the target.

**Do not add shading, tone or colour unless the user asks.** If a draft feels weak, the usual cause is missing detail or a muddled cut, so fix that instead of darkening it.

## Pens

`assets/light_section.json` holds every layer, pen, grey and use, with linetypes and hatches; `assets/light_section.pat` holds the hatch patterns. The ones that matter most, for paper at 1:50:

| What | Pen | Tone |
| --- | --- | --- |
| Ground line | 0.70 mm | black |
| Cut outline | 0.50 mm | black; hatched or solid inside |
| Seen, up to 2.6 m behind the cut | 0.20, fine edges 0.13 | black |
| Seen, 2.6 to 12 m | 0.15, fine 0.10 | black |
| Seen, beyond 12 m | 0.10, fine 0.07 | 30 to 40% to white |
| People | 0.20 outline, 0.08 inside | black, white inside |
| Trees, grass, railings | 0.05 to 0.07 | near black |
| Neighbours, hills | 0.05 to 0.07 | 48 to 58% to white |
| Tiles, boards, joints | 0.05 | 45% to white |

Pens are widths on paper. On A3 or A2 the heaviest ones look coarse beside a small drawing, so bring the ground line down to 0.50 and the cut to 0.35, and leave the rest. Draw thin things near the cut, such as chair legs and lamp stems, with the fine pen: two 0.20 mm lines 0.4 mm apart print as one black bar.

Cut structure is solid black (concrete, masonry, small timber members). Large cut timber and insulation get a pale fill and a hatch.

The distances suit a building about 12 to 25 m deep; for a small one, split what is behind the cut into near, middle and far in the same spirit.

In Rhino with Almond running, `apply_drawing_style("light_section_v1")` makes all these layers, linetypes and hatches. If Almond does not know that recipe, make the layers from the JSON file. Put pens on layers, not on objects, so one change restyles the sheet.

## Method

### 1. Choose the cut and the eye

If the user only says "section", make a one-point section perspective. Keep it flat (orthographic) when they say technical, construction, or plain section.

Decide these before modelling anything, because only what the camera sees needs detail. Cut through the space that explains the building (the double height, the stair, the roof junction), not through a wall's length. For a section perspective, put the eye on the main room at standing height or a little above, far enough back (about the building's width) that the edges are not stretched. Keep the cut true to scale: scale the result so that points on the cut plane are exact.

Read the user's own model where one exists, and treat it as read-only. Work from a copy.

### 2. Furnish what is seen

Go room by room. Place the large pieces first (Almond clean blocks come out of Make2D clean; downloaded meshes rarely do), then the small things that say who uses the room: books, pans, coats, toys. Use less detail further away and outside. Stop before it is crowded, because too many chairs hide the room. Anything prominent, such as a vehicle, needs real construction (doors, windows, bogies, wipers), or it looks like a toy beside the architecture.

### 3. Make2D in chunks

One Make2D of everything is slow and impossible to check. Split it by room or zone, and include the building's shell in every chunk, so that it hides what it should. Then:

- **Draw the joints.** Make2D gives no line where two solids pass through each other, so beams seem to float. Intersect them first and add those curves, or `BooleanUnion` before.
- **Keep the cut apart.** Closed cut outlines become the poché; the rest is seen beyond.
- **Join, then delete specks.** Soft furniture comes out in thousands of crumbs. Deleting short ones before joining eats the outlines.
- **Draw shared edges once.** Doubled lines print heavier than their pen.

### 4. Sort the lines into pens

Two questions per line: what is it, and how far behind the cut? The layer name answers the first, so carry source layers through Make2D. Depth answers the second.

### 5. People, trees, ground

People and trees must be hidden by furniture and hide the lines behind them. Flat cut-outs pasted on top give it away at once. Put them in the 3D scene, or mask by hand what they cover. Draw people as individuals doing something, with folds, hair and shoes as lines. Mannequins kill the drawing.

Ground: a heavy ground line, then fine grain that thins downwards (dots, stones, roots, pipes). Sky: mostly empty.

### 6. Compose

The building should fill a third to a half of the sheet's width, with the ground below about a quarter of its height. Even margins, title centred at the bottom, a scale bar, few words. No studio footer, and no line crossing text. One clear focus.

### 7. Check, then send

Look at the print, not the model:

1. **The whole sheet, small** (about 1500 px wide). Does the cut read first? Squint: is anything outside the cut a dark patch? Compare it with the target.
2. **Crops at print size** (300 dpi) of every zone. Look for broken outlines, blank patches inside furniture, lines running through people, floating beams, doubled lines, railings gone grey.
3. **Rhino's own print**, if a .3dm is delivered. It differs from any PDF made outside Rhino; see below.

Keep a copy of every draft sent, under its own name. People often prefer an earlier one.

Say plainly what was assumed: layer build-ups, anything underground, railing spacing widened for looks, invented neighbours. These look like design decisions once drawn.

## Rhino printing traps

- **Solid hatches with holes** print wrong. Split the region into pieces without holes.
- **Text 50 times too big:** turn off annotation scaling.
- **Dashes** are in paper mm. **Hatch scale** in a millimetre model is the drawing scale, 50 at 1:50.
- **Dots** drawn as tiny lines vanish unless they are about a fifth as long as they are wide.
- **What covers what** follows display order, so set it: far things at the back, cut in front.
- Dashed layers printing solid: Rhino answers an unknown linetype name with Continuous, so check that the linetype exists.

## Doing it by script

Read `references/scripts.md` first. It covers the bundled people and trees, which are slow to draw well from nothing.

| Situation | Do this |
| --- | --- |
| No model, small building | Copy `scripts/` and `assets/`, and change the scene in `small_section.py`. It needs no Rhino, takes about a minute and writes a vector PDF |
| A Rhino model, or many rooms | Make2D in chunks, as above. If `references/local-scripts.md` exists, it lists scripts for this on the user's computer |
| Existing linework | Work in Rhino: apply the pens, sort the lines |

Ask before opening Rhino or changing an open file. It often holds unsaved work. Windowless Rhino runs beside it safely.
