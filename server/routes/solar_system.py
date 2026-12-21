"""
Solar system simulation routes.
All heavy computation runs on the Python backend server.
"""

from flask import Blueprint, jsonify, send_from_directory, request
import sys
import os

# Add project root to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from simulations.solar_system.backend.textures import (
    generate_all_textures,
    TEXTURE_CACHE_DIR,
)
from simulations.solar_system.backend.simulation import (
    sim_state,
    state_lock,
    sim,
    simulation_loop,
    MOONS,
)

_simulation_started = False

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
        
        for planet in ['earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune']:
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
                        'texture': f'moon_{moon_name}.png'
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
        'moon_moon.png': 'moon_moon.png',
        'moon_phobos.png': 'moon_phobos.png',
        'moon_deimos.png': 'moon_deimos.png',
        'moon_io.png': 'moon_io.png',
        'moon_europa.png': 'moon_europa.png',
        'moon_ganymede.png': 'moon_ganymede.png',
        'moon_callisto.png': 'moon_callisto.png',
        'moon_titan.png': 'moon_titan.png',
        'moon_miranda.png': 'moon_miranda.png',
        'moon_ariel.png': 'moon_ariel.png',
        'moon_umbriel.png': 'moon_umbriel.png',
        'moon_titania.png': 'moon_titania.png',
        'moon_obelia.png': 'moon_obelia.png',
        'moon_trisaga.png': 'moon_trisaga.png',
        'moon_proteus.png': 'moon_proteus.png',
        'moon_nereid.png': 'moon_nereid.png',
        'saturn_ring.png': 'saturn_ring.png'
    }
    
    # Get the actual filename from the texture map
    actual_filename = texture_map.get(filename, filename)
    filepath = os.path.join(TEXTURE_CACHE_DIR, actual_filename)
    
    if os.path.exists(filepath):
        return send_from_directory(TEXTURE_CACHE_DIR, actual_filename)
    
    return jsonify({'error': f'Texture not found: {filename}'}), 404


@solar_system_bp.route('/frontend/<path:filename>')
def serve_frontend_file(filename):
    """Serve solar system frontend files"""
    frontend_dir = os.path.join(
        os.path.dirname(__file__),
        '..',
        '..',
        'simulations',
        'solar_system',
        'frontend'
    )
    return send_from_directory(frontend_dir, filename)


EXPECTED_TEXTURES = [
    'sun.png',
    'planet_mercury.png', 'planet_venus.png', 'planet_earth.png', 'planet_mars.png',
    'planet_jupiter.png', 'planet_saturn.png', 'planet_uranus.png', 'planet_neptune.png',
    'moon_moon.png', 'moon_phobos.png', 'moon_deimos.png', 'moon_io.png', 'moon_europa.png',
    'moon_ganymede.png', 'moon_callisto.png', 'moon_titan.png', 'moon_miranda.png',
    'moon_ariel.png', 'moon_umbriel.png', 'moon_titania.png', 'moon_obelia.png',
    'moon_trisaga.png', 'moon_proteus.png', 'moon_nereid.png',
    'saturn_ring.png',
]


def textures_present():
    """Return True if every expected texture already exists in the cache"""
    return all(os.path.exists(os.path.join(TEXTURE_CACHE_DIR, name)) for name in EXPECTED_TEXTURES)


def sync_shared_assets():
    """Ensure the shared /assets folder has every expected texture

    The shared server serves frontend textures from server/assets, while the
    simulation backend caches and generates them in its own texture_cache.
    Copy only the files that are missing.
    """
    assets_dir = os.path.join(os.path.dirname(__file__), '..', 'assets')
    os.makedirs(assets_dir, exist_ok=True)
    for name in EXPECTED_TEXTURES:
        src = os.path.join(TEXTURE_CACHE_DIR, name)
        dst = os.path.join(assets_dir, name)
        if os.path.exists(src) and not os.path.exists(dst):
            import shutil
            shutil.copy2(src, dst)


def init_simulation():
    """Initialize and start the simulation (idempotent)"""
    global _simulation_started

    if not textures_present():
        print("Generating textures...")
        generate_all_textures()
    sync_shared_assets()

    if not _simulation_started:
        thread = __import__('threading').Thread(target=simulation_loop, daemon=True)
        thread.start()
        _simulation_started = True
        print("Solar system simulation initialized.")

    return _simulation_started


# ---------------------------------------------------------------------------
# Control endpoints: the browser only sends user actions; the server keeps
# authoritative simulation state.
# ---------------------------------------------------------------------------

@solar_system_bp.route('/pause', methods=['POST'])
def pause_simulation():
    """Pause the simulation clock and orbital motion"""
    with state_lock:
        sim_state['paused'] = True
    return jsonify({'paused': True})


@solar_system_bp.route('/resume', methods=['POST'])
def resume_simulation():
    """Resume the simulation clock and orbital motion"""
    with state_lock:
        sim_state['paused'] = False
    return jsonify({'paused': False})


@solar_system_bp.route('/reset', methods=['POST'])
def reset_simulation():
    """Reset angles, sim time, speed, and paused flag"""
    with state_lock:
        sim.reset()
        sim_state['sim_time'] = 0.0
        sim_state['speed'] = 1.0
        sim_state['paused'] = False
    return jsonify({'sim_time': 0.0, 'speed': 1.0, 'paused': False})


@solar_system_bp.route('/speed', methods=['POST'])
def set_speed():
    """Set simulation speed (clamped to 0..10)"""
    data = request.get_json(silent=True) or {}
    try:
        speed = float(data.get('speed', 1.0))
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid speed: expected a number'}), 400
    if speed < 0:
        return jsonify({'error': 'Speed cannot be negative'}), 400
    speed = min(10.0, speed)
    with state_lock:
        sim_state['speed'] = speed
    return jsonify({'speed': speed})
