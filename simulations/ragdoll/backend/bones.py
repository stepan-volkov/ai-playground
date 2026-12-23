"""Full-skeleton anatomical bone registry (V3b).

Defines the 60+ internal anatomical bones that are driven from the parent
macro-limb physics transforms. The registry is pure data + small helpers —
no physics, no geometry. The physics engine distributes impact stress
directionally onto these bones; the frontend renders them as the X-Ray
skeleton overlay; the /ragdoll/state endpoint serializes per-bone world
transforms and the damage_report for the Post-Launch Damage Report Card.

Each bone carries:
  name        - stable identifier (snake_case)
  label       - human-readable label
  group       - anatomical group (head, spine, thorax, pelvis, upper_limb, lower_limb)
  parent_bone - name of the parent bone, or None for the root (cranium)
  macro_limb  - the physics node whose capsule drives this bone
  kind        - "sphere" (joints/patella), "capsule" (limb/spine), "arc" (ribs)
  lateral     - +x (+1), -x (-1) or 0 (center); sign of the anatomical side
  axial       - nominal position along the segment axis, 0..1 (for spine)
  radius      - approximate bone radius in meters
"""

GRADES = [
    "intact",
    "contusion",
    "hairline",
    "dislocated",
    "displaced",
    "comminuted",
]
GRADE_LABELS = {
    "intact": "Intact",
    "contusion": "Contusion / Bruised",
    "hairline": "Hairline Fracture",
    "dislocated": "Dislocated",
    "displaced": "Displaced Fracture",
    "comminuted": "Comminuted / Severe Fracture",
}

# G-force thresholds (peak acceleration, in g's) per grade.
GRADE_THRESHOLDS = {
    "intact": 0.0,
    "contusion": 8.0,
    "hairline": 20.0,
    "displaced": 35.0,
    "comminuted": 70.0,
}


def grade_for(peak_g, dislocated_joint=False):
    if dislocated_joint:
        return "dislocated"
    if peak_g >= GRADE_THRESHOLDS["comminuted"]:
        return "comminuted"
    if peak_g >= GRADE_THRESHOLDS["displaced"]:
        return "displaced"
    if peak_g >= GRADE_THRESHOLDS["hairline"]:
        return "hairline"
    if peak_g >= GRADE_THRESHOLDS["contusion"]:
        return "contusion"
    return "intact"


def _b(name, label, group, parent, macro, kind, lateral=0, axial=0.0, radius=0.03):
    return {
        "name": name,
        "label": label,
        "group": group,
        "parent_bone": parent,
        "macro_limb": macro,
        "kind": kind,
        "lateral": lateral,
        "axial": axial,
        "radius": radius,
    }


# Spine axial layout (0 = pelvis, 1 = head) used by the X-Ray overlay.
CERVICAL_AXIAL = [0.80 + 0.03 * i for i in range(7)]
THORACIC_AXIAL = [0.28 + 0.041 * i for i in range(12)]
LUMBAR_AXIAL = [0.04 + 0.038 * i for i in range(5)]

_BONES = []

# Head & neck
_BONES += [
    _b("cranium", "Cranium (Skull)", "head", None, "head", "sphere", 0, 1.0, 0.16),
    _b("mandible", "Mandible (Jaw)", "head", "cranium", "head", "sphere", 0, 0.93, 0.06),
]

# Cervical spine C1-C7
for i in range(1, 8):
    _BONES.append(
        _b(f"cervical_{i}", f"Cervical Spine C{i}", "spine",
           f"cervical_{i-1}" if i > 1 else "mandible", "neck", "capsule",
           0, CERVICAL_AXIAL[i - 1], 0.045)
    )

# Thoracic spine T1-T12
for i in range(1, 13):
    _BONES.append(
        _b(f"thoracic_{i}", f"Thoracic Spine T{i}", "spine",
           f"thoracic_{i-1}" if i > 1 else "cervical_7", "upper_chest",
           "capsule", 0, THORACIC_AXIAL[i - 1], 0.05)
    )

# Lumbar spine L1-L5
for i in range(1, 6):
    _BONES.append(
        _b(f"lumbar_{i}", f"Lumbar Spine L{i}", "spine",
           f"lumbar_{i-1}" if i > 1 else "thoracic_12", "mid_torso",
           "capsule", 0, LUMBAR_AXIAL[i - 1], 0.055)
    )

_BONES.append(
    _b("sacrum", "Sacrum / Coccyx", "spine", "lumbar_5", "pelvis", "sphere", 0, 0.0, 0.09)
)

# Thoracic cage & pelvis
_BONES += [
    _b("sternum", "Sternum", "thorax", "thoracic_8", "upper_chest", "capsule", 0, 0.52, 0.04),
    _b("upper_ribcage_l", "Upper Ribcage (Left)", "thorax", "thoracic_8", "upper_chest", "arc", -1, 0.50, 0.035),
    _b("upper_ribcage_r", "Upper Ribcage (Right)", "thorax", "thoracic_8", "upper_chest", "arc", 1, 0.50, 0.035),
    _b("lower_ribcage_l", "Lower Ribcage (Left)", "thorax", "thoracic_6", "mid_torso", "arc", -1, 0.35, 0.035),
    _b("lower_ribcage_r", "Lower Ribcage (Right)", "thorax", "thoracic_6", "mid_torso", "arc", 1, 0.35, 0.035),
    _b("clavicle_l", "Clavicle (Left)", "thorax", "upper_ribcage_l", "shoulder_l", "capsule", -1, 0.60, 0.035),
    _b("clavicle_r", "Clavicle (Right)", "thorax", "upper_ribcage_r", "shoulder_r", "capsule", 1, 0.60, 0.035),
    _b("scapula_l", "Scapula (Left)", "thorax", "clavicle_l", "shoulder_l", "arc", -1, 0.55, 0.03),
    _b("scapula_r", "Scapula (Right)", "thorax", "clavicle_r", "shoulder_r", "arc", 1, 0.55, 0.03),
    _b("ilium_l", "Pelvis - Left Ilium", "pelvis", "sacrum", "pelvis", "capsule", -1, 0.05, 0.06),
    _b("ilium_r", "Pelvis - Right Ilium", "pelvis", "sacrum", "pelvis", "capsule", 1, 0.05, 0.06),
]

