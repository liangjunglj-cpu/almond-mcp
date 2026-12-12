"""The Manufacture workspace of the Almond panel: the page, what the panel lets it ask, and the engines agree."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from almond_mcp.manufacture import gcode as gc
from almond_mcp.manufacture import laser_cut as lc
from almond_mcp.manufacture import print_3d as pr

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "almond_mcp" / "library_ui"
BRIDGE = ROOT / "RhinoAlmondBridge"
HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")

# request key -> the control of the page that sets it
LASER = {"material": "mk-laser-material", "thickness_mm": "mk-laser-thickness", "scale": "mk-laser-scale",
         "sheet_width_mm": "mk-laser-width", "sheet_height_mm": "mk-laser-height", "spacing_mm": "mk-laser-spacing",
         "kerf_mm": "mk-laser-kerf", "living_hinges": "mk-laser-hinges", "engrave_marks": "mk-laser-marks",
         "assembly_preview": "mk-laser-assembly", "labels": "mk-laser-labels", "label_format": "mk-laser-format",
         "rotation": "mk-laser-rotation", "colour_by": "mk-laser-colour", "laser_power_w": "mk-laser-power"}
PRINT = {"printer": "mk-print-printer", "filament": "mk-print-filament", "layer_height_mm": "mk-print-layer",
         "scale": "mk-print-scale", "supports": "mk-print-supports", "wall_loops": "mk-print-walls",
         "infill_percent": "mk-print-infill", "infill_pattern": "mk-print-pattern", "support_angle": "mk-print-angle",
         "brim": "mk-print-brim", "toolpaths": "mk-print-paths", "gcode": "mk-print-gcode",
         "gcode_flavour": "mk-print-flavour"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class _Controls(HTMLParser):
    """Every control with an id: its attributes, and for a select its option values and the selected one."""

    def __init__(self):
        super().__init__()
        self.controls, self.ids, self._select = {}, set(), None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag in ("input", "select") and a.get("id"):
            self.controls[a["id"]] = {"tag": tag, **a, "options": [], "checked": "checked" in a}
            self._select = a["id"] if tag == "select" else self._select
        elif tag == "option" and self._select:
            control = self.controls[self._select]
            control["options"].append(a.get("value"))
            if "selected" in a or len(control["options"]) == 1:
                control["value"] = a.get("value")

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def _page() -> _Controls:
    parser = _Controls()
    parser.feed(_read(UI / "index.html"))
    return parser


def _cs_list(name: str) -> list:
    source = _read(BRIDGE / "ManufacturePanel.cs")
    body = re.search(r"string\[\] %s =\s*\{([^}]*)\}" % name, source).group(1)
    return re.findall(r'"([^"]+)"', body)


def _cs_numbers() -> dict:
    """key -> (low, high, default) of every Number(...) check in ManufacturePanel.cs, by process."""
    source = _read(BRIDGE / "ManufacturePanel.cs")
    laser, rest = source.split("internal static JObject Print(", 1)
    out = {}
    for name, text in (("laser", laser), ("print", rest)):
        out[name] = {key: (float(low), float(high), float(default)) for key, low, high, default in re.findall(
            r'Number\(input, "(\w+)", "[^"]+", ([\d.]+), ([\d.]+), ([\d.]+)\)', text)}
    return out


def test_home_and_navigation_reach_the_workspace():
    html = _read(UI / "index.html")
    assert re.search(r'<a class="workspace-card" href="#manufacture"><span class="workspace-number">04</span>', html)
    assert '<a href="#manufacture" data-page="manufacture">' in html
    assert '<section id="manufacture-page" class="analysis-page make-page" hidden>' in html
    assert '<script type="module" src="/manufacture.js"></script>' in html and 'href="/manufacture.css"' in html
    pages = re.search(r"const PAGES = \[([^\]]+)\]", _read(UI / "app.js")).group(1)
    assert "'manufacture'" in pages
    for page in re.findall(r"'(\w+)'", pages):                     # every page the router knows has its section
        assert f'id="{page}-page"' in html, page
    assert 'page!="manufacture"' in _read(BRIDGE / "LibraryPanel.cs")
    assert 'OpenPanel(doc, "manufacture")' in _read(BRIDGE / "ManufactureCommand.cs")
    assert "manufacture.js" in _read(ROOT / "tools" / "verify_release.py")


def test_every_control_the_script_uses_exists():
    page, script = _page(), _read(UI / "manufacture.js")
    used = set(re.findall(r"'((?:mk|mtab|mpane)-[a-z-]+[a-z])'", script))
    for kind in ("laser", "print"):
        used |= {f"mk-{kind}-{suffix}" for suffix in re.findall(r"`mk-\$\{[\w.]+\}-([a-z]+)`", script)}
        used |= {f"mtab-{kind}", f"mpane-{kind}"}
    assert len(used) > 35 and not used - page.ids, sorted(used - page.ids)
    fields = set(re.findall(r"(\w+):\['(mk-[a-z-]+)','(?:text|number|check)'\]", script))
    assert fields == set(LASER.items()) | set(PRINT.items())            # each request key is read from its control
    for name in ("body", "lines", "support", "paths", "bed"):
        assert f'data-show="{name}"' in _read(UI / "index.html")


def test_panel_routes_every_action_the_page_sends():
    """The panel forwards /almond-action/<session>/manufacture/<action> only for the actions on its list;
    one the page sends but the list lacks would be dropped and leave the page busy."""
    html, script = _read(UI / "index.html"), _read(UI / "manufacture.js")
    viewer = _read(UI / "print-viewer.js")
    allowed = set(re.search(r"/manufacture/\(([a-z_|]+)\)\$", _read(BRIDGE / "LibraryPanel.cs")).group(1).split("|"))
    handled = set(re.findall(r'case "([a-z_]+)":', _read(BRIDGE / "ManufactureWorkspace.cs")))
    sent = set(re.findall(r'data-make="([a-z_]+)"', html)) | set(re.findall(r"request\('([a-z_]+)'", script))
    sent |= set(re.findall(r"almondManufactureRequest\?\.\('([a-z_]+)'", viewer))
    sent |= set(re.search(r"const TABS=\[([^\]]+)\]", script).group(1).replace("'", "").split(","))   # request(active, ...)
    assert sent == allowed == handled, (sorted(sent), sorted(allowed), sorted(handled))
    assert "window.almondManufactureReceive" in script and "almondManufactureReceive" in _read(BRIDGE / "LibraryPanel.cs")
    kinds = set(re.findall(r"p\.kind==='(\w+)'", script))
    assert "window.almondManufactureRequest=request" in script and "window.almondPrintTimeline?.(p)" in script
    told = set(re.findall(r'\["kind"\] = "(\w+)"', _read(BRIDGE / "ManufactureWorkspace.cs") + _read(BRIDGE / "ManufacturePanel.cs")))
    assert told | {"laser", "print", "error", "notice"} <= kinds | {"error", "notice"}, sorted(told - kinds)


def test_the_page_offers_the_engines_choices_and_limits():
    page, numbers = _page().controls, _cs_numbers()
    choices = {"material": ("Materials", list(lc.MATERIAL_TYPES)), "printer": ("Printers", list(pr.PRINTERS)),
               "filament": ("Filaments", list(pr.FILAMENTS)), "infill_pattern": ("Patterns", list(pr.PATTERNS)),
               "supports": ("SupportModes", list(pr.SUPPORTS)), "brim": ("Brims", list(pr.BRIMS)),
               "toolpaths": ("PathModes", ["auto", "all", "none"]), "labels": ("LabelModes", list(lc.LABEL_MODES)),
               "label_format": ("LabelFormats", list(lc.LABEL_FORMATS)), "rotation": ("Rotations", list(lc.ROTATIONS)),
               "colour_by": ("ColourBys", list(lc.COLOUR_BY)),
               "gcode_flavour": ("Flavours", list(gc.FLAVOURS))}
    for key, (name, engine) in choices.items():
        listed = _cs_list(name)
        assert sorted(re.sub(r"[^a-z0-9]", "", v.lower()) for v in listed) == sorted(
            re.sub(r"[^a-z0-9]", "", v) for v in engine), key                  # the panel allows what the engine knows
        control = page[(LASER | PRINT)[key]]
        assert sorted(control["options"]) == sorted(listed), key               # ... and the page offers exactly that
    for kind, fields in (("laser", LASER), ("print", PRINT)):
        for key, (low, high, default) in numbers[kind].items():
            control = page[fields[key]]
            assert (float(control["min"]), float(control["max"]), float(control["value"])) == (low, high, default), key
    assert numbers["laser"].keys() | numbers["print"].keys() == {
        k for k, v in (LASER | PRINT).items() if page[v].get("type") == "number"}
    # the page's defaults are the engines' defaults, and both engines take them
    start = {key: page[cid]["checked"] if page[cid].get("type") == "checkbox" else page[cid]["value"]
             for key, cid in (LASER | PRINT).items()}
    number = lambda key: float(start[key])                                     # noqa: E731
    options = lc.options(thickness_mm=number("thickness_mm"), scale=1.0, sheet_width_mm=number("sheet_width_mm"),
                         sheet_height_mm=number("sheet_height_mm"), spacing_mm=number("spacing_mm"),
                         kerf_mm=number("kerf_mm"), living_hinges=start["living_hinges"],
                         engrave_marks=start["engrave_marks"], material=start["material"], labels=start["labels"],
                         label_format=start["label_format"], rotation=start["rotation"], colour_by=start["colour_by"],
                         laser_power_w=number("laser_power_w"))
    assert options == lc.options() and start["assembly_preview"] is True
    settings = pr.settings(printer=start["printer"], filament=start["filament"], layer_height_mm=number("layer_height_mm"),
                           wall_loops=int(number("wall_loops")), infill_percent=number("infill_percent"),
                           infill_pattern=start["infill_pattern"], supports=start["supports"],
                           support_angle=number("support_angle"), brim=start["brim"], scale=number("scale"))
    assert settings == pr.settings() and start["toolpaths"] == "Auto"
    assert start["gcode"] is False and start["gcode_flavour"] == "Marlin"        # G-code is experimental: off unless asked
    # the limits the panel checks are the engines' own: one step outside is refused there too
    for key, (low, high, _) in numbers["laser"].items():
        for value in (low, high):
            lc.options(**{key: value})
        for value in ({low - 0.001, high + 0.001} if low > 0 else {high + 0.001}):
            with pytest.raises(ValueError):
                lc.options(**{key: value})
    for key, (low, high, _) in numbers["print"].items():
        for value in (low, high):
            pr.settings(**{key: int(value) if key == "wall_loops" else value})
        with pytest.raises(ValueError):
            pr.settings(**{key: int(high) + 1 if key == "wall_loops" else high + 0.001})


def test_advanced_settings_start_collapsed():
    html = _read(UI / "index.html")
    section = html[html.index('<section id="manufacture-page"'):html.index('<section id="sources-page"')]
    folded = set()
    for block in re.findall(r'<details class="analysis-details advanced">(.*?)</details>', section, flags=re.S):
        folded |= set(re.findall(r'\bid="(mk-[a-z-]+)"', block))
    assert "<details open" not in section and 'class="analysis-details advanced" open' not in section
    primary = {"mk-laser-material", "mk-laser-thickness", "mk-laser-scale", "mk-print-printer", "mk-print-filament",
               "mk-print-layer", "mk-print-scale", "mk-print-supports", "mk-run"}
    assert not primary & folded
    for advanced in ("mk-laser-kerf", "mk-laser-width", "mk-laser-hinges", "mk-laser-labels", "mk-laser-power", "mk-print-walls", "mk-print-infill",
                     "mk-print-angle", "mk-print-brim", "mk-print-paths"):
        assert advanced in folded, advanced


def test_result_presentation():
    node = shutil.which("node")
    assert node, "Node is required for the manufacture presentation checks"
    run = subprocess.run([node, "--test", str(ROOT / "tests/manufacture_view.test.mjs"),
                          str(ROOT / "tests/laser_view.test.mjs")],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr


def test_line_types_carry_the_colour_of_their_preview_layer():
    from test_print_3d import box, job_of
    rows = pr.summary(job_of(box(0, 0, 0, 10, 10, 4)))["line_types"]
    colours = {name: "#%02x%02x%02x" % colour for name, colour, *_ in pr.FEATURES}
    assert rows and all(row["colour"] == colours[row["line_type"]] for row in rows)
    assert all(re.fullmatch(r"#[0-9a-f]{6}", row["colour"]) for row in rows)


def _panel(tmp_path, check: str, data: dict):
    (tmp_path / "in.json").write_text(json.dumps(data), encoding="utf-8")
    run = subprocess.run([HOST, "--panel", check, str(tmp_path / "in.json")], capture_output=True, timeout=60)
    assert run.returncode == 0, run.stderr.decode("utf-8", "replace")
    return json.loads(run.stdout.decode("utf-8"))


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_panel_checks_what_the_page_asks_for(tmp_path):
    """ManufacturePanel (the bridge's own code): page settings in, engine request out, or a sentence."""
    laser = _panel(tmp_path, "laser", {"material": "FoamBoard", "thickness_mm": 5, "scale": 50, "sheet_width_mm": 800,
                                       "sheet_height_mm": 450.5, "spacing_mm": 3, "kerf_mm": 0.15, "living_hinges": False,
                                       "engrave_marks": True, "assembly_preview": False, "labels": "score",
                                       "label_format": "number", "rotation": "grain", "laser_power_w": 40,
                                       "colour_by": "material"})
    assert laser == {"material": "FoamBoard", "thickness_mm": 5.0, "scale": 50.0, "sheet_width_mm": 800.0,
                     "sheet_height_mm": 450.5, "spacing_mm": 3.0, "kerf_mm": 0.15, "living_hinges": False,
                     "engrave_marks": True, "assembly_preview": False, "labels": "score", "label_format": "number",
                     "rotation": "grain", "laser_power_w": 40.0, "colour_by": "material", "sheet_maps": True,
                     "replace": True}
    assert set(laser) <= set(lc._REQUEST) and "guids" not in laser and "output_dir" not in laser
    printed = _panel(tmp_path, "print", {"printer": "H2D", "filament": "PETG", "layer_height_mm": 0.12, "scale": 100,
                                        "supports": "Tree", "wall_loops": 3, "infill_percent": 20, "infill_pattern": "Gyroid",
                                        "support_angle": 45, "brim": "On", "toolpaths": "All"})
    assert printed == {"printer": "H2D", "filament": "PETG", "layer_height_mm": 0.12, "wall_loops": 3, "infill_percent": 20.0,
                       "infill_pattern": "Gyroid", "supports": "Tree", "support_angle": 45.0, "brim": "On", "scale": 100.0,
                       "toolpaths": "All", "gcode": False, "gcode_flavour": "Marlin", "replace": True}
    assert set(printed) <= set(pr._REQUEST) and isinstance(printed["wall_loops"], int)
    pr.settings(**{k: v for k, v in printed.items() if k not in ("toolpaths", "replace", "gcode", "gcode_flavour")})   # the engine takes it as it is
    # nothing sent: the command lines' own defaults
    assert _panel(tmp_path, "laser", {})["thickness_mm"] == 3.0 and _panel(tmp_path, "print", {})["printer"] == "A1"
    # a key the page does not have is not passed on (a folder to write to, objects, a second material list)
    extra = _panel(tmp_path, "print", {"output_dir": "C:/Windows", "guids": ["x"], "cost_per_kg": 1e9, "add_to_rhino": False})
    assert set(extra) == set(printed)
    for check, bad, said in [
        ("laser", {"material": "Steel"}, "Pick a material from the list."),
        ("laser", {"material": "board"}, "Pick a material from the list."),          # the page sends the listed spelling
        ("laser", {"thickness_mm": 0.1}, "Thickness must be a number from 0.2 to 50."),
        ("laser", {"thickness_mm": "3"}, "Thickness must be a number from 0.2 to 50."),
        ("laser", {"kerf_mm": 2.5}, "Laser kerf must be a number from 0 to 2."),
        ("laser", {"living_hinges": "yes"}, "Tick or clear the option living_hinges."),
        ("laser", {"labels": "Engrave"}, "Pick a label setting from the list."),
        ("laser", {"rotation": "45"}, "Pick a rotation setting from the list."),
        ("laser", {"laser_power_w": 1000}, "Laser power must be a number from 10 to 400."),
        ("print", {"printer": "../x"}, "Pick a printer from the list."),
        ("print", {"layer_height_mm": 0.5}, "Layer height must be a number from 0.04 to 0.32."),
        ("print", {"wall_loops": 2.5}, "Wall loops must be a whole number from 1 to 20."),
        ("print", {"wall_loops": 21}, "Wall loops must be a number from 1 to 20."),
        ("print", {"supports": ["Tree"]}, "Pick a support type from the list."),
        ("print", {"scale": 0}, "Model scale must be a number from 0.001 to 100000."),
        ("kind", {"kind": "plasma"}, "Unknown manufacture process."),
        ("kind", {}, "Unknown manufacture process."),
        ("shown", {"layers": {"body": True, "Default": False}}, "Unknown preview part."),
        ("shown", {"layers": {"body": "no"}}, "Unknown preview part."),
        ("shown", {}, "Nothing to show or hide."),
    ]:
        assert _panel(tmp_path, check, bad) == {"error": said}, (check, bad)
    assert _panel(tmp_path, "kind", {"kind": "print"}) == "print"
    # the experimental G-code: off unless the box is ticked, for the two firmwares the engine writes
    assert _panel(tmp_path, "print", {})["gcode"] is False and _panel(tmp_path, "print", {})["gcode_flavour"] == "Marlin"
    assert _panel(tmp_path, "print", {"gcode": True, "gcode_flavour": "Klipper"})["gcode_flavour"] == "Klipper"
    assert _panel(tmp_path, "print", {"gcode": "yes"}) == {"error": "Tick or clear the option gcode."}
    assert _panel(tmp_path, "print", {"gcode_flavour": "Bambu"}) == {"error": "Pick a G-code flavour from the list."}
    for pattern in _cs_list("Patterns"):                                    # every pattern the page offers, the engine takes
        assert pr.settings(infill_pattern=_panel(tmp_path, "print", {"infill_pattern": pattern})["infill_pattern"])
    # showing the preview up to a layer: a whole number in range, or null for all of them
    assert _panel(tmp_path, "upto", {"layer": 12}) == 12 and _panel(tmp_path, "upto", {"layer": None}) == -1
    for bad in ({"layer": -1}, {"layer": 1.5}, {"layer": "3"}, {"layer": 4001}):
        assert _panel(tmp_path, "upto", bad) == {"error": "Pick a layer from the slider."}, bad
    assert _panel(tmp_path, "shown", {"layers": {"body": True, "paths": False, "support": False}}) == {
        "ALMOND-PRINT::PRINT": True, "ALMOND-PRINT::PATHS": False, "ALMOND-PRINT::SUPPORT": False}
    layers = dict(re.findall(r'\["(\w+)"\] = "(ALMOND-PRINT::[A-Z ]+)"', _read(BRIDGE / "ManufacturePanel.cs")))
    assert set(layers) == {"body", "lines", "support", "paths", "bed"}
    for path in layers.values():                                   # the layers the preview script really makes
        names = ", ".join(f'"{part}"' for part in path.split("::")[1:])
        assert f'{{ "@@ROOT@@", {names}' in _read(ROOT / "almond_mcp" / "manufacture" / "print_3d.py"), path


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_panel_tells_the_page_only_what_it_shows(tmp_path):
    from test_print_3d import box, job_of
    report = pr.summary(job_of(box(0, 0, 0, 10, 10, 20), box(-15, 0, 20, 25, 10, 24), supports="tree"))
    reply = {"status": "success", **report, "document_units": "Millimeters", "folder": r"C:\Users\someone\Almond\print\1",
             "files": [r"C:\Users\someone\Almond\print\1\almond_print.stl"],
             "rhino": {"layers": "ALMOND-PRINT::PRINT", "path_curves": 321, "layer_lines": 120, "meshes": 2,
                       "preview_bbox": [0, 0, 0, 1, 1, 1], "note": "thinned"},
             "gcode": {"written": True, "flavour": "marlin", "checked": True, "problems": [], "file": "almond_print.gcode"},
             "timeline": {"file": "print_timeline.bin", "points": 1234, "thinned_mm": 0, "bytes": 20000}}
    told = _panel(tmp_path, "reply-print", reply)
    assert told["kind"] == "print" and told["rhino"] == {"note": "thinned", "path_curves": 321, "layer_lines": 120}
    assert not {"folder", "files", "objects", "status", "document_units", "build_volume_mm"} & set(told)   # no paths, no object list
    for key in ("printer", "filament", "layers", "size_mm", "scale", "settings", "time", "filament_use", "line_types",
                "decisions", "tree_supports", "flags"):
        assert told[key] == json.loads(json.dumps(report))[key], key
    assert told["gcode"] == reply["gcode"] and told["timeline"] == reply["timeline"]    # names only, no folder
    used = set(re.findall(r"reply\??\.(\w+)", _read(UI / "manufacture-view.mjs")))
    assert used <= set(told) | {"parts", "pieces_to_cut", "sheets", "truncated", "message"}, sorted(used - set(told))

    sheets = _panel(tmp_path, "reply-laser", {
        "status": "success", "parts": 3, "pieces_to_cut": 4, "materials": [{"name": "plywood"}], "joints": [],
        "sheets": [{"material": "plywood 3 mm", "sheet": 1, "size_mm": [600, 300], "used": 0.4, "parts": ["A1"]}],
        "flags": [{"object": "roof", "part": None, "fix": "curved"}] * 500, "decisions": ["a"], "part_list": [{}],
        "scale": "1:50", "scale_hint": None, "folder": "C:/x", "files": ["C:/x/a.dxf"], "report": "C:/x/r.json",
        "truncated": "The full part list and every decision are in C:/x/r.json.", "rhino": {"curves_added": 9}})
    assert set(sheets) == {"kind", "flags", "parts", "pieces_to_cut", "sheets", "decisions", "truncated", "scale",
                           "materials"}, "no folder, files or report path"
    assert sheets["kind"] == "laser" and len(sheets["flags"]) == 200
    assert _panel(tmp_path, "reply-laser", {"status": "cancelled", "message": "Cancelled."}) == {
        "kind": "cancelled", "message": "Cancelled. Nothing was added."}
    failed = _panel(tmp_path, "reply-print", {"status": "error", "message": "Nothing to print.",
                                              "flags": [{"object": "axis", "fix": "left out: a curve"}], "files": ["C:/x"]})
    assert failed == {"kind": "error", "message": "Nothing to print.", "flags": [{"object": "axis", "fix": "left out: a curve"}]}
    assert _panel(tmp_path, "reply-print", {})["message"] == "The engine returned no result."


@pytest.mark.skipif(not HOST, reason="Build the standalone .NET archive host")
def test_panel_sends_the_timeline_in_pieces_the_page_takes(tmp_path):
    import base64

    from almond_mcp.manufacture import timeline as tl
    from test_print_3d import box, job_of
    made = tl.write_timeline(job_of(box(0, 0, 0, 30, 30, 3)), tmp_path / tl.NAME, budget=200_000)
    told = _panel(tmp_path, "timeline", {"file": str(tmp_path / tl.NAME)})
    assert [m["part"] for m in told] == list(range(len(told))) and {m["parts"] for m in told} == {len(told)}
    assert {m["kind"] for m in told} == {"timeline"} and {m["bytes"] for m in told} == {made["bytes"]}
    assert b"".join(base64.b64decode(m["data"]) for m in told) == (tmp_path / tl.NAME).read_bytes()
    (tmp_path / "other.bin").write_bytes(b"MZ" + b"\0" * 100)            # not a timeline: one message says so
    assert _panel(tmp_path, "timeline", {"file": str(tmp_path / "other.bin")}) == [
        {"kind": "timeline", "run": "run", "error": "The tool-path timeline could not be read."}]
    (tmp_path / "big.bin").write_bytes(b"ALMT" + b"\0" * (24 * 1024 * 1024))
    assert "more than the 24 MB" in _panel(tmp_path, "timeline", {"file": str(tmp_path / "big.bin")})[0]["error"]
