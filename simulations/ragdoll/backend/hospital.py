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

_GRADE_SEVERITY = {
    "contusion": 0.25,
    "sprain": 0.35,
    "hairline": 0.5,
    "dislocated": 0.6,
    "displaced": 0.85,
    "comminuted": 1.0,
}


def _severity_of(grade):
    return _GRADE_SEVERITY.get(grade, 0.0)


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


def build_hospital_bill(bones, records):
    """Build the itemized hospital bill from registry bones + trauma records.

    bones   - iterable of registry bone dicts (each with name/label/group/region)
    records - dict name -> trauma record {"grade", "peak_g", ...}

    Returns a dict consumed by the damage_report and the viewer.
    """
    line_items = []
    severity_total = 0.0
    peak_g_max = 0.0
    max_recovery = 0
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
        })
        max_recovery = max(max_recovery, spec["recovery_days"])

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
        }

    diagnostics = _round_50(DIAGNOSTICS_LOW + (DIAGNOSTICS_HIGH - DIAGNOSTICS_LOW) * min(1.0, (injured_count - 1) / 12.0))
    stay_days = max(1, max_recovery + 3)
    stay_fee = stay_days * DAILY_HOSPITAL_RATE
    subtotal = sum(item["cost"] for item in line_items)
    total = diagnostics + subtotal + stay_fee

    severity_score = min(100.0, round(severity_total * 100.0, 1))

    return {
        "injured_count": injured_count,
        "total_hospital_cost": total,
        "line_items": line_items,
        "diagnostics": diagnostics,
        "stay_fee": stay_fee,
        "stay_days": stay_days,
        "estimated_recovery_days": max_recovery,
        "severity_score": severity_score,
        "peak_g_max": round(peak_g_max, 1),
        "line_item_count": injured_count,
    }


_GRADE_LABELS = {
    "contusion": "Contusion / Bruised",
    "sprain": "Sprain / Ligament Tear",
    "hairline": "Hairline Fracture",
    "dislocated": "Dislocated",
    "displaced": "Displaced Fracture",
    "comminuted": "Comminuted / Severe Fracture",
}
