"""Render the app icon files from the SVGs in slamdeck/assets (run after editing them).

    pip install cairosvg pillow
    python packaging/make_icons.py

Sizes up to 32 px use slamdeck-small.svg (no glow or bolt, which turn to mush that small).
Writes slamdeck/assets/icon-<size>.png (window and tray icon) and slamdeck.ico (Windows).
"""

from io import BytesIO
from pathlib import Path

import cairosvg
from PIL import Image

ASSETS = Path(__file__).resolve().parent.parent / "slamdeck" / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def render(size: int) -> Image.Image:
    svg = ASSETS / ("slamdeck-small.svg" if size <= 32 else "slamdeck.svg")
    png = cairosvg.svg2png(url=str(svg), output_width=size, output_height=size)
    return Image.open(BytesIO(png)).convert("RGBA")


def main() -> None:
    images = {size: render(size) for size in SIZES}
    for size, im in images.items():
        im.save(ASSETS / f"icon-{size}.png", optimize=True)
    biggest = images[SIZES[-1]]
    biggest.save(ASSETS / "slamdeck.ico", format="ICO", sizes=[(s, s) for s in SIZES],
                 append_images=[images[s] for s in SIZES[:-1]])
    print("wrote", ", ".join(f"icon-{s}.png" for s in SIZES), "and slamdeck.ico")


if __name__ == "__main__":
    main()
