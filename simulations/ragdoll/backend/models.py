"""Data models for the ragdoll V3 launch & fall simulation.

Single source of truth for anatomical proportions, capsule geometry, bone
lengths, joint angle limits, damage thresholds, physics constants, the
launcher geometry and the default launch preset.

World frame (right-handed, Y-up, 1 unit = 1 meter):
- +Z: forward launch direction (away from the launcher)
- +Y: up
- +X: lateral (left-right, +X = the ragdoll's left side)
"""

import math

# Physical constants (SI units: meters, seconds, kg).
GRAVITY = 9.81
DRAG_COEFFICIENT = 0.01
PHYSICS_DT = 1.0 / 90.0  # 90 Hz fixed-timestep solver (V3b)

# Restitution & friction surfaces (per the V3a realistic-impact spec): low
# impact restitution so the ragdoll thuds, plus a resting-contact threshold
# that fully kills rebound when the normal impact speed is small.
GROUND_RESTITUTION = 0.10
RAMP_RESTITUTION = 0.18
LAUNCHER_RESTITUTION = 0.10
MAX_RESTITUTION = 0.22
# Normal impact speed below which no bounce is applied (no endless
# micro-bounce).
REST_VELOCITY_THRESHOLD = 0.8

# Resting-contact window: a node within this distance above the resting
# height (radius) is treated as resting on the ground — snapped to the floor,
# vertical velocity drained, friction applied — instead of endlessly hovering
# or micro-bouncing against the floor.
GROUND_REST_EPSILON = 0.05

# Surface friction is applied as tangential damping: v_t *= exp(-mu * dt).
GROUND_FRICTION = 5.0
RAMP_FRICTION = 1.5
LAUNCHER_FRICTION = 3.0

# Soft-tissue spring damping.
BONE_COMPLIANCE = 0.85
SOFT_TISSUE_DAMPING = 0.12
# Joint-flexion damping applied on contact (limbs flop, slide, tumble).
CONTACT_FLEXION_DAMPING = 4.0

# Joint angle limits are expressed as the angle between the parent edge
# (joint -> parent) and the child edge (joint -> child), in radians.
JOINT_ANGLE_LIMITS = [
    ("neck", "upper_chest", "head", 0.5, math.pi),
    ("shoulder_l", "upper_chest", "upper_arm_l", 0.1, math.pi + 0.7),
    ("shoulder_r", "upper_chest", "upper_arm_r", 0.1, math.pi + 0.7),
    ("upper_arm_l", "shoulder_l", "forearm_l", 0.35, math.pi),
    ("upper_arm_r", "shoulder_r", "forearm_r", 0.35, math.pi),
    ("forearm_l", "upper_arm_l", "hand_l", 0.05, math.pi),
    ("forearm_r", "upper_arm_r", "hand_r", 0.05, math.pi),
    ("thigh_l", "pelvis", "shin_l", 0.35, math.pi),
    ("thigh_r", "pelvis", "shin_r", 0.35, math.pi),
    ("shin_l", "thigh_l", "foot_l", 0.05, math.pi),
    ("shin_r", "thigh_r", "foot_r", 0.05, math.pi),
]

# Launcher geometry: a platform the ragdoll stands on before launch.
LAUNCHER_X = 0.0
LAUNCHER_TOP_Y = 1.4
SPAWN_Z = 0.0
SPAWN_X = 0.0
SPAWN_Y = LAUNCHER_TOP_Y

# Launch preset bounds.
PRESET_ANGLE_MIN_DEG = 10.0  # pitch
PRESET_ANGLE_MAX_DEG = 85.0
PRESET_YAW_MIN_DEG = -75.0
PRESET_YAW_MAX_DEG = 75.0
PRESET_POWER_MIN_MPS = 5.0
PRESET_POWER_MAX_MPS = 40.0
PRESET_SPIN_MIN_RADS = -8.0
PRESET_SPIN_MAX_RADS = 8.0
DEFAULT_PRESET = {
    "angle_deg": 45.0,
    "yaw_deg": 0.0,
    "power_mps": 18.0,
    "spin_rads": 0.0,
}

