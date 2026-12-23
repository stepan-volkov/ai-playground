"""Full-skeleton anatomical bone registry.

Defines the 77 internal anatomical bones driven from the parent macro-limb
physics transforms. The registry is pure data + small helpers — no physics,
no geometry. The physics engine distributes impact stress directionally onto
these bones; the frontend renders them as the X-Ray skeleton overlay;
the /ragdoll/state endpoint serializes per-bone world transforms and the
damage_report (diagnostics, itemized hospital bill, timeline) for the
Post-Launch Damage Report Card.

Each bone carries:
  name        - stable identifier (snake_case)
  label       - human-readable label
  group       - anatomical group (head, spine, thorax, pelvis, upper_limb, lower_limb)
  region      - reporting region (cranial, facial, cervical, thoracic, lumbar,
                pelvis, ribcage, shoulder, upper_arm, forearm, hand, thigh,
                knee, shin, foot)
  parent_bone - name of the parent bone, or None for the root
  macro_limb  - the physics node whose capsule drives this bone
  kind        - "sphere" (joints/patella), "capsule" (limb/spine), "arc" (ribs)
  lateral     - +x (+1), -x (-1) or 0 (center); sign of the anatomical side
  axial       - nominal position along the segment axis, 0..1 (for spine)
  radius      - approximate bone radius in meters
  ligament    - True for knee ligament structures (ACL/MCL)
"""

GRADES = [
    "intact",
    "contusion",
    "sprain",
    "hairline",
    "dislocated",
    "displaced",
    "comminuted",
]

GRADE_LABELS = {
    "intact": "Intact",
    "contusion": "Contusion / Bruised",
    "sprain": "Sprain / Ligament Tear",
    "hairline": "Hairline Fracture",
    "dislocated": "Dislocated",
    "displaced": "Displaced Fracture",
    "comminuted": "Comminuted / Severe Fracture",
}

# G-force thresholds (peak acceleration, in g's) per grade.
GRADE_THRESHOLDS = {
    "intact": 0.0,
    "contusion": 8.0,
    "sprain": 13.0,
    "hairline": 20.0,
    "displaced": 35.0,
    "comminuted": 70.0,
}


def grade_for(peak_g, dislocated_joint=False, ligament=False):
    """Map a bone's peak G-force (and dislocation state) onto a damage grade."""
    if dislocated_joint:
        return "dislocated"
    if ligament:
        if peak_g >= GRADE_THRESHOLDS["displaced"]:
            return "displaced"
        if peak_g >= GRADE_THRESHOLDS["sprain"]:
            return "sprain"
        if peak_g >= GRADE_THRESHOLDS["contusion"]:
            return "contusion"
        return "intact"
    if peak_g >= GRADE_THRESHOLDS["comminuted"]:
        return "comminuted"
    if peak_g >= GRADE_THRESHOLDS["displaced"]:
        return "displaced"
    if peak_g >= GRADE_THRESHOLDS["hairline"]:
        return "hairline"
    if peak_g >= GRADE_THRESHOLDS["contusion"]:
        return "contusion"
    return "intact"


def _b(name, label, group, region, parent, macro, kind, lateral=0, axial=0.0, radius=0.03, ligament=False):
    return {
        "name": name,
        "label": label,
        "group": group,
        "region": region,
        "parent_bone": parent,
        "macro_limb": macro,
        "kind": kind,
        "lateral": lateral,
        "axial": axial,
        "radius": radius,
        "ligament": ligament,
    }


_BONES = []

# ------------------------------------------------------------------
# Head & Face (6)
# ------------------------------------------------------------------
_BONES += [
    _b("frontal_bone", "Frontal Bone (Forehead)", "head", "cranial", None, "head",
       "sphere", 0, 0.80, 0.10),
    _b("parietal_temporal", "Parietal / Temporal Skull (Skull Vault)", "head", "cranial",
       "frontal_bone", "head", "sphere", 0, 1.0, 0.12),
    _b("occipital_base", "Occipital Base (Skull Base / Rear)", "head", "cranial",
       "frontal_bone", "head", "sphere", 0, 0.62, 0.09),
    _b("mandible", "Mandible (Jaw)", "head", "facial", "frontal_bone", "head",
       "sphere", 0, 0.44, 0.05),
    _b("zygomatic_maxilla", "Zygomatic / Maxilla (Facial Bones)", "head", "facial",
       "frontal_bone", "head", "sphere", 0, 0.60, 0.055),
    _b("intracranial_zone", "Concussion / Intracranial Trauma Zone", "head", "intracranial",
       "frontal_bone", "head", "sphere", 0, 0.86, 0.09),
]

