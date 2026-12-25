"""Ragdoll launch & fall simulation routes.

The browser only renders server-owned physics state and forwards user
actions. Physics (launch, integration, constraints, ground impact, settling)
runs continuously on the server; this blueprint owns no physics itself.

/ragdoll/state is served from an atomically-swapped immutable snapshot so
polling never touches the physics thread (see simulation.py).
"""

import json
import os
import queue
import re
import threading
import time

from flask import Blueprint, Response, jsonify, request, send_from_directory

from simulations.ragdoll.backend.simulation import (
    MAX_SPEED,
    MIN_SPEED,
    compact_snapshot,
    get_snapshot,
    ragdoll_sim,
    ragdoll_state,
    reset_state,
    set_character,
    set_world,
    state_lock,
    simulation_loop,
    subscribe_stream,
    static_signature,
    unsubscribe_stream,
    _publish_snapshot,
)
from simulations.ragdoll.backend.world import (
    get_world, manifest_for, TRELLIS_WORLD_IDS, WORLDS, TRELLIS_WORLDS, WORLD_REGISTRY,
)
from simulations.ragdoll.backend.assets import CHARACTER_IDS, trellis_character_available

from simulations.ragdoll.backend.physics import clamp_preset

_simulation_started = False

ragdoll_bp = Blueprint('ragdoll', __name__, url_prefix='/ragdoll')

_ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
_FRONTEND_DIR = os.path.join(_ROOT, 'simulations', 'ragdoll', 'frontend')
_ASSETS_DIR = os.path.join(_ROOT, 'simulations', 'ragdoll', 'backend', 'assets')

_ALLOWED_ASSET = re.compile(
    r"^(ragdoll_basic\.glb|ragdoll_segmented\.glb|ragdoll_manifest\.json|world_manifest\.json"
    r"|ragdoll_trellis\.glb|ragdoll_segmented_trellis\.glb|ragdoll_trellis_manifest\.json"
    r"|ragdoll_limbs/(macro/)?[\w.-]+\.glb|ragdoll_limbs_trellis/(macro/)?[\w.-]+\.glb"
    r"|props/[\w.-]+\.glb|props/[\w.-]+\.collision_proxy\.glb|props/prop_manifest\.json"
    r"|worlds/[\w.-]+\.glb|worlds/[\w.-]+\.collision_proxy\.glb|worlds/[\w.-]+/world_manifest\.json)$"
)


@ragdoll_bp.route('/')
def serve_index():
    """Serve the frontend HTML for the ragdoll simulation."""
    return send_from_directory(_FRONTEND_DIR, 'index.html')


@ragdoll_bp.route('/worlds')
def list_worlds():
    """List selectable arenas (built-in procedural + ingested TRELLIS)."""
    worlds = [{"id": wid, "name": spec["name"], "description": spec["description"]}
              for wid, spec in WORLD_REGISTRY.items()]
    return jsonify({"worlds": worlds})


@ragdoll_bp.route('/characters')
def list_characters():
    """List selectable characters with availability flags."""
    trellis_ok = trellis_character_available()
    characters = [
        {"id": "basic", "name": "Armored Stuntman (Basic)", "available": True},
        {"id": "trellis", "name": "TRELLIS Photoreal Stuntman", "available": trellis_ok},
    ]
    return jsonify({"characters": characters})


