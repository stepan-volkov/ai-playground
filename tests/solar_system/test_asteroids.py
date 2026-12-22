"""Unit tests for the deterministic main-asteroid-belt model."""

import math
import os

import pytest

from simulations.solar_system.backend.asteroids import AsteroidBelt
from simulations.solar_system.backend.models import ASTEROID_BELT, get_asteroid_belt_config


@pytest.fixture
def belt():
    return AsteroidBelt(dict(ASTEROID_BELT))


class TestBeltGeometry:
    def test_semi_major_axes_within_mars_jupiter_belt(self, belt):
        for a in belt.semi_major_axis:
            assert ASTEROID_BELT['semi_major_min'] <= a <= ASTEROID_BELT['semi_major_max']

    def test_eccentricities_valid(self, belt):
        for e in belt.eccentricity:
            assert 0.0 <= e <= ASTEROID_BELT['eccentricity_max']

    def test_inclinations_valid(self, belt):
        max_inc = math.radians(ASTEROID_BELT['inclination_max_deg'])
        for inc in belt.inclination:
            assert 0.0 <= inc <= max_inc

    def test_sizes_within_bounds(self, belt):
        for size in belt.size:
            assert ASTEROID_BELT['min_size'] <= size <= ASTEROID_BELT['max_size']

    def test_angular_velocity_scales_with_semimajor_axis(self, belt):
        # Kepler's third law toy: shorter orbits move faster.
        pairs = list(zip(belt.semi_major_axis, belt.angular_velocity))
        pairs.sort(key=lambda p: p[0])
        smallest_axis, smallest_vel = pairs[0]
        largest_axis, largest_vel = pairs[-1]
        assert smallest_vel > largest_vel

    def test_positions_flat_layout_and_bounded(self, belt):
        positions = belt.positions()
        assert len(positions) == 3 * belt.count
        max_radius = ASTEROID_BELT['semi_major_max'] * (1.0 + ASTEROID_BELT['eccentricity_max'])
        for i in range(belt.count):
            x, y, z = positions[3 * i:3 * i + 3]
            dist = math.sqrt(x * x + y * y + z * z)
            assert dist <= max_radius + 1.0

    def test_positions_are_deterministic(self, belt):
        again = AsteroidBelt(dict(ASTEROID_BELT))
        assert belt.positions() == again.positions()

    def test_advance_changes_positions(self, belt):
        before = belt.positions()
        belt.advance(1.0)
        after = belt.positions()
        assert before != after

    def test_reset_restores_initial_phases(self, belt):
        initial = list(belt.phase)
        belt.advance(1.0)
        belt.reset()
        assert belt.phase == initial


class TestLightProfile:
    def test_light_profile_uses_light_count(self, monkeypatch):
        monkeypatch.setenv('SOLAR_LIGHT_TEST', '1')
        config = get_asteroid_belt_config()
        assert config['count'] == config['light_count']
        belt = AsteroidBelt(config)
        assert belt.count == 25

    def test_config_has_required_keys(self):
        for key in ['semi_major_min', 'semi_major_max', 'eccentricity_max',
                    'inclination_max_deg', 'min_size', 'max_size', 'count', 'seed']:
            assert key in ASTEROID_BELT

    def test_zero_inclination_orbits_lie_in_ecliptic_plane(self):
        # Zero inclination: the orbit must sit in the y=0 ecliptic plane.
        belt = AsteroidBelt({
            **ASTEROID_BELT,
            'count': 10,
            'inclination_max_deg': 0.0,
        })
        positions = belt.positions()
        for i in range(belt.count):
            _, y, _ = positions[3 * i:3 * i + 3]
            assert y == 0.0

    def test_inclined_orbit_elevation_tracks_sin_inclination(self):
        belt = AsteroidBelt({
            **ASTEROID_BELT,
            'count': 5,
            'inclination_max_deg': 90.0,  # near-polar: elevation carries the whole tilt
        })
        positions = belt.positions()
        for i in range(belt.count):
            x, y, z = positions[3 * i:3 * i + 3]
            # Invariant: y = t*sin(inc) and z = t*cos(inc) for the in-plane
            # transverse (signed) t, so y*cos(inc) - z*sin(inc) must be 0.
            inc = belt.inclination[i]
            assert abs(y * math.cos(inc) - z * math.sin(inc)) < 1e-3
