"""Physics unit tests for the V2 ragdoll launch & fall simulation.

All tests step the physics engine directly in memory (deterministic, no wall-clock
delays) so they run in well under a second per test.
"""

import math

import pytest

from simulations.ragdoll.backend.models import (
    BONES,
    DEFAULT_PRESET,
    NODE_RADII,
    PHYSICS_DT,
    spawn_positions,
)
from simulations.ragdoll.backend.physics import (
    RagdollPhysics,
    clamp_preset,
)
from simulations.ragdoll.backend.simulation import RagdollSim


def fresh_physics(arena_name='staircase-ramp'):
    return RagdollPhysics(arena_name)


def run_until_settled(physics, max_seconds=16.0, dt=PHYSICS_DT):
    steps = int(max_seconds / dt)
    for _ in range(steps):
        physics.step(dt)
        if physics.settled:
            return True
    return physics.settled


class TestSpawnPose:
    def test_spawn_matches_spawn_positions(self):
        physics = fresh_physics()
        spawn = spawn_positions()
        positions = physics.all_node_positions()
        assert positions.keys() == spawn.keys()
        for name, (x, y) in spawn.items():
            assert positions[name][0] == pytest.approx(x, abs=1e-12)
            assert positions[name][1] == pytest.approx(y, abs=1e-12)

    def test_spawn_has_19_anatomical_nodes(self):
        assert len(fresh_physics().nodes) == 19
        assert set(fresh_physics().nodes) == set(NODE_RADII)

    def test_spawn_exact_rigid_bones(self):
        physics = fresh_physics()
        lengths = physics.bone_lengths()
        for i, (_a, _b, expected) in enumerate(BONES):
            assert lengths[i] == pytest.approx(expected, abs=1e-9)

    def test_spawn_is_standing_above_ground(self):
        physics = fresh_physics()
        for name, node in physics.nodes.items():
            assert node.y >= node.r
            assert node.x > 0.0

    def test_bones_cover_all_nodes(self):
        involved = set()
        for a, b, _length in BONES:
            involved.update((a, b))
        assert involved == set(NODE_RADII)


class TestPresetValidation:
    def test_default_preset_is_valid(self):
        assert clamp_preset(dict(DEFAULT_PRESET)) == DEFAULT_PRESET

    def test_boundary_values_accepted(self):
        low = clamp_preset({
            'angle_deg': 10.0, 'power_mps': 5.0, 'spin_rads': -8.0,
        })
        high = clamp_preset({
            'angle_deg': 80.0, 'power_mps': 40.0, 'spin_rads': 8.0,
        })
        assert low['angle_deg'] == 10.0
        assert high['spin_rads'] == 8.0

    @pytest.mark.parametrize('key,value', [
        ('angle_deg', 9.9), ('angle_deg', 80.1),
        ('power_mps', 4.9), ('power_mps', 40.1),
        ('spin_rads', -8.1), ('spin_rads', 8.1),
    ])
    def test_out_of_range_rejected(self, key, value):
        preset = dict(DEFAULT_PRESET)
        preset[key] = value
        with pytest.raises(ValueError):
            clamp_preset(preset)

    def test_non_numeric_rejected(self):
        with pytest.raises(ValueError):
            clamp_preset({
                'angle_deg': 'forty-five',
                'power_mps': 18.0,
                'spin_rads': 0.0,
            })
        with pytest.raises(ValueError):
            clamp_preset({
                'angle_deg': float('nan'),
                'power_mps': 18.0,
                'spin_rads': 0.0,
            })


