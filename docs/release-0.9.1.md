# Almond 0.9.1 (published 1 January 2027)

One fix on top of 0.9.0 (`master` 23d4e83). Released from `0b97ee1` (pull request
[#65](https://github.com/liangjunglj-cpu/almond-mcp/pull/65)).

| Where | Version |
| --- | --- |
| [GitHub release](https://github.com/liangjunglj-cpu/almond-mcp/releases/tag/v0.9.1) | v0.9.1, with the packages, checksums and 320 model files |
| [PyPI](https://pypi.org/project/almond-mcp/0.9.1/) | `almond-mcp` 0.9.1 |
| Yak (Rhino Package Manager) | `almondbridge` 0.9.1 for Windows, 0.9.1-beta.1 for Mac (pre-release) |
| [Food4Rhino](https://www.food4rhino.com/en/app/almond-mcp) | both downloads, as links to the GitHub release |

## Fixed: structural references could get a wrong verdict in Rhino

`place_structural_reference` drew no loads; the suggested check spread them evenly over the joints instead. The diagrid,
which fails its benchmark at 113 %, passed at 7 %. 0.8.0 and 0.9.0 are affected.

- The loads are now user text on the members (`almond:load`). `validate_structure`, `visualize_structure` and **Run** in the
  Structure panel read them. Any curve can carry such a load.
- The planar references (arch, portal, Pratt truss, Vierendeel) are placed with their sideways supports by default.
- Changing a drawn load in Rhino makes the panel's result out of date.
- Loads that cannot be read give a warning. The Karamba route ignores them and says so.

**Update both** the Rhino plug-in and `almond-mcp`: the panel's part needs almondbridge 0.9.1. References drawn with an
older version have no loads on them: place them again.

## Checked in Rhino 8.34 (without a window, 2026-12-31)

Each reference was drawn by the plug-in's script runner, exported by the plug-in and solved as the panel does it, with
total load 0. "0.9.0" is the same drawing with the old load rule.

| Reference | Benchmark | 0.9.1 | 0.9.0 |
| --- | --- | --- | --- |
| Diagrid (mm and feet) | fail 112.9 % | fail 112.9 % | **pass 6.6 %** |
| Portal (mm and feet) | pass 52.6 % | pass 52.6 % | pass 18.1 % |
| Canopy | fail 93.4 % (deflection) | fail 93.4 % | fail 35.5 % |
| Moment frame | pass 23.4 % | pass 23.4 % | pass 7.6 % |
| Mixed supports | pass 25.2 % | pass 25.2 % | pass 3.7 % |
| Vierendeel | pass 50.4 % | pass 50.4 % | pass 36.8 % |
| Pratt truss | pass 32.1 % | pass 32.1 % | pass 28.9 % |
| Space grid | pass 15.9 % | pass 15.9 % | pass 10.6 % |
| Arch | pass 4.5 % | pass 4.5 % | pass 4.2 % |
| L-bracket | pass 8.1 % | pass 8.1 % | pass 8.1 % |
| Warehouse | fail 113.7 % | fail 89.8 % (deflection) | fail 92.5 % |
| Braced tower | pass 36.2 % | pass 36.1 % | pass 8.1 % |

The warehouse and the tower differ because Rhino joins their crossing braces where they meet.

## Tests

Full suite on 2026-12-31, in six groups: 2,255 passed, 11 skipped, 10 expected failures (BESTEST cooling, as in 0.9.0). It ran
before the version number and the documentation changed; the tests that read those were repeated afterwards and passed.

## Checked before and after publishing

- In Rhino 8 on Windows with the plug-in installed (1 January 2027): Run in the panel gives the diagrid 112.9 % (fail),
  9193.3 kN drawn on 48 members; the overlay and the Results panel agree.
- The Windows and Mac checks of pull request 65 passed.
- The files on GitHub, PyPI and Yak have the same SHA-256 as the local build. A fresh install from PyPI fails the diagrid
  at 1.13.

## Not tested

- The Karamba warning compiles but was not run: Karamba opens its licence window on first use.
- The Mac beta has not been tried by hand in Rhino for Mac.
