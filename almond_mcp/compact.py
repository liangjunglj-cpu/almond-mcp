"""Compact mode: a short tool list for AI apps that load every tool description up front.

``almond-mcp serve --compact`` (or ALMOND_TOOL_MODE=compact) lists the dozen most used tools plus three that
reach all the others: find_tools looks a tool up, run_read_only_tool runs one that only looks things up, and
run_editing_tool runs any. Two run tools, not one, so an app can allow look-ups and still ask before a change.
Nothing is removed: a hidden tool called by name still works.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

import pydantic
from fastmcp.server.middleware import Middleware
from fastmcp.tools import Tool

from . import tool_catalogue as catalogue

MODE_ENV = "ALMOND_TOOL_MODE"
FIND, READ, EDIT = MENU_TOOLS = ("find_tools", "run_read_only_tool", "run_editing_tool")
MAX_RUNS = 50
_DESCRIPTION_LIMIT = 700
_NOTE_LIMIT = 70


def wanted(flag: bool = False) -> bool:
    return flag or os.environ.get(MODE_ENV, "").strip().lower() == "compact"


def short_description(name: str, text: str) -> str:
    """A listed tool's description cut at a sentence, pointing at the rest."""
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n[ \t]+", "\n", (text or "").strip()))
    if len(text) <= _DESCRIPTION_LIMIT:
        return text
    cut = text[:_DESCRIPTION_LIMIT]
    end = max(cut.rfind(". "), cut.rfind(".\n"))
    cut = cut[:end + 1] if end > _DESCRIPTION_LIMIT // 2 else cut.rsplit(" ", 1)[0] + "…"
    return f'{cut}\nMore: {FIND}(names=["{name}"]).'


