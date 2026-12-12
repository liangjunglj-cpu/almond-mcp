"""The paperwork of a laser-cut job (docs/laser-cut.md, "Cut list and sheet labels").

* ``cut_list.csv``: one row per part: label, level, element, material, thickness, size, quantity, sheets.
* ``cut_list.html``: a printable cut list with no PDF step (print it from a browser, A4): the totals,
  the board types to buy with their sheet count and suggested laser settings, the legend, the parts
  schedule by level, a map of every sheet with each part tinted by level (or material) and labelled,
  and the sheet labels.
* ``<sheet>_label.svg``: a sticker for each physical sheet, 100 x 70 mm: sheet number, material,
  thickness, the parts on it and the settings to start from.
* ``<sheet>_map.svg``: the sheet map on its own.

Drawn in Almond's light drawing standard: thin lines, pale tints, black only for the text that matters.
"""
from __future__ import annotations

import csv
import html
from datetime import datetime
from pathlib import Path

import numpy as np

from almond_mcp import __version__
from almond_mcp.manufacture import laser_settings

INK = "#222"
LINE = "#8a8a8a"
FAINT = "#c8c8c8"
FONT = "font-family:'Segoe UI',Helvetica,Arial,sans-serif"


def _e(value) -> str:
    return html.escape(str(value), quote=True)


def _mm(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def part_rows(job) -> list:
    rows = []
    for part in sorted(job.parts, key=lambda p: p.order):
        w, h = part.size
        mat = part.board.material
        rows.append({
            "label": part.label, "order": part.order, "level": f"L{part.level}", "element": part.element,
            "object": part.board.solid.title, "material": mat.name, "type": mat.kind,
            "thickness_mm": f"{mat.thickness_mm:g}", "width_mm": _mm(max(w, h)), "height_mm": _mm(min(w, h)),
            "quantity": part.quantity, "sheets": " ".join(str(k) for _, k in job.sheets_of(part)),
            "openings": len(part.shape.interiors),
            "notes": "; ".join(n.removeprefix("FLAG ") for n in part.notes)})
    return rows


def write_csv(job, path: Path) -> None:
    rows = part_rows(job)
    fields = ["order", "label", "level", "element", "object", "material", "type", "thickness_mm", "width_mm",
              "height_mm", "quantity", "sheets", "openings", "notes"]
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:   # the BOM: Excel reads it as UTF-8
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# --- drawings -------------------------------------------------------------------------------------

def sheet_map_svg(job, sheet, width_mm: float | None = None, labels: bool = True, standalone: bool = True) -> str:
    """One sheet as a drawing: pale tints by level (or material), thin outlines, openings, labels."""
    w, h = sheet.size
    pad = 4.0
    out_w = width_mm or min(w + 2 * pad, 277.0)   # fits A4 landscape
    k = out_w / (w + 2 * pad)
    body = [f'<rect x="{pad}" y="{pad}" width="{w:.2f}" height="{h:.2f}" fill="#fbfbfa" stroke="{LINE}" '
            f'stroke-width="{0.35 / k:.3f}"/>']
    text_h = max(2.2, min(9.0, 0.025 * max(w, h)))
    for p in sheet.placed:
        shape = p.shape
        rings = [shape.exterior] + list(shape.interiors)
        d = " ".join("M" + " L".join(f"{x + pad:.2f},{h - y + pad:.2f}" for x, y in list(r.coords)[:-1]) + " Z"
                     for r in rings)
        fill = "#%02x%02x%02x" % job.colour(p.part)
        body.append(f'<path d="{d}" fill="{fill}" fill-rule="evenodd" stroke="{INK}" stroke-width="{0.25 / k:.3f}"/>')
        for line in p.part.engrave:
            xy = p.place(line.coords)
            body.append('<polyline points="' + " ".join(f"{x + pad:.2f},{h - y + pad:.2f}" for x, y in xy)
                        + f'" fill="none" stroke="#4a6fe3" stroke-width="{0.2 / k:.3f}" stroke-dasharray="{1.2 / k:.2f} {0.8 / k:.2f}"/>')
        if labels:
            # where the engraved label is (else the middle of the part), along the part's longer side
            x0, y0, x1, y1 = shape.bounds
            strokes = p.label_strokes or p.leader
            if strokes:
                xy = np.vstack(strokes)
                cx, cy = (xy[:, 0].min() + xy[:, 0].max()) / 2, (xy[:, 1].min() + xy[:, 1].max()) / 2
            else:
                c = shape.representative_point()
                cx, cy = c.x, c.y
            upright = (y1 - y0) > 1.6 * (x1 - x0)
            across, along = ((x1 - x0), (y1 - y0)) if upright else ((y1 - y0), (x1 - x0))
            size = max(1.4, min(text_h, 0.5 * across, 1.7 * along / max(1, len(p.part.label))))
            turn = f' transform="rotate(-90 {cx + pad:.2f} {h - cy + pad:.2f})"' if upright else ""
            body.append(f'<text x="{cx + pad:.2f}" y="{h - cy + pad:.2f}" font-size="{size:.2f}" fill="{INK}" '
                        f'text-anchor="middle" dominant-baseline="central"{turn} style="{FONT}">{_e(p.part.label)}</text>')
    title = (f'<text x="{pad}" y="{pad * 0.75:.2f}" font-size="{max(2.5, text_h * 0.9):.2f}" fill="{INK}" '
             f'style="{FONT}">{_e(sheet.material.name)} · sheet {sheet.index}'
             f' · {_mm(w)} × {_mm(h)} mm · {sheet.used_share:.0%} used</text>') if standalone else ""
    vb_h = h + 2 * pad
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w + 2 * pad:.2f} {vb_h:.2f}" '
            f'width="{out_w:.1f}mm" height="{vb_h * k:.1f}mm">' + "".join(body) + title + "</svg>")


