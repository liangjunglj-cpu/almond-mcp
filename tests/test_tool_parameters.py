"""Every tool parameter describes itself (docs/tool-parameters.md), and listing values never refuses a call that worked."""
import asyncio
import json
import re

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from almond_mcp import (block_drawing, drafting, ec3, frame_solver, native_structure,
                        server, structure_study, tool_catalogue as catalogue)
from almond_mcp.environment import codes, comfort, constructions, daylight, lighting, rooms, thermal
from almond_mcp.environment.wind import domain as wind_domain, run as wind_run
from almond_mcp.ghx_parser import CAPSULE_CAPABILITIES
from almond_mcp.manufacture import gcode, infill, laser_cut, print_3d

# Tools whose parameters are still described in the docstring: none, and a new tool never goes on this list.
NOT_YET_DONE: set[str] = set()

TOOLS = {t.name: t for t in asyncio.run(server.mcp.list_tools(run_middleware=False))}
RECORDS = asyncio.run(catalogue.records(server.mcp))
DONE = sorted(set(TOOLS) - NOT_YET_DONE)


def parameters(name: str) -> dict:
    return TOOLS[name].parameters.get("properties", {})


def bare(name: str) -> list[str]:
    return [p for p, schema in parameters(name).items() if not schema.get("description", "").strip()]


def values(schema: dict) -> list[str] | None:
    """The values a parameter lists: its own, a branch's when it may also be left out, or a list's items."""
    for part in (schema, *schema.get("anyOf", ())):
        if "enum" in part or "enum" in part.get("items", {}):
            return part.get("enum") or part["items"]["enum"]
    return None


def call(name: str, **arguments) -> dict:
    async def go():
        async with Client(server.mcp) as client:
            return (await client.call_tool(name, arguments)).content[0].text
    return json.loads(asyncio.run(go()))


@pytest.fixture
def no_rhino(monkeypatch):
    """Past its own checks a tool asks Rhino, which says no: so this message means the arguments were accepted."""
    def refuse(*_args, **_kwargs):
        raise ConnectionRefusedError
    monkeypatch.setattr(server, "_send_and_receive", refuse)


@pytest.mark.parametrize("name", DONE)
def test_every_parameter_is_described(name):
    assert not bare(name), f"{name}: no description on {', '.join(bare(name))} (docs/tool-parameters.md)"


def test_the_not_yet_done_list_has_no_finished_or_unknown_tools():
    assert not NOT_YET_DONE - set(TOOLS)
    # Newer FastMCP fills descriptions in from "Args:" in a docstring, so a tool counts as finished without one.
    finished = [n for n in NOT_YET_DONE if not bare(n) and "Args:" not in (TOOLS[n].fn.__doc__ or "")]
    assert not finished, f"described: delete from NOT_YET_DONE: {', '.join(sorted(finished))}"


@pytest.mark.parametrize("name", DONE)
def test_documentation_is_on_the_parameter_not_in_the_docstring(name):
    tool = TOOLS[name]
    assert "Args:" not in (tool.fn.__doc__ or "")
    # The first sentence is all that menus and search results show.
    text = catalogue.summary(RECORDS[name], 1000)
    assert 20 < len(text) <= 160, text


@pytest.mark.parametrize("name", DONE)
def test_listed_values_are_usable(name):
    for parameter, schema in parameters(name).items():
        known = values(schema)
        if known is None:
            continue
        assert "" not in known, f"{name}.{parameter}: some AI services reject an empty enum value"
        assert all(isinstance(v, str) for v in known), f"{name}.{parameter}: some AI services take text values only"
        assert len(known) == len(set(known))
        default = schema.get("default")
        assert default in (None, "") or default in known
        if default == "":
            assert "efault" in schema["description"], f"{name}.{parameter}: say what leaving it out means"


