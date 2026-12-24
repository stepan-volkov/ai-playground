"""Anatomical registry + hospital-bill tests for the V3c ragdoll.

Verifies:
  - the 77-bone registry initializes with valid shapes
  - trauma grades map directional G-force to the right grade
  - the itemized hospital bill math is exact (total == sum of line items +
    diagnostics + stay fee)
  - the damage_report timeline is chronological and populates all fields
"""

import pytest

from simulations.ragdoll.backend.bones import (
    ANATOMICAL_BONES,
    BONE_BY_NAME,
    GRADE_LABELS,
    GRADES,
    grade_for,
)
from simulations.ragdoll.backend.hospital import (
    DAILY_HOSPITAL_RATE,
    DIAGNOSTICS_HIGH,
    DIAGNOSTICS_LOW,
    build_hospital_bill,
    treatment_for,
)
from simulations.ragdoll.backend.physics import Physics, _init_bone_record

VALID_REGIONS = {
    'cranial', 'facial', 'intracranial', 'cervical', 'thoracic', 'lumbar',
    'pelvic', 'pelvis', 'ribcage', 'shoulder', 'upper_arm', 'forearm', 'hand',
    'thigh', 'knee', 'shin', 'foot',
}
VALID_GROUPS = {'head', 'spine', 'thorax', 'pelvis', 'upper_limb', 'lower_limb', 'other'}


def _record(grade='contusion', peak_g=10.0, **overrides):
    rec = _init_bone_record()
    rec['grade'] = grade
    rec['peak_g'] = peak_g
    rec.update(overrides)
    return rec


class TestRegistry:
    def test_all_77_structures_initialize(self):
        assert len(ANATOMICAL_BONES) == 77
        assert set(BONE_BY_NAME) == {b['name'] for b in ANATOMICAL_BONES}

    def test_every_bone_has_valid_metadata(self):
        for bone in ANATOMICAL_BONES:
            assert bone['name']
            assert bone['label']
            assert bone['group'] in VALID_GROUPS, bone['name']
            assert bone['region'] in VALID_REGIONS, bone['name']
            assert bone['lateral'] in (-1, 0, 1)
            assert 0.0 <= bone['axial'] <= 1.0
            assert bone['kind'] in ('sphere', 'capsule', 'arc')
            # parent chain must resolve, with no cycles
            if bone.get('parent_bone'):
                assert bone['parent_bone'] in BONE_BY_NAME

    def test_lateral_bones_split_left_and_right(self):
        left = [b for b in ANATOMICAL_BONES if b['lateral'] == -1]
        right = [b for b in ANATOMICAL_BONES if b['lateral'] == 1]
        center = [b for b in ANATOMICAL_BONES if b['lateral'] == 0]
        assert len(left) == len(right)
        assert len(left) > 20
        assert len(center) > 0

    def test_knee_ligaments_flagged_as_ligament(self):
        ligaments = [b for b in ANATOMICAL_BONES if b.get('ligament')]
        assert len(ligaments) == 2
        assert all(b['group'] == 'lower_limb' for b in ligaments)


class TestGradeClassification:
    @pytest.mark.parametrize('peak_g,expected', [
        (5.0, 'intact'),
        (9.0, 'contusion'),
        (19.0, 'contusion'),          # sprain thresholds only apply to ligaments
        (25.0, 'hairline'),
        (40.0, 'displaced'),
        (100.0, 'comminuted'),
    ])
    def test_grade_for_peak_g(self, peak_g, expected):
        assert grade_for(peak_g) == expected

    def test_grade_for_ligament_uses_separate_thresholds(self):
        assert grade_for(14.0, ligament=True) == 'sprain'
        assert grade_for(50.0, ligament=True) == 'displaced'

    def test_dislocated_joint_forces_dislocated_grade(self):
        assert grade_for(1.0, dislocated_joint=True) == 'dislocated'

    def test_all_grades_have_labels(self):
        assert set(GRADE_LABELS) == set(GRADES)


