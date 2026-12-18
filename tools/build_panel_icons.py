"""The Almond panel's icon set: one 24x24 symbol per workspace, tab and environment study.

Original drawings (not taken from any other product): line work in currentColor, so the icons follow the
panel's light and dark themes, with a few flat accent colours (falsecolour cells for results, red for
structure and cutting, pink for printing). The symbols live in a sprite inside library_ui/index.html,
between the icons:start / icons:end markers; this script rewrites it, and --sheet writes a contact sheet.

    python tools/build_panel_icons.py            # update the sprite in index.html
    python tools/build_panel_icons.py --check    # fail if index.html is out of date
    python tools/build_panel_icons.py --sheet icons.html
"""
import sys
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "almond_mcp" / "library_ui" / "index.html"
START, END = "<!-- icons:start (tools/build_panel_icons.py) -->", "<!-- icons:end -->"
AMB, YEL, BLU, GRN, RED, PNK, TAN, TEA = "#f0a030", "#f4c542", "#4b8fd1", "#3f9b72", "#e5533d", "#ff6fa8", "#c9a27e", "#2fa39a"
L = 'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"'
T = 'fill="none" stroke="currentColor" stroke-width="1" stroke-linecap="round" stroke-linejoin="round"'   # thin

def f(c, op=1):   # an accent fill
    return f'fill="{c}" stroke="none"' + (f' fill-opacity="{op}"' if op != 1 else "")

def s(c, w=1.5):  # an accent stroke
    return f'fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"'

