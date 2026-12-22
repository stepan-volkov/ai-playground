"""Position-based-dynamics ragdoll physics.

Pure standard-library engine: Verlet integration plus distance constraints,
anatomical joint angle limits, gravity, quadratic drag, ground collision with
restitution and surface friction. No external physics dependencies.

Velocities are represented implicitly via previous positions, so launching
sets the implicit velocity rather than mutating positions.
"""

import math

from simulations.ragdoll.backend.models import (
    BONES,
    DEFAULT_PRESET,
    DRAG_COEFFICIENT,
    GRAVITY,
    GROUND_FRICTION,
    GROUND_RESTITUTION,
    JOINT_ANGLE_LIMITS,
    NODE_MASSES,
    NODE_RADII,
    PRESET_ANGLE_MAX_DEG,
    PRESET_ANGLE_MIN_DEG,
    PRESET_POWER_MAX_MPS,
    PRESET_POWER_MIN_MPS,
    PRESET_SPIN_MAX_RADS,
    PRESET_SPIN_MIN_RADS,
    PHYSICS_DT,
    spawn_positions,
)

_ITERATIONS = 8
_MIN_BOUNCE_SPEED = 0.5
SETTLED_ENERGY_FLOOR = 0.5
SETTLED_HOLD_TIME = 0.5


class RagdollNode:
    __slots__ = ('name', 'x', 'y', 'px', 'py', 'r', 'mass')

    def __init__(self, name, x, y):
        self.name = name
        self.x = x
        self.y = y
        self.px = x
        self.py = y
        self.r = NODE_RADII[name]
        self.mass = NODE_MASSES[name]

    def velocity(self, dt):
        return ((self.x - self.px) / dt, (self.y - self.py) / dt)


