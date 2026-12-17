"""Tool names that 0.9 merged away: still callable with their old arguments and answers, no longer listed.

Scripts, saved prompts and skills written for 0.8 keep working through a client's call, compact mode and the
command line, while an AI app sees only the current tools. OLD says what to call instead (the table in
docs/tool-surface-audit.md repeats it). ``almond-mcp serve --old-tools`` or ALMOND_OLD_TOOLS=1 lists them again,
for an app that refuses to call a tool it was not shown.

To retire another tool, wherever it is registered, add it to OLD and take it out of tool_catalogue.GROUPS.
"""
from __future__ import annotations

import json
import os

from fastmcp.server.middleware import Middleware

LIST_ENV = "ALMOND_OLD_TOOLS"
READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}

# Old name -> what to call now. Same arguments unless it says otherwise.
OLD: dict[str, str] = {
    "list_generated_assets": "search_generated_assets(category, limit, offset) with no query",
    "get_generated_asset": "get_generated_asset_passport(asset_id)",
    "get_generation_sources": "get_generated_asset_passport(asset_id, include_sources=true)",
    "search_asset_repository": "search_generated_assets(query) for models (see drawing_ready in its answer) or "
                               "search_drawing_assets(query) for drawing elements",
    "list_drawing_assets": "search_drawing_assets(category, limit, offset) with no query",
    "list_diagram_assets": 'search_drawing_assets(category, limit, offset, library="diagram") with no query',
    "search_diagram_assets": 'search_drawing_assets(..., library="diagram")',
    "get_diagram_asset": "get_drawing_asset(asset_id)",
    "place_diagram_asset": "place_drawing_asset(asset_id, x, y, z, rotation_degrees, scale)",
    "list_drawing_recipes": "get_drawing_recipe() with no recipe_id",
    "list_library": "get_grasshopper_example() with no logic_id",
    "get_logic_by_id": "get_grasshopper_example(logic_id)",
    "publish_objects_to_chestnut": 'publish_to_chestnut(guids, asset_name, behavior, asset_id, collider, preserve_scale, '
                                   'mass); body_type static is behavior "architecture", dynamic "object", '
                                   'kinematic "animated"',
    "create_generation_plan": "no replacement: plan the steps yourself, in an order that suits the project",
    "get_generation_plan": "no replacement: see create_generation_plan",
    "update_generation_step": "no replacement: see create_generation_plan",
}


def listed() -> bool:
    """True when the old names should be shown too."""
    return os.environ.get(LIST_ENV, "").strip().lower() in ("1", "true", "yes", "on")


class CurrentTools(Middleware):
    """Leaves the old names out of tools/list. Calls do not pass through here, so they still work."""

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        return tools if listed() else [t for t in tools if t.name not in OLD]


