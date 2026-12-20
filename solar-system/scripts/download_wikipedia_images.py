#!/usr/bin/env python3
"""
Download planet and moon images from Wikipedia, resize them to 128×128 pixels, and
store them in the simulation asset folder.

The script uses the Wikipedia REST API to fetch the original image for each
body.  If the API does not provide an original image URL, the script falls
back to the thumbnail URL.
"""

import json
import os
import sys
from pathlib import Path

try:
    import requests
except ImportError as exc:
    print("requests module not found. Installing...")
    os.system("pip install requests")
    import requests  # type: ignore

try:
    from PIL import Image
except ImportError as exc:
    print("Pillow module not found. Installing...")
    os.system("pip install pillow")
    from PIL import Image  # type: ignore

# Base directory of the simulation relative to this script
BASE_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE_DIR / "assets"

# Mapping from asset filename (without extension) to Wikipedia page title
BODIES = {
    "sun": "Sun",
    "mercury": "Mercury (planet)",
    "venus": "Venus",
    "earth": "Earth",
    "mars": "Mars",
    "jupiter": "Jupiter",
    "saturn": "Saturn",
    "uranus": "Uranus",
    "neptune": "Neptune",
    "moon": "Moon",
    "phobos": "Phobos",
    "deimos": "Deimos",
    "io": "Io (moon)",
    "europa": "Europa (moon)",
    "ganymede": "Ganymede (moon)",
    "callisto": "Callisto (moon)",
    "titan": "Titan (moon)",
}


SIZE = (128, 128)


def fetch_image_url(title: str) -> str | None:
    """Return the first image URL found in the Wikipedia infobox for the page title."""
    """Return the original image URL for the given Wikipedia page title.

    If the original image is not available, return the thumbnail URL.
    """
    page_url = f"https://en.wikipedia.org/wiki/{title}"
    resp = requests.get(page_url, headers={'User-Agent': 'Mozilla/5.0 (compatible; WikipediaImageFetcher/1.0)', 'Accept': 'text/html', 'Referer': 'https://en.wikipedia.org/'}, timeout=10)
    if resp.status_code != 200:
        print(f"Failed to fetch page for {title}: HTTP {resp.status_code}")
        return None
    html = resp.text
    # Find the first image src in the infobox (image URLs contain '/wikipedia/commons/')
    import re
    match = re.search(r'<img[^>]+src="([^"]+?)"', html)
    if not match:
        return None
    src = match.group(1)
    if src.startswith("//"):  # protocol-relative
        src = "https:" + src
    elif src.startswith("/"):
        src = "https://en.wikipedia.org" + src
    # Remove query parameters to avoid 403
    src = src.split("?")[0]
    return src


def download_and_resize(url: str, output_path: Path) -> None:
    """Download the image from URL, resize to SIZE, and save as PNG."""
    resp = requests.get(url, stream=True, timeout=15)
    resp.raise_for_status()
    with open(output_path.with_suffix(".tmp"), "wb") as tmp:
        for chunk in resp.iter_content(chunk_size=8192):
            tmp.write(chunk)
    # Open and resize
    with Image.open(output_path.with_suffix(".tmp")) as img:
        img.thumbnail(SIZE, Image.Resampling.LANCZOS)
        img.save(output_path, format="PNG")
    os.remove(output_path.with_suffix(".tmp"))


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for name, title in BODIES.items():
        img_url = fetch_image_url(title)
        if not img_url:
            print(f"Could not find image for {title}")
            continue
        output_file = ASSETS_DIR / f"{name}.png"
        print(f"Downloading {title} -> {img_url}")
        try:
            download_and_resize(img_url, output_file)
            print(f"Saved {output_file}")
        except Exception as e:
            print(f"Error processing {title}: {e}")

if __name__ == "__main__":
    main()
