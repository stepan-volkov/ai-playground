"""Ragdoll launch & fall simulation routes.

The browser only renders server-owned physics state and forwards user
actions. Physics (launch, integration, constraints, ground impact, settling)
runs continuously on the server; this blueprint owns no physics itself.
"""

import os
import threading

from flask import Blueprint, jsonify, request, send_from_directory

from simulations.ragdoll.backend.arenas import get_arena_names
from simulations.ragdoll.backend.simulation import (
    MAX_SPEED,
    MIN_SPEED,
    ragdoll_sim,
    ragdoll_state,
    state_lock,
    simulation_loop,
)
from simulations.ragdoll.backend.physics import clamp_preset

_simulation_started = False

ragdoll_bp = Blueprint('ragdoll', __name__, url_prefix='/ragdoll')

_FRONTEND_DIR = os.path.join(
    os.path.dirname(__file__), '..', '..', 'simulations', 'ragdoll', 'frontend'
)


@ragdoll_bp.route('/')
def serve_index():
    """Serve the frontend HTML for the ragdoll simulation."""
    return send_from_directory(_FRONTEND_DIR, 'index.html')


@ragdoll_bp.route('/state')
def get_state():
    """Return the current authoritative simulation state."""
    with state_lock:
        return jsonify(ragdoll_sim.serialize_state())


@ragdoll_bp.route('/frontend/<path:filename>')
def serve_frontend_file(filename):
    """Serve ragdoll frontend files."""
    return send_from_directory(_FRONTEND_DIR, filename)


def init_simulation():
    """Start the background physics loop. Idempotent."""
    global _simulation_started

    if not _simulation_started:
        thread = threading.Thread(target=simulation_loop, daemon=True)
        thread.start()
        _simulation_started = True
        print("Ragdoll simulation initialized.")

    return _simulation_started


@ragdoll_bp.route('/control', methods=['POST'])
def control():
    """Handle user actions: presets, arena, helmet, launch, pause, speed, reset."""
    data = request.get_json(silent=True) or {}
    action = data.get('action')

    if action == 'set_preset':
        try:
            preset = clamp_preset(data)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
        with state_lock:
            ragdoll_sim.set_preset(preset)
        return jsonify({'preset': ragdoll_sim.preset})

    if action == 'set_arena':
        name = data.get('name')
        if not isinstance(name, str):
            return jsonify({'error': 'set_arena requires a string "name"'}), 400
        with state_lock:
            try:
                ragdoll_sim.set_arena(name)
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400
            ragdoll_state['sim_time'] = 0.0
            ragdoll_state['paused'] = False
            ragdoll_state['speed'] = 1.0
        return jsonify({
            'arena': ragdoll_sim.arena_name,
            'label': ragdoll_sim.physics.arena['label'],
        })

    if action == 'set_helmet':
        helmet = data.get('helmet')
        if not isinstance(helmet, bool):
            return jsonify({'error': 'set_helmet requires a boolean "helmet"'}), 400
        with state_lock:
            ragdoll_sim.set_helmet(helmet)
        return jsonify({'helmet': ragdoll_sim.helmet})

    if action == 'launch':
        with state_lock:
            if any(k in data for k in ('angle_deg', 'power_mps', 'spin_rads')):
                try:
                    merged = {**ragdoll_sim.preset, **data}
                    ragdoll_sim.set_preset(clamp_preset(merged))
                except ValueError as exc:
                    return jsonify({'error': str(exc)}), 400
            preset = ragdoll_sim.launch()
        return jsonify({'launched': True, 'preset': preset})

    if action == 'pause':
        with state_lock:
            ragdoll_state['paused'] = True
        return jsonify({'paused': True})

    if action == 'resume':
        with state_lock:
            ragdoll_state['paused'] = False
        return jsonify({'paused': False})

    if action == 'speed':
        try:
            speed = float(data.get('speed', 1.0))
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid speed: expected a number'}), 400
        if not (speed == speed) or speed < MIN_SPEED or speed > MAX_SPEED:
            return jsonify({
                'error': f'Speed must be between {MIN_SPEED} and {MAX_SPEED}',
            }), 400
        with state_lock:
            ragdoll_state['speed'] = speed
        return jsonify({'speed': speed})

    if action == 'reset':
        with state_lock:
            ragdoll_sim.reset()
            ragdoll_state['sim_time'] = 0.0
            ragdoll_state['speed'] = 1.0
            ragdoll_state['paused'] = False
        return jsonify({'sim_time': 0.0, 'speed': 1.0, 'paused': False})

    return jsonify({'error': 'Unknown action'}), 400