def register(mcp, server: dict) -> dict:
    """Add the old tools to ``mcp``; returns them by name. ``server`` is server.py's namespace, read at call
    time because the tests replace its functions and libraries."""
    functions = {}

    def old(hints=None):
        def add(fn):
            functions[fn.__name__] = fn
            mcp.tool(annotations=hints, description=f"Old name, kept for existing scripts. Now: {OLD[fn.__name__]}.")(fn)
            return fn
        return add

    def page(tool: str, library_id: str, purpose: str, **arguments) -> str:
        """The old list_* answer: a search with no words, under a heading."""
        found = json.loads(server[tool](**arguments))
        return json.dumps({**found, "library_id": library_id, "purpose": purpose})

    # ── Furniture and 3D models ─────────────────────────────────────────────

    @old(READ_ONLY)
    def list_generated_assets(category: str = "", limit: int = 20, offset: int = 0) -> str:
        return page("search_generated_assets", "generated_assets",
                    "redistributable generated entourage, components and fixtures",
                    category=category, limit=limit, offset=offset)

    @old(READ_ONLY)
    def get_generated_asset(asset_id: str) -> str:
        asset = server["retrieval_store"].get_asset(asset_id, library_id="generated_assets")
        if not asset:
            return json.dumps({"status": "error", "message": f"Unknown generated asset_id: {asset_id}"})
        return json.dumps({"status": "success", "asset": asset})

    @old(READ_ONLY)
    def get_generation_sources(asset_id: str) -> dict:
        return server["_generation_sources"](asset_id)

    @old(READ_ONLY)
    def search_asset_repository(query: str = "", kind: str = "all", drawing_ready: bool = False, limit: int = 20) -> dict:
        from almond_mcp.asset_repository import AssetRepository
        try:
            return AssetRepository().search(query, kind, drawing_ready, limit)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}

    # ── Drawing and diagram assets, recipes ─────────────────────────────────

    @old(READ_ONLY)
    def list_drawing_assets(category: str = "", limit: int = 20, offset: int = 0) -> str:
        return page("search_drawing_assets", "drawing_assets", "architectural representation and entourage",
                    category=category, limit=limit, offset=offset, library="drawing")

    @old(READ_ONLY)
    def list_diagram_assets(category: str = "", limit: int = 20, offset: int = 0) -> str:
        return page("search_drawing_assets", "diagram_assets", "2D vector diagramming and line-art",
                    category=category, limit=limit, offset=offset, library="diagram")

    @old(READ_ONLY)
    def search_diagram_assets(query: str = "", category: str = "", max_width_mm: float = 0, max_depth_mm: float = 0,
                              max_height_mm: float = 0, limit: int = 10, offset: int = 0) -> str:
        return server["search_drawing_assets"](
            query=query, category=category, max_width_mm=max_width_mm, max_depth_mm=max_depth_mm,
            max_height_mm=max_height_mm, limit=limit, offset=offset, library="diagram")

    @old(READ_ONLY)
    def get_diagram_asset(asset_id: str) -> str:
        asset = server["_drawing_asset"](asset_id, "diagram")
        if not asset:
            return json.dumps({"status": "error", "message": f"Unknown diagram asset_id: {asset_id}"})
        return json.dumps({"status": "success", "asset": server["AssetLibraryIndexer"].public_record(asset)})

    @old()
    def place_diagram_asset(asset_id: str, x: float = 0, y: float = 0, z: float = 0, rotation_degrees: float = 0,
                            scale: float = 1) -> str:
        return server["_place_drawing_asset"](asset_id, x, y, z, rotation_degrees, scale, library="diagram")

    @old(READ_ONLY)
    def list_drawing_recipes() -> str:
        return server["get_drawing_recipe"]()

    # ── Grasshopper, Chestnut ───────────────────────────────────────────────

    @old(READ_ONLY)
    def list_library() -> str:
        return server["get_grasshopper_example"]()

    @old(READ_ONLY)
    def get_logic_by_id(logic_id: str) -> str:
        return server["get_grasshopper_example"](logic_id)

    @old()
    def publish_objects_to_chestnut(guids: list[str], asset_name: str, asset_id: str = "", body_type: str = "static",
                                    collider: str = "box", preserve_scale: bool = True, mass: float = 0.0) -> str:
        return server["_publish_objects"](guids=guids, asset_name=asset_name, asset_id=asset_id, body_type=body_type,
                                          collider=collider, preserve_scale=preserve_scale, mass=mass)

    # ── Generation plans: fixed step lists per kind of project, in the scene database ───────────────────────

    def plan_reply(work) -> str:
        try:
            return json.dumps({"status": "success", "plan": work()})
        except Exception as exc:  # noqa: BLE001 - as before: every failure is an answer
            return json.dumps({"status": "error", "message": str(exc)})

    @old()
    def create_generation_plan(goal: str, scope: str = "house", scene_id: str = "") -> str:
        return plan_reply(lambda: server["retrieval_store"].create_generation_plan(
            goal=goal, scope=scope, scene_id=scene_id))

    @old(READ_ONLY)
    def get_generation_plan(plan_id: str) -> str:
        plan = server["retrieval_store"].get_generation_plan(plan_id)
        if not plan:
            return json.dumps({"status": "error", "message": f"Unknown plan_id: {plan_id}"})
        return json.dumps({"status": "success", "plan": plan})

    @old()
    def update_generation_step(plan_id: str, step_id: str, status: str, input_refs: list[str] | None = None,
                               output_refs: list[str] | None = None) -> str:
        return plan_reply(lambda: server["retrieval_store"].update_plan_step(
            plan_id=plan_id, step_id=step_id, status=status, input_refs=input_refs, output_refs=output_refs))

    mcp.add_middleware(CurrentTools())
    return functions
