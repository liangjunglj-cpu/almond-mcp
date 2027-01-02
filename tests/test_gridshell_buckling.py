"""alpha_cr of braces between stiff joints, and of a whole gridshell roof, against exact references.

This is the case behind the long-open "-17 % against OpenSees" difference on a third-party shell roof
(docs/research-2026-10-gh-stress-test.md): the critical mode is one brace buckling between almost rigid
joints. The references here have no mesh: Euler's 4 pi^2 EI / L^2, and stability functions with the
Wittrick-Williams count (``exact_buckling``). The OpenSees side is in benchmarks/."""
import math

import pytest

from almond_mcp import frame_solver as fs
from almond_mcp.native_structure import STABILITY_SUBDIVISION
from almond_mcp.structural_references import refined
from tests import exact_buckling as exact

Q = {"Q": 1.0}
BRACE, STEEL, LENGTH = fs.chs(88.9, 5), fs.material("S355"), 4.4
EULER = math.pi ** 2 * STEEL.E * BRACE.Iy / LENGTH ** 2                    # kN, pinned-pinned


ENDS = {                                                                   # restrained ux uy uz rx ry rz at each end
    "pinned": ((1, 1, 1, 1, 0, 0), (0, 1, 1, 0, 0, 0)),
    "fixed": ((1,) * 6, (0, 1, 1, 1, 1, 1)),
    "cantilever": ((1,) * 6, (0,) * 6),
    "propped": ((1,) * 6, (0, 1, 1, 0, 0, 0)),
}


def _strut(ends: str) -> fs.Frame:
    """One CHS 88.9x5, 4.4 m, under 1 kN of axial compression."""
    f = fs.Frame()
    a, b = f.add_node((0, 0, 0)), f.add_node((LENGTH, 0, 0))
    f.add_element(a, b, BRACE, STEEL)
    f.fix(a, ENDS[ends][0])
    f.fix(b, ENDS[ends][1])
    f.load(b, fx=-1.0, case="Q")
    return f


PROPPED = 4.493409457909064 ** 2 / math.pi ** 2                            # first root of tan x = x


@pytest.mark.parametrize("ends,factor", [("pinned", 1.0), ("fixed", 4.0), ("cantilever", 0.25), ("propped", PROPPED)])
def test_exact_reference_reproduces_euler(ends, factor):
    assert exact.critical_load_factor(_strut(ends), Q) == pytest.approx(factor * EULER, rel=1e-5)


@pytest.mark.parametrize("n,limit", [(2, 0.0134), (4, 0.0076), (8, 0.0006)])
def test_fixed_ended_brace_converges_to_euler_from_above(n, limit):
    """The consistent stiffness is an upper bound: +1.32 % with 2 elements, +0.75 % with 4, +0.05 % with 8.
    A string-only (P-Delta) geometric stiffness gives 48 EI/L^2, +21.6 %, with 2 *and* with 4."""
    a, _ = fs.critical_load_factor(refined(_strut("fixed"), n), Q)
    ratio = a / (4 * EULER)
    assert 1.0 <= ratio + 1e-9 and ratio < 1 + limit


@pytest.fixture(scope="module")
def roof():
    f = exact.gridshell(nx=2, ny=2, length=6.5, width=6.0, rise=1.5, q=60.0)   # 9 nodes, 20 members
    return f, exact.critical_load_factor(f, Q)


def test_gridshell_exact_factor_is_a_brace_between_stiff_joints(roof):
    f, reference = roof
    N = fs.axial_forces(fs.prepare(f), Q)
    load = []
    for e, n in zip(f.elements, N):
        if n < 0 and e.section.A == BRACE.A:
            L = math.dist(f.nodes[e.n1], f.nodes[e.n2])
            load.append(4 * math.pi ** 2 * e.material.E * e.section.Iy / L ** 2 / -n)
    assert 0.9 * min(load) < reference < min(load)                         # just below the rigid-joint limit


@pytest.mark.parametrize("n,limit", [(2, 0.014), (STABILITY_SUBDIVISION, 0.008), (8, 0.0006)])
def test_gridshell_alpha_cr_converges_to_the_exact_factor(roof, n, limit):
    f, reference = roof
    a, _ = fs.critical_load_factor(refined(f, n), Q)
    assert reference * (1 - 1e-6) <= a < reference * (1 + limit)
