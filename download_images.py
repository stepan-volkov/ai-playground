#!/usr/bin/env python3
"""Download real planet and moon images, resize them to 128x128, and store in solar-system/assets."""

import os
import sys
from pathlib import Path
import subprocess

# Ensure Pillow is installed
try:
    from PIL import Image
except ImportError:
    print("Pillow not found, installing...", file=sys.stderr)
    subprocess.check_call(["python3", "-m", "pip", "install", "Pillow"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    from PIL import Image

# Mapping of names to image URLs
IMAGE_URLS = {
    "Sun": "https://upload.wikimedia.org/wikipedia/commons/thumb/9/9e/Sun.png/128px-Sun.png",
    "Mercury": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4b/Mercury_in_orbit.jpg/128px-Mercury_in_orbit.jpg",
    "Venus": "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e5/Venus-real_color.jpg/128px-Venus-real_color.jpg",
    "Earth": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/02/Blue_Marble_-_Earth_at_3x.png/128px-Blue_Marble_-_Earth_at_3x.png",
    "Mars": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/02/Mars_Full.jpg/128px-Mars_Full.jpg",
    "Jupiter": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/Jupiter_full.jpg/128px-Jupiter_full.jpg",
    "Saturn": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4e/Saturn_during_2016.png/128px-Saturn_during_2016.png",
    "Uranus": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/5e/Uranus_real.jpg/128px-Uranus_real.jpg",
    "Neptune": "https://upload.wikimedia.org/wikipedia/commons/thumb/9/98/Neptune_Full.jpg/128px-Neptune_Full.jpg",
    "Moon": "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/FullMoon.jpg/128px-FullMoon.jpg",
    "Phobos": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/47/Phobos.jpg/128px-Phobos.jpg",
    "Deimos": "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e7/Deimos.jpg/128px-Deimos.jpg",
    "Io": "https://upload.wikimedia.org/wikipedia/commons/thumb/0/0d/Io_2006.jpg/128px-Io_2006.jpg",
    "Europa": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4f/Europa_full.jpg/128px-Europa_full.jpg",
    "Ganymede": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/65/Ganymede_full.jpg/128px-Ganymede_full.jpg",
    "Callisto": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/Callisto_full.jpg/128px-Callisto_full.jpg",
    "Titan": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6a/Titan_full.jpg/128px-Titan_full.jpg",
}

ASSETS_DIR = Path(__file__).resolve().parent / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

for name, url in IMAGE_URLS.items():
    tmp_path = ASSETS_DIR / f"{name.lower()}_tmp"
    # download the image using urllib
    try:
        import urllib.request, ssl
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        context = ssl._create_unverified_context()
        with urllib.request.urlopen(req, context=context) as resp:
            data = resp.read()
        # write to temp file
        with open(tmp_path, "wb") as f:
            f.write(data)
    except Exception as e:
        print(f"Failed to download {url}: {e}", file=sys.stderr)
        continue
    try:
        with Image.open(tmp_path) as img:
            img = img.convert("RGBA")
            img.thumbnail((128, 128), Image.LANCZOS)
            out_path = ASSETS_DIR / f"{name.lower()}.png"
            img.save(out_path, format="PNG")
            print(f"Saved {out_path}")
    finally:
        try:
            tmp_path.unlink()
        except Exception:
            pass

print("All images processed.")
