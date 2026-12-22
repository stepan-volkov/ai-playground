"""3D ragdoll physics engine (V3a).

Pipeline per 120 Hz tick:
  1. integrate (gravity + drag, explicit velocities)
  2. bone-length + joint-angle constraint relaxation (positional)
  3. capsule-vs-box collision against the .glb-extracted colliders:
       - positional push-out (never injects upward velocity)
       - velocity rebound derived from the post-correction state, with a
         low restitution cap and a resting-contact threshold
  4. soft-tissue / contact damping
  5. bookkeeping (telemetry, settle detection, distance, height)

Velocities are explicit per node (tuple `v`); the only implicit bookkeeping
in the capsule collision is that positional correction happens first and the
velocity is re-derived from the post-correction state.

See models.py for anatomical constants and assets.py for the .glb collider
extraction.
"""

import math

from simulations.ragdoll.backend.assets import load_colliders, load_manifest
from simulations.ragdoll.backend import models
from simulations.ragdoll.backend.models import (
    BONES,
    CONTACT_FLEXION_DAMPING,
    BONE_COMPLIANCE,
    DEFAULT_PRESET,
    DRAG_COEFFICIENT,
    GRAVITY,
    JOINT_ANGLE_LIMITS,
    GROUND_FRICTION,
    GROUND_REST_EPSILON,
    GROUND_RESTITUTION,
    LAUNCHER_FRICTION,
    LAUNCHER_RESTITUTION,
    MAX_RESTITUTION,
    NODE_RADII,
    PRESET_ANGLE_MAX_DEG,
    PRESET_ANGLE_MIN_DEG,
    PRESET_POWER_MAX_MPS,
    PRESET_POWER_MIN_MPS,
    PRESET_SPIN_MAX_RADS,
    PRESET_SPIN_MIN_RADS,
    PRESET_YAW_MAX_DEG,
    PRESET_YAW_MIN_DEG,
    RAMP_FRICTION,
    RAMP_RESTITUTION,
    PHYSICS_DT,
    REST_VELOCITY_THRESHOLD,
    SOFT_TISSUE_DAMPING,
    spawn_positions,
)


class RagdollNode:
    """A single capsule-node (anatomical segment).

    Velocities are implicit: px,py,pz stores the position at the start of the
    current substep, so velocity is (current - previous) / dt. Positional
    corrections (bones, angles, push-out) are re-anchored so their displacement
    never re-materializes as velocity.
    """

    __slots__ = (
        "name",
        "x",
        "y",
        "z",
        "px",
        "py",
        "pz",
        "r",
        "mass",
        "_in_contact",
        "_in_contact_surface",
    )

    def __init__(self, name, position, radius, mass):
        self.name = name
        self.x, self.y, self.z = position
        self.px, self.py, self.pz = position
        self.r = radius
        self.mass = mass
        self._in_contact = False
        self._in_contact_surface = None

    def position(self):
        return (self.x, self.y, self.z)

    def velocity(self, dt):
        return (
            (self.x - self.px) / dt,
            (self.y - self.py) / dt,
            (self.z - self.pz) / dt,
        )

    def set_velocity(self, velocity, dt):
        """Inject `velocity` via implicit previous-position bookkeeping."""
        self.px = self.x - velocity[0] * dt
        self.py = self.y - velocity[1] * dt
        self.pz = self.z - velocity[2] * dt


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
    """Quaternion (qx, qy, qz, qw) rotating (0, 1, 0) onto `direction`.

    Shortest-arc quaternion with degenerate fallbacks for the nearly
    anti-parallel case.
    """
    d = _normalize(direction)
    ay = d[1]
    if ay >= 1.0 - 1e-8:
        return (0.0, 0.0, 0.0, 1.0)
    if ay <= -1.0 + 1e-8:
        # 180 degrees about any horizontal axis (always perpendicular).
        return (1.0, 0.0, 0.0, 0.0)
    axis_len_sq = d[2] * d[2] + d[0] * d[0]
    if axis_len_sq < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    axis_len = math.sqrt(axis_len_sq)
    w = math.sqrt((1.0 + ay) * 0.5)
    v = math.sqrt(max(0.0, (1.0 - ay) * 0.5))
    return (d[2] / axis_len * v, 0.0, -d[0] / axis_len * v, w)


