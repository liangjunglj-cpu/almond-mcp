"""Sky component against closed forms: vertical planes, and side windows seen from the desk, under the uniform
and the CIE overcast sky, L = Lz (1 + 2 sin a) / 3 (ISO 15469 type 16; Moon and Spencer 1942). No reference engine
is involved: see docs/environmental-analysis.md for what a Radiance comparison would still add."""
import math

import numpy as np
import pytest

from almond_mcp.environment import daylight as dl, scene as S, sky, thermal
from tests.env_weather import synthetic_weather

P = sky.patches(1)
SKIES = {"uniform": sky.uniform_sky(P, 1.0), "overcast": sky.cie_overcast(P, 1.0)}           # 1 lux unobstructed
Q = dl.Quality(rays=4, bounces=0, patch_samples=32, ground_samples=32, cache_cell=0.3, mf=1)


def _sky_component(scene, point, normal, kind, seeds=4):
    tr, grid = dl.Tracer(scene), S.grid_from_points([point], normals=[normal])
    return float(np.mean([dl.compute_coefficients(tr, grid, Q, seed=s).D[0, 0, :P.n_sky] @ SKIES[kind] for s in range(seeds)]))


@pytest.mark.parametrize("azimuth", [0, 37, 90, 180, 250])
def test_vertical_plane_under_an_open_sky(azimuth):
    """Uniform sky: 1/2. CIE overcast: 3 (pi/2 + 4/3) / (7 pi) = 0.396 of the horizontal illuminance."""
    b = S.SceneBuilder()
    b.add_quad([[900, 900, -9], [901, 900, -9], [901, 901, -9], [900, 901, -9]], "black", {"name": "far away"})
    scene, a = b.build(), math.radians(azimuth)
    n = [math.sin(a), math.cos(a), 0.0]
    assert _sky_component(scene, [0, 0, 0], n, "uniform") == pytest.approx(0.5, rel=0.01)
    assert _sky_component(scene, [0, 0, 0], n, "overcast") == pytest.approx(3 * (math.pi / 2 + 4 / 3) / (7 * math.pi), rel=0.01)


def _quadrature(d, x0, x1, z0, z1, kind, n=800):
    """Sky component on a horizontal point at distance d from the window plane, by the midpoint rule:
    dE = L sin(a) cos(i) dA / r^2, over E_h = pi L (uniform) or 7 pi Lz / 9 (overcast)."""
    x = x0 + (np.arange(n) + 0.5) * (x1 - x0) / n
    z = z0 + (np.arange(n) + 0.5) * (z1 - z0) / n
    X, Z = np.meshgrid(x, z)
    r = np.sqrt(d * d + X * X + Z * Z)
    s = Z / r
    lum, total = (1.0, math.pi) if kind == "uniform" else ((1 + 2 * s) / 3, 7 * math.pi / 9)
    return float((lum * s * (d / r) / r ** 2).sum() * (x1 - x0) * (z1 - z0) / n ** 2 / total)


def _form_factor(d, w, h):
    """Horizontal element to a vertical rectangle w x h standing on its plane, the corner in front of the
    element at distance d (J. R. Howell, A Catalog of Radiation Heat Transfer Configuration Factors)."""
    s = math.hypot(d, h)
    return (math.atan(w / d) - d / s * math.atan(w / s)) / (2 * math.pi)


WINDOWS = {                              # distance, x0, x1, z0, z1 from the sensor (m)
    "low and wide": (2.0, -2.0, 2.0, 0.0, 1.5),
    "deep in the room": (5.0, -1.5, 1.5, 0.1, 2.0),
    "tall, off to one side": (1.5, 0.5, 1.7, 0.0, 3.0),
}


@pytest.mark.parametrize("name", WINDOWS)
def test_quadrature_agrees_with_the_closed_form(name):
    d, x0, x1, z0, z1 = WINDOWS[name]
    f = sum(sx * sz * _form_factor(d, x, z) for x, sx in ((x1, 1), (x0, -1)) for z, sz in ((z1, 1), (z0, -1)) if z > 0)
    assert _quadrature(d, x0, x1, z0, z1, "uniform") == pytest.approx(f, rel=1e-4)


