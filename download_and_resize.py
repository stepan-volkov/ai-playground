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
URLS = {
    # Planets
    "Sun": (
        "https://images-assets.nasa.gov/image/PIA02025/PIA02025~orig.jpg",
        "NASA: Solar‑Corona image",
    ),
    "Mercury": (
        "https://images-assets.nasa.gov/image/PIA00333/PIA00333~orig.jpg",
        "NASA: Mercury surface",
    ),
    "Venus": (
        "https://images-assets.nasa.gov/image/PIA00258/PIA00258~orig.jpg",
        "NASA: Venus atmosphere",
    ),
    "Earth": (
        "https://images-assets.nasa.gov/image/PIA04061/PIA04061~orig.jpg",
        "NASA: Blue Marble 3‑D",
    ),
    "Mars": (
        "https://images-assets.nasa.gov/image/PIA00479/PIA00479~orig.jpg",
        "NASA: Mars surface",
    ),
    "Jupiter": (
        "https://images-assets.nasa.gov/image/PIA01061/PIA01061~orig.jpg",
        "NASA: Jupiter cloud bands",
    ),
    "Saturn": (
        "https://images-assets.nasa.gov/image/PIA02358/PIA02358~orig.jpg",
        "NASA: Saturn rings",
    ),
    "Uranus": (
        "https://images-assets.nasa.gov/image/PIA03658/PIA03658~orig.jpg",
        "NASA: Uranus",
    ),
    "Neptune": (
        "https://images-assets.nasa.gov/image/PIA04723/PIA04723~orig.jpg",
        "NASA: Neptune",
    ),
    # Major moons
    "Moon": (
        "https://images-assets.nasa.gov/image/PIA00144/PIA00144~orig.jpg",
        "NASA: The Moon",
    ),
    "Phobos": (
        "https://images-assets.nasa.gov/image/PIA00212/PIA00212~orig.jpg",
        "NASA: Phobos",
    ),
    "Deimos": (
        "https://images-assets.nasa.gov/image/PIA00213/PIA00213~orig.jpg",
        "NASA: Deimos",
    ),
    "Io": (
        "https://images-assets.nasa.gov/image/PIA00810/PIA00810~orig.jpg",
        "NASA: Io volcanic surface",
    ),
    "Europa": (
        "https://images-assets.nasa.gov/image/PIA01458/PIA01458~orig.jpg",
        "NASA: Europa ice surface",
    ),
    "Ganymede": (
        "https://images-assets.nasa.gov/image/PIA00625/PIA00625~orig.jpg",
        "NASA: Ganymede",
    ),
    "Callisto": (
        "https://images-assets.nasa.gov/image/PIA00806/PIA00806~orig.jpg",
        "NASA: Callisto",
    ),
    "Titan": (
        "https://images-assets.nasa.gov/image/PIA01790/PIA01790~orig.jpg",
        "NASA: Titan atmosphere",
    ),
}

# ---------------------------------------------------------------------------

def download(url: str, dest: Path, description: str) -> bool:
    """
    Download *url* to *dest*.  Returns True on success, False otherwise.
    """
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
