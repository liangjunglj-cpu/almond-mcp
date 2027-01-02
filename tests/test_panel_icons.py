"""The panel's icon set (tools/build_panel_icons.py): the sprite in index.html is up to date, every icon the
panel uses is in it, and every workspace, tab and environment study has one."""
import importlib.util
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "almond_mcp" / "library_ui"


def load_tool():
    spec = importlib.util.spec_from_file_location("build_panel_icons", REPO / "tools" / "build_panel_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_sprite_in_index_html_is_up_to_date():
    tool = load_tool()
    html = (UI / "index.html").read_bytes().decode("utf-8")
    assert tool.updated(html) == html, "run python tools/build_panel_icons.py"


def test_every_icon_used_exists_and_every_tab_has_one():
    tool = load_tool()
    html = (UI / "index.html").read_text(encoding="utf-8")
    js = (UI / "environment.js").read_text(encoding="utf-8")
    used = set(re.findall(r'href="#i-([\w-]+)"', html)) | set(re.findall(r"'(st-[\w-]+)'", js))
    assert used and used <= set(tool.ICONS), used - set(tool.ICONS)
    for tab in re.findall(r'<button type="button" role="tab"[^>]*>.*?</button>', html, re.S):
        assert 'href="#i-' in tab, tab[:120]
    for page in ("library", "karamba", "environment", "manufacture"):
        assert re.search(rf'data-page="{page}"><svg class="nav-icon"[^>]*><use href="#i-', html), page
    studies = re.search(r'<select id="env-study">(.*?)</select>', html, re.S).group(1)
    for value in re.findall(r'value="(\w+)"', studies):
        assert f"{value}:'st-{value}'" in js, f"study {value} has no icon tile"


def test_icons_are_drawn_in_the_theme_colour_with_flat_accents():
    tool = load_tool()
    for key, (_name, body) in tool.ICONS.items():
        assert "currentColor" in body, key   # line work follows the panel theme
        assert "<script" not in body and "href" not in body, key
