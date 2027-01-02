"""One catalogue of Almond's tools, shared by compact mode (compact.py) and the command line (tool_cli.py).

Both let an AI see a short menu and look up only what it needs, instead of every tool's full description.
The tools themselves stay defined in server.py / environment_tools.py; this module only groups, searches and
describes them. A new tool must be added to GROUPS (tests/test_tool_catalogue.py checks that none is missing).
Names merged away (old_tools.py) can still be run and described, but no menu or search offers them.
"""
from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass

from .old_tools import OLD

# Group -> tools, in the order a project usually needs them.
GROUPS: dict[str, tuple[str, ...]] = {
    "Rhino": ("execute_rhino_script", "assign_material", "list_materials", "capture_conditioning_pass"),
    "Furniture and 3D models": (
        "search_generated_assets", "recommend_generated_assets", "get_generated_asset_passport",
        "evaluate_generated_asset_fit", "place_generated_asset", "place_clean_block", "draw_clean_block"),
    "Drawings": (
        "get_drawing_recipe", "apply_drawing_style", "get_asset_drawing", "generate_asset_drawing_views",
        "audit_asset_drawing", "search_drawing_assets", "get_drawing_asset", "place_drawing_asset"),
    "Scene ledger": (
        "create_design_scene", "get_design_scene", "upsert_design_room", "remove_design_room",
        "register_scene_instance", "remove_scene_instance", "sync_scene", "validate_scene_layout",
        "propose_scene_edit", "commit_scene_edit", "capture_scene_metadata_snapshot", "audit_scene_metadata", "show_scene_metadata_issues"),
    "Structure": (
        "validate_structure", "visualize_structure", "set_support_type", "list_design_codes",
        "list_structural_references", "get_structural_reference", "analyze_structural_reference",
        "place_structural_reference", "export_structural_report"),
    "Construction guidance": (
        "get_construction_guidance", "get_typology_narrative", "check_egress", "search_detail_sources"),
    "Climate, daylight and energy": (
        "climate_summary", "sun_path", "shadow_study", "analyze_daylight", "compare_daylight_cases",
        "en17037_view_out", "en17037_sunlight", "analyze_solar_radiation", "analyze_thermal",
        "compare_thermal_cases", "thermal_comfort", "comfort_setpoints", "define_room", "list_rooms",
        "analyze_rooms", "assign_construction", "list_constructions", "get_construction", "list_code_packs",
        "check_envelope", "list_environment_materials", "list_environment_runs", "get_environment_run",
        "show_environment_result", "place_simulation_tutorial",
        "wind_rose", "analyze_wind", "stop_wind", "clear_wind_view"),
    "Manufacture": ("prepare_laser_cut", "prepare_3d_print"),
    "Grasshopper": (
        "list_parametric_definitions", "get_parametric_definition", "open_parametric_definition",
        "list_capsules", "run_gh_definition", "get_grasshopper_example"),
    "Exchange and publishing": (
        "export_asset_contract", "import_asset_contract", "get_blender_helper_script", "publish_to_chestnut"),
    "Diagnostics": ("get_retrieval_status",),
}
GROUP_OF = {name: group for group, names in GROUPS.items() for name in names}

# Listed in full in compact mode; every other tool is found through find_tools.
CORE = ("execute_rhino_script", "assign_material", "recommend_generated_assets", "search_generated_assets",
        "place_generated_asset", "place_clean_block", "draw_clean_block", "apply_drawing_style",
        "validate_scene_layout", "validate_structure", "climate_summary", "get_construction_guidance")