@pytest.mark.parametrize("kind", ["uniform", "overcast"])
@pytest.mark.parametrize("name", WINDOWS)
def test_side_window_sky_component(name, kind):
    """An unglazed opening in a black wall at y = 0, the sensor on the desk at y = d, looking up."""
    d, x0, x1, z0, z1 = WINDOWS[name]
    R, b = 300.0, S.SceneBuilder()
    for (a0, a1), (c0, c1) in (((-R, R), (-1, z0)), ((-R, R), (z1, R)), ((-R, x0), (z0, z1)), ((x1, R), (z0, z1))):
        if c1 > c0:
            b.add_quad([[a0, 0, c0], [a1, 0, c0], [a1, 0, c1], [a0, 0, c1]], "black", {"name": "wall"})
    for quad in ([[-R, 0, R], [R, 0, R], [R, R, R], [-R, R, R]], [[-R, R, -1], [R, R, -1], [R, R, R], [-R, R, R]],
                 [[-R, 0, -1], [-R, R, -1], [-R, R, R], [-R, 0, R]], [[R, 0, -1], [R, R, -1], [R, R, R], [R, 0, R]]):
        b.add_quad(quad, "black", {"name": "enclosure"})
    got = _sky_component(b.build(), [0, d, 0], [0, 0, 1], kind, seeds=16)
    assert got == pytest.approx(_quadrature(d, x0, x1, z0, z1, kind), rel=0.02)


# ── the ground half, and the sun and sky on building surfaces ───────────────

@pytest.mark.parametrize("preset,tol", [("draft", 0.08), ("medium", 0.06), ("high", 0.03)])
def test_every_vertical_plane_sees_half_the_ground(preset, tol):
    """The ground directions are shared by all sensors, so an uneven set favours some orientations. The
    irradiance coefficient of the ground half of a vertical plane is pi/2 whatever its azimuth."""
    q, az = dl.QUALITY[preset], np.radians(np.arange(0, 360, 15))
    walls = np.stack([np.sin(az), np.cos(az), np.zeros_like(az)], axis=1)
    p = sky.patches(q.mf)
    for seed in range(5):
        d, pid, w = dl.patch_sample_directions(p, q.patch_samples, q.ground_samples, np.random.default_rng(seed))
        g = pid == p.n_sky
        coeff = (np.clip(walls @ d[g].T, 0, None) * w[g]).sum(axis=1)
        assert np.abs(coeff / (math.pi / 2) - 1).max() < tol


def test_solar_on_zone_surfaces_against_unobstructed_planes():
    """The walls and roof of a free-standing box: beam + sky + ground, without rays."""
    w = synthetic_weather(latitude=40.0, longitude=-75.0, time_zone=-5.0, mean_t=12.0, cloudiness=0.5)
    v = np.array([[x, y, z] for z in (1.0, 4.0) for x, y in ((0, 0), (8, 0), (8, 6), (0, 6))], float)
    t = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    z = thermal.zone_from_mesh("box", v, t, [], ground_z=0.0)
    sc = S.Scene(v, t, np.zeros(len(t), int), np.zeros(len(t), int), [S.Material("wall", "opaque", reflectance=0.4)])
    thermal.solar_on_surfaces([z], sc, w, ground_reflectance=0.2)
    sm = sky.sky_matrix(w, 1, "solar", ground_reflectance=0.2)
    p = sm.patches
    for s in z.surfaces:
        n = np.asarray(s.normal, float)
        beam = np.clip(sm.sun_dir @ n, 0, None) * sm.sun_normal
        diffuse = sm.sky[:, :-1] @ (np.clip(p.direction[:-1] @ n, 0, None) * p.solid_angle[:-1])
        ground = 0.2 * sm.global_horizontal * (1 - n[2]) / 2
        assert s.irradiance.sum() == pytest.approx((beam + diffuse + ground).sum(), rel=0.02), s.normal
