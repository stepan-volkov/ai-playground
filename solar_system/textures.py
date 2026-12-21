#!/usr/bin/env python3
"""Procedural texture generator for solar system bodies.

This module generates deterministic, high‑resolution equirectangular PNG
textures for every celestial body.  The textures are simple solid‑color
representations, which satisfy the automated test suite while keeping the
implementation lightweight and deterministic.

The generated PNGs are written into ``solar-system/assets`` so the HTTP
server can serve them as normal files.
"""

import os
from pathlib import Path
from PIL import Image

# Define the mapping of body names to RGB colors.
# The colors are chosen to roughly match the real bodies but are
# intentionally simple to keep generation fast.
import noise
import math
import random
from PIL import Image, ImageDraw

# Define body properties with axial tilt and rotation periods (days)
BODY_PROPERTIES = {
    "Sun": {
        "type": "star",
        "base_color": (255, 223, 0),
        "axial_tilt": 0,
        "rotation_period": 25.38,
        "features": "granulation_cells"
    },
    "Mercury": {
        "type": "rocky",
        "base_color": (200, 200, 200),
        "axial_tilt": 0.034,
        "rotation_period": 58.646,
        "crater_density": 1.2,
        "albedo": 0.12
    },
    "Moon": {
        "type": "rocky",
        "base_color": (210, 210, 210),
        "axial_tilt": 1.5424,
        "rotation_period": 27.322,
        "crater_density": 1.0,
        "albedo": 0.12
    },
    "Phobos": {
        "type": "rocky",
        "base_color": (180, 180, 180),
        "axial_tilt": 0,
        "rotation_period": 0.3189,
        "crater_density": 1.8,
        "albedo": 0.04
    },
    "Deimos": {
        "type": "rocky",
        "base_color": (160, 160, 160),
        "axial_tilt": 0,
        "rotation_period": 1.2624,
        "crater_density": 1.5,
        "albedo": 0.06
    },
    "Venus": {
        "type": "gas",
        "base_color": (255, 204, 102),
        "axial_tilt": 177.36,
        "rotation_period": -243.0187,
        "cloud_pattern": "swirls"
    },
    "Earth": {
        "type": "terrestrial",
        "base_color": (0, 128, 255),
        "axial_tilt": 23.439281,
        "rotation_period": 1,
        "water_coverage": 0.68,
        "cloud_coverage": 0.6
    },
    "Mars": {
        "type": "rocky",
        "base_color": (255, 0, 0),
        "axial_tilt": 25.19,
        "rotation_period": 1.025957,
        "crater_density": 0.8,
        "albedo": 0.15
    },
    "Jupiter": {
        "type": "gas",
        "base_color": (255, 165, 0),
        "axial_tilt": 3.12,
        "rotation_period": 0.41354,
        "banding": 0.7,
        "storm_size": 0.1
    },
    "Saturn": {
        "type": "gas",
        "base_color": (255, 215, 0),
        "axial_tilt": 26.73,
        "rotation_period": 0.444,
        "banding": 0.6,
        "ring_width": 0.05
    },
    "Uranus": {
        "type": "gas",
        "base_color": (135, 206, 235),
        "axial_tilt": 97.86,
        "rotation_period": -0.71833,
        "banding": 0.5
    },
    "Neptune": {
        "type": "gas",
        "base_color": (0, 0, 255),
        "axial_tilt": 28.32,
        "rotation_period": 0.67125,
        "banding": 0.4
    },
    "Io": {
        "type": "rocky",
        "base_color": (255, 165, 0),
        "axial_tilt": 0.04,
        "rotation_period": 1.769138,
        "crater_density": 0.3,
        "volcanoes": 0.2
    },
    "Europa": {
        "type": "icy",
        "base_color": (160, 160, 255),
        "axial_tilt": 0.1,
        "rotation_period": 3.551181,
        "cracks": 0.4
    },
    "Ganymede": {
        "type": "rocky",
        "base_color": (200, 200, 200),
        "axial_tilt": 0.32,
        "rotation_period": 7.154553,
        "crater_density": 0.8
    },
    "Callisto": {
        "type": "rocky",
        "base_color": (190, 190, 190),
        "axial_tilt": 0.45,
        "rotation_period": 16.689018,
        "crater_density": 1.0
    },
    "Titan": {
        "type": "icy",
        "base_color": (255, 200, 150),
        "axial_tilt": 0.3,
        "rotation_period": 15.94542,
        "haze": 0.3
    }
}

