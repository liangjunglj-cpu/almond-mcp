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
from typing import Annotated

from fastmcp.server.middleware import Middleware
from pydantic import Field

from .tool_params import GeneratedAssetId, one_of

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
    "import_drawing_hatch_patterns": "apply_drawing_style(recipe_id) brings a recipe's own hatches. This one only "
                                     "serves a drawing library of your own with .pat files",
}


Category = Annotated[str, Field(description="Exact category; empty: all.")]
Limit = Annotated[int, Field(description="Most results, up to 50.")]
Offset = Annotated[int, Field(description="Results to skip, for the next page.")]
MaxSize = Annotated[float, Field(description="Largest size to accept; 0: any.")]
PlanId = Annotated[str, Field(description="Plan handle from create_generation_plan.")]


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
    def list_generated_assets(category: Category = "", limit: Limit = 20, offset: Offset = 0) -> str:
        return page("search_generated_assets", "generated_assets",
                    "redistributable generated entourage, components and fixtures",
                    category=category, limit=limit, offset=offset)

    @old(READ_ONLY)
    def get_generated_asset(asset_id: GeneratedAssetId) -> str:
        asset = server["retrieval_store"].get_asset(asset_id, library_id="generated_assets")
        if not asset:
            return json.dumps({"status": "error", "message": f"Unknown generated asset_id: {asset_id}"})
        return json.dumps({"status": "success", "asset": asset})

    @old(READ_ONLY)
    def get_generation_sources(asset_id: GeneratedAssetId) -> dict:
        return server["_generation_sources"](asset_id)

    @old(READ_ONLY)
    def search_asset_repository(
        query: Annotated[str, Field(description="Words that must all match; empty: everything.")] = "",
        kind: Annotated[str, one_of("model: 3D models; element: drawing elements.", "all", "model", "element")] = "all",
        drawing_ready: Annotated[bool, Field(description="Only items with a drawing package.")] = False,
        limit: Annotated[int, Field(description="Most results, up to 100.")] = 20,
    ) -> dict:
        from almond_mcp.asset_repository import AssetRepository
        try:
            return AssetRepository().search(query, kind, drawing_ready, limit)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}

    # ── Drawing and diagram assets, recipes ─────────────────────────────────

    @old(READ_ONLY)
    def list_drawing_assets(category: Category = "", limit: Limit = 20, offset: Offset = 0) -> str:
        return page("search_drawing_assets", "drawing_assets", "architectural representation and entourage",
                    category=category, limit=limit, offset=offset, library="drawing")

    @old(READ_ONLY)
    def list_diagram_assets(category: Category = "", limit: Limit = 20, offset: Offset = 0) -> str:
        return page("search_drawing_assets", "diagram_assets", "2D vector diagramming and line-art",
                    category=category, limit=limit, offset=offset, library="diagram")

    @old(READ_ONLY)
    def search_diagram_assets(
        query: Annotated[str, Field(description="Words to look for; empty: everything.")] = "",
        category: Category = "", max_width_mm: MaxSize = 0, max_depth_mm: MaxSize = 0, max_height_mm: MaxSize = 0,
        limit: Limit = 10, offset: Offset = 0,
    ) -> str:
        return server["search_drawing_assets"](
            query=query, category=category, max_width_mm=max_width_mm, max_depth_mm=max_depth_mm,
            max_height_mm=max_height_mm, limit=limit, offset=offset, library="diagram")

    @old(READ_ONLY)
    def get_diagram_asset(asset_id: Annotated[str, Field(description="From search_drawing_assets.")]) -> str:
        asset = server["_drawing_asset"](asset_id, "diagram")
        if not asset:
            return json.dumps({"status": "error", "message": f"Unknown diagram asset_id: {asset_id}"})
        return json.dumps({"status": "success", "asset": server["AssetLibraryIndexer"].public_record(asset)})

    @old()
    def place_diagram_asset(
        asset_id: Annotated[str, Field(description="From search_drawing_assets.")],
        x: Annotated[float, Field(description="World X of the insertion point, in the document's units.")] = 0,
        y: Annotated[float, Field(description="World Y, as x.")] = 0,
        z: Annotated[float, Field(description="World Z, as x.")] = 0,
        rotation_degrees: Annotated[float, Field(description="Rotation about world Z.")] = 0,
        scale: Annotated[float, Field(description="Uniform scale, above 0 and at most 100.")] = 1,
    ) -> str:
        return server["_place_drawing_asset"](asset_id, x, y, z, rotation_degrees, scale, library="diagram")

    @old(READ_ONLY)
    def list_drawing_recipes() -> str:
        return server["get_drawing_recipe"]()

    @old()
    def import_drawing_hatch_patterns(
        asset_id: Annotated[str, Field(description="Drawing asset whose file is a .pat (search_drawing_assets).")],
    ) -> str:
        asset = server["drawing_asset_indexer"].get(asset_id)
        problem = ("is unknown" if not asset else "has no file" if not asset.get("file_available")
                   else "is not a .pat file" if not asset["_resolved_file"].lower().endswith(".pat") else "")
        if problem:
            return json.dumps({"status": "error", "message": f"Drawing asset {asset_id} {problem}."})
        request = {"type": "import_hatch_patterns", "file_path": asset["_resolved_file"]}
        try:
            return server["_send_and_receive"](json.dumps(request).encode("utf-8"), timeout=60.0)
        except ConnectionRefusedError:
            return json.dumps({"status": "error", "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first."})
        except Exception as exc:  # noqa: BLE001 - as before: every failure is an answer
            return json.dumps({"status": "error", "message": f"Hatch pattern import failed: {exc}"})

    # ── Grasshopper, Chestnut ───────────────────────────────────────────────

    @old(READ_ONLY)
    def list_library() -> str:
        return server["get_grasshopper_example"]()

    @old(READ_ONLY)
    def get_logic_by_id(logic_id: Annotated[str, Field(description="File name without extension, e.g. catenary.")]) -> str:
        return server["get_grasshopper_example"](logic_id)

    @old()
    def publish_objects_to_chestnut(
        guids: Annotated[list[str], Field(description="Rhino objects to publish as one asset (GUIDs).")],
        asset_name: Annotated[str, Field(description="Name shown in Chestnut.")],
        asset_id: Annotated[str, Field(description=(
            "Reuse an id to update that asset, up to 80 characters; empty: derived from the document and objects."))] = "",
        body_type: Annotated[str, one_of("How it moves in the physics.", "static", "dynamic", "kinematic")] = "static",
        collider: Annotated[str, one_of("Collision shape.", "box", "convex", "compound", "trimesh")] = "box",
        preserve_scale: Annotated[bool, Field(description="Keep the real size in Chestnut.")] = True,
        mass: Annotated[float, Field(description="Mass, kg; static bodies have none, 0 counts as 1 for the others.")] = 0.0,
    ) -> str:
        return server["_publish_objects"](guids=guids, asset_name=asset_name, asset_id=asset_id, body_type=body_type,
                                          collider=collider, preserve_scale=preserve_scale, mass=mass)

    # ── Generation plans: fixed step lists per kind of project, in the scene database ───────────────────────

    def plan_reply(work) -> str:
        try:
            return json.dumps({"status": "success", "plan": work()})
        except Exception as exc:  # noqa: BLE001 - as before: every failure is an answer
            return json.dumps({"status": "error", "message": str(exc)})

    @old()
    def create_generation_plan(
        goal: Annotated[str, Field(description="What the plan is for, in a sentence.")],
        scope: Annotated[str, one_of("Which fixed list of steps.", "house", "interior", "structure", "drawing")] = "house",
        scene_id: Annotated[str, Field(description="Scene the plan belongs to, if any; it must exist.")] = "",
    ) -> str:
        return plan_reply(lambda: server["retrieval_store"].create_generation_plan(
            goal=goal, scope=scope, scene_id=scene_id))

    @old(READ_ONLY)
    def get_generation_plan(plan_id: PlanId) -> str:
        plan = server["retrieval_store"].get_generation_plan(plan_id)
        if not plan:
            return json.dumps({"status": "error", "message": f"Unknown plan_id: {plan_id}"})
        return json.dumps({"status": "success", "plan": plan})

    @old()
    def update_generation_step(
        plan_id: PlanId,
        step_id: Annotated[str, Field(description="Step of that plan.")],
        status: Annotated[str, one_of("New status; running and completed need the steps before it completed.",
                                      "pending", "running", "completed", "failed", "blocked")],
        input_refs: Annotated[list[str] | None, Field(description="What the step used; leaving it out clears the stored list.")] = None,
        output_refs: Annotated[list[str] | None, Field(description="What it made; leaving it out clears the stored list.")] = None,
    ) -> str:
        return plan_reply(lambda: server["retrieval_store"].update_plan_step(
            plan_id=plan_id, step_id=step_id, status=status, input_refs=input_refs, output_refs=output_refs))

    mcp.add_middleware(CurrentTools())
    return functions