def clamp_preset(preset):
    """Validate and clamp a preset: pitch, yaw, power, spin."""
    source = dict(DEFAULT_PRESET)
    source.update(preset or {})
    angle_deg = float(source.get("angle_deg", DEFAULT_PRESET["angle_deg"]))
    yaw_deg = float(source.get("yaw_deg", DEFAULT_PRESET["yaw_deg"]))
    power_mps = float(source.get("power_mps", DEFAULT_PRESET["power_mps"]))
    spin_rads = float(source.get("spin_rads", DEFAULT_PRESET["spin_rads"]))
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


class Physics:
    """3D ragdoll physics: spawn, launch, integrate, constrain, collide."""

    DEFAULT_DT = PHYSICS_DT

    def __init__(self, assets_dir=None):
        self.colliders = load_colliders(assets_dir)
        self.manifest = load_manifest(assets_dir)
        self.ground = next(
            (c for c in self.colliders if c["role"] == "ground"), None
        )
        self.launcher = next(
            (c for c in self.colliders if c["role"] == "launcher"), None
        )
        self.ramp = next(
            (c for c in self.colliders if c["role"] == "ramp"), None
        )
        self.preset = clamp_preset(DEFAULT_PRESET)
        self.reset()

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------

    def reset(self):
        positions = spawn_positions()
        self.nodes = {}
        for name, pos in positions.items():
            self.nodes[name] = RagdollNode(
                name, pos, NODE_RADII[name], models.NODE_MASSES[name]
            )
        self.paused_before_launch = False
        self.launched = False
        self.settled = False
        self.settle_timer = 0.0
        self.steps = 0
        self.max_height = 0.0
        self.max_impact_speed = 0.0
        self.distance_from_start = 0.0
        self.ground_hits = 0
        self.ramp_hits = 0
        self.launcher_hits = 0
        self._damage_events = []
        self._initial_cm = self.center_of_mass()

    def set_preset(self, preset):
        self.preset = clamp_preset(preset)
        return self.preset

    def launch(self):
        """Launch the ragdoll with the current preset."""
        if self.launched:
            return False
        self.launched = True
        self.settled = False
        self.settle_timer = 0.0

        preset = clamp_preset(self.preset)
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

        cm = self.center_of_mass()
        omega = (spin, 0.0, 0.0)
        for node in self.nodes.values():
            r = (node.x - cm[0], node.y - cm[1], node.z - cm[2])
            v_rot = _cross(omega, r)
            node.set_velocity(
                (
                    velocity[0] + v_rot[0],
                    velocity[1] + v_rot[1],
                    velocity[2] + v_rot[2],
                ),
                PHYSICS_DT,
            )
        self._damage_events = []
        self.max_impact_speed = 0.0
        self.distance_from_start = 0.0
        self.max_height = 0.0
        self.ground_hits = 0
        self.ramp_hits = 0
        self.launcher_hits = 0
        self.settled = False
        self.settle_timer = 0.0
        return True

    def toggle_pause(self):
        self.paused_before_launch = not self.paused_before_launch
        return self.paused_before_launch

    def set_paused(self, paused):
        self.paused_before_launch = bool(paused)
        return self.paused_before_launch

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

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

    def kinetic_energy(self):
        total = 0.0
        for node in self.nodes.values():
            v = node.velocity(PHYSICS_DT)
            total += (
                0.5 * node.mass * (v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
            )
        return total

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

    def segment_directions(self):
        head = self.nodes.get("head")
        pelvis = self.nodes.get("pelvis")
        if head is None or pelvis is None:
            return (0.0, 0.0, 0.0)
        return (head.x - pelvis.x, head.y - pelvis.y, head.z - pelvis.z)

    def all_node_positions(self):
        return {
            name: (node.x, node.y, node.z) for name, node in self.nodes.items()
        }

    def all_velocities(self):
        return {
            name: node.velocity(PHYSICS_DT)
            for name, node in self.nodes.items()
        }

    def bone_lengths(self):
        max_len = 0.0
        min_len = 1e18
        for parent, child, length in BONES:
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

    def limb_orientation(self, name):
        """Quaternion (qx, qy, qz, qw) orienting the limb's local +Y along
        the parent -> child direction."""
        node = self.nodes.get(name)
        if node is None:
            return (0.0, 0.0, 0.0, 1.0)
        parent_name = self._parent_of(name)
        parent = self.nodes.get(parent_name) if parent_name else None
        if parent is None:
            return (0.0, 0.0, 0.0, 1.0)
        direction = (node.x - parent.x, node.y - parent.y, node.z - parent.z)
        return _rotation_from_up_to(direction)

    def _parent_of(self, name):
        for parent, child, _ in BONES:
            if child == name:
                return parent
        return None

    # ------------------------------------------------------------------
    # physics step
    # ------------------------------------------------------------------

    def step(self):
        """Advance the ragdoll one 120 Hz tick; return bookkeeping dict."""
        if self.paused_before_launch or not self.launched:
            self._clear_contact_flags()
            return self.telemetry()

        max_speed = 0.0
        for node in self.nodes.values():
            max_speed = max(max_speed, _length(node.velocity(PHYSICS_DT)))
        # Sub-step so each tick moves a node at most ~5 cm.
        n_sub = 1
        if max_speed > 4.0:
            n_sub = min(12, int(math.ceil(max_speed * PHYSICS_DT / 0.05)))
        dt_sub = PHYSICS_DT / n_sub

        # Re-base implicit velocities from the tick dt to the substep dt.
        for node in self.nodes.values():
            velocity = node.velocity(PHYSICS_DT)
            node.set_velocity(velocity, dt_sub)

        for _ in range(n_sub):
            self._integrate(dt_sub)
            # Snapshot the pre-correction implicit velocity. Bone/angle
            # relaxation moves nodes positionally; that displacement must not
            # re-materialize as velocity (which would inject phantom energy).
            pre_correction_vel = {
                n.name: n.velocity(dt_sub) for n in self.nodes.values()
            }
            for _ in range(8):
                self._enforce_bones()
                self._enforce_angles()
            for node in self.nodes.values():
                node.set_velocity(pre_correction_vel[node.name], dt_sub)
            self._apply_collisions(dt_sub)
            self._apply_contact_damping(dt_sub)

        # Re-base for the next tick so implicit velocities are consistent.
        for node in self.nodes.values():
            velocity = node.velocity(dt_sub)
            node.set_velocity(velocity, PHYSICS_DT)

        self.steps += 1
        self._clear_contact_flags()

        cm = self.center_of_mass()
        initial = self._initial_cm
        if initial is not None:
            self.distance_from_start = _length(
                (cm[0] - initial[0], 0.0, cm[2] - initial[2])
            )
        self.max_height = max(
            self.max_height, max(node.y for node in self.nodes.values())
        )

        max_speed_now = 0.0
        for node in self.nodes.values():
            max_speed_now = max(
                max_speed_now, _length(node.velocity(PHYSICS_DT))
            )
        if max_speed_now < 0.15:
            self.settle_timer += 1.0
        else:
            self.settle_timer = 0.0
        if self.settle_timer >= 60 and max_speed_now < 0.15:
            self.settled = True

        return self.telemetry()

    def _clear_contact_flags(self):
        for node in self.nodes.values():
            node._in_contact = False
            node._in_contact_surface = None

    def _integrate(self, dt):
        drag_factor = math.exp(-DRAG_COEFFICIENT * dt)
        for node in self.nodes.values():
            v = node.velocity(dt)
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
        for parent_name, child_name, length in BONES:
            p = self.nodes.get(parent_name)
            c = self.nodes.get(child_name)
            if p is None or c is None:
                continue
            d = (c.x - p.x, c.y - p.y, c.z - p.z)
            current_len = _length(d)
            if current_len < 1e-9:
                continue
            error = (current_len - length) / current_len
            total_mass = p.mass + c.mass
            p_weight = c.mass / total_mass
            c_weight = p.mass / total_mass
            p.x += d[0] * error * p_weight * BONE_COMPLIANCE
            p.y += d[1] * error * p_weight * BONE_COMPLIANCE
            p.z += d[2] * error * p_weight * BONE_COMPLIANCE
            c.x -= d[0] * error * c_weight * BONE_COMPLIANCE
            c.y -= d[1] * error * c_weight * BONE_COMPLIANCE
            c.z -= d[2] * error * c_weight * BONE_COMPLIANCE

    def _enforce_angles(self):
        """Clamp the angle between the parent edge (joint -> parent) and the
        child edge (joint -> child) to [min_angle, max_angle]."""
        for (
            joint_name,
            parent_name,
            child_name,
            min_angle,
            max_angle,
        ) in JOINT_ANGLE_LIMITS:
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
            perp = (
                u_c[0] - cos_angle * u_p[0],
                u_c[1] - cos_angle * u_p[1],
                u_c[2] - cos_angle * u_p[2],
            )
            norm_perp = _length(perp)
            if norm_perp >= 1e-6:
                perp = (
                    perp[0] / norm_perp,
                    perp[1] / norm_perp,
                    perp[2] / norm_perp,
                )
                side = 1.0 if _dot(perp, u_c) >= 0.0 else -1.0
            else:
                # Child direction nearly parallel to the parent edge:
                # pick a deterministic perpendicular axis.
                reference = (
                    (1.0, 0.0, 0.0) if abs(u_p[0]) < 0.9 else (0.0, 1.0, 0.0)
                )
                perp = _cross(reference, u_p)
                norm_perp = _length(perp)
                if norm_perp < 1e-6:
                    continue
                perp = (
                    perp[0] / norm_perp,
                    perp[1] / norm_perp,
                    perp[2] / norm_perp,
                )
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

    def _apply_contact_damping(self, dt):
        for node in self.nodes.values():
            v = node.velocity(dt)
            damp = (
                CONTACT_FLEXION_DAMPING
                if node._in_contact
                else SOFT_TISSUE_DAMPING
            )
            factor = math.exp(-damp * dt)
            node.set_velocity(
                (v[0] * factor, v[1] * factor, v[2] * factor), dt
            )

    # ------------------------------------------------------------------
    # collisions
    # ------------------------------------------------------------------

    def _apply_collisions(self, dt):
        for node in self.nodes.values():
            node._in_contact = False
            node._in_contact_surface = None
            for collider in self.colliders:
                self._collide_node(node, collider, dt)
            self._apply_ground_rest(node, dt)

    def _apply_ground_rest(self, node, dt):
        """Resting-contact treatment for nodes at rest on the ground.

        Bones/joints push a resting limb back up every substep; without this
        the limb hovers and buzzes instead of settling. Snap residual
        penetration to the resting height, record a landing impact, drain the
        vertical velocity and apply Coulomb ground friction + strong joint
        damping, so the ragdoll thuds and settles flat with zero floor jitter.
        """
        if node._in_contact:
            return  # the OBB collision already resolved this node this substep
        ground = self.ground
        if ground is None:
            return
        gcx, _, gcz = ground["center"]
        gx, _, gz = ground["size"]
        if abs(node.x - gcx) > gx * 0.5 + node.r:
            return
        if abs(node.z - gcz) > gz * 0.5 + node.r:
            return
        if node.y > node.r + GROUND_REST_EPSILON:
            return

        v = node.velocity(dt)
        impact = -v[1]  # positive = falling toward the ground (normal is +y)
        if impact >= 1.0:
            self.max_impact_speed = max(self.max_impact_speed, impact)
            self._damage_events.append(
                {
                    "name": node.name,
                    "impact": impact,
                    "surface": "ground",
                }
            )
            self.ground_hits += 1

        if node.y < node.r:
            node.y = node.r

        fric = math.exp(-GROUND_FRICTION * dt)
        factor = math.exp(-CONTACT_FLEXION_DAMPING * dt)
        node.set_velocity(
            (v[0] * fric * factor, 0.0, v[2] * fric * factor), dt
        )
        node._in_contact = True
        node._in_contact_surface = "ground"

    def _collide_node(self, node, collider, dt):
        """Push one node (sphere) out of the collider box and update velocity.

        The velocity is resolved from the pre-push-out state; the positional
        correction never injects rebound velocity. Restitution is low and
        capped, with a resting-contact threshold that fully kills bounce.
        """
        cx, cy, cz = collider["center"]
        sx, sy, sz = collider["size"]
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        rot_x = collider.get("rotation_x", 0.0)

        dx = node.x - cx
        dy = node.y - cy
        dz = node.z - cz

        # Velocity is resolved from the pre-push-out state so the positional
        # correction below can never mint rebound velocity.
        v_pre = node.velocity(dt)
        # world -> local box frame (rotation about world X axis)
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
            # sphere entirely inside the box: push out along the smallest axis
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
        wx = local_normal[0]
        wy = local_normal[1] * cos_t - local_normal[2] * sin_t
        wz = local_normal[1] * sin_t + local_normal[2] * cos_t
        world_normal = _normalize((wx, wy, wz))

        # Resolve velocity before the push-out displacement can leak in.
        vn = _dot(v_pre, world_normal)
        impact = -vn  # positive = moving into the surface
        tangent = (
            v_pre[0] - world_normal[0] * vn,
            v_pre[1] - world_normal[1] * vn,
            v_pre[2] - world_normal[2] * vn,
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
        else:
            tangent_damp = LAUNCHER_FRICTION
            restitution = LAUNCHER_RESTITUTION

        tangent = (
            tangent[0] * math.exp(-tangent_damp * dt),
            tangent[1] * math.exp(-tangent_damp * dt),
            tangent[2] * math.exp(-tangent_damp * dt),
        )

        # restitution: zero at rest, otherwise low and capped
        if impact < REST_VELOCITY_THRESHOLD:
            vn_out = 0.0
        else:
            vn_out = min(MAX_RESTITUTION, restitution) * impact
        if impact <= 0.0:
            vn_out = 0.0

        node.set_velocity(
            (
                tangent[0] + world_normal[0] * vn_out,
                tangent[1] + world_normal[1] * vn_out,
                tangent[2] + world_normal[2] * vn_out,
            ),
            dt,
        )
        node._in_contact = True
        node._in_contact_surface = surface_role

        if impact >= 1.0:
            self.max_impact_speed = max(self.max_impact_speed, impact)
            self._damage_events.append(
                {
                    "name": node.name,
                    "impact": impact,
                    "surface": surface_role,
                }
            )
            if surface_role == "ground":
                self.ground_hits += 1
            elif surface_role == "ramp":
                self.ramp_hits += 1
            elif surface_role == "launcher":
                self.launcher_hits += 1
        return (impact, world_normal, hit_depth, surface_role)

    # ------------------------------------------------------------------
    # telemetry / damage / preview
    # ------------------------------------------------------------------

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
            "settled": self.settled,
            "pre_launch": not self.launched,
            "steps": self.steps,
            "kinetic_energy": self.kinetic_energy(),
            "bone_length_min": min_bone,
            "bone_length_max": max_bone,
            "segment_direction_x": seg[0],
            "segment_direction_y": seg[1],
            "segment_direction_z": seg[2],
        }

    def damage_report(self):
        """Lightweight damage summary (V3b builds the full report card)."""
        per_zone = {}
        total = 0.0
        peak = 0.0
        hits = 0
        for event in self._damage_events:
            zone = models.JOINT_TO_ZONE.get(event["name"], "Other")
            per_zone[zone] = per_zone.get(zone, 0.0) + event["impact"]
            total += event["impact"]
            peak = max(peak, event["impact"])
            hits += 1
        return {
            "hits": hits,
            "total_impact_speed": total,
            "peak_impact_speed": peak,
            "per_zone": per_zone,
        }

    def preview_arc(self, steps=96, dt_preview=0.045, max_time=5.0):
        """3D parabolic trajectory preview from the current spawn pose.

        Stops once the predicted center-of-mass falls below the ground plane.
        """
        preset = clamp_preset(self.preset)
        pitch = math.radians(preset["angle_deg"])
        yaw = math.radians(preset["yaw_deg"])
        power = preset["power_mps"]
        forward = (
            math.sin(yaw) * math.cos(pitch),
            math.sin(pitch),
            math.cos(yaw) * math.cos(pitch),
        )
        launch_velocity = (
            forward[0] * power,
            forward[1] * power,
            forward[2] * power,
        )
        cm0 = self._initial_cm or self.center_of_mass()
        arc = []
        t = 0.0
        step_count = 0
        while t <= max_time and step_count < steps:
            x = cm0[0] + launch_velocity[0] * t
            y = cm0[1] + launch_velocity[1] * t - 0.5 * GRAVITY * t * t
            z = cm0[2] + launch_velocity[2] * t
            if y <= 0.0 and t > 0.0:
                break
            arc.append({"x": x, "y": y, "z": z, "t": t})
            t += dt_preview
            step_count += 1
        return arc

    @property
    def ground_y(self):
        return 0.0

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