ICONS = {
    # --- the four workspaces ---
    "models": ("Models", f'''<path d="M3 7 9 3.5 15 7 9 10.5Z" {f(TAN)}/><path d="M16 14.5 19.5 12.5 23 14.5 19.5 16.5Z" {f(TAN)}/>
<path d="M3 7 9 3.5 15 7v7l-6 3.5L3 14ZM3 7l6 3.5L15 7M9 10.5v7" {L}/>
<path d="M16 14.5l3.5-2 3.5 2v5l-3.5 2-3.5-2ZM16 14.5l3.5 2 3.5-2M19.5 16.5v5" {L}/>'''),
    "structure": ("Structure", f'''<path d="M5 20V9h14v11M12 9v11" {L}/><path d="M5 14.5h14" {T}/>
<path d="M12 2.5v5M9.8 5.5 12 7.7l2.2-2.2" {s(RED)}/><path d="M5 20l-2.3 2.8h4.6Z M19 20l-2.3 2.8h4.6Z" {f(RED)}/>'''),
    "environment": ("Environment", f'''<circle cx="18" cy="6" r="2.6" {f(AMB)}/><path d="M18 1.2v1.1M22.8 6h-1.1M21.4 2.6l-.8.8M14.6 2.6l.8.8" {s(AMB, 1.2)}/>
<rect x="9" y="14.5" width="4" height="3.5" {f(BLU, .85)}/><path d="M2 21h20M5 21v-8.5l6-5 6 5V21" {L}/>'''),
    "make": ("Make", f'''<rect x="15.5" y="12.5" width="6" height="8" {f(PNK, .9)}/><path d="M15.5 20.5v-8h6v8M15.5 15.2h6M15.5 17.9h6" {T}/>
<path d="M2.5 9.5h11v11h-11Z" {L}/><path d="M4.8 12.2h3.6v6.2H4.8ZM10 12.2h1.8v2.6H10ZM10 16.2h1.8v2.2H10Z" {s(RED, 1.1)}/><path d="M2 20.5h20" {L}/>'''),
    # --- Structure tabs ---
    "s-model": ("Model", f'''<path d="M3.5 19 12 5l8.5 14ZM7.7 12h8.6" {L}/>
<circle cx="3.5" cy="19" r="1.8" {f(RED)}/><circle cx="12" cy="5" r="1.8" {f(RED)}/><circle cx="20.5" cy="19" r="1.8" {f(RED)}/><circle cx="7.7" cy="12" r="1.5" {f(RED)}/><circle cx="16.3" cy="12" r="1.5" {f(RED)}/>'''),
    "s-loads": ("Loads", f'''<path d="M3 18h18" {L}/><path d="M4 21h16" {T}/>
<path d="M6 4h12M6 4v10M12 4v10M18 4v10M4.2 12.2 6 14l1.8-1.8M10.2 12.2 12 14l1.8-1.8M16.2 12.2 18 14l1.8-1.8" {s(RED)}/>'''),
    "s-supports": ("Supports", f'''<path d="M2.5 10h19" {L}/><path d="M6 10.6l-2.6 4.6h5.2Z" {f(RED)}/><circle cx="18" cy="12.7" r="2.2" {f(RED)}/>
<path d="M2.5 17.5h7M14.5 17.5h7" {L}/><path d="M3.5 20l1.6-2.5M6 20l1.6-2.5M8.5 20l1-1.6M15.5 20l1.6-2.5M18 20l1.6-2.5M20.5 20l1-1.6" {T}/>'''),
    "s-code": ("Code", f'''<path d="M6 2.8h9l4 4v14.4H6ZM15 2.8v4h4" {L}/><path d="M8.6 9.8h7.4M8.6 12.6h5" {T}/>
<path d="M8.6 17.2l2.2 2.2 4.8-4.8" {s(GRN, 1.8)}/>'''),
    "s-results": ("Results", f'''<path d="M5 20V9.5" {s(BLU, 2.4)}/><path d="M5 9.5h7" {s(YEL, 2.4)}/><path d="M12 9.5h7" {s(RED, 2.4)}/><path d="M19 9.5V20" {s(AMB, 2.4)}/>
<path d="M5 9.5Q12 16 19 9.5" fill="none" stroke="currentColor" stroke-width="1" stroke-dasharray="1.6 1.6"/><path d="M2.5 20h19" {T}/>'''),
    # --- Environment tabs ---
    "e-site": ("Site", f'''<path d="M2.5 18.5h19M3.5 18.5a8.5 8.5 0 0 1 17 0" {L}/><path d="M6.5 18.5a5.5 4 0 0 1 11 0" fill="none" stroke="currentColor" stroke-width="1" stroke-dasharray="1.4 1.6"/>
<circle cx="15.8" cy="10.6" r="2.4" {f(AMB)}/><path d="M12 21.8v-3.3" {s(RED, 1.4)}/>'''),
    "e-rooms": ("Rooms", f'''<rect x="12.8" y="4.8" width="7.4" height="7.4" {f(BLU, .45)}/><rect x="3.8" y="13.8" width="7.4" height="5.4" {f(GRN, .4)}/>
<path d="M3 4h18v16H3ZM12 4v9M3 13h18M12 16.5V20" {L}/>'''),
    "e-constructions": ("Constructions", f'''<rect x="8.5" y="3" width="5" height="18" {f(YEL, .75)}/><rect x="13.5" y="3" width="2.5" height="18" {f(TAN)}/>
<path d="M5 3v18M8.5 3v18M13.5 3v18M16 3v18" {L}/><path d="M8.5 5l5 2-5 2 5 2-5 2 5 2-5 2 5 2" {T}/><path d="M5 7.5l3.5-3.5M5 12l3.5-3.5M5 16.5 8.5 13M5 21l3.5-3.5" {T}/>'''),
    "e-study": ("Study", f'''<path d="M3.5 6h17M3.5 12h17M3.5 18h17" {L}/>
<circle cx="9" cy="6" r="2.3" {f(AMB)}/><circle cx="15.5" cy="12" r="2.3" {f(BLU)}/><circle cx="7" cy="18" r="2.3" {f(GRN)}/>'''),
    "e-results": ("Results", "".join(f'<rect x="{3.5 + 4.3 * c}" y="{4 + 4.3 * r}" width="4.3" height="4.3" {f(col)}/>'
                                     for r, row in enumerate(((BLU, TEA, GRN), (TEA, YEL, AMB), (YEL, AMB, RED))) for c, col in enumerate(row))
                 + "".join(f'<rect x="18.8" y="{4 + 2.58 * i}" width="1.8" height="2.58" {f(col)}/>' for i, col in enumerate((RED, AMB, YEL, GRN, BLU)))
                 + f'<path d="M3.5 4h12.9v12.9H3.5Z" {T}/><path d="M3 20.5h18" {L}/>'),
    "e-compare": ("Compare", f'''<rect x="4" y="12" width="3" height="8" {f(BLU)}/><rect x="8" y="8" width="3" height="12" {f(BLU, .6)}/>
<rect x="13" y="10" width="3" height="10" {f(AMB)}/><rect x="17" y="5" width="3" height="15" {f(AMB, .6)}/><path d="M2.5 20.5h19M12 3.5v17" {L}/>'''),
    # --- Environment studies ---
    "st-thermal": ("Thermal comfort & energy", f'''<path d="M2 21h11.5M3.5 21v-8.5l5-4.2 5 4.2V21" {L}/><path d="M6.3 8.3c-.8-1-.8-2 0-3s.8-2 0-3M9.8 7c-.8-1-.8-2 0-3" {s(AMB, 1.2)}/>
<path d="M16.4 14.8V4.2a1.6 1.6 0 0 1 3.2 0v10.6a3.3 3.3 0 1 1-3.2 0Z" {L}/><rect x="17.35" y="8" width="1.3" height="9" rx=".6" {f(RED)}/><circle cx="18" cy="17.8" r="1.9" {f(RED)}/>'''),
    "st-daylight": ("Daylight", f'''<path d="M5 6.5 14 21h-4.2L5 12.2Z" {f(YEL, .8)}/><path d="M5 2.5v4M5 12.2V21h16.5" {L}/><path d="M5 6.5v5.7" fill="none" stroke="currentColor" stroke-width=".8" stroke-dasharray="1 1"/>
<circle cx="8" cy="18" r="1.1" {f(RED)}/><circle cx="11.2" cy="18" r="1.1" {f(AMB)}/><circle cx="14.4" cy="18" r="1.1" {f(YEL)}/><circle cx="17.6" cy="18" r="1.1" {f(GRN)}/><circle cx="20.8" cy="18" r="1.1" {f(BLU)}/>'''),
    "st-view_out": ("View out", f'''<rect x="3.75" y="3.75" width="16.5" height="7.5" {f(BLU, .45)}/><path d="M3.75 13.5l4-2.6 3.5 1.6 4.2-3 4.8 3.2v4.55H3.75Z" {f(GRN, .7)}/>
<path d="M3 3h18v14H3ZM12 3v14M1.8 20.5h20.4" {L}/>'''),
    "st-sunlight": ("Sunlight on windows", f'''<circle cx="6" cy="6" r="3" {f(AMB)}/><path d="M6 .9v1.1M.9 6H2M2.4 2.4l.8.8M9.6 2.4l-.8.8M2.4 9.6l.8-.8" {s(AMB, 1.2)}/>
<path d="M9.3 9.3 13 13M7.2 11.4l3 3M11.4 7.2l3 3" {s(YEL, 1.3)}/><path d="M11.5 11.5h9.5v9.5h-9.5ZM16.25 11.5V21M11.5 16.25H21" {L}/>'''),
    # --- Make tabs ---
    "m-laser": ("Laser cut", f'''<path d="M9 2.5h6v4H9Z" {L}/><path d="M12 6.5v8" {s(RED, 1.6)}/><circle cx="12" cy="15.3" r="1.3" {f(RED)}/>
<path d="M2.5 14h15.5l3.5 6H6Z" {L}/><path d="M8.2 16.5H15l1.2 2H9.4Z" {s(RED, 1.1)}/>'''),
    "m-print": ("3D print", f'''<path d="M8.5 2.5h7v3l-2.2 3.2h-2.6L8.5 5.5Z" {L}/><path d="M12 8.7v1.6" {s(PNK, 1.4)}/>
<rect x="8" y="11.5" width="8" height="2.6" rx=".6" {f(PNK, .65)}/><rect x="6.5" y="14.4" width="11" height="2.6" rx=".6" {f(PNK, .8)}/><rect x="5" y="17.3" width="14" height="2.6" rx=".6" {f(PNK)}/>
<path d="M2.5 21h19" {L}/>'''),
}

