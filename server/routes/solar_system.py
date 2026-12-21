"""
Solar system simulation routes.
All heavy computation runs on the Python backend server.
"""

from flask import Blueprint, jsonify, send_from_directory
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from simulations.solar_system.backend.textures import (
    generate_sun_texture,
    generate_planet_texture,
    generate_moon_texture,
    generate_ring_texture,
    generate_all_textures,
    get_cached_texture,
    cache_texture,
    TEXTURE_CACHE_DIR,
    app as textures_app
)
from simulations.solar_system.backend.simulation import (
    OrbitalSimulation,
    sim_state,
    state_lock,
    sim,
    simulation_loop
)

# Create blueprint for solar system routes
solar_system_bp = Blueprint('solar_system', __name__, url_prefix='/solar-system')


# Initialize simulation state
sim_state['planets'] = {}
sim_state['moons'] = {}


@solar_system_bp.route('/')
def serve_index():
    """Serve the frontend HTML for solar system simulation"""
    filepath = os.path.join(
        os.path.dirname(__file__),
        '..',
        '..',
        'simulations',
        'solar_system',
        'frontend',
        'index.html'
    )
    return send_from_directory(
        os.path.join(
            os.path.dirname(__file__),
            '..',
            '..',
            'simulations',
            'solar_system',
            'frontend'
        ),
        'index.html'
    )


@solar_system_bp.route('/state')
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
        
        for name in ['mercury', 'venus', 'earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune']:
            pos = sim.get_planet_position(name)
            state['planets'][name] = {
                'position': pos,
                'angle': sim.planet_angles[name],
                'texture': f'planet_{name}.png'
            }
        
        for planet in ['earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune', 'neptune']:
            if planet not in state['planets']:
                continue
            state['moons'][planet] = {}
            # Handle both list and dict moon values
            if isinstance(MOONS.get(planet), dict):
                for moon_name, moon_params in MOONS[planet].items():
                    pos = sim.get_moon_position(planet, moon_name)
                    state['moons'][planet][moon_name] = {
                        'position': pos,
                        'angle': sim.moon_angles.get(planet, {}).get(moon_name, 0.0),
                        'texture': f'moon_{planet}_{moon_name}.png'
                    }
            # If moons is a list, skip (no moons to render)
        
        return jsonify(state)


@solar_system_bp.route('/assets/<path:filename>')
def serve_solar_asset(filename):
    """Serve solar system specific assets"""
    # Map human-readable names to cached filenames
    texture_map = {
        'sun.png': 'sun.png',
        'planet_mercury.png': 'planet_mercury.png',
        'planet_venus.png': 'planet_venus.png',
        'planet_earth.png': 'planet_earth.png',
        'planet_mars.png': 'planet_mars.png',
        'planet_jupiter.png': 'planet_jupiter.png',
        'planet_saturn.png': 'planet_saturn.png',
        'planet_uranus.png': 'planet_uranus.png',
        'planet_neptune.png': 'planet_neptune.png',
        'moon_earth_moon.png': 'moon_moon.png',
        'moon_mars_phobos.png': 'moon_phobos.png',
        'moon_mars_deimos.png': 'moon_deimos.png',
        'moon_jupiter_io.png': 'moon_io.png',
        'moon_jupiter_europa.png': 'moon_europa.png',
        'moon_jupiter_ganymede.png': 'moon_ganymede.png',
        'moon_jupiter_callisto.png': 'moon_callisto.png',
        'moon_saturn_titan.png': 'moon_titan.png',
        'moon_uranus_miranda.png': 'moon_miranda.png',
        'moon_uranus_ariel.png': 'moon_ariel.png',
        'moon_uranus_umbriel.png': 'moon_umbriel.png',
        'moon_uranus_titania.png': 'moon_titania.png',
        'moon_uranus_obelia.png': 'moon_obelia.png',
        'moon_neptune_trisaga.png': 'moon_trisaga.png',
        'moon_neptune_proteus.png': 'moon_proteus.png',
        'moon_neptune_nereid.png': 'moon_nereid.png',
        'saturn_ring.png': 'saturn_ring.png'
    }
    
    cached_name = texture_map.get(filename, filename)
    hash_key = f"{cached_name}"
    filepath = os.path.join(TEXTURE_CACHE_DIR, f"{hash_key}.png")
    
    if os.path.exists(filepath):
        return send_from_directory(TEXTURE_CACHE_DIR, f"{hash_key}.png")
    
    # Try assets folder as fallback
    assets_filepath = os.path.join(app.static_folder, f"{hash_key}.png")
    if os.path.exists(assets_filepath):
        return send_from_directory(app.static_folder, f"{hash_key}.png")
    
    return jsonify({'error': f'Texture not found: {filename}'}), 404


def init_simulation():
    """Initialize and start the simulation"""
    global sim
    
    # Generate textures
    print("Generating textures...")
    generate_all_textures()
    
    # Create new simulation instance
    sim = OrbitalSimulation()
    
    # Start simulation loop in background thread
    thread = __import__('threading').Thread(target=simulation_loop, daemon=True)
    thread.start()
    
    print("Solar system simulation initialized.")
