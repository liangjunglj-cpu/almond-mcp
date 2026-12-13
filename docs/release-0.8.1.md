# Almond 0.8.1

Patch release of the stable 0.8 pair: **almondbridge 0.8.1** (Yak, Rhino 8 / Windows) and **almond-mcp 0.8.1**
(PyPI wheel; the sdist goes to the GitHub release only). Build mechanics, packaging and the publication order are
those of [release-0.8.md](release-0.8.md). RhinoCommon stays pinned to 8.0.23304.9001; the plugin identity
`c337dbb8-394a-4593-9c2b-a3d7cfc91893` is unchanged.

## What is in it

Everything merged to `master` since 0.8.0, plus the README and icon. No new features from open branches.

- Clean blocks for drawings: `place_clean_block`, `draw_clean_block`, 46 eligible models (#53).
- 16 new furniture models made by Almond's own scripts; the library is 160 models (#53).
- Light section drawing style `light_section_v1` and the `skills/light-section-drawing` Claude skill (#52).
- Files handed to Rhino go through `%TEMP%\almond-exchange`, so `show_environment_result`, model placement,
  clean-block cages and Grasshopper definitions work when Claude Desktop (an MSIX app) starts the server (#55).
- New "faceted seed" icon (Yak, Food4Rhino, README), and README media: a live capture under the title and a
  "See it in action" gallery (#56).

Not in it, and still open: the 0.8.1 environment and panel bug list from the 0.8.0 captures (now for 0.8.2), and the
first-run library unpacking under Claude Desktop (#55 "Still open").

Model files: installs download from `https://github.com/liangjunglj-cpu/almond-mcp/releases/download/v0.8.1/<file>`,
so **all** model files (the 144 of 0.8.0 and the 16 new ones) go on the v0.8.1 release before the wheel goes to PyPI.

## Required Rhino smoke test

On the exact Yak, in Rhino 8, as in [release-0.8.md](release-0.8.md) (checks 1-5), plus:

6. Clean blocks: place one clean block and draw it with `draw_clean_block`; Make2D of the block gives lines.
7. `apply_drawing_style("light_section_v1")` creates the `ALMOND-DRAW` layers, linetypes and hatches.
8. The new icon shows in the Package Manager entry.

Installing the Yak removes the development build that is installed now (`feat/laser-topo`); its rollback folder is
under `%LOCALAPPDATA%\Almond\dev`.
