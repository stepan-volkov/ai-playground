"""Damage tracking tests for the V2 ragdoll.

Covers the severity classification thresholds, per-limb impulse accumulation,
fracture/injury state progression, and the post-launch damage report — all
via in-memory physics stepping (no wall-clock sleeps).
"""

from simulations.ragdoll.backend.models import (
    DAMAGE_ZONES,
    DEFAULT_PRESET,
    PHYSICS_DT,
    STRESS_BRUISED,
    STRESS_FRACTURED,
    STRESS_STRAINED,
)
import pytest

from simulations.ragdoll.backend.physics import (
    RagdollPhysics,
    classify_stress,
    condition_level,
)


def fresh_physics(arena_name='wall-gauntlet'):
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


class TestClassification:
    def test_classify_stress_boundaries(self):
        assert classify_stress(0.0) == 'Uninjured'
        assert classify_stress(STRESS_BRUISED - 0.01) == 'Uninjured'
        assert classify_stress(STRESS_BRUISED) == 'Bruised'
        assert classify_stress(STRESS_STRAINED - 0.01) == 'Bruised'
        assert classify_stress(STRESS_STRAINED) == 'Sprained / Strained'
        assert classify_stress(STRESS_FRACTURED - 0.01) == 'Sprained / Strained'
        assert classify_stress(STRESS_FRACTURED) == 'Fractured'

    def test_condition_level_mapping(self):
        assert condition_level('Uninjured') == 0
        assert condition_level('Bruised') == 1
        assert condition_level('Sprained / Strained') == 2
        assert condition_level('Fractured') == 3

    def test_zone_membership_is_disjoint(self):
        zone_nodes = [nodes for nodes in DAMAGE_ZONES.values()]
        all_nodes = [n for nodes in zone_nodes for n in nodes]
        assert len(all_nodes) == len(set(all_nodes))


class TestDamagePipeline:
    def test_launch_zeroes_damage_and_stats(self):
        physics = fresh_physics('staircase-ramp')
        physics.launch(dict(DEFAULT_PRESET, power_mps=9.5))
        run_until_settled(physics)
        assert max(d['impulse'] for d in physics.damage.values()) > 0.0

        physics2 = fresh_physics('staircase-ramp')
        physics2.launch(dict(DEFAULT_PRESET, power_mps=9.5))
        assert all(d['impulse'] == 0.0 for d in physics2.damage.values())
        assert all(v == 0 for v in physics2.stats.values())

    def test_hard_impact_increments_per_limb_impulse(self):
        physics = launch_and_settle(
            'wall-gauntlet',
            dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0),
        )
        assert any(d['impulse'] > 0.0 for d in physics.damage.values())
        zone_impulse = {}
        for zone, node_names in DAMAGE_ZONES.items():
            zone_impulse[zone] = sum(physics.damage[n]['impulse'] for n in node_names)
        assert all(v > 0.0 for v in zone_impulse.values())

    def test_injury_progression_uninjured_to_fractured(self):
        physics = launch_and_settle(
            'wall-gauntlet',
            dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0),
        )
        report = physics.damage_report()
        conditions = report['conditions']
        # At least one zone must reach a visibly injured state (Bruised or worse).
        assert any(
            conditions[zone] in ('Bruised', 'Sprained / Strained', 'Fractured')
            for zone in conditions
        )
        # Every node with a nonzero impulse exceeds the Bruised threshold path
        # or the zone aggregate. Verify the mapping is consistent: a Fractured
        # condition maps to level 3.
        for zone, condition in conditions.items():
            assert condition_level(condition) == next(
                e['level'] for e in report['per_limb'] if e['zone'] == zone
            )

    def test_settled_populates_complete_report(self):
        physics = launch_and_settle(
            'wall-gauntlet',
            dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0),
        )
        assert physics.settled
        report = physics.damage_report()
        assert report['settled'] is True
        assert report['launched'] is True
        assert report['total_score'] > 0.0
        assert report['peak_g'] > 1.0
        assert report['distance'] > 0.0
        assert report['obstacles_smashed'] >= 1
        assert len(report['per_limb']) == len(DAMAGE_ZONES)
        assert len(report['conditions']) == len(DAMAGE_ZONES)
        for zone, nodes in DAMAGE_ZONES.items():
            assert zone in report['conditions']
            entry = next(e for e in report['per_limb'] if e['zone'] == zone)
            assert entry['nodes'] == len(nodes)
            assert entry['level'] == condition_level(entry['condition'])
            assert entry['injured'] == (entry['level'] > 0)
            assert entry['peak_g'] >= 0.0
            assert entry['impulse'] >= 0.0
            assert entry['score'] >= 0.0

    def test_report_matches_zones_damage(self):
        physics = launch_and_settle(
            'wall-gauntlet',
            dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0),
        )
        report = physics.damage_report()
        zones = physics.zones_damage()
        for entry in report['per_limb']:
            matching = next(z for z in zones if z['zone'] == entry['zone'])
            assert entry['score'] == pytest.approx(matching['score'])
            assert entry['condition'] == matching['condition']
            assert entry['level'] == matching['level']


class TestDamageResets:
    def test_set_arena_resets_damage_and_stats(self):
        physics = fresh_physics('wall-gauntlet')
        physics.launch(dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0))
        run_until_settled(physics)
        assert any(d['impulse'] > 0.0 for d in physics.damage.values())

        physics.set_arena('staircase-ramp')
        assert all(d['impulse'] == 0.0 for d in physics.damage.values())
        assert all(d['peak_g'] == 0.0 for d in physics.damage.values())
        assert all(d['hits'] == 0 for d in physics.damage.values())
        assert all(v == 0 for v in physics.stats.values())
        assert physics.damage_report()['settled'] is False
        assert physics.damage_report()['launched'] is False
        assert physics.damage_report()['total_score'] == 0.0

    def test_reset_restores_initial_state(self):
        physics = launch_and_settle(
            'wall-gauntlet',
            dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0),
        )
        assert physics.damage_report()['total_score'] > 0.0
        physics.reset()
        assert all(d['impulse'] == 0.0 for d in physics.damage.values())
        assert all(v == 0 for v in physics.stats.values())
        assert physics.damage_report()['settled'] is False
        assert physics.damage_report()['launched'] is False

    def test_relaunch_zeroes_counters_mid_flight(self):
        physics = fresh_physics('wall-gauntlet')
        physics.launch(dict(DEFAULT_PRESET, power_mps=9.5, spin=0.0))
        for _ in range(int(4.0 / PHYSICS_DT)):
            physics.step(PHYSICS_DT)
            if any(d['impulse'] > 0.0 for d in physics.damage.values()):
                break
        assert any(d['impulse'] > 0.0 for d in physics.damage.values())

        physics.launch(dict(DEFAULT_PRESET, power_mps=14.0, spin=0.0))
        assert all(d['impulse'] == 0.0 for d in physics.damage.values())
        assert all(v == 0 for v in physics.stats.values())
        assert physics.launched