STRUCTURE = ("validate_structure", "visualize_structure")
SOLVERS = (*STRUCTURE, "analyze_structural_reference")
EGRESS = server.construction_library.reference["egress_rules"]
ENUMS = [
    ("analyze_daylight", "quality", daylight.QUALITY), ("compare_daylight_cases", "quality", daylight.QUALITY),
    ("analyze_solar_radiation", "quality", daylight.QUALITY), ("analyze_rooms", "quality", daylight.QUALITY),
    ("analyze_thermal", "construction", thermal.CONSTRUCTIONS), ("analyze_rooms", "construction", thermal.CONSTRUCTIONS),
    ("analyze_thermal", "schedule", thermal.SCHEDULES), ("analyze_rooms", "schedule", thermal.SCHEDULES),
    ("analyze_thermal", "thermal_mass", thermal.MASS_CLASSES), ("analyze_thermal", "lighting_control", lighting.MODES),
    ("comfort_setpoints", "category", comfort.PMV_CATEGORIES), ("list_constructions", "kind", constructions.KINDS),
    ("define_room", "use", rooms.ROOM_USES), ("check_envelope", "pack", codes.PACK_OPTIONS),
    ("analyze_rooms", "envelope_pack", codes.PACK_OPTIONS),
    ("analyze_wind", "margins", wind_domain.MARGINS), ("analyze_wind", "resolution", wind_run.PRESETS["gpu"]),
    ("prepare_laser_cut", "material", laser_cut.MATERIAL_TYPES), ("prepare_laser_cut", "labels", laser_cut.LABEL_MODES),
    ("prepare_laser_cut", "label_format", laser_cut.LABEL_FORMATS), ("prepare_laser_cut", "rotation", laser_cut.ROTATIONS),
    ("prepare_laser_cut", "colour_by", laser_cut.COLOUR_BY),
    ("prepare_3d_print", "printer", print_3d.PRINTERS), ("prepare_3d_print", "filament", print_3d.FILAMENTS),
    ("prepare_3d_print", "infill_pattern", infill.PATTERNS), ("prepare_3d_print", "supports", print_3d.SUPPORTS),
    ("prepare_3d_print", "brim", print_3d.BRIMS), ("prepare_3d_print", "gcode_flavour", gcode.FLAVOURS),
    *[(tool, name, structure_study.CHOICES[name]) for tool in SOLVERS
      for name in ("connections", "stability", "design_basis", "fabrication")],
    *[(tool, "uls_combination", ("6.10", "6.10ab")) for tool in SOLVERS],
    *[(tool, "lateral_restraint", ec3.LATERAL_RESTRAINT) for tool in STRUCTURE],
    ("visualize_structure", "view", structure_study.CHOICES["view"]),
    ("draw_clean_block", "views", block_drawing.ALL_VIEWS), ("list_capsules", "capability", CAPSULE_CAPABILITIES),
    ("apply_drawing_style", "recipe_id", server.drawing_recipe_indexer.recipes),
    ("check_egress", "occupancy", EGRESS["occupant_load_m2_per_person"]),
    ("list_structural_references", "family", server.structural_index.families),
    ("list_parametric_definitions", "category", {e["category"] for e in server.parametric_index.entries}),
    ("list_parametric_definitions", "level", server.parametric_index.search()["levels"]),
    ("list_materials", "category", {m["category"] for m in server.material_library.materials.values()}),
    ("get_construction_guidance", "category", {s["category"] for s in server.construction_library.systems.values()}),
    ("get_construction_guidance", "material",
     {s["structural_material"] for s in server.construction_library.systems.values()}),
]


@pytest.mark.parametrize("name, parameter, known", ENUMS, ids=[f"{n}-{p}" for n, p, _ in ENUMS])
def test_listed_values_are_the_ones_the_engine_knows(name, parameter, known):
    assert sorted(v.lower() for v in values(parameters(name)[parameter])) == sorted(v.lower() for v in known)


def test_construction_regions_are_the_library_s():
    used = {r for a in constructions.library().values() for r in a.get("regions", [])} - {"any"}
    assert set(parameters("list_constructions")["region"]["enum"]) >= used


@pytest.mark.parametrize("tool, check", [("prepare_laser_cut", laser_cut.options), ("prepare_3d_print", print_3d.settings)])
def test_limits_are_ones_the_engine_already_enforced(tool, check):
    step = {"minimum": -1, "maximum": 1}
    tried = 0
    for parameter, schema in parameters(tool).items():
        for branch in (schema, *schema.get("anyOf", ())):
            for limit in step.keys() & branch.keys():
                whole = branch["type"] == "integer"
                value = branch[limit] + step[limit] * (1 if whole else 1e-3)
                with pytest.raises(ValueError):
                    check(**{parameter: int(value) if whole else value})
                tried += 1
    assert tried > 10


@pytest.mark.parametrize("arguments", [
    {"material": "Foam board"}, {"material": "MDF"}, {"material": ""}, {"labels": "Engrave"}, {"labels": " off "},
    {"label_format": "Type"}, {"rotation": "GRAIN"}, {"colour_by": "Material"},
])
def test_laser_cut_still_takes_other_spellings(no_rhino, arguments):
    assert "bridge is unavailable" in call("prepare_laser_cut", **arguments)["message"]


