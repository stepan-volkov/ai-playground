"""
Texture generation functions for solar system simulation.
All heavy computation runs on the Python backend server.
"""

import numpy as np
from PIL import Image
import hashlib
import os
import shutil
from flask import Flask

app = Flask(__name__, static_folder='assets', static_url_path='/assets')

# Configuration
TEXTURE_CACHE_DIR = os.path.join(os.path.dirname(__file__), 'texture_cache')
os.makedirs(TEXTURE_CACHE_DIR, exist_ok=True)


def generate_sun_texture(server=True):
    """Generate photorealistic Sun texture with granulation and sunspots"""
    width, height = 2048, 1024
    
    # Create base brightness - the Sun is extremely bright but not flat white
    base = np.full((height, width), 0.78)
    
    # Add granulation: bright cells with darker pits (sunspots)
    granulation = np.random.rand(height, width) * 0.30
    base += granulation
    # Darker sunspots as elliptical blobs
    yy, xx = np.meshgrid(np.arange(height), np.arange(width), indexing='ij')
    for _ in range(10):
        cr, cc = np.random.randint(0, height), np.random.randint(0, width)
        ry, rx = np.random.uniform(10, 30), np.random.uniform(20, 60)
        spots = ((yy - cr) / ry) ** 2 + ((xx - cc) / rx) ** 2 < 1.0
        base[spots] -= np.random.uniform(0.10, 0.22)
    
    # Add some horizontal banding (solar rotation effect) - more prominent
    lat = np.linspace(0, np.pi, height)
    lat_factor = np.sin(lat[:, np.newaxis]) * 0.1
    base += lat_factor
    
    # Convert to RGB
    base_rgb = np.stack([base, base, base], axis=-1)
    image = Image.fromarray(np.clip(base_rgb * 255, 0, 255).astype(np.uint8))
    
    # Cache if server=True
    if server:
        cache_texture('sun', image)
    
    return image


def generate_planet_texture(body_name, server=True):
    """Generate PBR textures for a planet"""
    width, height = 2048, 1024
    base = np.full((height, width), 0.5)
    
    # Add noise and features based on planet type
    noise = np.random.rand(height, width) * 0.1
    if body_name in ['mercury', 'moon']:
        # Craters
        base += noise
    elif body_name in ['venus']:
        # Cloud bands
        y_coords = np.arange(height)[:, np.newaxis]
        lat = np.arcsin(y_coords / height * 2 - 1)
        bands = np.sin(lat * 0.3) * 0.2
        base = 0.6 + bands + noise
    elif body_name in ['earth']:
        # Simple noise for continents
        base += noise
    elif body_name in ['jupiter', 'saturn', 'uranus', 'neptune']:
        # Zonal bands
        y_coords = np.arange(height)[:, np.newaxis]
        lat = np.arcsin(y_coords / height * 2 - 1)
        bands = np.sin(lat * 0.2) * 0.3
        base = 0.5 + bands + noise
    elif body_name in ['mars']:
        # Simple noise for volcanic features
        base += noise
    
    # Convert to RGB
    base_rgb = np.stack([base, base, base], axis=-1)
    image = Image.fromarray(np.clip(base_rgb * 255, 0, 255).astype(np.uint8))
    
    # Cache if server=True
    if server:
        cache_texture(f'planet_{body_name}', image)
    
    return image


def generate_moon_texture(moon_name, server=True):
    """Generate PBR textures for a moon"""
    width, height = 1024, 512
    base = np.full((height, width), 0.5)
    
    # Simple noise for crater details
    base += np.random.rand(height, width) * 0.1
    
    # Convert to RGB
    base_rgb = np.stack([base, base, base], axis=-1)
    image = Image.fromarray(np.clip(base_rgb * 255, 0, 255).astype(np.uint8))
    
    # Cache if server=True
    if server:
        cache_texture(f'moon_{moon_name}', image)
    
    return image