@ragdoll_bp.route('/trajectory', methods=['GET'])
def get_trajectory():
    """Backend-computed ballistic trajectory preview.

    Query params (all optional):
      velocity = "vx,vy,vz"   slingshot launch velocity (m/s)
    Returns the exact ballistic arc, plus the predicted first-impact point,
    role, name and time when the trajectory strikes an obstacle.
    """
    raw_velocity = request.args.get('velocity')
    velocity = None
    if raw_velocity is not None:
        try:
            parts = raw_velocity.split(',')
            if len(parts) != 3:
                return jsonify({'error': 'velocity must be "vx,vy,vz"'}), 400
            velocity = [float(parts[0]), float(parts[1]), float(parts[2])]
        except (TypeError, ValueError):
            return jsonify({'error': 'velocity components must be numbers'}), 400
        import math
        if not all(math.isfinite(c) for c in velocity):
            return jsonify({'error': 'velocity must be finite'}), 400
        mag = (velocity[0] ** 2 + velocity[1] ** 2 + velocity[2] ** 2) ** 0.5
        if mag < 1.0 or mag > 45.0:
            return jsonify({'error': 'velocity magnitude must be between 1 and 45 m/s'}), 400

    with state_lock:
        if ragdoll_sim.physics.launched:
            return jsonify({
                'points': [],
                'impact_point': None,
                'impact_role': None,
                'impact_name': None,
                'impact_t': None,
                'launched': True,
            })
        result = ragdoll_sim.physics.trajectory_preview(velocity=velocity)
    result['launched'] = False
    return jsonify(result)


@ragdoll_bp.route('/ping')
def get_ping():
    """Minimal time-sync payload for client-side clock/RTT/jitter estimation.

    Returns only {server_time, sim_time, tick_rate}; no heavy snapshot is
    serialized on the hot path. server_time is epoch seconds (time.time()).
    """
    snapshot = get_snapshot()
    return jsonify({
        'server_time': time.time(),
        'sim_time': float(snapshot['sim_time']) if snapshot else 0.0,
        'tick_rate': 90.0,
    })


@ragdoll_bp.route('/state')
def get_state():
    """Return the current authoritative simulation state (lock-free)."""
    return jsonify(get_snapshot())


# Stream rate bounds (Hz) — defaults at 45, a snappy but network-friendly rate
# for mobile connections. `/state` remains the full snapshot fallback.
_STREAM_HZ_MIN = 5.0
_STREAM_HZ_MAX = 120.0
_STREAM_HZ_DEFAULT = 45.0


def _stream_hz_from_query():
    raw = request.args.get('hz')
    if raw is None:
        return _STREAM_HZ_DEFAULT
    try:
        hz = float(raw)
    except (TypeError, ValueError):
        return _STREAM_HZ_DEFAULT
    if hz != hz:  # NaN
        return _STREAM_HZ_DEFAULT
    return min(_STREAM_HZ_MAX, max(_STREAM_HZ_MIN, hz))


@ragdoll_bp.route('/stream')
def stream():
    """Server-Sent Events stream of compact JSON frames.

    Every frame carries seq / server_time / sim_time / time_scale. The first
    frame for each connection (and every frame after a static-metadata change,
    e.g. world/character swap) includes the full static block — arena, preset,
    launcher, spawn_point, bonds, segments — so the first-handshake payload
    matches /state. Later frames omit those static fields and round every
    float to 3 decimals.

    The generator drains the bounded subscriber queue to the newest frame
    before every yield (stale frames are dropped, never replayed) and
    throttles to `?hz=` (default 45, clamped 5-120 Hz) — slow mobile clients
    never accumulate a backlog of stale frames and rubber-band on catch-up.
    """
    hz = _stream_hz_from_query()
    min_interval = 1.0 / hz

    q = queue.Queue(maxsize=64)
    subscribe_stream(q)

    def generate():
        try:
            yield ": connected\n\n"
            first_sent = False
            last_static = None
            last_emit = 0.0
            try:
                current = ragdoll_sim.serialize_state()
                if current is not None:
                    last_static = static_signature(current)
                    frame = compact_snapshot(current, full=True)
                    first_sent = True
                    last_emit = time.time()
                    yield f"data: {json.dumps(frame, separators=(',', ':'), allow_nan=False)}\n\n"
            except Exception:
                pass
            while True:
                try:
                    snapshot = q.get(timeout=15.0)
                except queue.Empty:
                    yield ": heartbeat\n\n"
                    continue
                # Drain to the newest frame: a slow client never replays a
                # backlog of stale intermediate states.
                while True:
                    try:
                        snapshot = q.get_nowait()
                    except queue.Empty:
                        break
                now = time.time()
                wait = min_interval - (now - last_emit)
                if wait > 0.001:
                    time.sleep(wait)
                    now = time.time()
                last_emit = now
                static_sig = static_signature(snapshot)
                full = (not first_sent) or (static_sig != last_static)
                last_static = static_sig
                first_sent = True
                frame = compact_snapshot(snapshot, full=full)
                try:
                    yield f"data: {json.dumps(frame, separators=(',', ':'), allow_nan=False)}\n\n"
                except Exception:
                    # Non-serializable frame (e.g. a transient NaN): drop it
                    # rather than killing the stream with a broken frame.
                    pass
        finally:
            unsubscribe_stream(q)

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
            'Content-Type': 'text/event-stream',
        },
    )


