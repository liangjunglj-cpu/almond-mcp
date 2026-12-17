"""Tool names merged away in 0.9: not listed, still callable with their old arguments and answers."""
import asyncio
import json
import re
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from almond_mcp import cli, compact, old_tools, tool_catalogue as catalogue
from tests.test_capsules import BridgeMock, _load_server

ROOT = Path(__file__).resolve().parents[1]
# Arguments each old tool took before 0.9 (required ones first, marked *).
OLD_ARGUMENTS = {
    "list_generated_assets": "category limit offset",
    "get_generated_asset": "asset_id*",
    "get_generation_sources": "asset_id*",
    "search_asset_repository": "query kind drawing_ready limit",
    "list_drawing_assets": "category limit offset",
    "list_diagram_assets": "category limit offset",
    "search_diagram_assets": "query category max_width_mm max_depth_mm max_height_mm limit offset",
    "get_diagram_asset": "asset_id*",
    "place_diagram_asset": "asset_id* x y z rotation_degrees scale",
    "list_drawing_recipes": "",
    "list_library": "",
    "get_logic_by_id": "logic_id*",
    "publish_objects_to_chestnut": "guids* asset_name* asset_id body_type collider preserve_scale mass",
    "create_generation_plan": "goal* scope scene_id",
    "get_generation_plan": "plan_id*",
    "update_generation_step": "plan_id* step_id* status* input_refs output_refs",
    "import_drawing_hatch_patterns": "asset_id*",
}


@pytest.fixture
def server(monkeypatch, tmp_path):
    for name in ("GENERATED", "DRAWING", "DIAGRAM"):
        folder = {"GENERATED": "GeneratedAssetfiles", "DRAWING": "DrawingAssetfiles", "DIAGRAM": "DiagramAssetfiles"}[name]
        monkeypatch.setenv(f"RHINO_MCP_{name}_ASSET_DIR", str(ROOT / folder))
    monkeypatch.setenv("RHINO_MCP_DRAWING_RECIPE_DIR", str(ROOT / "DrawingRecipes"))
    library = tmp_path / "gh"
    library.mkdir()
    (library / "arch.json").write_text('{"about": "an arch"}', encoding="utf-8")
    monkeypatch.setenv("RHINO_MCP_LIBRARY_DIR", str(library))
    monkeypatch.delenv(old_tools.LIST_ENV, raising=False)
    capsules = tmp_path / "capsules"
    capsules.mkdir()
    return _load_server(monkeypatch, tmp_path, capsules)


def call_all(mcp, *calls):
    """Each (name, arguments) through a real client, as an app would call it."""
    async def go():
        out = []
        async with Client(mcp) as client:
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                out.append(json.loads("".join(getattr(c, "text", "") for c in result.content)))
        return out
    return asyncio.run(go())


def listed(mcp) -> set[str]:
    async def go():
        async with Client(mcp) as client:
            return {t.name for t in await client.list_tools()}
    return asyncio.run(go())


def test_the_list_shows_the_current_tools_only(server, monkeypatch):
    records = asyncio.run(catalogue.records(server.mcp))
    names = listed(server.mcp)
    assert names == set(catalogue.GROUP_OF) == set(catalogue.current(records))
    assert not names & set(old_tools.OLD) and set(records) == names | set(old_tools.OLD)
    monkeypatch.setenv(old_tools.LIST_ENV, "1")
    assert listed(server.mcp) == set(records)


def test_old_tools_keep_their_arguments_and_hints(server):
    records = asyncio.run(catalogue.records(server.mcp))
    assert set(OLD_ARGUMENTS) == set(old_tools.OLD)
    for name, arguments in OLD_ARGUMENTS.items():
        schema = records[name].schema
        assert list(schema.get("properties", {})) == arguments.replace("*", "").split(), name
        assert set(schema.get("required", [])) == {a[:-1] for a in arguments.split() if a.endswith("*")}, name
        assert records[name].read_only == name.startswith(("list", "get", "search")), name
        assert old_tools.OLD[name] in records[name].description