# Structural stress thresholds (kept from V2; damage plumbing lives
# in physics).
STRESS_BRUISED = 2.5
STRESS_STRAINED = 9.0
STRESS_FRACTURED = 17.0
DAMAGE_COLORS = {
    1: "#FBBF24",
    2: "#F97316",
    3: "#EF4444",
}

# Capsule collision radii (meters).
NODE_RADII = {
    "head": 0.11,
    "neck": 0.09,
    "upper_chest": 0.21,
    "mid_torso": 0.22,
    "pelvis": 0.20,
    "shoulder_l": 0.10,
    "shoulder_r": 0.10,
    "upper_arm_l": 0.095,
    "upper_arm_r": 0.095,
    "forearm_l": 0.085,
    "forearm_r": 0.085,
    "hand_l": 0.065,
    "hand_r": 0.065,
    "thigh_l": 0.13,
    "thigh_r": 0.13,
    "shin_l": 0.10,
    "shin_r": 0.10,
    "foot_l": 0.075,
    "foot_r": 0.075,
}

# Approximate segment masses (kg). Total ~79 kg adult male.
NODE_MASSES = {
    "head": 5.0,
    "neck": 1.6,
    "upper_chest": 11.0,
    "mid_torso": 10.0,
    "pelvis": 12.0,
    "shoulder_l": 1.5,
    "shoulder_r": 1.5,
    "upper_arm_l": 2.8,
    "upper_arm_r": 2.8,
    "forearm_l": 2.2,
    "forearm_r": 2.2,
    "hand_l": 1.2,
    "hand_r": 1.2,
    "thigh_l": 6.4,
    "thigh_r": 6.4,
    "shin_l": 4.4,
    "shin_r": 4.4,
    "foot_l": 1.4,
    "foot_r": 1.4,
}

# Bone segments: (parent_node, child_node, length_in_meters).
BONES = [
    ("head", "neck", 0.10),
    ("neck", "upper_chest", 0.17),
    ("upper_chest", "mid_torso", 0.20),
    ("mid_torso", "pelvis", 0.21),
    ("upper_chest", "shoulder_l", 0.24),
    ("upper_chest", "shoulder_r", 0.24),
    ("shoulder_l", "upper_arm_l", 0.26),
    ("shoulder_r", "upper_arm_r", 0.26),
    ("upper_arm_l", "forearm_l", 0.27),
    ("upper_arm_r", "forearm_r", 0.27),
    ("forearm_l", "hand_l", 0.24),
    ("forearm_r", "hand_r", 0.24),
    ("pelvis", "thigh_l", 0.39),
    ("pelvis", "thigh_r", 0.39),
    ("thigh_l", "shin_l", 0.38),
    ("thigh_r", "shin_r", 0.38),
    ("shin_l", "foot_l", 0.15),
    ("shin_r", "foot_r", 0.15),
]

# Shoulder/arm spread (meters).
SHOULDER_DX = 0.21
SHOULDER_DY = math.sqrt(0.24**2 - SHOULDER_DX**2)
UPPER_ARM_DX = 0.08
FOREARM_DX = 0.06
HAND_DX = 0.04
# Foot center height: so the sole rests exactly on the launcher platform
# (platform top at 1.40 m + foot radius 0.075 m).
FOOT_Y = SPAWN_Y + NODE_RADII["foot_l"]
SIDE_DX = 0.15

DAMAGE_ZONES = {
    "Head": ["head"],
    "Neck": ["neck"],
    "Torso": ["upper_chest", "mid_torso", "pelvis"],
    "Left Arm": ["shoulder_l", "upper_arm_l", "forearm_l", "hand_l"],
    "Right Arm": ["shoulder_r", "upper_arm_r", "forearm_r", "hand_r"],
    "Left Leg": ["thigh_l", "shin_l", "foot_l"],
    "Right Leg": ["thigh_r", "shin_r", "foot_r"],
}