@ragdoll_bp.route('/frontend/<path:filename>')
def serve_frontend_file(filename):
    """Serve ragdoll frontend files."""
    return send_from_directory(_FRONTEND_DIR, filename)


@ragdoll_bp.route('/assets/<path:filename>')
def serve_asset_file(filename):
    """Serve generated .glb assets and the ragdoll manifest."""
    from simulations.ragdoll.backend.assets import ensure_assets
    ensure_assets()
    if not _ALLOWED_ASSET.match(filename):
        return jsonify({'error': 'Invalid asset path'}), 400
    return send_from_directory(_ASSETS_DIR, filename)


def init_simulation():
    """Start the background physics loop. Idempotent."""
    global _simulation_started
    if not _simulation_started:
        thread = threading.Thread(target=simulation_loop, daemon=True)
        thread.start()
        _simulation_started = True
        print("Ragdoll simulation initialized.")
    return _simulation_started


@ragdoll_bp.route('/world/load', methods=['POST'])
def load_world():
    """Hot-swap the active world; resets flight state.

    Body: {"world_id": "<id>"}
    """
    data = request.get_json(silent=True) or {}
    world_id = data.get('world_id')
    if world_id is None:
        world_id = data.get('world')
    if not isinstance(world_id, str) or not world_id.strip():
        return jsonify({'error': 'world_id is required'}), 400
    try:
        get_world(world_id)
    except KeyError as exc:
        return jsonify({'error': str(exc)}), 404
    if world_id in TRELLIS_WORLD_IDS:
        manifest_path = os.path.join(_ASSETS_DIR, "worlds", world_id, "world_manifest.json")
        if not os.path.isfile(manifest_path):
            return jsonify({'error': f"TRELLIS arena '{world_id}' not ingested yet — run the world ingestion pipeline first"}), 404
    with state_lock:
        try:
            result = set_world(world_id)
        except Exception as exc:
            return jsonify({'error': str(exc)}), 400
        ragdoll_state["paused"] = False
        ragdoll_state["speed"] = 1.0
    return jsonify({
        "world_id": result["world_id"],
        "ragdoll_id": result["ragdoll_id"],
        "launched": False,
        "settled": False,
        "sim_time": 0.0,
    })


@ragdoll_bp.route('/character/load', methods=['POST'])
def load_character():
    """Hot-swap the active character; resets flight state.

    Body: {"ragdoll_id": "<id>"}
    """
    data = request.get_json(silent=True) or {}
    character_id = data.get('ragdoll_id') or data.get('character_id') or data.get('ragdoll')
    if not isinstance(character_id, str) or not character_id.strip():
        return jsonify({'error': 'ragdoll_id is required'}), 400
    if character_id == "trellis" and not trellis_character_available():
        return jsonify({'error': "TRELLIS character not ingested yet — run the character ingestion pipeline first"}), 404
    with state_lock:
        try:
            result = set_character(character_id)
        except Exception as exc:
            return jsonify({'error': str(exc)}), 400
        ragdoll_state["paused"] = False
        ragdoll_state["speed"] = 1.0
    return jsonify({
        "world_id": result["world_id"],
        "ragdoll_id": result["ragdoll_id"],
        "launched": False,
        "settled": False,
        "sim_time": 0.0,
    })


