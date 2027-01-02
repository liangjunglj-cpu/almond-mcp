"""The EPW reader on a real TMY3 file (fetched or skipped), and always on a hand-made file that has the same
oddities as NREL's TMY3 conversions, with invented numbers whose statistics are known by hand."""
import numpy as np
import pytest

from almond_mcp.environment import climate, epw, solar
from tests import weather_files


def test_denver_tmy3_matches_the_published_weather_summary():
    """Reference: weather summary of the BESTEST update report (Table A1-1 of https://doi.org/10.2172/1643690)."""
    w = epw.read_epw(weather_files.fetch("denver_tmy3"))
    assert not w.report["warnings"] and w.report["hours_missing_records"] == 0
    assert w.start_weekday == 6 and w.location.elevation == 1650 and w.location.latitude == pytest.approx(39.83)
    t, wind = w.data["dry_bulb"], w.data["wind_speed"]
    daily = t.reshape(365, 24).mean(axis=1)
    assert (t.mean(), t.min(), t.max()) == pytest.approx((10.9, -19.4, 40.0), abs=0.05)
    assert np.maximum(18 - daily, 0).sum() == pytest.approx(3129, abs=1)
    assert np.maximum(daily - 18, 0).sum() == pytest.approx(529, abs=1)
    assert w.data["dew_point"].mean() == pytest.approx(-1.1, abs=0.06)
    assert w.data["rel_humidity"].mean() == pytest.approx(50, abs=0.6)
    assert (wind.mean(), wind.max()) == pytest.approx((3.9, 20.6), abs=0.05)
    for name, kwh in (("ghi", 1670), ("dni", 1978), ("dhi", 556)):         # DNI: hours with the sun down are zeroed
        assert w.data[name].sum() / 1000 == pytest.approx(kwh, rel=0.003), name


# ── a hand-made file ─────────────────────────────────────────────────────────

T_MONTH = (-2, 0, 4, 8, 13, 18, 22, 21, 16, 10, 3, -1)                     # degC, constant through the month
FLAGS = "?9?9?9?9E0?9?9?9?9?9?9?9?9?9?9?9*9?9?9?9*9*9?9*9*9"
HEADER = """LOCATION,Hand Made Field,ZZ,XXX,TMY3,000000,39.83,-104.65,-7.0,1650.0
DESIGN CONDITIONS,1,Climate Design Data 2009 ASHRAE Handbook,,Heating,12,-15.5,-13,-20,0.7,-11,-18,0.9,-7,14,2,12,2,3,160,\
Cooling,7,15,33.5,15.5,32,15,31,15,18,27,17,27,17,26,4,80,16,14,20,15,13,20,14,12,20,58,27,56,27,54,26,722,\
Extremes,12,10,9,21,-23,37,3,1,-25,38,-26,39,-28,40,-30,41
TYPICAL/EXTREME PERIODS,2,Summer - Week Nearest Max Temperature For Period,Extreme,7/ 6,7/12,\
Winter - Week Nearest Average Temperature For Period,Typical,1/ 6,1/12
GROUND TEMPERATURES,2,.5,,,,1,2,5,9,15,19,21,20,15,10,5,2,2,,,,3,3,5,8,13,16,18,18,16,12,8,5
HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0
COMMENTS 1,Custom/User Format -- WMO#000000, invented, for tests; Period of Record 1973-2005 (Generally)
COMMENTS 2, -- Ground temps produced with a standard soil diffusivity of 2.3225760E-03 {m**2/day}
DATA PERIODS,1,1,Data,Sunday, 1/ 1,12/31
"""


def _sun(month, day, hour):
    """Clear between 9:00 and 15:00: DNI 600, DHI 100, GHI from the closure, all whole Wh/m2."""
    if not 10 <= hour <= 15:
        return 0, 0, 0
    doy = epw.MONTH_START[month - 1] + day
    z = solar.sun_position(39.83, -104.65, -7.0, doy, hour - 0.5)["zenith"]
    return round(100 + 600 * float(np.cos(np.radians(z)))), 600, 100