JOINT_TO_ZONE = {}
for _zone_name, _zone_nodes in DAMAGE_ZONES.items():
    for _node in _zone_nodes:
        JOINT_TO_ZONE[_node] = _zone_name


def spawn_positions():
    """Return the standing spawn pose: {node_name: (x, y, z)}.

    Segment lengths are exact (computed from the bone definitions) so the
    ragdoll starts fully rigid, not with a stretch. The feet rest on the
    launcher platform at z = SPAWN_Z, centered on the launcher (x = 0).
    """
    x0 = SPAWN_X
    z0 = SPAWN_Z

    foot_l = (x0 - SIDE_DX, FOOT_Y, z0)
    foot_r = (x0 + SIDE_DX, FOOT_Y, z0)
    shin_y = FOOT_Y + 0.15
    shin_l = (x0 - SIDE_DX, shin_y, z0)
    shin_r = (x0 + SIDE_DX, shin_y, z0)
    thigh_y = shin_y + 0.38
    thigh_l = (x0 - SIDE_DX, thigh_y, z0)
    thigh_r = (x0 + SIDE_DX, thigh_y, z0)

    thigh_dx = SIDE_DX
    thigh_dy = math.sqrt(0.39**2 - thigh_dx**2)
    pelvis_y = thigh_y + thigh_dy
    pelvis = (x0, pelvis_y, z0)

    mid_torso_y = pelvis_y + 0.21
    mid_torso = (x0, mid_torso_y, z0)
    upper_chest_y = mid_torso_y + 0.20
    upper_chest = (x0, upper_chest_y, z0)
    neck_y = upper_chest_y + 0.17
    neck = (x0, neck_y, z0)
    head_y = neck_y + 0.10
    head = (x0, head_y, z0)

    shoulder_dy = SHOULDER_DY
    shoulder_l = (x0 - SHOULDER_DX, upper_chest_y + shoulder_dy, z0)
    shoulder_r = (x0 + SHOULDER_DX, upper_chest_y + SHOULDER_DY, z0)

    upper_arm_x_l = shoulder_l[0] - UPPER_ARM_DX
    upper_arm_x_r = shoulder_r[0] + UPPER_ARM_DX
    upper_arm_dy = math.sqrt(0.26**2 - UPPER_ARM_DX**2)
    upper_arm_l = (upper_arm_x_l, shoulder_l[1] - upper_arm_dy, z0)
    upper_arm_r = (upper_arm_x_r, shoulder_r[1] - upper_arm_dy, z0)

    forearm_x_l = upper_arm_x_l - FOREARM_DX
    forearm_x_r = upper_arm_x_r + FOREARM_DX
    forearm_dy = math.sqrt(0.27**2 - FOREARM_DX**2)
    forearm_l = (forearm_x_l, upper_arm_l[1] - forearm_dy, z0)
    forearm_r = (forearm_x_r, upper_arm_r[1] - forearm_dy, z0)

    hand_x_l = forearm_x_l - HAND_DX
    hand_x_r = forearm_x_r + HAND_DX
    hand_dy = math.sqrt(0.24**2 - HAND_DX**2)
    hand_l = (hand_x_l, forearm_l[1] - hand_dy, z0)
    hand_r = (hand_x_r, forearm_r[1] - hand_dy, z0)

    return {
        "head": head,
        "neck": neck,
        "upper_chest": upper_chest,
        "mid_torso": mid_torso,
        "pelvis": pelvis,
        "shoulder_l": shoulder_l,
        "shoulder_r": shoulder_r,
        "upper_arm_l": upper_arm_l,
        "upper_arm_r": upper_arm_r,
        "forearm_l": forearm_l,
        "forearm_r": forearm_r,
        "hand_l": hand_l,
        "hand_r": hand_r,
        "thigh_l": thigh_l,
        "thigh_r": thigh_r,
        "shin_l": shin_l,
        "shin_r": shin_r,
        "foot_l": foot_l,
        "foot_r": foot_r,
    }