# ------------------------------------------------------------------
# Full Spine C1-S1 (24)
# ------------------------------------------------------------------
_BONES.append(
    _b("atlas_axis", "Atlas / Axis (C1–C2)", "spine", "cervical", None, "neck",
       "capsule", 0, 0.84, 0.05)
)
for i in range(3, 8):
    _BONES.append(
        _b(f"cervical_{i}", f"Lower Cervical Spine C{i}", "spine", "cervical",
           "atlas_axis" if i == 3 else f"cervical_{i-1}", "neck", "capsule",
           0, 0.80 - 0.035 * (i - 3), 0.045)
    )
for i in range(1, 7):
    _BONES.append(
        _b(f"thoracic_{i}", f"Upper Thoracic Spine T{i}", "spine", "thoracic",
           "cervical_7" if i == 1 else f"thoracic_{i-1}", "upper_chest", "capsule",
           0, 0.64 - 0.038 * (i - 1), 0.05)
    )
for i in range(7, 13):
    _BONES.append(
        _b(f"thoracic_{i}", f"Lower Thoracic Spine T{i}", "spine", "thoracic",
           f"thoracic_{i-1}", "mid_torso", "capsule",
           0, 0.45 - 0.038 * (i - 7), 0.05)
    )
for i in range(1, 6):
    _BONES.append(
        _b(f"lumbar_{i}", f"Lumbar Spine L{i}", "spine", "lumbar",
           "thoracic_12" if i == 1 else f"lumbar_{i-1}", "mid_torso", "capsule",
           0, 0.21 - 0.038 * (i - 1), 0.055)
    )
_BONES.append(
    _b("sacrum_coccyx", "Sacrum & Coccyx", "spine", "pelvic", "lumbar_5", "pelvis",
       "sphere", 0, 0.0, 0.09)
)

# ------------------------------------------------------------------
# Thoracic Cage & Shoulder Girdle (14)
# ------------------------------------------------------------------
_BONES += [
    _b("manubrium", "Manubrium (Upper Sternum)", "thorax", "ribcage", "thoracic_1",
       "upper_chest", "capsule", 0, 0.60, 0.04),
    _b("sternum_body", "Sternum Body", "thorax", "ribcage", "manubrium",
       "upper_chest", "capsule", 0, 0.42, 0.04),
    _b("upper_ribs_l", "Upper Ribs (L) — Ribs 1–4", "thorax", "ribcage", "sternum_body",
       "upper_chest", "arc", -1, 0.50, 0.035),
    _b("upper_ribs_r", "Upper Ribs (R) — Ribs 1–4", "thorax", "ribcage", "sternum_body",
       "upper_chest", "arc", 1, 0.50, 0.035),
    _b("mid_ribs_l", "Mid Ribs (L) — Ribs 5–8", "thorax", "ribcage", "sternum_body",
       "upper_chest", "arc", -1, 0.36, 0.035),
    _b("mid_ribs_r", "Mid Ribs (R) — Ribs 5–8", "thorax", "ribcage", "sternum_body",
       "upper_chest", "arc", 1, 0.36, 0.035),
    _b("lower_ribs_l", "Floating / Lower Ribs (L) — Ribs 9–12", "thorax", "ribcage",
       "sternum_body", "mid_torso", "arc", -1, 0.30, 0.035),
    _b("lower_ribs_r", "Floating / Lower Ribs (R) — Ribs 9–12", "thorax", "ribcage",
       "sternum_body", "mid_torso", "arc", 1, 0.30, 0.035),
    _b("clavicle_l", "Clavicle (Left)", "thorax", "shoulder", "sternum_body",
       "shoulder_l", "capsule", -1, 0.58, 0.035),
    _b("clavicle_r", "Clavicle (Right)", "thorax", "shoulder", "sternum_body",
       "shoulder_r", "capsule", 1, 0.58, 0.035),
    _b("scapula_l", "Scapula (Left)", "thorax", "shoulder", "clavicle_l",
       "shoulder_l", "arc", -1, 0.55, 0.03),
    _b("scapula_r", "Scapula (Right)", "thorax", "shoulder", "clavicle_r",
       "shoulder_r", "arc", 1, 0.55, 0.03),
    _b("ac_joint_l", "Acromioclavicular (AC) Joint (Left)", "thorax", "shoulder",
       "clavicle_l", "shoulder_l", "sphere", -1, 0.60, 0.04),
    _b("ac_joint_r", "Acromioclavicular (AC) Joint (Right)", "thorax", "shoulder",
       "clavicle_r", "shoulder_r", "sphere", 1, 0.60, 0.04),
]

