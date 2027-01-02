"""The low- and high-mass base cases of ASHRAE Standard 140 / BESTEST as Almond zones.

Specification: J. Neymark, R. Judkoff et al., "Update of ASHRAE Standard 140 Section 5.2 and Related Sections
(BESTEST Building Thermal Fabric Test Cases)", ANL-20/26 / NREL/TP-5500-77628, 2020,
https://doi.org/10.2172/1643690. Only numbers are used.

How the cases are put into Almond, fixed before looking at any result:
- wall, roof and floor come from their layers through ``constructions`` (ISO 6946 films, EN ISO 13786 heat
  capacity), as for a user's room. BESTEST's own films give lower U-values (wall 0.418 against 0.51);
- the window takes the specification's U = 2.10 W/m2K and normal-incidence g (SHGC) = 0.769, no frame;
- infiltration is 0.5 ach at 1650 m. Almond's air has sea-level density, so the specification's value for
  such programs, 0.414 ach, applies;
- 200 W of internal gains all year; heating below 20 C and cooling above 27 C on the air temperature.
Almond cannot follow the specification's surface coefficients, the 60/40 radiative split of the gains or the
angle-dependent glass: ISO 13790 fixes those (gains 50/50, g times 0.9)."""
from __future__ import annotations

import numpy as np

from almond_mcp.environment import rooms, thermal
from almond_mcp.environment.scene import Material, Scene

_LAYERS = {   # name: conductivity W/mK, density kg/m3, specific heat J/kgK
    "plasterboard": (0.16, 950, 840), "fiberglass": (0.04, 12, 840), "wood siding": (0.14, 530, 900),
    "timber floor": (0.14, 650, 1200), "floor insulation": (0.04, 1e-3, 1.0), "roof deck": (0.14, 530, 900),
    "concrete block": (0.51, 1400, 1000), "foam": (0.04, 10, 1400), "concrete slab": (1.13, 1400, 1000),
}
MATERIALS = {n: {"id": n, "name": n, "conductivity": k, "density": r, "specific_heat": c, "solar_absorptance": 0.6}
             for n, (k, r, c) in _LAYERS.items()}


def _assembly(kind, *layers):                                              # outside to inside, thickness in m
    return {"kind": kind, "layers": [{"material": m, "thickness_m": t} for m, t in layers]}


_ROOF = _assembly("roof", ("roof deck", 0.019), ("fiberglass", 0.1118), ("plasterboard", 0.010))
CASES = {
    "600": {"wall": _assembly("wall_external", ("wood siding", 0.009), ("fiberglass", 0.066), ("plasterboard", 0.012)),
            "roof": _ROOF, "exposed_floor": _assembly("floor_exposed", ("floor insulation", 1.003), ("timber floor", 0.025))},
    "900": {"wall": _assembly("wall_external", ("wood siding", 0.009), ("foam", 0.0615), ("concrete block", 0.100)),
            "roof": _ROOF, "exposed_floor": _assembly("floor_exposed", ("floor insulation", 1.007), ("concrete slab", 0.080))},
}


def settings(free_float: bool = False) -> thermal.Settings:
    return thermal.Settings(infiltration_ach=0.414, ventilation_ach=0, setback=False, schedule="always",
                            heating_setpoint=None if free_float else 20, cooling_setpoint=None if free_float else 27,
                            occupancy_w_m2=0, equipment_w_m2=200 / 48, lighting_w_m2=0,
                            window_u=2.10, window_g=0.769, frame_fraction=0)


def zone(case: str, weather) -> thermal.Zone:
    """8 x 6 x 2.7 m, 12 m2 of south glass in two 3 x 2 m panes, the floor 1 m off the ground (outdoor air).
    ``constructions.materials`` must return ``MATERIALS``."""
    v = np.array([[x, y, z] for z in (1.0, 3.7) for x, y in ((0, 0), (8, 0), (8, 6), (0, 6))], float)
    t = np.array([[0, 3, 2], [0, 2, 1], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    panes = [{"name": "south", "triangles": [[0, 1, 2], [0, 2, 3]],
              "vertices": [[x, 0, 1.2], [x + 3, 0, 1.2], [x + 3, 0, 3.2], [x, 0, 3.2]]} for x in (0.5, 4.5)]
    z = thermal.zone_from_mesh(f"case {case}", v, t, panes, ground_z=0.0, samples_per_surface=64)
    for s in z.surfaces:
        s.construction = CASES[case].get(s.kind, "")
    z.mass = rooms.zone_mass(z)
    scene = Scene(v, t, np.zeros(len(t), int), np.zeros(len(t), int), [Material("walls", "opaque", reflectance=0.4)])
    thermal.solar_on_surfaces([z], scene, weather, ground_reflectance=0.2)
    thermal.apply_construction(z, settings())
    return z
