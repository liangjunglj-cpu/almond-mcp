"""Almond's tools on the command line, for AIs (and people) that work in a terminal.

  almond-mcp tools [what you want to do]   find a tool; alone, the whole menu
  almond-mcp describe <tool>               one tool's arguments and instructions
  almond-mcp read <tool> name=value ...    run a tool that only looks things up
  almond-mcp edit <tool> name=value ...    run any tool, including ones that change Rhino
  almond-mcp guide                         how the tools work together
  almond-mcp background status|stop        the Almond process behind these commands

read and edit are separate so that "almond-mcp read" can be allowed without asking.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from . import background

LONG_RESULT = 8000   # characters printed before a result goes to a file instead
PREVIEW = 1500
KEPT_RESULTS = 50

USAGE = """Almond's tools. Anything that touches the model needs Rhino 8 open with almondbridge.
  almond-mcp tools <what you want to do>   find a tool
  almond-mcp describe <tool>               its arguments (read before first use)
  almond-mcp read <tool> name=value ...    run a tool marked *
  almond-mcp edit <tool> name=value ...    run any other tool: it can change Rhino, saved data or files
  almond-mcp guide                         how the tools work together
Lists: a,b,c or JSON. File as value: script=@build.cs. Nested arguments: --json @args.json (a JSON list runs the
tool once per item). Long results are saved to a file; --pick "assets.*.asset_id" prints one part.
"""


# ── Arguments ───────────────────────────────────────────────────────────────

_PATH_NAME = re.compile(r"(^|_)(path|dir|folder|file|glb)$")
_OUTPUT_NAMES = {"path", "out_dir", "output_dir"}


def _types(prop: dict, defs: dict) -> set[str]:
    if "$ref" in prop:
        return _types(defs.get(prop["$ref"].rsplit("/", 1)[-1], {}), defs)
    if "anyOf" in prop:
        return set().union(*(_types(p, defs) for p in prop["anyOf"]))
    kind = prop.get("type")
    return set(kind) if isinstance(kind, list) else {kind} if kind else set()


def _value(name: str, text: str, prop: dict, defs: dict) -> Any:
    """A command-line value as the type the tool expects."""
    types = _types(prop, defs)
    if "string" in types or not types:
        return text
    if "null" in types and text.lower() in ("", "null", "none"):
        return None
    if "boolean" in types and text.lower() in ("true", "false", "yes", "no", "on", "off"):
        return text.lower() in ("true", "yes", "on")
    if "array" in types and text[:1] not in ("[", "{"):  # a,b,c - unless one plain number will do
        if "," in text or not types & {"number", "integer"}:
            items = next((p["items"] for p in (prop, *prop.get("anyOf", ())) if p.get("items")), {})
            return [_value(name, part.strip(), items, defs) for part in text.split(",") if part.strip()]
    try:
        return json.loads(text)
    except ValueError:
        kinds = " or ".join(sorted(types - {"null"}))
        raise ValueError(f"{name}={text!r} should be {kinds}") from None


def build_arguments(schema: dict, arguments: Any, pairs: list, cwd: str) -> Any:
    """The tool's arguments from --json plus name=value pairs, with file names made absolute.

    Runs in the background process, whose working folder is not the caller's.
    """
    props, defs = schema.get("properties", {}), schema.get("$defs", {})
    given = {}
    for name, text in pairs:
        if name in given:
            raise ValueError(f"{name} is given twice; write a list as {name}=a,b,c")
        given[name] = _value(name, text, props.get(name, {}), defs)
    if isinstance(arguments, list):
        merged: Any = [{**item, **given} if isinstance(item, dict) else item for item in arguments]
    elif arguments is None or isinstance(arguments, dict):
        merged = {**(arguments or {}), **given}
    else:
        raise ValueError("--json must be a JSON object, or a list of objects")
    for item in merged if isinstance(merged, list) else [merged]:
        if not isinstance(item, dict):
            continue
        for name, value in item.items():
            if cwd and isinstance(value, str) and value and _PATH_NAME.search(name) and not os.path.isabs(value):
                full = os.path.normpath(os.path.join(cwd, os.path.expanduser(value)))
                if name in _OUTPUT_NAMES or os.path.exists(full):
                    item[name] = full
    return merged


def _read_text(source: str) -> str:
    if source == "-":
        return sys.stdin.buffer.read().decode("utf-8-sig")
    return Path(source).read_text(encoding="utf-8-sig")


def parse_pairs(items: list[str]) -> list[tuple[str, str]]:
    pairs = []
    for item in items:
        name, equals, text = item.partition("=")
        if not equals or not re.fullmatch(r"\w+", name):
            raise ValueError(f"write arguments as name=value (got {item!r})")
        if text.startswith("@@"):
            text = text[1:]
        elif text.startswith("@"):
            text = _read_text(text[1:])
        pairs.append((name, text))
    return pairs


# ── Results ─────────────────────────────────────────────────────────────────

def pick(data: Any, path: str) -> Any:
    """One part of a result: assets.0.asset_id, or assets.*.asset_id for every item."""
    parts = [p for p in path.split(".") if p]
    for i, part in enumerate(parts):
        if part == "*":
            items = list(data.values()) if isinstance(data, dict) else data if isinstance(data, list) else None
            if items is None:
                raise ValueError(f"{path}: there is no list at *")
            rest = ".".join(parts[i + 1:])
            return [pick(item, rest) for item in items]
        if isinstance(data, list) and re.fullmatch(r"-?\d+", part) and -len(data) <= int(part) < len(data):
            data = data[int(part)]
        elif isinstance(data, dict) and part in data:
            data = data[part]
        else:
            has = ", ".join(map(str, data)) if isinstance(data, dict) else \
                f"{len(data)} items" if isinstance(data, list) else "a single value"
            raise ValueError(f"{path}: no {part!r} here (has {has})")
    return data


def _text(data: Any, indent: int | None = None) -> str:
    """Printed results are one line (a third fewer tokens); saved ones are indented."""
    return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=indent, default=str)


def _save(text: str, tool: str) -> Path:
    folder = background.run_dir() / "results"
    folder.mkdir(exist_ok=True)
    kept = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for old in kept[:max(0, len(kept) - KEPT_RESULTS + 1)]:
        old.unlink(missing_ok=True)
    name = re.sub(r"\W+", "_", tool)
    path = folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json"
    path.write_text(text, encoding="utf-8")
    return path


def show(data: Any, tool: str, out: str = "", full: bool = False) -> None:
    text = _text(data)
    if out:
        Path(out).write_text(_text(data, 1), encoding="utf-8")
        print(f"Saved to {Path(out).resolve()}")
    elif full or len(text) <= LONG_RESULT:
        print(text)
    else:
        path = _save(_text(data, 1), tool)
        print(f"{text[:PREVIEW]}\n...\nLong result ({len(text):,} characters) saved to {path}")
        if isinstance(data, dict):
            print("Top-level parts for --pick: " + ", ".join(map(str, list(data)[:30])))


# ── Commands ────────────────────────────────────────────────────────────────

def _notify(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _ask(message: dict) -> dict:
    return background.request(message, _notify)


def cmd_tools(args: argparse.Namespace) -> int:
    query = " ".join(args.words)
    if not query:
        print(USAGE)
    print(_ask({"op": "find", "query": query, "limit": args.limit})["data"])
    return 0


def cmd_describe(args: argparse.Namespace) -> int:
    print(_ask({"op": "find", "names": args.tool})["data"])
    return 0


def cmd_guide(args: argparse.Namespace) -> int:
    print(_ask({"op": "guide"})["data"])
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        pairs = parse_pairs(args.arguments)
        arguments = None
        if args.json:
            source = args.json
            text = _read_text(source[1:]) if source.startswith("@") else _read_text("-") if source == "-" else source
            arguments = json.loads(text)
    except (OSError, ValueError) as exc:
        _notify(f"almond-mcp: {exc}")
        return 2
    reply = _ask({"op": "call", "tool": args.tool, "arguments": arguments, "pairs": pairs, "cwd": os.getcwd(),
                  "read_only": args.command == "read"})
    data = reply["data"]
    if reply["ok"] and args.pick:
        try:
            data = pick(data, args.pick)
        except ValueError as exc:  # the tool did run, so keep its result
            _notify(f"almond-mcp: the tool ran, but --pick {exc}")
            show(data, args.tool, args.out, args.full)
            return 1
    show(data, args.tool, args.out, args.full)
    return 0 if reply["ok"] else 1


def cmd_background(args: argparse.Namespace) -> int:
    if args.action == "stop":
        print("Closed the background Almond." if background.stop() else "No background Almond is running.")
        return 0
    status = background.ping()
    if status is None:
        print("No background Almond is running; the next command starts one.")
    else:
        busy = "busy" if status["busy"] else "idle"
        print(f"Background Almond {status['version']} is running ({busy}, process {status['pid']}).")
    return 0


def add_parsers(sub) -> dict:
    """Add these commands to almond-mcp's argument parser; returns their handlers."""
    tools = sub.add_parser("tools", help="find one of Almond's tools, or list them all")
    tools.add_argument("words", nargs="*", help="what you want to do, in plain words")
    tools.add_argument("--limit", type=int, default=5)
    describe = sub.add_parser("describe", help="one tool's arguments and instructions")
    describe.add_argument("tool", nargs="+")
    sub.add_parser("guide", help="how Almond's tools work together")
    for name, text in (("read", "run a tool that only looks things up"),
                       ("edit", "run any tool, including ones that change Rhino")):
        run = sub.add_parser(name, help=text)
        run.add_argument("tool")
        run.add_argument("arguments", nargs="*", metavar="name=value", help="script=@file reads a file")
        run.add_argument("--json", help="arguments as JSON text, @file, or - for standard input")
        run.add_argument("--pick", help="print one part of the result, e.g. assets.0.asset_id")
        run.add_argument("--out", help="save the result to this file")
        run.add_argument("--full", action="store_true", help="print a long result in full")
    process = sub.add_parser("background", help="the Almond process behind these commands")
    process.add_argument("action", nargs="?", choices=("status", "stop"), default="status")

    def safely(handler):
        def call(args: argparse.Namespace) -> int:
            for stream in (sys.stdout, sys.stderr):
                if hasattr(stream, "reconfigure"):
                    stream.reconfigure(encoding="utf-8")
            try:
                return handler(args)
            except background.BackgroundError as exc:
                _notify(f"almond-mcp: {exc}")
                return 3
        return call

    return {name: safely(handler) for name, handler in (
        ("tools", cmd_tools), ("describe", cmd_describe), ("guide", cmd_guide), ("read", cmd_run),
        ("edit", cmd_run), ("background", cmd_background))}
