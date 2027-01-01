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
    if months:
        keep &= np.isin(weather.month, list(months))
    if hours:
        h0, h1 = hours
        hr = weather.hour - 1
        keep &= (hr >= h0) & (hr < h1) if h0 <= h1 else (hr >= h0) | (hr < h1)
    d, s = d[keep], s[keep]
    moving = s >= calm
    width = 360.0 / sectors
    idx = (np.floor(((d + width / 2) % 360.0) / width)).astype(int) % sectors
    out = []
    total = max(int(keep.sum()), 1)
    for k in range(sectors):
        m = moving & (idx == k)
        v = s[m]
        out.append({"sector": k, "direction_deg": round(k * width, 1),
                    "name": NAMES16[k] if sectors == 16 else f"{k * width:g}",
                    "hours": int(m.sum()), "frequency_pct": round(100.0 * m.sum() / total, 2),
                    "mean_speed_ms": round(float(v.mean()), 2) if v.size else 0.0,
                    "p95_speed_ms": round(float(np.percentile(v, 95)), 2) if v.size else 0.0})
    return {"sectors": out, "calm_pct": round(100.0 * float((~moving).sum()) / total, 2), "hours": total,
            "mean_speed_ms": round(float(s.mean()), 2) if s.size else 0.0}


def case_from_weather(weather, mode: str = "prevailing", **filters) -> dict:
    """(speed, direction) for a study: prevailing = the most frequent sector at its mean speed; strong = the
    sector with the highest 95th-percentile speed at that speed; annual_mean = prevailing direction at the
    file's mean speed."""
    r = rose(weather, **filters)
    secs = r["sectors"]
    if mode == "prevailing":
        s = max(secs, key=lambda x: x["hours"])
        speed = s["mean_speed_ms"]
    elif mode == "strong":
        s = max(secs, key=lambda x: x["p95_speed_ms"])
        speed = s["p95_speed_ms"]
    elif mode == "annual_mean":
        s = max(secs, key=lambda x: x["hours"])
        speed = r["mean_speed_ms"]
    else:
        raise ValueError("mode must be prevailing, strong or annual_mean")
    if speed < 0.5:
        raise ValueError("The weather file has (almost) no wind in the chosen period")
    return {"speed": float(speed), "direction": float(s["direction_deg"]), "sector": s["name"], "mode": mode,
            "frequency_pct": s["frequency_pct"], "rose": r}
