"""Panel findings carried over from the 0.8.0 captures (docs/release-0.8.md, "Open, not blocking"), checked in the
sources the Rhino panel loads. The environment and drawing parts are tested where they run: test_room_envelope.py,
test_env_panel_workflow.py, analysis_view.test.mjs and env_panel_page.test.mjs."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "almond_mcp" / "library_ui"
BRIDGE = ROOT / "RhinoAlmondBridge"


def _rules(css: str, selector_part: str) -> list[str]:
    """Declarations of every rule whose selector list contains ``selector_part``."""
    return [body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if selector_part in sel.replace(" ", "")]


def test_library_cards_keep_the_maker_label_in_the_panel():
    """The docked panel (and any card under 720 px) hid the maker (MESHY / TRIPO / SCRIPTED) for space."""
    css = (UI / "style.css").read_text(encoding="utf-8") + (UI / "panel.css").read_text(encoding="utf-8")
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if any(s.strip().replace(" ", "").endswith(".card-sub>span:last-child") for s in sel.split(",")):
            assert "display:none" not in body.replace(" ", ""), f"{sel.strip()} hides the maker label"
    assert "maker(a)[0]" in (UI / "app.js").read_text(encoding="utf-8")


def test_structure_object_limit_is_stated_and_matches_its_hint_and_docs():
    """The panel took at most 200 objects, and Rhino's picker stopped at 200 without a word."""
    ws = (BRIDGE / "AnalysisWorkspace.cs").read_text(encoding="utf-8")
    limit = int(re.search(r"const int MaxObjects=(\d+);", ws).group(1))
    assert limit >= 1000
    assert "GetMultiple(1,0)" in ws and "GetMultiple(1,200)" not in ws
    # the cancel branch must stay code: a comment before it on the same line once made the picked objects be ignored
    pick = next(line for line in ws.splitlines() if "GetMultiple(1,0)" in line)
    assert "//" not in pick and re.search(r"!=GetResult\.Object\)\s*\{_send\(.*return;\}", pick), pick.strip()
    assert "selected.Count>MaxObjects" in ws and "{0:N0} objects selected" in ws
    message = f"1,234 objects selected: select at most {limit:,} structural objects per study."
    hint = re.search(r"\[/(at most[^/]*)/i,", (UI / "karamba.js").read_text(encoding="utf-8")).group(1)
    assert re.search(hint, message, re.I), "the panel's hint no longer matches the limit message"
    for doc in ("structural-tutorial.md", "rhino-archive-quickstart.md"):
        text = (ROOT / "docs" / doc).read_text(encoding="utf-8")
        assert f"{limit:,} selected objects" in text and "200 selected objects" not in text


def test_structure_overlay_belongs_to_its_document():
    """The structure overlay (a global display conduit) stayed on screen in a new or opened document."""
    view = (BRIDGE / "StructureView.cs").read_text(encoding="utf-8")
    assert "RhinoDoc.CloseDocument +=" in view
    assert "e.RhinoDoc.RuntimeSerialNumber == Data.DocSerial" in view
    assert view.count("if (!Shows(e)) return;") == 2                       # bounding box and drawing
    assert view.count("DocSerial = doc.RuntimeSerialNumber") == 2           # Karamba and native results


def test_structure_overlay_title_keeps_a_readable_size():
    """A long legend title shrank to 8 px, below the legend's own text."""
    view = (BRIDGE / "StructureView.cs").read_text(encoding="utf-8")
    title = view[view.index("private void DrawTitle"):view.index("private void DrawOffLegend")]
    assert "size > 8" not in title and "Math.Max(10, fs - 2)" in title and "…" in title


def test_supports_are_numbered_in_the_viewport_like_the_table():
    ws = (BRIDGE / "AnalysisWorkspace.cs").read_text(encoding="utf-8")
    view = (BRIDGE / "StructureView.cs").read_text(encoding="utf-8")
    assert 'draw["support_rows_m"]' in ws and 'jobj["support_rows_m"]' in view and "Data.SupportNumber(s)" in view


def test_weather_file_is_remembered_by_rhino_not_only_by_the_page():
    """The page's localStorage belongs to the panel's address, whose port changes with every Rhino start, so the Site
    tab forgot the weather file after a restart. The plug-in keeps it in its settings and answers the page's restore."""
    ws = (BRIDGE / "EnvironmentWorkspace.cs").read_text(encoding="utf-8")
    assert "Settings.SetString(WeatherKey" in ws and "Settings.GetString(WeatherKey" in ws
    browse = ws[ws.index("private void BrowseEpw()"):]
    assert "RememberWeather(_epw)" in browse[:browse.index("Engine(")]
    site = ws[ws.index('case "site":'):ws.index('case "climate":')]
    assert "RememberedWeather()" in site and '"epw_none"' in site and 'RememberWeather("")' in site
    js = (UI / "environment.js").read_text(encoding="utf-8")
    assert "p.kind==='epw_none'" in js
    # Rhino ignores requests from a page that is still loading: the page waits for Rhino's ready event
    panel = (BRIDGE / "LibraryPanel.cs").read_text(encoding="utf-8")
    loaded = panel[panel.index("view.DocumentLoaded"):panel.index("view.DocumentLoading")]
    assert "almond-rhino-ready" in loaded and "if (_ready" in loaded
    assert "addEventListener('almond-rhino-ready'" in js and "\nrestoreWeather();" not in js