def _plain_schema(schema: dict) -> dict:
    """The input schema without pydantic's titles (they repeat the parameter names) or long argument notes."""
    def strip(node: Any, names: bool = False) -> Any:
        if isinstance(node, list):
            return [strip(v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for key, value in node.items():
            if not names and key == "title" and isinstance(value, str):
                continue
            if not names and key == "description" and isinstance(value, str) and len(value) > _NOTE_LIMIT:
                value = value[:_NOTE_LIMIT].rsplit(" ", 1)[0] + "…"
            out[key] = strip(value, not names and key in ("properties", "$defs"))
        return out
    return strip(schema)


class CompactTools(Middleware):
    async def on_list_tools(self, context, call_next):
        by_name = {t.name: t for t in await call_next(context)}
        out = [by_name[n] for n in MENU_TOOLS if n in by_name]
        for name in catalogue.CORE:
            if name in by_name:
                tool = by_name[name]
                out.append(tool.model_copy(update={
                    "description": short_description(name, tool.description),
                    "parameters": _plain_schema(tool.parameters or {})}))
        return out


class UnknownTool(ValueError):
    pass


def lookup(tools: dict[str, catalogue.ToolRecord], name: str, read_only: bool, editing: str) -> catalogue.ToolRecord:
    """The tool to run; raises with a message that says what to do instead."""
    tool = tools.get(name)
    if tool is None:
        raise UnknownTool(catalogue.no_such_tool(tools, name))
    if read_only and not tool.read_only:
        raise UnknownTool(f"{name} can change Rhino, saved data or files, so run it with {editing}.")
    return tool


def unpack(result) -> Any:
    """A tool result as plain data: Almond's JSON-text results parsed, one-text results as text."""
    data = getattr(result, "structured_content", None)
    if data is None:
        texts = [c.text for c in result.content if getattr(c, "text", None) is not None]
        data = texts[0] if len(texts) == 1 else texts
    elif isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if isinstance(data, str) and data[:1] in "{[":
        try:
            return json.loads(data)
        except ValueError:
            pass
    return data


def failed(data: Any) -> bool:
    return isinstance(data, dict) and (data.get("status") in ("error", "failed") or data.get("success") is False)


async def run(mcp, tool: catalogue.ToolRecord, arguments: dict | list[dict]) -> tuple[Any, bool]:
    """Run a tool once, or once per item of a list (stopping at the first failure). Returns (data, ok)."""
    if not isinstance(arguments, list):
        result = await mcp.call_tool(tool.name, arguments, run_middleware=False)
        data = unpack(result)
        return data, not (failed(data) or getattr(result, "is_error", False))
    if len(arguments) > MAX_RUNS:
        return {"status": "error", "message": f"At most {MAX_RUNS} runs at a time; got {len(arguments)}."}, False
    results: list[Any] = []
    for i, item in enumerate(arguments):
        try:
            data, ok = await run(mcp, tool, item)
        except Exception as exc:  # noqa: BLE001 - earlier runs already happened, so say how far it got
            data, ok = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}, False
        results.append(data)
        if not ok:
            return {"status": "error", "message": f"Run {i + 1} of {len(arguments)} failed; the {i} before it "
                    f"completed and the rest were not started.", "completed": i, "results": results}, False
    return {"status": "success", "completed": len(results), "results": results}, True


def parse_arguments(arguments: Any) -> dict | list[dict]:
    """Arguments as an object or a list of objects; some apps send them as JSON text."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except ValueError as exc:
            raise UnknownTool(f"arguments is not valid JSON: {exc}") from exc
    if arguments is None:
        return {}
    items = arguments if isinstance(arguments, list) else [arguments]
    if not items or not all(isinstance(i, dict) for i in items):
        raise UnknownTool('arguments must be an object such as {"query": "chair"}, or a non-empty list of them.')
    return arguments


def _plain_error(exc: Exception) -> str:
    """Pydantic's wrong-argument report as one readable line; any other error as it is."""
    report = exc if isinstance(exc, pydantic.ValidationError) else exc.__cause__  # newer FastMCP wraps it
    if not isinstance(report, pydantic.ValidationError):
        return f"{type(exc).__name__}: {exc}"
    problems = []
    for error in report.errors(include_url=False, include_context=False):
        name = ".".join(map(str, error["loc"])) or "arguments"
        problems.append({"missing_argument": f"{name} is required",
                         "unexpected_keyword_argument": f"there is no argument called {name}"}.get(
                             error["type"], f"{name}: {error['msg']}"))
    return "Wrong arguments: " + "; ".join(problems) + "."


async def run_named(mcp, name: str, arguments: Any, read_only: bool, editing: str) -> tuple[Any, bool]:
    """Find and run a tool; every failure comes back as data an AI can act on."""
    tools = await catalogue.records(mcp)
    try:
        tool = lookup(tools, name, read_only, editing)
        return await run(mcp, tool, parse_arguments(arguments))
    except UnknownTool as exc:
        return {"status": "error", "message": str(exc)}, False
    except Exception as exc:  # noqa: BLE001 - bad arguments and tool crashes alike: report, with the usage
        return {"status": "error", "message": _plain_error(exc), "usage": catalogue.signature(tools[name])}, False


def find_text(tools: dict[str, catalogue.ToolRecord], query: str = "", names: list[str] | None = None,
              limit: int = 5) -> str:
    if names:
        return "\n\n".join(catalogue.describe(tools[n]) if n in tools else catalogue.no_such_tool(tools, n)
                           for n in names)
    if not query.strip():
        return catalogue.menu(tools)
    found = catalogue.search(tools, query, max(1, min(limit, 15)))
    if not found:
        return "Nothing matched. All tools by group:\n" + catalogue.menu(tools)
    return "\n".join(f"{catalogue.signature(t, 240)}{' *' if t.read_only else ''}\n  {catalogue.summary(t)}" for t in found)


def enable(mcp, tools: dict[str, catalogue.ToolRecord]) -> None:
    """Switch a server to compact mode. ``tools`` is catalogue.records(mcp), for the menu in find_tools."""

    async def find_tools(query: str = "", names: list[str] | None = None, limit: int = 5) -> str:
        return find_text(await catalogue.records(mcp), query, names, limit)

    async def run_read_only_tool(tool: str, arguments: dict | list[dict] | str | None = None) -> Any:
        data, _ = await run_named(mcp, tool, arguments, True, EDIT)
        return data

    async def run_editing_tool(tool: str, arguments: dict | list[dict] | str | None = None) -> Any:
        data, _ = await run_named(mcp, tool, arguments, False, EDIT)
        return data

    hidden = {n: t for n, t in tools.items() if n not in catalogue.CORE}
    read_only = {"readOnlyHint": True, "openWorldHint": False}
    repeat = f'arguments: the tool\'s own, or a list of up to {MAX_RUNS} to run it repeatedly, e.g. [{{"query": "chair"}}, {{"query": "lamp"}}].'
    for fn, text, hints in (
        (find_tools,
         "Look up Almond's other tools. query: what you want to do, in plain words. names: full instructions for "
         "those tools (read them before a first run). Tools marked * run with run_read_only_tool, the others with "
         "run_editing_tool:\n" + catalogue.menu(hidden), read_only),
        (run_read_only_tool, f"Run an Almond tool that only looks things up (marked * in find_tools). {repeat}", read_only),
        (run_editing_tool, f"Run any other Almond tool: these can change Rhino, saved data or files. {repeat} "
         "A list stops at the first failure.", {"readOnlyHint": False})):
        tool = Tool.from_function(fn, name=fn.__name__, description=text, annotations=hints, output_schema=None)
        mcp.add_tool(tool.model_copy(update={"parameters": _plain_schema(tool.parameters)}))
    mcp.add_middleware(CompactTools())
    mcp.instructions = ("Compact mode: only Almond's most used tools are listed. Reach the rest through find_tools, "
                        "then run_read_only_tool or run_editing_tool.\n" + (mcp.instructions or ""))
