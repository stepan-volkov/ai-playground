"""Obstacle physics tests for the V2 ragdoll (OBB ramps, spinners, props, walls).

All tests step the physics engine directly in memory — no wall-clock delays.
Every outcome asserted here is deterministic (fixed spawn, fixed preset, 120 Hz
sub-stepping), so runs are reliable and fast.
"""

import pytest

from simulations.ragdoll.backend.models import (
    DEFAULT_PRESET,
    PHYSICS_DT,
)
from simulations.ragdoll.backend.physics import RagdollPhysics


def fresh_physics(arena_name='staircase-ramp'):
    return RagdollPhysics(arena_name)


def run_until_settled(physics, max_seconds=16.0, dt=PHYSICS_DT):
    steps = int(max_seconds / dt)
    for _ in range(steps):
        physics.step(dt)
        if physics.settled:
            return True
    return physics.settled


def launch_and_settle(arena_name, preset, max_seconds=16.0):
    physics = fresh_physics(arena_name)
    physics.launch(preset)
    run_until_settled(physics, max_seconds=max_seconds)
    return physics


class TestStaircaseRamp:
    def test_ragdoll_reaches_staircase_region(self):
        preset = dict(DEFAULT_PRESET, power_mps=12.0, spin=0.0)
        physics = fresh_physics('staircase-ramp')
        physics.launch(preset)
        max_x = 0.0
        for _ in range(int(16.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            max_x = max(max_x, max(n.x for n in physics.nodes.values()))
            if physics.settled:
                break
        assert max_x > 6.0

    def test_no_tunneling_through_ground_or_obb(self):
        preset = dict(DEFAULT_PRESET, power_mps=12.0, spin=0.0)
        physics = fresh_physics('staircase-ramp')
        physics.launch(preset)
        min_clearance = 99.0
        for _ in range(int(16.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            for node in physics.nodes.values():
                min_clearance = min(min_clearance, node.y - node.r)
            if physics.settled:
                break
        assert min_clearance >= -0.05

    def test_trajectory_rises_then_falls_within_extent(self):
        preset = dict(DEFAULT_PRESET, power_mps=12.0, spin=0.0)
        physics = fresh_physics('staircase-ramp')
        physics.launch(preset)
        for _ in range(int(16.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            if physics.settled:
                break
        assert physics.max_height > 5.0
        assert max(n.x for n in physics.nodes.values()) <= 27.0

    def test_lands_after_launch(self):
        physics = launch_and_settle(
            'staircase-ramp',
            dict(DEFAULT_PRESET, power_mps=12.0, spin=0.0),
        )
        assert physics.settled
        cm_y = physics.center_of_mass()[1]
        assert cm_y < 2.0


class TestPendulumCourse:
    def test_spinner_hits_recorded(self):
        physics = launch_and_settle(
            'pendulum-course',
            dict(DEFAULT_PRESET, power_mps=14.0, spin=0.0),
        )
        assert physics.stats['spinner_hits'] >= 1

    def test_spinner_tip_rotates(self):
        physics = fresh_physics('pendulum-course')
        physics.launch(dict(DEFAULT_PRESET, power_mps=14.0, spin=0.0))
        spinner = physics.spinners[0]
        tip_before = spinner.tip()
        for _ in range(60):
            physics.step(PHYSICS_DT)
        tip_after = spinner.tip()
        dist = abs(tip_after[0] - tip_before[0]) + abs(tip_after[1] - tip_before[1])
        assert dist > 0.5

    def test_props_knocked_and_obstacles_smashed(self):
        physics = launch_and_settle(
            'pendulum-course',
            dict(DEFAULT_PRESET, angle_deg=25.0, power_mps=14.0, spin=0.0),
        )
        assert physics.stats['props_knocked'] >= 1
        assert physics.stats['obstacles_smashed'] >= 1
        assert sum(1 for p in physics.props if p.knocked) >= 1


class TestWallGauntlet:
    def test_hard_impact_fractures_panels(self):
        preset = dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0)
        physics = launch_and_settle('wall-gauntlet', preset)
        assert physics.stats['panels_fractured'] >= 1
        assert physics.stats['obstacles_smashed'] >= 1
        broken = sum(1 for w in physics.walls for p in w['panels'] if p['broken'])
        assert broken >= 1
        assert physics.stats['panels_fractured'] == broken

    def test_debris_spawns_and_fades(self):
        preset = dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0)
        physics = fresh_physics('wall-gauntlet')
        physics.launch(preset)
        saw_debris = False
        for _ in range(int(16.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            if physics.debris:
                saw_debris = True
            if physics.settled:
                break
        assert saw_debris
        assert len(physics.debris) > 0
        for _ in range(int(9.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
        assert len(physics.debris) == 0

    def test_gentle_impact_leaves_walls_intact(self):
        preset = dict(DEFAULT_PRESET, power_mps=5.0, spin=0.0)
        physics = launch_and_settle('wall-gauntlet', preset)
        assert physics.stats['panels_fractured'] == 0
        assert len(physics.debris) == 0
        for wall in physics.walls:
            assert wall['panels_remaining'] == 6

    def test_fracture_decelerates_ragdoll(self):
        preset = dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0)
        physics = fresh_physics('wall-gauntlet')
        physics.launch(preset)
        prev_fractured = 0
        decelerated = False
        for _ in range(int(16.0 / PHYSICS_DT)):
            before = physics.cm_speed()
            physics.step(PHYSICS_DT)
            if physics.stats['panels_fractured'] > prev_fractured:
                after = physics.cm_speed()
                assert after < before
                decelerated = True
                break
            prev_fractured = physics.stats['panels_fractured']
        assert decelerated


class TestPropKinetics:
    def test_props_start_on_ground(self):
        physics = fresh_physics('pendulum-course')
        assert len(physics.props) == 3
        for prop in physics.props:
            half = 0.5 * prop.h if prop.type == 'crate' else prop.radius
            assert prop.y - half >= -0.05

    def test_knocked_props_move(self):
        preset = dict(DEFAULT_PRESET, angle_deg=25.0, power_mps=14.0, spin=0.0)
        physics = fresh_physics('pendulum-course')
        initial_x = [p.x for p in physics.props]
        physics.launch(preset)
        for _ in range(int(16.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            if physics.settled:
                break
        moved = sum(1 for p, x0 in zip(physics.props, initial_x)
                    if abs(p.x - x0) > 0.02)
        assert moved >= 1
