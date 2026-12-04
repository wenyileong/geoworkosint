"""Draw the GeoWork OSINT icon and write it in every format the interface and a build need.

Design: the flat indigo rounded square shared by the research suite (the International Tax Network
Lab's accent colour), with the suite's white-ringed nodes. Three known points (sky blue, this tool's
colour) send bearing lines to a hidden point at the centre, drawn as a hollow white marker inside a
dashed credible region: resection, the method of Phase 3. At 16 to 48 pixels the region is left out and
the lines are heavier, so the nodes stay legible.

Run from the repository root (needs Pillow, a development-only dependency):

    python packaging/icon/make_icon.py

Outputs (committed, so neither the interface nor a build needs Pillow):
    packaging/icon/geoworkosint.svg            editable source of the design
    packaging/geoworkosint.ico                 Windows icon, 16 to 256 px
    src/geoworkosint/ui/web/icon.svg           the interface's icon and favicon
    src/geoworkosint/ui/web/icon_256.png       for systems without SVG icons
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SIZE = 1024
SUPERSAMPLE = 4

BACKGROUND = "#4338CA"
WHITE = "#FFFFFF"
TOOL = "#0EA5E9"  # sky blue: GeoWork OSINT's colour in the suite

CORNER = 220
POINTS = ((262, 300), (762, 300), (512, 830))
TARGET = (512, 540)
RAY_WIDTH = 34
NODE_RADIUS, RING = 112, 34
TARGET_RADIUS, TARGET_HOLE = 64, 30
REGION_RADIUS, REGION_WIDTH, REGION_DASHES = 158, 22, 12
SMALL = {"ray": 72, "node": 168, "ring": 46, "target": 96, "hole": 40}


def _circle(d: ImageDraw.ImageDraw, c, r: float, s: float, fill) -> None:
    d.ellipse([c[0] * s - r * s, c[1] * s - r * s, c[0] * s + r * s, c[1] * s + r * s], fill=fill)


def _draw(px: int, small: bool) -> Image.Image:
    s = px * SUPERSAMPLE / SIZE
    img = Image.new("RGBA", (px * SUPERSAMPLE,) * 2, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, SIZE * s - 1, SIZE * s - 1], radius=CORNER * s, fill=BACKGROUND)
    if not small:
        veil = Image.new("RGBA", img.size, (0, 0, 0, 0))
        _circle(ImageDraw.Draw(veil), TARGET, REGION_RADIUS, s, (255, 255, 255, 41))
        img.alpha_composite(veil)
        d = ImageDraw.Draw(img)
        box = [(TARGET[0] - REGION_RADIUS) * s, (TARGET[1] - REGION_RADIUS) * s,
               (TARGET[0] + REGION_RADIUS) * s, (TARGET[1] + REGION_RADIUS) * s]
        step = 360 / REGION_DASHES
        for k in range(REGION_DASHES):
            d.arc(box, k * step, k * step + step * 0.62, fill=WHITE, width=round(REGION_WIDTH * s))
    ray = (SMALL["ray"] if small else RAY_WIDTH) * s
    for p in POINTS:
        d.line([tuple(v * s for v in p), tuple(v * s for v in TARGET)], fill=WHITE, width=round(ray))
    tr, th = (SMALL["target"], SMALL["hole"]) if small else (TARGET_RADIUS, TARGET_HOLE)
    _circle(d, TARGET, tr, s, WHITE)
    _circle(d, TARGET, th, s, BACKGROUND)
    node, ring = (SMALL["node"], SMALL["ring"]) if small else (NODE_RADIUS, RING)
    for p in POINTS:
        _circle(d, p, node, s, WHITE)
        _circle(d, p, node - ring, s, TOOL)
    return img.resize((px, px), Image.LANCZOS)


def icon(px: int) -> Image.Image:
    return _draw(px, small=px <= 48)


def svg() -> str:
    circ = 2 * math.pi * REGION_RADIUS
    dash = circ / REGION_DASHES
    rays = "".join(f'<line x1="{x}" y1="{y}" x2="{TARGET[0]}" y2="{TARGET[1]}"/>' for x, y in POINTS)
    nodes = "".join(f'<circle cx="{x}" cy="{y}" r="{NODE_RADIUS}" fill="{WHITE}"/>'
                    f'<circle cx="{x}" cy="{y}" r="{NODE_RADIUS - RING}" fill="{TOOL}"/>' for x, y in POINTS)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SIZE} {SIZE}" role="img" aria-label="GeoWork OSINT">\n'
        f'  <rect width="{SIZE}" height="{SIZE}" rx="{CORNER}" fill="{BACKGROUND}"/>\n'
        f'  <circle cx="{TARGET[0]}" cy="{TARGET[1]}" r="{REGION_RADIUS}" fill="{WHITE}" fill-opacity="0.16" '
        f'stroke="{WHITE}" stroke-width="{REGION_WIDTH}" stroke-dasharray="{dash * 0.62:.1f} {dash * 0.38:.1f}"/>\n'
        f'  <g stroke="{WHITE}" stroke-linecap="round" stroke-width="{RAY_WIDTH}">{rays}</g>\n'
        f'  <circle cx="{TARGET[0]}" cy="{TARGET[1]}" r="{TARGET_RADIUS}" fill="{WHITE}"/>'
        f'<circle cx="{TARGET[0]}" cy="{TARGET[1]}" r="{TARGET_HOLE}" fill="{BACKGROUND}"/>\n'
        f'  {nodes}\n'
        f'</svg>\n'
    )


def main() -> None:
    text = svg()
    (ROOT / "packaging/icon/geoworkosint.svg").write_text(text, encoding="utf-8")
    web = ROOT / "src/geoworkosint/ui/web"
    web.mkdir(parents=True, exist_ok=True)
    (web / "icon.svg").write_text(text, encoding="utf-8")
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [icon(px) for px in sizes]
    frames[-1].save(ROOT / "packaging/geoworkosint.ico", sizes=[(px, px) for px in sizes], append_images=frames[:-1])
    icon(256).save(web / "icon_256.png")


if __name__ == "__main__":
    main()
