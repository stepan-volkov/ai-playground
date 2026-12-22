"""Unit tests for the lightweight procedural texture pipeline."""

import os

import numpy as np
import pytest
from PIL import Image

import simulations.solar_system.backend.textures as tx


@pytest.fixture
def light_cache(monkeypatch, tmp_path):
    monkeypatch.setenv('SOLAR_LIGHT_TEST', '1')
    monkeypatch.setenv('SOLAR_LIGHT_CACHE_DIR', str(tmp_path))
    monkeypatch.setattr(tx, '_light_temp_dir', None)
    return tmp_path


class TestCanvasAndProfile:
    def test_light_canvas_size(self, light_cache):
        assert tx.get_canvas_size() == (64, 32)

    def test_full_canvas_size_is_unaffected(self, monkeypatch):
        monkeypatch.delenv('SOLAR_LIGHT_TEST', raising=False)
        assert tx.get_canvas_size() == (2048, 1024)

    def test_expected_files_match_light_profile(self, light_cache):
        files = tx.expected_texture_files()
        assert len(files) == 9
        for expected in ['sun.png', 'sun_normal.png', 'sun_roughness.png',
                         'planet_earth.png', 'planet_earth_normal.png', 'planet_earth_roughness.png',
                         'moon_moon.png', 'moon_moon_normal.png', 'moon_moon_roughness.png']:
            assert expected in files


class TestGeneratedImages:
    def test_sun_albedo_valid_rgb(self, light_cache):
        img = tx.get_cached_texture('sun.png')
        assert isinstance(img, Image.Image)
        assert img.size == (64, 32)
        assert img.mode == 'RGB'
        assert not np.isnan(np.asarray(img)).any()

    def test_earth_albedo_has_real_variance(self, light_cache):
        img = tx.get_cached_texture('planet_earth.png')
        arr = np.asarray(img).astype(np.float64)
        assert img.mode == 'RGB'
        assert not np.isnan(arr).any()
        # Continents/oceans must not be a flat color.
        assert arr.std(axis=(0, 1)).min() > 2.0

    def test_normal_map_is_centered_with_variance(self, light_cache):
        img = tx.get_cached_texture('planet_earth_normal.png')
        arr = np.asarray(img).astype(np.float64)
        assert img.mode == 'RGB'
        assert not np.isnan(arr).any()
        mean = arr.mean(axis=(0, 1))
        # R/G track the surface normal tilt around 128; B is the mostly-up component.
        assert 100.0 < mean[0] < 160.0 and 100.0 < mean[1] < 160.0
        assert mean[2] > 180.0
        assert arr.std() > 1.0

    def test_roughness_map_within_range_and_varied(self, light_cache):
        img = tx.get_cached_texture('planet_earth_roughness.png')
        arr = np.asarray(img).astype(np.float64)
        assert arr.min() >= 0.0 and arr.max() <= 255.0
        assert arr.std() > 1.0

    def test_textures_wrap_seamlessly(self, light_cache):
        for filename in ['sun.png', 'planet_earth.png', 'planet_earth_normal.png', 'moon_moon.png']:
            arr = np.asarray(tx.get_cached_texture(filename)).astype(np.float64)
            left = arr[:, 0, :].mean(axis=0)
            right = arr[:, -1, :].mean(axis=0)
            assert np.max(np.abs(left - right)) < 8.0, filename

    def test_generated_files_are_saved_to_cache_dir(self, light_cache):
        tx.get_cached_texture('sun.png')
        assert os.path.isfile(os.path.join(str(light_cache), 'sun.png'))


class TestCaching:
    def test_disk_cache_is_reused(self, light_cache):
        tx.get_cached_texture('sun.png')
        import hashlib
        before_hash = hashlib.md5(open(os.path.join(str(light_cache), 'sun.png'), 'rb').read()).hexdigest()
        img = tx.get_cached_texture('sun.png')
        after_hash = hashlib.md5(open(os.path.join(str(light_cache), 'sun.png'), 'rb').read()).hexdigest()
        assert isinstance(img, Image.Image)
        assert before_hash == after_hash

    def test_generate_all_textures_creates_every_expected_file(self, light_cache):
        result = tx.generate_all_textures()
        files = tx.expected_texture_files()
        assert set(result) == set(files)
        assert all(os.path.isfile(result[f]) for f in files)
        assert tx.textures_present()

    def test_generate_all_textures_is_idempotent(self, light_cache):
        tx.generate_all_textures()
        second = tx.generate_all_textures()
        assert len(second) == 9
        assert tx.textures_present()

    def test_stale_marker_wipes_cache(self, light_cache):
        marker = os.path.join(str(light_cache), tx._MARKER)
        junk = os.path.join(str(light_cache), 'junk.png')
        os.makedirs(str(light_cache), exist_ok=True)
        with open(marker, 'w') as fh:
            fh.write('0')
        with open(junk, 'w') as fh:
            fh.write('old')
        tx.get_cached_texture('sun.png')
        assert not os.path.isfile(junk)
        with open(marker) as fh:
            assert fh.read().strip() == tx.CACHE_VERSION


class TestBodiesAndErrors:
    def test_missing_planet_returns_none(self, light_cache):
        # Jupiter is not part of the light profile.
        assert tx.generate_planet_texture('jupiter') is None

    def test_missing_moon_returns_none(self, light_cache):
        # Titan is not part of the light profile.
        assert tx.generate_moon_texture('titan') is None

    def test_enabled_moon_generates(self, light_cache):
        assert isinstance(tx.generate_moon_texture('moon'), Image.Image)

    def test_unknown_filename_returns_none(self, light_cache):
        assert tx.get_cached_texture('nope.png') is None
        assert tx.get_cached_texture('unknown.bin') is None

    def test_unparseable_png_returns_none(self, light_cache):
        assert tx.get_cached_texture('planet_not_a_planet.png') is None
