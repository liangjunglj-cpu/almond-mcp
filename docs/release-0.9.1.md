# Almond 0.9.1 (in preparation, not published)

One fix on top of 0.9.0 (`master` 23d4e83).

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

## Before publishing

1. Run `tools/prepare_release.ps1` (builds the wheel, both Yaks and the checksums).
2. Done on 1 January 2027 in Rhino 8 on Windows with the plug-in installed: Run in the panel gives the diagrid 112.9 % (fail),
   9193.3 kN drawn on 48 members; the overlay and the Results panel agree.
3. The Karamba warning compiles but was not run: Karamba opens its licence window on first use.
4. Wait for the Windows and Mac checks of pull request 65: the listing says the Mac beta was built and tested
   on a Mac by automated checks, which is only true for 0.9.1 after that run.
5. Publish in the 0.9.0 order: GitHub release with the models, PyPI, Yak, Food4Rhino.
