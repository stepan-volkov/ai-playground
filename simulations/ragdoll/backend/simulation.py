"""Ragdoll simulation manager: authoritative state, lifecycle, and loop.

All physics runs on the server at a fixed timestep (PHYSICS_DT). The loop
advances the simulation by ``wall_dt * speed`` per wall-clock tick,
accumulating into fixed sub-steps. The browser only renders this state.
"""

import math
import threading
import time

from simulations.ragdoll.backend.models import (
    BONES,
    DEFAULT_PRESET,
    LAUNCHER_TOP_Y,
    LAUNCHER_X,
    PHYSICS_DT,
)
from simulations.ragdoll.backend.physics import Physics, clamp_preset

# Simulation state (authoritative, guarded by state_lock).
ragdoll_state = {
    "sim_time": 0.0,
    "paused": False,
    "speed": 1.0,
}

state_lock = threading.Lock()

# Bounds for the speed multiplier offered by the control API.
MIN_SPEED = 0.25
MAX_SPEED = 2.0

ARENA_NAME = "basic"
ARENA_DESCRIPTION = "1 basic arena: ground, launcher, ramp, distance markers"


class RagdollSim:
    """Owns the physics instance, the preset, per-launch telemetry."""

    def __init__(self, preset=None):
        self.physics = Physics()
        raw = preset if preset is not None else dict(DEFAULT_PRESET)
        self.preset = clamp_preset(raw)
        self._accumulator = 0.0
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

    def launch(self):
        launched = self.physics.launch()
        if not launched:
            return {"launched": False, "preset": dict(self.preset)}
        self.preview = []
        self._accumulator = 0.0
        return {"launched": True, "preset": dict(self.preset)}

    def reset(self):
        self.physics.reset()
        self._accumulator = 0.0
        self.preview = self._compute_preview()

    def advance(self, scaled_dt):
        """Advance the physics by scaled_dt seconds of simulation time."""
        if self.physics.launched is False:
            return
        if scaled_dt <= 0.0:
            return
        self._accumulator += scaled_dt
        steps = 0
        while self._accumulator >= PHYSICS_DT and steps < 10:
            self.physics.step()
            self._accumulator -= PHYSICS_DT
            steps += 1
        if self._accumulator >= PHYSICS_DT:
            # Drop accumulated remainder instead of spiraling into a backlog.
            self._accumulator = self._accumulator % PHYSICS_DT

    def has_launched(self):
        return self.physics.launched

    def settled(self):
        return self.physics.settled

    def telemetry(self):
        return self.physics.telemetry()

    # --------------------------------------------------------------
    # Serialization
    # --------------------------------------------------------------
    def _serialize_nodes(self):
        out = []
        for name, node in self.physics.nodes.items():
            vx, vy, vz = node.velocity(PHYSICS_DT)
            qx, qy, qz, qw = self.physics.limb_orientation(name)
            out.append(
                {
                    "name": name,
                    "x": node.x,
                    "y": node.y,
                    "z": node.z,
                    "vx": vx,
                    "vy": vy,
                    "vz": vz,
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
            d = math.sqrt(
                (pb.x - pa.x) ** 2 + (pb.y - pa.y) ** 2 + (pb.z - pa.z) ** 2
            )
            out.append(
                {
                    "a": a,
                    "b": b,
                    "length": length,
                    "current_length": d,
                }
            )
        return out

    def serialize_state(self):
        physics = self.physics
        nodes = self._serialize_nodes()
        segments = self._serialize_segments()
        arena = {
            "name": ARENA_NAME,
            "label": "Basic arena",
            "description": ARENA_DESCRIPTION,
            "colliders": len(physics.colliders),
        }
        return {
            "sim_time": ragdoll_state["sim_time"],
            "paused": ragdoll_state["paused"],
            "speed": ragdoll_state["speed"],
            "launched": physics.launched,
            "settled": physics.settled,
            "arena": arena,
            "preset": dict(self.preset),
            "preview": self.preview,
            "ground_y": 0.0,
            "launcher": {
                "x": LAUNCHER_X,
                "top_y": LAUNCHER_TOP_Y,
                "depth_z": 1.2,
                "width": 1.6,
            },
            "nodes": nodes,
            "bonds": [
                {"a": a, "b": b, "length": length} for a, b, length in BONES
            ],
            "segments": segments,
            "damage_report": physics.damage_report(),
            "telemetry": physics.telemetry(),
        }


# Shared simulation instance (module-level, created once per process).
ragdoll_sim = RagdollSim()


def simulation_loop():
    """Advance physics at the wall-clock rate, scaled by the speed."""
    last_update = time.time()

    while True:
        current_time = time.time()
        dt = current_time - last_update
        last_update = current_time
        dt = min(max(dt, 0.0), 0.25)

        with state_lock:
            if not ragdoll_state["paused"] and dt > 0.0:
                # Clock only advances for an actual launched flight; the
                # pre-launch standing pose keeps sim_time at zero.
                if ragdoll_sim.has_launched():
                    scaled = dt * ragdoll_state["speed"]
                    ragdoll_state["sim_time"] += scaled
                    ragdoll_sim.advance(scaled)

        time.sleep(1.0 / 60.0)
