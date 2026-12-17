"""Every tool parameter describes itself (docs/tool-parameters.md), and listing values never refuses a call that worked."""
import asyncio
import json

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from almond_mcp import server, tool_catalogue as catalogue
from almond_mcp.environment import codes, comfort, constructions, daylight, lighting, rooms, thermal
from almond_mcp.manufacture import gcode, infill, laser_cut, print_3d

# Tools whose parameters are still described in the docstring. Delete a name once its parameters carry their own
# descriptions; a new tool never goes on this list.
NOT_YET_DONE = set("""
analyze_structural_reference apply_drawing_style assign_material audit_asset_drawing audit_scene_metadata
capture_conditioning_pass capture_scene_metadata_snapshot check_egress create_design_scene create_generation_plan
draw_clean_block evaluate_generated_asset_fit execute_rhino_script export_asset_contract export_structural_report
generate_asset_drawing_views get_asset_drawing get_blender_helper_script get_construction_guidance get_design_scene
get_diagram_asset get_drawing_asset get_drawing_recipe get_generated_asset get_generated_asset_passport
get_generation_plan get_generation_sources get_logic_by_id get_parametric_definition get_structural_reference
get_typology_narrative import_asset_contract import_drawing_hatch_patterns list_capsules list_diagram_assets
list_drawing_assets list_generated_assets list_materials list_parametric_definitions list_structural_references
open_parametric_definition place_clean_block place_diagram_asset place_drawing_asset place_generated_asset
place_structural_reference publish_objects_to_chestnut publish_to_chestnut recommend_generated_assets
register_scene_instance remove_design_room remove_scene_instance run_gh_definition search_asset_repository
search_detail_sources search_diagram_assets search_drawing_assets search_generated_assets set_support_type
show_scene_metadata_issues update_generation_step upsert_design_room validate_scene_layout validate_structure
visualize_structure
""".split())


TOOLS = {t.name: t for t in asyncio.run(server.mcp.list_tools(run_middleware=False))}
RECORDS = asyncio.run(catalogue.records(server.mcp))
DONE = sorted(set(TOOLS) - NOT_YET_DONE)


def parameters(name: str) -> dict:
    return TOOLS[name].parameters.get("properties", {})


def bare(name: str) -> list[str]:
    return [p for p, schema in parameters(name).items() if not schema.get("description", "").strip()]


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
        values = schema.get("enum")
        if values is None:
            continue
        assert "" not in values, f"{name}.{parameter}: some AI services reject an empty enum value"
        assert len(values) == len(set(values))
        default = schema.get("default")
        assert default in (None, "") or default in values
        if default == "":
            assert "efault" in schema["description"], f"{name}.{parameter}: say what leaving it out means"


ENUMS = [
    ("analyze_daylight", "quality", daylight.QUALITY), ("compare_daylight_cases", "quality", daylight.QUALITY),
    ("analyze_solar_radiation", "quality", daylight.QUALITY), ("analyze_rooms", "quality", daylight.QUALITY),
    ("analyze_thermal", "construction", thermal.CONSTRUCTIONS), ("analyze_rooms", "construction", thermal.CONSTRUCTIONS),
    ("analyze_thermal", "schedule", thermal.SCHEDULES), ("analyze_rooms", "schedule", thermal.SCHEDULES),
    ("analyze_thermal", "thermal_mass", thermal.MASS_CLASSES), ("analyze_thermal", "lighting_control", lighting.MODES),
    ("comfort_setpoints", "category", comfort.PMV_CATEGORIES), ("list_constructions", "kind", constructions.KINDS),
    ("define_room", "use", rooms.ROOM_USES), ("check_envelope", "pack", codes.PACK_OPTIONS),
    ("analyze_rooms", "envelope_pack", codes.PACK_OPTIONS),
    ("prepare_laser_cut", "material", laser_cut.MATERIAL_TYPES), ("prepare_laser_cut", "labels", laser_cut.LABEL_MODES),
    ("prepare_laser_cut", "label_format", laser_cut.LABEL_FORMATS), ("prepare_laser_cut", "rotation", laser_cut.ROTATIONS),
    ("prepare_laser_cut", "colour_by", laser_cut.COLOUR_BY),
    ("prepare_3d_print", "printer", print_3d.PRINTERS), ("prepare_3d_print", "filament", print_3d.FILAMENTS),
    ("prepare_3d_print", "infill_pattern", infill.PATTERNS), ("prepare_3d_print", "supports", print_3d.SUPPORTS),
    ("prepare_3d_print", "brim", print_3d.BRIMS), ("prepare_3d_print", "gcode_flavour", gcode.FLAVOURS),
]


@pytest.mark.parametrize("name, parameter, known", ENUMS, ids=[f"{n}-{p}" for n, p, _ in ENUMS])
def test_listed_values_are_the_ones_the_engine_knows(name, parameter, known):
    assert sorted(v.lower() for v in parameters(name)[parameter]["enum"]) == sorted(v.lower() for v in known)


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
