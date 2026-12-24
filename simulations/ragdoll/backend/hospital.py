"""Itemized US hospital treatment bill — deterministic, per-bone pricing.

Maps every injured anatomical bone (grade, peak G-force, region) to a
realistic hospital treatment procedure, recovery days, and USD itemized cost.
The damage_report consumes this to build the Post-Launch Hospital Invoice
Summary: total bill, trauma severity, estimated stay/recovery, and the full
line-item breakdown.

Pure data: no physics, no geometry, no I/O.
"""

import math

# Daily room fee (semiprivate, post-acute). Itemized separately as the
# estimated hospital stay line.
DAILY_HOSPITAL_RATE = 2400

# Diagnostic imaging (CT/MRI) — one line, escalating with injury count.
DIAGNOSTICS_LOW = 3200
DIAGNOSTICS_HIGH = 7500

# Ranges (USD) per procedure family.
# (low, high, procedure_label, recovery_days_min, recovery_days_max)
_PROCEDURE_BY_GRADE = {
    "contusion": (350, 950, "Compression wrap & pain management", 3, 7),
    "sprain": (900, 2400, "Immobilizer & physical therapy", 10, 21),
    "hairline": (2800, 6500, "Closed reduction & fiberglass cast", 28, 45),
    "dislocated": (4200, 9800, "Joint reduction & orthopedic immobilizer", 14, 28),
    "displaced": (18500, 48000, "ORIF — titanium plate & screw surgery", 70, 120),
    "comminuted": (18500, 48000, "ORIF — titanium plate & screw surgery", 120, 240),
}

# Region-specific overrides take precedence over plain grade pricing.
_REGION_OVERRIDE = [
    # (region_set, grade_set, label, low, high, recovery_min, recovery_max)
    ({"intracranial"}, None, "Neuro-ICU intracranial monitoring", 35000, 95000, 7, 30),
    ({"cranial", "facial"}, None, "Cranial trauma / facial fracture surgery", 18000, 45000, 14, 45),
    ({"cervical", "thoracic", "lumbar", "pelvic"}, {"displaced", "comminuted", "dislocated"},
     "Spinal fusion / halo traction stabilization", 45000, 125000, 70, 180),
    ({"ribcage"}, {"displaced", "comminuted", "hairline"},
     "Rib fixation (plate / wires)", 12000, 35000, 28, 60),
]

_GRADE_LABELS = {
    "contusion": "Contusion / Bruised",
    "sprain": "Sprain / Ligament Tear",
    "hairline": "Hairline Fracture",
    "dislocated": "Dislocated",
    "displaced": "Displaced Fracture",
    "comminuted": "Comminuted / Severe Fracture",
}

_GRADE_SEVERITY = {
    "contusion": 0.25,
    "sprain": 0.35,
    "hairline": 0.5,
    "dislocated": 0.6,
    "displaced": 0.85,
    "comminuted": 1.0,
}



# ---------------------------------------------------------------------------
# Hospital bill categories (Hall-of-Meat style itemized invoice).
# ---------------------------------------------------------------------------
CATEGORIES = (
    ("diagnostics", "Emergency Trauma & CT/MRI Diagnostics"),
    ("orthopedic", "Orthopedic & Surgical Procedures"),
    ("soft_tissue", "Soft Tissue Reconstruction"),
    ("wound_care", "Wound Care & ICU"),
    ("therapy", "Physical Therapy & Rehabilitation"),
)
_CATEGORY_LABELS = dict(CATEGORIES)

# Which bone grades are surgical (orthopedic) vs. reconstructive (soft tissue).
_ORTHOPEDIC_GRADES = {"hairline", "displaced", "comminuted", "dislocated"}
_SOFT_TISSUE_GRADES = {"contusion", "sprain"}

# Category assignment for non-bone soft-tissue line items.
_CATEGORY_BY_ITEM = {
    "road_rash": "wound_care",
    "laceration": "wound_care",
    "bruise": "soft_tissue",
    "muscle_strain": "soft_tissue",
    "organ": "soft_tissue",
    "therapy": "therapy",
}

# Trauma severity ratings mapped from the 0-100 severity score.
_SEVERITY_RATING_BANDS = (
    (75.0, "Catastrophic"),
    (50.0, "Critical"),
    (25.0, "Severe"),
    (10.0, "Moderate"),
    (0.0, "Minor"),
)

