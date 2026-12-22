"""
Solar system simulation routes.
The browser sends user actions; the server owns state and computation.
"""

import os
import re
import threading

from flask import Blueprint, jsonify, request, send_from_directory

from simulations.solar_system.backend.simulation import (
    sim,
    sim_state,
    state_lock,
    simulation_loop,
)
from simulations.solar_system.backend.textures import (
    get_cache_dir,
    generate_all_textures,
    textures_present,
)

_simulation_started = False

solar_system_bp = Blueprint('solar_system', __name__, url_prefix='/solar-system')

_FRONTEND_DIR = os.path.join(
    os.path.dirname(__file__), '..', '..', 'simulations', 'solar_system', 'frontend'
)

# Filenames are generated server-side; anything else is rejected.
_FILENAME_RE = re.compile(r'^[a-z0-9_]+\.(png|jpg|jpeg|webp)$')


@solar_system_bp.route('/')
def serve_index():
    """Serve the frontend HTML for the solar-system simulation."""
    return send_from_directory(_FRONTEND_DIR, 'index.html')


@solar_system_bp.route('/state')
def get_state():
    """Return the current authoritative simulation state."""
    with state_lock:
        return jsonify(sim.serialize_state())


@solar_system_bp.route('/assets/<path:filename>')
def serve_solar_asset(filename):
    """Serve a generated texture from the simulation's cache directory."""
    if not _FILENAME_RE.match(filename):
        return jsonify({'error': 'Not found'}), 404
    cache_dir = get_cache_dir()
    filepath = os.path.join(cache_dir, filename)
    if not os.path.isfile(filepath):
        return jsonify({'error': 'Not found'}), 404
    return send_from_directory(cache_dir, filename)


@solar_system_bp.route('/frontend/<path:filename>')
def serve_frontend_file(filename):
    """Serve solar-system frontend files."""
    return send_from_directory(_FRONTEND_DIR, filename)


def init_simulation():
    """Ensure textures are generated and the background loop is running.

    Idempotent; returns True when the simulation is available.
    """
    global _simulation_started

    if not textures_present():
        print("Generating textures...")
        generate_all_textures()

    if not _simulation_started:
        thread = threading.Thread(target=simulation_loop, daemon=True)
        thread.start()
        _simulation_started = True
        print("Solar system simulation initialized.")

    return _simulation_started


@solar_system_bp.route('/pause', methods=['POST'])
def pause_simulation():
    """Pause the simulation clock and orbital motion."""
    with state_lock:
        sim_state['paused'] = True
    return jsonify({'paused': True})


@solar_system_bp.route('/resume', methods=['POST'])
def resume_simulation():
    """Resume the simulation clock and orbital motion."""
    with state_lock:
        sim_state['paused'] = False
    return jsonify({'paused': False})


@solar_system_bp.route('/reset', methods=['POST'])
def reset_simulation():
    """Reset angles, sim time, speed, and paused flag."""
    with state_lock:
        sim.reset()
        sim_state['sim_time'] = 0.0
        sim_state['speed'] = 1.0
        sim_state['paused'] = False
    return jsonify({'sim_time': 0.0, 'speed': 1.0, 'paused': False})


@solar_system_bp.route('/speed', methods=['POST'])
def set_speed():
    """Set simulation speed (clamped to 0..10)."""
    data = request.get_json(silent=True) or {}
    try:
        speed = float(data.get('speed', 1.0))
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid speed: expected a number'}), 400
    if not (speed == speed) or speed < 0.0:
        return jsonify({'error': 'Speed must be a non-negative number'}), 400
    speed = min(10.0, speed)
    with state_lock:
        sim_state['speed'] = speed
    return jsonify({'speed': speed})
