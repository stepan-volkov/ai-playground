"""Ragdoll simulation manager: authoritative state, lifecycle, and loop.

Physics runs on the server at a fixed 90 Hz accumulator (PHYSICS_DT = 1/90 s).
The loop advances the physics by (wall-clock dt × speed), then atomically
swaps the latest immutable snapshot — HTTP reads never touch the physics
thread or hold locks, and network polling can never stall the solver.
"""

import queue
import threading
import time

from simulations.ragdoll.backend.models import (
    BONES,
    DEFAULT_PRESET,
    GRAVITY,
    LAUNCHER_TOP_Y,
    LAUNCHER_X,
    PHYSICS_DT,
    SLOWMO_FACTOR,
    SLOWMO_DURATION_SEC,
    BULLET_FACTOR,
    BULLET_DURATION_SEC,
    BULLET_RAMP_SEC,
)
from simulations.ragdoll.backend.physics import Physics, clamp_preset

MIN_SPEED = 0.25
MAX_SPEED = 2.0
_LOOP_TICK_HZ = 90.0
_MAX_STEPS_PER_TICK = 12

# Control state is mutable under state_lock; reads of `_latest_snapshot` are
# atomic reference re-assignments (no lock).
ragdoll_state = {"paused": False, "speed": 1.0}
state_lock = threading.RLock()

_latest_snapshot = None

# Monotonic per-process frame sequence for compact framing / drift detection.
_seq_lock = threading.Lock()
_seq_counter = 0


def _next_seq():
    global _seq_counter
    with _seq_lock:
        _seq_counter += 1
        return _seq_counter


# Static metadata omitted from compact stream frames after the first handshake
# frame; the frontend merges frames into the last known snapshot, so once a
# client has the statics it never needs to re-receive them (until the world or
# character changes — detected by the stream's static signature).
_STATIC_KEYS = ("arena", "preset", "launcher", "ground_y", "spawn_point", "bonds", "segments", "trajectory")


