#!/usr/bin/env python3
"""
download_and_resize.py – fetch real solar‑system images, resize to 128×128,
and overwrite the assets folder used by the viewer.
"""

import os
import sys
import ssl
import urllib.request
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    print("Pillow not found – installing", file=sys.stderr)
    import subprocess

    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "Pillow"], stdout=subprocess.DEVNULL
    )
    from PIL import Image

# ---------------------------------------------------------------------------

# 1.  Where the assets live
ASSETS_DIR = Path(__file__).resolve().parent / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

# 2.  Map of body → (URL, description)
# 2.  Map of body → (URL, description)
URLS = {
    # Planets
    "Io": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/07/Io_highest_resolution_natural_color.png/960px-Io_highest_resolution_natural_color.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Io",
    ),
    "Ganymede": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/21/Ganymede_-_Perijove_34_Composite.png/960px-Ganymede_-_Perijove_34_Composite.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Ganymede",
    ),
    "Callisto": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c6/Callisto_VGR2_C2060635_OGB.png/960px-Callisto_VGR2_C2060635_OGB.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Callisto",
    ),
    "Deimos": (
        "https://upload.wikimedia.org/wikipedia/commons/8/86/NASA-Deimos-MarsMoon-20090221.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail_unscaled",
        "Wikipedia image of Deimos",
    ),
    "Earth": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2d/Meteosat-12-fci-march-equinox-2025-noon.jpg/960px-Meteosat-12-fci-march-equinox-2025-noon.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Earth",
    ),
    "Europa": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b3/Europa_-_Perijove_45_%28cropped%29.png/960px-Europa_-_Perijove_45_%28cropped%29.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Europa",
    ),
    "Jupiter": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e2/Jupiter_OPAL_2024.png/960px-Jupiter_OPAL_2024.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Jupiter",
    ),
    "Mars": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/0c/Mars_-_August_30_2021_-_Flickr_-_Kevin_M._Gill.png/960px-Mars_-_August_30_2021_-_Flickr_-_Kevin_M._Gill.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Mars",
    ),
    "Mercury": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4a/Mercury_in_true_color.jpg/960px-Mercury_in_true_color.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Mercury",
    ),
    "Moon": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e1/FullMoon2010.jpg/960px-FullMoon2010.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Moon",
    ),
    "Neptune": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b9/Neptune_Voyager2_color_calibrated.png/960px-Neptune_Voyager2_color_calibrated.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Neptune",
    ),
    "Phobos": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/5c/Phobos_colour_2008.jpg/960px-Phobos_colour_2008.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Phobos",
    ),
    "Saturn": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/43/Saturn_global_view_from_Cassini%2C_rings_open_Better_Colour.png/960px-Saturn_global_view_from_Cassini%2C_rings_open_Better_Colour.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Saturn",
    ),
    "Sun": (
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/83/The_Sun_in_white_light.jpg/500px-The_Sun_in_white_light.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail",
        "Wikipedia image of Sun",
    ),
    "Titan": (
        "https://upload.wikimedia.org/wikipedia/commons/f/fe/Titan_in_true_color_by_Kevin_M._Gill.jpg?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail_unscaled",
        "Wikipedia image of Titan",
    ),
    "Uranus": (
        "https://upload.wikimedia.org/wikipedia/commons/6/69/Uranus_Voyager2_color_calibrated.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail_unscaled",
        "Wikipedia image of Uranus",
    ),
    "Venus": (
        "https://upload.wikimedia.org/wikipedia/commons/5/5c/Venus_Mariner_10_true_color.png?utm_source=en.wikipedia.org&utm_campaign=parser&utm_content=thumbnail_unscaled",
        "Wikipedia image of Venus",
    ),
}

# ---------------------------------------------------------------------------

def download(url: str, dest: Path, description: str) -> bool:
    """
    Download *url* to *dest*.  Returns True on success, False otherwise.
    """
    try:
        ctx = ssl._create_unverified_context()
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, context=ctx, timeout=15) as resp, open(dest, "wb") as f:
            f.write(resp.read())
        print(f"[OK] {description} → {dest.name}")
        return True
    except Exception as e:  # pragma: no cover
        print(f"[FAIL] {description} → {dest.name} ({e})")
        return False


def process(name: str):
    url, desc = URLS[name]
    tmp = ASSETS_DIR / f"{name.lower()}_tmp"
    out = ASSETS_DIR / f"{name.lower()}.png"

    if download(url, tmp, desc):
        try:
            with Image.open(tmp) as im:
                im = im.convert("RGBA")
                im.thumbnail((128, 128), Image.LANCZOS)
                im.save(out, "PNG")
            print(f"[RESIZE] {out.name}")
        except Exception as e:  # pragma: no cover
            print(f"[ERROR] resizing {out.name} ({e})")
            # keep the raw file as fallback
    else:
        # Fallback: keep the placeholder that already exists
        print(f"[SKIP] Using existing placeholder for {name}")

    # Clean‑up
    if tmp.exists():
        tmp.unlink()


def main():
    for body in sorted(URLS):
        process(body)

    print("\nAll done.  The assets folder now contains real images for the bodies it could download.")


if __name__ == "__main__":
    main()
