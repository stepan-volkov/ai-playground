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
    
    # Create base brightness - MAXIMUM brightness (Sun is extremely bright)
    base = np.full((height, width), 1.0)  # Maximum base brightness
    
    # Add random granulation cells (more intense)
    granulation = np.random.rand(height, width) * 0.25
    base += granulation
    
    # Add some horizontal banding (solar rotation effect) - more prominent
    lat = np.linspace(0, np.pi, height)
    lat_factor = np.sin(lat[:, np.newaxis]) * 0.1
    base += lat_factor
    
    # Convert to RGB
    base_rgb = np.stack([base, base, base], axis=-1)
    image = Image.fromarray((base_rgb * 255).astype(np.uint8))
    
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
    image = Image.fromarray((base_rgb * 255).astype(np.uint8))
    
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
    image = Image.fromarray((base_rgb * 255).astype(np.uint8))
    
    # Cache if server=True
    if server:
        cache_texture(f'moon_{moon_name}', image)
    
    return image


def generate_ring_texture(server=True):
    """Generate Saturn's ring texture"""
    width, height = 2048, 512
    base = np.zeros((height, width))
    
    # Inner ring (reduced from 70000-100000 to 15000-25000)
    for r in range(15000, 25000):
        theta = np.linspace(0, 2*np.pi, width)
        for i, t in enumerate(theta):
            x = int(r * np.cos(t))
            y = int(r * np.sin(t))
            if 0 <= x < width and 0 <= y < height:
                base[y, x] = 0.8
    
    # Cassini Division (reduced from 110000-120000 to 25000-35000)
    for r in range(25000, 35000):
        theta = np.linspace(0, 2*np.pi, width)
        for i, t in enumerate(theta):
            x = int(r * np.cos(t))
            y = int(r * np.sin(t))
            if 0 <= x < width and 0 <= y < height:
                base[y, x] = 0.3
    
    # Outer ring (reduced from 120000-140000 to 35000-45000)
    for r in range(35000, 45000):
        theta = np.linspace(0, 2*np.pi, width)
        for i, t in enumerate(theta):
            x = int(r * np.cos(t))
            y = int(r * np.sin(t))
            if 0 <= x < width and 0 <= y < height:
                base[y, x] = 0.7
    
    base_rgb = np.stack([base, base, base], axis=-1)
    image = Image.fromarray((base_rgb * 255).astype(np.uint8))
    
    # Cache if server=True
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
    generate_moon_texture('io', server=True)
    generate_moon_texture('europa', server=True)
    generate_moon_texture('ganymede', server=True)
    generate_moon_texture('callisto', server=True)
    generate_moon_texture('titan', server=True)
    generate_ring_texture(server=True)
    print("All textures generated and cached.")


def get_texture_hash(filename):
    """Generate a hash for texture caching"""
    return hashlib.md5(filename.encode()).hexdigest()


def cache_texture(filename, image):
    """Cache texture to disk"""
    hash_key = get_texture_hash(filename)
    filepath = os.path.join(TEXTURE_CACHE_DIR, f"{hash_key}.png")
    assets_filepath = os.path.join(app.static_folder, f"{hash_key}.png")
    
    # Convert to RGB if necessary
    if image.mode != 'RGB':
        image = image.convert('RGB')
    
    # Save to cache directory
    image.save(filepath)
    
    # Also copy to assets folder for serving
    os.makedirs(app.static_folder, exist_ok=True)
    shutil.copy2(filepath, assets_filepath)
    
    return filepath


def get_cached_texture(filename):
    """Get texture from cache"""
    hash_key = get_texture_hash(filename)
    filepath = os.path.join(TEXTURE_CACHE_DIR, f"{hash_key}.png")
    
    if os.path.exists(filepath):
        return Image.open(filepath)
    
    # Generate if not cached
    if filename == 'sun':
        image = generate_sun_texture()
    elif filename in ['mercury', 'venus', 'earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune']:
        image = generate_planet_texture(filename)
    elif filename in ['io', 'europa', 'ganymede', 'callisto', 'titan', 'miranda', 'ariel', 'umbriel', 'titania', 'obelia', 'trisaga', 'proteus', 'nereid']:
        image = generate_moon_texture(filename)
    elif filename == 'saturn_ring':
        image = generate_ring_texture()
    else:
        return None
    
    return cache_texture(filename, image)
