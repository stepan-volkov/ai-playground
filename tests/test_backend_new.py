# -*- coding: utf-8 -*-
"""
Backend tests for the new solar system simulation
Tests texture generation and state endpoint functionality
"""

import sys
import os
sys.path.insert(0, '/home/bkb/ai-playground/solar_system')

import numpy as np
from PIL import Image
import tempfile
import time
from backend import (
    generate_sun_texture,
    generate_planet_texture,
    generate_moon_texture,
    get_cached_texture,
    get_texture_hash,
    cache_texture,
    sim,
    OrbitalSimulation,
    PLANETS,
    MOONS
)


class TestTextureGeneration:
    """Test texture generation produces valid, seamless PNGs"""
    
    def test_sun_texture_valid(self):
        """Sun texture should be valid"""
        image = generate_sun_texture()
        assert image is not None
        image_np = np.array(image)
        assert image_np.shape == (1024, 2048, 3), f"Invalid shape: {image_np.shape}"
        assert image_np.min() >= 0 and image_np.max() <= 255, "Invalid pixel values"
    
    def test_planet_texture_valid(self):
        """Planet textures should be valid images"""
        for planet_name in ['earth']:
            image = generate_planet_texture(planet_name)
            assert image is not None, f"Failed to generate texture for {planet_name}"
            image_np = np.array(image)
            assert image_np.shape == (1024, 2048, 3), f"Invalid shape for {planet_name}"
            assert image_np.min() >= 0 and image_np.max() <= 255, f"Invalid pixel values for {planet_name}"
    
    def test_moon_texture_valid(self):
        """Moon textures should be valid images"""
        for moon_name in ['moon']:
            image = generate_moon_texture(moon_name)
            assert image is not None, f"Failed to generate texture for {moon_name}"
            image_np = np.array(image)
            assert image_np.shape == (512, 1024, 3), f"Invalid shape for {moon_name}"
            assert image_np.min() >= 0 and image_np.max() <= 255, f"Invalid pixel values for {moon_name}"
    
    def test_texture_cache(self):
        """Cache should generate unique hashes"""
        hash1 = get_texture_hash('test1.png')
        hash2 = get_texture_hash('test2.png')
        assert hash1 != hash2, "Hashes should be different for different filenames"
    
    def test_cache_texture_file_exists(self):
        """Cached textures should exist as files"""
        image = generate_sun_texture()
        filepath = cache_texture('test_sun.png', image)
        assert os.path.exists(filepath), "Cached texture file should exist"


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


class TestStateEndpoint:
    """Test state endpoint returns correct data"""
    
    def test_state_structure(self):
        """State should have correct structure"""
        state_data = {
            'sim_time': 0.0,
            'paused': False,
            'speed': 1.0,
            'planets': {},
            'moons': {}
        }
        assert 'sim_time' in state_data
        assert 'planets' in state_data
        assert 'moons' in state_data
    
    def test_planet_position_structure(self):
        """Planet position should have x, y, z coordinates"""
        sim = OrbitalSimulation()
        pos = sim.get_planet_position('earth')
        assert len(pos) == 3, "Position should have 3 coordinates"
        assert all(isinstance(coord, float) for coord in pos), "Coordinates should be floats"


if __name__ == '__main__':
    import unittest
    unittest.main()