# Everyday words people use for a tool that its own description does not.
KEYWORDS: dict[str, str] = {
    "recommend_generated_assets": "furnish furniture chair table sofa bed lamp plant person tree suggest choose pick best",
    "search_generated_assets": "find furniture chair table sofa couch bed lamp plant person people tree car model object",
    "place_generated_asset": "put add insert drop furnish furniture chair table sofa couch bed lamp plant person people tree car",
    "get_generated_asset_passport": "big size dimension measure height width weight licence license source prompt made",
    "search_drawing_assets": "person people figure tree car entourage silhouette symbol svg dwg 2d 3dwarehouse",
    "place_drawing_asset": "entourage silhouette symbol svg dwg 2d line art",
    "get_drawing_recipe": "lineweight pen style layers list",
    "get_grasshopper_example": "karamba kangaroo gh ghx file library logic physics",
    "place_clean_block": "put add insert furnish furniture chair table sofa couch bed lamp block make2d",
    "draw_clean_block": "plan elevation furniture linework 2d",
    "generate_asset_drawing_views": "plan elevation orthographic furniture views sheet",
    "execute_rhino_script": "run code csharp c# model build create geometry wall roof floor box line layer",
    "apply_drawing_style": "lineweight pen style section plan look layers",
    "capture_conditioning_pass": "render animation camera frames depth video image ai",
    "assign_material": "texture finish concrete wood timber glass paint",
    "validate_structure": "beam column strong strength fail safe stress buckling sag deflection load hold collapse",
    "visualize_structure": "show deformation bend sag colour deflection stress",
    "set_support_type": "pinned fixed roller foundation",
    "export_structural_report": "save write report document",
    "check_egress": "fire escape exit evacuation travel distance stair",
    "get_construction_guidance": "how built detail thickness span system slab wall timber concrete steel",
    "get_typology_narrative": "precedent history story concept",
    "search_detail_sources": "construction detail website reference download",
    "validate_scene_layout": "overlap collide collision clash clearance fit",
    "propose_scene_edit": "move shift rotate turn rearrange swap delete furniture chair table sofa bed try layout",
    "commit_scene_edit": "confirm accept apply proposal",
    "get_design_scene": "list items furniture ids rooms",
    "audit_scene_metadata": "what changed moved deleted compare",
    "climate_summary": "weather epw temperature wind rainfall humidity site",
    "sun_path": "sun angle position solar diagram altitude",
    "shadow_study": "shade shadow overshadow",
    "analyze_daylight": "light bright dark window lux glare illuminance",
    "analyze_solar_radiation": "sun facade roof pv solar panel heat gain sunlight hours",
    "analyze_thermal": "overheat hot cold summer winter heating cooling energy bill insulation",
    "wind_rose": "windy breeze prevailing direction epw weather",
    "analyze_wind": "windy breeze airflow cfd draught draft gust ventilation pedestrian sheltered",
    "thermal_comfort": "hot cold comfortable pmv ppd clothing",
    "check_envelope": "u-value code compliance regulation insulation ettv",
    "list_constructions": "wall build-up layers insulation u-value",
    "en17037_view_out": "view window outside",
    "open_parametric_definition": "lesson learn teach tutorial grasshopper parametric example",
    "list_parametric_definitions": "lesson learn teach tutorial grasshopper parametric example",
    "place_simulation_tutorial": "example sample learn",
    "export_asset_contract": "glb save export blender unreal",
    "import_asset_contract": "glb load import blender unreal",
    "publish_to_chestnut": "game upload share physics collider mass",
    "get_retrieval_status": "diagnose status database index working broken",
}

_STOP = frozenset("a almond an and are at be by can do for from get give have help how i in into is it like make me my need of "
                  "on or our please should some that the this to up use using want what when where which with would "
                  "you your much many does will there its if".split())
_BETA = re.compile(r"^\(BETA\)\s*")


@dataclass(frozen=True)
class ToolRecord:
    name: str
    description: str
    schema: dict
    read_only: bool

    @property
    def group(self) -> str:
        return GROUP_OF.get(self.name, "Other")


def is_read_only(tool) -> bool:
    hints = getattr(tool, "annotations", None)
    # The MCP SDK spells this read_only_hint (2.x) or readOnlyHint (1.x).
    value = getattr(hints, "read_only_hint", None)
    return bool(getattr(hints, "readOnlyHint", None) if value is None else value)


async def records(mcp) -> dict[str, ToolRecord]:
    """Every tool that can be run, by name: past any listing filter, and with the old names (see current)."""
    from .compact import MENU_TOOLS
    tools = await mcp.list_tools(run_middleware=False)
    return {t.name: ToolRecord(t.name, (t.description or "").strip(), t.parameters or {}, is_read_only(t))
            for t in tools if t.name not in MENU_TOOLS}


def current(tools: dict[str, ToolRecord]) -> dict[str, ToolRecord]:
    """The tools to offer: without the old names."""
    return {name: tool for name, tool in tools.items() if name not in OLD}


def menu(tools: dict[str, ToolRecord], only: str = "") -> str:
    """Every tool name by group, a few hundred tokens. ``*`` marks tools that only look things up."""
    tools = current(tools)
    order = [*GROUPS, "Other"]
    lines = []
    for group in order:
        members = [n for n in GROUPS.get(group, ()) if n in tools] or [n for n, t in tools.items() if t.group == group]
        if members and (not only or only.lower() in group.lower()):
            lines.append(f"{group}: " + ", ".join(n + ("*" if tools[n].read_only else "") for n in members))
    return "\n".join(lines)


def summary(tool: ToolRecord, limit: int = 160) -> str:
    """The description's first sentence."""
    text = " ".join(_BETA.sub("", tool.description).split())
    cut = re.search(r"(?<!e\.g)(?<!i\.e)[.:](?=\s+[A-Z(])", text)
    text = text[:cut.start() + 1] if cut else text
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _type(prop: dict, defs: dict) -> str:
    if "$ref" in prop:
        return _type(defs.get(prop["$ref"].rsplit("/", 1)[-1], {}), defs)
    if "enum" in prop:
        return "|".join(str(v) for v in prop["enum"])
    if "anyOf" in prop:
        return " or ".join(dict.fromkeys(t for t in (_type(p, defs) for p in prop["anyOf"]) if t != "null"))
    if prop.get("type") == "array":
        return f"list of {_type(prop.get('items', {}), defs)}"
    return {"string": "text", "integer": "whole number", "boolean": "true/false"}.get(
        prop.get("type"), prop.get("type") or "any")