def _deep_round_floats(obj, decimals):
    """Round every float (and numeric int) in a JSON-ish structure."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(v, bool):
                out[k] = v
            else:
                out[k] = _deep_round_floats(v, decimals)
        return out
    if isinstance(obj, list):
        return [_deep_round_floats(v, decimals) for v in obj]
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return round(obj, decimals)
    if isinstance(obj, int) and not isinstance(obj, bool):
        return obj  # keep integers exact (e.g. seq, counts)
    return obj


def compact_snapshot(snapshot, full=False):
    """Compact, rounded SSE frame.

    `full=True` keeps the static metadata (arena/preset/launcher/...) for the
    handshake frame and after world/character changes; otherwise static fields
    are omitted and every float is rounded to 3 decimals to keep bodies tiny.
    """
    if snapshot is None:
        return None
    out = {}
    for key, value in snapshot.items():
        if not full and key in _STATIC_KEYS:
            continue
        out[key] = value
    if not full:
        out = _deep_round_floats(out, 3)
    return out


def static_signature(snapshot):
    """Everything that makes the static handshake frame stale."""
    if not snapshot:
        return None
    preset = snapshot.get("preset") or {}
    return (
        snapshot.get("world_id"),
        snapshot.get("ragdoll_id"),
        preset.get("angle_deg"),
        preset.get("yaw_deg"),
        preset.get("power_mps"),
        preset.get("spin_rads"),
    )


# SSE subscriber registry. Each connection gets a bounded queue; the loop
# publishes every frame that differs from the last published one, so idle
# states emit nothing (no duplicate ticks) and flight frames stay monotonic.
_stream_subscribers = []
_stream_lock = threading.Lock()
_last_published_signature = None


def _snapshot_signature(snapshot):
    return (
        snapshot["sim_time"],
        snapshot["launched"],
        snapshot["settled"],
        snapshot["paused"],
        snapshot["speed"],
        snapshot["world_id"],
        snapshot["ragdoll_id"],
    )


def subscribe_stream(q):
    with _stream_lock:
        if q not in _stream_subscribers:
            _stream_subscribers.append(q)
    return q


def unsubscribe_stream(q):
    with _stream_lock:
        try:
            _stream_subscribers.remove(q)
        except ValueError:
            pass


def publish_frame(snapshot, force=False):
    """Fan a fresh snapshot out to every SSE subscriber.

    Frames are only published when something meaningful changed — identical
    repeated snapshots (idle states) are dropped, so flight frames are strictly
    monotonic in sim_time and duplicate-free.
    """
    global _last_published_signature
    if snapshot is None:
        return
    signature = _snapshot_signature(snapshot)
    if not force and signature == _last_published_signature:
        return
    _last_published_signature = signature
    with _stream_lock:
        subs = list(_stream_subscribers)
    for q in subs:
        try:
            q.put_nowait(snapshot)
        except queue.Full:
            # Slow consumer: drop the oldest frame so the hint stays fresh.
            try:
                q.get_nowait()
                q.put_nowait(snapshot)
            except Exception:
                pass


def get_snapshot():
    """Lock-free read of the newest immutable simulation snapshot."""
    snapshot = _latest_snapshot
    if snapshot is not None:
        return snapshot
    with state_lock:
        return ragdoll_sim.serialize_state()


class BulletTimeManager:
    """Backend-authoritative slow-motion envelope.

    Physics runs at a fixed 90 Hz accumulator; this manager scales the
    wall-clock dt that reaches the physics so a slow-mo dip renders and
    simulates in real slow motion. It is the single source of truth for
    `bullet_time_active` / `bullet_time_phase` in /ragdoll/state.
    """

    def __init__(self):
        self._phase = None
        self._remaining = 0.0
        self._total = 0.0
        self._min_factor = 1.0
        self._ramp_sec = 0.0
        self.active = False
        self.phase = None
        self._factor = 1.0

    def note_triggers(self, triggers):
        for tr in triggers:
            phase = tr.get("phase")
            if phase == "final_impact":
                # Catastrophic finale: always wins, never queued under another.
                self._activate("final_impact", BULLET_DURATION_SEC, BULLET_FACTOR, BULLET_RAMP_SEC)
            elif phase == "obstacle_hit":
                if self._phase == "final_impact" and self.active:
                    continue
                self._activate("obstacle_hit", SLOWMO_DURATION_SEC, SLOWMO_FACTOR, 0.0)

    def _activate(self, phase, duration, factor, ramp_sec):
        if self._phase == "final_impact" and self.active and phase != "final_impact":
            return
        self._phase = phase
        self._remaining = float(duration)
        self._total = float(duration)
        self._min_factor = float(factor)
        self._ramp_sec = float(ramp_sec)
        self.active = True
        self.phase = phase
        self._factor = factor

    def update(self, dt):
        if not self.active:
            self._factor = 1.0
            self.phase = None
            return self._factor
        if dt > 0.0:
            self._remaining -= dt
        if self._remaining <= 0.0:
            self.active = False
            self.phase = None
            self._phase = None
            self._factor = 1.0
            return 1.0
        elapsed_in = self._total - self._remaining
        if self._phase == "final_impact" and self._ramp_sec > 0.0 and elapsed_in >= self._total - self._ramp_sec:
            progress = (elapsed_in - (self._total - self._ramp_sec)) / self._ramp_sec
            self._factor = self._min_factor + (1.0 - self._min_factor) * min(1.0, progress)
        else:
            self._factor = self._min_factor
        return self._factor

    def current_factor(self):
        return self._factor if self.active else 1.0

    def state(self):
        return {
            "active": self.active,
            "phase": self.phase if self.active else None,
            "factor": round(self.current_factor(), 3),
            "remaining": round(max(0.0, self._remaining), 2) if self.active else 0.0,
        }

    def clear(self):
        self.active = False
        self.phase = None
        self._phase = None
        self._remaining = 0.0
        self._total = 0.0
        self._factor = 1.0


class RagdollSim:
    """Owns the physics instance, the preset, and per-launch telemetry."""

    def __init__(self, world_id=None, character_id="basic", assets_dir=None):
        self.world_id = world_id or "mega_staircase"
        self.character_id = character_id
        self.physics = Physics(
            world_id=self.world_id,
            character_id=character_id,
            assets_dir=assets_dir,
        )
        self.preset = clamp_preset(dict(DEFAULT_PRESET))
        self.physics.set_preset(self.preset)
        self._accumulator = 0.0
        self._bullet_time = BulletTimeManager()
        self.preview = self._compute_preview()

    # --------------------------------------------------------------
    # Configuration
    # --------------------------------------------------------------
    def _compute_preview(self):
        if self.physics.launched:
            return []
        return self.physics.preview_arc()

    def set_preset(self, preset):
        self.preset = clamp_preset(preset)
        self.physics.set_preset(self.preset)
        self.preview = self._compute_preview()
        return dict(self.preset)

    def launch(self, velocity=None, spin_rads=None):
        launched = self.physics.launch(velocity=velocity, spin_rads=spin_rads)
        if not launched:
            return {"launched": False, "preset": dict(self.preset)}
        self.preview = []
        self._accumulator = 0.0
        self._bullet_time.clear()
        return {"launched": True, "preset": dict(self.preset)}

    def reset(self):
        self.preset = clamp_preset(dict(DEFAULT_PRESET))
        self.physics.set_preset(self.preset)
        self.physics.reset()
        self._accumulator = 0.0
        self._bullet_time.clear()
        self.preview = self._compute_preview()

    def set_slingshot_preview(self, velocity):
        """Client-side preview hook: keep the last published preview explicit."""
        if velocity is None:
            self.preview = []
            return
        self.preview = self.physics.preview_arc(velocity=velocity) if not self.physics.launched else []

    def reload_world(self, world_id):
        """Swap to a different arena; fresh physics, fresh state."""
        from simulations.ragdoll.backend.world import manifest_for

        world_id = world_id or self.world_id
        manifest_for(world_id)  # raises KeyError for unknown ids
        self.world_id = world_id
        self.physics = Physics(world_id=world_id, character_id=self.character_id)
        self.physics.set_preset(self.preset)
        self._accumulator = 0.0
        self.preview = self._compute_preview()
        return self.state_head()

    def reload_character(self, character_id):
        """Swap the active character; fresh physics, fresh state."""
        from simulations.ragdoll.backend.assets import CHARACTER_IDS, trellis_character_available

        if character_id not in CHARACTER_IDS:
            raise ValueError(f"Unknown character_id: {character_id!r}")
        if character_id == "trellis" and not trellis_character_available():
            raise ValueError("TRELLIS character not ingested yet — run the character ingestion pipeline first")
        self.character_id = character_id
        self.physics = Physics(world_id=self.world_id, character_id=character_id)
        self.physics.set_preset(self.preset)
        self._accumulator = 0.0
        self.preview = self._compute_preview()
        return self.state_head()

    def set_world(self, world_id):
        """Replace the arena and reset flight state."""
        return self.reload_world(world_id)

    def set_character(self, character_id):
        """Replace the active character and reset flight state."""
        return self.reload_character(character_id)

    def tick_rate(self):
        return _LOOP_TICK_HZ

    def state_head(self):
        return {
            "world_id": self.world_id,
            "ragdoll_id": self.character_id,
        }

    def advance(self, scaled_dt):
        """Advance the physics by scaled_dt seconds of simulation time."""
        if not self.physics.launched:
            return
        if scaled_dt <= 0.0:
            return
        # Wall-clock dt drives the bullet-time clock; the physics accumulator
        # only ever receives the scaled (slowed) value.
        self._bullet_time.update(scaled_dt)
        factor = self._bullet_time.current_factor()
        self._accumulator += scaled_dt * factor
        steps = 0
        while self._accumulator >= PHYSICS_DT and steps < _MAX_STEPS_PER_TICK:
            self.physics.step()
            self._accumulator -= PHYSICS_DT
            steps += 1
        if self._accumulator >= PHYSICS_DT:
            # Drop accumulated remainder instead of spiraling into a backlog.
            self._accumulator = self._accumulator % PHYSICS_DT
        triggers = self.physics.drain_bullet_time_triggers()
        if triggers:
            self._bullet_time.note_triggers(triggers)

    def has_launched(self):
        return self.physics.launched

    def settled(self):
        return self.physics.settled

    # --------------------------------------------------------------
    # Serialization
    # --------------------------------------------------------------
    def _serialize_nodes(self):
        out = []
        for name, node in self.physics.nodes.items():
            vx, vy, vz = node.velocity(PHYSICS_DT)
            qx, qy, qz, qw = self.physics.limb_orientation(name)
            ang = self.physics.limb_angular_velocities().get(name, (0.0, 0.0, 0.0))
            out.append(
                {
                    "name": name,
                    "x": node.x,
                    "y": node.y,
                    "z": node.z,
                    "vx": vx,
                    "vy": vy,
                    "vz": vz,
                    "wx": ang[0],
                    "wy": ang[1],
                    "wz": ang[2],
                    "r": node.r,
                    "qx": qx,
                    "qy": qy,
                    "qz": qz,
                    "qw": qw,
                }
            )
        return out

    def _serialize_segments(self):
        out = []
        for a, b, length in BONES:
            pa = self.physics.nodes[a]
            pb = self.physics.nodes[b]
            d = ((pb.x - pa.x) ** 2 + (pb.y - pa.y) ** 2 + (pb.z - pa.z) ** 2) ** 0.5
            out.append({
                "a": a, "b": b, "length": length, "current_length": d,
            })
        return out

    def serialize_state(self):
        from simulations.ragdoll.backend.world import get_world

        physics = self.physics
        spec = get_world(self.world_id)
        return {
            "sim_time": physics.elapsed,
            "paused": ragdoll_state["paused"],
            "speed": ragdoll_state["speed"],
            "world_id": self.world_id,
            "ragdoll_id": self.character_id,
            "launched": physics.launched,
            "settled": physics.settled,
            "arena": {
                "id": spec["world_id"],
                "name": spec["name"],
                "description": spec["description"],
                "colliders": len(physics.static_colliders),
                "spinners": len(physics.spinners),
                "sweepers": len(physics.sweepers),
                "props": len(physics.props),
            },
            "preset": dict(self.preset),
            "preview": self.preview,
            "ground_y": physics.ground_y,
            "spawn_point": dict(physics.world.spawn_point),
            "launcher": {
                "x": LAUNCHER_X,
                "top_y": LAUNCHER_TOP_Y,
                "depth_z": 1.2,
                "width": 1.6,
            },
            "nodes": self._serialize_nodes(),
            "bonds": [
                {"a": a, "b": b, "length": length} for a, b, length in BONES
            ],
            "segments": self._serialize_segments(),
            "bones": physics.bone_poses(),
            "debris": physics.debris_snapshot(),
            "props": physics.props_snapshot(),
            "spinners": physics.spinners_snapshot(),
            "sweepers": physics.sweepers_snapshot(),
            "damage_report": physics.damage_report(),
            "telemetry": physics.telemetry(),
            "bullet_time": self._bullet_time.state(),
            "bullet_time_active": self._bullet_time.active,
            "bullet_time_phase": self._bullet_time.phase if self._bullet_time.active else None,
            "soft_tissue": physics.soft_tissue_report(),
            "combo": physics.combo_state(),
            "air_stats": physics.air_stats(),
            "impact_events": physics.impact_events(),
            "trajectory": physics.trajectory_preview() if not physics.launched else None,
            "seq": _next_seq(),
            "server_time": time.time(),
            "tick_rate": _LOOP_TICK_HZ,
            "gravity": GRAVITY,
            "time_scale": round(ragdoll_state["speed"] * self._bullet_time.current_factor(), 3),
        }


# Shared simulation instance (module-level, created once per process).
ragdoll_sim = RagdollSim()


def _publish_snapshot():
    global _latest_snapshot
    _latest_snapshot = ragdoll_sim.serialize_state()
    publish_frame(_latest_snapshot, force=True)


def set_world(world_id):
    """Swap the arena and reset flight state."""
    result = ragdoll_sim.set_world(world_id)
    _publish_snapshot()
    return result


def set_character(character_id):
    """Swap the character and reset flight state."""
    result = ragdoll_sim.set_character(character_id)
    _publish_snapshot()
    return result


def reset_state():
    global _latest_snapshot
    ragdoll_sim.reset()
    with state_lock:
        ragdoll_state["paused"] = False
        ragdoll_state["speed"] = 1.0
        # Publish a fresh snapshot immediately so a GET right after the
        # reset never returns pre-reset state.
        _latest_snapshot = ragdoll_sim.serialize_state()
        publish_frame(_latest_snapshot, force=True)


def simulation_loop():
    """Advance physics at the wall-clock rate, scaled by the speed."""
    global _latest_snapshot
    last_update = time.time()

    while True:
        time.sleep(1.0 / _LOOP_TICK_HZ)
        current_time = time.time()
        dt = current_time - last_update
        last_update = current_time
        dt = min(max(dt, 0.0), 0.25)

        with state_lock:
            if not ragdoll_state["paused"] and dt > 0.0:
                if ragdoll_sim.has_launched():
                    ragdoll_sim.advance(dt * ragdoll_state["speed"])
            snapshot = ragdoll_sim.serialize_state()
            _latest_snapshot = snapshot
            publish_frame(snapshot)