def test_every_replacement_is_a_current_tool():
    for name, text in old_tools.OLD.items():
        if not text.startswith("no replacement"):
            assert set(re.findall(r"\b(\w+)\(", text)) & set(catalogue.GROUP_OF), name


def test_old_lookups_answer_as_the_new_tools_do(server):
    generated = {"category": "seating", "limit": 5, "offset": 1}
    chair = {"asset_id": "gen-office-chair-1"}
    person = {"asset_id": "diagram-person-standing-1"}
    (old_list, new_list, old_asset, old_sources, passport, old_archive, new_search, old_drawings, new_drawings,
     old_diagrams, old_diagram_search, new_diagrams, old_person, new_person, old_recipes, new_recipes, old_files,
     new_files, old_arch, new_arch) = call_all(
        server.mcp,
        ("list_generated_assets", generated), ("search_generated_assets", generated),
        ("get_generated_asset", chair), ("get_generation_sources", chair),
        ("get_generated_asset_passport", {**chair, "include_sources": True}),
        ("search_asset_repository", {"query": "office chair", "drawing_ready": True}),
        ("search_generated_assets", {"query": "office chair"}),
        ("list_drawing_assets", {}), ("search_drawing_assets", {"library": "drawing", "limit": 20}),
        ("list_diagram_assets", {}), ("search_diagram_assets", {"limit": 20}),
        ("search_drawing_assets", {"library": "diagram", "limit": 20}),
        ("get_diagram_asset", person), ("get_drawing_asset", person),
        ("list_drawing_recipes", {}), ("get_drawing_recipe", {}),
        ("list_library", {}), ("get_grasshopper_example", {}),
        ("get_logic_by_id", {"logic_id": "arch"}), ("get_grasshopper_example", {"logic_id": "arch"}))

    assert old_list.pop("purpose") and old_list == new_list and len(new_list["assets"]) == 5
    assert old_asset["asset"]["passport"] == passport["passport"]
    assert old_sources["record"] == passport["sources"] and passport["structural_loads"]["self_kg"] > 0
    ready = {a["asset_id"] for a in new_search["assets"] if a["drawing_ready"]}
    assert [a["id"] for a in old_archive["assets"]] == ["gen-office-chair-1"] and "gen-office-chair-1" in ready
    assert old_drawings.pop("library_id") == "drawing_assets" and old_drawings.pop("purpose")
    assert old_drawings == new_drawings and new_drawings["total"] >= 5
    assert old_diagrams.pop("library_id") == "diagram_assets" and old_diagrams.pop("purpose")
    assert old_diagrams == old_diagram_search == new_diagrams and new_diagrams["total"] == 2
    assert old_person["asset"]["product"] == new_person["asset"]["product"]
    assert old_recipes == new_recipes and new_recipes["total"] >= 2
    assert old_files == new_files == {"library_dir": server.LIBRARY_DIR, "total_entries": 1, "logic_ids": ["arch"]}
    assert old_arch == new_arch and new_arch["metadata"] == {"about": "an arch"}


def test_one_search_covers_drawing_and_diagram_assets(server):
    both, wrong = call_all(server.mcp, ("search_drawing_assets", {"limit": 50}),
                           ("search_drawing_assets", {"library": "furniture"}))
    ids = [a["asset_id"] for a in both["assets"]]
    assert {a["library_id"] for a in both["assets"]} == {"drawing_assets", "diagram_assets"}
    assert set(ids) == set(server.drawing_asset_indexer.assets) | set(server.diagram_asset_indexer.assets)
    assert wrong["status"] == "error"