class TestLaunch:
    def test_launch_propelled_upward_and_forward(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        assert physics.launched is True
        cm_vx, cm_vy = physics.cm_velocity()
        angle_rad = math.radians(DEFAULT_PRESET['angle_deg'])
        expected_vx = math.cos(angle_rad) * DEFAULT_PRESET['power_mps']
        expected_vy = math.sin(angle_rad) * DEFAULT_PRESET['power_mps']
        assert cm_vx == pytest.approx(expected_vx, rel=0.05)
        assert cm_vy == pytest.approx(expected_vy, rel=0.05)

    def test_launch_sets_energy_close_to_kinetic_energy(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        total_mass = sum(node.mass for node in physics.nodes.values())
        expected_ke = 0.5 * total_mass * DEFAULT_PRESET['power_mps'] ** 2
        assert physics.kinetic_energy() == pytest.approx(expected_ke, rel=0.15)

    def test_launch_zeroes_damage_and_stats(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        run_until_settled(physics, max_seconds=8.0)
        physics.launch(dict(DEFAULT_PRESET))
        assert physics.stats['impacts'] == 0
        assert physics.stats['obstacles_smashed'] == 0
        for d in physics.damage.values():
            assert d['impulse'] == 0.0
            assert d['hits'] == 0

    def test_trajectory_rises_then_falls(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        start_y = physics.center_of_mass()[1]
        max_y = start_y
        rise_frames = 0
        while rise_frames < 200:
            physics.step(PHYSICS_DT)
            cm_y = physics.center_of_mass()[1]
            max_y = max(max_y, cm_y)
            if cm_y > max_y - 1e-9:
                rise_frames += 1
            if max_y > start_y + 5.0:
                break
        assert max_y > start_y + 5.0
        for _ in range(300):
            physics.step(PHYSICS_DT)
            if physics.center_of_mass()[1] < max_y - 3.0:
                break
        assert physics.center_of_mass()[1] < max_y - 3.0

    def test_preview_arc_is_a_parabola(self):
        physics = fresh_physics()
        points = physics.compute_preview_arc(dict(DEFAULT_PRESET), steps=400)
        assert len(points) > 0
        start_x, start_y = physics.spawn_preview_start()
        xs = [p['x'] for p in points]
        ys = [p['y'] for p in points]
        assert xs == sorted(xs)  # monotonically forward
        assert abs(xs[0] - start_x) < 0.5  # first point is within one physics step
        assert max(ys) > start_y  # arc rises above the spawn height
        # arc ends below its start (falls to the ground)
        assert ys[-1] <= ys[0]

    def test_preview_arc_ends_at_or_below_ground(self):
        physics = fresh_physics()
        points = physics.compute_preview_arc(dict(DEFAULT_PRESET), steps=400)
        assert points[-1]['y'] <= 0.0


class TestConstraintsAndCollisions:
    def test_bone_lengths_maintained_through_flight_and_impact(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        iterations = int(2.5 / PHYSICS_DT)
        for _ in range(iterations):
            physics.step(PHYSICS_DT)
            if physics.settled:
                break
        lengths = physics.bone_lengths()
        for i, (_a, _b, expected) in enumerate(BONES):
            assert lengths[i] == pytest.approx(expected, rel=0.02)

    def test_no_node_below_ground_at_any_step(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        for _ in range(int(10.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            for name, node in physics.nodes.items():
                assert node.y >= node.r - 1e-6, (
                    f'{name} sank below ground: y={node.y}'
                )
            if physics.settled:
                break

    def test_kinetic_energy_dissipates_until_settled(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        initial_ke = physics.kinetic_energy()
        run_until_settled(physics, max_seconds=16.0)
        assert physics.settled
        assert physics.kinetic_energy() < 1.0
        assert physics.kinetic_energy() < initial_ke * 0.05

    def test_peak_impact_telemetry_is_sane(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        run_until_settled(physics, max_seconds=16.0)
        assert physics.peak_impact_velocity > 1.0
        assert physics.peak_impact_g > 1.0

    def test_distance_traveled_accumulates(self):
        physics = fresh_physics()
        physics.launch(dict(DEFAULT_PRESET))
        run_until_settled(physics, max_seconds=16.0)
        assert physics.distance_traveled > 5.0


class TestReset:
    def test_reset_restores_initial_state(self):
        sim = RagdollSim()
        sim.launch()
        sim.advance(0.4)
        assert sim.has_launched() is True
        sim.reset()
        assert sim.has_launched() is False
        assert sim.settled() is False
        assert sim.preview
        spawn = spawn_positions()
        positions = sim.physics.all_node_positions()
        for name, (x, y) in spawn.items():
            assert positions[name][0] == pytest.approx(x, abs=1e-12)
            assert positions[name][1] == pytest.approx(y, abs=1e-12)

    def test_launch_after_reset_works(self):
        sim = RagdollSim()
        sim.launch()
        sim.advance(0.2)
        sim.reset()
        sim.launch()
        positions_before = dict(sim.physics.all_node_positions())
        sim.advance(0.1)
        positions_after = sim.physics.all_node_positions()
        assert positions_before != positions_after


class TestPausedSemantics:
    def test_advance_is_noop_when_paused(self):
        import simulations.ragdoll.backend.simulation as sim_module
        sim = RagdollSim()
        sim.launch()
        sim.advance(0.1)
        positions = dict(sim.physics.all_node_positions())
        old_paused = sim_module.ragdoll_state['paused']
        sim_module.ragdoll_state['paused'] = True
        try:
            sim.advance(0.2)
            assert sim.physics.all_node_positions() == positions
        finally:
            sim_module.ragdoll_state['paused'] = old_paused

    def test_advance_increments_positions_when_unpaused(self):
        sim = RagdollSim()
        sim.launch()
        positions_before = dict(sim.physics.all_node_positions())
        sim.advance(0.1)
        positions_after = sim.physics.all_node_positions()
        assert positions_before != positions_after


class TestSimTelemetry:
    def test_telemetry_reflects_physical_state(self):
        sim = RagdollSim()
        sim.launch()
        assert sim.telemetry()['height'] >= 0.0

    def test_serialize_state_shape(self):
        sim = RagdollSim()
        state = sim.serialize_state()
        assert set(state) >= {
            'sim_time', 'paused', 'speed', 'launched', 'settled',
            'helmet', 'arena', 'preset', 'preview', 'ground_y',
            'launcher', 'nodes', 'bonds', 'segments', 'obstacles',
            'damage', 'damage_report', 'stats', 'telemetry',
        }
        assert len(state['nodes']) == 19
        assert len(state['bonds']) == len(BONES)
        assert len(state['segments']) == len(BONES)
        node_names = {n['name'] for n in state['nodes']}
        assert node_names == set(NODE_RADII)
        assert state['preset'] == sim.preset
        assert state['ground_y'] == 0.0
        assert state['launcher']['x'] > 0.0
        assert state['arena']['name'] == 'staircase-ramp'
        assert state['arena']['counts']['obbs'] == 5
        assert state['helmet'] is True
        assert len(state['damage']) == 19
        assert set(state['damage_report']) >= {
            'total_score', 'peak_g', 'distance', 'obstacles_smashed',
            'settled', 'launched', 'per_limb',
        }
        assert state['damage_report']['launched'] is False
