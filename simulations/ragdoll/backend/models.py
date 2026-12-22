"""Data models for the ragdoll V2 launch & fall simulation.

Single source of truth for anatomical proportions, capsule geometry, bone
lengths, joint angle limits, damage thresholds, physics constants, the
launcher geometry, arena-facing constants, and the default launch preset.
The physics engine, the Flask API, and the tests all import from here.
"""

import math

# Physical constants (SI units: meters, seconds, kg).
GRAVITY = 9.81
DRAG_COEFFICIENT = 0.01
GROUND_RESTITUTION = 0.35
GROUND_FRICTION = 1.2
PHYSICS_DT = 1.0 / 120.0

# Soft-tissue spring damping: bones are modelled as slightly compliant
# springs rather than perfectly rigid links. `BONE_COMPLIANCE` scales each
# constraint correction per iteration (0.85 leaves a small springy stretch),
# and `SOFT_TISSUE_DAMPING` damps the relative velocity along each bone
# axis every step so energy dissipates without jitter.
BONE_COMPLIANCE = 0.85
SOFT_TISSUE_DAMPING = 0.12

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

# Per-body-part structural stress thresholds. `stress` is the accumulated
# per-node impulse-normalized impact score (see physics.py). Zones are
# classified from the average stress of their member nodes.
STRESS_BRUISED = 2.5
STRESS_STRAINED = 9.0
STRESS_FRACTURED = 17.0

# Visuals for the health "heat map" overlay. index 0 = uninjured .. 3 = fractured.
DAMAGE_COLORS = {
    1: '#FBBF24',  # bruised: amber
    2: '#F97316',  # strained: orange
    3: '#EF4444',  # fractured: red
}

# Capsule collision radii in meters. Every bone is a capsule collider whose
# radius is the max of its endpoint radii.
NODE_RADII = {
    'head': 0.17,
    'neck': 0.09,
    'upper_chest': 0.21,
    'ribcage': 0.22,
    'pelvis': 0.20,
    'shoulder_l': 0.10,
    'shoulder_r': 0.10,
    'upper_arm_l': 0.095,
    'upper_arm_r': 0.095,
    'forearm_l': 0.085,
    'forearm_r': 0.085,
    'hand_l': 0.065,
    'hand_r': 0.065,
    'thigh_l': 0.13,
    'thigh_r': 0.13,
    'shin_l': 0.10,
    'shin_r': 0.10,
    'foot_l': 0.075,
    'foot_r': 0.075,
}

# Approximate segment masses (kg). Total ~112 kg.
NODE_MASSES = {
    'head': 5.5,
    'neck': 1.5,
    'upper_chest': 14.0,
    'ribcage': 18.0,
    'pelvis': 24.0,
    'shoulder_l': 2.2,
    'shoulder_r': 2.2,
    'upper_arm_l': 3.0,
    'upper_arm_r': 3.0,
    'forearm_l': 2.6,
    'forearm_r': 2.6,
    'hand_l': 1.2,
    'hand_r': 1.2,
    'thigh_l': 7.5,
    'thigh_r': 7.5,
    'shin_l': 5.5,
    'shin_r': 5.5,
    'foot_l': 2.0,
    'foot_r': 2.0,
}

# Bone segments: (parent_node, child_node, length_in_meters).
# Each bone is drawn and collided as a capsule over its full length.
BONES = [
    ('head', 'neck', 0.12),
    ('neck', 'upper_chest', 0.12),
    ('upper_chest', 'ribcage', 0.22),
    ('ribcage', 'pelvis', 0.22),
    ('upper_chest', 'shoulder_l', 0.22),
    ('upper_chest', 'shoulder_r', 0.22),
    ('shoulder_l', 'upper_arm_l', 0.20),
    ('shoulder_r', 'upper_arm_r', 0.20),
    ('upper_arm_l', 'forearm_l', 0.24),
    ('upper_arm_r', 'forearm_r', 0.24),
    ('forearm_l', 'hand_l', 0.20),
    ('forearm_r', 'hand_r', 0.20),
    ('pelvis', 'thigh_l', 0.34),
    ('pelvis', 'thigh_r', 0.34),
    ('thigh_l', 'shin_l', 0.36),
    ('thigh_r', 'shin_r', 0.36),
    ('shin_l', 'foot_l', 0.20),
    ('shin_r', 'foot_r', 0.20),
]

# Anatomical joint angle limits keyed by the joint node:
# (joint, parent, child, min_angle_radians, max_angle_radians)
# Angle bounds are expressed in radians between the parent edge (joint ->
# parent) and the child edge (joint -> child). max pi allows full extension;
# the min bounds prevent hyperextension (backward elbow/knee folds).
JOINT_ANGLE_LIMITS = [
    ('neck', 'upper_chest', 'head', 0.5, math.pi),
    ('shoulder_l', 'upper_chest', 'upper_arm_l', 0.1, math.pi + 0.7),
    ('shoulder_r', 'upper_chest', 'upper_arm_r', 0.1, math.pi + 0.7),
    ('upper_arm_l', 'shoulder_l', 'forearm_l', 0.35, math.pi),
    ('upper_arm_r', 'shoulder_r', 'forearm_r', 0.35, math.pi),
    ('forearm_l', 'upper_arm_l', 'hand_l', 0.05, math.pi),
    ('forearm_r', 'upper_arm_r', 'hand_r', 0.05, math.pi),
    ('thigh_l', 'pelvis', 'shin_l', 0.35, math.pi),
    ('thigh_r', 'pelvis', 'shin_r', 0.35, math.pi),
    ('shin_l', 'thigh_l', 'foot_l', 0.05, math.pi),
    ('shin_r', 'thigh_r', 'foot_r', 0.05, math.pi),
]