@pytest.mark.parametrize("arguments", [
    {"printer": "a1 mini"}, {"printer": "x1c"}, {"filament": "pla"}, {"supports": "Tree"}, {"brim": "ON"},
    {"infill_pattern": "Lines"}, {"infill_pattern": "3D Honeycomb"}, {"infill_pattern": "hilbert"},
    {"infill_pattern": "Adaptive Cubic"}, {"toolpaths": "All"}, {"gcode_flavour": "Klipper"},
])
def test_3d_print_still_takes_other_spellings(no_rhino, arguments):
    assert "bridge is unavailable" in call("prepare_3d_print", **arguments)["message"]


def test_unknown_values_still_get_the_tool_s_own_message(no_rhino):
    assert "plywood" in call("prepare_laser_cut", material="marble")["message"]
    assert "gyroid" in call("prepare_3d_print", infill_pattern="zigzag")["message"]
    assert "wall_external" in call("list_constructions", kind="wall")["message"]


def test_empty_text_still_means_the_default():
    everything = call("list_constructions", kind="", region="")
    assert everything["status"] == "success"
    assert len(everything["constructions"]) > len(call("list_constructions", kind="roof")["constructions"])
    assert call("list_constructions", region="any")["status"] == "success"
    # The weather file is missing on purpose: that error comes after the arguments were accepted.
    for name, arguments in {
        "analyze_thermal": {"thermal_mass": "", "lighting_control": "", "shoebox": {"width": 4}},
        "analyze_rooms": {"envelope_pack": "", "study": "thermal"},
        "analyze_daylight": {"glazing": "", "shoebox": {"width": 4}},
    }.items():
        assert call(name, epw_path="missing.epw", **arguments)["status"] == "error"


def test_values_never_accepted_are_refused_with_the_choices():
    with pytest.raises(ToolError, match="daylight_factor"):
        call("analyze_daylight", study="yearly")


def test_describing_a_tool_shows_descriptions_values_and_limits():
    text = catalogue.describe(RECORDS["analyze_daylight"])
    assert "study: annual|daylight_factor|point_in_time = annual" in text
    assert "  grid_spacing_m: Sensor spacing, m. (0.1 to 20)" in text
    assert "  shade_transmittance: Diffuse transmittance of closed shades; default 0.15. (0 to 1)" in text
    text = catalogue.describe(RECORDS["thermal_comfort"])
    assert "(over -50 to under 60)" in text and "(0 or more)" in text
    assert "(1 to 12 items)" in catalogue.describe(RECORDS["compare_thermal_cases"])


def test_words_on_a_parameter_still_find_the_tool():
    for request, name in {"gyroid infill": "prepare_3d_print", "foamboard": "prepare_laser_cut",
                          "night setback": "analyze_thermal", "TM52 overheating": "analyze_thermal"}.items():
        assert name in [t.name for t in catalogue.search(RECORDS, request, 3)], request


# ── structure, library and drawing tools ────────────────────────────────────

@pytest.mark.parametrize("tool", SOLVERS)
def test_listed_materials_are_the_solver_s_one_name_each(tool):
    assert {frame_solver.material(m).name for m in values(parameters(tool)["material"])} == set(frame_solver.MATERIALS)


def test_listed_structure_types_cover_the_ones_treated_differently():
    listed = set(values(parameters("validate_structure")["structure_type"]))
    used = {t for s in server.construction_library.systems.values() for t in s.get("structure_types", [])}
    assert listed >= used | set(server.KARAMBA_ONLY_TYPES) | set(native_structure.DRIFT_EXEMPT_TYPES)
    assert set(values(parameters("get_construction_guidance")["structure_type"])) == used


def test_listed_rooms_are_the_ones_the_library_suggests():
    rooms = {r for a in server.generated_asset_indexer.assets.values() for r in a["passport"]["usage"]["suggested_rooms"]}
    assert rooms <= set(values(parameters("recommend_generated_assets")["room_type"]))


def test_lists_written_out_in_a_description_are_complete():
    scale = parameters("draw_clean_block")["scale"]["description"]
    assert ", ".join(map(str, block_drawing.SCALES)) in scale
    references = parameters("generate_asset_drawing_views")["source_references"]["description"]
    pattern = drafting.SourceReference.model_json_schema()["properties"]["relationship"]["pattern"]
    assert all(kind in references for kind in re.findall(r"[a-z_]+", pattern))


ONE_BAY = {"reference_id": "moment-frame", "parameters": {"storeys": 1, "bx": 1, "by": 1}}


@pytest.mark.parametrize("arguments", [
    {"material": "timber"}, {"material": "C24"}, {"material": "s235"}, {"material": "aluminum"}, {"connections": "Simple"},
    {"stability": "OFF"}, {"design_basis": "Unfactored"}, {"design_basis": ""}, {"uls_combination": ""},
    {"uls_combination": "6.10ab"}, {"design_code": "Eurocode"}, {"design_code": "off"}, {"fabrication": "hot-finished"},
    {"fabrication": ""}, {"material": None, "connections": None, "stability": None, "uls_combination": None},
])
def test_the_solver_still_takes_other_spellings(arguments):
    reply = call("analyze_structural_reference", **ONE_BAY, **arguments)
    assert reply["status"] in ("pass", "fail", "indicative"), reply


