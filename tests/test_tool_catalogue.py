"""The shared tool catalogue and compact mode: a short menu that still reaches every Almond tool."""
import asyncio
import json
import re

import pytest
from fastmcp import Client, FastMCP

from almond_mcp import compact, server, tool_catalogue as catalogue


@pytest.fixture(scope="module")
def tools():
    """The tools on offer; the old names are tested in test_old_tools.py."""
    return catalogue.current(asyncio.run(catalogue.records(server.mcp)))


def copy_of_almond() -> FastMCP:
    """Almond's tools on a separate server, so compact mode never leaks into other tests."""
    async def copy():
        mcp = FastMCP("Almond copy", instructions=server.mcp.instructions)
        for tool in await server.mcp.list_tools(run_middleware=False):
            mcp.add_tool(tool)
        compact.enable(mcp, await catalogue.records(mcp))
        return mcp
    return asyncio.run(copy())


def small_server() -> tuple[FastMCP, list]:
    mcp, done = FastMCP("small"), []

    @mcp.tool(annotations=server.READ_ONLY)
    def look(query: str = "") -> str:
        return json.dumps({"status": "success", "query": query})

    @mcp.tool()
    def change(value: int) -> dict:
        done.append(value)
        if value < 0:
            return {"status": "error", "message": "negative"}
        if value > 99:
            raise RuntimeError("too big")
        return {"status": "success", "value": value}

    asyncio.run(_enable(mcp))
    return mcp, done


async def _enable(mcp):
    compact.enable(mcp, await catalogue.records(mcp))


def call(mcp, name, **arguments):
    async def go():
        async with Client(mcp) as client:
            result = await client.call_tool(name, arguments)
            text = "".join(getattr(c, "text", "") for c in result.content)
            try:
                return json.loads(text)
            except ValueError:
                return text
    return asyncio.run(go())


# ── Catalogue ───────────────────────────────────────────────────────────────

def test_every_tool_has_exactly_one_group(tools):
    names = [n for group in catalogue.GROUPS.values() for n in group]
    assert len(names) == len(set(names))
    assert set(names) == set(tools), "add new tools to GROUPS in tool_catalogue.py"
    assert set(catalogue.CORE) <= set(tools) and set(catalogue.KEYWORDS) <= set(tools)


def test_only_lookups_are_marked_read_only(tools):
    changes = re.compile(r"^(place|remove|execute|assign|apply|import|export|publish|register|upsert|create|update|"
                         r"set|run|open|define|show|capture|draw|generate)_")
    assert [n for n, t in tools.items() if t.read_only and changes.match(n)] == []
    lookups = re.compile(r"^(list|search|get|check)_")
    assert [n for n, t in tools.items() if not t.read_only and lookups.match(n)] == []
    assert not tools["validate_structure"].read_only  # it records every run


@pytest.mark.parametrize("request_text, expected", [
    ("place a chair in the room", {"place_generated_asset", "place_clean_block"}),
    ("find me a sofa", {"search_generated_assets", "recommend_generated_assets"}),
    ("check if a beam is strong enough", {"validate_structure"}),
    ("show me how the roof bends under load", {"visualize_structure"}),
    ("annual daylight in a room", {"analyze_daylight"}),
    ("how much sun hits the facade", {"analyze_solar_radiation"}),
    ("is the room too hot in summer", {"analyze_thermal", "analyze_rooms", "thermal_comfort"}),
    ("does my wall meet the building regulations", {"check_envelope", "list_code_packs"}),
    ("draw a plan and elevation of a table", {"generate_asset_drawing_views", "draw_clean_block", "get_asset_drawing"}),
    ("make my section drawing look nicer", {"apply_drawing_style"}),
    ("build a house with four walls", {"execute_rhino_script"}),
    ("open a Grasshopper lesson", {"open_parametric_definition"}),
    ("fire escape distance", {"check_egress"}),
    ("do any of the furniture pieces overlap", {"validate_scene_layout"}),
    ("move the sofa to the other wall", {"propose_scene_edit"}),
    ("rotate the dining table 90 degrees", {"propose_scene_edit"}),
    ("rearrange the furniture in this room", {"propose_scene_edit"}),
    ("list all the furniture models", {"search_generated_assets"}),
    ("which sofa fits in this corner", {"recommend_generated_assets"}),
    ("how big is the dining table", {"get_generated_asset_passport"}),
    ("what licence does this model have", {"get_generated_asset_passport"}),
    ("scale figures for my section drawing", {"search_drawing_assets"}),
    ("put a 2d person silhouette in the elevation", {"place_drawing_asset"}),
    ("what drawing styles are there", {"get_drawing_recipe", "apply_drawing_style"}),
    ("read a Kangaroo example file", {"get_grasshopper_example"}),
    ("publish the pavilion to Chestnut", {"publish_to_chestnut"}),
])
def test_everyday_requests_find_the_right_tool(tools, request_text, expected):
    found = [t.name for t in catalogue.search(tools, request_text, 5)]
    assert expected & set(found), found


