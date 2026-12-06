"""Render the app icon PNGs Briefcase needs from the shapes below.

Briefcase (`icon = "icons/insight"` in pyproject.toml) looks for
insight-{square,round}-{48..1280}.png and insight-adaptive-{108..432}.png.
The adaptive icon is only the foreground glyph; its background is
`splash_background_color` in pyproject.toml, so keep BG in step with it.
Flat colours only: MuPDF does not render SVG gradients.

    uv run --with pymupdf python icons/render_icons.py
"""

from pathlib import Path

import pymupdf

HERE = Path(__file__).parent
BG = "#215570"

GLYPH = """
  <line x1="300" y1="700" x2="724" y2="700" stroke="#ffffff" stroke-opacity="0.25"
        stroke-width="28" stroke-linecap="round"/>
  <polyline points="300,600 420,480 530,560 690,360" fill="none" stroke="#ffffff"
            stroke-width="56" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="690" cy="360" r="62" fill="#79e0a8"/>
"""


def svg(body):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" '
        f'width="1024" height="1024">{body}</svg>'
    )


SHAPES = {
    "square": svg(f'<rect width="1024" height="1024" rx="224" fill="{BG}"/>' + GLYPH),
    "round": svg(f'<circle cx="512" cy="512" r="512" fill="{BG}"/>' + GLYPH),
    # Launchers show the middle 72/108 of this layer and may mask it down to the middle
    # 66/108 circle, so the glyph is shrunk around its centre to stay well inside that.
    "adaptive": svg(f'<g transform="translate(512 506) scale(0.72) translate(-512 -506)">{GLYPH}</g>'),
}

SIZES = {
    "square": [48, 72, 96, 144, 192, 320, 480, 640, 960, 1280],
    "round": [48, 72, 96, 144, 192],
    "adaptive": [108, 162, 216, 324, 432],
}


def main():
    for shape, source in SHAPES.items():
        (HERE / f"insight-{shape}.svg").write_text(source)
        doc = pymupdf.open(stream=source.encode(), filetype="svg")
        page = doc[0]
        for size in SIZES[shape]:
            zoom = size / page.rect.width
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
            pix.save(HERE / f"insight-{shape}-{size}.png")


if __name__ == "__main__":
    main()