@ragdoll_bp.route('/control', methods=['POST'])
def control():
    """Handle user actions: presets, launch, pause, speed, reset."""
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

    if action == 'launch':
        with state_lock:
            velocity = data.get('velocity')
            if velocity is not None:
                # Slingshot-style launch: explicit 3D velocity + spin impulse.
                if not isinstance(velocity, (list, tuple)) or len(velocity) != 3:
                    return jsonify({'error': 'velocity must be [x, y, z]'}), 400
                try:
                    vx, vy, vz = float(velocity[0]), float(velocity[1]), float(velocity[2])
                except (TypeError, ValueError):
                    return jsonify({'error': 'velocity components must be numbers'}), 400
                import math
                if not all(math.isfinite(c) for c in (vx, vy, vz)):
                    return jsonify({'error': 'velocity must be finite'}), 400
                mag = (vx * vx + vy * vy + vz * vz) ** 0.5
                if mag < 1.0 or mag > 45.0:
                    return jsonify({'error': 'velocity magnitude must be between 1 and 45 m/s'}), 400
                spin_rads = data.get('spin_rads')
                if spin_rads is not None:
                    try:
                        spin_rads = float(spin_rads)
                    except (TypeError, ValueError):
                        return jsonify({'error': 'spin_rads must be a number'}), 400
                    if not math.isfinite(spin_rads):
                        return jsonify({'error': 'spin_rads must be finite'}), 400
                    spin_rads = max(-12.0, min(12.0, spin_rads))
                result = ragdoll_sim.launch(velocity=[vx, vy, vz], spin_rads=spin_rads)
                if not result.get('launched'):
                    return jsonify({'launched': False, 'error': 'launch rejected'}), 400
                _publish_snapshot()
                return jsonify(result)
            if any(k in data for k in ('angle_deg', 'yaw_deg', 'power_mps', 'spin_rads')):
                try:
                    merged = {**ragdoll_sim.preset, **data}
                    ragdoll_sim.set_preset(clamp_preset(merged))
                except ValueError as exc:
                    return jsonify({'error': str(exc)}), 400
            result = ragdoll_sim.launch()
            _publish_snapshot()
        return jsonify(result)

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

    if action == 'preview':
        velocity = data.get('velocity')
        spin_rads = data.get('spin_rads')
        if velocity is None:
            with state_lock:
                ragdoll_sim.set_slingshot_preview(None)
            _publish_snapshot()
            return jsonify({'ok': True})
        if not isinstance(velocity, (list, tuple)) or len(velocity) != 3:
            return jsonify({'error': 'velocity must be [x, y, z]'}), 400
        try:
            vx, vy, vz = float(velocity[0]), float(velocity[1]), float(velocity[2])
        except (TypeError, ValueError):
            return jsonify({'error': 'velocity components must be numbers'}), 400
        import math
        if not all(math.isfinite(c) for c in (vx, vy, vz)):
            return jsonify({'error': 'velocity must be finite'}), 400
        mag = (vx * vx + vy * vy + vz * vz) ** 0.5
        if mag < 1.0 or mag > 45.0:
            return jsonify({'error': 'velocity magnitude must be between 1 and 45 m/s'}), 400
        with state_lock:
            ragdoll_sim.set_slingshot_preview([vx, vy, vz])
        _publish_snapshot()
        return jsonify({'ok': True})

    if action == 'reset':
        with state_lock:
            reset_state()
        return jsonify({'sim_time': 0.0, 'speed': 1.0, 'paused': False})

    return jsonify({'error': 'Unknown action'}), 400
