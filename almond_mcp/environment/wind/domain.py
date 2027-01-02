"""The computational domain for one wind direction: the site rotated so the wind blows along lattice +x,
sized from the tallest building, voxelised, with the inlet profile, wall-stress and mixing-length fields.

Domain size follows the practice guidelines in spirit (Franke et al. 2007, COST Action 732; Tominaga et al.
2008, AIJ guidelines): inlet, sides and lid several building heights H away, the outlet further downstream.
"guideline" uses the published distances (5H / 15H / 5H / 6H); "compact", the default, uses 3H / 8H / 3H /
4H so a whole site fits a GPU at useful resolution, and the result reports the blockage ratio so the
consequence is visible (the guidelines ask for under 3 %).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from . import abl, lattice as L, voxel

MARGINS = {   # upstream, downstream, lateral, lid height - in building heights H
    "compact": (3.0, 8.0, 3.0, 4.0),
    "guideline": (5.0, 15.0, 5.0, 6.0),
}
MIN_MARGIN_M = 20.0
U_LATTICE_TOP = 0.1          # inlet speed at the lid in lattice units (Mach ~0.17)
NU_AIR = 1.5e-5              # m2/s
# Whole words: "Academy", "Demolition" and "Background" are not ground, and neither is the ground floor of a building.
TERRAIN_NAMES = re.compile(r"(?<![^\W\d_])(?:\w*terrain\w*|ground(?:[ _-]?(?:plane|surface|mesh))?"
                           r"(?![ _-]*(?:floors?|levels?|beams?|store?ys?|stories)(?![^\W\d_]))"
                           r"|topo(?:graph\w*)?|landscape|gelaende|gelände|contours?|dtm|dem|site[ _-]?surface)(?![^\W\d_])", re.I)


@dataclass
class Body:
    vertices: np.ndarray            # (n, 3) metres, world
    faces: np.ndarray               # (m, 3) int
    kind: str = "building"          # building | terrain
    name: str = ""
    guid: str = ""


def bodies_from_export(data: dict, terrain_guids: list[str] | None = None) -> list[Body]:
    """Bodies from the environment export JSON (rhino.export_script). Terrain is what terrain_guids names and
    every object whose layer or name says terrain / ground / topo / landscape. What the other environment studies
    leave out (annotation, "ignore") and the volumes of open-air rooms are left out here too."""
    from ..rhino import RESULT_ROOT
    from ..scene import classify
    scale = float(data.get("units_to_m", 1.0))
    tset = {str(g).lower() for g in (terrain_guids or [])}
    out = []
    for o in data.get("objects", []):
        v = np.asarray(o.get("vertices", []), dtype=float).reshape(-1, 3) * scale
        f = np.asarray(o.get("faces", []), dtype=np.int64).reshape(-1, 3)
        if len(f) == 0:
            continue
        if str(o.get("layer") or "").startswith(RESULT_ROOT):        # an earlier result, picked up with "select all"
            continue
        if (str(o.get("room_enclosure") or "").strip().lower() == "open"
                or classify([str(o.get("layer") or ""), str(o.get("name") or "")], str(o.get("env_material") or ""))[0] == "ignore"):
            continue
        guid = str(o.get("guid", ""))
        text = f"{o.get('layer', '')} {o.get('name', '')}"
        kind = "terrain" if (guid.lower() in tset or TERRAIN_NAMES.search(text)) else "building"
        out.append(Body(v, f, kind, str(o.get("name") or o.get("layer") or ""), guid))
    return out


@dataclass
class Wind:
    speed: float                    # m/s at reference_height
    direction: float                # degrees clockwise from north, where the wind comes FROM
    reference_height: float = 10.0
    reference: str = "station"      # station: a weather-file / met-mast wind in open terrain; site: at the site
    terrain: str | float = "III"    # site roughness: EN 1991-1-4 category or z0 in metres
    north_deg: float = 0.0          # angle from +Y to true north, counter-clockwise positive

    def validate(self) -> None:
        if not 0.5 <= float(self.speed) <= 60.0:
            raise ValueError("Wind speed must be between 0.5 and 60 m/s")
        if not 2.0 <= float(self.reference_height) <= 200.0:
            raise ValueError("Reference height must be between 2 and 200 m")
        if self.reference not in ("station", "site"):
            raise ValueError("reference must be 'station' or 'site'")


@dataclass
class Domain:
    dx: float
    shape: tuple[int, int, int]                 # (nz, ny, nx)
    flow: np.ndarray                            # world unit vector the wind blows towards (x, y)
    lateral: np.ndarray                         # world unit vector of lattice +y
    origin: np.ndarray                          # (r_x, r_y) of lattice x = y = 0 along (flow, lateral)
    floor_z: float                              # world z of the lattice floor
    setup: L.Setup
    ground: np.ndarray                          # (ny, nx) ground height in cells above the floor
    surface: np.ndarray                         # (ny, nx) the same, where the ground really is (not rounded to cells)
    buildings: np.ndarray                       # (nz, ny, nx) bool
    region: tuple[int, int, int, int]           # ix0, ix1, iy0, iy1 (inclusive) of the site
    z0: float
    ustar: float                                # m/s, site friction velocity
    scale: float                                # m/s per lattice velocity unit
    height: float                               # tallest building above the ground, m
    info: dict = field(default_factory=dict)

    @property
    def dt(self) -> float:
        return self.dx / self.scale

    def to_world(self, X: np.ndarray, Y: np.ndarray, Z: np.ndarray) -> np.ndarray:
        """Lattice coordinates (cells, origin at the corner of cell 0) -> world points (..., 3) in metres."""
        rx = self.origin[0] + np.asarray(X, float) * self.dx
        ry = self.origin[1] + np.asarray(Y, float) * self.dx
        x = rx * self.flow[0] + ry * self.lateral[0]
        y = rx * self.flow[1] + ry * self.lateral[1]
        return np.stack([x, y, self.floor_z + np.asarray(Z, float) * self.dx], axis=-1)

    def to_lattice(self, p: np.ndarray) -> np.ndarray:
        p = np.asarray(p, float)
        rx = p[..., 0] * self.flow[0] + p[..., 1] * self.flow[1]
        ry = p[..., 0] * self.lateral[0] + p[..., 1] * self.lateral[1]
        return np.stack([(rx - self.origin[0]) / self.dx, (ry - self.origin[1]) / self.dx,
                         (p[..., 2] - self.floor_z) / self.dx], axis=-1)

    def inlet_speed(self, z_above_ground: float) -> float:
        """Undisturbed approach-flow speed (m/s) at a height above the ground."""
        return float(abl.log_speed(z_above_ground, self.ustar, self.z0))

    def reynolds_note(self) -> str:
        return (f"{self.height / self.dx:.0f} cells per building height, {1.5 / self.dx:.1f} cells below 1.5 m")


def flow_vectors(direction_deg: float, north_deg: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """(flow, lateral): the world direction the wind blows towards, and lattice +y (left of the flow)."""
    toward = math.radians(float(direction_deg) + 180.0 - float(north_deg))
    flow = np.array([math.sin(toward), math.cos(toward)])
    return flow, np.array([-flow[1], flow[0]])


def plan(bodies: list[Body], wind: Wind, cells: int = 4_000_000, dx: float | None = None,
         margins: str = "compact", min_dx: float = 0.25) -> dict:
    """Size the domain without building it: dx, lattice shape, extents (for estimates in the panel)."""
    if margins not in MARGINS:
        raise ValueError(f"margins must be one of {list(MARGINS)}")
    flow, lat = flow_vectors(wind.direction, wind.north_deg)
    b = [x for x in bodies if x.kind == "building"] or bodies
    if not b:
        raise ValueError("No geometry to analyse")
    allv = np.concatenate([x.vertices for x in bodies])
    bv = np.concatenate([x.vertices for x in b])
    floor = float(allv[:, 2].min())
    height = float(bv[:, 2].max() - floor)
    if height < 1.0:
        raise ValueError(f"The buildings are only {height:.2g} m tall, so there is nothing to study. Check the units of the model.")
    rx, ry = bv[:, :2] @ flow, bv[:, :2] @ lat
    up, down, side, lid = (max(MIN_MARGIN_M, m * height) for m in MARGINS[margins])
    lid = max(lid, height + MIN_MARGIN_M)
    lx = float(rx.max() - rx.min()) + up + down
    ly = float(ry.max() - ry.min()) + 2 * side
    lz = lid
    given = dx is not None
    if not given:
        dx = (lx * ly * lz / max(int(cells), 1000)) ** (1.0 / 3.0)
        dx = max(float(min_dx), math.ceil(dx * 100) / 100)
    dx = float(dx)
    if not given and dx > 50.0:
        raise ValueError(f"The site is {lx / 1000:.0f} km long and the tallest building {height:.0f} m: too large to study. "
                         "Check the units of the model.")
    if not 0.05 <= dx <= 50.0:
        raise ValueError("Cell size must be between 0.05 and 50 m")
    shape = lambda: [max(8, int(math.ceil(v / dx))) for v in (lx, ly, lz)]
    nx, ny, nz = shape()
    while not given and nx * ny * nz > max(int(cells), 1000) and dx < 50.0:       # rounding up must not pass the budget:
        dx = round(dx + 0.01, 2)                                    # it can be the largest buffer the card allows
        nx, ny, nz = shape()
    return {"dx": dx, "shape": (nz, ny, nx), "cells": nx * ny * nz, "floor": floor, "height": height,
            "origin": (float(rx.min()) - up, float(ry.min()) - side), "flow": flow, "lateral": lat,
            "margins_m": {"upstream": up, "downstream": down, "lateral": side, "top": lz},
            "site_rx": (float(rx.min()), float(rx.max())), "site_ry": (float(ry.min()), float(ry.max()))}


def _triangles_cells(body: Body, p: dict) -> np.ndarray:
    v = body.vertices
    rx = (v[:, :2] @ p["flow"] - p["origin"][0]) / p["dx"]
    ry = (v[:, :2] @ p["lateral"] - p["origin"][1]) / p["dx"]
    rz = (v[:, 2] - p["floor"]) / p["dx"]
    return np.stack([rx, ry, rz], axis=-1)[body.faces]


def abl_setup(flags: np.ndarray, ground: np.ndarray, buildings: np.ndarray, dx: float, z0: float,
              ustar: float) -> tuple[L.Setup, float]:
    """(lattice setup, m/s per lattice velocity) for an ABL over the given solids: log-law inlet, wall
    stress on rough ground, mixing length limited by building distance, driving force u*^2 / H."""
    nz, ny, nx = flags.shape
    top = nz * dx
    scale = float(abl.log_speed(top, ustar, z0)) / U_LATTICE_TOP
    kc = np.arange(nz, dtype=np.float64)[:, None, None] + 0.5              # cell centres, cells above the floor
    z_above = (kc - ground[None]) * dx
    lm_abl = abl.mixing_length(z_above, kc * dx, top, z0) / dx
    if buildings.any():
        d = voxel.distance(buildings)
        lmix = np.minimum(lm_abl, L.KAPPA * np.maximum(d - 0.5, 0.5))
    else:
        lmix = lm_abl
    lmix = np.maximum(lmix, abl.SMAGORINSKY).astype(np.float32)
    lmix[(flags & L.SOLID) > 0] = 0.0

    fluid = (flags & L.SOLID) == 0
    on_ground = np.zeros(flags.shape, bool)
    on_ground[0] = True
    on_ground[1:] = (flags[:-1] & L.GROUND) > 0
    cwall = np.where(on_ground & fluid, abl.wall_coefficient(dx, z0), 0.0).astype(np.float32)

    zin = z_above[:, :, 0]                                                 # (nz, ny) at the inlet column
    uin = np.zeros((nz, ny, 3), np.float32)
    uin[..., 0] = np.where(fluid[:, :, 0] & (zin > 0), abl.log_speed(zin, ustar, z0) / scale, 0.0)

    nu_lat = NU_AIR * (dx / scale) / dx ** 2
    setup = L.Setup(flags=flags, lmix=lmix, cwall=cwall, uin=uin, tau0=0.5 + 3.0 * max(nu_lat, 1e-5),
                    fx=(ustar / scale) ** 2 / nz, xmode=L.X_INOUT, ymode=L.Y_SLIP, zbot=L.Z_SLIP, ztop=L.Z_SLIP)
    return setup, scale


def build(bodies: list[Body], wind: Wind, cells: int = 4_000_000, dx: float | None = None,
          margins: str = "compact", site_margin: float | None = None) -> Domain:
    wind.validate()
    p = plan(bodies, wind, cells, dx, margins)
    dx, (nz, ny, nx) = p["dx"], p["shape"]
    shape = (nz, ny, nx)
    build_tris = [_triangles_cells(b, p) for b in bodies if b.kind == "building"]
    terr_tris = [_triangles_cells(b, p) for b in bodies if b.kind == "terrain"]
    buildings = voxel.solid_cells(np.concatenate(build_tris) if build_tris else np.zeros((0, 3, 3)), shape)
    terrain = voxel.solid_cells(np.concatenate(terr_tris) if terr_tris else np.zeros((0, 3, 3)), shape)
    buildings &= ~terrain
    # ground height per column: contiguous terrain cells from the floor
    run = np.cumprod(terrain, axis=0)
    ground = run.sum(axis=0).astype(np.int32)                         # (ny, nx), cells
    # the real surface, to draw on: cells round it by up to half a cell. Further off is not ground (a bridge above).
    top = voxel.top_surface(np.concatenate(terr_tris), ny, nx) if terr_tris else np.full((ny, nx), np.nan)
    surface = np.where(np.abs(top - ground) <= 1.0, top, ground.astype(float))

    flags = np.zeros(shape, np.uint8)
    flags[buildings] = L.SOLID
    flags[terrain] = L.SOLID | L.GROUND

    z0 = abl.terrain_z0(wind.terrain)
    if wind.reference == "station":
        ustar = abl.station_to_site(float(wind.speed) * (math.log(10.0 / abl.STATION_Z0)
                                                         / math.log(wind.reference_height / abl.STATION_Z0)), z0)
    else:
        ustar = abl.friction_velocity(float(wind.speed), float(wind.reference_height), z0)
    setup, scale = abl_setup(flags, ground, buildings, dx, z0, ustar)
    fluid = (flags & L.SOLID) == 0

    # the site region (what is shown): buildings plus a margin
    sm = max(15.0, 0.5 * p["height"]) if site_margin is None else float(site_margin)
    (sx0, sx1), (sy0, sy1) = p["site_rx"], p["site_ry"]
    ix0 = max(1, int((sx0 - sm - p["origin"][0]) / dx))
    ix1 = min(nx - 2, int(math.ceil((sx1 + sm - p["origin"][0]) / dx)))
    iy0 = max(0, int((sy0 - sm - p["origin"][1]) / dx))
    iy1 = min(ny - 1, int(math.ceil((sy1 + sm - p["origin"][1]) / dx)))

    frontal = (buildings.any(axis=2)).sum() * dx * dx
    info = {"cells": int(nz * ny * nx), "fluid_cells": int(fluid.sum()), "margins": margins,
            "margins_m": {k: round(v, 1) for k, v in p["margins_m"].items()},
            "blockage_pct": round(float(100.0 * frontal / (ny * nz * dx * dx)), 2),
            "z0_m": z0, "ustar_ms": round(ustar, 3), "dt_s": round(dx / scale, 5),
            "terrain_bodies": sum(b.kind == "terrain" for b in bodies),
            "building_bodies": sum(b.kind == "building" for b in bodies)}
    return Domain(dx=dx, shape=shape, flow=p["flow"], lateral=p["lateral"], origin=np.array(p["origin"]),
                  floor_z=p["floor"], setup=setup, ground=ground, surface=surface, buildings=buildings,
                  region=(ix0, ix1, iy0, iy1), z0=z0, ustar=ustar, scale=scale, height=p["height"], info=info)
