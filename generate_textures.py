#!/usr/bin/env python3
"""Generate simple placeholder textures for each celestial body.

This script creates a minimal 1x1 pixel PNG for each planet, Sun, and Moon.
The PNGs are stored in ``solar-system/assets/``.
"""

from pathlib import Path
import base64

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

# Minimal PNG data: 1x1 pixel white
PNG_1x1_WHITE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/5+hHgAHggJ/PJk5AAAAAElFTkSuQmCC"
)

# List of celestial bodies to create textures for
BODIES = ["Sun", "Mercury", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Moon", "Phobos", "Deimos", "Io", "Europa", "Ganymede", "Callisto", "Titan"]

for name in BODIES:
    img_path = ASSETS_DIR / f"{name.lower()}.png"
    with open(img_path, "wb") as f:
        f.write(PNG_1x1_WHITE)

print("Textures generated in", ASSETS_DIR)