def test_placing_takes_an_id_from_either_library(server, monkeypatch):
    # The same two ids are in both libraries: the one whose file is on this computer is placed.
    person = "diagram-person-standing-1"
    for index, here in ((server.drawing_asset_indexer, False), (server.diagram_asset_indexer, True)):
        monkeypatch.setitem(index.assets[person], "file_available", here)
    bridge = BridgeMock('{"status": "success"}')
    monkeypatch.setattr(server, "_send_and_receive", bridge)
    arguments = {"asset_id": person, "x": 5, "rotation_degrees": 90, "scale": 2}
    new, old, unknown = call_all(server.mcp, ("place_drawing_asset", arguments), ("place_diagram_asset", arguments),
                                 ("place_diagram_asset", {"asset_id": "context-planter-1b011d3a"}))
    assert new == old == {"status": "success"}
    assert unknown["message"] == "Unknown diagram asset_id: context-planter-1b011d3a"
    sent = [message for message, _ in bridge.payloads]
    assert sent[0] == sent[1] and sent[0]["metadata"]["library_id"] == "diagram_assets"
    assert sent[0]["file_path"].endswith("DIAGRAM_person_standing.svg") and sent[0]["position"] == [5, 0, 0]


@pytest.mark.parametrize("body_type, behavior, mass", [("static", "architecture", 0.0), ("dynamic", "object", 3.0),
                                                       ("dynamic", "object", 0.0), ("kinematic", "animated", 2.0)])
def test_publishing_by_behavior_or_by_body_type_sends_the_same(server, monkeypatch, body_type, behavior, mass):
    monkeypatch.setattr(server, "_send_and_receive", BridgeMock('{"status": "success", "units": "Millimeters"}'))
    sent = []
    monkeypatch.setattr(server, "_post_multipart",
                        lambda url, fields, path: sent.append(json.loads(fields["metadata"])) or {"success": True})
    shared = {"guids": ["a"], "asset_name": "Thing", "collider": "convex", "preserve_scale": False, "mass": mass}
    old, new = call_all(server.mcp, ("publish_objects_to_chestnut", {**shared, "body_type": body_type}),
                        ("publish_to_chestnut", {**shared, "behavior": behavior}))
    assert sent[0] == sent[1] and sent[0]["bodyType"] == body_type and sent[0]["collider"] == "convex"
    assert new == {**old, "behavior": behavior, "behavior_basis": "given"}


def test_a_guessed_behavior_says_why(server, monkeypatch):
    monkeypatch.setattr(server, "_send_and_receive", BridgeMock('{"status": "success"}'))
    monkeypatch.setattr(server, "_post_multipart", lambda *_: {"success": True})
    house, lamp, bad = call_all(server.mcp, *(("publish_to_chestnut", {"guids": ["a"], "asset_name": name, **more})
                                              for name, more in (("Timber house", {}), ("Lamp", {}), ("x", {"behavior": "y"}))))
    assert house["behavior"] == "architecture" and house["behavior_basis"] == "heuristic: asset_name contains house"
    assert lamp["behavior"] == "object" and lamp["behavior_basis"].startswith("heuristic")
    assert bad["status"] == "error"


def test_generation_plans_still_advance(server):
    made, = call_all(server.mcp, ("create_generation_plan", {"goal": "Furnish", "scope": "interior"}))
    plan = made["plan"]["plan_id"]
    done, read, early = call_all(
        server.mcp,
        ("update_generation_step", {"plan_id": plan, "step_id": "inspect_rooms", "status": "completed"}),
        ("get_generation_plan", {"plan_id": plan}),
        ("update_generation_step", {"plan_id": plan, "step_id": "place_assets", "status": "completed"}))
    assert done == read and read["plan"]["status"] == "running"
    assert early["status"] == "error" and "dependencies" in early["message"]