def _settings_lines(job, mat) -> list:
    s = job.settings(mat)
    if not s:
        return ["Pick a material type (plywood, MDF, card ...) for suggested settings."]
    label = "labels (vector engrave)" if job.opts.labels == "engrave" else "labels: with the score" \
        if job.opts.labels == "score" else "labels: off"
    rows = [f"CUT (red) {laser_settings.describe(s, 'cut')}", f"SCORE (blue) {laser_settings.describe(s, 'score')}"]
    if job.opts.labels == "engrave":
        rows.append(f"LABEL (black) {laser_settings.describe(s, 'engrave')}")
    else:
        rows.append(label)
    return rows


def sticker_svg(job, sheet, of: int) -> str:
    """A 100 x 70 mm label to tape on the physical sheet."""
    W, H = 100.0, 70.0
    mat = sheet.material
    s = job.settings(mat)
    lines = []
    y = 9.5

    def text(x, yy, value, size, weight="normal", fill=INK, anchor="start"):
        lines.append(f'<text x="{x:.2f}" y="{yy:.2f}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
                     f'text-anchor="{anchor}" style="{FONT}">{_e(value)}</text>')

    text(5, y, f"SHEET {sheet.index} OF {of}", 6.2, "600")
    text(95, y, f"{mat.thickness_mm:g} mm", 6.2, "600", anchor="end")
    y += 5.4
    text(5, y, f"{mat.label} · {_mm(sheet.size[0])} × {_mm(sheet.size[1])} mm"
         + (" · OVERSIZE" if sheet.oversize else "") + f" · {sheet.used_share:.0%} used", 3.0)
    lines.append(f'<line x1="5" y1="{y + 2:.2f}" x2="95" y2="{y + 2:.2f}" stroke="{FAINT}" stroke-width="0.25"/>')
    # the map, small, on the right
    map_w, map_h = 38.0, 38.0 * sheet.size[1] / sheet.size[0]
    if map_h > 30:
        map_w, map_h = 30.0 * sheet.size[0] / sheet.size[1], 30.0
    thumb = sheet_map_svg(job, sheet, labels=False, standalone=False)
    inner = thumb[thumb.index(">") + 1:-len("</svg>")]
    vb = thumb[thumb.index('viewBox="') + 9:].split('"')[0]
    lines.append(f'<svg x="{95 - map_w:.2f}" y="{y + 4:.2f}" width="{map_w:.2f}" height="{map_h:.2f}" '
                 f'viewBox="{vb}" preserveAspectRatio="xMidYMid meet">{inner}</svg>')
    # the parts, wrapped to the left column
    y += 7.0
    text(5, y, "PARTS", 2.4, "600", LINE)
    labels = sheet.labels
    row, rows = "", []
    for label in labels:
        trial = f"{row} {label}".strip()
        if len(trial) > 34:
            rows.append(row)
            row = label
        else:
            row = trial
    if row:
        rows.append(row)
    if len(rows) > 6:
        rows = rows[:5] + [f"… and {sum(len(r.split()) for r in rows[5:])} more (see the cut list)"]
    for r in rows:
        y += 3.6
        text(5, y, r, 2.9)
    # the settings, across the bottom
    y = max(y + 5.0, 47.0)
    lines.append(f'<line x1="5" y1="{y - 3:.2f}" x2="95" y2="{y - 3:.2f}" stroke="{FAINT}" stroke-width="0.25"/>')
    klass = laser_settings.CLASS_NAMES[laser_settings.laser_class(job.opts.laser_power_w)]
    text(5, y, f"START SETTINGS · {klass}", 2.4, "600", LINE)
    for line, colour in zip(_settings_lines(job, mat), ("#d00000", "#0000d0", INK)):
        y += 3.6
        lines.append(f'<rect x="5" y="{y - 2.2:.2f}" width="2.2" height="2.2" fill="{colour}"/>')
        text(8.5, y, line, 2.9)
    if s:
        text(5, H - 3.2, "Starting points: run a test grid on an offcut first. Every machine differs.", 2.2,
             fill=LINE)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H}mm" viewBox="0 0 {W} {H}">'
            f'<rect x="0.6" y="0.6" width="{W - 1.2}" height="{H - 1.2}" rx="2.5" fill="#fff" stroke="{LINE}" '
            f'stroke-width="0.3" stroke-dasharray="1.5 1"/>' + "".join(lines) + "</svg>")