def generate_ring_texture(server=True):
    """Generate Saturn's ring texture (planar UV, radially banded)"""
    size = 2048
    center = size / 2.0
    coords = np.arange(size, dtype=np.float64)
    yy, xx = np.meshgrid(coords, coords, indexing='ij')
    r = np.sqrt((xx - center) ** 2 + (yy - center) ** 2) / center

    # Ring occupies ~0.5-1.0 of the half-size; Cassini division in between
    color = np.array([0.78, 0.72, 0.60], dtype=np.float64)
    image = np.zeros((size, size, 3), dtype=np.float64)

    def _paint(mask, brightness):
        image[mask] = [color[0] * 255 * brightness,
                       color[1] * 255 * brightness,
                       color[2] * 255 * brightness]

    _paint((r >= 0.50) & (r < 0.60), 0.85)
    _paint((r >= 0.60) & (r < 0.68), 1.0)
    _paint((r >= 0.68) & (r < 0.76), 0.5)   # Cassini division
    _paint((r >= 0.76) & (r < 0.92), 0.9)
    _paint((r >= 0.92) & (r <= 1.00), 0.6)

    # The hole (center) is painted black; the ring mesh stays transparent
    # there because RingGeometry has no triangles for it.
    image = Image.fromarray(np.clip(image, 0, 255).astype(np.uint8), 'RGB')

    if server:
        cache_texture('saturn_ring', image)

    return image


def generate_all_textures():
    """Generate all textures and cache them"""
    print("Generating textures...")
    generate_sun_texture(server=True)
    generate_planet_texture('mercury', server=True)
    generate_planet_texture('venus', server=True)
    generate_planet_texture('earth', server=True)
    generate_planet_texture('mars', server=True)
    generate_planet_texture('jupiter', server=True)
    generate_planet_texture('saturn', server=True)
    generate_planet_texture('uranus', server=True)
    generate_planet_texture('neptune', server=True)
    generate_moon_texture('moon', server=True)
    generate_moon_texture('phobos', server=True)
    generate_moon_texture('deimos', server=True)
    generate_moon_texture('io', server=True)
    generate_moon_texture('europa', server=True)
    generate_moon_texture('ganymede', server=True)
    generate_moon_texture('callisto', server=True)
    generate_moon_texture('titan', server=True)
    generate_moon_texture('miranda', server=True)
    generate_moon_texture('ariel', server=True)
    generate_moon_texture('umbriel', server=True)
    generate_moon_texture('titania', server=True)
    generate_moon_texture('obelia', server=True)
    generate_moon_texture('trisaga', server=True)
    generate_moon_texture('proteus', server=True)
    generate_moon_texture('nereid', server=True)
    generate_ring_texture(server=True)
    print("All textures generated and cached.")


def get_texture_hash(filename):
    """Generate a hash for texture caching"""
    return hashlib.md5(filename.encode()).hexdigest()


def cache_texture(filename, image):
    """Cache texture to disk"""
    # Use human-readable names instead of hashing; accept names with or without a .png extension
    filename = filename if filename.endswith('.png') else f"{filename}.png"
    filepath = os.path.join(TEXTURE_CACHE_DIR, filename)
    assets_filepath = os.path.join(app.static_folder, filename)
    
    # Keep alpha for the ring texture; convert other modes to RGB
    if image.mode not in ('RGB', 'RGBA'):
        image = image.convert('RGB')
    
    # Save to cache directory
    image.save(filepath)
    
    # Also copy to assets folder for serving
    os.makedirs(app.static_folder, exist_ok=True)
    shutil.copy2(filepath, assets_filepath)
    
    return filepath


def get_cached_texture(filename):
    """Get texture from cache"""
    # Matches the human-readable naming used by cache_texture
    if not filename.endswith('.png'):
        filename = f"{filename}.png"
    filepath = os.path.join(TEXTURE_CACHE_DIR, filename)

    if os.path.exists(filepath):
        return Image.open(filepath)

    # Generate if not cached
    name = filename[:-4] if filename.endswith('.png') else filename
    if name == 'sun':
        image = generate_sun_texture()
    elif name.startswith('planet_'):
        image = generate_planet_texture(name[len('planet_'):])
    elif name.startswith('moon_'):
        image = generate_moon_texture(name[len('moon_'):])
    elif name == 'saturn_ring':
        image = generate_ring_texture()
    else:
        return None

    return cache_texture(filename, image)