def test_search_by_exact_name_puts_it_first_and_nonsense_finds_nothing(tools):
    for name in tools:
        assert catalogue.search(tools, name, 1)[0].name == name
    assert catalogue.search(tools, "qqqq zzzz") == [] and catalogue.search(tools, "the of and") == []


def test_describe_lists_the_fields_of_a_list_of_objects(tools):
    text = catalogue.describe(tools["propose_scene_edit"])
    assert "    action (place|move|remove|assign): " in text and "    dx_mm (number): move: shift" in text


def test_describe_gives_every_argument(tools):
    for tool in tools.values():
        text = catalogue.describe(tool)
        for name in tool.schema.get("properties", {}):
            assert name in text
        assert all(f"{n}:" in text for n in tool.schema.get("required", ()))


# ── Compact mode ────────────────────────────────────────────────────────────

def test_compact_list_is_a_fraction_of_the_full_one():
    def size(listed):
        return sum(len(json.dumps({"name": t.name, "description": t.description, "parameters": t.parameters}))
                   for t in listed)
    full = asyncio.run(server.mcp.list_tools())
    short = asyncio.run(copy_of_almond().list_tools())
    assert [t.name for t in short] == [*compact.MENU_TOOLS, *catalogue.CORE]
    assert size(short) < size(full) / 4


def test_compact_menu_names_every_hidden_tool(tools):
    listed = {t.name: t for t in asyncio.run(copy_of_almond().list_tools())}
    text = listed["find_tools"].description
    missing = [n for n in tools if n not in listed and not re.search(rf"\b{n}\b", text)]
    assert missing == []


def test_trimming_keeps_parameters_called_title_or_description():
    schema = {"title": "X", "type": "object", "properties": {
        "title": {"title": "Title", "type": "string"},
        "description": {"type": "string", "description": "word " * 60},
        "properties": {"type": "object"}}}
    plain = compact._plain_schema(schema)
    assert "title" not in plain and set(plain["properties"]) == {"title", "description", "properties"}
    assert plain["properties"]["title"] == {"type": "string"}
    assert len(plain["properties"]["description"]["description"]) < 80


def test_hidden_tools_still_run_by_name_and_through_the_menu():
    mcp, done = small_server()
    assert [t.name for t in asyncio.run(mcp.list_tools())] == list(compact.MENU_TOOLS)
    assert call(mcp, "look", query="a")["query"] == "a"
    assert call(mcp, "run_read_only_tool", tool="look", arguments={"query": "b"})["query"] == "b"
    assert call(mcp, "run_read_only_tool", tool="look", arguments='{"query": "c"}')["query"] == "c"
    assert call(mcp, "run_editing_tool", tool="change", arguments={"value": 3})["value"] == 3
    assert done == [3]


def test_read_only_runner_refuses_to_change_anything():
    mcp, done = small_server()
    reply = call(mcp, "run_read_only_tool", tool="change", arguments={"value": 3})
    assert reply["status"] == "error" and "run_editing_tool" in reply["message"] and done == []
    nested = call(mcp, "run_read_only_tool", tool="run_editing_tool", arguments={"tool": "change"})
    assert nested["status"] == "error" and done == []


def test_a_list_runs_the_tool_repeatedly_and_stops_at_the_first_failure():
    mcp, done = small_server()
    runs = [{"value": v} for v in (1, 2, -1, 4)]
    reply = call(mcp, "run_editing_tool", tool="change", arguments=runs)
    assert reply["status"] == "error" and reply["completed"] == 2 and len(reply["results"]) == 3
    assert done == [1, 2, -1]
    reply = call(mcp, "run_editing_tool", tool="change", arguments=[{"value": 5}, {"value": 100}, {"value": 6}])
    assert reply["completed"] == 1 and done[-2:] == [5, 100]
    too_many = call(mcp, "run_editing_tool", tool="change", arguments=[{"value": 1}] * (compact.MAX_RUNS + 1))
    assert too_many["status"] == "error" and done[-1] == 100


def test_mistakes_come_back_as_advice():
    mcp, _ = small_server()
    wrong = call(mcp, "run_editing_tool", tool="change", arguments={"valu": 1})
    assert wrong["message"] == "Wrong arguments: value is required; there is no argument called valu."
    assert "value: Input should be" in call(mcp, "run_editing_tool", tool="change", arguments={"value": "x"})["message"]
    assert wrong["status"] == "error" and wrong["usage"].startswith("change(value: whole number (required)")
    assert "Did you mean: change" in call(mcp, "run_editing_tool", tool="chang")["message"]
    assert "not valid JSON" in call(mcp, "run_editing_tool", tool="change", arguments="{oops")["message"]
    assert "no tool called" in call(mcp, "find_tools", names=["nope"])


@pytest.mark.parametrize("value, flag, expected", [("", False, False), ("compact", False, True),
                                                   ("full", False, False), ("", True, True)])
def test_compact_mode_is_off_unless_asked_for(monkeypatch, value, flag, expected):
    monkeypatch.setenv(compact.MODE_ENV, value)
    assert compact.wanted(flag) is expected