def clamp_preset(preset):
    """Return a validated preset, raising ValueError on out-of-range values."""
    try:
        angle = float(preset['angle_deg'])
        power = float(preset['power_mps'])
        spin = float(preset['spin_rads'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            'Preset requires numeric angle_deg, power_mps and spin_rads'
        ) from exc
    if not (PRESET_ANGLE_MIN_DEG <= angle <= PRESET_ANGLE_MAX_DEG):
        raise ValueError('angle_deg out of range [10, 80]')
    if not (PRESET_POWER_MIN_MPS <= power <= PRESET_POWER_MAX_MPS):
        raise ValueError('power_mps out of range [5, 40]')
    if not (PRESET_SPIN_MIN_RADS <= spin <= PRESET_SPIN_MAX_RADS):
        raise ValueError('spin_rads out of range [-8, 8]')
    if not (
        math.isfinite(angle) and math.isfinite(power) and math.isfinite(spin)
    ):
        raise ValueError('Preset values must be finite')
    return {'angle_deg': angle, 'power_mps': power, 'spin_rads': spin}


def default_preset():
    return dict(DEFAULT_PRESET)


class RagdollPhysics:
    """Articulated ragdoll: Verlet integration and PBD constraints."""

    def __init__(self):
        self.reset()

    def reset(self):
        """Restore the standing spawn pose and clear telemetry."""
        positions = spawn_positions()
        self.nodes = {
            name: RagdollNode(name, x, y)
            for name, (x, y) in positions.items()
        }
        self.launched = False
        self.settled = False
        self.settled_timer = 0.0
        self.peak_impact_g = 0.0
        self.peak_impact_velocity = 0.0
        self.distance_traveled = 0.0
        self.max_height = 0.0
        self._last_cm = None

    def launch(self, preset):
        """Apply the launch impulse: launch velocity plus angular spin."""
        preset = clamp_preset(preset)
        self.launched = True
        self.settled = False
        self.settled_timer = 0.0
        self.peak_impact_g = 0.0
        self.peak_impact_velocity = 0.0
        self.distance_traveled = 0.0
        self.max_height = 0.0
        self._last_cm = None

        angle_rad = math.radians(preset['angle_deg'])
        launch_vx = math.cos(angle_rad) * preset['power_mps']
        launch_vy = math.sin(angle_rad) * preset['power_mps']
        spin = preset['spin_rads']
        cm_x, cm_y = self.center_of_mass()

        dt = PHYSICS_DT
        for node in self.nodes.values():
            rx = node.x - cm_x
            ry = node.y - cm_y
            vx = launch_vx + spin * (-ry)
            vy = launch_vy + spin * rx
            node.py = node.y - vy * dt
            node.px = node.x - vx * dt

    def center_of_mass(self):
        total = sum(node.mass for node in self.nodes.values())
        x = sum(node.mass * node.x for node in self.nodes.values()) / total
        y = sum(node.mass * node.y for node in self.nodes.values()) / total
        return x, y

    def kinetic_energy(self):
        total = 0.0
        for node in self.nodes.values():
            vx, vy = node.velocity(PHYSICS_DT)
            total += 0.5 * node.mass * (vx * vx + vy * vy)
        return total

    def cm_velocity(self):
        dt = PHYSICS_DT
        total = sum(node.mass for node in self.nodes.values())
        vx = sum(
            node.mass * (node.x - node.px) for node in self.nodes.values()
        ) / total / dt
        vy = sum(
            node.mass * (node.y - node.py) for node in self.nodes.values()
        ) / total / dt
        return vx, vy

    def cm_speed(self):
        vx, vy = self.cm_velocity()
        return math.hypot(vx, vy)

    def max_node_y(self):
        return max(node.y for node in self.nodes.values())

    def min_node_y(self):
        return min(node.y for node in self.nodes.values())

    def segment_angles(self):
        angles = {}
        for a, b, _length in BONES:
            na, nb = self.nodes[a], self.nodes[b]
            angles[(a, b)] = math.degrees(math.atan2(nb.y - na.y, nb.x - na.x))
        return angles

    def bone_lengths(self):
        lengths = {}
        for i, (a, b, _length) in enumerate(BONES):
            na, nb = self.nodes[a], self.nodes[b]
            lengths[i] = math.hypot(nb.x - na.x, nb.y - na.y)
        return lengths

    # ------------------------------------------------------------------
    # Internal steps
    # ------------------------------------------------------------------
    def _integrate(self, dt):
        for node in self.nodes.values():
            vx = (node.x - node.px) / dt
            vy = (node.y - node.py) / dt
            speed = math.hypot(vx, vy)
            drag = DRAG_COEFFICIENT * speed
            ax = -drag * vx
            ay = -GRAVITY - drag * vy
            vx += ax * dt
            vy += ay * dt
            node.px, node.py = node.x, node.y
            node.x += vx * dt
            node.y += vy * dt

    def _enforce_bones(self):
        for a, b, length in BONES:
            na, nb = self.nodes[a], self.nodes[b]
            dx = nb.x - na.x
            dy = nb.y - na.y
            dist = math.hypot(dx, dy)
            if dist < 1e-9:
                continue
            diff = (dist - length) / dist
            corr_x = dx * 0.5 * diff
            corr_y = dy * 0.5 * diff
            na.x += corr_x
            na.y += corr_y
            nb.x -= corr_x
            nb.y -= corr_y

    def _enforce_angles(self):
        for joint, parent, child, min_rad, max_rad in JOINT_ANGLE_LIMITS:
            j = self.nodes[joint]
            p = self.nodes[parent]
            c = self.nodes[child]
            ba_x = p.x - j.x
            ba_y = p.y - j.y
            ba_len = math.hypot(ba_x, ba_y)
            d_x = c.x - j.x
            d_y = c.y - j.y
            d_len = math.hypot(d_x, d_y)
            if ba_len < 1e-9 or d_len < 1e-9:
                continue
            ba_x /= ba_len
            ba_y /= ba_len
            cross = ba_x * (d_y / d_len) - ba_y * (d_x / d_len)
            dot = ba_x * (d_x / d_len) + ba_y * (d_y / d_len)
            signed = math.atan2(cross, dot)
            abs_ang = abs(signed)
            target = max(min_rad, min(max_rad, abs_ang))
            target_signed = (1.0 if signed >= 0.0 else -1.0) * target
            new_x = (
                ba_x * math.cos(target_signed) - ba_y * math.sin(target_signed)
            )
            new_y = (
                ba_x * math.sin(target_signed) + ba_y * math.cos(target_signed)
            )
            c.x = j.x + new_x * d_len
            c.y = j.y + new_y * d_len

    def _ground_collision(self, dt):
        for node in self.nodes.values():
            if node.y >= node.r:
                continue
            vy_impact = (node.y - node.py) / dt
            vx_impact = (node.x - node.px) / dt
            if vy_impact < 0.0:
                impact_speed = -vy_impact
                if impact_speed > self.peak_impact_velocity:
                    self.peak_impact_velocity = impact_speed
                    self.peak_impact_g = max(
                        self.peak_impact_g,
                        (1.0 + GROUND_RESTITUTION) * impact_speed / GRAVITY,
                    )
                friction_factor = math.exp(-GROUND_FRICTION * dt * 10.0)
                node.px = node.x - vx_impact * friction_factor * dt
                if impact_speed > _MIN_BOUNCE_SPEED:
                    node.py = node.r + GROUND_RESTITUTION * vy_impact * dt
                else:
                    node.py = node.r
                node.y = node.r
            else:
                node.y = node.r

    def step(self, dt=PHYSICS_DT):
        if not self.launched:
            return
        self._integrate(dt)
        for _ in range(_ITERATIONS):
            self._enforce_bones()
            self._enforce_angles()
        self._ground_collision(dt)

        cm_x, cm_y = self.center_of_mass()
        if self._last_cm is not None:
            self.distance_traveled += math.hypot(
                cm_x - self._last_cm[0], cm_y - self._last_cm[1]
            )
        self._last_cm = (cm_x, cm_y)
        self.max_height = max(self.max_height, self.max_node_y())

        if self.kinetic_energy() < SETTLED_ENERGY_FLOOR:
            self.settled_timer += dt
            self.settled = self.settled_timer >= SETTLED_HOLD_TIME
        else:
            self.settled_timer = 0.0
            self.settled = False

    def all_node_positions(self):
        return {name: (node.x, node.y) for name, node in self.nodes.items()}


def compute_preview_arc(
    preset, start_pos, gravity=GRAVITY, seconds=3.5, dt=0.05
):
    """Closed-form parabolic arc for the preview (pre-launch)."""
    preset = clamp_preset(preset)
    angle_rad = math.radians(preset['angle_deg'])
    vx = math.cos(angle_rad) * preset['power_mps']
    vy = math.sin(angle_rad) * preset['power_mps']
    points = []
    t = 0.0
    while t <= seconds:
        x = start_pos[0] + vx * t
        y = start_pos[1] + vy * t - 0.5 * gravity * t * t
        if y < 0.0:
            break
        points.append([round(x, 3), round(y, 3)])
        t += dt
    return points


def spawn_preview_start():
    """The launch preview arc start point (standing pose CM)."""
    cm_x, cm_y = RagdollPhysics().center_of_mass()
    return (cm_x, cm_y)
