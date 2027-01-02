"""Wind from a weather file: the wind rose and the wind case a study should run."""
from __future__ import annotations

import numpy as np

SECTORS = 16
NAMES16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def rose(weather, sectors: int = SECTORS, months: list[int] | None = None,
         hours: tuple[int, int] | None = None, calm: float = 0.5) -> dict:
    """Hours, frequency, mean and 95th-percentile speed per direction sector (10 m, the station's mast)."""
    d = np.asarray(weather["wind_direction"], float)
    s = np.asarray(weather["wind_speed"], float)
    keep = np.isfinite(d) & np.isfinite(s)
    in_period = np.ones(len(d), bool)
    if months:
        in_period &= np.isin(weather.month, list(months))
    if hours:
        h0, h1 = hours
        hr = weather.hour - 1
        in_period &= (hr >= h0) & (hr < h1) if h0 <= h1 else (hr >= h0) | (hr < h1)
    # hours the file has no wind for were filled from the monthly mean: no direction of theirs was ever measured
    gaps = getattr(weather, "gaps", {})
    none = np.zeros(len(d), bool)
    filled = gaps.get("wind_speed", none) | (gaps.get("wind_direction", none) & (s >= calm))
    left_out = int((filled & in_period).sum())
    keep &= in_period & ~filled
    d, s = d[keep] % 360.0, s[keep]
    moving = s >= calm
    width = 360.0 / sectors
    share = _shares(d, moving, sectors)
    out = []
    total = max(int(keep.sum()), 1)
    for k in range(sectors):
        part = share[:, k] * moving
        m = part > 0
        v, part = s[m], part[m]
        n = float(part.sum())
        out.append({"sector": k, "direction_deg": round(k * width, 1),
                    "name": NAMES16[k] if sectors == 16 else f"{k * width:g}",
                    "hours": int(round(n)), "frequency_pct": round(100.0 * n / total, 2),
                    "mean_speed_ms": round(float((v * part).sum() / n), 2) if v.size else 0.0,
                    "p95_speed_ms": round(_percentile(v, part, 0.95), 2) if v.size else 0.0})
    return {"sectors": out, "calm_pct": round(100.0 * float((~moving).sum()) / total, 2), "hours": total,
            "hours_without_record": left_out,
            "mean_speed_ms": round(float(s.mean()), 2) if s.size else 0.0}


def _shares(d: np.ndarray, moving: np.ndarray, sectors: int) -> np.ndarray:
    """(hours, sectors) part of each hour in each sector. Most stations report whole tens of degrees: 350, 0 and 10
    all fall in N but only 20 and 30 in NNE, which makes N, E, S and W look half as windy again. There, each value
    stands for the ten degrees around it and is shared between the sectors these overlap."""
    width = 360.0 / sectors
    if moving.sum() and np.mean(np.abs(d[moving] / 10.0 - np.round(d[moving] / 10.0)) < 1e-6) > 0.95:
        off = np.abs((d[:, None] - np.arange(sectors) * width + 180.0) % 360.0 - 180.0)
        return np.clip((width / 2 + 5.0 - off) / 10.0, 0.0, min(1.0, width / 10.0))
    idx = np.floor(((d + width / 2) % 360.0) / width).astype(int) % sectors
    return (idx[:, None] == np.arange(sectors)).astype(float)


def _percentile(v: np.ndarray, weight: np.ndarray, q: float) -> float:
    order = np.argsort(v)
    at = np.cumsum(weight[order]) - 0.5 * weight[order]
    return float(np.interp(q * weight.sum(), at, v[order]))


STRONG_MIN_PCT = 1.0         # of the hours: below this, a sector's strongest 5 % is an hour or two


def case_from_weather(weather, mode: str = "prevailing", direction: float | None = None, **filters) -> dict:
    """(speed, direction) for a study: prevailing = the most frequent sector at its mean speed; strong = the
    sector with the highest 95th-percentile speed at that speed; annual_mean = prevailing direction at the
    file's mean speed. With ``direction`` the speed is the one of the wind from there."""
    r = rose(weather, **filters)
    secs = r["sectors"]
    if mode not in ("prevailing", "strong", "annual_mean"):
        raise ValueError("mode must be prevailing, strong or annual_mean")
    if direction is not None:
        width = 360.0 / len(secs)
        s = secs[int(((float(direction) + width / 2) % 360.0) // width) % len(secs)]
        if not s["hours"]:
            raise ValueError(f"The weather file has no wind from {float(direction):g} degrees ({s['name']}). Give a speed.")
        speed = s["p95_speed_ms"] if mode == "strong" else s["mean_speed_ms"]
    elif mode == "prevailing":
        s = max(secs, key=lambda x: x["hours"])
        speed = s["mean_speed_ms"]
    elif mode == "strong":
        s = max([x for x in secs if x["frequency_pct"] >= STRONG_MIN_PCT] or secs, key=lambda x: x["p95_speed_ms"])
        speed = s["p95_speed_ms"]
    else:
        s = max(secs, key=lambda x: x["hours"])
        speed = r["mean_speed_ms"]
    if speed < 0.5:
        raise ValueError("The weather file has (almost) no wind in the chosen period")
    return {"speed": float(speed), "direction": float(s["direction_deg"] if direction is None else direction) % 360.0, "sector": s["name"], "mode": mode,
            "frequency_pct": s["frequency_pct"], "rose": r}