# --- the printable cut list -----------------------------------------------------------------------

_CSS = """
@page { size: A4; margin: 12mm; }
* { box-sizing: border-box; }
body { font-family: 'Segoe UI', Helvetica, Arial, sans-serif; color: #222; font-size: 9.5pt; margin: 0 auto;
       max-width: 190mm; line-height: 1.35; }
h1 { font-weight: 500; font-size: 18pt; margin: 0 0 2mm; letter-spacing: .01em; }
h2 { font-weight: 500; font-size: 11.5pt; margin: 7mm 0 2mm; padding-bottom: 1mm; border-bottom: .3mm solid #ccc; }
h3 { font-weight: 500; font-size: 10pt; margin: 4mm 0 1.5mm; }
.meta { color: #777; margin: 0 0 4mm; }
.facts { display: grid; grid-template-columns: repeat(4, 1fr); gap: 2mm; margin: 2mm 0; }
.facts div { border: .25mm solid #ddd; padding: 2mm 2.5mm; }
.facts b { display: block; font-size: 13pt; font-weight: 500; }
.facts span { color: #777; font-size: 8pt; }
table { border-collapse: collapse; width: 100%; margin: 1mm 0 2mm; }
th { text-align: left; font-weight: 500; color: #666; font-size: 8pt; border-bottom: .3mm solid #bbb; padding: 1mm 1.5mm; }
td { border-bottom: .2mm solid #e4e4e4; padding: .9mm 1.5mm; vertical-align: top; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
.swatch { display: inline-block; width: 3.2mm; height: 3.2mm; border: .2mm solid #999; vertical-align: -.5mm; margin-right: 1.5mm; }
.legend span { margin-right: 5mm; white-space: nowrap; }
.proc { display: inline-block; width: 6mm; height: 0; border-top: .6mm solid; vertical-align: middle; margin-right: 1.5mm; }
.note { color: #666; font-size: 8.5pt; }
.flag { color: #8a4b00; }
.map { margin: 2mm 0 5mm; break-inside: avoid; }
.map svg { width: 100%; height: auto; }
.stickers { display: grid; grid-template-columns: repeat(auto-fill, 100mm); gap: 4mm; }
.stickers svg { width: 100mm; height: 70mm; }
.pb { break-before: page; }
@media screen { body { padding: 10mm 0; } }
"""


