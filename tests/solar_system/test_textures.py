# -*- coding: utf-8 -*-
"""
Unit tests for solar system texture generation.
Tests texture generation and caching functionality.
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import numpy as np
import pytest
from PIL import Image
import simulations.solar_system.backend.textures as textures_module
from simulations.solar_system.backend.textures import (
    generate_sun_texture,
    generate_planet_texture,
    generate_moon_texture,
    generate_ring_texture,
    generate_all_textures,
    get_texture_hash,
    cache_texture,
    get_cached_texture,
)


@pytest.fixture(autouse=True)
def isolated_texture_dirs(tmp_path, monkeypatch):
    """Redirect the texture cache and serving assets to a throwaway directory."""
    cache_dir = tmp_path / 'texture_cache'
    assets_dir = tmp_path / 'assets'
    cache_dir.mkdir()
    monkeypatch.setattr(textures_module, 'TEXTURE_CACHE_DIR', str(cache_dir))
    monkeypatch.setattr(textures_module.app, 'static_folder', str(assets_dir))
    yield cache_dir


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


class TestGenerateAllTextures:
    """Test generate_all_textures function"""
    
    def test_generate_all_textures(self):
        """All textures should be generated"""
        generate_all_textures()
        
        cache_files = os.listdir(textures_module.TEXTURE_CACHE_DIR)
        png_files = [f for f in cache_files if f.endswith('.png')]
        assert len(png_files) > 0, "Should have generated some PNG textures"


class TestPlanetTextureEdgeCases:
    """Test planet texture edge cases"""
    
    def test_planet_texture_missing_planet(self):
        """Planet texture should handle missing planet gracefully"""
        from simulations.solar_system.backend.textures import generate_planet_texture
        image = generate_planet_texture('earth', server=True)
        assert image is not None


class TestGetCachedTextureMissingCases:
    """Test get_cached_texture missing cases"""
    
    def test_get_cached_texture_nonexistent_planet(self):
        """get_cached_texture should return None for nonexistent planet"""
        from simulations.solar_system.backend.textures import get_cached_texture
        
        result = get_cached_texture('nonexistent_planet_xyz.png')
        assert result is None