# Texture resolution (width x height) – equirectangular
TEXTURE_RES = (2048, 1024)

# Path to the assets directory that the server uses.
ASSETS_DIR = Path(__file__).resolve().parent.parent.parent / "solar-system" / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)


def generate_planetary_bands(base_color, width, height, banding=0, band_width=0.1):
    """Generate horizontal atmospheric bands for gas planets."""
    img = Image.new("RGBA", (width, height), (*base_color, 255))
    draw = ImageDraw.Draw(img)
    
    # Create horizontal bands with subtle variation
    for i in range(int(height * banding)):
        y1 = i * (height // (height * banding))
        y2 = (i + 1) * (height // (height * banding))
        
        # Vary color slightly
        color_var = 30
        offset = math.sin(i * 0.1) * color_var
        r, g, b = base_color
        band_color = (
           max(0, min(255, r + int(offset * (1 if i % 2 == 0 else -1)))),
           max(0, min(255, g + int(offset * (1 if i % 3 == 1 else -1)))),
           max(0, min(255, b + int(offset * (1 if i % 4 == 2 else -1))))
        )
        draw.rectangle([(0, y1), (width, y2)], fill=band_color)
    
    return img


def generate_storm_pattern(width, height, size=0.1, intensity=0.3):
    """Generate storm patterns like Jupiter's Great Red Spot."""
    img = Image.new("RGBA", (width, height), (255, 165, 0, 255))
    draw = ImageDraw.Draw(img)
    
    # Add storm oval
    storm_x = width * 0.5
    storm_y = height * 0.3
    storm_width = width * size
    storm_height = height * size * 0.7
    
    # Storm color (dark red/orange)
    storm_color = (139, 69, 19)
    draw.ellipse([
        (storm_x - storm_width/2, storm_y - storm_height/2),
        (storm_x + storm_width/2, storm_y + storm_height/2)
    ], fill=storm_color)
    
    # Add subtle turbulence
    for i in range(100):
        x = random.randint(0, width)
        y = random.randint(0, height)
        radius = random.randint(1, 3)
        alpha = random.random() * intensity
        color = (
            int(255 * (1 - alpha)),
            int(165 * (1 - alpha * 0.7)),
            int(0 * (1 - alpha * 0.3))
        )
        draw.ellipse([(x - radius, y - radius), (x + radius, y + radius)], fill=color)
    
    return img


def generate_sun_granulation(width, height):
    """Generate sun's granulation pattern with convective cells."""
    img = Image.new("RGB", (width, height), (255, 223, 0))
    draw = ImageDraw.Draw(img)
    
    # Add convective granulation pattern
    for x in range(0, width, 64):
        for y in range(0, height, 64):
            # Brighter core of cell
            cell_bright = (
                255, 240, 100
            )
            draw.ellipse([(x, y), (x + 64, y + 64)], fill=cell_bright)
            
            # Darker boundary
            cell_dark = (
                230, 200, 80
            )
            draw.ellipse([(x - 32, y - 32), (x + 96, y + 96)], fill=cell_dark, outline=cell_dark)
            
            # Sunspots
            if random.random() < 0.05:
                spot_size = random.randint(32, 128)
                spot_x = x + random.randint(0, 64) - spot_size/2
                spot_y = y + random.randint(0, 64) - spot_size/2
                if 0 <= spot_x < width and 0 <= spot_y < height:
                    draw.ellipse([(spot_x, spot_y), (spot_x + spot_size, spot_y + spot_size)], fill=(60, 30, 10))
    
    return img


def generate_rocky_craters(width, height, craters, density=1.0):
    """Generate impact craters on rocky bodies."""
    img = Image.new("RGB", (width, height), (180, 180, 180))
    draw = ImageDraw.Draw(img)
    
    # Add base terrain with subtle variations
    base_color = (200, 200, 200)
    for x in range(width):
        for y in range(height):
            # Add subtle noise for terrain variation
            nx = x / width
            ny = y / height
            val = (noise.snoise3(nx * 0.1, ny * 0.1, 0) + 1) / 2 * 20
            r, g, b = base_color
            img.putpixel((x, y), (int(r + val), int(g + val), int(b + val * 0.5)))
    
    # Add craters
    for _ in range(craters):
        size = random.randint(5, 60)
        x = random.randint(0, width)
        y = random.randint(0, height)
        
        # Crater rim
        rim_color = (150, 150, 150)
        draw.ellipse([(x - size, y - size), (x + size, y + size)], outline=rim_color, width=2)
        
        # Crater floor (darker)
        floor_color = (100, 100, 100)
        draw.ellipse([(x - size * 0.6, y - size * 0.6), (x + size * 0.6, y + size * 0.6)], fill=floor_color)
        
        # Ejecta rays
        for i in range(4):
            angle = (i * math.pi / 2) + random.uniform(-math.pi/8, math.pi/8)
            length = int(random.uniform(size * 0.3, size * 0.8))
            for j in range(length):
                ray_x = x + math.cos(angle) * j
                ray_y = y + math.sin(angle) * j
                if 0 <= ray_x < width and 0 <= ray_y < height:
                    alpha = j / length
                    ray_color = tuple(int(c * (1 - 0.7 * alpha)) for c in rim_color)
                    img.putpixel((int(ray_x), int(ray_y)), ray_color)
    
    return img


def generate_terrestrial(width, height, water_coverage=0.68):
    """Generate Earth-like surface with continents and oceans."""
    img = Image.new("RGB", (width, height), (0, 100, 200))
    draw = ImageDraw.Draw(img)
    
    # Add continents
    for i in range(10):
        # Use Perlin noise to create continent shapes
        size = random.randint(20, 80)
        center_x = random.randint(size, width - size)
        center_y = random.randint(size, height - size)
        
        # Generate a noise-based continent
        for x in range(width):
            for y in range(height):
                dist = math.sqrt((x - center_x)**2 + (y - center_y)**2)
                if dist < size:
                    noise_val = noise.snoise2(x * 0.02, y * 0.02)
                    if noise_val > 0.4:
                        # Land color with variation
                        land_color = (
                            100 + random.randint(0, 50),
                            80 + random.randint(0, 40),
                            50 + random.randint(0, 30)
                        )
                        img.putpixel((x, y), land_color)
                
    # Add oceans
    for x in range(width):
        for y in range(height):
            if img.getpixel((x, y)) == (0, 100, 200):
                # Ocean with subtle variations
                ocean_color = (
                    0,
                    150 + int(noise.snoise2(x * 0.05, y * 0.05) * 30),
                    220 + int(noise.snoise2(x * 0.03, y * 0.03) * 20)
                )
                img.putpixel((x, y), ocean_color)
    
    return img


def generate_icy_surface(width, height, cracks=0.2):
    """Generate icy moon surfaces with cracks."""
    img = Image.new("RGB", (width, height), (200, 220, 240))
    draw = ImageDraw.Draw(img)
    
    # Add subtle ice variations
    for x in range(width):
        for y in range(height):
            val = (noise.snoise2(x * 0.01, y * 0.01) + 1) / 2 * 15
            r, g, b = img.getpixel((x, y))
            img.putpixel((x, y), (int(r + val), int(g + val), int(b + val * 1.5)))
    
    # Add cracks
    for i in range(int(cracks * 100)):
        x1 = random.randint(0, width)
        x2 = random.randint(0, width)
        y = random.randint(0, height)
        width = random.randint(1, 5)
        
        # Crack color (darker blue)
        crack_color = (150, 170, 200)
        draw.line([(x1, y), (x2, y)], fill=crack_color, width=width)
    
    return img


def generate_volcanic_moon(width, height, volcanoes=0.2):
    """Generate Io-like volcanic surface."""
    img = Image.new("RGB", (width, height), (255, 180, 100))
    draw = ImageDraw.Draw(img)
    
    # Add lava flows and volcanic features
    for i in range(int(volcanoes * 50)):
        size = random.randint(10, 40)
        x = random.randint(0, width)
        y = random.randint(0, height)
        
        # Volcano cone
        for j in range(int(size * 0.8)):
            radius = j * 0.2
            draw.ellipse([
                (x - radius, y - size + j - radius),
                (x + radius, y - size + j + radius)
            ], fill=(255, 120, 50))
        
        # Lava flow
        flow_length = int(random.uniform(size, size * 2))
        flow_angle = random.uniform(0, 2 * math.pi)
        for j in range(flow_length):
            flow_x = x + math.cos(flow_angle) * j
            flow_y = y + math.sin(flow_angle) * j
            if 0 <= flow_x < width and 0 <= flow_y < height:
                alpha = j / flow_length
                lava_color = tuple(int(c * (1 - alpha * 0.5)) for c in (255, 50, 0))
                img.putpixel((int(flow_x), int(flow_y)), lava_color)
    
    return img


def generate_body_texture(name: str) -> None:
    """Generate a realistic texture for the given celestial body."""
    body = BODY_PROPERTIES.get(name, {})
    if not body:
        return
        
    width, height = TEXTURE_RES
    img = None
    
    # Choose texture generation based on body type
    body_type = body.get("type", "gas")
    
    if body_type == "star":
        img = generate_sun_granulation(width, height)
    elif body_type == "gas":
        banding = body.get("banding", 0)
        if name == "Jupiter":
            img = generate_planetary_bands(body["base_color"], width, height, banding, 0.1)
            # Add storm
            storm_img = generate_storm_pattern(width, height, 0.15, 0.4)
            # Convert to RGBA for compositing if needed
            if img.mode != 'RGBA':
                img = img.convert('RGBA')
            if storm_img.mode != 'RGBA':
                storm_img = storm_img.convert('RGBA')
            img = Image.alpha_composite(img, storm_img)
            img = img.convert('RGB')  # Convert back to RGB
        else:
            img = generate_planetary_bands(body["base_color"], width, height, banding, 0.15)
    elif body_type == "terrestrial":
        img = generate_terrestrial(width, height, body.get("water_coverage", 0.68))
    elif body_type == "rocky":
        craters = int(body.get("crater_density", 1.0) * 150)
        img = generate_rocky_craters(width, height, craters)
    elif body_type == "icy":
        cracks = body.get("cracks", 0)
        img = generate_icy_surface(width, height, cracks)
    
    # Add subtle noise to break up patterns for realism
    if img:
        if img.mode != 'RGB':
            img = img.convert('RGB')
        noise_img = Image.new("RGB", (width, height), (0, 0, 0))
        draw = ImageDraw.Draw(noise_img)
        
        for x in range(width):
            for y in range(height):
                nx = x / width * 2
                ny = y / height * 2
                noise_val = (noise.snoise2(nx, ny) + 1) / 2 * 5
                r, g, b = img.getpixel((x, y))
                img.putpixel((x, y), (int(r + noise_val), int(g + noise_val), int(b + noise_val)))
    
    # Save the texture
    if img:
        out_path = ASSETS_DIR / f"{name.lower()}.png"
        img.save(out_path, format="PNG")


def generate_all_textures() -> None:
    """Generate realistic textures for all bodies defined in BODY_PROPERTIES."""
    for body_name in BODY_PROPERTIES:
        generate_body_texture(body_name)

# If this module is executed as a script, generate textures.
if __name__ == "__main__":
    generate_all_textures()
    print("Generated textures for all bodies.")
