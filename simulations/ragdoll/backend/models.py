"""Data models for the ragdoll launch & fall simulation (V1).

Single source of truth for node geometry, bone lengths, joint angle limits,
per-node masses, physics constants, the launcher geometry, and the default
launch preset. The physics engine and the Flask API both import from here.
"""

import math

# Physical constants (SI units: meters, seconds, kg).
GRAVITY = 9.81
DRAG_COEFFICIENT = 0.01
GROUND_RESTITUTION = 0.35
GROUND_FRICTION = 1.2
PHYSICS_DT = 1.0 / 120.0

# Launcher geometry: a flat platform the ragdoll stands on before launch.
LAUNCHER_X = 1.6
LAUNCHER_TOP_Y = 1.4
SPAWN_Y = LAUNCHER_TOP_Y

# Launch preset defaults and bounds.
PRESET_ANGLE_MIN_DEG = 10.0
PRESET_ANGLE_MAX_DEG = 80.0
PRESET_POWER_MIN_MPS = 5.0
PRESET_POWER_MAX_MPS = 40.0
PRESET_SPIN_MIN_RADS = -8.0
PRESET_SPIN_MAX_RADS = 8.0
DEFAULT_PRESET = {
    'angle_deg': 45.0,
    'power_mps': 18.0,
    'spin_rads': 0.0,
}

# Node radii in meters. Radius doubles as the collision radius on the ground.
NODE_RADII = {
    'head': 0.14,
    'neck': 0.10,
    'chest': 0.20,
    'pelvis': 0.20,
    'upper_arm_l': 0.10,
    'upper_arm_r': 0.10,
    'forearm_l': 0.09,
    'forearm_r': 0.09,
    'thigh_l': 0.12,
    'thigh_r': 0.12,
    'shin_l': 0.10,
    'shin_r': 0.10,
}

# Approximate segment masses (kg). Used for kinetic-energy telemetry only.
NODE_MASSES = {
    'head': 5.0,
    'neck': 2.0,
    'chest': 24.0,
    'pelvis': 21.0,
    'upper_arm_l': 3.0,
    'upper_arm_r': 3.0,
    'forearm_l': 2.6,
    'forearm_r': 2.6,
    'thigh_l': 7.5,
    'thigh_r': 7.5,
    'shin_l': 5.6,
    'shin_r': 5.6,
}

# Bone segments: (parent_node, child_node, length_in_meters).
BONES = [
    ('head', 'neck', 0.16),
    ('neck', 'chest', 0.10),
    ('chest', 'pelvis', 0.34),
    ('chest', 'upper_arm_l', 0.26),
    ('chest', 'upper_arm_r', 0.26),
    ('upper_arm_l', 'forearm_l', 0.26),
    ('upper_arm_r', 'forearm_r', 0.26),
    ('pelvis', 'thigh_l', 0.40),
    ('pelvis', 'thigh_r', 0.40),
    ('thigh_l', 'shin_l', 0.40),
    ('thigh_r', 'shin_r', 0.40),
]

# Anatomical joint angle limits keyed by the joint node:
# (joint, parent, child, min_angle_radians, max_angle_radians)
# Angle bounds are expressed in radians between the parent edge (joint ->
# parent) and the child edge (joint -> child). max pi allows full extension;
# the min bounds prevent a joint from folding completely backward.
JOINT_ANGLE_LIMITS = [
    ('neck', 'chest', 'head', 0.5, math.pi),
    ('upper_arm_l', 'chest', 'forearm_l', 0.4, math.pi),
    ('upper_arm_r', 'chest', 'forearm_r', 0.4, math.pi),
    ('thigh_l', 'pelvis', 'shin_l', 0.4, math.pi),
    ('thigh_r', 'pelvis', 'shin_r', 0.4, math.pi),
]


def spawn_positions():
    """Return the standing spawn pose: {node_name: (x, y)}.

    Segment lengths are exact (computed from the bone definitions) so the
    ragdoll starts fully rigid, not with a stretch.
    """
    x0 = LAUNCHER_X
    y0 = SPAWN_Y
    thigh_dy = math.sqrt(0.40**2 - 0.12**2)
    pelvis_y = y0 + 0.10 + 0.40 + thigh_dy
    chest_y = pelvis_y + 0.34
    neck_y = chest_y + 0.10
    head_y = neck_y + 0.16
    return {
        'head': (x0, head_y),
        'neck': (x0, neck_y),
        'chest': (x0, chest_y),
        'pelvis': (x0, pelvis_y),
        'upper_arm_l': (x0 - 0.26, chest_y),
        'upper_arm_r': (x0 + 0.26, chest_y),
        'forearm_l': (x0 - 0.26, chest_y - 0.26),
        'forearm_r': (x0 + 0.26, chest_y - 0.26),
        'thigh_l': (x0 - 0.12, y0 + 0.10 + 0.40),
        'thigh_r': (x0 + 0.12, y0 + 0.10 + 0.40),
        'shin_l': (x0 - 0.12, y0 + 0.10),
        'shin_r': (x0 + 0.12, y0 + 0.10),
    }