# Internal organ zones (physics -> hospital).
_ORGAN_SPECS = {
    "neuro": ("Concussion / Traumatic Brain Injury", 12000, 95000, 7, 30, 0.9),
    "pulmonary": ("Pulmonary Contusion (Lung Bruising)", 4500, 18000, 14, 28, 0.7),
    "hepatic": ("Hepatic/Splenic Blunt Trauma (Liver)", 18000, 65000, 21, 60, 0.8),
    "splenic": ("Hepatic/Splenic Blunt Trauma (Spleen)", 18000, 65000, 21, 60, 0.8),
    "cardiac": ("Cardiac Contusion", 12000, 42000, 21, 45, 0.75),
}

# Macro-limb -> muscle/tendon display label + recovery range.
_MUSCLE_SPECS = {
    "head": ("Cranial Contusion & Scalp", 1500, 9, 21),
    "neck": ("Cervical Muscle Strain (Whiplash)", 2500, 7, 21),
    "upper_chest": ("Pectoral & Abdominal Wall Contusion", 2500, 10, 28),
    "mid_torso": ("Abdominal Wall Contusion & Ligament Sprain", 2500, 10, 28),
    "pelvis": ("Pelvic Bone & Muscle Strain", 3500, 14, 45),
    "shoulder": ("Deltoid / Rotator Cuff Tear", 4500, 21, 60),
    "upper_arm": ("Biceps / Triceps Contusion & Tear", 3500, 14, 42),
    "forearm": ("Forearm Muscle Strain", 2200, 10, 35),
    "hand": ("Wrist/Hand Tendon Strain", 1800, 7, 21),
    "thigh": ("Quadriceps / Hamstring Strain & Tear", 4500, 21, 70),
    "shin": ("Gastrocnemius (Calf) Strain", 2500, 10, 42),
    "foot": ("Achilles Tendon Sprain / Rupture", 3500, 21, 70),
}


def _intensity(peak_g, grade):
    """0..1 intensity factor derived from peak G-force for a given grade."""
    if grade == "comminuted":
        return min(1.0, max(0.35, (peak_g - 70.0) / 70.0 + 0.35))
    if grade == "displaced":
        return min(1.0, max(0.30, (peak_g - 35.0) / 35.0 + 0.30))
    if grade == "hairline":
        return min(1.0, max(0.0, (peak_g - 20.0) / 15.0))
    if grade == "sprain":
        return min(1.0, max(0.0, (peak_g - 13.0) / 22.0))
    if grade == "contusion":
        return min(1.0, max(0.0, (peak_g - 8.0) / 12.0))
    if grade == "dislocated":
        return min(1.0, max(0.25, (peak_g - 8.0) / 62.0 + 0.25))
    return 0.0


def _round_50(value):
    return int(round(value / 50.0) * 50)


def _override_for(region, grade):
    for regions, grades, label, low, high, days_min, days_max in _REGION_OVERRIDE:
        if region in regions and (grades is None or grade in grades):
            return label, low, high, days_min, days_max
    return None


def _severity_of(grade):
    """Severity weight for a given grade (0..1)."""
    return _GRADE_SEVERITY.get(grade, 0.0)


def treatment_for(bone, grade, peak_g):
    """Return {label, procedure, cost, recovery_days, severity_weight} for one bone."""
    if grade == "intact":
        return None
    region = bone.get("region", "")
    override = _override_for(region, grade)
    if override:
        label, low, high, days_min, days_max = override
        intensity = _intensity(peak_g, grade)
        cost = _round_50(low + (high - low) * intensity)
        recovery = days_min + int(round((days_max - days_min) * intensity))
        return {
            "label": label,
            "procedure": label,
            "cost": cost,
            "recovery_days": recovery,
            "severity_weight": _severity_of(grade),
        }
    spec = _PROCEDURE_BY_GRADE.get(grade)
    if spec is None:
        return None
    low, high, procedure, days_min, days_max = spec
    intensity = _intensity(peak_g, grade)
    cost = _round_50(low + (high - low) * intensity)
    recovery = days_min + int(round((days_max - days_min) * intensity))
    return {
        "label": procedure,
        "procedure": procedure,
        "cost": cost,
        "recovery_days": recovery,
        "severity_weight": _severity_of(grade),
    }


