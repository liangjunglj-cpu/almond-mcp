"""Thermal engine against ASHRAE 140 / BESTEST cases 600, 900, 600FF and 900FF, and closed-form checks.

The BESTEST part needs the Denver TMY3 file (``weather_files``: fetched, or skipped). Almond's ISO 13790
5R1C model is *not* within all ranges. Those results are strict xfails: a documented failure, which turns
red if the engine moves into the range, so that the documentation gets updated. Nothing is tuned to them.

Ranges: ANSI/ASHRAE Addendum b to Standard 140-2020 (acceptance, annual loads); for peaks, free-floating
temperatures and incident solar radiation, the lowest and highest example program of Standard 140-2020 annex B8
(BSIMAC, CSE, DeST, EnergyPlus, ESP-r, TRNSYS), which is informative, not an acceptance limit."""
import math

import numpy as np
import pytest

from almond_mcp.environment import constructions, epw, thermal
from tests import bestest, weather_files
from tests.env_weather import synthetic_weather

# quantity: (lowest, highest, Almond's recorded value)
IN_RANGE = {
    ("600", "heating MWh"): (3.75, 4.98, 4.39), ("900", "heating MWh"): (1.04, 2.28, 2.23),
    ("600", "peak heating kW"): (3.020, 3.359, 3.17), ("600", "peak cooling kW"): (5.422, 6.481, 6.34),
    ("600", "free-float min C"): (-13.8, -9.9, -11.9),
    ("600", "solar N kWh/m2"): (399, 477, 426), ("600", "solar E kWh/m2"): (1017, 1068, 1047),
    ("600", "solar S kWh/m2"): (1291, 1387, 1380), ("600", "solar W kWh/m2"): (903, 997, 963),
}
OUT_OF_RANGE = {
    ("600", "cooling MWh"): (5.00, 6.83, 7.41), ("900", "cooling MWh"): (2.35, 2.60, 4.60),
    ("900", "peak heating kW"): (2.443, 2.778, 2.85), ("900", "peak cooling kW"): (2.556, 3.376, 4.39),
    ("600", "free-float max C"): (62.4, 68.4, 70.6), ("600", "free-float mean C"): (24.3, 26.1, 27.3),
    ("900", "free-float max C"): (43.3, 46.0, 51.3), ("900", "free-float min C"): (0.6, 2.2, -3.5),
    ("900", "free-float mean C"): (24.5, 25.7, 27.3), ("600", "solar roof kWh/m2"): (1663, 1670, 1680),
}


@pytest.fixture(scope="module")
def results():
    weather = epw.read_epw(weather_files.fetch("denver_tmy3"))
    out = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(constructions, "materials", lambda: bestest.MATERIALS)
        for case in bestest.CASES:
            z = bestest.zone(case, weather)
            r = thermal.simulate(z, weather, bestest.settings())
            ff = thermal.simulate(z, weather, bestest.settings(free_float=True))
            solar = {}
            for s in z.surfaces:
                side = {(0, 1): "N", (1, 0): "E", (0, -1): "S", (-1, 0): "W"}.get((round(s.normal[0]), round(s.normal[1])))
                solar[side or s.kind] = s.irradiance.sum() / 1000
            out.update({(case, "heating MWh"): r["heating_w"].sum() / 1e6, (case, "cooling MWh"): r["cooling_w"].sum() / 1e6,
                        (case, "peak heating kW"): r["heating_w"].max() / 1e3, (case, "peak cooling kW"): r["cooling_w"].max() / 1e3,
                        (case, "free-float max C"): ff["t_air"].max(), (case, "free-float min C"): ff["t_air"].min(),
                        (case, "free-float mean C"): ff["t_air"].mean()})
            out.update({(case, f"solar {k} kWh/m2"): v for k, v in solar.items()})
    return out


RANGES = [pytest.param(key, v, id=" ".join(key)) for key, v in IN_RANGE.items()] + [
    pytest.param(key, v, id=" ".join(key), marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason=f"known: Almond {v[2]}, range {v[0]}..{v[1]} (docs/environmental-analysis.md)"))
    for key, v in OUT_OF_RANGE.items()]


@pytest.mark.parametrize("key,ranges", RANGES)
def test_bestest_range(results, key, ranges):
    assert ranges[0] <= results[key] <= ranges[1]


def test_bestest_results_are_the_documented_ones(results):
    """Not a comparison with a reference: it keeps the documented numbers honest when the engine changes."""
    for key, (_, _, recorded) in {**IN_RANGE, **OUT_OF_RANGE}.items():
        tol = 0.15 if key[1].endswith(" C") else 0.01 * abs(recorded)
        assert results[key] == pytest.approx(recorded, abs=tol), key


