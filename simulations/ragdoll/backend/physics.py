"""Position-based-dynamics ragdoll physics (V2).

Pure standard-library engine: Verlet integration plus distance constraints,
anatomical joint angle limits, soft-tissue spring damping, gravity, quadratic
drag, and multi-category collision handling:

- Capsule limb collision against the ground (via a static OBB), OBB ramps,
  staircases and elevated platforms with per-OBB friction/restitution.
- A kinematic rotating spinner/pendulum bar that transfers tangential
  velocity and angular impulse to struck limbs.
- Dynamic props (stackable crates, barrels) that collide with the ground,
  each other and the ragdoll.
- Breakable multi-segment wall panels with an impact-force threshold; a
  shattered panel spawns debris and slightly decelerates the ragdoll.

Damage tracking is cumulative per anatomical node and aggregated per zone;
the post-launch damage report is derived in ``damage_report()``.

Velocities are represented implicitly via previous positions, so launching
sets the implicit velocity rather than mutating positions.
"""

import math

from simulations.ragdoll.backend.arenas import (
    ARENA_ORDER,
    DEBRIS_COLORS,
    DEBRIS_LIFE_SECONDS,
    DEBRIS_SHARD_COUNT,
    get_arena,
)
from simulations.ragdoll.backend.models import (
    BONES,
    DAMAGE_ZONES,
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
    SOFT_TISSUE_DAMPING,
    BONE_COMPLIANCE,
    STRESS_BRUISED,
    STRESS_STRAINED,
    STRESS_FRACTURED,
    spawn_positions,
)

_ITERATIONS = 8
_MIN_BOUNCE_SPEED = 0.5
#: Minimum impact speed recorded as a damage-producing hit.
_MIN_RECORD_SPEED = 1.0
SETTLED_ENERGY_FLOOR = 0.5
SETTLED_HOLD_TIME = 0.5
#: Fraction of the impact normal velocity retained after a break.
SHATTER_DAMPING = 0.82
#: Minimum impact speed counted as "knocked" for props.
PROPS_KNOCKED_SPEED = 2.5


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


class Prop:
    """A dynamic rigid body: a rotating crate (OBB) or a spherical barrel."""

    __slots__ = (
        'type', 'id', 'x', 'y', 'vx', 'vy', 'angle', 'ang_vel',
        'w', 'h', 'radius', 'mass', 'friction', 'restitution', 'knocked',
    )

    def __init__(self, spec, prop_id):
        self.id = prop_id
        self.type = spec['type']
        self.angle = math.radians(spec.get('angle_deg', 0.0))
        self.ang_vel = 0.0
        self.friction = spec.get('friction', 0.7)
        self.restitution = spec.get('restitution', 0.35)
        self.knocked = False
        if self.type == 'barrel':
            self.radius = spec['radius']
            self.w = self.radius * 2.0
            self.h = self.radius * 2.0
            self.y = spec['y']
        else:
            self.w = spec['w']
            self.h = spec['h']
            self.radius = max(self.w, self.h) / 2.0
            self.y = spec['y']
        self.x = spec['x']
        self.vx = 0.0
        self.vy = 0.0
        self.mass = spec.get('mass', 5.0)

    @property
    def tag(self):
        return self.id

    @property
    def angle_deg(self):
        return math.degrees(self.angle)

    @angle_deg.setter
    def angle_deg(self, value):
        self.angle = math.radians(value)

    @property
    def angular_velocity(self):
        return self.ang_vel

    @angular_velocity.setter
    def angular_velocity(self, value):
        self.ang_vel = value

    def integrate(self, dt):
        self.vy -= GRAVITY * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.angle += self.ang_vel * dt

    def corners_world(self):
        cos_a = math.cos(self.angle)
        sin_a = math.sin(self.angle)
        hw = self.w / 2.0
        hh = self.h / 2.0
        points = []
        for lx, ly in ((hw, hh), (hw, -hh), (-hw, hh), (-hw, -hh)):
            points.append((self.x + lx * cos_a - ly * sin_a,
                           self.y + lx * sin_a + ly * cos_a))
        return points

    def sample_points(self):
        """Corners plus edge midpoints (world coordinates)."""
        cos_a = math.cos(self.angle)
        sin_a = math.sin(self.angle)
        hw = self.w / 2.0
        hh = self.h / 2.0
        local = [
            (hw, hh), (hw, -hh), (-hw, hh), (-hw, -hh),
            (hw, 0.0), (-hw, 0.0), (0.0, hh), (0.0, -hh),
        ]
        return [(self.x + lx * cos_a - ly * sin_a,
                 self.y + lx * sin_a + ly * cos_a) for lx, ly in local]


class Debris:
    """A single shattered wall shard (purely visual, no physics)."""

    __slots__ = ('x', 'y', 'vx', 'vy', 'angle', 'ang_vel', 'w', 'h',
                 'life', 'max_life', 'color')

    def __init__(self, x, y, vx, vy, angle, ang_vel, w, h, life, color):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.angle = angle
        self.ang_vel = ang_vel
        self.w = w
        self.h = h
        self.life = life
        self.max_life = life
        self.color = color

    def alpha(self):
        return max(0.0, self.life / self.max_life)

    @property
    def age(self):
        return self.max_life - self.life

    def integrate(self, dt):
        self.vy -= GRAVITY * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.angle += self.ang_vel * dt
        self.life -= dt


class Spinner:
    """A kinematic rotating beam (motorized pendulum bar)."""

    __slots__ = ('id', 'pivot_x', 'pivot_y', 'length', 'radius', 'omega', 'angle')

    def __init__(self, spec, spinner_id):
        self.id = spinner_id
        self.pivot_x = spec['pivot_x']
        self.pivot_y = spec['pivot_y']
        self.length = spec['length']
        self.radius = spec['radius']
        self.omega = spec['omega']
        self.angle = spec.get('angle', 0.0)

    @property
    def pivot(self):
        return (self.pivot_x, self.pivot_y)

    def tip(self):
        return (
            self.pivot_x + math.cos(self.angle) * self.length,
            self.pivot_y + math.sin(self.angle) * self.length,
        )

    def step(self, dt):
        self.angle += self.omega * dt

    def surface_velocity_at(self, x, y):
        # Tangential velocity of the beam surface at (x, y): omega x r.
        rx = x - self.pivot_x
        ry = y - self.pivot_y
        return (-self.omega * ry, self.omega * rx)