# ------------------------------------------------------------------
# Upper Extremities (Left & Right) — 6 each (12)
# ------------------------------------------------------------------
for side in ("l", "r"):
    lat = -1 if side == "l" else 1
    label = "Left" if side == "l" else "Right"
    _BONES += [
        _b(f"humerus_{side}", f"Humerus ({label})", "upper_limb", "upper_arm",
           f"ac_joint_{side}", f"upper_arm_{side}", "capsule", lat, 0.0, 0.055),
        _b(f"elbow_olecranon_{side}", f"Elbow Joint / Olecranon ({label})", "upper_limb",
           "upper_arm", f"humerus_{side}", f"upper_arm_{side}", "sphere", lat, 0.0, 0.05),
        _b(f"radius_{side}", f"Radius ({label})", "upper_limb", "forearm",
           f"elbow_olecranon_{side}", f"forearm_{side}", "capsule", lat, 0.0, 0.035),
        _b(f"ulna_{side}", f"Ulna ({label})", "upper_limb", "forearm",
           f"elbow_olecranon_{side}", f"forearm_{side}", "capsule", lat, 0.0, 0.035),
        _b(f"carpal_wrist_{side}", f"Carpal / Wrist Joint ({label})", "upper_limb",
           "hand", f"radius_{side}", f"hand_{side}", "sphere", lat, 0.0, 0.04),
        _b(f"metacarpal_hand_{side}", f"Metacarpals / Hand ({label})", "upper_limb",
           "hand", f"carpal_wrist_{side}", f"hand_{side}", "capsule", lat, 0.0, 0.04),
    ]

# ------------------------------------------------------------------
# Pelvis & Lower Extremities (21)
# ------------------------------------------------------------------
_BONES += [
    _b("iliac_crest_l", "Iliac Crest (Left)", "pelvis", "pelvis", "sacrum_coccyx",
       "pelvis", "capsule", -1, 0.02, 0.06),
    _b("iliac_crest_r", "Iliac Crest (Right)", "pelvis", "pelvis", "sacrum_coccyx",
       "pelvis", "capsule", 1, 0.02, 0.06),
    _b("pubic_rami", "Pubic Rami / Pelvis Ring", "pelvis", "pelvis", "sacrum_coccyx",
       "pelvis", "capsule", 0, 0.04, 0.05),
]
for side in ("l", "r"):
    lat = -1 if side == "l" else 1
    label = "Left" if side == "l" else "Right"
    _BONES += [
        _b(f"hip_joint_{side}", f"Hip Joint / Acetabulum ({label})", "pelvis",
           "pelvis", f"iliac_crest_{side}", "pelvis", "sphere", lat, 0.0, 0.07),
        _b(f"femur_neck_{side}", f"Femur Neck ({label})", "lower_limb", "thigh",
           f"hip_joint_{side}", f"thigh_{side}", "capsule", lat, 0.0, 0.05),
        _b(f"femur_shaft_{side}", f"Femur Shaft ({label})", "lower_limb", "thigh",
           f"femur_neck_{side}", f"thigh_{side}", "capsule", lat, 0.0, 0.065),
        _b(f"patella_{side}", f"Patella (Kneecap) ({label})", "lower_limb", "knee",
           f"femur_shaft_{side}", f"thigh_{side}", "sphere", lat, 0.0, 0.045),
        _b(f"knee_lig_{side}", f"Knee Ligaments ACL/MCL ({label})", "lower_limb", "knee",
           f"patella_{side}", f"thigh_{side}", "capsule", lat, 0.0, 0.04, ligament=True),
        _b(f"tibia_{side}", f"Tibia ({label})", "lower_limb", "shin", f"patella_{side}",
           f"shin_{side}", "capsule", lat, 0.0, 0.05),
        _b(f"fibula_{side}", f"Fibula ({label})", "lower_limb", "shin", f"tibia_{side}",
           f"shin_{side}", "capsule", lat, 0.0, 0.025),
        _b(f"ankle_{side}", f"Ankle — Talus / Malleolus ({label})", "lower_limb", "foot",
           f"tibia_{side}", f"foot_{side}", "sphere", lat, 0.0, 0.045),
        _b(f"foot_{side}", f"Calcaneus / Metatarsals ({label})", "lower_limb", "foot",
           f"ankle_{side}", f"foot_{side}", "capsule", lat, 0.0, 0.04),
    ]