# Upper extremities (left & right)
for side in ("l", "r"):
    lat = -1 if side == "l" else 1
    label = "Left" if side == "l" else "Right"
    _BONES += [
        _b(f"humerus_{side}", f"Humerus ({label})", "upper_limb", f"clavicle_{side}", f"upper_arm_{side}", "capsule", lat, 0.0, 0.055),
        _b(f"radius_{side}", f"Radius ({label})", "upper_limb", f"humerus_{side}", f"forearm_{side}", "capsule", lat, 0.0, 0.035),
        _b(f"ulna_{side}", f"Ulna ({label})", "upper_limb", f"radius_{side}", f"forearm_{side}", "capsule", lat, 0.0, 0.035),
        _b(f"wrist_{side}", f"Carpal / Wrist Joint ({label})", "upper_limb", f"radius_{side}", f"hand_{side}", "sphere", lat, 0.0, 0.04),
        _b(f"hand_{side}", f"Metacarpals / Hand ({label})", "upper_limb", f"wrist_{side}", f"hand_{side}", "capsule", lat, 0.0, 0.04),
    ]

# Lower extremities (left & right)
for side in ("l", "r"):
    lat = -1 if side == "l" else 1
    label = "Left" if side == "l" else "Right"
    ilium = f"ilium_{side}"
    _BONES += [
        _b(f"femur_{side}", f"Femur ({label})", "lower_limb", ilium, f"thigh_{side}", "capsule", lat, 0.0, 0.07),
        _b(f"patella_{side}", f"Patella (Kneecap) ({label})", "lower_limb", f"femur_{side}", f"thigh_{side}", "sphere", lat, 0.0, 0.045),
        _b(f"tibia_{side}", f"Tibia ({label})", "lower_limb", f"patella_{side}", f"shin_{side}", "capsule", lat, 0.0, 0.05),
        _b(f"fibula_{side}", f"Fibula ({label})", "lower_limb", f"tibia_{side}", f"shin_{side}", "capsule", lat, 0.0, 0.025),
        _b(f"ankle_{side}", f"Tarsal / Ankle Joint ({label})", "lower_limb", f"tibia_{side}", f"foot_{side}", "sphere", lat, 0.0, 0.045),
        _b(f"foot_{side}", f"Metatarsals / Foot ({label})", "lower_limb", f"ankle_{side}", f"foot_{side}", "capsule", lat, 0.0, 0.04),
    ]

ANATOMICAL_BONES = _BONES
BONE_BY_NAME = {b["name"]: b for b in _BONES}

# Bones directly under each physics macro-limb (for directional force
# distribution). These are the child bones each limb can injure.
NODE_BONE_MAP = {
    "head": ["cranium", "mandible"],
    "neck": [f"cervical_{i}" for i in range(1, 8)],
    "upper_chest": [
        "sternum",
        "upper_ribcage_l",
        "upper_ribcage_r",
        "lower_ribcage_l",
        "lower_ribcage_r",
        "clavicle_l",
        "clavicle_r",
        "scapula_l",
        "scapula_r",
        *[f"thoracic_{i}" for i in range(1, 13)],
    ],
    "mid_torso": [f"lumbar_{i}" for i in range(1, 6)],
    "pelvis": ["sacrum", "ilium_l", "ilium_r"],
    "shoulder_l": ["humerus_l", "clavicle_l", "scapula_l"],
    "shoulder_r": ["humerus_r", "clavicle_r", "scapula_r"],
    "upper_arm_l": ["humerus_l"],
    "upper_arm_r": ["humerus_r"],
    "forearm_l": ["radius_l", "ulna_l"],
    "forearm_r": ["radius_r", "ulna_r"],
    "hand_l": ["wrist_l", "hand_l"],
    "hand_r": ["wrist_r", "hand_r"],
    "thigh_l": ["femur_l", "patella_l"],
    "thigh_r": ["femur_r", "patella_r"],
    "shin_l": ["tibia_l", "fibula_l", "patella_l", "ankle_l"],
    "shin_r": ["tibia_r", "fibula_r", "patella_r", "ankle_r"],
    "foot_l": ["ankle_l", "foot_l"],
    "foot_r": ["ankle_r", "foot_r"],
}

# Joint-angle-limit violations at a joint node distribute a dislocation
# stress onto the bones of that joint's limb.
JOINT_BONE_MAP = {
    "neck": [f"cervical_{i}" for i in range(1, 8)],
    "shoulder_l": ["scapula_l", "clavicle_l", "humerus_l"],
    "shoulder_r": ["scapula_r", "clavicle_r", "humerus_r"],
    "upper_arm_l": ["humerus_l", "radius_l", "ulna_l"],
    "upper_arm_r": ["humerus_r", "radius_r", "ulna_r"],
    "forearm_l": ["radius_l", "ulna_l", "wrist_l"],
    "forearm_r": ["radius_r", "ulna_r", "wrist_r"],
    "thigh_l": ["femur_l", "patella_l", "tibia_l"],
    "thigh_r": ["femur_r", "patella_r", "tibia_r"],
    "shin_l": ["tibia_l", "fibula_l", "ankle_l"],
    "shin_r": ["tibia_r", "fibula_r", "ankle_r"],
}
