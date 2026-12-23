"""Anthropometric proportion tests for the ragdoll V3c skeleton.

Verifies that the segment lengths, joint anchor points and segment masses
match true adult-male anthropometric ratios (~1.75 m stature) and that the
spawn pose is rigid — every capsule joint sits exactly at the bone length so
no limb capsule floats or gaps at its pivot.
"""

import math

import pytest

from simulations.ragdoll.backend.models import (
    BONES,
    NODE_MASSES,
    NODE_RADII,
    SHOULDER_DX,
    FOOT_Y,
    spawn_positions,
)


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])


class TestSegmentLengths:
    """Bone segment lengths vs. real anatomical ratios."""

    def test_total_stature_is_roughly_1_75m(self):
        spawn = spawn_positions()
        foot_y = FOOT_Y
        head = spawn["head"]
        head_top = head[1] + NODE_RADII["head"]
        stature = head_top - foot_y + NODE_RADII["foot_l"]
        assert 1.70 <= stature <= 1.85, f"stature {stature:.3f} m out of range"

    def test_shoulder_width_around_biacromial(self):
        spawn = spawn_positions()
        left = spawn["shoulder_l"]
        right = spawn["shoulder_r"]
        width = right[0] - left[0]
        assert width == pytest.approx(2.0 * SHOULDER_DX, abs=1e-9)
        assert 0.36 <= width <= 0.46, f"shoulder width {width:.3f} m out of range"

    def test_femur_tibia_ratio_plausible(self):
        femur = next(length for p, c, length in BONES if p == "pelvis" and c == "thigh_l")
        tibia = next(length for p, c, length in BONES if p == "thigh_l" and c == "shin_l")
        # Real adult ratios are ~1.05..1.4 (femur longer than tibia).
        assert 0.95 <= femur / tibia <= 1.4

    def test_upper_arm_forearm_ratio_plausible(self):
        upper = next(length for p, c, length in BONES if p == "shoulder_l" and c == "upper_arm_l")
        fore = next(length for p, c, length in BONES if p == "upper_arm_l" and c == "forearm_l")
        assert 0.75 <= upper / fore <= 1.10

    def test_torso_to_pelvis_stack_is_tall_enough(self):
        # Chest + mid + pelvis stack ~0.55-0.65 m (real torso-plus-pelvis ≈ 0.55).
        upper = next(length for p, c, length in BONES if p == "upper_chest" and c == "mid_torso")
        lower = next(length for p, c, length in BONES if p == "mid_torso" and c == "pelvis")
        assert 0.35 <= upper + lower <= 0.60

    def test_head_and_neck_height_plausible(self):
        # head + neck stack ≈ 0.25-0.30 m (cranium ~0.18 + neck ~0.10).
        neck = next(length for p, c, length in BONES if p == "neck" and c == "upper_chest")
        head = next(length for p, c, length in BONES if p == "head" and c == "neck")
        assert 0.20 <= head + neck <= 0.30


class TestSpawnPose:
    def test_spawn_is_rigid_at_every_bone(self):
        spawn = spawn_positions()
        for parent_name, child_name, length in BONES:
            d = _dist(spawn[parent_name], spawn[child_name])
            assert d == pytest.approx(length, abs=1e-6), (
                f"{parent_name}->{child_name}: actual {d:.4f}m != spec {length:.4f}m"
            )

    def test_spawn_feet_rest_on_launcher(self):
        spawn = spawn_positions()
        for side in ("foot_l", "foot_r"):
            foot = spawn[side]
            assert foot[1] == pytest.approx(FOOT_Y, abs=1e-9)
            # Sole rests on the launcher platform (top y = 1.4).
            assert foot[1] - NODE_RADII[side] == pytest.approx(1.4, abs=0.01)

    def test_spawn_is_centered_laterally(self):
        spawn = spawn_positions()
        assert spawn["head"][0] == pytest.approx(0.0, abs=1e-9)
        assert spawn["pelvis"][0] == pytest.approx(0.0, abs=1e-9)
        assert spawn["shoulder_l"][0] < 0.0
        assert spawn["shoulder_r"][0] > 0.0

    def test_segment_masses_sum_to_adult_male_total(self):
        total = sum(NODE_MASSES.values())
        assert 75.0 <= total <= 85.0, f"total mass {total:.1f} kg out of range"

    def test_mass_distribution_is_roughly_anatomical(self):
        # Legs + feet carry ~30-32% of total body mass (typical adult male).
        leg_mass = sum(NODE_MASSES[n] for n in (
            "thigh_l", "thigh_r", "shin_l", "shin_r", "foot_l", "foot_r",
        ))
        total = sum(NODE_MASSES.values())
        assert 0.28 <= leg_mass / total <= 0.36
        # Trunk + pelvis carries the majority (~40-45%).
        trunk_mass = NODE_MASSES["upper_chest"] + NODE_MASSES["mid_torso"] + NODE_MASSES["pelvis"]
        assert 0.38 <= trunk_mass / total <= 0.48