def _normalize_angle(angle):
    """Wrap an angle to [-pi, pi)."""
    while angle >= math.pi:
        angle -= 2.0 * math.pi
    while angle < -math.pi:
        angle += 2.0 * math.pi
    return angle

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
    if not (
        PRESET_ANGLE_MIN_DEG <= angle <= PRESET_ANGLE_MAX_DEG
        and PRESET_POWER_MIN_MPS <= power <= PRESET_POWER_MAX_MPS
        and PRESET_SPIN_MIN_RADS <= spin <= PRESET_SPIN_MAX_RADS
    ):
        raise ValueError(
            'Preset out of range: angle [10, 80] deg, power [5, 40] m/s, spin [-8, 8] rad/s'
        )
    if not (math.isfinite(angle) and math.isfinite(power) and math.isfinite(spin)):
        raise ValueError('Preset values must be finite')
    return {'angle_deg': angle, 'power_mps': power, 'spin_rads': spin}


def default_preset():
    return dict(DEFAULT_PRESET)


def classify_stress(stress):
    """Map accumulated structural stress to a condition label."""
    if stress < STRESS_BRUISED:
        return 'Uninjured'
    if stress < STRESS_STRAINED:
        return 'Bruised'
    if stress < STRESS_FRACTURED:
        return 'Sprained / Strained'
    return 'Fractured'


def condition_level(condition):
    return {'Uninjured': 0, 'Bruised': 1,
            'Sprained / Strained': 2, 'Fractured': 3}[condition]




def _clamp(value, low, high):
    return max(low, min(high, value))


def _bone_samples(a, b, radius):
    """Points along the bone segment dense enough to bound a capsule."""
    dx = b.x - a.x
    dy = b.y - a.y
    length = math.hypot(dx, dy)
    n = max(3, int(length / max(radius * 0.8, 0.05)) + 2)
    points = []
    for i in range(n):
        t = i / (n - 1)
        points.append((a.x + dx * t, a.y + dy * t))
    return points


def _closest_obb_hit(obb, px, py, radius):
    """Circle-vs-OBB overlap test. Returns dict(normal, pen, point) or None."""
    cos_a = math.cos(math.radians(obb['angle_deg']))
    sin_a = math.sin(math.radians(obb['angle_deg']))
    hw = obb['w'] / 2.0
    hh = obb['h'] / 2.0
    dx = px - obb['x']
    dy = py - obb['y']
    lx = dx * cos_a + dy * sin_a
    ly = -dx * sin_a + dy * cos_a
    cx = _clamp(lx, -hw, hw)
    cy = _clamp(ly, -hh, hh)
    ddx = lx - cx
    ddy = ly - cy
    d = math.hypot(ddx, ddy)
    if d > 0.0:
        pen = radius - d
        if pen <= 0.0:
            return None
        n_lx = ddx / d
        n_ly = ddy / d
    else:
        # Sample centre inside the box: push along the least-exit axis.
        exit_x = hw - abs(lx)
        exit_y = hh - abs(ly)
        if exit_x < exit_y:
            pen = radius + exit_x
            n_lx = 1.0 if lx >= 0.0 else -1.0
            n_ly = 0.0
        else:
            pen = radius + exit_y
            n_lx = 0.0
            n_ly = 1.0 if ly >= 0.0 else -1.0
    nlen = math.hypot(n_lx, n_ly)
    n_lx /= nlen
    n_ly /= nlen
    return {
        'normal': (n_lx * cos_a - n_ly * sin_a, n_lx * sin_a + n_ly * cos_a),
        'pen': pen,
    }


def _obb_world_from_local(obb, lx, ly):
    cos_a = math.cos(math.radians(obb['angle_deg']))
    sin_a = math.sin(math.radians(obb['angle_deg']))
    return (
        obb['x'] + lx * cos_a - ly * sin_a,
        obb['y'] + lx * sin_a + ly * cos_a,
    )


def _aabb_corners(x, y, w, h):
    return [(x - w / 2, y - h / 2), (x + w / 2, y - h / 2),
            (x - w / 2, y + h / 2), (x + w / 2, y + h / 2)]


def _project_corners(corners, axis):
    values = [cx * axis[0] + cy * axis[1] for cx, cy in corners]
    return min(values), max(values)


def _sat_overlap(a, b):
    """Separating-axis test for two OBBs.

    Returns (normal, penetration) separating a from b (normal points from a
    toward b), or None if they do not overlap.
    """
    cos_a = math.cos(math.radians(a['angle_deg']))
    sin_a = math.sin(math.radians(a['angle_deg']))
    cos_b = math.cos(math.radians(b['angle_deg']))
    sin_b = math.sin(math.radians(b['angle_deg']))
    axes = [
        (cos_a, sin_a), (-sin_a, cos_a),
        (cos_b, sin_b), (-sin_b, cos_b),
    ]
    corners_a = _aabb_corners(a['x'], a['y'], a['w'], a['h']) if a['angle_deg'] == 0.0 else None
    if corners_a is None:
        corners_a = []
        hw = a['w'] / 2.0
        hh = a['h'] / 2.0
        for lx, ly in ((hw, hh), (hw, -hh), (-hw, hh), (-hw, -hh)):
            corners_a.append(_obb_world_from_local(a, lx, ly))
    corners_b = _aabb_corners(b['x'], b['y'], b['w'], b['h']) if b['angle_deg'] == 0.0 else None
    if corners_b is None:
        corners_b = []
        hw = b['w'] / 2.0
        hh = b['h'] / 2.0
        for lx, ly in ((hw, hh), (hw, -hh), (-hw, hh), (-hw, -hh)):
            corners_b.append(_obb_world_from_local(b, lx, ly))
    best = None
    for axis in axes:
        a_min, a_max = _project_corners(corners_a, axis)
        b_min, b_max = _project_corners(corners_b, axis)
        overlap = min(a_max, b_max) - max(a_min, b_min)
        if overlap <= 0.0:
            return None
        if best is None or overlap < best[1]:
            best = (axis, overlap)
    axis, pen = best
    # Orient the axis so it points from a toward b.
    center_delta = (b['x'] - a['x'], b['y'] - a['y'])
    if center_delta[0] * axis[0] + center_delta[1] * axis[1] < 0.0:
        axis = (-axis[0], -axis[1])
    return (axis, pen)


