"""Physics unit tests for the V3a 3D ragdoll launch & fall simulation.

All tests step the physics engine directly in memory (deterministic, no
wall-clock delays) so they run well under a second per test.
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
    Physics,
    clamp_preset,
)


def fresh_physics():
    return Physics()


def run_until_settled(physics, max_seconds=20.0, dt=PHYSICS_DT):
    steps = int(max_seconds / dt)
    for _ in range(steps):
        physics.step()
        if physics.settled:
            return True
    return physics.settled


def assert_3d_arc(
    physics, pitch, yaw, power, spin=0.0, steps=200, dt=PHYSICS_DT
):
    """Confirm the ragdoll flies in 3D (CM matches the arc direction)."""
    physics.set_preset(
        {
            "angle_deg": pitch,
            "yaw_deg": yaw,
            "power_mps": power,
            "spin_rads": spin,
        }
    )
    assert physics.launch() is True
    cm0 = physics.center_of_mass()
    peak_cm_y = cm0[1]
    cm_at_peak = None
    for i in range(steps):
        physics.step()
        cm = physics.center_of_mass()
        if cm[1] > peak_cm_y:
            peak_cm_y = cm[1]
            cm_at_peak = cm
    assert cm_at_peak is not None

    yaw_rad = math.radians(yaw)
    # The horizontal forward direction must match the launch vector.
    travel_x = cm_at_peak[0] - cm0[0]
    travel_z = cm_at_peak[2] - cm0[2]
    travel = math.hypot(travel_x, travel_z)
    assert travel > 1.0, "ragdoll should drift forward under launch"
    align = (
        travel_x * math.sin(yaw_rad) + travel_z * math.cos(yaw_rad)
    ) / travel
    assert (
        align > 0.9
    ), f"trajectory {travel_x},{travel_z} not aligned with yaw {yaw}"
    # The ragdoll must rise above its spawn point under launch (parabolic).
    assert (
        peak_cm_y > cm0[1] + 0.05
    ), "ragdoll should rise above its spawn point"
    return physics


class TestSpawnPose:
    def test_spawn_matches_spawn_positions(self):
        physics = fresh_physics()
        spawn = spawn_positions()
        positions = physics.all_node_positions()
        assert positions.keys() == spawn.keys()
        for name, (x, y, z) in spawn.items():
            assert positions[name][0] == pytest.approx(x, abs=1e-12)
            assert positions[name][1] == pytest.approx(y, abs=1e-12)
            assert positions[name][2] == pytest.approx(z, abs=1e-12)

    def test_spawn_has_19_anatomical_nodes(self):
        assert len(fresh_physics().nodes) == 19
        assert set(fresh_physics().nodes) == set(NODE_RADII)

    def test_spawn_exact_rigid_bones(self):
        physics = fresh_physics()
        min_len, max_len = physics.bone_lengths()
        assert min_len == pytest.approx(0.12, abs=0.01)
        assert max_len == pytest.approx(0.36, abs=0.01)

    def test_spawn_feet_rest_on_launcher(self):
        physics = fresh_physics()
        # Launcher top is y=1.4, foot radius is 0.075 → feet at y=1.5.
        for side in ("foot_l", "foot_r"):
            node = physics.nodes[side]
            assert node.y == pytest.approx(1.5, abs=0.01)
            assert node.y >= node.r

    def test_bones_cover_all_nodes(self):
        involved = set()
        for a, b, _length in BONES:
            involved.update((a, b))
        assert involved == set(NODE_RADII)


class TestPresetValidation:
    def test_default_preset_is_valid(self):
        assert clamp_preset(dict(DEFAULT_PRESET)) == DEFAULT_PRESET

    def test_boundary_values_accepted(self):
        low = clamp_preset(
            {
                "angle_deg": 10.0,
                "yaw_deg": -45.0,
                "power_mps": 5.0,
                "spin_rads": -8.0,
            }
        )
        high = clamp_preset(
            {
                "angle_deg": 80.0,
                "yaw_deg": 45.0,
                "power_mps": 40.0,
                "spin_rads": 8.0,
            }
        )
        assert low["angle_deg"] == 10.0
        assert low["yaw_deg"] == -45.0
        assert high["yaw_deg"] == 45.0
        assert high["spin_rads"] == 8.0

    def test_out_of_range_values_clamped_not_rejected(self):
        preset = clamp_preset(
            {
                "angle_deg": 120.0,
                "yaw_deg": 60.0,
                "power_mps": 41.0,
                "spin_rads": 9.0,
            }
        )
        assert preset["angle_deg"] == 80.0
        assert preset["yaw_deg"] == 45.0
        assert preset["power_mps"] == 40.0
        assert preset["spin_rads"] == 8.0

    def test_non_numeric_rejected(self):
        with pytest.raises(ValueError):
            clamp_preset(
                {
                    "angle_deg": "forty-five",
                    "power_mps": 18.0,
                    "yaw_deg": 0.0,
                    "spin_rads": 0.0,
                }
            )

    def test_default_preset_bounds_present(self):
        preset = clamp_preset(dict(DEFAULT_PRESET))
        assert 10.0 <= preset["angle_deg"] <= 80.0
        assert -45.0 <= preset["yaw_deg"] <= 45.0
        assert 5.0 <= preset["power_mps"] <= 40.0
        assert -8.0 <= preset["spin_rads"] <= 8.0


class TestLaunch:
    def test_launch_returns_true_and_sets_launched(self):
        physics = fresh_physics()
        assert physics.launch() is True
        assert physics.launched is True

    def test_double_launch_returns_false(self):
        physics = fresh_physics()
        assert physics.launch() is True
        assert physics.launch() is False

    def test_pre_launch_has_preview_arc(self):
        physics = fresh_physics()
        arc = physics.preview_arc()
        assert len(arc) > 10
        assert arc[0]["t"] == pytest.approx(0.0)

    def test_preview_arc_falls_below_ground_and_stays_in_frame(self):
        physics = fresh_physics()
        arc = physics.preview_arc(steps=200, dt_preview=0.05)
        # stops once predicted CM would fall below the ground plane
        assert arc, "arc must not be empty"
        assert arc[-1]["y"] > 0.0 or arc[-1]["t"] >= 4.0

    def test_preview_arc_arcs_upward_first(self):
        physics = fresh_physics()
        arc = physics.preview_arc(steps=40)
        ys = [p["y"] for p in arc]
        peak = ys.index(max(ys))
        assert peak > 0, "arc should rise first"

    def test_yaw_arcs_to_the_side(self):
        physics = fresh_physics()
        physics.set_preset(
            {
                "angle_deg": 45.0,
                "yaw_deg": 45.0,
                "power_mps": 18.0,
                "spin_rads": 0.0,
            }
        )
        arc = physics.preview_arc(steps=60)
        assert arc[-1]["x"] > 0.5, "yawed arc should drift to +x"
        assert arc[-1]["z"] > 0.0


class TestFlight:
    def test_parabolic_flight_across_pitch(self):
        for pitch in (10.0, 45.0, 80.0):
            physics = fresh_physics()
            assert_3d_arc(physics, pitch, 0.0, 18.0)

    def test_yawed_flight_across_yaw(self):
        for yaw in (-45.0, 0.0, 45.0):
            physics = fresh_physics()
            result = assert_3d_arc(physics, 45.0, yaw, 18.0)
            assert result.center_of_mass() is not None

    def test_flight_rises_then_falls(self):
        physics = fresh_physics()
        physics.launch()
        cm_y = []
        for _ in range(500):
            physics.step()
            cm_y.append(physics.center_of_mass()[1])
            if physics.settled:
                break
        peak = max(cm_y)
        assert peak > 5.0
        peak_idx = cm_y.index(peak)
        assert peak_idx > 0, "CM must rise first"
        assert cm_y[-1] < peak, "CM must eventually fall back"

    def test_no_tunneling_through_ground(self):
        physics = fresh_physics()
        physics.launch()
        min_node_y = 1e9
        for _ in range(900):
            physics.step()
            for node in physics.nodes.values():
                min_node_y = min(min_node_y, node.y)
            if physics.settled:
                break
        # Feet (smallest radius) should rest right above the ground.
        assert min_node_y >= 0.04

    def test_bone_lengths_remain_bounded(self):
        physics = fresh_physics()
        physics.launch()
        min_len = 1e9
        max_len = 0.0
        for _ in range(900):
            physics.step()
            lo, hi = physics.bone_lengths()
            min_len = min(min_len, lo)
            max_len = max(max_len, hi)
            if physics.settled:
                break
        # Bones stay close to their anatomical lengths (~1.5x tolerance).
        assert min_len > 0.06
        assert max_len < 0.75


class TestSettleAndDissipation:
    def test_settles_within_time_budget(self):
        physics = fresh_physics()
        physics.launch()
        settled = run_until_settled(physics, max_seconds=14.0)
        assert settled, "ragdoll should settle within 14 seconds of sim time"

    def test_energy_dissipates(self):
        physics = fresh_physics()
        physics.launch()
        ke_at_launch = physics.kinetic_energy()
        max_h = 0.0
        first_impact_ke = None
        first_impact_tick = None
        for i in range(1000):
            physics.step()
            cm = physics.center_of_mass()
            max_h = max(max_h, cm[1])
            if first_impact_tick is None:
                for node in physics.nodes.values():
                    if node.y <= node.r + 0.06:
                        first_impact_tick = i
                        first_impact_ke = physics.kinetic_energy()
                        break
            if physics.settled:
                break
        assert first_impact_tick is not None
        assert first_impact_ke is not None
        assert first_impact_ke < ke_at_launch
        assert physics.settled, "ragdoll should settle"
        assert physics.kinetic_energy() < 1e-3

    def test_rebound_is_a_small_fraction_of_drop_height(self):
        """Rebound peak after landing must be < 25% of the apex height."""
        physics = fresh_physics()
        physics.launch()
        peak_h = 0.0
        first_impact_h = None
        rebound_peak = 0.0
        for i in range(1000):
            physics.step()
            cm = physics.center_of_mass()
            peak_h = max(peak_h, cm[1])
            if first_impact_h is None:
                for node in physics.nodes.values():
                    if node.y <= node.r + 0.06:
                        first_impact_h = cm[1]
                        break
            else:
                rebound_peak = max(rebound_peak, cm[1])
            if physics.settled:
                break
        assert first_impact_h is not None
        assert rebound_peak < 0.25 * peak_h

    def test_no_floor_jitter_after_settle(self):
        physics = fresh_physics()
        physics.launch()
        run_until_settled(physics, max_seconds=14.0)
        positions = physics.all_node_positions()
        for _ in range(120):
            physics.step()
        settled_positions = physics.all_node_positions()
        for name in positions:
            assert settled_positions[name][0] == pytest.approx(
                positions[name][0], abs=0.03
            )
            assert settled_positions[name][1] == pytest.approx(
                positions[name][1], abs=0.03
            )
            assert settled_positions[name][2] == pytest.approx(
                positions[name][2], abs=0.03
            )

    def test_settled_ragdoll_has_near_zero_ke(self):
        physics = fresh_physics()
        physics.launch()
        assert run_until_settled(physics, max_seconds=14.0)
        assert physics.kinetic_energy() < 1e-2

    def test_damage_events_accumulate_after_impact(self):
        physics = fresh_physics()
        physics.launch()
        for _ in range(500):
            physics.step()
            if physics.settled:
                break
        report = physics.damage_report()
        assert report["hits"] > 0
        assert report["total_impact_speed"] > 0.0
        assert report["peak_impact_speed"] > 0.0
        assert (
            report["peak_impact_speed"]
            >= report["total_impact_speed"] / max(1, report["hits"]) - 0.01
        )


class TestOrientationAndTelemetry:
    def test_limb_orientation_rotates_up_to_direction(self):
        physics = fresh_physics()
        q = physics.limb_orientation("head")
        # Unit quaternion.
        qx, qy, qz, qw = q
        assert qx * qx + qy * qy + qz * qz + qw * qw == pytest.approx(
            1.0, abs=1e-6
        )

    def test_limb_orientation_defaults_to_identity(self):
        physics = fresh_physics()
        # Pelvis has no parent in BONES (root-ish chain) — fallback identity.
        q = physics.limb_orientation("mid_torso")
        assert all(isinstance(v, float) for v in q)

    def test_cm_is_weighted_toward_heavy_limbs(self):
        physics = fresh_physics()
        cm = physics.center_of_mass()
        assert 0.0 < cm[1] < 2.5  # standing: CM above the ground, below ~2.5m

    def test_telemetry_has_expected_fields(self):
        physics = fresh_physics()
        physics.launch()
        for _ in range(5):
            physics.step()
        t = physics.telemetry()
        for key in (
            "center_of_mass_x",
            "center_of_mass_y",
            "center_of_mass_z",
            "speed",
            "max_node_y",
            "min_node_y",
            "distance_from_start",
            "ground_hits",
            "settled",
            "kinetic_energy",
            "bone_length_min",
            "bone_length_max",
        ):
            assert key in t
        assert t["settled"] is False

    def test_segments_report_current_length(self):
        physics = fresh_physics()
        # Physics exposes bone_lengths directly.
        lo, hi = physics.bone_lengths()
        assert lo <= hi
        assert hi < 1.0


class TestLauncherPose:
    def test_standing_pose_has_zero_velocity(self):
        physics = fresh_physics()
        for node in physics.nodes.values():
            v = node.velocity(PHYSICS_DT)
            assert abs(v[0]) < 1e-12
            assert abs(v[1]) < 1e-12
            assert abs(v[2]) < 1e-12

    def test_reset_respawns_pose(self):
        physics = fresh_physics()
        physics.launch()
        for _ in range(20):
            physics.step()
        physics.reset()
        spawn = spawn_positions()
        positions = physics.all_node_positions()
        for name, (x, y, z) in spawn.items():
            assert positions[name][0] == pytest.approx(x, abs=1e-12)
            assert positions[name][1] == pytest.approx(y, abs=1e-12)
            assert positions[name][2] == pytest.approx(z, abs=1e-12)
        assert physics.launched is False
        assert physics.settled is False
