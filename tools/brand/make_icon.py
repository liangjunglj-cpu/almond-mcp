"""Almond 'faceted seed' icon: one geometry, written as SVG and rasterised with Pillow (4x supersampling).

Large sizes show the full triangulation with nodes; small sizes (<= 48 px) drop the nodes and some
diagonals and thicken the lines so the almond still reads.
python make_icon.py <out_dir>
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
PAPER, RED, INK, EDGE = "#F0EFE9", "#EB4228", "#1F1F1F", "#DAD6CB"
N = {"T": (256, 66), "UL": (140, 188), "UC": (256, 188), "UR": (372, 188),
     "LL": (134, 322), "LC": (256, 322), "LR": (378, 322), "B": (256, 446)}
OUTLINE = ["T", "UR", "LR", "B", "LL", "UL"]
FULL = [("T", "UC"), ("UL", "UC"), ("UC", "UR"), ("LL", "LC"), ("LC", "LR"), ("UC", "LC"), ("LC", "B"),
        ("UL", "LC"), ("UR", "LC"), ("LL", "UC"), ("LR", "UC")]
MID = [("T", "UC"), ("UL", "UR"), ("LL", "LR"), ("UC", "LC"), ("LC", "B"), ("UL", "LC"), ("UR", "LC"),
       ("LL", "UC"), ("LR", "UC")]
TINY = [("T", "B"), ("UL", "UR"), ("LL", "LR")]


def spec(size):
    if size <= 32:
        return TINY, 32, 0, 0
    if size <= 64:
        return MID, 24, 0, 0
    return FULL, 13, 15, 6


def svg(size_class=512):
    edges, w, r, border = spec(size_class)
    pts = " ".join(f"{N[k][0]},{N[k][1]}" for k in OUTLINE)
    lines = "".join(f'<line x1="{N[a][0]}" y1="{N[a][1]}" x2="{N[b][0]}" y2="{N[b][1]}"/>' for a, b in edges)
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="{r}"/>' for x, y in N.values()) if r else ""
    tile = f'<rect x="{border/2}" y="{border/2}" width="{512-border}" height="{512-border}" rx="112" fill="{PAPER}"' + \
           (f' stroke="{EDGE}" stroke-width="{border}"/>' if border else "/>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">'
            f'<title>Almond</title>{tile}'
            f'<g fill="none" stroke="{RED}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round">'
            f'<polygon points="{pts}"/>{lines}</g>'
            f'<g fill="{INK}">{dots}</g></svg>\n')


def png(size):
    edges, w, r, border = spec(size)
    ss = 4
    s = size * ss / 512
    img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([border / 2 * s, border / 2 * s, (512 - border / 2) * s, (512 - border / 2) * s],
                        radius=112 * s, fill=PAPER, outline=EDGE if border else None, width=max(1, round(border * s)))
    P = lambda k: (N[k][0] * s, N[k][1] * s)
    lw = max(1, round(w * s))

    def seg(a, b):
        d.line([a, b], fill=RED, width=lw)
        for c in (a, b):
            d.ellipse([c[0] - lw / 2, c[1] - lw / 2, c[0] + lw / 2, c[1] + lw / 2], fill=RED)

    ring = OUTLINE + OUTLINE[:1]
    for a, b in zip(ring, ring[1:]):
        seg(P(a), P(b))
    for a, b in edges:
        seg(P(a), P(b))
    if r:
        for k in N:
            x, y = P(k)
            d.ellipse([x - r * s, y - r * s, x + r * s, y + r * s], fill=INK)
    return img.resize((size, size), Image.LANCZOS)


(OUT / "almond-icon.svg").write_text(svg(512), encoding="utf-8")
(OUT / "almond-icon-small.svg").write_text(svg(48), encoding="utf-8")
for size in (32, 48, 128, 256, 512):
    png(size).save(OUT / f"almond-icon-{size}.png", optimize=True)
# preview sheet on light and dark grounds
sheet = Image.new("RGB", (1000, 300), "#FFFFFF")
dark = Image.new("RGB", (1000, 300), "#2B2B2B")
for bg in (sheet, dark):
    x = 20
    for size in (256, 128, 48, 32):
        im = Image.open(OUT / f"almond-icon-{size}.png")
        bg.paste(im, (x, 22 if size == 256 else 150 - size // 2), im)
        x += size + 40
full = Image.new("RGB", (1000, 600)); full.paste(sheet, (0, 0)); full.paste(dark, (0, 300))
full.save(OUT / "preview.png")
print("ok", sorted(p.name for p in OUT.iterdir()))