ANATOMICAL_BONES = _BONES
BONE_BY_NAME = {b["name"]: b for b in _BONES}

# Bones directly under each physics macro-limb (for directional force
# distribution). These are the child bones each limb can injure.
NODE_BONE_MAP = {
    "head": ["frontal_bone", "parietal_temporal", "occipital_base", "mandible",
             "zygomatic_maxilla", "intracranial_zone"],
    "neck": ["atlas_axis"] + [f"cervical_{i}" for i in range(3, 8)],
    "upper_chest": [
        "manubrium", "sternum_body",
        "upper_ribs_l", "upper_ribs_r", "mid_ribs_l", "mid_ribs_r",
        "clavicle_l", "clavicle_r", "scapula_l", "scapula_r",
        "ac_joint_l", "ac_joint_r",
        *[f"thoracic_{i}" for i in range(1, 7)],
    ],
    "mid_torso": ["lower_ribs_l", "lower_ribs_r"]
        + [f"thoracic_{i}" for i in range(7, 13)]
        + [f"lumbar_{i}" for i in range(1, 6)],
    "pelvis": ["sacrum_coccyx", "iliac_crest_l", "iliac_crest_r", "pubic_rami",
               "hip_joint_l", "hip_joint_r"],
    "shoulder_l": ["clavicle_l", "scapula_l", "ac_joint_l", "humerus_l"],
    "shoulder_r": ["clavicle_r", "scapula_r", "ac_joint_r", "humerus_r"],
    "upper_arm_l": ["humerus_l", "elbow_olecranon_l"],
    "upper_arm_r": ["humerus_r", "elbow_olecranon_r"],
    "forearm_l": ["radius_l", "ulna_l"],
    "forearm_r": ["radius_r", "ulna_r"],
    "hand_l": ["carpal_wrist_l", "metacarpal_hand_l"],
    "hand_r": ["carpal_wrist_r", "metacarpal_hand_r"],
    "thigh_l": ["femur_neck_l", "femur_shaft_l", "patella_l", "knee_lig_l"],
    "thigh_r": ["femur_neck_r", "femur_shaft_r", "patella_r", "knee_lig_r"],
    "shin_l": ["tibia_l", "fibula_l"],
    "shin_r": ["tibia_r", "fibula_r"],
    "foot_l": ["ankle_l", "foot_l"],
    "foot_r": ["ankle_r", "foot_r"],
}

# Joint-angle-limit violations at a joint node distribute a dislocation
# stress onto the bones of that joint's limb.
JOINT_BONE_MAP = {
    "neck": ["atlas_axis"] + [f"cervical_{i}" for i in range(3, 8)],
    "shoulder_l": ["ac_joint_l", "clavicle_l", "scapula_l", "humerus_l"],
    "shoulder_r": ["ac_joint_r", "clavicle_r", "scapula_r", "humerus_r"],
    "upper_arm_l": ["humerus_l", "elbow_olecranon_l"],
    "upper_arm_r": ["humerus_r", "elbow_olecranon_r"],
    "forearm_l": ["elbow_olecranon_l", "radius_l", "ulna_l"],
    "forearm_r": ["elbow_olecranon_r", "radius_r", "ulna_r"],
    "hand_l": ["carpal_wrist_l", "metacarpal_hand_l"],
    "hand_r": ["carpal_wrist_r", "metacarpal_hand_r"],
    "thigh_l": ["knee_lig_l", "patella_l", "femur_neck_l", "femur_shaft_l"],
    "thigh_r": ["knee_lig_r", "patella_r", "femur_neck_r", "femur_shaft_r"],
    "shin_l": ["tibia_l", "fibula_l"],
    "shin_r": ["tibia_r", "fibula_r"],
}
