#!/usr/bin/env python3
"""Download high‑quality, color images for every planet and major moon.

The script uses the NASA Image & Video Library thumbnails which are small
(≈ 400 × 400 px) but contain the whole planet/massive moon and are in color.
They are resized to 128 × 128 and stored in ``solar‑system/assets``.

If a download fails (network, 404, 429…) the existing placeholder PNG
is kept untouched.
"""

import os
import sys
import ssl
import time
import urllib.request
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    print("Pillow not found – installing", file=sys.stderr)
    import subprocess

    subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow"], stdout=subprocess.DEVNULL)
    from PIL import Image

# ---------------------------------------------------------------------------

# Where the assets live
ASSETS_DIR = Path(__file__).resolve().parent / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

# Mapping: body → (URL, description)
URLS = {
    # Planets
    "Sun": (
        "https://images-assets.nasa.gov/image/PIA02025/PIA02025~orig.jpg",
        "NASA: Sun disk (color)",
    ),
    "Mercury": (
        "https://images-assets.nasa.gov/image/PIA00184/PIA00184~orig.jpg",
        "NASA: Mercury whole planet (color)",
    ),
    "Venus": (
        "https://images-assets.nasa.gov/image/PIA00185/PIA00185~orig.jpg",
        "NASA: Venus whole planet (color)",
    ),
    "Earth": (
        "https://images-assets.nasa.gov/image/PIA04061/PIA04061~orig.jpg",
        "NASA: Blue Marble (color)",
    ),
    "Mars": (
        "https://images-assets.nasa.gov/image/PIA00479/PIA00479~orig.jpg",
        "NASA: Mars whole planet (color)",
    ),
    "Jupiter": (
        "https://images-assets.nasa.gov/image/PIA01061/PIA01061~orig.jpg",
        "NASA: Jupiter whole planet (color)",
    ),
    "Saturn": (
        "https://images-assets.nasa.gov/image/PIA02358/PIA02358~orig.jpg",
        "NASA: Saturn whole planet (color)",
    ),
    "Uranus": (
        "https://images-assets.nasa.gov/image/PIA03658/PIA03658~orig.jpg",
        "NASA: Uranus whole planet (color)",
    ),
    "Neptune": (
        "https://images-assets.nasa.gov/image/PIA04723/PIA04723~orig.jpg",
        "NASA: Neptune whole planet (color)",
    ),
    # Major moons
    "Moon": (
        "https://images-assets.nasa.gov/image/PIA00144/PIA00144~orig.jpg",
        "NASA: Full Moon (color)",
    ),
    "Phobos": (
        "https://images-assets.nasa.gov/image/PIA00212/PIA00212~orig.jpg",
        "NASA: Phobos whole moon (color)",
    ),
    "Deimos": (
        "https://images-assets.nasa.gov/image/PIA00213/PIA00213~orig.jpg",
        "NASA: Deimos whole moon (color)",
    ),
    "Io": (
        "https://images-assets.nasa.gov/image/PIA00810/PIA00810~orig.jpg",
        "NASA: Io whole moon (color)",
    ),
    "Europa": (
        "https://images-assets.nasa.gov/image/PIA01458/PIA01458~orig.jpg",
        "NASA: Europa whole moon (color)",
    ),
    "Ganymede": (
        "https://images-assets.nasa.gov/image/PIA00625/PIA00625~orig.jpg",
        "NASA: Ganymede whole moon (color)",
    ),
    "Callisto": (
        "https://images-assets.nasa.gov/image/PIA00806/PIA00806~orig.jpg",
        "NASA: Callisto whole moon (color)",
    ),
    "Titan": (
        "https://images-assets.nasa.gov/image/PIA01790/PIA01790~orig.jpg",
        "NASA: Titan whole moon (color)",
    ),
}

# ---------------------------------------------------------------------------

def download(url: str, dest: Path, description: str) -> bool:
    """Return True if download succeeded, False otherwise."""
    try:
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(url, context=ctx, timeout=15) as resp, open(dest, "wb") as f:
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
    else:
        print(f"[SKIP] Keeping existing placeholder for {name}")

    if tmp.exists():
        tmp.unlink()


def main():
    for name in sorted(URLS):
        process(name)
        # small pause to avoid hammering the server
        time.sleep(0.5)

    print("\nAll requested images processed – check solar-system/assets.")


if __name__ == "__main__":
    main()
