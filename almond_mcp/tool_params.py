"""Parameter types for the MCP tools: each parameter carries its own description, so a tool's docstring need not.

Parameters that several tools share are named here once. How to write them: docs/tool-parameters.md.
tests/test_tool_parameters.py checks that no parameter is left without a description.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field


def one_of(description: str, *values: str) -> Any:
    """A text parameter whose schema lists ``values`` while the call still accepts any text.

    For ``Annotated[str, one_of(...)]``: where the tool takes more than the listed spellings ("" for the default,
    "MDF" for mdf) or reads the value only in some calls; the tool itself refuses what it does not know. Where every
    other value is always refused, use ``Literal``. Never list "": some AI services reject an empty enum value.
    """
    return Field(description=description, json_schema_extra={"enum": list(values)})


Guids = list[str] | None
Months = list[int] | None

# ── environment tools ───────────────────────────────────────────────────────

SHOEBOX_KEYS = ("width, depth, height, sill, overhang, fins, obstruction_height, obstruction_distance (m), orientation "
                "(azimuth the window faces, 180: south), wwr (window-to-wall ratio), glazing (library name)")

EpwPath = Annotated[str, Field(description="Full path of the site's weather file (.epw).")]
ContextGuids = Annotated[Guids, Field(description="Objects that take part (GUIDs); default: all visible.")]
FloorGuids = Annotated[Guids, Field(description="Floor surfaces to put sensors on (GUIDs), unless shoebox.")]
Shoebox = Annotated[dict | None, Field(description=f"Room to study instead of Rhino geometry: {SHOEBOX_KEYS}.")]
Materials = Annotated[dict | None, Field(description=(
    'Overrides: {"<layer path, GUID or library material>": library name, {"reflectance": 0.6} or {"transmittance": 0.5}}; '
    "see list_environment_materials."))]
NorthDeg = Annotated[float | None, Field(description=(
    "True north, degrees counter-clockwise from +Y; default: Rhino's Sun panel (0 for a shoebox)."))]
Month = Annotated[int, Field(ge=1, le=12, description="Month of the year.")]
Day = Annotated[int, Field(ge=1, le=31, description="Day of the month.")]
Quality = Annotated[Literal["draft", "medium", "high"], Field(description="Ray-tracing effort: higher is slower, less noisy.")]
WorkPlane = Annotated[float, Field(description="Sensor height above the floor, m.")]
EdgeOffset = Annotated[float, Field(description="Strip along the walls without sensors, m.")]
GroundReflectance = Annotated[float, Field(ge=0, le=0.95, description="Reflectance of the ground.")]
PointInTime = Annotated[dict | None, Field(description=(
    'For point_in_time: {"month": 6, "day": 21, "hour": 12, "sky": "epw"}. sky: epw (the weather file), cie_overcast, uniform '
    "or cie_1 to cie_15; all but epw also take horizontal_illuminance and direct_normal_illuminance (lux; default 10000 and 0)."))]
ShowInRhino = Annotated[bool, Field(description="Draw the result in Rhino (not for a shoebox).")]
RunLabel = Annotated[str, Field(description="Name of the run.")]
Background = Annotated[bool, Field(description=(
    "For long studies: return a job_id at once, to poll with get_environment_run."))]

# ── manufacture tools ───────────────────────────────────────────────────────

AddToRhino = Annotated[bool, Field(description="false: only write the files and the report.")]
ReplaceEarlier = Annotated[bool, Field(description="Delete this tool's earlier output from the document first.")]
OutputDir = Annotated[str, Field(description="Folder for the files; default: a new one in the Almond data directory.")]

# ── library tools ───────────────────────────────────────────────────────────

GeneratedAssetId = Annotated[str, Field(description="Library model, e.g. gen-park-bench-1 (search_generated_assets).")]
UseClearances = Annotated[bool, Field(description="Fit the space needed to use the item, not only the item.")]
DefinitionId = Annotated[str, Field(description="From list_parametric_definitions.")]

# ── structure tools ─────────────────────────────────────────────────────────


def listed(*values: str) -> Any:
    """Text with listed values, for a union such as ``listed("a", "b") | None``. Like one_of, any text is accepted."""
    return Annotated[str, Field(json_schema_extra={"enum": list(values)})]


ReferenceId = Annotated[str, Field(description="From list_structural_references, e.g. portal.")]
ReferenceParameters = Annotated[dict | None, Field(description=(
    'Parameters to change, e.g. {"storeys": 3, "bay": 7.5}; get_structural_reference lists them with their ranges.'))]

StructureType = Annotated[str, one_of(
    "beam, frame: each member's deflection is checked against its own span; the others against the whole structure's. "
    "truss: no storey drift check.",
    "beam", "truss", "shell", "frame", "canopy", "gridshell", "membrane", "highrise")]
StructureMaterial = Annotated[str, one_of(
    "Material of all members; grades assumed: Steel S235, Concrete C30/37, Wood C24.",
    "Steel", "S355", "Concrete", "Wood", "Aluminium")]
StructureEngine = Annotated[str, one_of(
    "auto: Almond's own frame solver, Karamba where that cannot run (shells). karamba (BETA) needs Karamba3D 3.1.",
    "auto", "native", "karamba")]
TotalLoad = Annotated[float, Field(description=(
    "Total variable load, kN, 0 or more, shared equally by the unsupported nodes, downward."))]
SelfWeight = Annotated[bool, Field(description="Include the members' own weight.")]
FixedSupports = Annotated[bool, Field(description=(
    "true: fixed, false: pinned; for supports without a type of their own (set_support_type)."))]
AssetLoads = Annotated[bool, Field(description=(
    "Add placed library assets' weight and in-use contents (a filled bathtub) where they stand on or hang from the "
    "frame. Native engine."))]
LoadsScene = Annotated[str, Field(description=(
    "With asset_loads: scene to read the placements from; default: Rhino objects tagged with an asset id."))]
FloorLoad = Annotated[float, Field(description=(
    "Imposed floor load, kN/m2 (homes: 2.0), on every bay enclosed by beams. It already covers furniture and people: "
    "set load_kn to 0, and use asset_loads for heavy items only. Native engine."))]
FloorDead = Annotated[float, Field(description="Floor build-up and finishes, kN/m2, on the same bays. Native engine.")]
DesignBasis = Annotated[str, one_of(
    "en1990: deflection at G + Q, strength at factored loads (ULS). unfactored: both at G + Q, as Karamba always does.",
    "en1990", "unfactored")]
UlsCombination = Annotated[listed("6.10", "6.10ab") | None, Field(description=(
    "6.10ab: the worse of 6.10a and 6.10b per member. Default: the design code's choice; a code that prescribes one "
    "keeps it."))]
Connections = Annotated[str, one_of(
    "simple: beams pinned where they stop, braces pinned, columns continuous; closer to usual bolted steel and timber. "
    "rigid can flatter beam deflection. A curve's almond:release user text (pinned, pinned_start, pinned_end, rigid) "
    "wins. Native engine.", "rigid", "simple")]
Stability = Annotated[str, one_of(
    "auto: alpha_cr with sway imperfections; below 10 a second-order analysis with bow imperfections, at 1 or less a "
    "fail. off: first-order, without any of these. Native engine.", "auto", "off")]
DesignCode = Annotated[str, Field(description=(
    "Profile for load factors, partial factors and deflection limit, from list_design_codes; off: no factors."))]
Fabrication = Annotated[str, one_of(
    "Hollow sections: hot_finished (EN 10210) raises buckling resistance by up to about 23 %; only when specified. "
    "cold_formed: EN 10219. Native engine.", "cold_formed", "hot_finished")]
LateralRestraint = Annotated[str, one_of(
    "Steel I-section beams: joints checks lateral-torsional buckling between joints. continuous skips that check: only "
    "where a deck, slab or bracing holds the compression flange. Native engine.", "joints", "continuous")]
