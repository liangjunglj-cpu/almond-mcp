"""Atmospheric boundary layer: terrain roughness, the neutral log-law inlet, the transfer of a weather
station's 10 m wind to the site, and the closure that keeps the profile in balance through the domain.

Sources (equations only):
- EN 1991-1-4:2005, 4.3.2 and Table 4.1: terrain categories and roughness lengths z0.
- Richards & Hoxey 1993, "Appropriate boundary conditions for computational wind engineering models
  using the k-epsilon turbulence model", JWEIA 46-47: the log-law inlet with constant friction velocity.
- Blocken, Stathopoulos & Carmeliet 2007, "CFD simulation of the atmospheric boundary layer: wall function
  problems", Atmos. Environ. 41: the horizontal-homogeneity requirement tested in tests/test_wind.py.
- Wieringa 1986, "Roughness-dependent geographical interpolation of surface wind speed averages", QJRMS
  112: transferring a station wind through a blending height (60 m) to another roughness.

The closure: the eddy viscosity is a mixing length times the resolved strain rate, nu_t = l^2 |S|, with
l = kappa (z + z0) sqrt(1 - z / H_top) in the free stream (H_top = domain height, slip lid), limited near
buildings by kappa times the wall distance, and never below the Smagorinsky length C_s * dx. With a uniform
driving force u*^2 / H_top and the log-law wall stress at the ground, the log-law inlet is then an exact
steady solution of the horizontally homogeneous flow, so the approach profile reaches the buildings
unchanged (the test checks this).
"""
from __future__ import annotations

import math

import numpy as np

from .lattice import KAPPA

# EN 1991-1-4 Table 4.1 (z0 in m); 0 = sea, IV = city centre
TERRAIN = {
    "0": {"z0": 0.003, "label": "Sea or coastal area exposed to the open sea"},
    "I": {"z0": 0.01, "label": "Lakes or flat land with negligible vegetation"},
    "II": {"z0": 0.05, "label": "Low vegetation, isolated obstacles (open country, airfields)"},
    "III": {"z0": 0.3, "label": "Regular vegetation or buildings, suburbs, villages"},
    "IV": {"z0": 1.0, "label": "City centre: at least 15 % covered by buildings above 15 m"},
}
STATION_Z0 = 0.03            # a standard met-station mast in open terrain (WMO), between categories I and II
BLEND_HEIGHT = 60.0          # m, Wieringa's blending height
SMAGORINSKY = 0.17           # C_s, as a mixing-length floor in cell units


def terrain_z0(category: str | float) -> float:
    if isinstance(category, (int, float)):
        z0 = float(category)
    else:
        key = str(category).strip().upper()
        if key not in TERRAIN:
            try:                                            # a roughness length, as text from a tool call or a form
                return terrain_z0(float(key))
            except ValueError as exc:
                if "Roughness" in str(exc):
                    raise
            raise ValueError(f"Unknown terrain category {category!r}; use one of {list(TERRAIN)} or a roughness length in m")
        z0 = TERRAIN[key]["z0"]
    if not 1e-4 <= z0 <= 3.0:
        raise ValueError("Roughness length z0 must be between 0.0001 and 3 m")
    return z0


def friction_velocity(speed: float, height: float, z0: float) -> float:
    return KAPPA * speed / math.log((height + z0) / z0)


def log_speed(z: np.ndarray | float, ustar: float, z0: float) -> np.ndarray:
    z = np.maximum(np.asarray(z, dtype=float), 0.0)
    return ustar / KAPPA * np.log((z + z0) / z0)


def station_to_site(speed_10m: float, z0_site: float, z0_station: float = STATION_Z0,
                    blend: float = BLEND_HEIGHT) -> float:
    """The site's friction velocity for a station's 10 m mean wind: equal speeds at the blending height."""
    u_blend = log_speed(blend, friction_velocity(speed_10m, 10.0, z0_station), z0_station)
    return friction_velocity(float(u_blend), blend, z0_site)


def mixing_length(z_above_ground: np.ndarray, z_abs: np.ndarray, top: float, z0: float) -> np.ndarray:
    """ABL mixing length (m) at height z above the local ground (z_abs above the domain floor)."""
    lid = np.sqrt(np.clip(1.0 - np.asarray(z_abs, float) / top, 0.0, 1.0))
    return KAPPA * (np.maximum(np.asarray(z_above_ground, float), 0.0) + z0) * lid


def wall_coefficient(dx: float, z0: float) -> float:
    """c_w in tau_wall = rho c_w |u1| u1 for the first cell centre (dx / 2 above the ground face)."""
    return (KAPPA / math.log((0.5 * dx + z0) / z0)) ** 2
