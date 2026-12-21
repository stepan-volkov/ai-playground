# -*- coding: utf-8 -*-
"""
Unit tests for solar system simulation.
Tests orbital simulation logic and state management.
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import numpy as np
from simulations.solar_system.backend.simulation import (
    OrbitalSimulation,
    sim_state,
    state_lock,
    sim,
    PLANETS,
    MOONS
)


class TestOrbitalSimulation:
    """Test orbital simulation advances positions correctly"""
    
    def test_orbit_starts_at_zero(self):
        """Simulation should start with angles at zero"""
        sim = OrbitalSimulation()
        for name in PLANETS:
            assert abs(sim.planet_angles[name]) < 0.001, f"Planet {name} angle should start at zero"
    
    def test_orbit_advances(self):
        """Planetary positions should advance over time"""
        sim = OrbitalSimulation()
        initial_angle = sim.planet_angles['earth']
        sim.update(1.0, speed=1.0)
        assert abs(sim.planet_angles['earth'] - initial_angle) > 0.001, "Earth angle should advance"
    
    def test_orbit_position_changes(self):
        """Planet positions should change over time"""
        sim = OrbitalSimulation()
        pos1 = sim.get_planet_position('earth')
        sim.update(0.1, speed=1.0)
        pos2 = sim.get_planet_position('earth')
        distance = np.sqrt(sum((a - b) ** 2 for a, b in zip(pos1, pos2)))
        assert distance > 1000, "Planet position should change significantly"
    
    def test_moon_orbits(self):
        """Moon orbits should advance independently"""
        sim = OrbitalSimulation()
        initial_moon_angle = sim.moon_angles['earth']['moon']
        sim.update(1.0, speed=1.0)
        assert abs(sim.moon_angles['earth']['moon'] - initial_moon_angle) > 0.001, "Moon angle should advance"
    
    def test_moon_position_relative_to_planet(self):
        """Moon should orbit around its planet"""
        sim = OrbitalSimulation()
        earth_pos = sim.get_planet_position('earth')
        moon_pos = sim.get_moon_position('earth', 'moon')
        
        # Moon should be at distance from Earth
        distance = np.sqrt(sum((a - b) ** 2 for a, b in zip(earth_pos, moon_pos)))
        assert 380000 < distance < 400000, f"Moon distance {distance} should be ~384400"
    
    def test_all_planets_orbit(self):
        """All planets should orbit correctly"""
        sim = OrbitalSimulation()
        for planet_name in PLANETS:
            pos = sim.get_planet_position(planet_name)
            assert len(pos) == 3, f"Planet {planet_name} position should have 3 coordinates"
            assert all(isinstance(coord, float) for coord in pos), f"Planet {planet_name} coords should be floats"
    
    def test_all_moons_orbit(self):
        """All moons should orbit correctly"""
        sim = OrbitalSimulation()
        for planet, moons in MOONS.items():
            if isinstance(moons, dict):
                for moon_name in moons.keys():
                    moon_pos = sim.get_moon_position(planet, moon_name)
                    assert len(moon_pos) == 3, f"Moon {planet}/{moon_name} position should have 3 coordinates"
    
    def test_moon_angles_initialized(self):
        """Moon angles should be initialized for all planets with moons"""
        sim = OrbitalSimulation()
        for planet, moons in MOONS.items():
            if isinstance(moons, dict):
                assert planet in sim.moon_angles, f"Moon angles not initialized for {planet}"
                for moon_name in moons.keys():
                    assert moon_name in sim.moon_angles[planet], f"Moon {moon_name} angle not initialized for {planet}"


class TestStateLock:
    """Test state lock functionality"""
    
    def test_state_lock_exists(self):
        """State lock should exist"""
        assert state_lock is not None
    
    def test_state_lock_has_lock_methods(self):
        """State lock should have lock methods"""
        assert hasattr(state_lock, 'acquire'), "State lock should have acquire method"
        assert hasattr(state_lock, 'release'), "State lock should have release method"
        assert hasattr(state_lock, 'locked'), "State lock should have locked method"


class TestSimulationState:
    """Test simulation state structure"""
    
    def test_sim_state_has_required_fields(self):
        """Simulation state should have required fields"""
        required_fields = ['sim_time', 'paused', 'speed', 'dt', 'planets', 'moons']
        for field in required_fields:
            assert field in sim_state, f"sim_state should have field: {field}"
    
    def test_sim_state_initial_values(self):
        """Simulation state should have correct initial values"""
        assert sim_state['sim_time'] == 0.0
        assert sim_state['paused'] is False
        assert sim_state['speed'] == 1.0
        assert sim_state['dt'] == 1.0/60.0