@pytest.mark.parametrize("tool", STRUCTURE)
@pytest.mark.parametrize("arguments", [
    {"engine": "NATIVE"}, {"engine": ""}, {"material": "timber"}, {"structure_type": "Portal"}, {"structure_type": "Truss"},
    {"fabrication": "Hot Finished"}, {"lateral_restraint": "Continuous"}, {"lateral_restraint": ""},
    {"connections": ""}, {"stability": "Off"}, {"uls_combination": "6.10ab"}, {"load_kn": -1}, {"floor_load_kn_m2": 2},
])
def test_structure_tools_still_take_other_spellings(no_rhino, tool, arguments):
    assert "Connection refused" in call(tool, guids=["a"], **arguments)["message"]


def test_structure_tools_still_explain_a_wrong_value(no_rhino):
    assert "'karamba'" in call("validate_structure", guids=["a"], engine="sofistik")["message"]
    assert "'simple'" in call("visualize_structure", guids=["a"], connections="welded")["message"]
    assert "'buckling'" in call("visualize_structure", guids=["a"], view="modal")["message"]
    assert "6.10" in call("analyze_structural_reference", reference_id="portal", uls_combination="6.11")["verdict"]


def test_what_visualize_structure_refused_it_still_refuses(no_rhino):
    with pytest.raises(ToolError, match="utilization"):
        call("visualize_structure", guids=["a"], color_by="stress")
    assert "GUIDs" in call("visualize_structure")["message"]


@pytest.mark.parametrize("name, arguments", [
    ("list_structural_references", {"family": "Truss"}), ("list_parametric_definitions", {"level": "Beginner"}),
    ("list_parametric_definitions", {"category": "Facade"}), ("get_construction_guidance", {"material": "timber"}),
    ("get_construction_guidance", {"structure_type": "Frame"}), ("get_typology_narrative", {"structure_type": "Truss"}),
    ("recommend_generated_assets", {"room_type": "Living Room"}), ("list_capsules", {"capability": " Analyze "}),
    ("search_asset_repository", {"kind": "element"}),
])
def test_look_ups_still_take_other_spellings(name, arguments):
    reply = call(name, **arguments)
    assert reply.get("status", "success") == "success" and reply.get("total", reply.get("total_matches")), reply


def test_look_ups_still_answer_an_unknown_value_themselves():
    assert call("list_materials", category="paper")["total"] == 0
    assert call("get_construction_guidance", structure_type="membrane")["total"] == 0
    assert call("list_structural_references", family="dome")["total"] == 0
    assert call("list_capsules", capability="draw")["total"] == 0
    assert "materials" in call("get_blender_helper_script", action="render")["message"]
    assert "sketch" in call("apply_drawing_style", recipe_id="sketch")["message"]


@pytest.mark.parametrize("name, arguments, limits", [
    ("recommend_generated_assets", {}, {"width_mm": -1, "depth_mm": -1, "height_mm": -1, "max_triangles": -1, "limit": 0}),
    ("recommend_generated_assets", {}, {"limit": 21}),
    ("evaluate_generated_asset_fit", {"asset_id": "gen-park-bench-1", "width_mm": 2000, "depth_mm": 2000},
     {"width_mm": 0, "depth_mm": 0, "height_mm": -1}),
    ("check_egress", {"plate_bounds_mm": [0, 0, 9000, 9000], "exits": [{"x_mm": 0, "y_mm": 0, "width_mm": 900}]},
     {"plate_bounds_mm": [0, 0, 9000], "exits": [], "occupancy": "office"}),
    ("run_gh_definition", {"capsule_id": "karamba_beam_v1", "inputs": {}}, {"timeout_s": 0}),
    ("run_gh_definition", {"capsule_id": "karamba_beam_v1", "inputs": {}}, {"timeout_s": 601}),
    ("draw_clean_block", {"asset_id": "gen-dining-chair-1"}, {"views": ["top"]}),
])
def test_limits_are_ones_the_tool_already_enforced(no_rhino, name, arguments, limits):
    """Called as a function, past the schema, the tool itself refuses the same values."""
    for parameter, value in limits.items():
        with pytest.raises(ToolError):
            call(name, **{**arguments, parameter: value})
        reply = getattr(server, name)(**{**arguments, parameter: value})
        reply = json.loads(reply) if isinstance(reply, str) else reply
        assert reply["status"] == "error", f"{name} accepted {parameter}={value}"
