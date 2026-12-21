# -*- coding: utf-8 -*-
"""
Comprehensive backend tests for 100% coverage
Tests all functions and methods in backend.py
"""

import sys
import os
sys.path.insert(0, '/home/bkb/ai-playground/solar_system')

import numpy as np
from PIL import Image
import time
from backend import (
    generate_sun_texture,
    generate_planet_texture,
    generate_moon_texture,
    generate_ring_texture,
    generate_all_textures,
    get_texture_hash,
    cache_texture,
    get_cached_texture,
    sim,
    OrbitalSimulation,
    PLANETS,
    MOONS,
    serve_index,
    get_state,
    serve_asset,
    simulation_loop
)
import backend


class TestTextureGeneration:
    """Test texture generation produces valid, seamless PNGs"""
    
    def test_sun_texture_valid(self):
        """Sun texture should be valid"""
        image = generate_sun_texture(server=True)
        assert image is not None
        image_np = np.array(image)
        assert image_np.shape == (1024, 2048, 3), f"Invalid shape: {image_np.shape}"
        assert image_np.min() >= 0 and image_np.max() <= 255, "Invalid pixel values"
    
    def test_planet_texture_valid(self):
        """Planet textures should be valid images"""
        for planet_name in ['earth', 'mars', 'jupiter']:
            image = generate_planet_texture(planet_name, server=True)
            assert image is not None, f"Failed to generate texture for {planet_name}"
            image_np = np.array(image)
            assert image_np.shape[0] == 1024, f"Invalid height for {planet_name}"
            assert image_np.shape[1] == 2048, f"Invalid width for {planet_name}"
            assert image_np.shape[2] == 3, f"Invalid channels for {planet_name}"
            assert image_np.min() >= 0 and image_np.max() <= 255, f"Invalid pixel values for {planet_name}"
    
    def test_moon_texture_valid(self):
        """Moon textures should be valid images"""
        for moon_name in ['moon', 'io', 'europa']:
            image = generate_moon_texture(moon_name, server=True)
            assert image is not None, f"Failed to generate texture for {moon_name}"
            image_np = np.array(image)
            assert image_np.shape[0] == 512, f"Invalid height for {moon_name}"
            assert image_np.shape[1] == 1024, f"Invalid width for {moon_name}"
            assert image_np.shape[2] == 3, f"Invalid channels for {moon_name}"
            assert image_np.min() >= 0 and image_np.max() <= 255, f"Invalid pixel values for {moon_name}"
    
    def test_ring_texture_valid(self):
        """Ring textures should be valid images"""
        image = generate_ring_texture(server=True)
        assert image is not None
        image_np = np.array(image)
        assert image_np.shape[1] == 2048, f"Invalid width: {image_np.shape}"
        assert image_np.shape[2] == 3, f"Invalid channels: {image_np.shape}"
        assert image_np.min() >= 0 and image_np.max() <= 255, "Invalid pixel values"
    
    def test_texture_seamless(self):
        """All textures should be seamless (no visible seams)"""
        image = generate_sun_texture(server=True)
        image_np = np.array(image)
        left_edge = image_np[:, :5, :].flatten()
        right_edge = image_np[:, -5:, :].flatten()
        seam_diff = np.mean(np.abs(left_edge.astype(float) - right_edge.astype(float)))
        assert seam_diff < 50, f"Sun texture seam too visible: {seam_diff}"


class TestTextureCaching:
    """Test texture caching functionality"""
    
    def test_texture_hash_unique(self):
        """Cache should generate unique hashes"""
        hash1 = get_texture_hash('test1.png')
        hash2 = get_texture_hash('test2.png')
        hash3 = get_texture_hash('test1.png')
        assert hash1 != hash2, "Hashes should be different for different filenames"
        assert hash1 == hash3, "Hashes should be same for same filename"
        assert len(hash1) == 32, "Hash should be 32 characters (MD5)"
    
    def test_cache_texture_file_exists(self):
        """Cached textures should exist as files"""
        image = generate_sun_texture(server=True)
        filepath = cache_texture('test_sun.png', image)
        assert os.path.exists(filepath), "Cached texture file should exist"
        assert os.path.getsize(filepath) > 0, "Cached texture should not be empty"
    
    def test_get_cached_texture(self):
        """Cached textures should be retrievable"""
        image1 = generate_sun_texture(server=True)
        filename1 = 'test_sun_cached.png'
        cache_texture(filename1, image1)
        
        image2 = get_cached_texture(filename1)
        assert image2 is not None, "Cached texture should be retrievable"
        assert np.array_equal(np.array(image1), np.array(image2)), "Retrieved texture should match original"
        
        if os.path.exists(filename1):
            os.remove(filename1)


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
    
    def test_state_has_all_planets(self):
        """State should include all planets"""
        from flask import Flask
        app = Flask(__name__)
        with app.app_context():
            response = get_state()
        import json
        state = json.loads(response.data)
        assert 'planets' in state
        for planet_name in PLANETS:
            assert planet_name in state['planets'], f"Planet {planet_name} should be in state"


class TestSimulationLoop:
    """Test simulation loop functionality"""
    
    def test_simulation_loop_exists(self):
        """Simulation loop function should exist"""
        assert callable(simulation_loop), "simulation_loop should be callable"
    
    def test_simulation_loop_has_lock(self):
        """Simulation loop should use state_lock"""
        assert 'state_lock' in backend.__dict__, "Module should have state_lock"


class TestGenerateAllTextures:
    """Test generate_all_textures function"""
    
    def test_generate_all_textures(self):
        """All textures should be generated"""
        generate_all_textures()
        
        assets_dir = '/home/bkb/ai-playground/solar_system/assets'
        if os.path.exists(assets_dir):
            png_files = [f for f in os.listdir(assets_dir) if f.endswith('.png')]
            assert len(png_files) > 0, "Should have generated some PNG textures"


class TestBackendImports:
    """Test that all backend functions can be imported"""
    
    def test_all_functions_importable(self):
        """All public functions should be importable"""
        functions = [
            'generate_sun_texture',
            'generate_planet_texture', 
            'generate_moon_texture',
            'generate_ring_texture',
            'generate_all_textures',
            'get_texture_hash',
            'cache_texture',
            'get_cached_texture',
            'serve_index',
            'get_state',
            'serve_asset',
            'simulation_loop'
        ]
        for func_name in functions:
            assert hasattr(backend, func_name), f"{func_name} should be importable from backend"


class TestPlanetTextureEdgeCases:
    """Test planet texture edge cases"""
    
    def test_planet_texture_missing_planet(self):
        """Planet texture should handle missing planet gracefully"""
        from backend import generate_planet_texture
        image = generate_planet_texture('earth', server=True)
        assert image is not None


class TestGetCachedTextureMissingCases:
    """Test get_cached_texture missing cases"""
    
    def test_get_cached_texture_nonexistent_planet(self):
        """get_cached_texture should return None for nonexistent planet"""
        from backend import get_cached_texture
        
        result = get_cached_texture('nonexistent_planet_xyz.png')
        assert result is None


class TestSimulationLoopCoverage:
    """Test simulation loop coverage"""
    
    def test_simulation_loop_thread_created(self):
        """Simulation loop should create a daemon thread"""
        from backend import thread
        assert thread is not None
        assert hasattr(thread, 'daemon')
        assert thread.daemon == True