def build_hospital_bill(bones, records, *, soft_tissue=None, combo_multiplier=1.0):
    """Build the itemized hospital bill from registry bones + trauma records.

    bones   - iterable of registry bone dicts (each with name/label/group/region)
    records - dict name -> trauma record {"grade", "peak_g", ...}
    soft_tissue (optional) - {"nodes": {name: {"bruise", "abrasion", "hits",
        "last_impact_t"}}, "organs": {zone: {"grade", "severity", "cause",
        "last_t"}}, "lacerations": int}
    combo_multiplier (optional) - best crash-combo multiplier to surface.

    Returns a dict consumed by the damage_report and the viewer.
    """
    soft_tissue = soft_tissue or {}
    nodes = soft_tissue.get("nodes", {}) or {}
    organs = soft_tissue.get("organs", {}) or {}
    laceration_count = int(soft_tissue.get("lacerations", 0) or 0)

    line_items = []
    severity_total = 0.0
    peak_g_max = 0.0
    max_recovery = 0

    # -- bone line items -------------------------------------------------
    for bone in bones:
        rec = records.get(bone["name"])
        if rec is None:
            continue
        grade = rec.get("grade", "intact")
        if grade == "intact":
            continue
        peak_g = rec.get("peak_g", 0.0)
        spec = treatment_for(bone, grade, peak_g)
        if spec is None:
            continue
        peak_g_max = max(peak_g_max, peak_g)
        severity_total += spec["severity_weight"] * min(1.0, peak_g / 100.0)
        category = "orthopedic" if grade in _ORTHOPEDIC_GRADES else "soft_tissue"
        line_items.append({
            "bone": bone["name"],
            "label": bone["label"],
            "region": bone.get("region", ""),
            "grade": grade,
            "grade_label": _GRADE_LABELS.get(grade, grade),
            "procedure": spec["procedure"],
            "cost": spec["cost"],
            "recovery_days": spec["recovery_days"],
            "peak_g": round(peak_g, 1),
            "category": category,
            "cause": rec.get("impact_cause"),
            "timestamp": rec.get("timestamp"),
            "subtype": "bone",
        })
        max_recovery = max(max_recovery, spec["recovery_days"])

    # -- soft-tissue line items ------------------------------------------
    max_abrasion = 0.0
    max_bruise = 0.0
    for node_name, st in nodes.items():
        bruise = float(st.get("bruise", 0.0) or 0.0)
        abrasion = float(st.get("abrasion", 0.0) or 0.0)
        max_abrasion = max(max_abrasion, abrasion)
        max_bruise = max(max_bruise, bruise)
        # Muscle/tendon strain — one item per reasonably-bruised macro-limb.
        macro = _macro_limb_for(node_name)
        if bruise >= 0.12 and macro in _MUSCLE_SPECS:
            label, low, days_min, days_max = _MUSCLE_SPECS[macro]
            intensity = min(1.0, max(0.15, bruise))
            cost = _round_50(low * (0.7 + 1.4 * intensity))
            recovery = days_min + int(round((days_max - days_min) * intensity))
            severity_total += 0.30 * intensity
            line_items.append({
                "bone": node_name,
                "label": label,
                "region": "soft_tissue",
                "grade": "strain" if bruise < 0.6 else "tear",
                "grade_label": "Muscle Strain" if bruise < 0.6 else "Muscle Tear",
                "procedure": label,
                "cost": cost,
                "recovery_days": recovery,
                "peak_g": round(bruise * 12.0, 1),
                "category": "soft_tissue",
                "cause": "Blunt Trauma",
                "timestamp": st.get("last_impact_t"),
                "subtype": "muscle_strain",
            })
            max_recovery = max(max_recovery, recovery)

    # Organ zones (severity >= 0.25 => billable).
    for zone, org in organs.items():
        spec = _ORGAN_SPECS.get(zone)
        if spec is None:
            continue
        label, low, high, days_min, days_max, weight = spec
        severity = float(org.get("severity", 0.0) or 0.0)
        if severity < 0.20:
            continue
        cost = _round_50(low + (high - low) * severity)
        recovery = days_min + int(round((days_max - days_min) * severity))
        severity_total += weight * severity
        grade = org.get("grade") or ("severe" if severity >= 0.4 else "mild")
        line_items.append({
            "bone": zone,
            "label": label,
            "region": "visceral",
            "grade": grade,
            "grade_label": f"{label} — {grade.title()}",
            "procedure": label,
            "cost": cost,
            "recovery_days": recovery,
            "peak_g": round(severity * 60.0, 1),
            "category": "soft_tissue",
            "cause": org.get("cause") or "Blunt Trauma",
            "timestamp": org.get("last_t"),
            "subtype": "organ",
        })
        max_recovery = max(max_recovery, recovery)

    # Road-rash / abrasions — one aggregate line.
    if max_abrasion > 0.05:
        abrasion_intensity = min(1.0, max_abrasion)
        cost = _round_50(800 + 2600 * abrasion_intensity)
        recovery = 7 + int(round(14 * abrasion_intensity))
        severity_total += 0.25 * abrasion_intensity
        line_items.append({
            "bone": "abrasions",
            "label": "Road-Rash / Abrasions",
            "region": "skin",
            "grade": "abrasion",
            "grade_label": "Grade-3 Abrasion" if abrasion_intensity >= 0.6 else "Abrasion",
            "procedure": "Wound Cleaning & Bandaging",
            "cost": cost,
            "recovery_days": recovery,
            "peak_g": 0.0,
            "category": "wound_care",
            "cause": "Surface Slide",
            "timestamp": max((st.get("last_impact_t") or 0.0) for st in nodes.values()) or None,
            "subtype": "road_rash",
        })
        max_recovery = max(max_recovery, recovery)

    # Deep bruising — aggregate integument line.
    if max_bruise > 0.08:
        cost = _round_50(600 + 1800 * max_bruise)
        severity_total += 0.20 * max_bruise
        line_items.append({
            "bone": "bruising",
            "label": "Deep Hematomas / Bruising",
            "region": "integument",
            "grade": "contusion",
            "grade_label": "Severe Contusion" if max_bruise >= 0.6 else "Contusion",
            "procedure": "Wound Care & Compression",
            "cost": cost,
            "recovery_days": 3 + int(round(4 * max_bruise)),
            "peak_g": round(max_bruise * 8.0, 1),
            "category": "soft_tissue",
            "cause": "Blunt Trauma",
            "timestamp": None,
            "subtype": "bruise",
        })

    # Lacerations (glass/debris) — one aggregate line.
    if laceration_count > 0:
        cost = _round_50(2400 + 1800 * min(5, laceration_count))
        severity_total += 0.4 * min(1.0, laceration_count / 3.0)
        line_items.append({
            "bone": "lacerations",
            "label": "Lacerations & Wound Repair",
            "region": "integument",
            "grade": "laceration",
            "grade_label": "Laceration",
            "procedure": "Wound Repair & Sutures",
            "cost": cost,
            "recovery_days": 7 + laceration_count * 2,
            "peak_g": 0.0,
            "category": "wound_care",
            "cause": "Sharp Debris Impact",
            "timestamp": None,
            "subtype": "laceration",
        })
        max_recovery = max(max_recovery, line_items[-1]["recovery_days"])

    # -- totals -------------------------------------------------------------
    injured_count = len(line_items)
    if injured_count == 0:
        return {
            "injured_count": 0,
            "total_hospital_cost": 0,
            "line_items": [],
            "diagnostics": 0,
            "stay_fee": 0,
            "stay_days": 0,
            "estimated_recovery_days": 0,
            "severity_score": 0.0,
            "peak_g_max": 0.0,
            "line_item_count": 0,
            "severity_rating": "Minor",
            "categories": [],
            "combo_multiplier": round(float(combo_multiplier or 1.0), 1),
            "laceration_count": 0,
            "insured_oop": 0,
            "insurance_paid": 0,
            "uninsured_oop": 0,
            "therapy_cost": 0,
        }

    # Physical therapy aggregate (separate billing component, not a bone line).
    recovery = max(max_recovery, 3)
    therapy_cost = _round_50(recovery * 450.0)
    line_item_count = injured_count

    diagnostics = _round_50(DIAGNOSTICS_LOW + (DIAGNOSTICS_HIGH - DIAGNOSTICS_LOW) * min(1.0, (injured_count - 1) / 12.0))
    stay_days = max(1, max_recovery + 3)
    stay_fee = stay_days * DAILY_HOSPITAL_RATE
    subtotal = sum(item["cost"] for item in line_items)
    total = diagnostics + subtotal + therapy_cost + stay_fee

    severity_score = min(100.0, round(severity_total * 100.0, 1))

    # 5-category rollups (sum of subtotals == total).
    category_items = {cid: [] for cid, _ in CATEGORIES}
    category_items["therapy"] = [{
        "bone": "physical_therapy",
        "label": "Physical Therapy & Rehabilitation",
        "cost": therapy_cost,
        "category": "therapy",
        "cause": "Rehabilitation",
        "timestamp": None,
        "grade": None,
        "grade_label": None,
        "procedure": "Physical Therapy & Rehabilitation",
    }]
    for item in line_items:
        cat = item.get("category", "soft_tissue")
        if cat in category_items:
            category_items[cat].append(item)
    categories = []
    for cid, cid_label in CATEGORIES:
        items = category_items.get(cid, [])
        if cid == "diagnostics":
            items = [{"bone": "diagnostics", "label": "Emergency Trauma & CT/MRI Diagnostics",
                      "cost": diagnostics, "category": "diagnostics", "cause": None,
                      "timestamp": None, "grade": None, "grade_label": None,
                      "procedure": "CT / MRI / Diagnostics"}]
        if cid == "wound_care":
            # Add the ICU stay fee as a wound-care line item.
            items = list(items) + [{"bone": "icu_stay", "label": "ICU Stay", "cost": stay_fee,
                                    "category": "wound_care", "cause": None,
                                    "timestamp": None, "grade": None,
                                    "grade_label": None, "procedure": "ICU Stay"}]
        if not items:
            continue
        subtotal_cat = sum(i["cost"] for i in items)
        categories.append({
            "id": cid,
            "name": cid_label,
            "subtotal": subtotal_cat,
            "item_count": len(items),
            "items": items,
        })

    insured_oop = _round_50(total * 0.20)
    insurance_paid = total - insured_oop
    uninsured_oop = total

    severity_rating = None
    for threshold, label in _SEVERITY_RATING_BANDS:
        if severity_score >= threshold:
            severity_rating = label
            break

    return {
        "injured_count": injured_count,
        "total_hospital_cost": total,
        "line_items": line_items,
        "diagnostics": diagnostics,
        "stay_fee": stay_fee,
        "stay_days": stay_days,
        "estimated_recovery_days": max_recovery,
        "severity_score": severity_score,
        "severity_rating": severity_rating,
        "peak_g_max": round(peak_g_max, 1),
        "line_item_count": line_item_count,
        "categories": categories,
        "combo_multiplier": round(float(combo_multiplier or 1.0), 1),
        "laceration_count": laceration_count,
        "insured_oop": insured_oop,
        "insurance_paid": insurance_paid,
        "uninsured_oop": uninsured_oop,
        "therapy_cost": therapy_cost,
    }


