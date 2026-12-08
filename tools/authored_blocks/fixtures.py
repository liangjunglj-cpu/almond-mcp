"""Clean rebuilds of a column and a kitchen range whose fitted blocks drew stray and ragged lines.

Both library meshes are hollow: the column has a second skin 24 mm inside the first, and the range
has an oven cavity behind its door. The blocks are solid, as they would be drawn, so mesh faces that
no plan, elevation or axonometric shows are left out of their fit (``Block.hollow_mesh``).
"""
from __future__ import annotations

from . import core as c


def square_column() -> c.Block:
    """A plain shaft: the mesh is one, with a few mm of noise on every face."""
    b = c.Block("gen-column-square-1", "column")
    b.hollow_mesh = True
    b.box("POST", (462, 487, 3000), (0, 0, 1500))
    return b


def _finger(b, foot, toward, reach):
    """A cast grate arm: up from its foot, just inside the rim, over in a bend, level toward the burner.
    Its top stays just under the hob's upstand: dead level with it, neither edge is drawn."""
    path = [(5, 866), (5, 891.5, 20), (reach, 891.5)]
    b.extrude("RAIL", c.strip(path, 9), 18, (*foot, 0), axes=(toward, c.Z))


def _tee(b, x, y, arm):
    """A grate arm on one central post, reaching both ways."""
    outline = [(-5, 866), (5, 866), (5, 887, 8), (arm, 887), (arm, 896), (-arm, 896), (-arm, 887), (-5, 887, 8)]
    b.extrude("RAIL", outline, 18, (x, y, 0), axes=(c.Y, c.Z))


def kitchen_range() -> c.Block:
    """A freestanding gas range: four burners under cast grates, oven door, drawer and four knobs."""
    b = c.Block("gen-kitchen-range-1", "appliance")
    b.hollow_mesh = True
    half = 351.0

    def across(role, outline):  # an outline (y, z) run the width of the range
        b.extrude(role, outline, 2 * half, (0, 0, 0), along="x")

    across("BODY", [(-232, 0), (300, 0), (300, 838), (-264, 838), (-264, 90), (-232, 90)])
    b.extrude("TOP", [(-300, 838), (363, 838), (363, 897.5), (305, 897.5), (305, 868), (-300, 868, 5)], 714, (0, 0, 0), along="x")
    across("PANEL", [(-309, 704), (-264, 704), (-264, 838), (-309, 838)])  # controls
    across("RAIL", [(-314, 688), (-264, 688), (-264, 704), (-314, 704)])
    across("PANEL", [(-309, 90), (-264, 90), (-264, 236), (-309, 236)])    # drawer
    door = [(-half, 236), (half, 236), (half, 688), (-half, 688)]
    window = [(-231, 344, 6), (231, 344, 6), (231, 579, 6), (-231, 579, 6)]
    b.extrude("PANEL", [door, window], 45, (0, -286.5, 0), axes=(c.X, c.Z))
    b.box("PLATE", (462, 4, 235), (0, -295, 461.5))
    # handle: one bar, out, across and back (square, as a round tube's bends draw their joints)
    b.extrude("RAIL", c.strip([(-279, -302), (-279, -355, 20), (279, -355, 20), (279, -302)], 16.5), 16.5, (0, 0, 637.5))
    for x in (-245, -171, 171, 245):
        b.cylinder("POST", 14, 56, (x, -316, 782), axis="y")
        b.box("RAIL", (14, 26, 41), (x, -333, 774.5))

    # hob, set out about the middle of each pair of burners (the mesh is a few mm out of line)
    y0, x0, first = 5.0, 168.0, len(b.parts)
    rim = [(x0 - 163, y0 - 279, 12), (x0 + 171, y0 - 279, 12), (x0 + 171, y0 + 279, 12), (x0 - 163, y0 + 279, 12)]
    hole = lambda lo, hi: [(x0 - 147, y0 + lo, 4), (x0 + 155, y0 + lo, 4), (x0 + 155, y0 + hi, 4), (x0 - 147, y0 + hi, 4)]
    # the rim barely stands proud (the mesh's is 6 mm): any more and its edge and the hob's merge on paper
    b.extrude("PLATE", [rim, hole(-263, -8), hole(8, 263)], 3, (0, 0, 867.5))
    for side in (-1, 1):
        y = y0 + side * 113
        b.turned("BODY", [(866, 0), (866, 46), (874, 46, 3), (880.5, 38, 3), (880.5, 0)], (x0, y, 0))
        for dx in (-82, 82):
            _finger(b, (x0 + dx, y0 + side * 262.5), -side * c.Y, 73.5)
        _finger(b, (x0, y0 + side * 262.5), -side * c.Y, 44.5)
        _finger(b, (x0 + 154.5, y), -c.X, 69.5)
        _finger(b, (x0 - 146.5, y), c.X, 61.5)
    for dx in (-82, 82):
        _tee(b, x0 + dx, y0, 54)
    _tee(b, x0, y0, 26)
    b.mirror_x(first)
    return b
