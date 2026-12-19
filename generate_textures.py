#!/usr/bin/env python3
"""Generate colored placeholder textures for each celestial body.

This script creates a 128×128 PNG filled with a color that roughly matches the
corresponding planet or moon.  The images are stored in
``solar-system/assets/`` and replace the previous 1×1 pixel placeholders.
"""

from pathlib import Path
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

# RGB colors for each body (values chosen to be visually distinct)
COLORS = {
    "Sun": (255, 255, 0),
    "Mercury": (200, 200, 200),
    "Venus": (255, 204, 102),
    "Earth": (0, 255, 0),
    "Mars": (255, 0, 0),
    "Jupiter": (200, 200, 0),
    "Saturn": (255, 200, 150),
    "Uranus": (150, 200, 255),
    "Neptune": (0, 0, 255),
    "Moon": (200, 200, 200),
    "Phobos": (200, 200, 200),
    "Deimos": (150, 150, 150),
    "Io": (200, 200, 200),
    "Europa": (200, 200, 200),
    "Ganymede": (200, 200, 200),
    "Callisto": (200, 200, 200),
    "Titan": (200, 200, 200),
}

SIZE = 128

for name, color in COLORS.items():
    img_path = ASSETS_DIR / f"{name.lower()}.png"
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    # Draw a filled circle
    draw = ImageDraw.Draw(img)
    draw.ellipse([0, 0, SIZE, SIZE], fill=color, outline=(0, 0, 0, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=(0, 0, 0))
    img.save(img_path)

print("Textures generated in", ASSETS_DIR)

