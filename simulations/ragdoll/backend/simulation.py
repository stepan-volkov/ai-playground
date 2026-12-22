"""Ragdoll simulation manager: authoritative state, lifecycle, and loop.

All physics runs on the server at a fixed timestep (PHYSICS_DT). The loop
advances the simulation by ``wall_dt * speed`` per wall-clock tick,
accumulating into fixed sub-steps. The browser only renders this state.
"""

import threading
import time

from simulations.ragdoll.backend.models import (
    BONES,
    DEFAULT_PRESET,
    LAUNCHER_TOP_Y,
    LAUNCHER_X,
    PHYSICS_DT,
    SPAWN_Y,
)
from simulations.ragdoll.backend.physics import (
    RagdollPhysics,
    clamp_preset,
    compute_preview_arc,
    spawn_preview_start,
)

# Simulation state (authoritative, guarded by state_lock).
ragdoll_state = {
    'sim_time': 0.0,
    'paused': False,
    'speed': 1.0,
}

state_lock = threading.Lock()

# Bounds for the speed multiplier offered by the control API.
MIN_SPEED = 0.25
MAX_SPEED = 2.0


class RagdollSim:
    """Owns the physics instance, the preset, and per-launch telemetry."""

    def __init__(self, preset=None):
        self.physics = RagdollPhysics()
        raw = preset if preset is not None else dict(DEFAULT_PRESET)
        self.preset = clamp_preset(raw)
        self._accumulator = 0.0
        self.preview = self._compute_preview()

    def _compute_preview(self):
        if self.physics.launched:
            return []
        return compute_preview_arc(self.preset, spawn_preview_start())

    def set_preset(self, preset):
        self.preset = clamp_preset(preset)
        self.preview = self._compute_preview()
        return dict(self.preset)

    def launch(self):
        self.physics.launch(self.preset)
        self.preview = []
        self._accumulator = 0.0
        return dict(self.preset)

    def reset(self):
        self.physics.reset()
        self._accumulator = 0.0
        self.preview = self._compute_preview()

    def advance(self, scaled_dt):
        """Advance the physics by scaled_dt seconds of simulation time."""
        if ragdoll_state['paused']:
            return
        if not self.physics.launched or scaled_dt <= 0.0:
            return
        self._accumulator += scaled_dt
        steps = 0
        while self._accumulator >= PHYSICS_DT and steps < 10:
            self.physics.step(PHYSICS_DT)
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
        cm_x, cm_y = self.physics.center_of_mass()
        vel = self.physics.cm_velocity()
        return {
            'height': max(0.0, cm_y - SPAWN_Y),
            'max_height': self.physics.max_height,
            'speed': self.physics.cm_speed(),
            'kinetic_energy': self.physics.kinetic_energy(),
            'peak_impact_g': self.physics.peak_impact_g,
            'peak_impact_velocity': self.physics.peak_impact_velocity,
            'distance': self.physics.distance_traveled,
            'cm_x': cm_x,
            'cm_y': cm_y,
            'cm_vx': vel[0],
            'cm_vy': vel[1],
        }

    def serialize_state(self):
        physics = self.physics
        dt = PHYSICS_DT
        velocities = {}
        for name, node in physics.nodes.items():
            velocities[name] = {
                'x': (node.x - node.px) / dt,
                'y': (node.y - node.py) / dt,
            }
        nodes = [
            {
                'name': name,
                'x': node.x,
                'y': node.y,
                'vx': velocities[name]['x'],
                'vy': velocities[name]['y'],
                'r': node.r,
            }
            for name, node in physics.nodes.items()
        ]
        segments = [
            {
                'a': a,
                'b': b,
                'length': length,
                'angle_deg': physics.segment_angles()[(a, b)],
            }
            for a, b, length in BONES
        ]
        return {
            'sim_time': ragdoll_state['sim_time'],
            'paused': ragdoll_state['paused'],
            'speed': ragdoll_state['speed'],
            'launched': physics.launched,
            'settled': physics.settled,
            'preset': dict(self.preset),
            'preview': self.preview,
            'ground_y': 0.0,
            'launcher': {'x': LAUNCHER_X, 'top_y': LAUNCHER_TOP_Y},
            'nodes': nodes,
            'bonds': [
                {'a': a, 'b': b, 'length': length} for a, b, length in BONES
            ],
            'segments': segments,
            'telemetry': self.telemetry(),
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
            if not ragdoll_state['paused'] and dt > 0.0:
                # Clock only advances for an actual launched flight; the
                # pre-launch standing pose keeps sim_time at zero.
                if ragdoll_sim.has_launched():
                    scaled = dt * ragdoll_state['speed']
                    ragdoll_state['sim_time'] += scaled
                    ragdoll_sim.advance(scaled)

        time.sleep(1.0 / 60.0)