def _macro_limb_for(node_name):
    """Map a physics node name to the coarse macro-limb bucket used for pricing."""
    name = (node_name or "").lower()
    if name == "head":
        return "head"
    if name == "neck":
        return "neck"
    if name in ("upper_chest", "chest", "pectoral"):
        return "upper_chest"
    if name in ("mid_torso", "torso", "abdominal", "abdomen"):
        return "mid_torso"
    if name == "pelvis":
        return "pelvis"
    if name in ("shoulder", "deltoid", "left_shoulder", "right_shoulder") or name.startswith("left_shoulder") or name.startswith("right_shoulder"):
        return "shoulder"
    if name.endswith("_upper_arm") or name in ("upper_arm", "arm") or "upper_arm" in name:
        return "upper_arm"
    if name.endswith("_forearm") or name in ("forearm", "fore_arm") or "forearm" in name:
        return "forearm"
    if name.endswith("_hand") or name in ("hand", "wrist", "hand_l", "hand_r") or "hand" in name:
        return "hand"
    if name.endswith("_thigh") or "thigh" in name:
        return "thigh"
    if name.endswith("_shin") or "shin" in name or "calf" in name:
        return "shin"
    if name.endswith("_foot") or "foot" in name or "ankle" in name or "heel" in name:
        return "foot"
    return "upper_chest"