def _segment_nearest_point(p, a, b):
    """Closest point on segment a->b to p, plus squared distance."""
    ab_x = b[0] - a[0]
    ab_y = b[1] - a[1]
    length_sq = ab_x * ab_x + ab_y * ab_y
    if length_sq < 1e-12:
        d = math.hypot(p[0] - a[0], p[1] - a[1])
        return (a[0], a[1]), d
    t = ((p[0] - a[0]) * ab_x + (p[1] - a[1]) * ab_y) / length_sq
    t = _clamp(t, 0.0, 1.0)
    cx = a[0] + ab_x * t
    cy = a[1] + ab_y * t
    return (cx, cy), math.hypot(p[0] - cx, p[1] - cy)


_GROUND_OBB = {'x': 0.0, 'y': -2.0, 'w': 400.0, 'h': 4.0, 'angle_deg': 0.0,
               'friction': GROUND_FRICTION, 'restitution': GROUND_RESTITUTION}


class RagdollPhysics:
    """Articulated V2 ragdoll with arena obstacles, props and damage tracking."""

    def __init__(self, arena_name=None):
        self.arena_name = arena_name or 'staircase-ramp'
        self._validate_arena_name(self.arena_name)
        self.reset()

    # ------------------------------------------------------------------
    # Setup / lifecycle
    # ------------------------------------------------------------------
    def _validate_arena_name(self, arena_name):
        if arena_name not in ARENA_ORDER:
            raise ValueError(
                f'Unknown arena: {arena_name!r}. Available: {ARENA_ORDER}'
            )

    def set_arena(self, arena_name):
        """Switch to a different arena preset, resetting everything."""
        self._validate_arena_name(arena_name)
        self.arena_name = arena_name
        self.reset()
        return self.arena_name

    def reset(self):
        """Restore the standing spawn pose, clear telemetry and re-create props."""
        self.arena = get_arena(self.arena_name)
        self._init_obstacles()

        positions = spawn_positions()
        self.nodes = {
            name: RagdollNode(name, x, y) for name, (x, y) in positions.items()
        }
        self.launched = False
        self.settled = False
        self.settled_timer = 0.0
        self.peak_impact_g = 0.0
        self.peak_impact_velocity = 0.0
        self.distance_traveled = 0.0
        self.max_height = 0.0
        self._last_cm = None
        self._knocked_tags = set()
        self.damage = {
            name: {'impulse': 0.0, 'peak_g': 0.0, 'flash': 0.0, 'hits': 0}
            for name in self.nodes
        }
        self.stats = {
            'impacts': 0,
            'obstacles_smashed': 0,
            'panels_fractured': 0,
            'props_knocked': 0,
            'spinner_hits': 0,
        }

    def _init_obstacles(self):
        """(Re)construct obstacles from the current arena definition."""
        arena = self.arena
        # Dynamic props — y is set so the body rests on the ground.
        self.props = []
        for i, spec in enumerate(arena['props']):
            spec = dict(spec)
            if spec['type'] == 'barrel':
                spec['y'] = spec['radius']
            else:
                angle = math.radians(spec.get('angle_deg', 0.0))
                spec['y'] = (spec['w'] / 2.0) * abs(math.sin(angle)) + (spec['h'] / 2.0) * abs(math.cos(angle)) + 0.02
            prop = Prop(spec, f'prop-{i}')
            self.props.append(prop)
        # Spinners.
        self.spinners = [Spinner(spec, f'spinner-{i}') for i, spec in enumerate(arena['spinner'])]
        # Breakable walls: expand into panel OBBs.
        self.walls = []
        for wall_idx, wall in enumerate(arena['walls']):
            cols = wall['cols']
            rows = wall['rows']
            width = wall['width']
            height = wall['height']
            panel_w = width / cols
            panel_h = height / rows
            panels = []
            for row in range(rows):
                for col in range(cols):
                    px = wall['x'] - width / 2.0 + panel_w * (col + 0.5)
                    py = wall['y'] + panel_h * (row + 0.5)
                    panels.append({
                        'id': f'wall-{wall_idx}-panel-{row * cols + col}',
                        'wall_id': f'wall-{wall_idx}',
                        'col': col,
                        'row': row,
                        'x': px,
                        'y': py,
                        'w': panel_w - 0.02,
                        'h': panel_h - 0.02,
                        'angle_deg': 0.0,
                        'broken': False,
                        'material': wall['material'],
                    })
            self.walls.append({
                'id': f'wall-{wall_idx}',
                'x': wall['x'],
                'y': wall['y'],
                'width': width,
                'height': height,
                'threshold': wall['threshold'],
                'material': wall['material'],
                'panels': panels,
                'panels_remaining': len(panels),
            })
        self.debris = []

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
        for d in self.damage.values():
            d['impulse'] = 0.0
            d['peak_g'] = 0.0
            d['flash'] = 0.0
            d['hits'] = 0
        for key, value in self.stats.items():
            if isinstance(value, (int, float)):
                self.stats[key] = 0
        self._knocked_tags.clear()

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

    # ------------------------------------------------------------------
    # Telemetry helpers
    # ------------------------------------------------------------------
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

    def damage_stress(self, name):
        """Per-node normalized structural stress (accumulated impulse)."""
        node = self.nodes[name]
        d = self.damage[name]
        return d['impulse'] / (5.0 + node.mass)

    def node_damage_level(self, name):
        stress = self.damage_stress(name)
        return condition_level(classify_stress(stress))

    def zones_damage(self):
        zones = []
        for zone_name, node_names in DAMAGE_ZONES.items():
            impulse = sum(self.damage[n]['impulse'] for n in node_names)
            peak_g = max(self.damage[n]['peak_g'] for n in node_names)
            stress_avg = sum(self.damage_stress(n) for n in node_names) / len(node_names)
            condition = classify_stress(stress_avg)
            zones.append({
                'zone': zone_name,
                'condition': condition,
                'score': stress_avg,
                'impulse': impulse,
                'peak_g': peak_g,
                'nodes': len(node_names),
                'level': condition_level(condition),
            })
        return zones

    def damage_report(self):
        zones = self.zones_damage()
        per_limb = []
        total_score = 0.0
        peak_g = self.peak_impact_g
        for zone in zones:
            concern = zone['condition'] != 'Uninjured'
            total_score += zone['score']
            per_limb.append({
                'zone': zone['zone'],
                'condition': zone['condition'],
                'score': zone['score'],
                'impulse': zone['impulse'],
                'peak_g': zone['peak_g'],
                'nodes': zone['nodes'],
                'level': zone['level'],
                'injured': concern,
            })
        return {
            'total_score': total_score,
            'peak_g': peak_g,
            'distance': self.distance_traveled,
            'obstacles_smashed': self.stats['obstacles_smashed'],
            'settled': self.settled,
            'launched': self.launched,
            'per_limb': per_limb,
            'conditions': {z['zone']: z['condition'] for z in per_limb},
        }

    def all_node_positions(self):
        return {name: (node.x, node.y) for name, node in self.nodes.items()}


    # ------------------------------------------------------------------
    # Integration
    # ------------------------------------------------------------------
    def _integrate(self, dt):
        """Compute velocities and integrate; apply soft-tissue damping after."""
        for node in self.nodes.values():
            vx = (node.x - node.px) / dt
            vy = (node.y - node.py) / dt
            vx *= (1.0 - DRAG_COEFFICIENT * dt)
            vy *= (1.0 - DRAG_COEFFICIENT * dt)
            vy -= GRAVITY * dt
            new_x = node.x + vx * dt
            new_y = node.y + vy * dt
            node.px = node.x
            node.py = node.y
            node.x = new_x
            node.y = new_y
        self._apply_soft_tissue_damping(dt)

    def _apply_soft_tissue_damping(self, dt):
        """Extra damping on relative bone-axis velocities (soft tissue)."""
        for a, b, _length in BONES:
            na = self.nodes[a]
            nb = self.nodes[b]
            ax, ay = nb.x - na.x, nb.y - na.y
            length = math.hypot(ax, ay)
            if length < 1e-9:
                continue
            ux, uy = ax / length, ay / length
            va = na.velocity(dt)
            vb = nb.velocity(dt)
            rel = (vb[0] - va[0]) * ux + (vb[1] - va[1]) * uy
            if abs(rel) < 1e-9:
                continue
            damped = rel * SOFT_TISSUE_DAMPING * dt
            total = na.mass + nb.mass
            na.px += damped * (nb.mass / total) * dt
            na.py += damped * (nb.mass / total) * dt
            nb.px -= damped * (na.mass / total) * dt
            nb.py -= damped * (na.mass / total) * dt

    # ------------------------------------------------------------------
    # Constraint solving
    # ------------------------------------------------------------------
    def _enforce_bones(self):
        for a, b, rest_length in BONES:
            na = self.nodes[a]
            nb = self.nodes[b]
            dx = nb.x - na.x
            dy = nb.y - na.y
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            diff = (length - rest_length) / length
            total = na.mass + nb.mass
            correction_ax = dx * diff * BONE_COMPLIANCE * (nb.mass / total)
            correction_ay = dy * diff * BONE_COMPLIANCE * (nb.mass / total)
            correction_bx = -dx * diff * BONE_COMPLIANCE * (na.mass / total)
            correction_by = -dy * diff * BONE_COMPLIANCE * (na.mass / total)
            na.x += correction_ax
            na.y += correction_ay
            nb.x += correction_bx
            nb.y += correction_by

    def _enforce_angles(self):
        for parent, child, reference, min_angle, max_angle in JOINT_ANGLE_LIMITS:
            pa = self.nodes[parent]
            pb = self.nodes[child]
            pr = self.nodes[reference]
            v1x = pb.x - pa.x
            v1y = pb.y - pa.y
            v2x = pr.x - pa.x
            v2y = pr.y - pa.y
            len1 = math.hypot(v1x, v1y)
            len2 = math.hypot(v2x, v2y)
            if len1 < 1e-9 or len2 < 1e-9:
                continue
            v1u_x = v1x / len1
            v1u_y = v1y / len1
            v2u_x = v2x / len2
            v2u_y = v2y / len2
            cos_angle = _clamp(v1u_x * v2u_x + v1u_y * v2u_y, -1.0, 1.0)
            angle = math.acos(cos_angle)
            if angle < min_angle or angle > max_angle:
                target = _clamp(angle, min_angle, max_angle)
                if abs(angle - target) < 1e-3:
                    continue
                ref_angle = math.atan2(v2u_y, v2u_x)
                child_angle = math.atan2(v1u_y, v1u_x)
                # Both directions that sit exactly `target` away from the
                # reference; pick the one closer to the current child.
                d_plus = abs(_normalize_angle(ref_angle + target - child_angle))
                d_minus = abs(_normalize_angle(ref_angle - target - child_angle))
                target_dir = ref_angle + target if d_plus <= d_minus else ref_angle - target
                # Rotate the child along its fixed bond-length circle.
                signed_delta = _normalize_angle(target_dir - child_angle)
                new_angle = child_angle + signed_delta
                pb.x = pa.x + math.cos(new_angle) * len1
                pb.y = pa.y + math.sin(new_angle) * len1

    # ------------------------------------------------------------------
    # Collisions
    # ------------------------------------------------------------------
    def _capsule_collision_obb(self, a, b, obb, is_ground=False):
        """Resolve bone capsule vs an OBB. Returns max impact speed."""
        na = self.nodes[a]
        nb = self.nodes[b]
        radius = max(NODE_RADII[a], NODE_RADII[b])
        avx, avy = (na.x - na.px) / PHYSICS_DT, (na.y - na.py) / PHYSICS_DT
        bvx, bviy = (nb.x - nb.px) / PHYSICS_DT, (nb.y - nb.py) / PHYSICS_DT
        rest_s = obb.get('restitution', GROUND_RESTITUTION if is_ground else 0.0)
        friction_s = obb.get('friction', GROUND_FRICTION if is_ground else 1.0)

        best = None
        best_px = best_py = None
        for px, py in _bone_samples(na, nb, radius):
            hit = _closest_obb_hit(obb, px, py, radius)
            if hit is None:
                continue
            if best is None or hit['pen'] > best['pen']:
                best, best_px, best_py = hit, px, py
        if best is None:
            return 0.0
        nx, ny = best['normal']
        pen = best['pen']

        t = self._bone_param(a, b, best_px, best_py)
        ivx = (1.0 - t) * avx + t * bvx
        ivy = (1.0 - t) * avy + t * bviy
        vn = ivx * nx + ivy * ny
        impact = max(0.0, -vn)
        max_impact = impact
        restitution = min(1.0, rest_s) if impact > _MIN_BOUNCE_SPEED else 0.0
        tx, ty = -ny, nx
        vt = (ivx * tx + ivy * ty) * math.exp(-friction_s * PHYSICS_DT * 10.0)
        nvx = (-vn * restitution) * nx + vt * tx
        nvy = (-vn * restitution) * ny + vt * ty

        # Push the whole capsule out by the deepest penetration.
        na.x += nx * pen
        na.y += ny * pen
        nb.x += nx * pen
        nb.y += ny * pen
        na.px = na.x - nvx * PHYSICS_DT
        na.py = na.y - nvy * PHYSICS_DT
        nb.px = nb.x - nvx * PHYSICS_DT
        nb.py = nb.y - nvy * PHYSICS_DT
        if max_impact >= _MIN_RECORD_SPEED:
            self._record_bone_impact(
                a, b, max_impact, max_impact * (na.mass + nb.mass)
            )
        return max_impact

    def _bone_param(self, a, b, px, py):
        """Interpolation parameter of a sample point along the bone."""
        na = self.nodes[a]
        nb = self.nodes[b]
        dx = nb.x - na.x
        dy = nb.y - na.y
        length_sq = dx * dx + dy * dy
        if length_sq < 1e-12:
            return 0.5
        return _clamp(((px - na.x) * dx + (py - na.y) * dy) / length_sq, 0.0, 1.0)

    def _record_bone_impact(self, a, b, impact_speed, total_impulse):
        """Record an impact event for both endpoints + zones."""
        self.stats['impacts'] += 1
        peak_g = (1.0 + 0.35) * impact_speed / GRAVITY
        for node_name, mass in ((a, self.nodes[a].mass), (b, self.nodes[b].mass)):
            d = self.damage[node_name]
            d['impulse'] += total_impulse / 2.0
            d['peak_g'] = max(d['peak_g'], peak_g)
            d['flash'] = min(1.0, d['flash'] + 0.75)
            d['hits'] += 1
        self.peak_impact_g = max(self.peak_impact_g, peak_g)
        self.peak_impact_velocity = max(self.peak_impact_velocity, impact_speed)

    def _check_ground_and_obb(self):
        """Ground + obstacle ramps/steps/platforms."""
        for a, b, _length in BONES:
            self._capsule_collision_obb(a, b, _GROUND_OBB, is_ground=True)
            for obb in self.arena['obbs']:
                self._capsule_collision_obb(a, b, obb)

    def _wall_collisions(self):
        """Breakable wall panels: fracture on hard impact."""
        for wall in self.walls:
            if wall['panels_remaining'] <= 0:
                continue
            for panel in wall['panels']:
                if panel['broken']:
                    continue
                obb = dict(panel)
                obb['restitution'] = 0.0
                obb['friction'] = 2.0
                for a, b, _length in BONES:
                    impact = self._capsule_collision_obb(a, b, obb)
                    if impact >= wall['threshold']:
                        self._fracture_panel(wall, panel, impact)
                        break
                    # Non-fracture contact still pushes the ragdoll out (handled
                    # inside the helper); impact recorded for damage either way.

    def _fracture_panel(self, wall, panel, impact_speed):
        """Fracture one panel: spawn debris and decelerate the ragdoll."""
        panel['broken'] = True
        wall['panels_remaining'] -= 1
        self.stats['obstacles_smashed'] += 1
        self.stats['panels_fractured'] += 1
        # Slight deceleration of the ragdoll (momentum conservation approximation).
        damp = SHATTER_DAMPING
        for node in self.nodes.values():
            vx = (node.x - node.px) / PHYSICS_DT
            vy = (node.y - node.py) / PHYSICS_DT
            node.px = node.x - vx * damp * PHYSICS_DT
            node.py = node.y - vy * damp * PHYSICS_DT
        # Spawn flying debris shards toward the ragdoll side.
        for i in range(DEBRIS_SHARD_COUNT):
            vx = (i - (DEBRIS_SHARD_COUNT - 1) / 2.0) * 1.6
            vy = 3.2 + (i % 3) * 0.9
            spin = (1 if i % 2 == 0 else -1) * (3.0 + i * 0.7)
            material = wall['material']
            color = DEBRIS_COLORS[material][i % len(DEBRIS_COLORS[material])]
            self.debris.append(Debris(
                panel['x'], panel['y'],
                vx, vy, 0.0, spin,
                panel['w'] * (0.35 + 0.1 * (i % 3)),
                panel['h'] * (0.4 + 0.1 * (i % 2)),
                DEBRIS_LIFE_SECONDS,
                color,
            ))

    def _spinner_collisions(self):
        """Motorized rotating bar: tangential velocity transfer to limbs."""
        for spinner in self.spinners:
            if spinner.length <= 0.0:
                continue
            pivot_x, pivot_y = spinner.pivot
            tip_x, tip_y = spinner.tip()
            for a, b, _length in BONES:
                na = self.nodes[a]
                nb = self.nodes[b]
                radius = max(NODE_RADII[a], NODE_RADII[b]) + spinner.radius
                best = None
                for px, py in _bone_samples(na, nb, max(NODE_RADII[a], NODE_RADII[b])):
                    (qx, qy), dist = _segment_nearest_point(
                        (px, py), (pivot_x, pivot_y), (tip_x, tip_y)
                    )
                    if dist > radius:
                        continue
                    v_surface_x = -spinner.omega * (qy - pivot_y)
                    v_surface_y = spinner.omega * (qx - pivot_x)
                    t = self._bone_param(a, b, px, py)
                    ivx = (1.0 - t) * na.velocity(PHYSICS_DT)[0] + t * nb.velocity(PHYSICS_DT)[0]
                    ivy = (1.0 - t) * na.velocity(PHYSICS_DT)[1] + t * nb.velocity(PHYSICS_DT)[1]
                    speed = math.hypot(ivx - v_surface_x, ivy - v_surface_y)
                    if best is None or speed > best['speed']:
                        best = {
                            'qx': qx, 'qy': qy, 'px': px, 'py': py, 'dist': dist,
                            'v_surface_x': v_surface_x, 'v_surface_y': v_surface_y,
                            'ivx': ivx, 'ivy': ivy, 'speed': speed,
                        }
                if best is None or best['speed'] <= 0.5:
                    continue

                self.stats['spinner_hits'] += 1
                impact_g = best['speed'] / GRAVITY
                if best['speed'] >= _MIN_RECORD_SPEED:
                    for node in (na, nb):
                        d = self.damage[node.name]
                        d['impulse'] += best['speed'] * node.mass * 0.5
                        d['peak_g'] = max(d['peak_g'], impact_g)
                        d['flash'] = min(1.0, d['flash'] + 0.6)
                        d['hits'] += 1
                    self.peak_impact_g = max(self.peak_impact_g, impact_g)

                # Push the bone out of the beam's path.
                dpx = best['px'] - best['qx']
                dpy = best['py'] - best['qy']
                dlen = math.hypot(dpx, dpy)
                if dlen < 1e-9:
                    dpx = -spinner.omega * (best['qy'] - pivot_y)
                    dpy = spinner.omega * (best['qx'] - pivot_x)
                    dlen = math.hypot(dpx, dpy)
                if dlen < 1e-9:
                    dpx, dpy, dlen = 0.0, 1.0, 1.0
                dpx /= dlen
                dpy /= dlen
                pen = radius - best['dist'] + 0.01
                for node in (na, nb):
                    node.x += dpx * pen
                    node.y += dpy * pen
                    node.px = node.x - (best['v_surface_x'] + (best['ivx'] - best['v_surface_x']) * 0.5) * PHYSICS_DT
                    node.py = node.y - (best['v_surface_y'] + (best['ivy'] - best['v_surface_y']) * 0.5) * PHYSICS_DT

    def _step_props(self, dt):
        """Integrate dynamic props; ground collision with bounce/knock."""
        if not self.launched:
            return
        for prop in self.props:
            prop.integrate(dt)
            # Ground collision via samples.
            samples = prop.sample_points()
            for sx, sy in samples:
                if sy < 0.0:
                    pen = -sy
                    impact_y = -prop.vy
                    if prop.type == 'barrel':
                        bounce = 0.55
                    else:
                        bounce = 0.25
                    prop.vy = -prop.vy * bounce if prop.vy < 0.0 else prop.vy
                    prop.y += pen
                    prop.vx *= 0.85
                    prop.angular_velocity *= 0.9
                    if impact_y > PROPS_KNOCKED_SPEED:
                        if prop.tag not in self._knocked_tags:
                            self._knocked_tags.add(prop.tag)
                            prop.knocked = True
                            self.stats['obstacles_smashed'] += 1
                            self.stats['props_knocked'] += 1
                    break
            # Prop-vs-prop collision.
            for other in self.props:
                if other is prop:
                    continue
                self._prop_vs_prop(prop, other, dt)

    def _prop_vs_prop(self, a, b, dt):
        if a.type == 'barrel' and b.type == 'barrel':
            # Circle-circle.
            dx = b.x - a.x
            dy = b.y - a.y
            dist = math.hypot(dx, dy)
            min_dist = a.radius + b.radius
            if dist < min_dist and dist > 1e-9:
                nx = dx / dist
                ny = dy / dist
                pen = min_dist - dist
                total = a.mass + b.mass
                a.x -= nx * pen * (b.mass / total)
                a.y -= ny * pen * (b.mass / total)
                b.x += nx * pen * (a.mass / total)
                b.y += ny * pen * (a.mass / total)
                rv_x = b.vx - a.vx
                rv_y = b.vy - a.vy
                rel_vn = rv_x * nx + rv_y * ny
                if rel_vn < 0.0:
                    e = 0.4
                    impulse = -(1.0 + e) * rel_vn / (1.0 / a.mass + 1.0 / b.mass)
                    a.vx -= impulse * nx / a.mass
                    a.vy -= impulse * ny / a.mass
                    b.vx += impulse * nx / b.mass
                    b.vy += impulse * ny / b.mass
                    a.angular_velocity *= 0.9
                    b.angular_velocity *= 0.9
        elif a.type == 'barrel' and b.type == 'crate' or a.type == 'crate' and b.type == 'barrel':
            # Circle vs OBB (treat crate as OBB).
            circle = a if a.type == 'barrel' else b
            rect = b if a.type == 'barrel' else a
            cos_r = math.cos(math.radians(rect.angle_deg))
            sin_r = math.sin(math.radians(rect.angle_deg))
            dx = circle.x - rect.x
            dy = circle.y - rect.y
            lx = dx * cos_r + dy * sin_r
            ly = -dx * sin_r + dy * cos_r
            hw = rect.w / 2.0
            hh = rect.h / 2.0
            cx = _clamp(lx, -hw, hw)
            cy = _clamp(ly, -hh, hh)
            ddx = lx - cx
            ddy = ly - cy
            d = math.hypot(ddx, ddy)
            if d < circle.radius:
                pen = circle.radius - d
                if d < 1e-9:
                    # Circle centre inside the box: resolve along the least axis.
                    exit_x = hw - abs(lx)
                    exit_y = hh - abs(ly)
                    if exit_x < exit_y:
                        nx = 1.0 if lx >= 0.0 else -1.0
                        ny = 0.0
                        pen = circle.radius + exit_x
                    else:
                        nx = 0.0
                        ny = 1.0 if ly >= 0.0 else -1.0
                        pen = circle.radius + exit_y
                else:
                    nx = ddx / d
                    ny = ddy / d
                # World-space normal.
                nwx = nx * cos_r - ny * sin_r
                nwy = nx * sin_r + ny * cos_r
                total = circle.mass + rect.mass
                circle.x += nwx * pen * (rect.mass / total)
                circle.y += nwy * pen * (rect.mass / total)
                rect.x -= nwx * pen * (circle.mass / total)
                rect.y -= nwy * pen * (circle.mass / total)
                rv_x = circle.vx - rect.vx
                rv_y = circle.vy - rect.vy
                rel_vn = rv_x * nwx + rv_y * nwy
                if rel_vn < 0.0:
                    e = 0.4
                    impulse = -(1.0 + e) * rel_vn / (1.0 / circle.mass + 1.0 / rect.mass)
                    circle.vx += impulse * nwx / circle.mass
                    circle.vy += impulse * nwy / circle.mass
                    rect.vx -= impulse * nwx / rect.mass
                    rect.vy -= impulse * nwy / rect.mass
        else:
            # Two crates: SAT.
            obb_a = {'x': a.x, 'y': a.y, 'w': a.w, 'h': a.h, 'angle_deg': a.angle_deg}
            obb_b = {'x': b.x, 'y': b.y, 'w': b.w, 'h': b.h, 'angle_deg': b.angle_deg}
            result = _sat_overlap(obb_a, obb_b)
            if result is not None:
                axis, pen = result
                total = a.mass + b.mass
                a.x -= axis[0] * pen * (b.mass / total)
                a.y -= axis[1] * pen * (b.mass / total)
                b.x += axis[0] * pen * (a.mass / total)
                b.y += axis[1] * pen * (a.mass / total)
                rv_x = b.vx - a.vx
                rv_y = b.vy - a.vy
                rel_vn = rv_x * axis[0] + rv_y * axis[1]
                if rel_vn < 0.0:
                    e = 0.3
                    impulse = -(1.0 + e) * rel_vn / (1.0 / a.mass + 1.0 / b.mass)
                    a.vx -= impulse * axis[0] / a.mass
                    a.vy -= impulse * axis[1] / a.mass
                    b.vx += impulse * axis[0] / b.mass
                    b.vy += impulse * axis[1] / b.mass
                    a.angular_velocity = max(-8.0, min(8.0, a.angular_velocity + 0.3))
                    b.angular_velocity = max(-8.0, min(8.0, b.angular_velocity - 0.3))

    # ------------------------------------------------------------------
    # Ragdoll vs props
    # ------------------------------------------------------------------
    def _ragdoll_prop_collisions(self):
        """Caps of the ragdoll (bone samples) against dynamic props."""
        for prop in self.props:
            for a, b, _length in BONES:
                na = self.nodes[a]
                nb = self.nodes[b]
                radius = max(NODE_RADII[a], NODE_RADII[b])
                best = None
                best_px = best_py = None
                for px, py in _bone_samples(na, nb, radius):
                    hit = self._prop_hit(prop, px, py, radius)
                    if hit is None:
                        continue
                    if best is None or hit[2] > best[2]:
                        best = hit
                        best_px, best_py = px, py
                if best is None:
                    continue
                nx, ny, pen = best
                t = self._bone_param(a, b, best_px, best_py)
                avx = (na.x - na.px) / PHYSICS_DT
                avy = (na.y - na.py) / PHYSICS_DT
                bvx = (nb.x - nb.px) / PHYSICS_DT
                bvy = (nb.y - nb.py) / PHYSICS_DT
                ivx = (1.0 - t) * avx + t * bvx
                ivy = (1.0 - t) * avy + t * bvy
                bone_mass = na.mass + nb.mass
                rest = 0.3
                friction = 1.5
                # Normal points from the prop toward the bone sample.
                rel_vn = (ivx - prop.vx) * nx + (ivy - prop.vy) * ny
                # Push the whole bone out of the prop.
                na.x += nx * pen
                na.y += ny * pen
                nb.x += nx * pen
                nb.y += ny * pen
                if rel_vn >= 0.0:
                    # Resting contact: just push out, no momentum kick.
                    na.px = na.x - ivx * PHYSICS_DT
                    na.py = na.y - ivy * PHYSICS_DT
                    nb.px = nb.x - ivx * PHYSICS_DT
                    nb.py = nb.y - ivy * PHYSICS_DT
                    continue
                impact = -rel_vn
                # Standard two-body impulse: the bone (a rigid unit of mass)
                # drives the prop; the split comes from each mass.
                old_pvx, old_pvy = prop.vx, prop.vy
                e = rest
                j = -(1.0 + e) * rel_vn / (1.0 / bone_mass + 1.0 / prop.mass)
                prop.vx -= j * nx / prop.mass
                prop.vy -= j * ny / prop.mass
                side = nx * math.cos(prop.angle) + ny * math.sin(prop.angle)
                prop.angular_velocity += (1.0 if side > 0.0 else -1.0) * impact * 0.18
                # Bone motion after the exchange (impulse is along n, so the
                # relative tangential velocity passes through unchanged).
                tx, ty = -ny, nx
                rv_t = ((ivx - old_pvx) * tx + (ivy - old_pvy) * ty)
                rv_t *= math.exp(-friction * PHYSICS_DT * 10.0)
                bone_vn_after = -e * rel_vn
                nvx = prop.vx + bone_vn_after * nx + rv_t * tx
                nvy = prop.vy + bone_vn_after * ny + rv_t * ty
                na.px = na.x - nvx * PHYSICS_DT
                na.py = na.y - nvy * PHYSICS_DT
                nb.px = nb.x - nvx * PHYSICS_DT
                nb.py = nb.y - nvy * PHYSICS_DT
                self._record_bone_impact(a, b, impact, impact * bone_mass * 0.5)
                if impact >= PROPS_KNOCKED_SPEED and prop.tag not in self._knocked_tags:
                    self._knocked_tags.add(prop.tag)
                    prop.knocked = True
                    self.stats['obstacles_smashed'] += 1
                    self.stats['props_knocked'] += 1

    def _prop_hit(self, prop, px, py, radius):
        """Circle vs prop: returns (normal_x, normal_y, pen) or None."""
        if prop.type == 'barrel':
            dx = px - prop.x
            dy = py - prop.y
            d = math.hypot(dx, dy)
            min_dist = radius + prop.radius
            if d >= min_dist:
                return None
            if d < 1e-9:
                return (0.0, 1.0, min_dist)
            return (dx / d, dy / d, min_dist - d)
        # Crate: circle vs OBB.
        cos_r = math.cos(math.radians(prop.angle_deg))
        sin_r = math.sin(math.radians(prop.angle_deg))
        dx = px - prop.x
        dy = py - prop.y
        lx = dx * cos_r + dy * sin_r
        ly = -dx * sin_r + dy * cos_r
        hw = prop.w / 2.0
        hh = prop.h / 2.0
        cx = _clamp(lx, -hw, hw)
        cy = _clamp(ly, -hh, hh)
        ddx = lx - cx
        ddy = ly - cy
        d = math.hypot(ddx, ddy)
        if d > radius:
            return None
        pen = radius - d
        if d < 1e-9:
            exit_x = hw - abs(lx)
            exit_y = hh - abs(ly)
            if exit_x < exit_y:
                nx = 1.0 if lx >= 0.0 else -1.0
                ny = 0.0
            else:
                nx = 0.0
                ny = 1.0 if ly >= 0.0 else -1.0
            pen = radius + min(exit_x, exit_y)
        else:
            nx = ddx / d
            ny = ddy / d
        nwx = nx * cos_r - ny * sin_r
        nwy = nx * sin_r + ny * cos_r
        return (nwx, nwy, pen)

    # ------------------------------------------------------------------
    # Debris
    # ------------------------------------------------------------------
    def _step_debris(self, dt):
        for debris in list(self.debris):
            debris.integrate(dt)
            # Ground bounce.
            if debris.y < 0.02 and debris.vy < 0.0:
                debris.y = 0.02
                debris.vy = -debris.vy * 0.35
                debris.vx *= 0.85
            if debris.age >= DEBRIS_LIFE_SECONDS:
                self.debris.remove(debris)

    # ------------------------------------------------------------------
    # Main step
    # ------------------------------------------------------------------
    def step(self, dt=PHYSICS_DT):
        """Advance one fixed timestep (used by deterministic tests)."""
        for spinner in self.spinners:
            spinner.step(dt)
        # Integrate.
        self._integrate(dt)
        # Constraints.
        for _ in range(_ITERATIONS):
            self._enforce_bones()
            self._enforce_angles()
        # Collisions.
        self._check_ground_and_obb()
        self._wall_collisions()
        self._spinner_collisions()
        self._step_props(dt)
        self._ragdoll_prop_collisions()
        self._step_debris(dt)
        # Damage-flash decay and counters.
        for d in self.damage.values():
            d['flash'] = max(0.0, d['flash'] - dt * 2.2)
        self._bookkeeping(dt)
        return self

    def _bookkeeping(self, dt):
        """Track distance, max height and settle detection."""
        cm_x, cm_y = self.center_of_mass()
        if self._last_cm is not None:
            dx = cm_x - self._last_cm[0]
            dy = cm_y - self._last_cm[1]
            self.distance_traveled += math.hypot(dx, dy)
        self._last_cm = (cm_x, cm_y)
        self.max_height = max(self.max_height, self.max_node_y())
        if self.launched and not self.settled:
            if self.kinetic_energy() < SETTLED_ENERGY_FLOOR:
                self.settled_timer += dt
                if self.settled_timer >= SETTLED_HOLD_TIME:
                    self.settled = True
            else:
                self.settled_timer = 0.0

    def compute_preview_arc(self, preset, steps=40, dt=None):
        """Parabolic launch preview from the spawn point."""
        preset = clamp_preset(preset)
        dt = dt or PHYSICS_DT
        start_x, start_y = self.spawn_preview_start()
        angle_rad = math.radians(preset['angle_deg'])
        vx = math.cos(angle_rad) * preset['power_mps']
        vy = math.sin(angle_rad) * preset['power_mps']
        arc = []
        x, y = start_x, start_y
        for _ in range(steps):
            vy -= GRAVITY * dt
            x += vx * dt
            y += vy * dt
            arc.append({'x': x, 'y': y})
            if y <= 0.0:
                break
        return arc

    def spawn_preview_start(self):
        positions = spawn_positions()
        cm_x = sum(x for x, _y in positions.values()) / len(positions)
        cm_y = sum(y for _x, y in positions.values()) / len(positions)
        return cm_x, cm_y