def sprite() -> str:
    body = "\n".join(f'<symbol id="i-{k}" viewBox="0 0 24 24">{v[1]}</symbol>' for k, v in ICONS.items())
    return ('<svg class="icon-sprite" width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">\n'
            + body + "\n</svg>")

GROUPS = [("Workspaces", ["models", "structure", "environment", "make"]),
          ("Structure tabs", ["s-model", "s-loads", "s-supports", "s-code", "s-results"]),
          ("Environment tabs", ["e-site", "e-rooms", "e-constructions", "e-study", "e-results", "e-compare"]),
          ("Environment studies", ["st-thermal", "st-daylight", "st-view_out", "st-sunlight"]),
          ("Make tabs", ["m-laser", "m-print"])]


def contact_sheet() -> str:
    def side(bg, fg, title):
        rows = "".join(f'<h3>{g}</h3><div class="row">' + "".join(
            f'<figure><svg width="48" height="48"><use href="#i-{k}"/></svg><svg width="18" height="18"><use href="#i-{k}"/></svg>'
            f'<figcaption>{ICONS[k][0]}</figcaption></figure>' for k in ks) + "</div>" for g, ks in GROUPS)
        return f'<section style="background:{bg};color:{fg}"><h2>{title}</h2>{rows}</section>'
    return ("<!doctype html><meta charset=utf-8><title>Almond panel icons</title><style>body{margin:0;font:13px Segoe UI,Arial;display:flex}"
            "section{flex:1;padding:18px 22px}h2{margin:0 0 6px;font-size:15px}h3{margin:14px 0 6px;font-size:11px;opacity:.7;"
            "text-transform:uppercase;letter-spacing:.06em}.row{display:flex;flex-wrap:wrap;gap:10px}figure{margin:0;width:92px;"
            "display:flex;flex-direction:column;align-items:center;gap:4px}figcaption{font-size:11px;text-align:center}</style>"
            + sprite() + side("#2f2f2f", "#d8d8d8", "Dark panel") + side("#efeee8", "#2a2a2a", "Light panel"))


def updated(html: str) -> str:
    a, b = html.index(START) + len(START), html.index(END)
    nl = "\r\n" if "\r\n" in html else "\n"
    return html[:a] + nl + sprite().replace("\n", nl) + nl + html[b:]


def main(argv) -> int:
    if "--sheet" in argv:
        Path(argv[argv.index("--sheet") + 1]).write_text(contact_sheet(), encoding="utf-8")
        return 0
    html = INDEX.read_bytes().decode("utf-8")
    new = updated(html)
    if "--check" in argv:
        if new != html:
            print("index.html: the icon sprite is out of date; run tools/build_panel_icons.py")
            return 1
        return 0
    if new != html:
        INDEX.write_bytes(new.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