def test_bestest_mass_effect_has_the_right_sign(results):
    for load in ("heating MWh", "cooling MWh", "peak heating kW", "peak cooling kW"):
        assert results["900", load] < results["600", load]
    swing = {c: results[c, "free-float max C"] - results[c, "free-float min C"] for c in bestest.CASES}
    assert swing["900"] < 0.75 * swing["600"]


# ── closed form, no weather file: always run ─────────────────────────────────

def _box(mass):
    """A dark 48 m2 zone (no sun) with one window, one wall and a given (A_m, C_m)."""
    z = thermal.Zone("box", 48.0, 129.6, [thermal.Surface("window", 12.0, (0, -1, 0)), thermal.Surface("wall", 63.6, (0, -1, 0)),
                                          thermal.Surface("roof", 48.0, (0, 0, 1))], mass=mass)
    st = thermal.Settings(heating_setpoint=None, cooling_setpoint=None, schedule="always", setback=False, occupancy_w_m2=0,
                          equipment_w_m2=0, lighting_w_m2=0, infiltration_ach=0.5, ventilation_ach=0)
    thermal.apply_construction(z, st)
    return z, st


def _outdoor(t):
    w = synthetic_weather()
    w.data["dry_bulb"] = np.asarray(t, float)
    w.ground_temperatures = []
    return w


def _network(m, volume=129.6, ach=0.5):
    """Conductances (W/K) from the mass to outdoors through the room, and the air's share of the mass swing."""
    h_ve = 1200 * ach * volume / 3600
    h1 = 1 / (1 / h_ve + 1 / m["H_tr_is_w_k"])
    h2 = h1 + m["H_tr_w_w_k"]
    h3 = 1 / (1 / h2 + 1 / m["H_tr_ms_w_k"])
    surface = m["H_tr_ms_w_k"] / (m["H_tr_ms_w_k"] + h2)
    return h3 + m["H_tr_em_w_k"], surface * m["H_tr_is_w_k"] / (m["H_tr_is_w_k"] + h_ve)


@pytest.mark.parametrize("mass", [(120.0, 2.0e6), (120.0, 14.8e6)], ids=["light", "heavy"])
def test_cooling_down_follows_the_time_constant(mass):
    """Outdoors steps from 20 to 0 C at midnight on 1 July: the air falls as exp(-t / tau), tau = C_m / H."""
    step = 181 * 24
    z, st = _box(mass)
    r = thermal.simulate(z, _outdoor(np.where(np.arange(epw.HOURS) < step, 20.0, 0.0)), st, warmup_days=0)
    h, share = _network(r["model"])
    tau = mass[1] / h / 3600                                                # hours
    k = np.arange(1, int(3 * tau))
    mean = (tau * (1 - np.exp(-1 / tau))) * np.exp(-k / tau)                # mean of each hour
    truncation = 20 / (8 * tau ** 2)                                        # Crank-Nicolson over one-hour steps
    assert np.allclose(r["t_air"][step + k], 20 * share * mean, rtol=0, atol=truncation)


@pytest.mark.parametrize("mass", [(120.0, 2.0e6), (120.0, 14.8e6)], ids=["light", "heavy"])
def test_daily_swing_is_damped_and_delayed_as_the_network_says(mass):
    """A sinusoidal outdoor temperature: amplitude and lag of the free-floating air against the complex
    response of one capacity between two conductances."""
    z, st = _box(mass)
    w = 2 * math.pi / 24
    t = np.arange(epw.HOURS) + 0.5
    r = thermal.simulate(z, _outdoor(10 + 8 * np.cos(w * t)), st)
    h, share = _network(r["model"])
    mass_response = 1 / (1 + 1j * w * mass[1] / h / 3600)
    expected = 8 * (share * mass_response + (1 - share))
    got = 2 * np.mean((r["t_air"] - r["t_air"].mean()) * np.exp(-1j * w * t))
    assert r["t_air"].mean() == pytest.approx(10, abs=0.01)
    assert abs(got - expected) < 0.01 * 8


def test_the_limit_every_thermal_result_reports_matches_the_benchmark():
    for case in ("600", "900"):
        _, top, almond = OUT_OF_RANGE[case, "cooling MWh"]
        assert f"{100 * (almond / top - 1):.0f} %" in thermal.BENCHMARK_LIMIT