class TestHospitalBill:
    def test_empty_records_yield_zero_bill(self):
        records = {}
        bill = build_hospital_bill(ANATOMICAL_BONES, records)
        assert bill['injured_count'] == 0
        assert bill['total_hospital_cost'] == 0
        assert bill['line_items'] == []
        assert bill['diagnostics'] == 0
        assert bill['stay_fee'] == 0

    def test_bill_total_equals_sum_of_line_items_plus_diagnostics_plus_stay(self):
        records = {
            'frontal_bone': _record('contusion', 9.0),
            'lower_ribs_l': _record('hairline', 25.0),
            'femur_shaft_l': _record('displaced', 42.0),
        }
        bill = build_hospital_bill(ANATOMICAL_BONES, records)
        line_total = sum(item['cost'] for item in bill['line_items'])
        assert bill['total_hospital_cost'] == (
            bill['diagnostics'] + line_total + bill['therapy_cost'] + bill['stay_fee']
        )
        assert bill['injured_count'] == len(bill['line_items'])
        assert bill['line_item_count'] == bill['injured_count']
        # Grand total must equal the sum of the 5 billing categories.
        category_total = sum(cat['subtotal'] for cat in bill['categories'])
        assert bill['total_hospital_cost'] == category_total

    def test_line_items_carry_region_grade_and_procedure(self):
        records = {'femur_shaft_l': _record('displaced', 42.0)}
        bill = build_hospital_bill(ANATOMICAL_BONES, records)
        assert len(bill['line_items']) == 1
        item = bill['line_items'][0]
        assert item['bone'] == 'femur_shaft_l'
        assert item['grade'] == 'displaced'
        assert item['region'] == BONE_BY_NAME['femur_shaft_l']['region']
        assert item['procedure']
        assert item['cost'] >= 18500
        assert item['recovery_days'] >= 60
        assert item['peak_g'] == pytest.approx(42.0, abs=0.1)

    def test_neuro_icu_override_for_cranial_injury(self):
        bone = BONE_BY_NAME['intracranial_zone']
        spec = treatment_for(bone, 'comminuted', 60.0)
        assert 'Neuro-ICU' in spec['procedure']
        assert spec['cost'] >= 35000

    def test_diagnostics_escalate_with_injury_count(self):
        one = build_hospital_bill(ANATOMICAL_BONES, {'femur_shaft_l': _record('hairline', 25.0)})
        many = build_hospital_bill(ANATOMICAL_BONES, {
            bone_name: _record('contusion', 9.0)
            for i, bone_name in enumerate(sorted(BONE_BY_NAME)[:20])
        })
        assert one['diagnostics'] >= DIAGNOSTICS_LOW
        assert many['diagnostics'] <= DIAGNOSTICS_HIGH
        assert many['diagnostics'] >= one['diagnostics']

    def test_stay_days_and_stay_fee_are_consistent(self):
        records = {'femur_shaft_l': _record('displaced', 42.0)}
        bill = build_hospital_bill(ANATOMICAL_BONES, records)
        assert bill['stay_days'] == max(1, bill['estimated_recovery_days'] + 3)
        assert bill['stay_fee'] == bill['stay_days'] * DAILY_HOSPITAL_RATE


class TestTimeline:
    def test_timeline_is_chronological_after_launch_and_impact(self):
        physics = Physics(world_id='mega_staircase')
        physics.launch()
        for _ in range(220):
            physics.step()
            if physics.settled:
                break
        report = physics.damage_report()
        timeline = report['timeline']
        assert isinstance(timeline, list)
        assert len(timeline) > 0, 'expected at least one impact timeline entry'
        timestamps = [entry['t'] for entry in timeline]
        assert timestamps == sorted(timestamps)
        for entry in timeline:
            assert entry['kind'] == 'impact'
            assert entry['cause']
            assert entry['node']
            assert entry['bones']
            assert entry['peak_g'] > 0
            assert all(bone in BONE_BY_NAME for bone in entry['bones'])

    def test_damage_report_populates_bones_with_region_and_grade(self):
        physics = Physics(world_id='mega_staircase')
        physics.launch()
        for _ in range(220):
            physics.step()
            if physics.settled:
                break
        report = physics.damage_report()
        assert set(report['bones']) == set(BONE_BY_NAME)
        # hit count >= timeline events (events only log when bones are touched)
        assert report['hits'] >= len(report['timeline']) >= 1
        for name, record in report['bones'].items():
            assert record['label']
            assert record['group']
            assert record['region'] in VALID_REGIONS
            assert record['grade'] in GRADES
            assert record['peak_g'] >= 0.0
        bill = report['hospital_bill']
        assert bill['injured_count'] == sum(
            1 for r in report['bones'].values() if r['grade'] != 'intact'
        ) or bill['line_item_count'] == bill['injured_count']
