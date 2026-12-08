"""Grade clean-block Make2D output against architectural drawing practice, and draw sheets.

Input: one JSON per block written by drawset.py draw (the Make2D export of
almond_mcp.block_drawing: plan, front, side and axon of each placed block; visible curves as
polylines in mm with their source layer and silhouette type). The clean-up and the grader live
in almond_mcp/block_drawing.py, which the draw_clean_block MCP tool uses too. No Rhino needed here.

    python drawing_qa.py grade  <export_dir>            # grades.json + a table
    python drawing_qa.py sheets <export_dir> <out_dir>  # A3 catalogue sheets (SVG + PNG) at 1:20

The rubric (fixed before the first grading run; see docs/clean-block-drawing-standard.md):

    A    usable after manual cleanup: fidelity gates pass, size within tolerance
    AA   usable as drawn at 1:50: + no more than 1 % doubled lines, 5 % fragment curves,
         25 % of linework crowded at 1:20
    AAA  presentation/publication quality at 1:20-1:50: + no doubled lines (<= 0.1 %),
         <= 1 % fragments, closed plan outline, <= 10 % crowded at 1:20, profile and
         detail lines separated onto lineweighted layers
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from almond_mcp.block_drawing import GRADED_VIEWS as VIEWS, clean, grade, load  # noqa: E402


def main_grade(export_dir: Path, cleaned: bool = True) -> list[dict]:
    plans = json.loads((REPO / "GeneratedAssetfiles" / "clean_blocks.json").read_text(encoding="utf-8"))["assets"]
    manifest = {a["asset_id"]: a for a in json.loads((REPO / "GeneratedAssetfiles" / "manifest.json").read_text(encoding="utf-8"))["assets"]}
    rows = []
    for path in sorted(Path(export_dir).glob("gen-*.json")):
        data = load(path)
        rows.append(grade(data, manifest[data["asset"]]["passport"], plans.get(data["asset"], {}), cleaned))
    (Path(export_dir) / ("grades.json" if cleaned else "grades_raw.json")).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"{'asset':38s} grade  doubled  frag   crowd20 crowd50 closure size  failed")
    for r in rows:
        v = r["views"]
        print(f"{r['asset']:38s} {r['grade']:5s} {max(x['doubled_share'] for x in v.values()):7.2%} "
              f"{max(x['fragment_share'] for x in v.values()):6.2%} {max(x['crowded_1_20_share'] for x in v.values()):7.2%} "
              f"{max(x['crowded_1_50_share'] for x in v.values()):7.2%} {v['plan'].get('closure', 0):6.3f}  "
              f"{'ok' if 'size' not in r['failed_checks'] else r['size_error_mm']}  {','.join(r['failed_checks'])}")
    counts = {g: sum(1 for r in rows if r["grade"] == g) for g in ("AAA", "AA", "A", "-")}
    print(counts)
    return rows


# --- sheets: A3, true scale, vector SVG + raster preview ------------------------------------

A3 = (420.0, 297.0)
PEN = {"PROFILE": 0.35, "VISIBLE": 0.18, "DETAIL": 0.13, "DIM": 0.13, "BORDER": 0.7, "FRAME": 0.35, "THIN": 0.18}


class Sheet:
    """Paper-space drawing in mm (origin top left, y down) -> SVG and PNG."""

    def __init__(self, size=A3):
        self.size, self.ops = size, []

    def line(self, pts, pen):
        width = PEN[pen] if isinstance(pen, str) else float(pen)
        self.ops.append(("line", [tuple(map(float, p)) for p in pts], width))

    def rect(self, x, y, w, h, pen):
        self.line([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], pen)

    def text(self, x, y, s, height=2.5, anchor="start", bold=False):
        self.ops.append(("text", (float(x), float(y)), str(s), float(height), anchor, bold))

    def svg(self) -> str:
        w, h = self.size
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">',
               f'<rect width="{w}" height="{h}" fill="white"/>',
               '<g fill="none" stroke="black" stroke-linecap="round" stroke-linejoin="round">']
        for op in self.ops:
            if op[0] == "line":
                pts = " ".join(f"{x:.3f},{y:.3f}" for x, y in op[1])
                out.append(f'<polyline points="{pts}" stroke-width="{op[2]}"/>')
        out.append("</g>")
        for op in self.ops:
            if op[0] == "text":
                (x, y), s, hgt, anchor, bold = op[1:]
                s = s.replace("&", "&amp;").replace("<", "&lt;")
                weight = ' font-weight="bold"' if bold else ""
                out.append(f'<text x="{x:.2f}" y="{y:.2f}" font-family="Arial, Helvetica, sans-serif" '
                           f'font-size="{hgt * 1.4:.2f}" text-anchor="{anchor}"{weight}>{s}</text>')
        out.append("</svg>")
        return "\n".join(out)

    def png(self, path, dpi=200):
        from PIL import Image, ImageDraw, ImageFont
        ss = 2
        k = dpi / 25.4 * ss
        img = Image.new("L", (int(self.size[0] * k), int(self.size[1] * k)), 255)
        d = ImageDraw.Draw(img)
        for op in self.ops:
            if op[0] == "line":
                d.line([(x * k, y * k) for x, y in op[1]], fill=0, width=max(1, round(op[2] * k)), joint="curve")
        for op in self.ops:
            if op[0] == "text":
                (x, y), s, hgt, anchor, bold = op[1:]
                font = ImageFont.truetype("arialbd.ttf" if bold else "arial.ttf", max(6, int(hgt * 1.4 * k)))
                d.text((x * k, y * k), s, fill=0, font=font, anchor={"start": "ls", "middle": "ms", "end": "rs"}[anchor])
        img.resize((int(self.size[0] * dpi / 25.4), int(self.size[1] * dpi / 25.4)), Image.LANCZOS).save(path)


def _extent(curves):
    pts = np.concatenate([c[2] for c in curves])
    return pts.min(axis=0), pts.max(axis=0)


def place_view(sheet, curves, origin, denominator):
    """Draw model curves (mm) with their lower-left at paper point ``origin`` (mm, y down)."""
    lo, _ = _extent(curves)
    for layer, _, c in curves:
        sheet.line([(origin[0] + (x - lo[0]) / denominator, origin[1] - (y - lo[1]) / denominator) for x, y in c], layer)


def dimension(sheet, a, b, offset, text, vertical=False):
    """ISO 129-style linear dimension with architectural 45-degree ticks (paper mm)."""
    (x1, y1), (x2, y2) = a, b
    s = float(np.sign(offset))
    if vertical:
        x = x1 + offset
        sheet.line([(x1 + s * 1.5, y1), (x + s * 2, y1)], "DIM")
        sheet.line([(x2 + s * 1.5, y2), (x + s * 2, y2)], "DIM")
        sheet.line([(x, y1 + 2), (x, y2 - 2)], "DIM")
        for y in (y1, y2):
            sheet.line([(x - 1.2, y + 1.2), (x + 1.2, y - 1.2)], 0.35)
        sheet.text(x - 1.2 if s < 0 else x + 1.2, (y1 + y2) / 2 + 1, text, 2.5, "end" if s < 0 else "start")
    else:
        y = y1 + offset
        sheet.line([(x1, y1 + s * 1.5), (x1, y + s * 2)], "DIM")
        sheet.line([(x2, y2 + s * 1.5), (x2, y + s * 2)], "DIM")
        sheet.line([(x1 - 2, y), (x2 + 2, y)], "DIM")
        for x in (x1, x2):
            sheet.line([(x - 1.2, y + 1.2), (x + 1.2, y - 1.2)], 0.35)
        sheet.text((x1 + x2) / 2, y - 1.2, text, 2.5, "middle")


def frame(sheet, title, number, scale, total, notes, series="ACB"):
    mesh = series == "ACM"
    import time as _time
    w, h = sheet.size
    sheet.rect(20.0, 10.0, w - 30, h - 20, "BORDER")  # ISO 5457: 20 mm filing margin, 10 mm others
    tb_w, tb_h = 180.0, 32.0
    x0, y0 = w - 10 - tb_w, h - 10 - tb_h
    sheet.rect(x0, y0, tb_w, tb_h, "FRAME")
    for yy in (y0 + 12, y0 + 22):
        sheet.line([(x0, yy), (x0 + tb_w, yy)], "THIN")
    for xx in (x0 + 110, x0 + 145):
        sheet.line([(xx, y0 + 12), (xx, y0 + tb_h)], "THIN")
    sheet.text(x0 + 3, y0 + 5, "ALMOND LIBRARY MESH DRAWINGS" if mesh else "ALMOND CLEAN-BLOCK CATALOGUE", 2.5, bold=True)
    sheet.text(x0 + 3, y0 + 10, title, 3.5, bold=True)
    sheet.text(x0 + 3, y0 + 16, ("Welded library meshes (no clean block); Make2D generalized for scale (ISO 128)" if mesh
                                 else "Native Rhino blocks; Make2D joined, de-duplicated, generalized for scale (ISO 128)"), 1.8)
    sheet.text(x0 + 3, y0 + 20, notes, 1.8)
    sheet.text(x0 + 113, y0 + 16, "SCALE", 1.8)
    sheet.text(x0 + 113, y0 + 20.5, scale, 3.5)
    sheet.text(x0 + 148, y0 + 16, "SHEET", 1.8)
    sheet.text(x0 + 148, y0 + 20.5, f"{number} / {total}", 3.5)
    sheet.text(x0 + 3, y0 + 26, "Units mm. Third-angle projection. Generated asset, not a manufacturer-verified product.", 1.8)
    sheet.text(x0 + 3, y0 + 30, "CC BY 4.0 Almond generated asset library", 1.8)
    sheet.text(x0 + 113, y0 + 26, "DATE", 1.8)
    sheet.text(x0 + 113, y0 + 30, _time.strftime("%Y-%m-%d"), 2.5)
    sheet.text(x0 + 148, y0 + 26, "DRAWING", 1.8)
    sheet.text(x0 + 148, y0 + 30, f"{series}-{number:03d}", 2.5)
    sx, sy = x0 + 168, y0 + 6  # third-angle projection symbol (ISO 5456-2)
    sheet.line([(sx - 8, sy - 2), (sx - 1.5, sy - 3.4), (sx - 1.5, sy + 3.4), (sx - 8, sy + 2), (sx - 8, sy - 2)], 0.25)
    t = np.linspace(0, 2 * np.pi, 48)
    for r in (1.7, 3.4):
        sheet.line(np.column_stack([sx + 4.5 + r * np.cos(t), sy + r * np.sin(t)]), 0.25)


LABEL_W = 46.0  # paper mm taken by "FRONT ELEVATION  1:20" at 2.5 mm text


def _layout(views, den):
    ext = {n: _extent(v) for n, v in views.items() if v}
    W = ext["front"][1][0] - ext["front"][0][0]
    H = ext["front"][1][1] - ext["front"][0][1]
    D = ext["plan"][1][1] - ext["plan"][0][1]
    S = ext["side"][1][0] - ext["side"][0][0]
    gap_x = max(14.0, LABEL_W + 4 - W / den)  # the front view's label must clear the side view
    need_w = 16 + W / den + gap_x + max(S / den + 4, LABEL_W) + 12  # the height dimension stands right of it
    need_h = 22 + D / den + 20 + H / den + 22
    return W, H, D, S, gap_x, need_w, need_h


def sheet_scale(views, cell) -> int:
    """Largest ISO 5455 scale (1:5, 1:10, 1:20, 1:25, 1:50, 1:100) at which the views fit the cell."""
    for den in (5, 10, 20, 25, 50, 100):
        _, _, _, _, _, need_w, need_h = _layout(views, den)
        if need_w <= cell[2] and need_h <= cell[3]:
            return den
    return 100


def block_drawing(sheet, views, cell, label, den):
    """Plan above front elevation, side elevation right of front (third angle), at 1:``den``."""
    x, y, w, h = cell
    W, H, D, S, gap_x, _, _ = _layout(views, den)
    gap_y = 20.0
    fx = x + 16
    plan_top = y + 22
    fy = plan_top + D / den + gap_y + H / den  # front elevation lower edge (paper, y down)
    place_view(sheet, views["plan"], (fx, plan_top + D / den), den)
    place_view(sheet, views["front"], (fx, fy), den)
    sx = fx + W / den + gap_x
    place_view(sheet, views["side"], (sx, fy), den)
    dimension(sheet, (fx, fy), (fx + W / den, fy), 7, f"{W:.0f}")
    dimension(sheet, (sx + S / den, fy), (sx + S / den, fy - H / den), 6, f"{H:.0f}", vertical=True)
    dimension(sheet, (fx, plan_top + D / den), (fx, plan_top), -6, f"{D:.0f}", vertical=True)
    sheet.text(fx, plan_top - 3, f"PLAN  1:{den}", 2.5, bold=True)
    sheet.text(fx, fy + 15, f"FRONT ELEVATION  1:{den}", 2.5, bold=True)
    sheet.text(sx, fy + 15, f"SIDE ELEVATION  1:{den}", 2.5, bold=True)
    sheet.text(x + 2, y + 7, label, 3.5, bold=True)
    sheet.line([(x + 2, y + 9), (x + w - 4, y + 9)], "THIN")


def main_sheets(export_dir: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    grades_path = export_dir / "grades.json"
    grades = {g["asset"]: g for g in json.loads(grades_path.read_text(encoding="utf-8"))} if grades_path.is_file() else {}
    files = sorted(export_dir.glob("gen-*.json"))
    # drawings of placed library meshes (no clean block) are their own series
    series = "ACM" if files and all(json.loads(f.read_text(encoding="utf-8")).get("source") == "mesh" for f in files) else "ACB"
    pages = [files[i:i + 2] for i in range(0, len(files), 2)]
    for n, page in enumerate(pages, 1):
        sheet = Sheet()
        scales, names = [], []
        for slot, path in enumerate(page):
            data = load(path)
            cell = (22 + slot * 196, 12, 192, 272 if slot == 0 else 230)  # right cell stops above the title block
            den = sheet_scale({name: data["views"][name] for name in VIEWS}, cell)
            views = {name: clean(data["views"][name], den) for name in VIEWS}  # generalized for this scale
            g = grades.get(data["asset"], {})
            block_drawing(sheet, views, cell, data["asset"] + "   grade " + g.get("grade", "?"), den)
            scales.append(f"1:{den}")
            names.append(data["asset"].replace("gen-", ""))
        frame(sheet, " + ".join(names), n, " / ".join(dict.fromkeys(scales)), len(pages),
              "Lineweights 0.35 profile / 0.18 visible / 0.13 detail and dimensions (ISO 128-20 series)", series)
        (out_dir / f"{series}-{n:03d}.svg").write_text(sheet.svg(), encoding="utf-8")
        sheet.png(out_dir / f"{series}-{n:03d}.png")
        print(out_dir / f"{series}-{n:03d}.png")


if __name__ == "__main__":
    if sys.argv[1] == "grade":
        main_grade(Path(sys.argv[2]), cleaned="--raw" not in sys.argv)
    elif sys.argv[1] == "sheets":
        main_sheets(Path(sys.argv[2]), Path(sys.argv[3]))