def test_old_names_work_through_compact_mode_and_the_command_line(server):
    async def copy():
        mcp = FastMCP("compact copy")
        for tool in await server.mcp.list_tools(run_middleware=False):
            mcp.add_tool(tool)
        compact.enable(mcp, await catalogue.records(mcp))
        return mcp
    mcp = asyncio.run(copy())
    assert listed(mcp) == {*compact.MENU_TOOLS, *catalogue.CORE}
    direct, looked, refused, made = call_all(
        mcp, ("list_drawing_recipes", {}),
        ("run_read_only_tool", {"tool": "list_drawing_recipes"}),
        ("run_read_only_tool", {"tool": "create_generation_plan", "arguments": {"goal": "x"}}),
        ("run_editing_tool", {"tool": "create_generation_plan", "arguments": {"goal": "x"}}))
    assert direct == looked and refused["status"] == "error" and made["status"] == "success"
    # The command line uses the same two functions (background.py).
    records = asyncio.run(catalogue.records(mcp))
    data, ok = asyncio.run(compact.run_named(mcp, "get_generation_sources", {"asset_id": "gen-toilet-1"}, True, ""))
    assert ok and data["record"]["asset_id"] == "gen-toilet-1"
    text = compact.find_text(records, names=["get_generation_sources"])
    assert "Old name" in text and "get_generated_asset_passport" in text


def test_menus_searches_and_advice_never_offer_an_old_name(server):
    records = asyncio.run(catalogue.records(server.mcp))
    menu = catalogue.menu(records)
    assert not any(re.search(rf"\b{name}\b", menu) for name in old_tools.OLD)
    for name in old_tools.OLD:
        assert not {t.name for t in catalogue.search(records, name, 15)} & set(old_tools.OLD)
    assert "list_drawing_recipes" not in catalogue.no_such_tool(records, "list_drawing_recipe")


def test_a_recommendation_carries_its_evidence(server):
    reply, = call_all(server.mcp, ("recommend_generated_assets", {
        "query": "office chair unicorn", "width_mm": 1500, "depth_mm": 1800}))
    best = reply["assets"][0]
    assert best["asset_id"] == "gen-office-chair-1" and "eurist" in reply["basis"]
    assert set(best["matched_in"]) == {"chair", "office"} and "name" in best["matched_in"]["chair"]
    assert best["unmatched_terms"] == ["unicorn"] and best["dimension_basis"] == "measured_normalised_geometry"
    assert best["suggested_rooms_basis"].endswith("heuristic") and "front" in best["clearance_mm"]
    fit = best["fit_options"][0]
    assert fit["required_envelope_mm"]["width"] + fit["remaining_mm"]["width"] == pytest.approx(1500)


def test_the_documents_name_current_tools_only():
    """Guides and skills teach the current names; release notes and the mapping itself may name old ones."""
    for path in (ROOT / "README.md", ROOT / "GeneratedAssetfiles" / "README.md", ROOT / "Draftingfiles" / "README.md",
                 *(ROOT / "skills").rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert [n for n in old_tools.OLD if re.search(rf"\b{n}\b", text)] == [], path
    audit = (ROOT / "docs" / "tool-surface-audit.md").read_text(encoding="utf-8")
    assert [n for n in (*old_tools.OLD, *catalogue.GROUP_OF) if f"`{n}`" not in audit] == []


def test_serve_can_list_the_old_names(monkeypatch):
    monkeypatch.setenv(old_tools.LIST_ENV, "")
    from almond_mcp import server as almond
    monkeypatch.setattr(almond.mcp, "run", lambda: None)
    assert cli.main(["serve"]) == 0 and not old_tools.listed()
    assert cli.main(["serve", "--old-tools"]) == 0 and old_tools.listed()


def test_the_old_hatch_import_still_loads_a_pat_file(server, monkeypatch, tmp_path):
    files = {"poche": {"file_available": True, "_resolved_file": str(tmp_path / "poche.pat")},
             "door": {"file_available": True, "_resolved_file": str(tmp_path / "door.dxf")}}
    monkeypatch.setattr(server, "drawing_asset_indexer", files)
    sent = []
    monkeypatch.setattr(server, "_send_and_receive", lambda payload, timeout: sent.append(json.loads(payload)) or '{"status": "success"}')
    good, wrong, unknown = call_all(server.mcp, *(("import_drawing_hatch_patterns", {"asset_id": i}) for i in ("poche", "door", "x")))
    assert good["status"] == "success" and wrong["status"] == unknown["status"] == "error"
    assert sent == [{"type": "import_hatch_patterns", "file_path": str(tmp_path / "poche.pat")}]
