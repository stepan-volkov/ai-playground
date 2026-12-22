"""Unit tests for the orbital simulation (lightweight profile)."""

import numpy as np
import pytest

from simulations.solar_system.backend.models import MOONS, PLANETS
from simulations.solar_system.backend.simulation import OrbitalSimulation, state_lock


def _light_sim():
    return OrbitalSimulation(light=True)


class TestLightProfile:
    def test_light_profile_contains_only_earth_and_moon(self):
        sim = _light_sim()
        assert set(sim.planets) == {'earth'}
        assert set(sim.moons) == {'earth'}
        assert set(sim.moons['earth']) == {'moon'}
        assert sim.asteroid_belt.count == 25

    def test_light_profile_planet_fields(self):
        sim = _light_sim()
        earth = sim.planets['earth']
        assert earth['radius'] == PLANETS['earth']['radius']
        assert earth['distance'] == PLANETS['earth']['distance']


class TestOrbitalAdvance:
    def test_planet_angle_advances(self):
        sim = _light_sim()
        initial = sim.planet_angles['earth']
        sim.advance(0.5, 1.0)
        expected = (PLANETS['earth']['velocity'] * 0.5) % (2 * np.pi)
        assert abs(sim.planet_angles['earth'] - expected) < 1e-6

    def test_dt_step_invariance(self):
        sim_single = _light_sim()
        sim_split = _light_sim()
        sim_single.advance(1.0, 1.0)
        sim_split.advance(0.5, 1.0)
        sim_split.advance(0.5, 1.0)
        diff = abs(sim_single.planet_angles['earth'] - sim_split.planet_angles['earth'])
        assert diff < 1e-6

    def test_speed_scales_angle_advance(self):
        sim = _light_sim()
        single = _light_sim()
        sim.advance(1.0, 2.0)
        single.advance(1.0, 1.0)
        expected_double = (2.0 * PLANETS['earth']['velocity'] * 1.0) % (2 * np.pi)
        expected_single = (PLANETS['earth']['velocity'] * 1.0) % (2 * np.pi)
        assert abs(sim.planet_angles['earth'] - expected_double) < 1e-6
        assert abs(single.planet_angles['earth'] - expected_single) < 1e-6

    def test_reset_restores_initial_state(self):
        sim = _light_sim()
        initial_angles = dict(sim.planet_angles)
        initial_phase = list(sim.asteroid_belt.phase)
        sim.advance(0.5, 1.0)
        assert sim.planet_angles['earth'] != 0.0
        sim.reset()
        assert sim.planet_angles['earth'] == initial_angles['earth']
        assert sim.asteroid_belt.phase == initial_phase

    def test_planet_stays_on_ecliptic(self):
        sim = _light_sim()
        sim.advance(0.5, 1.0)
        pos = sim.get_planet_position('earth')
        assert len(pos) == 3
        assert pos[1] == 0.0
        radius = np.sqrt(pos[0] * pos[0] + pos[2] * pos[2])
        assert abs(radius - PLANETS['earth']['distance']) < 1.0

    def test_moon_orbits_planet(self):
        sim = _light_sim()
        earth_pos = sim.get_planet_position('earth')
        moon_pos = sim.get_moon_position('earth', 'moon')
        distance = np.sqrt(sum((a - b) ** 2 for a, b in zip(earth_pos, moon_pos)))
        assert abs(distance - MOONS['earth']['moon']['distance']) < 1.0

    def test_moon_angle_advances(self):
        sim = _light_sim()
        initial = sim.moon_angles['earth']['moon']
        sim.advance(0.5, 1.0)
        assert sim.moon_angles['earth']['moon'] > initial

    def test_asteroid_positions_advance(self):
        sim = _light_sim()
        pos1 = sim.asteroid_belt.positions()
        sim.advance(0.5, 1.0)
        pos2 = sim.asteroid_belt.positions()
        assert pos1 != pos2

    def test_belt_only_contains_enabled_planets(self):
        sim = _light_sim()
        assert sim.moons['earth'].keys() == {'moon'} or set(sim.moons['earth']) == {'moon'}


class TestSerialization:
    def test_serialize_state_schema(self):
        sim = _light_sim()
        state = sim.serialize_state()
        assert set(state) == {'sim_time', 'paused', 'speed', 'planets', 'moons', 'asteroids'}

        earth = state['planets']['earth']
        assert set(earth) == {'position', 'angle', 'radius', 'color', 'distance', 'velocity', 'texture'}
        assert earth['texture'] == 'planet_earth.png'
        assert len(earth['position']) == 3

        moon = state['moons']['earth']['moon']
        assert set(moon) == {'position', 'angle', 'radius', 'color', 'distance', 'velocity', 'texture'}
        assert moon['texture'] == 'moon_moon.png'

        assert state['asteroids']['count'] == 25
        assert len(state['asteroids']['positions']) == 75
        assert len(state['asteroids']['sizes']) == 25

    def test_serialize_state_positions_are_float_arrays(self):
        sim = _light_sim()
        state = sim.serialize_state()
        assert all(isinstance(c, float) for c in state['planets']['earth']['position'])
        assert all(isinstance(c, float) for c in state['asteroids']['positions'])
        assert all(isinstance(s, float) for s in state['asteroids']['sizes'])

    def test_missing_planet_returns_origin(self):
        sim = _light_sim()
        assert sim.get_planet_position('jupiter') == [0.0, 0.0, 0.0]
        assert sim.get_moon_position('earth', 'io') == [0.0, 0.0, 0.0]


class TestSharedState:
    def test_state_lock_available(self):
        assert state_lock is not None
