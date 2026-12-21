"""
Server-Heavy / Thin-Client Architecture for Solar System Simulation
All heavy computation runs on the Python backend server.
"""

import numpy as np
from PIL import Image
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import os
import json
import time
import shutil
from flask import Flask, jsonify, send_from_directory
from threading import Thread, Lock

app = Flask(__name__, static_folder='assets', static_url_path='/assets')

# Configuration
TEXTURE_CACHE_DIR = os.path.join(os.path.dirname(__file__), 'texture_cache')
os.makedirs(TEXTURE_CACHE_DIR, exist_ok=True)

# Orbital parameters
PLANETS = {
    'mercury': {'radius': 2440, 'distance': 57.9e6, 'velocity': 47.4, 'color': '#A5A5A5', 'normal': '#C0C0C0', 'roughness': 0.8},
    'venus': {'radius': 6052, 'distance': 108.2e6, 'velocity': 35.0, 'color': '#E3BB76', 'normal': '#D4AF37', 'roughness': 0.6},
    'earth': {'radius': 6371, 'distance': 149.6e6, 'velocity': 29.8, 'color': '#6B93D6', 'normal': '#87CEEB', 'roughness': 0.5},
    'mars': {'radius': 3390, 'distance': 227.9e6, 'velocity': 24.1, 'color': '#C1440E', 'normal': '#CD5C5C', 'roughness': 0.7},
    'jupiter': {'radius': 69911, 'distance': 778.6e6, 'velocity': 13.1, 'color': '#D8CA9D', 'normal': '#E6D5B8', 'roughness': 0.4},
    'saturn': {'radius': 58232, 'distance': 1433.5e6, 'velocity': 9.7, 'color': '#F4D03F', 'normal': '#D4AC0D', 'roughness': 0.5, 'has_rings': True, 'ring_inner': 70000, 'ring_outer': 140000},
    'uranus': {'radius': 25362, 'distance': 2872.5e6, 'velocity': 6.8, 'color': '#7FFFD4', 'normal': '#87CEFA', 'roughness': 0.5},
    'neptune': {'radius': 24622, 'distance': 4495.1e6, 'velocity': 5.4, 'color': '#4169E1', 'normal': '#4682B4', 'roughness': 0.5}
}

MOONS = {
    'mercury': [],
    'venus': [],
    'earth': {'moon': {'radius': 1737, 'distance': 384400, 'velocity': 1.02, 'color': '#DDDDDD', 'normal': '#E8E8E8', 'roughness': 0.9}},
    'mars': {'phobos': {'radius': 11, 'distance': 9376, 'velocity': 2.14, 'color': '#8B4513', 'normal': '#A0522D', 'roughness': 0.8},
              'deimos': {'radius': 6, 'distance': 23463, 'velocity': 1.77, 'color': '#654321', 'normal': '#8B4513', 'roughness': 0.8}},
    'jupiter': {'io': {'radius': 1821, 'distance': 421700, 'velocity': 10.5, 'color': '#FFD700', 'normal': '#FFA500', 'roughness': 0.6},
                'europa': {'radius': 1560, 'distance': 671034, 'velocity': 8.3, 'color': '#F0E68C', 'normal': '#FFFFE0', 'roughness': 0.7},
                'ganymede': {'radius': 2634, 'distance': 1070412, 'velocity': 7.1, 'color': '#C0C0C0', 'normal': '#D3D3D3', 'roughness': 0.6},
                'callisto': {'radius': 2410, 'distance': 1882709, 'velocity': 6.2, 'color': '#696969', 'normal': '#808080', 'roughness': 0.7}},
    'saturn': {'titan': {'radius': 2575, 'distance': 1221870, 'velocity': 5.6, 'color': '#D2691E', 'normal': '#CD853F', 'roughness': 0.6}},
    'uranus': {'miranda': {'radius': 235, 'distance': 129120, 'velocity': 10.5, 'color': '#F0F8FF', 'normal': '#FFFFFF', 'roughness': 0.7},
               'ariel': {'radius': 578, 'distance': 191032, 'velocity': 9.1, 'color': '#E0FFFF', 'normal': '#F0FFFF', 'roughness': 0.6},
               'umbriel': {'radius': 584, 'distance': 266300, 'velocity': 8.5, 'color': '#778899', 'normal': '#99AABB', 'roughness': 0.7},
               'titania': {'radius': 788, 'distance': 436000, 'velocity': 7.6, 'color': '#B0E0E6', 'normal': '#CAF0F5', 'roughness': 0.6},
               'obelia': {'radius': 584, 'distance': 583520, 'velocity': 6.8, 'color': '#87CEEB', 'normal': '#B0E0E6', 'roughness': 0.7}},
    'neptune': {'trisaga': {'radius': 320, 'distance': 354990, 'velocity': 8.7, 'color': '#E0FFFF', 'normal': '#F0FFFF', 'roughness': 0.7},
                'proteus': {'radius': 420, 'distance': 500090, 'velocity': 7.5, 'color': '#708090', 'normal': '#808080', 'roughness': 0.7},
                'nereid': {'radius': 170, 'distance': 5010000, 'velocity': 4.5, 'color': '#C0C0C0', 'normal': '#D3D3D3', 'roughness': 0.7}}
}