# Shoulder/arm spread: how far outward from the body axis the shoulder,
# upper arm and forearm hang (meters).
SHOULDER_DX = 0.19
SHOULDER_DY = math.sqrt(0.22**2 - SHOULDER_DX**2)
UPPER_ARM_DX = 0.05
FOREARM_DX = 0.04
HAND_DX = 0.02

# Knee-to-ground clearance, thigh/shin x offsets.
FOOT_Y = SPAWN_Y + 0.10
SIDE_DX = 0.15

# Damage zones: named anatomical regions for the damage report.
DAMAGE_ZONES = {
    'Head': ['head'],
    'Neck': ['neck'],
    'Torso': ['upper_chest', 'ribcage', 'pelvis'],
    'Left Arm': ['shoulder_l', 'upper_arm_l', 'forearm_l', 'hand_l'],
    'Right Arm': ['shoulder_r', 'upper_arm_r', 'forearm_r', 'hand_r'],
    'Left Leg': ['thigh_l', 'shin_l', 'foot_l'],
    'Right Leg': ['thigh_r', 'shin_r', 'foot_r'],
}

JOINT_TO_ZONE = {}
for _zone_name, _zone_nodes in DAMAGE_ZONES.items():
    for _node in _zone_nodes:
        JOINT_TO_ZONE[_node] = _zone_name


def spawn_positions():
    """Return the standing spawn pose: {node_name: (x, y)}.

    Segment lengths are exact (computed from the bone definitions) so the
    ragdoll starts fully rigid, not with a stretch. The feet rest exactly on
    the launcher platform.
    """
    x0 = LAUNCHER_X
    y0 = SPAWN_Y

    # Feet straddle the launcher platform; legs hang straight down.
    foot_l = (x0 - SIDE_DX, FOOT_Y)
    foot_r = (x0 + SIDE_DX, FOOT_Y)
    shin_y = FOOT_Y + 0.20
    shin_l = (x0 - SIDE_DX, shin_y)
    shin_r = (x0 + SIDE_DX, shin_y)
    thigh_y = shin_y + 0.36
    thigh_l = (x0 - SIDE_DX, thigh_y)
    thigh_r = (x0 + SIDE_DX, thigh_y)

    # Pelvis sits above both thighs; the pelvis->thigh bone length is exact.
    thigh_dx = SIDE_DX
    thigh_dy = math.sqrt(0.34**2 - thigh_dx**2)
    pelvis_y = thigh_y + thigh_dy
    pelvis = (x0, pelvis_y)

    # Torso hangs straight up from the pelvis.
    ribcage_y = pelvis_y + 0.22
    ribcage = (x0, ribcage_y)
    upper_chest_y = ribcage_y + 0.22
    upper_chest = (x0, upper_chest_y)
    neck_y = upper_chest_y + 0.12
    neck = (x0, neck_y)
    head_y = neck_y + 0.12
    head = (x0, head_y)

    # Shoulders hang just below/outward from the upper chest.
    shoulder_dy = SHOULDER_DY
    shoulder_l = (x0 - SHOULDER_DX, upper_chest_y + shoulder_dy)
    shoulder_r = (x0 + SHOULDER_DX, upper_chest_y + SHOULDER_DY)

    # Arms hang down along the sides of the torso.
    upper_arm_x_l = shoulder_l[0] - UPPER_ARM_DX
    upper_arm_x_r = shoulder_r[0] + UPPER_ARM_DX
    upper_arm_dy = math.sqrt(0.20**2 - UPPER_ARM_DX**2)
    upper_arm_l = (upper_arm_x_l, shoulder_l[1] - upper_arm_dy)
    upper_arm_r = (upper_arm_x_r, shoulder_r[1] - upper_arm_dy)

    forearm_x_l = upper_arm_x_l - FOREARM_DX
    forearm_x_r = upper_arm_x_r + FOREARM_DX
    forearm_dy = math.sqrt(0.24**2 - FOREARM_DX**2)
    forearm_l = (forearm_x_l, upper_arm_l[1] - forearm_dy)
    forearm_r = (forearm_x_r, upper_arm_r[1] - forearm_dy)

    hand_x_l = forearm_x_l - HAND_DX
    hand_x_r = forearm_x_r + HAND_DX
    hand_dy = math.sqrt(0.20**2 - HAND_DX**2)
    hand_l = (hand_x_l, forearm_l[1] - hand_dy)
    hand_r = (hand_x_r, forearm_r[1] - hand_dy)

    return {
        'head': head,
        'neck': neck,
        'upper_chest': upper_chest,
        'ribcage': ribcage,
        'pelvis': pelvis,
        'shoulder_l': shoulder_l,
        'shoulder_r': shoulder_r,
        'upper_arm_l': upper_arm_l,
        'upper_arm_r': upper_arm_r,
        'forearm_l': forearm_l,
        'forearm_r': forearm_r,
        'hand_l': hand_l,
        'hand_r': hand_r,
        'thigh_l': thigh_l,
        'thigh_r': thigh_r,
        'shin_l': shin_l,
        'shin_r': shin_r,
        'foot_l': foot_l,
        'foot_r': foot_r,
    }