def cut_list_html(job, files: dict | None = None) -> str:
    """The printable cut list (see the module docstring)."""
    totals = job.totals()
    summary = job.summary()
    klass = laser_settings.CLASS_NAMES[laser_settings.laser_class(job.opts.laser_power_w)]
    out = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Cut list · Almond laser cut</title>"
           f"<style>{_CSS}</style></head><body>",
           "<h1>Laser-cut list</h1>",
           f"<p class='meta'>{datetime.now():%d %B %Y, %H:%M} · scale 1:{job.opts.scale:g} · "
           f"{len(job.parts)} parts, {sum(p.quantity for p in job.parts)} pieces · laser {_e(klass)} · "
           f"Almond {__version__}</p>"]
    out.append("<div class='facts'>"
               f"<div><b>{totals['sheets']}</b><span>sheets</span></div>"
               f"<div><b>{totals['sheet_area_m2']:.3f} m²</b><span>sheet material</span></div>"
               f"<div><b>{totals['parts_area_m2']:.3f} m²</b><span>in parts</span></div>"
               f"<div><b>{totals['utilisation']:.0%}</b><span>used · {totals['waste_m2']:.3f} m² offcut</span></div>"
               "</div>")
    # board types
    out.append("<h2>Boards to use</h2><table><tr><th>Board</th><th>Type</th><th class='n'>Thickness</th>"
               "<th class='n'>Sheet</th><th class='n'>Sheets</th><th class='n'>Pieces</th><th class='n'>Used</th>"
               "<th>Kerf</th></tr>")
    for m in summary["materials"]:
        kerf = f"{m['kerf_mm']:g} mm compensated" if m["kerf_mm"] else (
            f"not compensated (about {m['typical_kerf_mm']:g} mm)" if m["typical_kerf_mm"] else "not compensated")
        out.append(f"<tr><td>{_e(m['name'])}</td><td>{_e(m['type'])}</td><td class='n'>{m['thickness_mm']:g} mm</td>"
                   f"<td class='n'>{_mm(m['sheet_mm'][0])} × {_mm(m['sheet_mm'][1])} mm</td><td class='n'>{m['sheets']}</td>"
                   f"<td class='n'>{m['parts']}</td><td class='n'>{m['utilisation']:.0%}</td><td>{_e(kerf)}</td></tr>")
    out.append("</table>")
    # settings
    out.append(f"<h2>Laser settings to start from · {_e(klass)}</h2><table><tr><th>Board</th><th>Layer</th>"
               "<th>Process</th><th class='n'>Speed</th><th class='n'>Power</th><th class='n'>Passes</th></tr>")
    layers = [("CUT", "cut", "#ff0000", "cut through"), ("SCORE", "score", "#0000ff", "light line: where parts land")]
    if job.opts.labels == "engrave":
        layers.append(("LABEL", "engrave", "#000000", "labels, vector engrave"))
    for mat in job.used_materials():
        s = job.settings(mat)
        if not s:
            out.append(f"<tr><td>{_e(mat.name)}</td><td colspan='5' class='note'>Generic board: pick a material type "
                       "for suggested settings.</td></tr>")
            continue
        for k, (layer, key, colour, what) in enumerate(layers):
            row = s[key]
            out.append(f"<tr><td>{_e(mat.name) if k == 0 else ''}</td><td><span class='proc' style='border-color:{colour}'>"
                       f"</span>{layer}</td><td>{what}</td><td class='n'>{row['speed_mm_s']:g} mm/s</td>"
                       f"<td class='n'>{row['power_pct']} %</td><td class='n'>{row['passes']}</td></tr>")
        out.append(f"<tr><td></td><td colspan='5' class='note'>{_e(s['note'])}</td></tr>")
    out.append("</table>")
    out.append(f"<p class='note'>{_e(laser_settings.CAVEAT)} {_e(laser_settings.SAFETY)} The files' colours are "
               "LightBurn's palette: red C02 cut, blue C01 score, black C00 labels, grey C08 the sheet edge (set it "
               "not to output). RDWorks sorts layers by the same colours.</p>")
    # legend
    out.append("<h2>Legend</h2><p class='legend'>")
    for row in summary["legend"]:
        out.append(f"<span><i class='swatch' style='background:{row['colour']}'></i>{_e(row['name'])} · "
                   f"{row['parts']} parts</span>")
    out.append("</p>")
    # schedule
    out.append("<h2>Parts in assembly order</h2>")
    rows = part_rows(job)
    for level in sorted({r["level"] for r in rows}, key=lambda v: int(v[1:])):
        colour = "#%02x%02x%02x" % job.colour(next(p for p in job.parts if f"L{p.level}" == level)) \
            if job.opts.colour_by == "level" else None
        swatch = f"<i class='swatch' style='background:{colour}'></i>" if colour else ""
        out.append(f"<h3>{swatch}Level {level[1:]}</h3><table><tr><th>Label</th><th>Element</th><th>Board</th>"
                   "<th class='n'>Size</th><th class='n'>Qty</th><th class='n'>Sheet</th><th>Notes</th></tr>")
        for r in rows:
            if r["level"] != level:
                continue
            notes = _e(r["notes"])
            out.append(f"<tr><td><b>{_e(r['label'])}</b></td><td>{_e(r['element'])}</td><td>{_e(r['material'])}</td>"
                       f"<td class='n'>{r['width_mm']} × {r['height_mm']}</td><td class='n'>{r['quantity']}</td>"
                       f"<td class='n'>{_e(r['sheets'])}</td><td class='note'>{notes}</td></tr>")
        out.append("</table>")
    flags = job.flags()
    if flags:
        out.append("<h2>Needs attention</h2><ul>")
        for f in flags:
            out.append(f"<li class='flag'>{_e(f['object'])}{' (' + _e(f['part']) + ')' if f['part'] else ''}: "
                       f"{_e(f['fix'])}</li>")
        out.append("</ul>")
    # maps
    out.append("<h2 class='pb'>Sheet maps</h2>")
    for sheet in job.sheets:
        stem = (files or {}).get(id(sheet), "")
        out.append(f"<div class='map'><h3>{_e(sheet.material.name)} · sheet {sheet.index} of "
                   f"{sum(1 for s in job.sheets if s.material.name == sheet.material.name)} · {sheet.used_share:.0%} used"
                   + (f" · <span class='note'>{_e(stem)}.dxf / .svg</span>" if stem else "") + "</h3>"
                   + sheet_map_svg(job, sheet, standalone=False) + "</div>")
    out.append("<h2 class='pb'>Sheet labels</h2><p class='note'>Print at 100 %, cut along the dashed line and tape "
               "each label on its sheet before cutting.</p><div class='stickers'>")
    for sheet in job.sheets:
        of = sum(1 for s in job.sheets if s.material.name == sheet.material.name)
        out.append(sticker_svg(job, sheet, of))
    out.append("</div></body></html>")
    return "\n".join(out)


def write_docs(job, folder: Path, stems: dict) -> dict:
    """Cut list (HTML, CSV), and a label and a map SVG per sheet. ``stems``: id(sheet) -> file stem."""
    folder = Path(folder)
    html_path, csv_path = folder / "cut_list.html", folder / "cut_list.csv"
    write_csv(job, csv_path)
    html_path.write_text(cut_list_html(job, stems), encoding="utf-8")
    labels, maps = [], []
    for sheet in job.sheets:
        of = sum(1 for s in job.sheets if s.material.name == sheet.material.name)
        stem = stems[id(sheet)]
        (folder / f"{stem}_label.svg").write_text(sticker_svg(job, sheet, of), encoding="utf-8")
        (folder / f"{stem}_map.svg").write_text(sheet_map_svg(job, sheet), encoding="utf-8")
        labels.append(str(folder / f"{stem}_label.svg"))
        maps.append(str(folder / f"{stem}_map.svg"))
    return {"html": str(html_path), "csv": str(csv_path), "sheet_labels": labels, "sheet_maps": maps}