def signature(tool: ToolRecord, limit: int = 0) -> str:
    """The tool's arguments; past ``limit`` characters, the optional ones are only counted."""
    required = set(tool.schema.get("required", ()))
    defs = tool.schema.get("$defs", {})
    parts = []
    for name, prop in tool.schema.get("properties", {}).items():
        text = f"{name}: {_type(prop, defs)}"
        if name in required:
            text += " (required)"
        elif prop.get("default") not in (None, "", [], {}):
            text += f" = {prop['default']}"
        parts.append(text)
    if limit and len(", ".join(parts)) > limit:
        needed = [p for p in parts if p.endswith("(required)")]
        parts = [*needed, f"... {len(parts) - len(needed)} optional"]
    return f"{tool.name}({', '.join(parts)})"


def _range(prop: dict) -> str:
    """The limits of a number or list parameter, e.g. " (1 to 12)"; empty when it has none."""
    for p in (prop, *prop.get("anyOf", ())):
        unit = " items" if "minItems" in p or "maxItems" in p else ""
        low, over = p.get("minimum", p.get("minItems")), p.get("exclusiveMinimum")
        high, under = p.get("maximum", p.get("maxItems")), p.get("exclusiveMaximum")
        start = f"over {over:g}" if over is not None else f"{low:g}" if low is not None else ""
        end = f"under {under:g}" if under is not None else f"{high:g}" if high is not None else ""
        if start and end:
            return f" ({start} to {end}{unit})"
        if start or end:
            return f" ({start or end}{unit}{' or more' if low is not None else ' at most' if high is not None else ''})"
    return ""


def describe(tool: ToolRecord) -> str:
    """Everything an AI needs to call one tool, in plain text (far shorter than its JSON schema)."""
    kind = "looks things up" if tool.read_only else "can change Rhino, saved data or files"
    # From Annotated types (docs/tool-parameters.md); newer FastMCP also moves a docstring's "Args:" here.
    defs, notes = tool.schema.get("$defs", {}), []
    for name, prop in tool.schema.get("properties", {}).items():
        if prop.get("description"):
            notes.append(f"  {name}: {' '.join(prop['description'].split())}{_range(prop)}")
        item = defs.get(prop.get("items", {}).get("$ref", "").rsplit("/", 1)[-1], {})
        notes += [f"    {field} ({_type(p, defs)}): {p.get('description', '')}" for field, p in item.get("properties", {}).items()]
    return "\n".join([signature(tool), f"[{kind}]", tool.description, *(["Arguments:", *notes] if notes else [])])


def no_such_tool(tools: dict[str, ToolRecord], name: str) -> str:
    tools = current(tools)
    near = difflib.get_close_matches(name, tools, 3, 0.6) or [t.name for t in search(tools, name, 3)]
    return f"There is no tool called {name!r}." + (f" Did you mean: {', '.join(near)}?" if near else "")


def _words(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[a-z0-9#]+", text.lower().replace("_", " ")):
        if word in _STOP:
            continue
        for end in ("ing", "ies", "es", "ed", "s"):
            if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
                word = word[:-len(end)] + ("y" if end == "ies" else "")
                break
        out.append(word[:-1] if word.endswith("e") and len(word) > 4 else word)
    return out


def search(tools: dict[str, ToolRecord], query: str, limit: int = 5) -> list[ToolRecord]:
    """The tools that best match a plain request, best first; empty when nothing matches.

    Words in a tool's name or everyday keywords count most, its first sentence next, the rest of the
    description least; a word many tools use counts less. Long descriptions gain nothing from length.
    """
    wanted = list(dict.fromkeys(_words(query)))
    if not wanted:
        return []
    tools = current(tools)
    weights: dict[str, dict[str, float]] = {}
    for name, tool in tools.items():
        field: dict[str, float] = {}
        arguments = " ".join(" ".join([arg, prop.get("description", ""), *map(str, prop.get("enum", ()))])
                             for arg, prop in tool.schema.get("properties", {}).items())
        for text, weight in ((arguments, 0.5), (tool.description, 0.5), (tool.group, 1.0), (summary(tool, 400), 1.5),
                             (KEYWORDS.get(name, ""), 3.0), (name, 4.0)):
            for word in _words(text):
                field[word] = max(field.get(word, 0.0), weight)
        weights[name] = field
    rarity = {w: math.log(1 + len(tools) / (1 + sum(w in f for f in weights.values()))) for w in wanted}
    scored = []
    for i, (name, field) in enumerate(weights.items()):
        score = sum(rarity[w] * field.get(w, 0.0) for w in wanted)
        if name.replace("_", " ") == query.strip().lower().replace("_", " "):
            score += 100
        if score:
            scored.append((-score, i, name))
    return [tools[name] for _, _, name in sorted(scored)[:limit]]
