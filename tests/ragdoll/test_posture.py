"""Natural posture springs + post-landing limb separation (in-memory).

Verifies that the passive muscle-tone springs pull the airborne ragdoll
toward a natural human reflex pose (knees slightly bent, elbows/shoulders
open, spine stacked) without fighting the launch, and that the post-landing
separation pass pushes overlapping limbs apart without moving bonded pairs.
"""

import math

import pytest

from simulations.ragdoll.backend.physics import Physics, _length, _dot


def _fresh():
    physics = Physics(world_id='mega_staircase')
    physics.launch(velocity=[0.0, 14.0, 18.0], spin_rads=0.0)
    return physics


def _joint_angle(physics, joint_name, parent_name, child_name):
    joint = physics.nodes[joint_name]
    parent = physics.nodes[parent_name]
    child = physics.nodes[child_name]
    vp = (parent.x - joint.x, parent.y - joint.y, parent.z - joint.z)
    vc = (child.x - joint.x, child.y - joint.y, child.z - joint.z)
    lp = _length(vp)
    lc = _length(vc)
    if lp < 1e-9 or lc < 1e-9:
        return None
    dot = _dot((vp[0] / lp, vp[1] / lp, vp[2] / lp), (vc[0] / lc, vc[1] / lc, vc[2] / lc))
    return math.acos(max(-1.0, min(1.0, dot)))


class TestAirbornePostureSprings:
    def test_neck_spring_pulls_head_toward_target(self):
        physics = _fresh()
        before = _joint_angle(physics, 'neck', 'upper_chest', 'head')
        assert before is not None
        physics._apply_posture_springs()
        after = _joint_angle(physics, 'neck', 'upper_chest', 'head')
        # Target angle is 2.80 rad; spring must move closer to it.
        assert abs(after - 2.80) < abs(before - 2.80)

    def test_knee_spring_bends_toward_target(self):
        physics = _fresh()
        before = _joint_angle(physics, 'thigh_l', 'pelvis', 'shin_l')
        assert before is not None
        physics._apply_posture_springs()
        after = _joint_angle(physics, 'thigh_l', 'pelvis', 'shin_l')
        # Target angle is 2.05 rad; spring must move closer to it.
        assert abs(after - 2.05) < abs(before - 2.05)

    def test_shoulder_spring_opens_toward_target(self):
        physics = _fresh()
        before = _joint_angle(physics, 'shoulder_l', 'upper_chest', 'upper_arm_l')
        assert before is not None
        physics._apply_posture_springs()
        after = _joint_angle(physics, 'shoulder_l', 'upper_chest', 'upper_arm_l')
        # Target angle is 1.75 rad.
        assert abs(after - 1.75) < abs(before - 1.75)

    def test_spring_is_noop_once_settled(self):
        physics = _fresh()
        physics.settled = True
        head_pos_before = (physics.nodes['head'].x, physics.nodes['head'].y, physics.nodes['head'].z)
        physics._apply_posture_springs()
        head_pos_after = (physics.nodes['head'].x, physics.nodes['head'].y, physics.nodes['head'].z)
        assert head_pos_after == head_pos_before

    def test_spring_is_noop_before_launch(self):
        physics = Physics(world_id='mega_staircase')
        head_pos_before = (physics.nodes['head'].x, physics.nodes['head'].y, physics.nodes['head'].z)
        physics._apply_posture_springs()
        head_pos_after = (physics.nodes['head'].x, physics.nodes['head'].y, physics.nodes['head'].z)
        assert head_pos_after == head_pos_before

    def test_springs_converge_without_oscillation(self):
        physics = _fresh()
        before = _joint_angle(physics, 'thigh_l', 'pelvis', 'shin_l')
        for _ in range(40):
            physics._apply_posture_springs()
        final = _joint_angle(physics, 'thigh_l', 'pelvis', 'shin_l')
        assert abs(final - 2.05) <= abs(before - 2.05)
        # Never overshoots past the target by a large margin.
        assert final < 2.8


class TestLimbSeparation:
    def _overlap(self, physics, name_a, name_b, where=(0.0, 2.0, 0.0)):
        physics.nodes[name_a].x = where[0]
        physics.nodes[name_a].y = where[1]
        physics.nodes[name_a].z = where[2]
        physics.nodes[name_b].x = where[0]
        physics.nodes[name_b].y = where[1]
        physics.nodes[name_b].z = where[2]

    @staticmethod
    def _dist(a, b):
        return math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)

    def test_overlapping_limbs_are_pushed_apart(self):
        physics = _fresh()
        # Only the two overlapping limbs move; everything else stays at spawn.
        self._overlap(physics, 'upper_arm_l', 'thigh_l')
        dist_before = self._dist(physics.nodes['upper_arm_l'], physics.nodes['thigh_l'])
        # Applied every physics frame it converges; simulate a few passes.
        for _ in range(10):
            physics._apply_limb_separation()
        expected_min = (physics.nodes['upper_arm_l'].r + physics.nodes['thigh_l'].r) * 0.55
        dist = self._dist(physics.nodes['upper_arm_l'], physics.nodes['thigh_l'])
        assert dist >= expected_min - 0.02
        # And the distance must actually increase from the zero-overlap start.
        assert dist > dist_before

    def test_bonded_pair_is_not_pushed(self):
        physics = _fresh()
        # upper_arm_l and shoulder_l are bonded (bones edge) — never separated.
        self._overlap(physics, 'upper_arm_l', 'shoulder_l')
        original_dist = self._dist(physics.nodes['upper_arm_l'], physics.nodes['shoulder_l'])
        physics._apply_limb_separation()
        after_dist = self._dist(physics.nodes['upper_arm_l'], physics.nodes['shoulder_l'])
        assert after_dist == pytest.approx(original_dist, abs=1e-3)

    def test_torso_pairs_are_not_separated(self):
        physics = _fresh()
        # Two torso nodes piled exactly on each other, far from any limb.
        # They are both torso, so the separation pass must not separate them.
        self._overlap(physics, 'neck', 'upper_chest', where=(0.0, 3.0, 0.0))
        original = self._dist(physics.nodes['neck'], physics.nodes['upper_chest'])
        physics._apply_limb_separation()
        assert self._dist(physics.nodes['neck'], physics.nodes['upper_chest']) == pytest.approx(original, abs=1e-3)

    def test_separation_only_while_launched(self):
        physics = Physics(world_id='mega_staircase')  # not launched
        self._overlap(physics, 'upper_arm_l', 'thigh_l')
        physics._apply_limb_separation()
        dist = self._dist(physics.nodes['upper_arm_l'], physics.nodes['thigh_l'])
        # No separation applied pre-launch — nodes remain on top of each other.
        assert dist < 0.02
