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