def _handmade() -> str:
    lines = [HEADER.rstrip("\n")]
    years = (1995, 1994, 1999, 1988, 2002, 1981, 1997, 2003, 1990, 1976, 1984, 2000)     # a typical year mixes years
    for m, n in enumerate(epw.MONTH_DAYS, start=1):
        for d in range(1, n + 1):
            for h in range(1, 25):
                ghi, dni, dhi = _sun(m, d, h)
                t = T_MONTH[m - 1] + (5 if 10 <= h <= 21 else -5)
                lines.append(f"{years[m - 1]},{m},{d},{h},0,{FLAGS},{t:.1f},{t - 8:.1f},55,83700,0,0,281,{ghi},{dni},{dhi},"
                             f"0,0,0,0,{0 if h % 2 else 270},{0.0 if h % 2 else 5.2},2,2,777.7,77777,9,999999999,"
                             f"0,0.0440,0,88,0.220,999.0,99.0")
    return "\r\n".join(lines) + "\r\n"


def test_handmade_tmy3_layout(tmp_path):
    p = tmp_path / "handmade.epw"
    p.write_bytes(_handmade().encode("latin-1"))
    w = epw.read_epw(p)
    assert not w.report["warnings"] and w.report["hours_missing_records"] == 0
    assert w.location.city == "Hand Made Field" and w.location.time_zone == -7 and w.start_weekday == 6
    # header oddities: ".5" for the depth, empty soil properties, spaces inside dates, commas in comments
    assert [g["depth_m"] for g in w.ground_temperatures] == [0.5, 2.0]
    assert w.ground_temperatures[0]["monthly_c"][6] == 21 and w.ground_temperatures[1]["monthly_c"][0] == 3
    assert w.design_conditions["heating_99_6_c"] == -15.5 and w.design_conditions["cooling_0_4_c"] == 33.5
    assert [p_["start"] for p_ in w.typical_periods] == ["7/ 6", "1/ 6"]
    assert len(w.comments) == 2 and "invented, for tests" in w.comments[0]
    # records: hour-ending labels with minute 0, mixed years, missing-value codes
    t = w.data["dry_bulb"]
    assert t[0] == -7.0 and t[9] == 3.0 and t[-1] == -6.0
    days = np.array(epw.MONTH_DAYS)
    assert t.mean() == pytest.approx(np.dot(days, T_MONTH) / 365)
    s = climate.summarize(w)["annual"]
    assert s["hdd_18"] == round(float(sum(n * max(18 - x, 0) for n, x in zip(days, T_MONTH))))
    assert s["cdd_18"] == round(float(sum(n * max(x - 18, 0) for n, x in zip(days, T_MONTH))))
    assert w.data["dni"].sum() == 365 * 6 * 600 and w.data["dhi"].sum() == 365 * 6 * 100
    assert (w.data["dni"].reshape(365, 24)[:, [8, 15]] == 0).all()          # 8-9 h and 15-16 h are dark
    assert w.data["wind_speed"].mean() == pytest.approx(2.6)
    for column, code in (("liquid_precip_depth", 999.0), ("liquid_precip_rate", 99.0)):
        assert not (w.data[column] == code).any(), column                    # a code is never a value
    assert w.data["albedo"].mean() == pytest.approx(0.22)


def test_handmade_hours_line_up_with_the_sun(tmp_path):
    """Hour h covers h-1..h: with the sun taken at h - 0.5 the closure GHI = DHI + DNI cos(zenith) holds to the
    rounding; taken at the label it does not. On TMY3 data the same mistake swaps east and west."""
    p = tmp_path / "handmade.epw"
    p.write_bytes(_handmade().encode("latin-1"))
    w = epw.read_epw(p)

    def closure(mid_hour):
        cz = np.clip(np.cos(np.radians(solar.sun_positions_for(w, mid_hour=mid_hour)["zenith"])), 0, 1)
        return np.abs(w.data["dhi"] + w.data["dni"] * cz - w.data["ghi"]).max()
    assert closure(True) < 1.0 < 20 < closure(False)