# Simulation state
sim_state = {
    'sim_time': 0.0,
    'paused': False,
    'speed': 1.0,
    'dt': 1.0/60.0,
    'last_update': 0.0,
    'planets': {},
    'moons': {},
    'textures': {}
}
state_lock = Lock()

# Texture generation functions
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
    if body_name == 'sun':
        return generate_sun_texture(server)
    
    params = PLANETS.get(body_name, {})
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
    params = MOONS.get('earth', {}).get(moon_name, {})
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
    elif filename in PLANETS:
        image = generate_planet_texture(filename)
    elif filename in MOONS.get('earth', {}):
        image = generate_moon_texture(filename)
    elif filename == 'saturn_ring':
        image = generate_ring_texture()
    else:
        return None
    
    return cache_texture(filename, image)


# Orbital simulation
class OrbitalSimulation:
    def __init__(self):
        self.planet_angles = {name: 0.0 for name in PLANETS}
        self.moon_angles = {}
        self._init_moon_angles()
    
    def _init_moon_angles(self):
        for planet, moons in MOONS.items():
            if moons:
                self.moon_angles[planet] = {moon: 0.0 for moon in moons}
    
    def update(self, dt, speed=1.0):
        """Update orbital positions"""
        for name, params in PLANETS.items():
            angle = self.planet_angles[name]
            angular_velocity = params['velocity'] * speed * dt
            self.planet_angles[name] = (angle + angular_velocity) % (2 * np.pi)
        
        for planet, moons in MOONS.items():
            if planet not in self.planet_angles:
                continue
            if moons:
                planet_angle = self.planet_angles[planet]
                for moon_name, moon_params in moons.items():
                    moon_angle = self.moon_angles.get(planet, {}).get(moon_name, 0.0)
                    angular_velocity = moon_params['velocity'] * speed * dt
                    self.moon_angles[planet][moon_name] = (moon_angle + angular_velocity) % (2 * np.pi)
    
    def get_planet_position(self, name):
        """Get planet position in 3D space"""
        if name not in PLANETS:
            return [0, 0, 0]
        
        angle = self.planet_angles[name]
        params = PLANETS[name]
        distance = params['distance']
        
        # Simple 2D orbit in x-z plane, with y = 0
        x = distance * np.cos(angle)
        z = distance * np.sin(angle)
        y = 0.0
        
        return [float(x), float(y), float(z)]
    
    def get_moon_position(self, planet, moon):
        """Get moon position in 3D space"""
        if planet not in PLANETS or moon not in MOONS.get(planet, {}):
            return [0, 0, 0]
        
        planet_pos = self.get_planet_position(planet)
        
        moon_params = MOONS[planet][moon]
        moon_angle = self.moon_angles.get(planet, {}).get(moon, 0.0)
        distance = moon_params['distance']
        
        # Moon position relative to planet in x-z plane
        moon_x = distance * np.cos(moon_angle)
        moon_z = distance * np.sin(moon_angle)
        moon_y = 0.0
        
        # Absolute position
        abs_x = planet_pos[0] + moon_x
        abs_y = planet_pos[1] + moon_y
        abs_z = planet_pos[2] + moon_z
        
        return [float(abs_x), float(abs_y), float(abs_z)]


# Initialize simulation
sim = OrbitalSimulation()


@app.route('/solar-system')
def serve_index():
    """Serve the frontend HTML"""
    from flask import send_file
    filepath = os.path.join(os.path.dirname(__file__), 'frontend', 'index.html')
    return send_file(filepath, mimetype='text/html')

@app.route('/state')
@app.route('/solar-system/state')
def get_state():
    """Get current simulation state"""
    with state_lock:
        state = {
            'sim_time': sim_state['sim_time'],
            'paused': sim_state['paused'],
            'speed': sim_state['speed'],
            'planets': {},
            'moons': {}
        }
        
        for name in PLANETS:
            pos = sim.get_planet_position(name)
            state['planets'][name] = {
                'position': pos,
                'angle': sim.planet_angles[name],
                'texture': f'planet_{name}.png'
            }
        
        for planet, moons in MOONS.items():
            if planet not in state['planets']:
                continue
            state['moons'][planet] = {}
            # Handle both list and dict moon values
            if isinstance(moons, dict):
                for moon_name, moon_params in moons.items():
                    pos = sim.get_moon_position(planet, moon_name)
                    state['moons'][planet][moon_name] = {
                        'position': pos,
                        'angle': sim.moon_angles.get(planet, {}).get(moon_name, 0.0),
                        'texture': f'moon_{planet}_{moon_name}.png'
                    }
            # If moons is a list, skip (no moons to render)
        
        return jsonify(state)


@app.route('/assets/<path:filename>')
def serve_asset(filename):
    """Serve static assets"""
    return send_from_directory(app.static_folder, filename)


def simulation_loop():
    """Background simulation loop"""
    last_update = time.time()
    
    while True:
        current_time = time.time()
        dt = current_time - last_update
        
        if dt > 0:
            with state_lock:
                sim_state['sim_time'] += dt * sim_state['speed']
                sim.update(sim_state['dt'], sim_state['speed'])
            last_update = current_time
        
        time.sleep(1/60.0)


# Start simulation loop
thread = Thread(target=simulation_loop, daemon=True)
thread.start()


if __name__ == '__main__':
    print("Starting Solar System Simulation Server...")
    app.run(host='0.0.0.0', port=5000, debug=False)
