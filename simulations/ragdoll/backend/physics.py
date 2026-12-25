"""V3b 3D ragdoll physics: props, spinners, sweepers, debris, trauma.

Fixed-timestep solver (PHYSICS_DT = 1/90s). The physics owns:

- Static collider boxes (ground/launcher/stairs/ramps/pillars/hurdles/
  bounce pads/beams/platforms), rotated about the world X axis.
- Dynamic props: breakable walls (glass/brick), stackable crates/barrels.
- Spinners (pendulum hammers): bar swinging in the X-Y plane about a
  pivot, rotating about the world Z axis.
- Sweepers: low bars oscillating laterally in X.
- Debris shards spawned when a breakable wall shatters.
- Trauma: directional force distribution onto the 60-bone anatomical
  skeleton, with per-bone records, grades and cause attribution.

The ragdoll keeps V3a's implicit-velocity PBD-style solver (bone relaxation,
joint-angle limits, low-restitution impact physics).
"""

import math
import random

from simulations.ragdoll.backend.models import (
    DRAG_COEFFICIENT,
    GRAVITY,
    LAUNCH_LIMB_IMPULSE,
    NODE_LAUNCH_RESPONSE,
    LAUNCH_PITCH_SPIN_RADS,
    LAUNCH_ASYM_SPIN_RADS,
    LAUNCH_LATERAL_ASYM,
    LAUNCH_PITCH_TIP_FACTOR,
    NODE_DRAG,
    SLOWMO_FACTOR,
    SLOWMO_DURATION_SEC,
    BULLET_FACTOR,
    BULLET_DURATION_SEC,
    BULLET_RAMP_SEC,
    SLOWMO_MIN_G,
    FINAL_IMPACT_G,
    FINAL_IMPACT_SPEED,
    COMBO_WINDOW_SEC,
    MAX_COMBO_MULTIPLIER,
    IMPACT_EVENT_MAX,
    ABRASION_MIN_SPEED,
    ABRASION_RATE,
    BRUISE_PER_G,
    MAX_EVENT_POSITIONS,
    GROUND_FRICTION,
    GROUND_REST_EPSILON,
    GROUND_RESTITUTION,
    LAUNCHER_FRICTION,
    LAUNCHER_RESTITUTION,
    PHYSICS_DT,
    RAMP_FRICTION,
    RAMP_RESTITUTION,
    REST_VELOCITY_THRESHOLD,
    MAX_RESTITUTION,
    SOFT_TISSUE_DAMPING,
    CONTACT_FLEXION_DAMPING,
    BONE_COMPLIANCE,
    JOINT_ANGLE_LIMITS,
    NODE_RADII,
    NODE_MASSES,
    DEFAULT_PRESET,
    PRESET_ANGLE_MAX_DEG,
    PRESET_ANGLE_MIN_DEG,
    PRESET_YAW_MAX_DEG,
    PRESET_YAW_MIN_DEG,
    PRESET_POWER_MAX_MPS,
    PRESET_POWER_MIN_MPS,
    PRESET_SPIN_MAX_RADS,
    PRESET_SPIN_MIN_RADS,
    spawn_positions,
    LAUNCHER_TOP_Y,
)
from simulations.ragdoll.backend.bones import (
    ANATOMICAL_BONES,
    BONE_BY_NAME,
    NODE_BONE_MAP,
    JOINT_BONE_MAP,
    grade_for,
    GRADE_LABELS,
)
from simulations.ragdoll.backend.world import WorldCollider, get_world
from simulations.ragdoll.backend.assets import load_world_manifest

# Impact & stress tuning.
IMPACT_THRESHOLD = 1.0          # m/s; below this an impact is not recorded
WALL_BREAK_IMPLUSE = 22.0       # cumulative impulse (N·s) to shatter a wall
WALL_BREAK_PEAK = 7.0           # single-hit speed to shatter a wall
CRATE_TOPPLING_IMPLUSE = 6.0    # lateral impulse that starts a crate tumble
DEBRIS_MAX = 64
PROP_DAMPING = 2.2              # air damping for props
PROP_GROUND_RESTITUTION = 0.08
PICK_UP_RANDOM = None           # deterministic seed hook (tests)

IMPACT_CAUSES = {
    "ground": "Ground Impact",
    "ramp": "Angled Ramp",
    "stair": "Staircase",
    "pillar": "Pillar",
    "hurdle": "Low Hurdle",
    "beam": "Overhead Crossbeam",
    "platform": "Elevated Platform",
    "bounce": "Bounce Pad",
    "launcher": "Launcher",
    "spinner": "Pendulum Beam",
    "sweep": "Low Sweeper Bar",
    "wall": "Glass Wall",
    "crate": "Support Crate",
    "barrel": "Support Barrel",
    "debris": "Debris Shard",
}

# physics -> display name for worlds markers (not collidable).
_ZONE_OF_NODE = {
    "head": "Head", "neck": "Neck",
    "upper_chest": "Torso", "mid_torso": "Torso", "pelvis": "Torso",
    "shoulder_l": "Left Arm", "upper_arm_l": "Left Arm", "forearm_l": "Left Arm",
    "hand_l": "Left Arm",
    "shoulder_r": "Right Arm", "upper_arm_r": "Right Arm", "forearm_r": "Right Arm",
    "hand_r": "Right Arm",
    "thigh_l": "Left Leg", "shin_l": "Left Leg", "foot_l": "Left Leg",
    "thigh_r": "Right Leg", "shin_r": "Right Leg", "foot_r": "Right Leg",
}


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _normalize(v):
    length = _length(v)
    if length < 1e-12:
        return (0.0, 0.0, 0.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def _rotation_from_up_to(direction):
    d = _normalize(direction)
    ay = d[1]
    if ay >= 1.0 - 1e-8:
        return (0.0, 0.0, 0.0, 1.0)
    if ay <= -1.0 + 1e-8:
        return (1.0, 0.0, 0.0, 0.0)
    axis_len_sq = d[2] * d[2] + d[0] * d[0]
    if axis_len_sq < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    axis_len = math.sqrt(axis_len_sq)
    w = math.sqrt((1.0 + ay) * 0.5)
    v = math.sqrt(max(0.0, (1.0 - ay) * 0.5))
    return (d[2] / axis_len * v, 0.0, -d[0] / axis_len * v, w)


def _rotate_vector_x(v, angle):
    c = math.cos(angle)
    s = math.sin(angle)
    x, y, z = v
    return (x, c * y - s * z, s * y + c * z)


def _rotate_vector_z(v, angle):
    c = math.cos(angle)
    s = math.sin(angle)
    x, y, z = v
    return (c * x - s * y, s * x + c * y, z)


def clamp_preset(preset):
    """Validate and clamp a preset: pitch, yaw, power, spin."""
    source = dict(DEFAULT_PRESET)
    source.update(preset or {})
    try:
        angle_deg = float(source.get("angle_deg", DEFAULT_PRESET["angle_deg"]))
        yaw_deg = float(source.get("yaw_deg", DEFAULT_PRESET["yaw_deg"]))
        power_mps = float(source.get("power_mps", DEFAULT_PRESET["power_mps"]))
        spin_rads = float(source.get("spin_rads", DEFAULT_PRESET["spin_rads"]))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid preset value: {exc}") from exc
    angle_deg = min(PRESET_ANGLE_MAX_DEG, max(PRESET_ANGLE_MIN_DEG, angle_deg))
    yaw_deg = min(PRESET_YAW_MAX_DEG, max(PRESET_YAW_MIN_DEG, yaw_deg))
    power_mps = min(PRESET_POWER_MAX_MPS, max(PRESET_POWER_MIN_MPS, power_mps))
    spin_rads = min(PRESET_SPIN_MAX_RADS, max(PRESET_SPIN_MIN_RADS, spin_rads))
    return {
        "angle_deg": angle_deg,
        "yaw_deg": yaw_deg,
        "power_mps": power_mps,
        "spin_rads": spin_rads,
    }


class RagdollNode:
    __slots__ = ("name", "x", "y", "z", "r", "mass", "px", "py", "pz",
                 "_in_contact", "_in_contact_surface")

    def __init__(self, name, pos, radius, mass):
        self.name = name
        self.x, self.y, self.z = pos
        self.r = radius
        self.mass = mass
        self.px = self.py = self.pz = 0.0
        self._in_contact = False
        self._in_contact_surface = None

    def velocity(self, dt):
        return (self.px / dt, self.py / dt, self.pz / dt)

    def set_velocity(self, v, dt):
        self.px = v[0] * dt
        self.py = v[1] * dt
        self.pz = v[2] * dt


def _bone_label(name):
    entry = BONE_BY_NAME.get(name)
    return entry["label"] if entry else name


# ----------------------------------------------------------------------
# Dynamic props and debris
# ----------------------------------------------------------------------

class Prop:
    """Dynamic prop: crate/barrel/wall (breakable)."""

    def __init__(self, spec, scale=1.0):
        self.name = spec.get("name", "prop")
        self.kind = spec.get("type") or spec.get("kind", "crate")
        self.kind = self.kind.lower()
        self.sub_kind = spec.get("kind") or self.kind
        self._color = spec.get("color")
        self.center = [float(c) * scale for c in spec["center"]]
        self.size = [float(s) * scale for s in spec["size"]]
        explicit_mass = spec.get("mass")
        if explicit_mass is not None:
            self.mass = max(0.5, float(explicit_mass))
        else:
            self.mass = max(0.5, _prop_volume(self.size) * _PROP_DENSITY[self.kind])
        self.vx = 0.0
        self.vy = 0.0
        self.vz = 0.0
        self.omega_x = 0.0
        self.omega_z = 0.0
        self.angle_x = 0.0
        self.angle_z = 0.0
        self.integrity = (float(spec.get("integrity", WALL_BREAK_IMPLUSE)) if self.kind == "wall" else None)
        self.shattered = False
        self.impact_total = 0.0
        self.impact_peak = 0.0
        self.hits = 0
        self.settled = False
        self._settle_ticks = 0
        self.color = self._color or _PROP_COLORS.get(self.kind, (0.6, 0.5, 0.35))
        self.glb = spec.get("glb") or None

    def half_extents(self):
        return (self.size[0] * 0.5, self.size[1] * 0.5, self.size[2] * 0.5)

    def bottom(self):
        return self.center[1] - self.size[1] * 0.5

    def top(self):
        return self.center[1] + self.size[1] * 0.5

    def is_alive(self):
        return not self.shattered


_PROP_DENSITY = {
    "wall": 40.0,
    "crate": 18.0,
    "barrel": 16.0,
}
_PROP_COLORS = {
    "wall": (0.58, 0.76, 0.93),
    "crate": (0.62, 0.45, 0.22),
    "barrel": (0.42, 0.48, 0.55),
}


def _prop_volume(size):
    return max(0.0, size[0] * size[1] * size[2])


def _debris_from_wall(wall, impact_direction, rng):
    """Spawn 3D debris shards from a shattered wall; momentum-conserving."""
    cx, cy, cz = wall.center
    sx, sy, sz = wall.size
    nx = rng.uniform(0.4, 1.0)
    direction = _normalize((impact_direction[0], abs(impact_direction[1]) + 0.55, impact_direction[2]))
    speed = 2.2 + 3.2 * nx
    shards = []
    palette = wall.color if wall.color else (0.58, 0.76, 0.93)
    count = 6
    for i in range(count):
        lx = rng.uniform(-sx * 0.5, sx * 0.5)
        ly = rng.uniform(-sy * 0.5, sy * 0.5)
        lz = rng.uniform(-sz * 0.5, sz * 0.5)
        size = (sx * rng.uniform(0.16, 0.30), sy * rng.uniform(0.10, 0.26), sz * rng.uniform(0.22, 0.44))
        vel = (
            direction[0] * speed * rng.uniform(0.4, 1.0) + rng.uniform(-0.8, 0.8),
            direction[1] * speed * rng.uniform(0.55, 1.05) + rng.uniform(0.3, 1.4),
            direction[2] * speed * rng.uniform(0.4, 1.0) + rng.uniform(-0.8, 0.8),
        )
        shard = Debris(
            f"debris_{i}",
            (cx + lx, cy + ly, cz + lz),
            size,
            vel,
            (rng.uniform(-4.0, 4.0), rng.uniform(-4.0, 4.0)),
            palette,
            rng.uniform(0.10, 0.18),
        )
        shards.append(shard)
    return shards


class Debris:
    """A single shattered shard with gravity and ground rest."""

    def __init__(self, name, pos, size, velocity, omega, color, mass=0.15):
        self.name = name
        self.x, self.y, self.z = pos
        self.size = list(size)
        self.vx, self.vy, self.vz = velocity
        self.omega_x, self.omega_z = omega
        self.angle_x = 0.0
        self.angle_z = 0.0
        self.color = color
        self.mass = mass
        self.settled = False
        self._settle_ticks = 0

    def half_extents(self):
        return (self.size[0] * 0.5, self.size[1] * 0.5, self.size[2] * 0.5)

    def bottom(self):
        return self.y - self.size[1] * 0.5

    def is_alive(self):
        return True


# ----------------------------------------------------------------------
# Trauma & damage bookkeeping
# ----------------------------------------------------------------------

# Axis of the limb used for axial/lateral stress estimates.


def _spine_axis(physics):
    """Direction from pelvis to head (the torso axis)."""
    pelvis = physics.nodes.get("pelvis")
    head = physics.nodes.get("head")
    if pelvis is None or head is None:
        return (0.0, 1.0, 0.0)
    d = (head.x - pelvis.x, head.y - pelvis.y, head.z - pelvis.z)
    norm = _normalize(d)
    return norm if _length(norm) > 0.0 else (0.0, 1.0, 0.0)


def _segment_axis(physics, parent_name, child_name, fallback=(0.0, 1.0, 0.0)):
    p = physics.nodes.get(parent_name)
    c = physics.nodes.get(child_name)
    if p is None or c is None:
        return fallback
    return _normalize((c.x - p.x, c.y - p.y, c.z - p.z))


def _bone_axis(physics, bone):
    """Direction along the bone used for axial stress estimation."""
    macro = bone["macro_limb"]
    if bone["group"] in ("spine", "thorax", "pelvis", "head"):
        return _spine_axis(physics)
    seg = _PHYSICS_BONE_SEGMENTS.get(macro)
    if seg is None:
        return (0.0, 1.0, 0.0)
    return _segment_axis(physics, seg[0], seg[1])


# Physics node segment for the macro driver (the segment that parented it).
_PHYSICS_BONE_SEGMENTS = {
    "head": ("neck", "head"),
    "neck": ("upper_chest", "neck"),
    "upper_chest": ("mid_torso", "upper_chest"),
    "mid_torso": ("pelvis", "mid_torso"),
    "pelvis": ("mid_torso", "pelvis"),
    "shoulder_l": ("upper_chest", "shoulder_l"),
    "shoulder_r": ("upper_chest", "shoulder_r"),
    "upper_arm_l": ("shoulder_l", "upper_arm_l"),
    "upper_arm_r": ("shoulder_r", "upper_arm_r"),
    "forearm_l": ("upper_arm_l", "forearm_l"),
    "forearm_r": ("upper_arm_r", "forearm_r"),
    "hand_l": ("forearm_l", "hand_l"),
    "hand_r": ("forearm_r", "hand_r"),
    "thigh_l": ("pelvis", "thigh_l"),
    "thigh_r": ("pelvis", "thigh_r"),
    "shin_l": ("thigh_l", "shin_l"),
    "shin_r": ("thigh_r", "shin_r"),
    "foot_l": ("shin_l", "foot_l"),
    "foot_r": ("shin_r", "foot_r"),
}


def _bone_lateral_axis(physics, bone):
    """World-space lateral (side) direction for a bone, used for side matching."""
    seg_dir = _bone_axis(physics, bone)
    perp = _cross(seg_dir, (0.0, 0.0, 1.0))
    if _length(perp) < 1e-6:
        perp = (1.0, 0.0, 0.0)
    perp = _normalize(perp)
    return perp


def _init_bone_record():
    return {
        "peak_g": 0.0,
        "impulse_ns": 0.0,
        "impact_cause": None,
        "timestamp": None,
        "dislocated": False,
        "grade": "intact",
        "joint_torture": 0.0,
    }


# ----------------------------------------------------------------------
# Physics engine
# ----------------------------------------------------------------------

class Physics:
    """3D ragdoll physics: spawn, launch, integrate, collide, trauma."""

    DEFAULT_DT = PHYSICS_DT

    def __init__(self, world_id=None, assets_dir=None, character_id="basic"):
        world_id = world_id or "mega_staircase"
        self.world_id = world_id
        self.character_id = character_id
        self.world = self._load_world(world_id, assets_dir)
        self.static_colliders = list(self.world.static_colliders)
        self.spinners = list(self.world.spinners)
        self.sweepers = list(self.world.sweepers)
        self.ground = self.world.ground
        self.launcher = self.world.launcher
        self.props = [Prop(spec, self.world.scale) for spec in self.world.props]
        self.debris = []
        self.preset = clamp_preset(DEFAULT_PRESET)
        self._rng = random.Random(147)
        self._trauma = {name: _init_bone_record() for name in BONE_BY_NAME}
        self._compliance = {}          # joint/side -> compliance scale
        self.reset()

    # -- world loading ---------------------------------------------------

    def _load_world(self, world_id, assets_dir):
        from simulations.ragdoll.backend.world import manifest_for, TRELLIS_WORLD_IDS
        try:
            manifest = load_world_manifest(world_id, assets_dir)
        except FileNotFoundError:
            if world_id in TRELLIS_WORLD_IDS:
                raise RuntimeError(
                    f"TRELLIS arena '{world_id}' has no manifest on disk "
                    f"({assets_dir}/worlds/{world_id}/world_manifest.json). "
                    "Ingest the arena first (POST /ragdoll/world/load after "
                    "the WorldIngestor run)."
                )
            manifest = manifest_for(world_id)
        try:
            return WorldCollider.from_manifest(manifest)
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

    # -- lifecycle -------------------------------------------------------

    def reset(self):
        positions = spawn_positions()
        self._spawn_positions = dict(positions)
        self.nodes = {}
        for name, pos in positions.items():
            self.nodes[name] = RagdollNode(name, pos, NODE_RADII[name], NODE_MASSES[name])
        self.props = [
            Prop(spec, self.world.scale) for spec in self.world.props
        ]
        self.debris = []
        self._trauma = {name: _init_bone_record() for name in BONE_BY_NAME}
        self._compliance = {}
        self.paused_before_launch = False
        self.launched = False
        self.settled = False
        self.settle_timer = 0.0
        self.steps = 0
        self.elapsed = 0.0
        self.max_height = 0.0
        self.max_impact_speed = 0.0
        self.distance_from_start = 0.0
        self.ground_hits = 0
        self.ramp_hits = 0
        self.launcher_hits = 0
        self.obstacle_hits = 0
        self._initial_cm = self.center_of_mass()
        self._prev_limb_quats = None
        self._ang_vel = {}
        self._trauma_cause_order = []
        self._impact_count = 0
        self._total_impact_speed = 0.0
        self._zone_hits = {}
        self._timeline = []
        # Crash combo + impact-event bookkeeping
        self._combo_hits = []           # [(elapsed, role)] in order
        self._event_log = []            # most recent discrete impact events
        self._best_multiplier = 1
        self._current_multiplier = 1
        self._chain_start_elapsed = None
        self._launched_at = None
        self._first_ground_contact_elapsed = None
        self._air_time = 0.0
        self._top_speed = 0.0
        self._obstacles_smashed = 0
        self._bullet_time_triggers = []
        self._lacerations = 0
        # Soft-tissue telemetry (per physics node)
        self._soft_tissue = {}
        for name in self.nodes:
            self._soft_tissue[name] = {
                "bruise": 0.0, "abrasion": 0.0, "hits": [],
                "last_impact_t": None,
            }
        self._organs = {}
        self._pivot_error = 0.0
        self._elapsed_since_launch = 0.0
        self._launch_elapsed = 0.0

    def set_preset(self, preset):
        self.preset = clamp_preset(preset)
        return self.preset

    def launch(self, velocity=None, spin_rads=None):
        """Launch the ragdoll.

        With `velocity` (a 3-vector), a slingshot-style launch: the velocity
        is used verbatim (validated), with an optional spin about +X. Without it,
        the configured preset is used (legacy path).
        """
        if self.launched:
            return False

        preset = clamp_preset(self.preset)
        if velocity is not None:
            try:
                vx, vy, vz = float(velocity[0]), float(velocity[1]), float(velocity[2])
            except (TypeError, ValueError, IndexError):
                return False
            if not all(math.isfinite(c) for c in (vx, vy, vz)):
                return False
            mag = (vx * vx + vy * vy + vz * vz) ** 0.5
            if mag < 1.0 or mag > 45.0:
                return False
            spin = 0.0 if spin_rads is None else float(spin_rads)
            if not math.isfinite(spin):
                return False
            spin = max(-12.0, min(12.0, spin))
            velocity = (vx, vy, vz)
        else:
            pitch = math.radians(preset["angle_deg"])
            yaw = math.radians(preset["yaw_deg"])
            power = preset["power_mps"]
            spin = preset["spin_rads"]
            forward = (
                math.sin(yaw) * math.cos(pitch),
                math.sin(pitch),
                math.cos(yaw) * math.cos(pitch),
            )
            velocity = (forward[0] * power, forward[1] * power, forward[2] * power)

        self.launched = True
        self.settled = False
        self.settle_timer = 0.0

        cm = self.center_of_mass()
        # Natural freefall tumble: a pitch torque (forward nose-down) plus a
        # slight asymmetric spin — so the ragdoll cartwheels/dips right from
        # the moment of release instead of staying frozen upright.
        omega = (
            spin + LAUNCH_PITCH_SPIN_RADS,
            LAUNCH_ASYM_SPIN_RADS,
            LAUNCH_LATERAL_ASYM * (1.0 if spin >= 0.0 else -1.0),
        )
        for node in self.nodes.values():
            r = (node.x - cm[0], node.y - cm[1], node.z - cm[2])
            v_rot = _cross(omega, r)
            # Differential launch impulses: the legs trail, the arms whip
            # upward/outward, the pelvis/torso ride the launch line.
            impulse = LAUNCH_LIMB_IMPULSE.get(node.name, (0.0, 0.0, 0.0))
            response = NODE_LAUNCH_RESPONSE.get(node.name, 1.0)
            # Height-above-CM pitch torque: extremities above the CM get a
            # small extra forward lift, below-CM limbs get pulled down.
            pitch_lift = LAUNCH_PITCH_TIP_FACTOR * (r[1] + 0.3)
            node.set_velocity(
                (
                    velocity[0] + v_rot[0] + impulse[0] * response,
                    velocity[1] + v_rot[1] + (impulse[1] + pitch_lift) * response,
                    velocity[2] + v_rot[2] + impulse[2] * response,
                ),
                PHYSICS_DT,
            )
        self.max_impact_speed = 0.0
        self.distance_from_start = 0.0
        self.max_height = 0.0
        self.ground_hits = 0
        self.ramp_hits = 0
        self.launcher_hits = 0
        self.obstacle_hits = 0
        self.settled = False
        self.settle_timer = 0.0
        # Reset crash bookkeeping for this launch
        self._launched_at = self.elapsed
        self._launch_elapsed = 0.0
        self._first_ground_contact_elapsed = None
        self._air_time = 0.0
        self._top_speed = 0.0
        self._obstacles_smashed = 0
        self._combo_hits = []
        self._event_log = []
        self._best_multiplier = 1
        self._current_multiplier = 1
        self._chain_start_elapsed = None
        self._bullet_time_triggers = []
        self._lacerations = 0
        self._soft_tissue = {}
        for name in self.nodes:
            self._soft_tissue[name] = {
                "bruise": 0.0, "abrasion": 0.0, "hits": [],
                "last_impact_t": None,
            }
        self._organs = {}
        return True

    def toggle_pause(self):
        self.paused_before_launch = not self.paused_before_launch
        return self.paused_before_launch

    def set_paused(self, paused):
        self.paused_before_launch = bool(paused)
        return self.paused_before_launch

    # -- helpers ---------------------------------------------------------

    def center_of_mass(self):
        total_mass = 0.0
        cx = cy = cz = 0.0
        for node in self.nodes.values():
            total_mass += node.mass
            cx += node.x * node.mass
            cy += node.y * node.mass
            cz += node.z * node.mass
        if total_mass <= 0.0:
            return (0.0, 0.0, 0.0)
        return (cx / total_mass, cy / total_mass, cz / total_mass)

    def cm_velocity(self):
        total_mass = 0.0
        vx = vy = vz = 0.0
        for node in self.nodes.values():
            v = node.velocity(PHYSICS_DT)
            total_mass += node.mass
            vx += v[0] * node.mass
            vy += v[1] * node.mass
            vz += v[2] * node.mass
        if total_mass <= 0.0:
            return (0.0, 0.0, 0.0)
        return (vx / total_mass, vy / total_mass, vz / total_mass)

    def kinetic_energy(self):
        total = 0.0
        for node in self.nodes.values():
            v = node.velocity(PHYSICS_DT)
            total += 0.5 * node.mass * (v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
        return total

    def all_node_positions(self):
        return {name: (node.x, node.y, node.z) for name, node in self.nodes.items()}

    def all_velocities(self):
        return {name: node.velocity(PHYSICS_DT) for name, node in self.nodes.items()}

    def bone_lengths(self):
        from simulations.ragdoll.backend.models import BONES as _BONES
        max_len = 0.0
        min_len = 1e18
        for parent, child, length in _BONES:
            p = self.nodes.get(parent)
            c = self.nodes.get(child)
            if p is None or c is None:
                continue
            d = _length((c.x - p.x, c.y - p.y, c.z - p.z))
            max_len = max(max_len, d)
            min_len = min(min_len, d)
        if min_len == 1e18:
            min_len = 0.0
        return (min_len, max_len)

    def segment_directions(self):
        head = self.nodes.get("head")
        pelvis = self.nodes.get("pelvis")
        if head is None or pelvis is None:
            return (0.0, 0.0, 0.0)
        return (head.x - pelvis.x, head.y - pelvis.y, head.z - pelvis.z)

    def limb_orientation(self, name):
        node = self.nodes.get(name)
        if node is None:
            return (0.0, 0.0, 0.0, 1.0)
        from simulations.ragdoll.backend.models import BONES as _BONES
        parent_name = None
        for a, b, _len in _BONES:
            if b == name:
                parent_name = a
                break
        parent = self.nodes.get(parent_name) if parent_name else None
        if parent is None:
            return (0.0, 0.0, 0.0, 1.0)
        direction = (node.x - parent.x, node.y - parent.y, node.z - parent.z)
        return _rotation_from_up_to(direction)

    def _clear_contact_flags(self):
        for node in self.nodes.values():
            node._in_contact = False
            node._in_contact_surface = None

    def _note_ground_contact(self):
        if self._first_ground_contact_elapsed is None and self._launched_at is not None:
            self._first_ground_contact_elapsed = self.elapsed
            self._air_time = self.elapsed - self._launched_at

    # -- trauma API ------------------------------------------------------

    def _record_impact_damage(self, node, collider_role, impact, world_normal, sub_kind=None, dt=None):
        """Distribute an impact onto the child bones of `node`."""
        if impact < IMPACT_THRESHOLD:
            return
        zone = _ZONE_OF_NODE.get(node.name, "Other")
        info = self._zone_hits.get(zone)
        if info is None:
            info = {"hits": 0, "impact_speed": 0.0, "peak_impact": 0.0}
            self._zone_hits[zone] = info
        info["hits"] += 1
        info["impact_speed"] += impact
        info["peak_impact"] = max(info["peak_impact"], impact)
        self._impact_count += 1
        self._total_impact_speed += impact
        child_bones = NODE_BONE_MAP.get(node.name, ())
        if not child_bones:
            return
        impact_vec = _normalize(world_normal if world_normal else (0.0, -1.0, 0.0))
        side_x = impact_vec[0] if impact_vec else 0.0
        axy = abs(impact_vec[1])
        spine_axis = _spine_axis(self)
        axial_alignment = abs(_dot(spine_axis, impact_vec))
        cause_label = self._cause_label(collider_role, sub_kind)

        touched = []
        peak_g_max = 0.0
        for bone_name in child_bones:
            bone = BONE_BY_NAME.get(bone_name)
            if bone is None:
                continue
            record = self._trauma[bone_name]
            before_peak = record["peak_g"]
            lateral = bone["lateral"]
            if lateral != 0:
                bone_side_x = lateral  # left bones at -x, right at +x
                # the surface sits opposite the push direction
                side_match = max(0.0, -side_x * bone_side_x)
                weight_side = 0.35 + 1.2 * side_match
            else:
                weight_side = 1.0
            if bone["group"] in ("spine", "thorax", "pelvis"):
                axial_factor = 1.0 + 1.2 * axial_alignment
            else:
                axial_factor = 1.0 + 0.6 * axy
            # Anterior knee hit: impact arriving from the front (+z push back)
            anterior_front = -impact_vec[2] if impact_vec else 0.0
            front_bonus = 1.0
            if bone_name.split("_")[0] in ("patella",) and anterior_front > 0.4:
                front_bonus = 1.8
            weight = weight_side * axial_factor * front_bonus
            # G-force calibration: a ~12 m/s hit reads ~30-50 g (hairline/displaced).
            peak_g = impact * 2.2 * weight
            impulse = impact * node.mass * weight * 1.0
            if peak_g >= record["peak_g"]:
                # Keep the cause of the peak-G event so the report names the
                # most consequential obstacle, not just the last contact.
                record["impact_cause"] = cause_label
                record["timestamp"] = self.elapsed
            record["peak_g"] = max(record["peak_g"], peak_g)
            record["impulse_ns"] += impulse
            record["grade"] = self._grade_for_record(bone_name, record)
            if record["peak_g"] > before_peak:
                touched.append(bone_name)
                peak_g_max = max(peak_g_max, record["peak_g"])

        # One chronological timeline entry per impact event (capped).
        if self._timeline is not None and len(self._timeline) < 300 and touched:
            self._timeline.append({
                "t": self.elapsed,
                "kind": "impact",
                "cause": cause_label,
                "node": node.name,
                "bones": sorted(touched),
                "peak_g": peak_g_max,
            })
        if touched or peak_g_max > 0.0:
            self._record_soft_tissue(node, impact, world_normal, collider_role, sub_kind, touched, peak_g_max)
            self._record_impact_event(node, impact, world_normal, collider_role, sub_kind, touched, peak_g_max, cause_label)
            self._update_bullet_time_triggers(peak_g_max, impact)

    # -- soft tissue / impact events / bullet time -----------------------

    _ADJACENT_NODES = {
        "head": ("neck", "upper_chest"),
        "neck": ("head", "upper_chest"),
        "upper_chest": ("neck", "mid_torso", "shoulder_l", "shoulder_r"),
        "mid_torso": ("upper_chest", "pelvis", "upper_arm_l", "upper_arm_r"),
        "pelvis": ("mid_torso", "thigh_l", "thigh_r"),
        "shoulder_l": ("upper_chest", "upper_arm_l"),
        "upper_arm_l": ("shoulder_l", "forearm_l"),
        "forearm_l": ("upper_arm_l", "hand_l"),
        "hand_l": ("forearm_l",),
        "shoulder_r": ("upper_chest", "upper_arm_r"),
        "upper_arm_r": ("shoulder_r", "forearm_r"),
        "forearm_r": ("upper_arm_r", "hand_r"),
        "hand_r": ("forearm_r",),
        "thigh_l": ("pelvis", "shin_l"),
        "shin_l": ("thigh_l", "foot_l"),
        "foot_l": ("shin_l",),
        "thigh_r": ("pelvis", "shin_r"),
        "shin_r": ("thigh_r", "foot_r"),
        "foot_r": ("shin_r",),
    }

    _ORGAN_ZONES = {
        "head": ("concussion",),
        "neck": ("concussion",),
        "upper_chest": ("pulmonary_contusion", "hepatic_splenic", "cardiac_contusion"),
        "mid_torso": ("pulmonary_contusion", "hepatic_splenic"),
        "pelvis": ("hepatic_splenic",),
    }

    def _ensure_soft_tissue(self, name):
        st = self._soft_tissue.get(name)
        if st is None:
            st = {"bruise": 0.0, "abrasion": 0.0, "hits": [], "last_impact_t": None}
            self._soft_tissue[name] = st
        return st

    def _soft_tissue_hit(self, name, impact, direction=None, sub_kind=None):
        """Record a bruise/abrasion at a node, propagating lightly to adjacent limbs."""
        st = self._ensure_soft_tissue(name)
        if impact < IMPACT_THRESHOLD:
            return
        st["bruise"] = min(1.0, st["bruise"] + impact * BRUISE_PER_G)
        st["last_impact_t"] = self.elapsed
        hits = st["hits"]
        hits.append({
            "t": self.elapsed,
            "intensity": round(min(1.0, impact * 0.055), 3),
            "x": self.nodes[name].x,
            "y": self.nodes[name].y,
            "z": self.nodes[name].z,
        })
        if len(hits) > MAX_EVENT_POSITIONS:
            del hits[:-MAX_EVENT_POSITIONS]
        # Adjacent-limb propagation — light 0.3x bleed so neighbours bruise too.
        for adj in self._ADJACENT_NODES.get(name, ()):
            st_adj = self._ensure_soft_tissue(adj)
            st_adj["bruise"] = min(1.0, st_adj["bruise"] + impact * BRUISE_PER_G * 0.3)

    def _record_soft_tissue(self, node, impact, world_normal, collider_role, sub_kind, touched, peak_g_max):
        material = self._material_for_role(collider_role, sub_kind)
        if material == "glass" and impact >= IMPACT_THRESHOLD:
            self._lacerations = getattr(self, "_lacerations", 0) + 1
        self._soft_tissue_hit(node.name, impact, world_normal, sub_kind)
        # Internal organ zones
        zone_hits = self._ORGAN_ZONES.get(node.name, ())
        if zone_hits and impact >= 4.5:
            for zone in zone_hits:
                org = self._organs.setdefault(zone, {
                    "grade": None, "severity": 0.0, "cause": None, "last_t": None,
                })
                severity = min(1.0, impact * 0.085)
                if severity > org["severity"]:
                    org["severity"] = severity
                    org["cause"] = self._cause_label(collider_role, sub_kind)
                    org["last_t"] = self.elapsed
                    org["grade"] = "critical" if severity >= 0.66 else ("severe" if severity >= 0.33 else "mild")

    def _material_for_role(self, role, sub_kind):
        role = (role or "static").lower()
        if role == "wall":
            if sub_kind == "brick":
                return "concrete"
            if sub_kind == "glass":
                return "glass"
            return "glass"
        if role == "crate":
            return "wood"
        if role == "barrel":
            return "metal"
        if role in ("ground", "ramp", "stair", "pillar", "platform", "debris", "debris_shard"):
            return "concrete"
        if role in ("hurdle", "beam"):
            return "wood"
        if role in ("bounce", "launcher", "spinner", "sweep"):
            return "metal"
        if role in ("bone", "joint", "soft_tissue"):
            return role
        return "concrete"

    def _usd_delta_for_impact(self, touched, peak_g_max):
        if not touched:
            return 0.0
        try:
            from simulations.ragdoll.backend.hospital import treatment_for
            cost = 0.0
            skins = {"contusion", "abrasion", "laceration", "hemorrhage"}
            for name in touched:
                record = self._trauma.get(name)
                if not record or record["grade"] is None or record["grade"] == "intact":
                    continue
                bone = BONE_BY_NAME.get(name)
                if bone is None:
                    continue
                grouplist = bone.get("group", "")
                if grouplist == "thorax" or grouplist == "pelvis":
                    # Thoracic/abdominal blunt trauma — include soft-tissue cost
                    cost += 1200.0
                try:
                    treatment = treatment_for(bone, record["grade"], record["peak_g"])
                    cost += float(treatment.get("cost", 0.0)) if isinstance(treatment, dict) else 0.0
                except Exception:
                    pass
            if peak_g_max >= 20.0:
                cost += 1500.0
            return round(cost, 2)
        except Exception:
            return 0.0

    def _record_impact_event(self, node, impact, world_normal, collider_role, sub_kind, touched, peak_g_max, cause_label):
        normal_vec = world_normal if world_normal else (0.0, -1.0, 0.0)
        if not _normalize(normal_vec):
            normal_vec = (0.0, -1.0, 0.0)
        material = self._material_for_role(collider_role, sub_kind)
        usd = self._usd_delta_for_impact(touched, peak_g_max)
        structure = ", ".join(sorted(set(touched))) if touched else "unknown"
        event = {
            "t": round(self.elapsed, 2),
            "x": round(node.x, 3),
            "y": round(node.y, 3),
            "z": round(node.z, 3),
            "normal": [round(v, 3) for v in normal_vec],
            "peak_g": round(peak_g_max, 1),
            "shake": round(min(1.0, impact * 0.09), 3),
            "material": material,
            "structure": structure,
            "usd_cost_delta": round(usd, 2),
            "kind": "impact",
            "cause": cause_label,
            "impact_speed": round(impact, 2),
        }
        self._event_log.append(event)
        if len(self._event_log) > IMPACT_EVENT_MAX:
            self._event_log = self._event_log[-IMPACT_EVENT_MAX:]
        # Crash combo — chain impacts within COMBO_WINDOW_SEC
        chain = 1
        if self._combo_hits:
            last_t = self._combo_hits[-1][0]
            if self.elapsed - last_t <= COMBO_WINDOW_SEC:
                chain = self._combo_hits[-1][1] + 1
        self._combo_hits.append((self.elapsed, chain))
        if len(self._combo_hits) > 50:
            self._combo_hits = self._combo_hits[-50:]
        mult = min(MAX_COMBO_MULTIPLIER, float(chain))
        self._current_multiplier = mult
        self._best_multiplier = max(self._best_multiplier, mult)

    def _update_bullet_time_triggers(self, peak_g_max, impact):
        # Cooldown so a single strike doesn't queue multiple slow-mo pulses.
        triggers = self._bullet_time_triggers
        last_t = triggers[-1]["elapsed"] if triggers else None
        if last_t is not None and self.elapsed - last_t < 0.6:
            return
        # Catastrophic or full-force final impact.
        if peak_g_max >= FINAL_IMPACT_G or impact >= FINAL_IMPACT_SPEED:
            triggers.append({"phase": "final_impact", "elapsed": self.elapsed, "peak_g": peak_g_max, "impact": impact})
            return
        if peak_g_max >= SLOWMO_MIN_G or impact >= 12.5:
            triggers.append({"phase": "obstacle_hit", "elapsed": self.elapsed, "peak_g": peak_g_max, "impact": impact})

    def _cause_label(self, role, detail=None):
        """Human-readable cause for an impact on a given collider role."""
        role = (role or "static").lower()
        if role == "wall" and detail in ("brick",):
            return "Brick Wall"
        if role == "wall":
            return "Glass Wall"
        # crate/barrel: sub_kind is type
        if role == "crate":
            return "Crate"
        if role == "barrel":
            return "Barrel"
        return IMPACT_CAUSES.get(role, "Impact").replace("Support ", "")

    def _record_joint_distortion(self, joint_name, over_angle, target_angle, axis, dt):
        """Record a dislocation event on the bones of a joint that was
        clamped far past its limit."""
        bones = JOINT_BONE_MAP.get(joint_name, ())
        if not bones:
            return
        severity = min(1.0, max(0.0, over_angle - 0.30) / 0.70)
        if severity <= 0.0:
            return
        touched = []
        for bone_name in bones:
            bone = BONE_BY_NAME.get(bone_name)
            if bone is None:
                continue
            record = self._trauma[bone_name]
            record["joint_torture"] = max(record["joint_torture"], over_angle)
            if bone.get("ligament"):
                # Ligament strain — never a dislocation.
                record["peak_g"] = max(record["peak_g"], 20.0 * severity + 10.0)
                record["impulse_ns"] += severity * 2.0
                if record["impact_cause"] is None:
                    record["impact_cause"] = "Joint Torque"
                touched.append(bone_name)
                continue
            record["dislocated"] = True
            peak_g = 22.0 * severity + 8.0
            record["peak_g"] = max(record["peak_g"], peak_g)
            record["impulse_ns"] += severity * 3.0
            if record["impact_cause"] is None:
                record["impact_cause"] = "Joint Torque"
            if record["timestamp"] is None:
                record["timestamp"] = self.elapsed
            touched.append(bone_name)
            record["grade"] = self._grade_for_record(bone_name, record)
        if touched and self._timeline is not None and len(self._timeline) < 300:
            self._timeline.append({
                "t": self.elapsed,
                "kind": "dislocation",
                "cause": "Joint Torque",
                "joint": joint_name,
                "bones": sorted(touched),
                "over_angle": round(over_angle, 2),
            })

    def _compliance_scale(self, joint_side):
        """Joint compliance multiplier — grows as related bones fracture.

        `joint_side` is e.g. 'thigh_l', 'upper_arm_l'.
        """
        factor = 1.0
        for bone_name, record in self._trauma.items():
            if record["grade"] in ("displaced", "comminuted"):
                if self._bone_belongs_to(bone_name, joint_side):
                    factor += 0.9
            elif record["grade"] in ("hairline", "dislocated"):
                if self._bone_belongs_to(bone_name, joint_side):
                    factor += 0.35
        return factor

    def _bone_belongs_to(self, bone_name, joint_side):
        # joint_side looks like 'thigh_l' / 'upper_arm_l' / 'neck' etc.
        head = bone_name.split("_")[0]
        parts = joint_side.split("_", 1)
        if len(parts) != 2:
            # e.g. 'neck' — matches cervical/atlas bones
            return head in ("atlas", "cervical")
        if joint_side.startswith("pelvis"):
            return head in ("iliac", "pubic", "hip", "sacrum")
        _joint, side = parts
        if side not in ("l", "r"):
            return False
        key = f"_{side}"
        if joint_side.startswith(("thigh", "shin")) and head in ("femur", "patella", "knee", "tibia", "fibula", "ankle", "foot"):
            return bone_name.endswith(key)
        if joint_side.startswith(("upper_arm", "forearm", "hand", "shoulder")) and head in ("humerus", "elbow", "radius", "ulna", "carpal", "metacarpal", "clavicle", "scapula", "ac"):
            return bone_name.endswith(key)
        return False

    def _grade_for_record(self, name, record):
        bone = BONE_BY_NAME.get(name)
        return grade_for(
            record["peak_g"],
            dislocated_joint=bool(record["dislocated"]),
            ligament=bool(bone and bone.get("ligament")),
        )

    def _settled_grade_for_bone(self, record, name=None):
        if name is None:
            return record.get("grade", "intact")
        grade = self._grade_for_record(name, record)
        record["grade"] = grade
        return grade

    def damage_report(self):
        """Structured per-bone damage report + itemized hospital bill."""
        per_zone = {
            zone: dict(info) for zone, info in self._zone_hits.items()
        }
        bones = {}
        for name, record in self._trauma.items():
            bones[name] = {
                "label": _bone_label(name),
                "grade": self._settled_grade_for_bone(record, name),
                "peak_g": record["peak_g"],
                "impulse_ns": record["impulse_ns"],
                "impact_cause": record["impact_cause"],
                "timestamp": record["timestamp"],
                "group": BONE_BY_NAME[name]["group"],
                "region": BONE_BY_NAME[name].get("region", ""),
                "dislocated": bool(record["dislocated"]),
            }
        records = {}
        for name, record in self._trauma.items():
            rec = dict(record)
            rec["grade"] = self._settled_grade_for_bone(rec, name)
            records[name] = rec
        from simulations.ragdoll.backend.hospital import build_hospital_bill
        soft_tissue = self.soft_tissue_report()
        soft_tissue["lacerations"] = getattr(self, "_lacerations", 0)
        bill = build_hospital_bill(
            ANATOMICAL_BONES,
            records,
            soft_tissue=soft_tissue,
            combo_multiplier=self._best_multiplier,
        )
        return {
            "hits": self._impact_count,
            "total_impact_speed": self._total_impact_speed,
            "peak_impact_speed": self.max_impact_speed,
            "per_zone": per_zone,
            "bones": bones,
            "timeline": sorted(self._timeline, key=lambda e: e["t"]),
            "hospital_bill": bill,
        }

    # -- main step ─────────────────────────────────────────────────────

    def _guard_non_finite(self):
        """Last-resort safety net: a poisoned node must never freeze the stream.

        Any node with non-finite position/velocity is reset to its spawn pose
        with zero velocity. This only triggers when physics has blown up, in
        which case it heals the rig instead of shipping NaN to clients.
        """
        spawn = self._spawn_positions if hasattr(self, "_spawn_positions") else None
        for name, node in self.nodes.items():
            v = node.velocity(PHYSICS_DT)
            finite = (
                all(math.isfinite(c) for c in (node.x, node.y, node.z, v[0], v[1], v[2]))
                and abs(node.x) < 1e7 and abs(node.y) < 1e7 and abs(node.z) < 1e7
            )
            if finite:
                continue
            base = spawn.get(name) if spawn else None
            node.x, node.y, node.z = (base if base else (0.0, 1.5, 0.0))
            node.set_velocity((0.0, 0.0, 0.0), PHYSICS_DT)

    def step(self):
        """Advance the ragdoll one 90 Hz tick; return bookkeeping dict."""
        if self.paused_before_launch or not self.launched:
            self._clear_contact_flags()
            return self.telemetry()

        # A settled ragdoll is fully at rest: zero residual velocities so the
        # body does not keep creeping along the floor (or micro-jitter) and
        # the state stops oscillating under slow polling.
        if self.settled:
            for node in self.nodes.values():
                node.set_velocity((0.0, 0.0, 0.0), PHYSICS_DT)
            self.steps += 1
            self.elapsed += PHYSICS_DT
            self._clear_contact_flags()
            self._step_world_props(PHYSICS_DT)
            self.settle_timer = 60.0
            return self.telemetry()

        max_speed = 0.0
        for node in self.nodes.values():
            max_speed = max(max_speed, _length(node.velocity(PHYSICS_DT)))
        n_sub = 1
        if max_speed > 4.0:
            n_sub = min(12, int(math.ceil(max_speed * PHYSICS_DT / 0.05)))
        dt_sub = PHYSICS_DT / n_sub

        for node in self.nodes.values():
            velocity = node.velocity(PHYSICS_DT)
            node.set_velocity(velocity, dt_sub)

        for _ in range(n_sub):
            self._integrate(dt_sub)
            pre_correction_vel = {
                node.name: node.velocity(dt_sub) for node in self.nodes.values()
            }
            for _ in range(12):
                self._enforce_bones()
                self._enforce_angles()
            self._enforce_pivot_integrity()
            for node in self.nodes.values():
                node.set_velocity(pre_correction_vel[node.name], dt_sub)
            self._apply_collisions(dt_sub)
            self._apply_contact_damping(dt_sub)

        self._guard_non_finite()
        self._apply_posture_springs()
        self._apply_limb_separation()
        self._post_separation_floor_clamp()

        for node in self.nodes.values():
            velocity = node.velocity(dt_sub)
            node.set_velocity(velocity, PHYSICS_DT)

        self.steps += 1
        self.elapsed += PHYSICS_DT
        self._clear_contact_flags()

        # Dynamic props, walls, debris, spinners and sweepers.
        self._step_world_props(PHYSICS_DT)

        cm = self.center_of_mass()
        initial = self._initial_cm
        if initial is not None:
            self.distance_from_start = _length(
                (cm[0] - initial[0], 0.0, cm[2] - initial[2])
            )
        self.max_height = max(self.max_height, max(node.y for node in self.nodes.values()))

        max_speed_now = 0.0
        for node in self.nodes.values():
            max_speed_now = max(max_speed_now, _length(node.velocity(PHYSICS_DT)))
        if self._launched_at is not None:
            self._elapsed_since_launch = self.elapsed - self._launched_at
            self._top_speed = max(self._top_speed, max_speed_now)
        if max_speed_now < 0.15:
            self.settle_timer += 1.0
        else:
            self.settle_timer = 0.0
        if self.settle_timer >= 60 and max_speed_now < 0.15:
            self.settled = True

        self._update_angular_velocities()

        return self.telemetry()

    def limb_angular_velocities(self):
        """Per-limb angular velocity (rad/s): {name: (wx, wy, wz)}."""
        return self._ang_vel

    def _update_angular_velocities(self):
        quats = {}
        for name in self.nodes:
            quats[name] = self.limb_orientation(name)
        delta = {}
        if self._prev_limb_quats is not None:
            dt = PHYSICS_DT
            for name, q in quats.items():
                pq = self._prev_limb_quats.get(name)
                if pq is None:
                    delta[name] = (0.0, 0.0, 0.0)
                    continue
                pqx, pqy, pqz, pqw = pq
                qx, qy, qz, qw = q
                # relative rotation conj(pq) x q
                rx = pqw * qx - pqx * qw - (pqy * qz - pqz * qy)
                ry = pqw * qy - pqy * qw - (pqz * qx - pqx * qz)
                rz = pqw * qz - pqz * qw - (pqx * qy - pqy * qx)
                wx = 2.0 * rx / dt
                wy = 2.0 * ry / dt
                wz = 2.0 * rz / dt
                mag = (wx * wx + wy * wy + wz * wz) ** 0.5
                if mag > 60.0:
                    scale = 60.0 / mag
                    wx *= scale
                    wy *= scale
                    wz *= scale
                delta[name] = (wx, wy, wz)
        self._ang_vel = delta
        self._prev_limb_quats = quats

    # -- step internals ────────────────────────────────────────────────

    def _integrate(self, dt):
        for node in self.nodes.values():
            v = node.velocity(dt)
            speed = _length(v)
            # Per-limb, cross-section-scaled drag that also thins with speed:
            # large limbs couple harder to the airstream, and faster limbs
            # see near-quadratic drag.
            k = NODE_DRAG.get(node.name, DRAG_COEFFICIENT)
            drag_factor = math.exp(-k * (0.55 + speed * 0.14) * dt)
            v = (
                v[0] * drag_factor,
                (v[1] - GRAVITY * dt) * drag_factor,
                v[2] * drag_factor,
            )
            node.x += v[0] * dt
            node.y += v[1] * dt
            node.z += v[2] * dt
            node.set_velocity(v, dt)

    def _enforce_bones(self):
        from simulations.ragdoll.backend.models import BONES as _BONES
        for parent_name, child_name, length in _BONES:
            p = self.nodes.get(parent_name)
            c = self.nodes.get(child_name)
            if p is None or c is None:
                continue
            d = (c.x - p.x, c.y - p.y, c.z - p.z)
            current_len = _length(d)
            if current_len < 1e-9:
                continue
            # Fractured limbs are looser — increasing joint compliance.
            joint_name = child_name if child_name in self.nodes else parent_name
            # Cap the PBD correction factor: error*compliance must stay below
            # 1.0 or the bond over-corrects through zero and feeds back
            # explosively (this is what blew up long physics runs).
            compliance = min(0.90, BONE_COMPLIANCE * (1.0 + 0.55 * self._side_compliance(joint_name)))
            error = (current_len - length) / current_len
            error = max(-0.95, min(0.95, error))
            total_mass = p.mass + c.mass
            p_weight = c.mass / total_mass
            c_weight = p.mass / total_mass
            p.x += d[0] * error * p_weight * compliance
            p.y += d[1] * error * p_weight * compliance
            p.z += d[2] * error * p_weight * compliance
            c.x -= d[0] * error * c_weight * compliance
            c.y -= d[1] * error * c_weight * compliance
            c.z -= d[2] * error * c_weight * compliance

    def _side_compliance(self, node_name):
        """Extra compliance from fractured bones on this limb."""
        total = 0.0
        for bone_name, record in self._trauma.items():
            if record["grade"] in ("displaced", "comminuted"):
                if self._bone_belongs_to(bone_name, node_name):
                    total += 1.0
            elif record["grade"] in ("hairline", "dislocated"):
                if self._bone_belongs_to(bone_name, node_name):
                    total += 0.5
        return total

    def _enforce_pivot_integrity(self):
        """Exact zero-slop snap pass on every bony segment.

        The PBD relaxation loop above reduces (but does not fully eliminate)
        bond length error; this exact pass guarantees the reported pivot
        error stays at ~0 mm each substep. Fractured limbs are allowed a
        small residual slop (0.5-1.5 mm) to feel natural.
        """
        from simulations.ragdoll.backend.models import BONES as _BONES
        err = 0.0
        for parent_name, child_name, length in _BONES:
            p = self.nodes.get(parent_name)
            c = self.nodes.get(child_name)
            if p is None or c is None:
                continue
            d = (c.x - p.x, c.y - p.y, c.z - p.z)
            current_len = _length(d)
            if current_len < 1e-9:
                continue
            # Fractured limbs keep a compliant residual.
            joint_name = child_name if child_name in self.nodes else parent_name
            compliance = max(0.50, min(0.95, 1.0 - min(0.45, 0.55 * self._side_compliance(joint_name))))
            target = length * (1.0 - 0.02 * min(1.0, self._side_compliance(joint_name)))
            error = (current_len - target) / current_len
            error = max(-0.95, min(0.95, error))
            err = max(err, abs(error) * current_len)
            if abs(error) < 5e-4:
                continue
            total_mass = p.mass + c.mass
            p_weight = c.mass / total_mass
            c_weight = p.mass / total_mass
            p.x += d[0] * error * p_weight * compliance
            p.y += d[1] * error * p_weight * compliance
            p.z += d[2] * error * p_weight * compliance
            c.x -= d[0] * error * c_weight * compliance
            c.y -= d[1] * error * c_weight * compliance
            c.z -= d[2] * error * c_weight * compliance
        self._pivot_error = err

    def _enforce_angles(self):
        from simulations.ragdoll.backend.models import JOINT_ANGLE_LIMITS as _LIMITS
        for (joint_name, parent_name, child_name, min_angle, max_angle) in _LIMITS:
            joint = self.nodes.get(joint_name)
            parent = self.nodes.get(parent_name)
            child = self.nodes.get(child_name)
            if joint is None or parent is None or child is None:
                continue
            vp = (parent.x - joint.x, parent.y - joint.y, parent.z - joint.z)
            vc = (child.x - joint.x, child.y - joint.y, child.z - joint.z)
            len_p = _length(vp)
            len_c = _length(vc)
            if len_p < 1e-8 or len_c < 1e-8:
                continue
            u_p = (vp[0] / len_p, vp[1] / len_p, vp[2] / len_p)
            u_c = (vc[0] / len_c, vc[1] / len_c, vc[2] / len_c)
            cos_angle = max(-1.0, min(1.0, _dot(u_p, u_c)))
            angle = math.acos(cos_angle)
            if min_angle <= angle <= max_angle:
                continue
            target = min_angle if angle < min_angle else max_angle
            # Record dislocation when the joint was driven hard past its limit.
            over = abs(angle - target)
            self._record_joint_distortion(joint_name, over, target, (u_p, u_c), None)
            perp = (
                u_c[0] - cos_angle * u_p[0],
                u_c[1] - cos_angle * u_p[1],
                u_c[2] - cos_angle * u_p[2],
            )
            norm_perp = _length(perp)
            if norm_perp >= 1e-6:
                perp = (perp[0] / norm_perp, perp[1] / norm_perp, perp[2] / norm_perp)
                side = 1.0 if _dot(perp, u_c) >= 0.0 else -1.0
            else:
                reference = (1.0, 0.0, 0.0) if abs(u_p[0]) < 0.9 else (0.0, 1.0, 0.0)
                perp = _cross(reference, u_p)
                norm_perp = _length(perp)
                if norm_perp < 1e-6:
                    continue
                perp = (perp[0] / norm_perp, perp[1] / norm_perp, perp[2] / norm_perp)
                side = 1.0
            new_dir = (
                math.cos(target) * u_p[0] + side * math.sin(target) * perp[0],
                math.cos(target) * u_p[1] + side * math.sin(target) * perp[1],
                math.cos(target) * u_p[2] + side * math.sin(target) * perp[2],
            )
            new_dir = _normalize(new_dir)
            child.x = joint.x + new_dir[0] * len_c
            child.y = joint.y + new_dir[1] * len_c
            child.z = joint.z + new_dir[2] * len_c

    # -- posture & separation ───────────────────────────────────────────

    # Natural airborne reflex targets (angle at the joint, radians).
    _POSTURE_TARGETS = (
        ("neck", "upper_chest", "head", 2.80),
        ("shoulder_l", "upper_chest", "upper_arm_l", 1.75),
        ("shoulder_r", "upper_chest", "upper_arm_r", 1.75),
        ("upper_arm_l", "shoulder_l", "forearm_l", 2.30),
        ("upper_arm_r", "shoulder_r", "forearm_r", 2.30),
        ("thigh_l", "pelvis", "shin_l", 2.05),
        ("thigh_r", "pelvis", "shin_r", 2.05),
    )

    def _apply_posture_springs(self):
        """Passive muscle-tone springs toward a natural airborne reflex pose.

        Knees slightly bent, elbows slightly flexed, shoulders open and the
        spine gently stacked — keeps the ragdoll from locking into a stiff
        board or tangling mid-air. No-op when settled or before launch.
        """
        if self.paused_before_launch or not self.launched:
            return
        if self.settled:
            return

        # Only apply muscle-tone while the ragdoll is airborne; on the ground
        # and near rest the joint limits + collisions do the work.
        max_speed = 0.0
        for node in self.nodes.values():
            v = node.velocity(PHYSICS_DT)
            max_speed = max(max_speed, _length(v))
        if max_speed < 0.30:
            return

        def _rotate_child_toward(joint, vp_dir, target):
            child = self.nodes.get(child_name)
            # direction from joint to child
            vc = (child.x - joint.x, child.y - joint.y, child.z - joint.z)
            vc_len = _length(vc)
            if vc_len < 1e-6:
                return
            u_c = (vc[0] / vc_len, vc[1] / vc_len, vc[2] / vc_len)
            u_p = vp_dir
            cos_a = max(-1.0, min(1.0, _dot(u_p, u_c)))
            angle = math.acos(cos_a)
            error = target - angle
            if abs(error) < 0.01:
                return
            rot = max(-0.10, min(0.10, error * 0.18))
            axis = _cross(u_p, u_c)
            axis_len = _length(axis)
            if axis_len < 1e-6:
                # Child antipodal/parallel to the parent (e.g. straight-up
                # spawn pose): cross gives no rotation axis — pick any
                # perpendicular axis so the spring does not stall.
                reference = (1.0, 0.0, 0.0) if abs(u_p[0]) < 0.9 else (0.0, 1.0, 0.0)
                axis = _cross(reference, u_p)
                axis_len = _length(axis)
                if axis_len < 1e-6:
                    return
                axis = (axis[0] / axis_len, axis[1] / axis_len, axis[2] / axis_len)
            axis = (axis[0] / axis_len, axis[1] / axis_len, axis[2] / axis_len)
            cos_r = math.cos(rot)
            sin_r = math.sin(rot)
            # Rodrigues rotation of vc about axis by rot
            v_cross = _cross(axis, vc)
            dot = _dot(axis, vc)
            new_vc = (
                vc[0] * cos_r + v_cross[0] * sin_r + axis[0] * dot * (1.0 - cos_r),
                vc[1] * cos_r + v_cross[1] * sin_r + axis[1] * dot * (1.0 - cos_r),
                vc[2] * cos_r + v_cross[2] * sin_r + axis[2] * dot * (1.0 - cos_r),
            )
            child.x = joint.x + new_vc[0]
            child.y = joint.y + new_vc[1]
            child.z = joint.z + new_vc[2]

        for joint_name, parent_name, child_name, target in self._POSTURE_TARGETS:
            joint = self.nodes.get(joint_name)
            parent = self.nodes.get(parent_name)
            child = self.nodes.get(child_name)
            if joint is None or parent is None or child is None:
                continue
            vp = (parent.x - joint.x, parent.y - joint.y, parent.z - joint.z)
            vp_len = _length(vp)
            if vp_len < 1e-6:
                continue
            u_p = (vp[0] / vp_len, vp[1] / vp_len, vp[2] / vp_len)
            _rotate_child_toward(joint, u_p, target)

        # NOTE: no world-space torso/spine stacking here — that was an upright
        # freeze (the torso stayed perfectly vertical during flight). Muscle
        # tone stays strictly local to joint angles.

    _TORSO_NODES = ("neck", "upper_chest", "mid_torso", "pelvis")
    _LIMB_NODES = ("shoulder_l", "shoulder_r", "upper_arm_l", "upper_arm_r",
                   "forearm_l", "forearm_r", "hand_l", "hand_r",
                   "thigh_l", "thigh_r", "shin_l", "shin_r",
                   "foot_l", "foot_r")

    def _post_separation_floor_clamp(self):
        """Keep separation pushes from driving nodes below the ground plane."""
        for node in self.nodes.values():
            floor = self.ground_y + node.r
            if node.y < floor:
                node.y = floor
                v = node.velocity(PHYSICS_DT)
                if v[1] < 0.0:
                    node.set_velocity((v[0], 0.0, v[2]), PHYSICS_DT)

    def _apply_limb_separation(self):
        """Push non-bonded limb/torso nodes apart when they overlap too much.

        Keeps arms and legs from clipping inside the chest or each other,
        settling naturally under gravity onto the ground contour.
        """
        if self.paused_before_launch or not self.launched:
            return
        nodes = self.nodes
        # Exclude parent-child pairs (the 18 BONES).
        from simulations.ragdoll.backend.models import BONES as _BONES
        bonded = set()
        for parent_name, child_name, _length_ in _BONES:
            bonded.add((parent_name, child_name))
            bonded.add((child_name, parent_name))

        def _push(a_name, b_name, influence):
            a = nodes.get(a_name); b = nodes.get(b_name)
            if a is None or b is None:
                return
            d = (b.x - a.x, b.y - a.y, b.z - a.z)
            dist = _length(d)
            min_dist = (a.r + b.r) * influence
            if dist < 1e-6:
                # Overlapping exactly — nudge along +x to break the tie.
                d = (0.001, 0.0, 0.0)
                dist = 0.001
            if dist >= min_dist:
                return
            push = (min_dist - dist) / 2.0
            ux = d[0] / dist; uy = d[1] / dist; uz = d[2] / dist
            a.x -= ux * push; a.y -= uy * push; a.z -= uz * push
            b.x += ux * push; b.y += uy * push; b.z += uz * push

        nodes_list = list(nodes)
        for i, a_name in enumerate(nodes_list):
            for b_name in nodes_list[i + 1:]:
                if (a_name, b_name) in bonded:
                    continue
                a, b = nodes[a_name], nodes[b_name]
                a_torso = a_name in self._TORSO_NODES
                b_torso = b_name in self._TORSO_NODES
                a_limb = a_name in self._LIMB_NODES
                b_limb = b_name in self._LIMB_NODES
                if not (a_limb or b_limb):
                    continue
                # Torso↔limb and limb↔limb separation
                if a_torso and b_torso:
                    continue
                _push(a_name, b_name, 0.55)

    def _apply_contact_damping(self, dt):
        for node in self.nodes.values():
            v = node.velocity(dt)
            damp = CONTACT_FLEXION_DAMPING if node._in_contact else SOFT_TISSUE_DAMPING
            factor = math.exp(-damp * dt)
            node.set_velocity((v[0] * factor, v[1] * factor, v[2] * factor), dt)
            # Tangential sliding across ground/ramps leaves road-rash abrasion.
            if node._in_contact and node._in_contact_surface in ("ground", "ramp", "stair"):
                tangent_speed = math.hypot(v[0], v[2])
                if tangent_speed >= ABRASION_MIN_SPEED:
                    st = self._soft_tissue.get(node.name)
                    if st is not None:
                        st["abrasion"] = min(1.0, st["abrasion"] + tangent_speed * dt * ABRASION_RATE)
                        st["last_impact_t"] = self.elapsed

    # -- collisions ──────────────────────────────────────────────────────

    def _active_colliders(self):
        """Static colliders + spinner/sweeper boxes at the current tick."""
        colliders = list(self.static_colliders)
        elapsed = self.elapsed
        for spinner in self.spinners:
            theta = spinner["phase"] + spinner["speed"] * elapsed
            pivot = spinner["pivot"]
            length = spinner["length"]
            half = length * 0.5
            off_x = math.sin(theta) * half
            off_y = -math.cos(theta) * half
            center = (pivot[0] + off_x, pivot[1] + off_y, pivot[2])
            # center velocity
            center_v = (
                length * 0.5 * spinner["speed"] * math.cos(theta),
                length * 0.5 * spinner["speed"] * math.sin(theta),
                0.0,
            )
            colliders.append({
                "name": spinner["name"],
                "role": "spinner",
                "center": list(center),
                "size": [spinner["width"], length, spinner["depth"]],
                "rotation_x": theta,
                "rotation_axis": "z",
                "vel": center_v,
                "color": spinner.get("color"),
            })
        for sweeper in self.sweepers:
            phase = sweeper.get("phase", 0.0)
            speed = sweeper.get("speed", 1.5)
            amplitude = sweeper.get("amplitude", 2.0)
            center = sweeper["center"]
            cx = center[0] + amplitude * math.sin(speed * elapsed + phase)
            vx = amplitude * speed * math.cos(speed * elapsed + phase)
            colliders.append({
                "name": sweeper["name"],
                "role": "sweep",
                "center": [cx, center[1], center[2]],
                "size": list(sweeper["size"]),
                "rotation_x": 0.0,
                "rotation_axis": "x",
                "vel": (vx, 0.0, 0.0),
                "color": sweeper.get("color"),
            })
        return colliders

    def _apply_collisions(self, dt):
        for node in self.nodes.values():
            node._in_contact = False
            node._in_contact_surface = None
            for collider in self._active_colliders():
                self._collide_node(node, collider, dt)
            for prop in self.props:
                if prop.is_alive():
                    self._collide_node_with_prop(node, prop, dt)
            self._apply_ground_rest(node, dt)

    def _collide_node(self, node, collider, dt):
        """Push one node out of an oriented box and update its velocity."""
        cx, cy, cz = collider["center"]
        sx, sy, sz = collider["size"]
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        rot_x = collider.get("rotation_x", 0.0)
        axis = collider.get("rotation_axis", "x")

        dx = node.x - cx
        dy = node.y - cy
        dz = node.z - cz

        v_pre = node.velocity(dt)
        collider_vel = collider.get("vel")

        if axis == "z":
            cos_t = math.cos(rot_x)
            sin_t = math.sin(rot_x)
            lx = cos_t * dx + sin_t * dy
            ly = -sin_t * dx + cos_t * dy
            lz = dz
        else:
            cos_t = math.cos(rot_x)
            sin_t = math.sin(rot_x)
            lx = dx
            ly = dy * cos_t + dz * sin_t
            lz = -dy * sin_t + dz * cos_t

        r = node.r
        closest_lx = max(-hx, min(hx, lx))
        closest_ly = max(-hy, min(hy, ly))
        closest_lz = max(-hz, min(hz, lz))
        d_lx = lx - closest_lx
        d_ly = ly - closest_ly
        d_lz = lz - closest_lz
        d_local = math.sqrt(d_lx * d_lx + d_ly * d_ly + d_lz * d_lz)

        if d_local > r:
            return None

        penetration = r - d_local
        if d_local < 1e-9:
            pen = (hx + r - abs(lx), hy + r - abs(ly), hz + r - abs(lz))
            idx = min(range(3), key=lambda i: pen[i])
            if idx == 0:
                local_normal = (1.0 if lx >= 0.0 else -1.0, 0.0, 0.0)
                hit_depth = pen[0]
            elif idx == 1:
                local_normal = (0.0, 1.0 if ly >= 0.0 else -1.0, 0.0)
                hit_depth = pen[1]
            else:
                local_normal = (0.0, 0.0, 1.0 if lz >= 0.0 else -1.0)
                hit_depth = pen[2]
        else:
            local_normal = (d_lx / d_local, d_ly / d_local, d_lz / d_local)
            hit_depth = penetration

        # local -> world normal
        if axis == "z":
            wx = local_normal[0] * cos_t - local_normal[1] * sin_t
            wy = local_normal[0] * sin_t + local_normal[1] * cos_t
            wz = local_normal[2]
        else:
            wx = local_normal[0]
            wy = local_normal[1] * cos_t - local_normal[2] * sin_t
            wz = local_normal[1] * sin_t + local_normal[2] * cos_t
        world_normal = _normalize((wx, wy, wz))

        # Surface velocity (moving spinner/sweeper).
        if collider_vel is not None:
            rel = (v_pre[0] - collider_vel[0], v_pre[1] - collider_vel[1], v_pre[2] - collider_vel[2])
        else:
            rel = v_pre
        vn = _dot(rel, world_normal)
        impact = -vn  # positive = moving into the surface

        tangent = (
            rel[0] - world_normal[0] * vn,
            rel[1] - world_normal[1] * vn,
            rel[2] - world_normal[2] * vn,
        )

        node.x += world_normal[0] * hit_depth
        node.y += world_normal[1] * hit_depth
        node.z += world_normal[2] * hit_depth

        surface_role = collider["role"]
        if surface_role == "ground":
            tangent_damp = GROUND_FRICTION
            restitution = GROUND_RESTITUTION
        elif surface_role == "ramp":
            tangent_damp = RAMP_FRICTION
            restitution = RAMP_RESTITUTION
        elif surface_role == "bounce":
            tangent_damp = 0.8
            restitution = 0.72
        else:
            tangent_damp = LAUNCHER_FRICTION
            restitution = LAUNCHER_RESTITUTION

        tangent = (
            tangent[0] * math.exp(-tangent_damp * dt),
            tangent[1] * math.exp(-tangent_damp * dt),
            tangent[2] * math.exp(-tangent_damp * dt),
        )

        if impact < REST_VELOCITY_THRESHOLD:
            vn_out = 0.0
        else:
            vn_out = min(MAX_RESTITUTION, restitution) * impact
        if impact <= 0.0:
            vn_out = 0.0

        if surface_role == "bounce" and impact > REST_VELOCITY_THRESHOLD:
            vn_out = min(11.0, vn_out * 1.7 + 6.5)

        new_v = (
            tangent[0] + world_normal[0] * vn_out,
            tangent[1] + world_normal[1] * vn_out,
            tangent[2] + world_normal[2] * vn_out,
        )
        if collider_vel is not None:
            new_v = (
                new_v[0] + collider_vel[0],
                new_v[1] + collider_vel[1],
                new_v[2] + collider_vel[2],
            )

        node.set_velocity(new_v, dt)
        node._in_contact = True
        node._in_contact_surface = surface_role

        if impact >= IMPACT_THRESHOLD:
            self.max_impact_speed = max(self.max_impact_speed, impact)
            self._record_impact_damage(node, surface_role, impact, world_normal)
            if surface_role == "ground":
                self.ground_hits += 1
                self._note_ground_contact()
            elif surface_role in ("ramp", "stair"):
                self.ramp_hits += 1
            elif surface_role == "launcher":
                self.launcher_hits += 1
            else:
                self.obstacle_hits += 1
        return (impact, world_normal, hit_depth, surface_role)

    def _apply_ground_rest(self, node, dt):
        if node._in_contact:
            return
        if node.y > node.r + GROUND_REST_EPSILON:
            return

        v = node.velocity(dt)
        impact = -v[1]
        if impact >= 1.0:
            self.max_impact_speed = max(self.max_impact_speed, impact)
            self._record_impact_damage(
                node, "ground", impact, (0.0, 1.0, 0.0)
            )
            self.ground_hits += 1
            self._note_ground_contact()

        if node.y < node.r:
            node.y = node.r

        fric = math.exp(-GROUND_FRICTION * dt)
        factor = math.exp(-CONTACT_FLEXION_DAMPING * dt)
        node.set_velocity((v[0] * fric * factor, 0.0, v[2] * fric * factor), dt)
        node._in_contact = True
        node._in_contact_surface = "ground"

    def _collide_node_with_prop(self, node, prop, dt):
        """Push a node out of a dynamic prop (crate/barrel/wall)."""
        dx = node.x - prop.center[0]
        dy = node.y - prop.center[1]
        dz = node.z - prop.center[2]
        hx = prop.size[0] * 0.5 + node.r
        hy = prop.size[1] * 0.5 + node.r
        hz = prop.size[2] * 0.5 + node.r
        if abs(dx) > hx or abs(dy) > hy or abs(dz) > hz:
            return None

        pen_x = hx - abs(dx)
        pen_y = hy - abs(dy)
        pen_z = hz - abs(dz)
        min_pen = min(pen_x, pen_y, pen_z)
        if min_pen == pen_x:
            axis = (1, 0, 0)
            sign = 1.0 if dx >= 0.0 else -1.0
        elif min_pen == pen_y:
            axis = (0, 1, 0)
            sign = 1.0 if dy >= 0.0 else -1.0
        else:
            axis = (0, 0, 1)
            sign = 1.0 if dz >= 0.0 else -1.0
        normal = (axis[0] * sign, axis[1] * sign, axis[2] * sign)

        v_pre = node.velocity(dt)
        prop_v = (prop.vx, prop.vy, prop.vz)
        rel = (
            v_pre[0] - prop_v[0],
            v_pre[1] - prop_v[1],
            v_pre[2] - prop_v[2],
        )
        vn = _dot(rel, normal)
        impact = -vn

        # Push node out.
        node.x += normal[0] * min_pen
        node.y += normal[1] * min_pen
        node.z += normal[2] * min_pen

        # Momentum transfer to the prop (approx: node loses speed).
        if impact > 0.0:
            ref_mass = node.mass + prop.mass
            transfer_x = rel[0] * (node.mass / ref_mass)
            prop.vx += transfer_x * 0.85
            prop.vy += rel[1] * (node.mass / ref_mass) * 0.85
            prop.vz += rel[2] * (node.mass / ref_mass) * 0.85
            if prop.kind == "crate":
                lateral = abs(rel[0]) * abs(rel[0]) + abs(rel[2]) * abs(rel[2])
                if lateral > CRATE_TOPPLING_IMPLUSE:
                    prop.omega_x += (rel[2] * 0.9 + rel[1] * 0.25) * 0.25
                    prop.omega_z += (rel[0] * 0.9 + rel[1] * 0.25) * 0.25
            elif prop.kind == "barrel":
                prop.omega_x += rel[2] * 0.5
                prop.omega_z += rel[0] * 0.5

        tangent = (
            rel[0] - normal[0] * vn,
            rel[1] - normal[1] * vn,
            rel[2] - normal[2] * vn,
        )
        if impact < REST_VELOCITY_THRESHOLD:
            vn_out = 0.0
        else:
            vn_out = min(0.30, 0.25) * impact
        if impact <= 0.0:
            vn_out = 0.0
        node.set_velocity(
            (prop_v[0] + tangent[0] + normal[0] * vn_out,
             tangent[1] + normal[1] * vn_out + prop_v[1],
             prop_v[2] + tangent[2] + normal[2] * vn_out),
            dt,
        )
        node._in_contact = True
        node._in_contact_surface = prop.kind

        if impact >= IMPACT_THRESHOLD:
            prop.settled = False
            prop._settle_ticks = 0
            self.max_impact_speed = max(self.max_impact_speed, impact)
            self._record_impact_damage(node, prop.kind, impact, normal, prop.sub_kind)
            prop.hits += 1
            prop.impact_total += impact * node.mass
            prop.impact_peak = max(prop.impact_peak, impact)
            self.obstacle_hits += 1
            if prop.kind == "wall":
                prop.integrity -= impact * 8.0
                if prop.integrity <= 0.0 or prop.impact_peak >= WALL_BREAK_PEAK:
                    self._shatter_wall(prop, normal)
        return (impact, normal, min_pen, prop.kind)

    def _shatter_wall(self, wall, direction=(0.0, 1.0, 0.0)):
        """Break a wall into debris shards; momentum-conserving."""
        if wall.shattered:
            return
        wall.shattered = True
        wall.vx = 0.0
        wall.vy = 0.0
        wall.vz = 0.0
        self._obstacles_smashed += 1
        shards = _debris_from_wall(wall, direction, self._rng)
        for shard in shards:
            if len(self.debris) >= DEBRIS_MAX:
                break
            self.debris.append(shard)

    # -- world props, debris ────────────────────────────────────────────

    def _step_world_props(self, dt):
        # Walls are static architecture (only shatter); crates/barrels are dynamic.
        for prop in self.props:
            if prop.kind == "wall":
                continue
            if not prop.is_alive() or prop.settled:
                continue
            # Gravity.
            prop.vy -= GRAVITY * dt
            # Damping.
            drag = math.exp(-PROP_DAMPING * dt)
            prop.vx *= drag
            prop.vz *= drag
            # Angular drag.
            prop.omega_x *= math.exp(-2.5 * dt)
            prop.omega_z *= math.exp(-2.5 * dt)
            prop.center[0] += prop.vx * dt
            prop.center[1] += prop.vy * dt
            prop.center[2] += prop.vz * dt
            prop.angle_x = (prop.angle_x + prop.omega_x * dt) % (2.0 * math.pi)
            prop.angle_z = (prop.angle_z + prop.omega_z * dt) % (2.0 * math.pi)

            # Static collider support (ground, steps, beams, ...).
            support = self._support_top_for_prop(prop)
            if support is not None:
                bottom = prop.center[1] - prop.size[1] * 0.5
                if bottom <= support + 0.001:
                    prop.center[1] = support + prop.size[1] * 0.5
                    if prop.vy < 0.0:
                        prop.vy = 0.0
                    prop.vx *= math.exp(-8.0 * dt)
                    prop.vz *= math.exp(-8.0 * dt)
                    prop.omega_x = 0.0
                    prop.omega_z = 0.0
                    prop._settle_ticks += 1
                    if prop._settle_ticks > 30:
                        prop.settled = True
                    if prop.settled:
                        continue
            else:
                prop._settle_ticks = 0

            # Stay in world bounds laterally — never tunnel through the world.
            if abs(prop.center[0]) > 60.0:
                prop.center[0] = 0.0 if abs(prop.center[0]) > 70.0 else prop.center[0] * 0.5
                prop.vx *= -0.25
            if abs(prop.center[2]) > 90.0:
                prop.center[2] = 90.0 if prop.center[2] > 0.0 else -90.0
                prop.vz *= -0.25

        # Debris shards: gravity + ground rest.
        ground = self.ground
        gtop = 0.0
        for shard in self.debris:
            if shard.settled:
                continue
            shard.vy -= GRAVITY * dt
            shard.x += shard.vx * dt
            shard.y += shard.vy * dt
            shard.z += shard.vz * dt
            shard.angle_x += shard.omega_x * dt
            shard.angle_z += shard.omega_z * dt
            shard.omega_x *= 0.985
            shard.omega_z *= 0.985
            bottom = shard.y - shard.size[1] * 0.5
            if bottom < gtop:
                shard.y = gtop + shard.size[1] * 0.5
                if abs(shard.vy) > 1.0:
                    shard.vy = -shard.vy * 0.18
                    shard.vx *= 0.6
                    shard.vz *= 0.6
                    shard.omega_x *= 0.5
                    shard.omega_z *= 0.5
                else:
                    shard.vy = 0.0
                    shard.vx *= 0.85
                    shard.vz *= 0.85
                    shard.settled = True
                    continue

            if abs(shard.vx) < 0.05 and abs(shard.vz) < 0.05:
                shard._settle_ticks += 1
                if shard._settle_ticks > 30:
                    shard.settled = True
            else:
                shard._settle_ticks = 0

            if abs(shard.x) > 60.0:
                shard.vx *= -0.3
                shard.x = 60.0 if shard.x > 0 else -60.0
            if abs(shard.z) > 90.0:
                shard.vz *= -0.3
                shard.z = 90.0 if shard.z > 0 else -90.0

        # Prop-vs-prop topple: lateral collision between stacked crates.
        alive = [p for p in self.props if p.is_alive() and not p.settled]
        for i in range(len(alive)):
            for j in range(i + 1, len(alive)):
                self._resolve_prop_pair(alive[i], alive[j])

    def _prop_is_within_bounds(self, prop, col):
        cx, cy, cz = col["center"]
        sx, sy, sz = col["size"]
        rot = col.get("rotation_x", 0.0)
        if abs(prop.center[0] - cx) > sx * 0.5 + prop.size[0] * 0.25:
            return None
        if abs(prop.center[2] - cz) > sz * 0.5 + prop.size[2] * 0.25:
            return None
        top = cy + sy * 0.5
        if abs(rot) > 1e-6:
            top = cy + sy * 0.5 * math.cos(rot) + abs(prop.center[2] - cz) * math.sin(rot)
        return top

    def _support_top_for_prop(self, prop):
        """Highest support surface under the prop (ground, statics, props)."""
        best = 0.0 if (prop.center[1] - prop.size[1] * 0.5) < 0.5 or True else None
        for col in self.static_colliders:
            top = self._prop_is_within_bounds(prop, col)
            if top is None:
                continue
            if top <= prop.center[1] - prop.size[1] * 0.5 + 0.05:
                best = max(best, top) if best is not None else top
        for other in self.props:
            if other is prop or not other.is_alive():
                continue
            if abs(prop.center[0] - other.center[0]) > (prop.size[0] + other.size[0]) * 0.5:
                continue
            if abs(prop.center[2] - other.center[2]) > (prop.size[2] + other.size[2]) * 0.5:
                continue
            top = other.center[1] + other.size[1] * 0.5
            if top <= prop.center[1] - prop.size[1] * 0.5 + 0.05:
                best = max(best, top) if best is not None else top
        return best

    def _resolve_prop_pair(self, a, b):
        dx = a.center[0] - b.center[0]
        dy = a.center[1] - b.center[1]
        dz = a.center[2] - b.center[2]
        hx = (a.size[0] + b.size[0]) * 0.5
        hy = (a.size[1] + b.size[1]) * 0.5
        hz = (a.size[2] + b.size[2]) * 0.5
        if abs(dx) >= hx or abs(dy) >= hy or abs(dz) >= hz:
            return
        pen_x = hx - abs(dx)
        pen_y = hy - abs(dy)
        pen_z = hz - abs(dz)
        min_pen = min(pen_x, pen_y, pen_z)
        if min_pen == pen_y:
            # Overlap mostly vertical — separate along Y.
            sign = 1.0 if dy >= 0.0 else -1.0
            a.center[1] += sign * min_pen * 0.5
            b.center[1] -= sign * min_pen * 0.5
            # Top crate falls off the bottom one.
            if dy > 0.0:
                # a is above b; a will fall — keep velocity.
                a.vy -= 1.5
            elif dy < 0.0:
                b.vy -= 1.5
            # Push bottom crate sideways? no — topple is angular.
            return
        if min_pen == pen_x:
            sign = 1.0 if dx >= 0.0 else -1.0
            a.center[0] += sign * min_pen * 0.5
            b.center[0] -= sign * min_pen * 0.5
            # Angular topple for the pushed crate(s).
            push = 1.5 if abs(a.vx) > abs(b.vx) else 1.5
            a.omega_z += sign * 0.25
            b.omega_z += -sign * 0.25
        else:
            sign = 1.0 if dz >= 0.0 else -1.0
            a.center[2] += sign * min_pen * 0.5
            b.center[2] -= sign * min_pen * 0.5
            if abs(a.vz) >= abs(b.vz):
                a.omega_x += sign * 0.25
            b.omega_x += -sign * 0.25

    # -- telemetry / report / preview ───────────────────────────────────

    def telemetry(self):
        cm = self.center_of_mass()
        vel = self.cm_velocity()
        ys = [node.y for node in self.nodes.values()]
        min_bone, max_bone = self.bone_lengths()
        seg = self.segment_directions()
        return {
            "center_of_mass_x": cm[0],
            "center_of_mass_y": cm[1],
            "center_of_mass_z": cm[2],
            "velocity_x": vel[0],
            "velocity_y": vel[1],
            "velocity_z": vel[2],
            "speed": _length(vel),
            "max_node_y": max(ys) if ys else 0.0,
            "min_node_y": min(ys) if ys else 0.0,
            "max_height": self.max_height,
            "max_impact_speed": self.max_impact_speed,
            "distance_from_start": self.distance_from_start,
            "ground_hits": self.ground_hits,
            "ramp_hits": self.ramp_hits,
            "launcher_hits": self.launcher_hits,
            "obstacle_hits": self.obstacle_hits,
            "settled": self.settled,
            "pre_launch": not self.launched,
            "steps": self.steps,
            "kinetic_energy": self.kinetic_energy(),
            "bone_length_min": min_bone,
            "bone_length_max": max_bone,
            "segment_direction_x": seg[0],
            "segment_direction_y": seg[1],
            "segment_direction_z": seg[2],
            "elapsed": self.elapsed,
            "pivot_error": round(self._pivot_error, 4),
            "air_time": round(self._air_time, 2),
            "max_height_abs": round(self.max_height, 2),
            "top_speed_kmh": round(self._top_speed * 3.6, 1),
            "obstacles_smashed": self._obstacles_smashed,
            "combo_multiplier": self._current_multiplier,
            "best_combo_multiplier": self._best_multiplier,
        }

    def preview_arc(self, steps=96, dt_preview=0.045, max_time=5.0, velocity=None):
        """Parabolic trajectory preview from the spawn pose.

        Accepts an explicit 3D velocity (slingshot launch); without it the
        configured preset is used.
        """
        if velocity is not None:
            try:
                launch_velocity = (float(velocity[0]), float(velocity[1]), float(velocity[2]))
            except (TypeError, ValueError, IndexError):
                launch_velocity = (0.0, 0.0, 0.0)
        else:
            preset = clamp_preset(self.preset)
            pitch = math.radians(preset["angle_deg"])
            yaw = math.radians(preset["yaw_deg"])
            power = preset["power_mps"]
            forward = (
                math.sin(yaw) * math.cos(pitch),
                math.sin(pitch),
                math.cos(yaw) * math.cos(pitch),
            )
            launch_velocity = (forward[0] * power, forward[1] * power, forward[2] * power)
        cm0 = self._initial_cm or self.center_of_mass()
        arc = []
        # Exact analytic landing time: y(t) = cm_y + vy*t - 0.5*g*t^2.
        cm_y = cm0[1]
        vy = launch_velocity[1]
        disc = vy * vy + 2.0 * GRAVITY * cm_y
        land_t = (vy + math.sqrt(disc)) / GRAVITY if disc >= 0.0 else None

        t = 0.0
        step_count = 0
        while t <= max_time and step_count < steps:
            x = cm0[0] + launch_velocity[0] * t
            y = cm0[1] + launch_velocity[1] * t - 0.5 * GRAVITY * t * t
            z = cm0[2] + launch_velocity[2] * t
            if y <= 0.0 and t > 0.0:
                # Land the arc exactly on the ground crossing so the preview
                # always reaches the predicted landing spot.
                if land_t is not None:
                    arc.append({
                        "x": cm0[0] + launch_velocity[0] * land_t,
                        "y": 0.02,
                        "z": cm0[2] + launch_velocity[2] * land_t,
                        "t": land_t,
                    })
                break
            arc.append({"x": x, "y": y, "z": z, "t": t})
            t += dt_preview
            step_count += 1
        return arc

    def _trajectory_hit_at(self, x, y, z, r):
        """Return (role, name) of the first obstacle whose local OBB the
        point (x, y, z) inflates by `r` intersects, else None."""
        for collider in self._active_colliders():
            cx, cy, cz = collider["center"]
            sx, sy, sz = collider["size"]
            hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
            rot_x = collider.get("rotation_x", 0.0)
            axis = collider.get("rotation_axis", "x")
            dx, dy, dz = x - cx, y - cy, z - cz
            cos_t = math.cos(rot_x)
            sin_t = math.sin(rot_x)
            if axis == "z":
                lx = cos_t * dx + sin_t * dy
                ly = -sin_t * dx + cos_t * dy
                lz = dz
            else:
                lx = dx
                ly = dy * cos_t + dz * sin_t
                lz = -dy * sin_t + dz * cos_t
            closest_lx = max(-hx, min(hx, lx))
            closest_ly = max(-hy, min(hy, ly))
            closest_lz = max(-hz, min(hz, lz))
            d_lx = lx - closest_lx
            d_ly = ly - closest_ly
            d_lz = lz - closest_lz
            if math.sqrt(d_lx * d_lx + d_ly * d_ly + d_lz * d_lz) <= r:
                return (collider.get("role", "static"), collider.get("name", "obstacle"))
        for prop in self.props:
            if not prop.is_alive():
                continue
            cx, cy, cz = prop.center
            sx, sy, sz = prop.size
            closest_lx = max(-sx * 0.5, min(sx * 0.5, x - cx))
            closest_ly = max(-sy * 0.5, min(sy * 0.5, y - cy))
            closest_lz = max(-sz * 0.5, min(sz * 0.5, z - cz))
            d_lx = (x - cx) - closest_lx
            d_ly = (y - cy) - closest_ly
            d_lz = (z - cz) - closest_lz
            if math.sqrt(d_lx * d_lx + d_ly * d_ly + d_lz * d_lz) <= r:
                return (prop.kind if prop.kind else "prop", prop.kind or "prop")
        return None

    def trajectory_preview(self, velocity=None, steps=96, dt_preview=0.045, max_time=5.0, body_radius=0.30):
        """Obstacle-aware ballistic trajectory preview.

        Returns {"points", "impact_point", "impact_role", "impact_name",
        "impact_t"} where impact_point is {"x","y","z","t"} or None.
        """
        if velocity is not None:
            try:
                launch_velocity = (float(velocity[0]), float(velocity[1]), float(velocity[2]))
            except (TypeError, ValueError, IndexError):
                launch_velocity = (0.0, 0.0, 0.0)
        else:
            preset = clamp_preset(self.preset)
            pitch = math.radians(preset["angle_deg"])
            yaw = math.radians(preset["yaw_deg"])
            power = preset["power_mps"]
            forward = (
                math.sin(yaw) * math.cos(pitch),
                math.sin(pitch),
                math.cos(yaw) * math.cos(pitch),
            )
            launch_velocity = (forward[0] * power, forward[1] * power, forward[2] * power)
        cm0 = self._initial_cm or self.center_of_mass()
        arc = []
        impact_point = None
        impact_role = None
        impact_name = None
        impact_t = None
        t = 0.0
        step_count = 0
        land_t = None
        disc = launch_velocity[1] ** 2 + 2.0 * GRAVITY * cm0[1]
        if disc >= 0.0:
            land_t = (launch_velocity[1] + math.sqrt(disc)) / GRAVITY
        while t <= max_time and step_count < steps:
            x = cm0[0] + launch_velocity[0] * t
            y = cm0[1] + launch_velocity[1] * t - 0.5 * GRAVITY * t * t
            z = cm0[2] + launch_velocity[2] * t
            arc.append({"x": x, "y": y, "z": z, "t": t})
            if y <= 0.02 and t > 0.0:
                impact_point = {"x": x, "y": 0.02, "z": z, "t": t}
                impact_role = "ground"
                impact_name = "Ground"
                impact_t = t
                break
            hit = self._trajectory_hit_at(x, y, z, body_radius)
            if hit is not None:
                impact_point = {"x": x, "y": y, "z": z, "t": t}
                impact_role = hit[0]
                impact_name = hit[1]
                impact_t = t
                break
            t += dt_preview
            step_count += 1
        if impact_point is None and land_t is not None:
            # Predicted landing even if never sampled near the ground.
            impact_point = {
                "x": cm0[0] + launch_velocity[0] * land_t,
                "y": 0.02,
                "z": cm0[2] + launch_velocity[2] * land_t,
                "t": land_t,
            }
            impact_role = "ground"
            impact_name = "Ground"
            impact_t = land_t
        return {
            "points": arc,
            "impact_point": impact_point,
            "impact_role": impact_role,
            "impact_name": impact_name,
            "impact_t": impact_t,
        }

    def impact_events(self):
        return list(self._event_log)

    def combo_state(self):
        return {
            "current_multiplier": float(self._current_multiplier),
            "best_multiplier": float(self._best_multiplier),
            "chain_hits": len(self._combo_hits),
        }

    def air_stats(self):
        return {
            "air_time": round(self._air_time, 2),
            "max_height": round(self.max_height, 2),
            "top_speed_kmh": round(self._top_speed * 3.6, 1),
            "distance_from_start": round(self.distance_from_start, 2),
            "obstacles_smashed": self._obstacles_smashed,
            "ground_hits": self.ground_hits,
            "ramp_hits": self.ramp_hits,
            "obstacle_hits": self.obstacle_hits,
            "elapsed_since_launch": round(self._elapsed_since_launch, 2),
        }

    def soft_tissue_report(self):
        per_node = {}
        for name, st in self._soft_tissue.items():
            if st["bruise"] <= 0.001 and st["abrasion"] <= 0.001 and not st["hits"]:
                continue
            per_node[name] = {
                "bruise": round(st["bruise"], 3),
                "abrasion": round(st["abrasion"], 3),
                "hits": list(st["hits"]),
                "last_impact_t": st["last_impact_t"],
            }
        organs = {name: dict(rec) for name, rec in self._organs.items()}
        return {"nodes": per_node, "organs": organs, "pivot_error": round(self._pivot_error, 4)}

    def drain_bullet_time_triggers(self):
        """Return and clear queued bullet-time triggers (called by the sim each tick)."""
        triggers = list(self._bullet_time_triggers)
        self._bullet_time_triggers = []
        return triggers

    def all_nodes_pose(self):
        """Return {name: {name, x, y, z, qx, qy, qz, qw}} for each limb."""
        pose = {}
        for name, node in self.nodes.items():
            qx, qy, qz, qw = self.limb_orientation(name)
            pose[name] = {
                "name": name,
                "x": node.x,
                "y": node.y,
                "z": node.z,
                "qx": qx,
                "qy": qy,
                "qz": qz,
                "qw": qw,
            }
        return pose

    def bone_poses(self):
        """Per-bone world transforms + grade for the X-Ray overlay."""
        out = []
        pelvis = self.nodes.get("pelvis")
        head = self.nodes.get("head")
        spine_axis = _spine_axis(self)
        for name, bone in BONE_BY_NAME.items():
            macro = bone["macro_limb"]
            if bone["group"] in ("spine", "thorax", "pelvis") or macro in ("neck", "upper_chest", "mid_torso", "pelvis"):
                if pelvis is None or head is None:
                    continue
                axial = bone["axial"] if bone["axial"] else 0.5
                ax = pelvis.x + (head.x - pelvis.x) * axial
                ay = pelvis.y + (head.y - pelvis.y) * axial
                az = pelvis.z + (head.z - pelvis.z) * axial
                spread = 0.03
                if bone["group"] == "thorax":
                    spread = 0.13 if "rib" in name else 0.16
                if name.startswith("clavicle") or name.startswith("scapula"):
                    spread = 0.19
                if name.startswith("ilium"):
                    spread = 0.11
                ox = bone["lateral"] * spread
                out.append({
                    "name": name,
                    "label": bone["label"],
                    "group": bone["group"],
                    "kind": bone["kind"],
                    "lateral": bone["lateral"],
                    "x": ax + ox,
                    "y": ay,
                    "z": az,
                    "r": bone["radius"],
                    "dx": spine_axis[0],
                    "dy": spine_axis[1],
                    "dz": spine_axis[2],
                    "grade": self._settled_grade_for_bone(self._trauma[name], name),
                })
                continue
            seg = _PHYSICS_BONE_SEGMENTS.get(macro)
            if seg is None:
                continue
            parent_name, child_name = seg
            p = self.nodes.get(parent_name)
            c = self.nodes.get(child_name)
            if p is None or c is None:
                continue
            axial = bone["axial"] if bone["axial"] else 0.5
            ax = p.x + (c.x - p.x) * axial
            ay = p.y + (c.y - p.y) * axial
            az = p.z + (c.z - p.z) * axial
            spread = 0.05
            if bone["group"] == "upper_limb":
                spread = 0.04 if name.startswith(("radius", "ulna", "wrist", "hand")) else 0.05
            if bone["group"] == "lower_limb":
                spread = 0.05
            ox = bone["lateral"] * spread
            dx = c.x - p.x
            dy = c.y - p.y
            dz = c.z - p.z
            seg_len = _length((dx, dy, dz))
            if seg_len < 1e-9:
                dx, dy, dz = 0.0, 1.0, 0.0
            else:
                dx, dy, dz = _normalize((dx, dy, dz))
            # Cranium/mandible/head bones get a head-biased axial.
            if bone["group"] == "head":
                if name == "cranium":
                    ax, ay, az = head.x, head.y, head.z
                    dx, dy, dz = spine_axis[0], spine_axis[1], spine_axis[2]
            out.append({
                "name": name,
                "label": bone["label"],
                "group": bone["group"],
                "kind": bone["kind"],
                "lateral": bone["lateral"],
                "x": ax + ox,
                "y": ay,
                "z": az,
                "r": bone["radius"],
                "dx": dx,
                "dy": dy,
                "dz": dz,
                "grade": self._settled_grade_for_bone(self._trauma[name], name),
            })
        return out

    @property
    def ground_y(self):
        return 0.0

    def props_snapshot(self):
        out = []
        for prop in self.props:
            if not prop.is_alive():
                continue
            entry = {
                "name": prop.name,
                "kind": prop.kind,
                "sub_kind": prop.sub_kind,
                "center": list(prop.center),
                "size": list(prop.size),
                "color": list(prop.color) if prop.color else None,
                "integrity": prop.integrity,
                "angle_x": prop.angle_x,
                "angle_z": prop.angle_z,
                "settled": prop.settled,
            }
            if prop.glb:
                entry["glb"] = prop.glb
            out.append(entry)
        return out

    def debris_snapshot(self):
        out = []
        for shard in self.debris:
            out.append({
                "name": shard.name,
                "x": shard.x,
                "y": shard.y,
                "z": shard.z,
                "size": list(shard.size),
                "color": list(shard.color) if shard.color else None,
                "angle_x": shard.angle_x,
                "angle_z": shard.angle_z,
                "settled": shard.settled,
            })
        return out

    def spinners_snapshot(self):
        elapsed = self.elapsed
        out = []
        for spinner in self.spinners:
            theta = spinner["phase"] + spinner["speed"] * elapsed
            pivot = spinner["pivot"]
            length = spinner["length"]
            half = length * 0.5
            off_x = math.sin(theta) * half
            off_y = -math.cos(theta) * half
            out.append({
                "name": spinner["name"],
                "role": "spinner",
                "pivot": list(pivot),
                "center": [pivot[0] + off_x, pivot[1] + off_y, pivot[2]],
                "size": [spinner["width"], length, spinner["depth"]],
                "rotation_x": theta,
                "rotation_axis": "z",
                "color": list(spinner.get("color") or [0.72, 0.44, 0.20]),
            })
        return out

    def sweepers_snapshot(self):
        elapsed = self.elapsed
        out = []
        for sweeper in self.sweepers:
            phase = sweeper.get("phase", 0.0)
            speed = sweeper.get("speed", 1.5)
            amplitude = sweeper.get("amplitude", 2.0)
            center = sweeper["center"]
            cx = center[0] + amplitude * math.sin(speed * elapsed + phase)
            out.append({
                "name": sweeper["name"],
                "role": "sweep",
                "center": [cx, center[1], center[2]],
                "size": list(sweeper["size"]),
                "rotation_x": 0.0,
                "color": list(sweeper.get("color") or [0.55, 0.44, 0.28]),
            })
        return out
