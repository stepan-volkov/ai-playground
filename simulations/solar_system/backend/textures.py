"""
Procedural planetary texture synthesis for the solar-system simulation.

The server owns every generated map (albedo, normal, roughness) and caches it
on disk with a versioned marker file. Bumping ``CACHE_VERSION`` invalidates
the cache and regenerates everything on the next call.

The lightweight test profile (``SOLAR_LIGHT_TEST=1``) renders tiny
``64x32`` maps into a temporary directory so unit tests stay fast.
"""

import hashlib
import math
import os
import shutil
import tempfile

import numpy as np
from PIL import Image

from simulations.solar_system.backend.models import (
    MOONS,
    PLANETS,
    SUN,
    light_mode_enabled,
)

CACHE_VERSION = '3'

FULL_CANVAS_WIDTH = 2048
FULL_CANVAS_HEIGHT = 1024
LIGHT_CANVAS_WIDTH = 64
LIGHT_CANVAS_HEIGHT = 32
RING_SIZE_FULL = 2048
RING_SIZE_LIGHT = 256

# Marker file inside the cache directory that records the version of the
# maps stored there. Its absence or mismatch triggers a cache wipe.
_MARKER = '.cache_version'

_cache_ready = False


def _is_light():
    return light_mode_enabled()


def get_canvas_size():
    """(width, height) for generated textures in the current mode."""
    if _is_light():
        return LIGHT_CANVAS_WIDTH, LIGHT_CANVAS_HEIGHT
    return FULL_CANVAS_WIDTH, FULL_CANVAS_HEIGHT


def _ring_size():
    return RING_SIZE_LIGHT if _is_light() else RING_SIZE_FULL


_light_temp_dir = None


def _get_light_temp_dir():
    global _light_temp_dir
    if _light_temp_dir is None:
        _light_temp_dir = tempfile.mkdtemp(prefix='solar-light-cache-')
    return _light_temp_dir


def get_cache_dir():
    """Directory where generated textures are cached.

    In light mode this is the ``SOLAR_LIGHT_CACHE_DIR`` override when set,
    else a fresh temporary directory. The full profile caches next to the
    backend module.
    """
    if _is_light():
        override = os.environ.get('SOLAR_LIGHT_CACHE_DIR')
        if override:
            return override
        return _get_light_temp_dir()
    return os.path.join(os.path.dirname(__file__), 'texture_cache')


def _ensure_cache_dir():
    global _cache_ready
    cache_dir = get_cache_dir()
    os.makedirs(cache_dir, exist_ok=True)

    marker = os.path.join(cache_dir, _MARKER)
    version = None
    try:
        with open(marker, 'r') as fh:
            version = fh.read().strip()
    except OSError:
        version = None

    if version != CACHE_VERSION:
        for entry in os.listdir(cache_dir):
            if entry == _MARKER:
                continue
            path = os.path.join(cache_dir, entry)
            if os.path.isfile(path):
                os.remove(path)
        with open(marker, 'w') as fh:
            fh.write(CACHE_VERSION)

    _cache_ready = True
    return cache_dir


def _seed(kind, name, sub=0):
    """Deterministic 32-bit seed for (kind, name, sub)."""
    digest = hashlib.md5(f'{kind}:{name}:{sub}'.encode()).hexdigest()
    return int(digest, 16) % (2 ** 32)


def _rng(kind, name, sub=0):
    return np.random.default_rng(_seed(kind, name, sub))


def _smoothstep(edge0, edge1, x):
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _value_noise_field(width, height, cells_x, cells_y, values):
    """Periodic value noise: x wraps (seamless), y wraps too."""
    gx = np.arange(width, dtype=np.float64) / width * cells_x
    gy = np.arange(height, dtype=np.float64) / height * cells_y
    x0 = np.floor(gx).astype(int) % cells_x
    y0 = np.floor(gy).astype(int) % cells_y
    x1 = (x0 + 1) % cells_x
    y1 = (y0 + 1) % cells_y
    tx = gx - np.floor(gx)
    ty = gy - np.floor(gy)
    ease_x = tx * tx * (3.0 - 2.0 * tx)
    ease_y = ty * ty * (3.0 - 2.0 * ty)

    top = values[y0][:, x0]
    bottom = values[y1][:, x0]
    top_x1 = values[y0][:, x1]
    bottom_x1 = values[y1][:, x1]

    x_top = top + (top_x1 - top) * ease_x[None, :]
    x_bottom = bottom + (bottom_x1 - bottom) * ease_x[None, :]
    return x_top + (x_bottom - x_top) * ease_y[:, None]


def _fbm(width, height, cells_base, octaves, persistence=0.55, lacunarity=2.0, rng=None):
    """Fractional Brownian motion over a periodic lattice in [0, 1]."""
    if rng is None:
        rng = np.random.default_rng(0)
    field = np.zeros((height, width), dtype=np.float64)
    amplitude = 1.0
    normalization = 0.0
    for octave in range(octaves):
        cells_x = max(1, int(round(cells_base * (lacunarity ** octave))))
        cells_y = max(1, int(round(cells_x * height / width)))
        values = rng.random((cells_y, cells_x))
        field += amplitude * _value_noise_field(width, height, cells_x, cells_y, values)
        normalization += amplitude
        amplitude *= persistence
    return field / normalization


def _ridged(width, height, cells_base, octaves, persistence=0.55, rng=None):
    """Ridged noise: 1 - |2n - 1|, emphasizes crests and sharp features."""
    return 1.0 - np.abs(2.0 * _fbm(width, height, cells_base, octaves, persistence, 2.0, rng) - 1.0)


def _add_craters(height, count, min_radius, max_radius, depth, rng):
    """Add rim-and-floor crater pits to a height field.

    Wraps in x so the seam stays clean. Duplicate-safe: each crater is
    painted by broadcasting distance over the whole frame, never by
    fancy indexing into raster coordinates.
    """
    h, w = height.shape
    yy, xx = np.meshgrid(np.arange(h, dtype=np.float64), np.arange(w, dtype=np.float64), indexing='ij')
    for _ in range(count):
        cx = rng.uniform(0.0, w)
        cy = rng.uniform(0.0, h)
        radius = rng.uniform(min_radius, max_radius)
        strength = depth * rng.uniform(0.5, 1.0)
        dx = np.abs(xx - cx)
        dx = np.minimum(dx, w - dx)
        dy = np.abs(yy - cy)
        dist = np.sqrt(dx * dx + dy * dy)
        rim = np.exp(-((dist - radius) / max(radius * 0.25, 0.5)) ** 2)
        floor = np.exp(-(dist / max(radius * 0.55, 0.5)) ** 2)
        height += strength * (0.4 * rim - floor)
    return height


def _normal_map_from_height(height, strength=1.0):
    """Tangent-space normal map from a height field (x-wrapped)."""
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) / 2.0
    gy = np.gradient(height, axis=0, edge_order=1)
    nx = -gx * strength
    ny = gy * strength
    nz = np.ones_like(height)
    length = np.sqrt(nx * nx + ny * ny + nz * nz)
    nx, ny, nz = nx / length, ny / length, nz / length
    return np.stack([nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5], axis=-1)


def _flat_normal():
    return None  # filled by callers (flat normal uses canvas size)


def _rgb_to_uint8(field):
    field = np.clip(field, 0.0, 1.0)
    return (field * 255.0).astype(np.uint8)


def _color_scale(field, stops):
    """Multi-stop gradient (field in [0,1]). stops: (pos, rgb 0..1 array)."""
    field = np.clip(field, 0.0, 1.0)
    out = np.zeros((*field.shape, 3), dtype=np.float64)
    for (pos0, rgb0), (pos1, rgb1) in zip(stops[:-1], stops[1:]):
        mask = (field >= pos0) & (field <= pos1)
        if not np.any(mask):
            continue
        t = (field[mask][..., None] - pos0) / max(pos1 - pos0, 1e-6)
        rgb = np.array(rgb0, dtype=np.float64)[None, :] + t * (np.array(rgb1, dtype=np.float64)[None, :] - np.array(rgb0, dtype=np.float64)[None, :])
        out[mask] = rgb
    # Before the first stop and after the last: clamp to nearest color.
    first_pos = stops[0][0]
    below = field < first_pos
    out[below] = np.array(stops[0][1], dtype=np.float64)
    above = field > stops[-1][0]
    out[above] = np.array(stops[-1][1], dtype=np.float64)
    return np.nan_to_num(out, nan=0.0)


def _mix(a, b, t):
    """Channel-wise linear blend between two arrays.

    ``t`` may be a 2D mask matching the height axis; it is broadcast along
    the channel axis when ``a`` or ``b`` carry three channels.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    t = np.asarray(t, dtype=np.float64)
    if t.ndim == 2 and a.ndim == 3:
        t = t[..., None]
    if t.ndim == 2 and b.ndim == 3:
        t = t[..., None]
    t = np.clip(t, 0.0, 1.0)
    return a * (1.0 - t) + b * t


def _ellipse_mask(yy, xx, cy, cx, ry, rx):
    dy = (yy - cy) / max(ry, 1e-6)
    dx = (xx - cx) / max(rx, 1e-6)
    return np.sqrt(dy * dy + dx * dx) <= 1.0


def _polar_lat(height):
    """Degrees of latitude for an equirectangular row (0 deg at center)."""
    return (0.5 - np.arange(height, dtype=np.float64) / max(height - 1, 1)) * 180.0


# ---------------------------------------------------------------------------
# Per-body field generators. Each returns
#   {'albedo': (H,W,3) in [0,1], 'height': (H,W), 'roughness': (H,W),
#    'normal_strength': float}
# ---------------------------------------------------------------------------

def _earth_fields():
    width, height = get_canvas_size()
    light = _is_light()
    rng = _rng('planet', 'earth')

    coarse = _fbm(width, height, 2 if light else 4, 6, rng=rng)
    fine = _fbm(width, height, 10 if light else 24, 4, rng=rng)
    continents = 0.62 * coarse + 0.38 * fine
    # Z-score so thresholds are stable across canvas sizes.
    continents = (continents - continents.mean()) / max(continents.std(), 1e-6)

    # Tight coastlines via a steep transition on the z-scored land field.
    land_mask = _smoothstep(0.30, 0.80, continents)

    # Bathymetric depth: 0 at coastlines, 1 in the deeps.
    ocean_depth = 1.0 - _smoothstep(-0.55, 0.18, continents)

    crest = _ridged(width, height, 8 if light else 16, 5, rng=rng)
    crest = (crest - crest.mean()) / max(crest.std(), 1e-6)
    mountains = _smoothstep(0.75, 1.6, crest) * land_mask

    lat = _polar_lat(height)
    trop = np.exp(-((np.abs(lat) - 20.0) / 9.5) ** 2)[:, None]
    desert_field = _fbm(width, height, 4 if light else 8, 3, rng=rng)
    desert_field = (desert_field - desert_field.mean()) / max(desert_field.std(), 1e-6)
    desert = _smoothstep(0.45, 1.15, desert_field) * trop * land_mask

    polar = _smoothstep(66.0, 76.0, np.abs(lat)[:, None])
    mountain_snow = _smoothstep(1.05, 1.75, crest) * land_mask * (1.0 - desert * 0.5)
    snow = np.maximum(mountain_snow, polar)

    height_field = (
        land_mask * (0.32 + 0.18 * np.clip(continents, -2.0, 2.0) + 0.42 * mountains)
        - 0.35 * ocean_depth * (1.0 - land_mask)
    )
    roughness = np.where(land_mask > 0.5, 0.72, 0.10 + 0.08 * ocean_depth)
    roughness = np.where(snow > 0.5, 0.92, roughness)

    # Desert dunes: fine ridged texture in the equatorial belts.
    dune_lines = _ridged(width, height, 96 if not light else 24, 2, rng=rng)
    desert_fac = desert * _smoothstep(0.45, 0.7, dune_lines)

    grass = np.array((0.16, 0.36, 0.19))
    rock = np.array((0.40, 0.33, 0.24))
    desert_color = np.array((0.78, 0.62, 0.40))
    snow_color = np.array((0.94, 0.95, 0.97))
    shallow = np.array((0.30, 0.55, 0.68))
    deep = np.array((0.03, 0.09, 0.26))

    ocean = _mix(shallow, deep, ocean_depth[..., None])
    land = _mix(grass, desert_color, desert[..., None])
    land = _mix(land, rock, mountains[..., None])
    land = _mix(land, snow_color, snow[..., None])
    land = _mix(land, desert_color * 1.07, desert_fac[..., None])

    albedo = _mix(ocean, land, land_mask[..., None])

    # Multi-layered swirling clouds with a subtle drop shadow.
    cloud_low = _fbm(width, height, 8 if light else 16, 4, rng=rng)
    cloud_high = _fbm(width, height, 16 if light else 40, 3, rng=rng)
    cloud = 0.68 * cloud_low + 0.32 * cloud_high
    cloud_mask = _smoothstep(0.55, 0.68, cloud)
    shadow = 1.0 - 0.22 * cloud_mask
    albedo = albedo * shadow[..., None]
    albedo = _mix(albedo, np.array((0.95, 0.96, 0.98))[None, None, :], cloud_mask[..., None])

    return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
            'normal_strength': 2.2}


def _gas_giant_fields(name, palette_dark, palette_light, storms):
    """Shared generator for Jupiter-like zonal-belt gas giants."""
    width, height = get_canvas_size()
    rng = _rng('planet', name)
    light = _is_light()

    lat_t = np.arange(height, dtype=np.float64) / max(height - 1, 1) * 2.0 - 1.0

    # Large-scale band wobble + high-frequency micro-turbulence.
    wobble = _fbm(width, height, 2 if light else 4, 4, rng=rng)
    micro = _fbm(width, height, 16 if light else 48, 2, rng=rng)
    band = np.sin(2.0 * np.pi * (2.6 * (lat_t[:, None] / 2.0 + 0.5)) + 1.7 * wobble)
    band_shade = 0.5 + 0.5 * band
    shade = 0.66 * band_shade + 0.34 * micro

    # Festoons: dark dips along the band boundaries.
    boundary = 1.0 - np.abs(band)
    festoon = _smoothstep(0.72, 0.95, boundary) * _smoothstep(0.42, 0.62, micro)
    shade = np.clip(shade - festoon * 0.22, 0.0, 1.0)

    dark = np.array(palette_dark, dtype=np.float64)
    light_rgb = np.array(palette_light, dtype=np.float64)
    albedo = _mix(dark, light_rgb, shade[..., None])

    # Storm ovals (position and strength seeded by name).
    cy = (0.5 - 0.1) * height
    for storm in storms:
        rx = storm['rx'] * width
        ry = storm['ry'] * height
        cx = (0.25 + 0.5 * rng.random()) * width
        cy = (0.25 + 0.5 * rng.random()) * height
        yy, xx = np.meshgrid(np.arange(height, dtype=np.float64),
                              np.arange(width, dtype=np.float64), indexing='ij')
        dy = (yy - cy) / max(ry, 1e-3)
        dx = (xx - cx) / max(rx, 1e-3)
        oval = np.sqrt(dy * dy + dx * dx) <= 1.0
        rim = _smoothstep(0.75, 0.95, np.sqrt(dy * dy + dx * dx)) * oval
        albedo = _mix(albedo, np.array(storm['color'], dtype=np.float64)[None, None, :], oval * storm['strength'] * 0.9)
        albedo = _mix(albedo, np.array((0.90, 0.86, 0.78))[None, None, :], rim * 0.35)

    roughness = 0.42 + 0.10 * (1.0 - shade)
    return {'albedo': albedo, 'height': 0.5 * shade + 0.18 * micro,
            'roughness': roughness, 'normal_strength': 0.8}


def _jupiter_fields():
    return _gas_giant_fields(
        'jupiter',
        (0.42, 0.32, 0.24), (0.88, 0.78, 0.62),
        [{'color': (0.70, 0.28, 0.16), 'rx': 0.075, 'ry': 0.065, 'strength': 0.95},
         {'color': (0.90, 0.84, 0.72), 'rx': 0.035, 'ry': 0.032, 'strength': 0.55}],
    )


def _saturn_fields():
    return _gas_giant_fields(
        'saturn',
        (0.56, 0.48, 0.33), (0.90, 0.82, 0.62),
        [{'color': (0.88, 0.74, 0.50), 'rx': 0.045, 'ry': 0.038, 'strength': 0.55}],
    )


def _venus_fields():
    width, height = get_canvas_size()
    rng = _rng('planet', 'venus')
    lat = (1.0 - 2.0 * np.arange(height, dtype=np.float64) / max(height - 1, 1))  # [1, -1]
    warp = _fbm(width, height, 3 if _is_light() else 6, 3, rng=rng)
    micro = _fbm(width, height, 16 if _is_light() else 48, 3, rng=rng)
    shade = 0.5 + 0.5 * np.sin(2.0 * np.pi * (1.15 * (lat[:, None] / 2.0 + 0.5)) + 2.1 * warp)
    shade = 0.66 * shade + 0.34 * micro
    albedo = np.array((0.86, 0.70, 0.46)) * (0.78 + 0.34 * shade)[..., None]
    roughness = 0.52 + 0.10 * (1.0 - shade)
    return {'albedo': albedo, 'height': 0.5 * shade + 0.12 * micro,
            'roughness': roughness, 'normal_strength': 0.9}


def _uranus_fields():
    width, height = get_canvas_size()
    rng = _rng('planet', 'uranus')
    lat = (1.0 - 2.0 * np.arange(height, dtype=np.float64) / max(height - 1, 1))
    wobble = _fbm(width, height, 2 if _is_light() else 3, 3, rng=rng)
    bands = 0.5 + 0.5 * np.sin(2.0 * np.pi * (1.6 * (lat[:, None] / 2.0 + 0.5)) + 1.1 * wobble)
    albedo = np.array((0.55, 0.87, 0.82)) * (0.90 + 0.16 * bands)[..., None]
    roughness = 0.5 + 0.08 * (1.0 - bands)
    return {'albedo': albedo, 'height': 0.5 * bands + 0.08 * wobble,
            'roughness': roughness, 'normal_strength': 0.5}


def _neptune_fields():
    width, height = get_canvas_size()
    rng = _rng('planet', 'neptune')
    lat = (1.0 - 2.0 * np.arange(height, dtype=np.float64) / max(height - 1, 1))
    warp = _fbm(width, height, 3 if _is_light() else 4, 3, rng=rng)
    micro = _fbm(width, height, 16 if _is_light() else 32, 2, rng=rng)
    band = 0.5 + 0.5 * np.sin(2.0 * np.pi * (2.2 * (lat[:, None] / 2.0 + 0.5)) + 1.35 * warp)
    shade = 0.55 * band + 0.45 * micro
    deep = np.array((0.08, 0.16, 0.44))
    light_blue = np.array((0.22, 0.38, 0.68))
    albedo = _mix(deep, light_blue, shade[..., None])

    # Dark spot and bright streaks.
    yy, xx = np.meshgrid(np.arange(height, dtype=np.float64), np.arange(width, dtype=np.float64), indexing='ij')
    cx = (0.30 + 0.35 * rng.random()) * width
    cy = (0.42 + 0.20 * rng.random()) * height
    dy = (yy - cy) / (0.10 * height)
    dx = (xx - cx) / (0.12 * width)
    spot = np.sqrt(dy * dy + dx * dx) <= 1.0
    albedo = _mix(albedo, np.array((0.05, 0.07, 0.22))[None, None, :], spot * 0.95)
    streak = _ridged(width, height, 32 if not _is_light() else 16, 2, rng=rng)
    streak_mask = _smoothstep(0.80, 0.90, streak)
    albedo = albedo * (1.0 + 0.35 * streak_mask[..., None])

    roughness = 0.46 + 0.10 * (1.0 - shade)
    return {'albedo': albedo, 'height': 0.5 * shade + 0.12 * streak,
            'roughness': roughness, 'normal_strength': 0.8}


def _sun_fields():
    width, height = get_canvas_size()
    rng = _rng('sun', 'sun')
    base = np.full((height, width), 0.78)
    granulation = _fbm(width, height, 32 if _is_light() else 64, 3, rng=rng)
    base += 0.20 * (granulation - 0.5)

    lat_factor = np.sin(np.linspace(0, np.pi, height)[:, None]) * 0.04
    base += lat_factor

    # Sunspots: dark elliptical blobs (deterministic positions).
    yy, xx = np.meshgrid(np.arange(height, dtype=np.float64), np.arange(width, dtype=np.float64), indexing='ij')
    for _ in range(10):
        cy = rng.uniform(0.1, 0.9) * height
        cx = rng.uniform(0.0, 0.95 * width)
        rx = rng.uniform(0.015, 0.045) * width
        ry = rng.uniform(0.008, 0.022) * height
        dy = (yy - cy) / max(ry, 1e-3)
        dx = (xx - cx) / max(rx, 1e-3)
        spot = np.sqrt(dy * dy + dx * dx) <= 1.0
        depth = rng.uniform(0.10, 0.22)
        base = _mix(base, base * 0.55, spot.astype(np.float64) * 0.85)
        base -= spot * depth * 0.5

    albedo = _color_scale(base, [(0.0, (1.0, 0.94, 0.72)), (0.8, (1.0, 0.88, 0.55)), (1.0, (1.0, 0.75, 0.38))])
    roughness = np.full((height, width), 0.3)
    return {'albedo': albedo, 'height': base * 0.1, 'roughness': roughness,
            'normal_strength': 1.6}


def _mars_fields():
    width, height = get_canvas_size()
    rng = _rng('planet', 'mars')
    lat = _polar_lat(height)

    noise = _fbm(width, height, 4 if _is_light() else 8, 4, rng=rng)
    albedo_base = np.array((0.62, 0.31, 0.16))
    albedo_dark = np.array((0.40, 0.20, 0.12))

    shade = 0.66 * noise + 0.34 * _ridged(width, height, 12 if _is_light() else 24, 3, rng=rng)
    albedo = _mix(albedo_dark, albedo_base, shade[..., None])

    # Wind-scale surface: a sinuosity-canyon along longitude.
    # Canyon path: mean latitude wanders with a sinusoid in x.
    canyon_x = np.arange(width, dtype=np.float64) / width * 2.0 * np.pi
    canyon_lat = 0.16 * np.sin(canyon_x * 2.0 + 0.6 * _fbm(width, 1, 4, 2, rng=rng).squeeze())
    # Canyon trench (y = latitude direction)
    width_half = 0.045 * height
    yy = np.arange(height, dtype=np.float64)[:, None]
    xx_r = np.arange(width, dtype=np.float64)[None, :]
    target_y = (height - 1) / 2.0 + canyon_lat * height
    canyon_dist = np.abs(yy - target_y)
    canyon = _smoothstep(width_half * 1.6, width_half * 0.5, canyon_dist)
    height_field = 0.30 * noise - 0.85 * canyon
    albedo = _mix(albedo, np.array((0.28, 0.13, 0.07))[None, None, :], canyon * 0.85)

    # Three gaussian shield volcanoes with crater notches.
    yy2, xx2 = np.meshgrid(np.arange(height, dtype=np.float64), np.arange(width, dtype=np.float64), indexing='ij')
    for _ in range(3):
        cx = (0.25 + 0.5 * rng.random()) * width
        cy = (0.25 + 0.5 * rng.random()) * height
        sigma = 0.035 * width
        dy = (yy2 - cy) / sigma
        dx = (xx2 - cx) / sigma
        bump = np.exp(-(dx * dx + dy * dy))
        height_field += 0.9 * bump
        albedo = _mix(albedo, np.array((0.35, 0.18, 0.11))[None, None, :], bump * 0.5)
        # Crater notch at the summit
        notch = np.exp(-(dx * dx + dy * dy) / 0.05)
        height_field -= 0.5 * notch

    # Polar caps with slightly wobbling edge.
    wobble = _fbm(width, 1, 6, 2, rng=rng).squeeze()
    cap_lat = 70.0 + 2.0 * wobble
    cap = _smoothstep((cap_lat[None, :] - 8.0), (cap_lat[None, :] + 4.0), np.abs(lat)[:, None])
    height_field += cap * 0.25
    albedo = _mix(albedo, np.array((0.92, 0.91, 0.88))[None, None, :], cap * 0.92)

    roughness = 0.75 + 0.12 * (1.0 - noise)
    return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
            'normal_strength': 2.6}


def _cratered_fields(name, base, craters, max_radius, depth, light, noise_cells=6, craters_big=None):
    width, height = get_canvas_size()
    rng = _rng('planet', name)
    light = _is_light()

    noise = _fbm(width, height, noise_cells if not light else 3, 4, rng=rng)
    max_r = max_radius if not light else max(max_radius * 0.06, 0.5)
    min_r = max_r * 0.25 if light else 0.35
    height = 0.45 * noise
    height = _add_craters(height, craters if not light else max(craters // 3, 6),
                          min_r, max_r, depth, rng)

    albedo = np.array(base, dtype=np.float64) * (0.82 + 0.32 * noise)[..., None]
    roughness = 0.72 + 0.20 * (1.0 - noise)
    return {'albedo': albedo, 'height': height, 'roughness': roughness,
            'normal_strength': 2.4}


def _mercury_fields():
    return _cratered_fields('mercury', (0.48, 0.47, 0.46), 70, 7.0, 0.55, False, 5)


def _moon_special_fields(name):
    """Special moons (earth's moon gets maria, io gets lava veins, Europa ice)."""
    width, height = get_canvas_size()
    rng = _rng('moon', name)
    light = _is_light()

    if name == 'moon':
        base = (0.66, 0.65, 0.63)
        noise = _fbm(width, height, 4 if light else 7, 4, rng=rng)
        maria = _smoothstep(0.52, 0.72, _fbm(width, height, 3 if light else 5, 3, rng=rng))
        albedo = np.array(base, dtype=np.float64) * (0.80 + 0.30 * noise)[..., None]
        albedo = _mix(albedo, np.array((0.34, 0.33, 0.31))[None, None, :], maria * 0.85)
        height_field = _add_craters(0.35 * noise, 46 if not light else 18, 0.8 if not light else 0.45,
                                    6.0 if not light else 1.8, 0.5, rng)
        roughness = 0.82 + 0.14 * (1.0 - noise)
        return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
                'normal_strength': 2.6}

    if name == 'io':
        noise = _fbm(width, height, 6 if light else 10, 3, rng=rng)
        albedo = np.array((0.95, 0.76, 0.22)) * (0.84 + 0.26 * noise)[..., None]
        sulfur = _smoothstep(0.45, 0.62, _fbm(width, height, 3 if light else 5, 2, rng=rng))
        albedo = _mix(albedo, np.array((0.99, 0.92, 0.58))[None, None, :], sulfur * 0.45)
        vein = _ridged(width, height, 16 if light else 28, 4, rng=rng)
        vein_mask = _smoothstep(0.74, 0.86, vein)
        albedo = _mix(albedo, np.array((0.30, 0.10, 0.05))[None, None, :], vein_mask * 0.9)
        height_field = _add_craters(0.35 * noise, 12 if not light else 6, 0.5, 2.5 if not light else 1.2, 0.3, rng)
        height_field += 0.25 * _ridged(width, height, 24 if light else 40, 2, rng=rng)
        roughness = 0.55 + 0.15 * (1.0 - noise)
        return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
                'normal_strength': 1.9}

    if name == 'europa':
        ice = np.array((0.89, 0.88, 0.84))
        mottling = _fbm(width, height, 5 if light else 8, 3, rng=rng)
        albedo = ice * (0.88 + 0.22 * mottling)[..., None]
        lineae = _ridged(width, height, 7 if light else 11, 3, rng=rng)
        line_mask = _smoothstep(0.72, 0.86, lineae)
        albedo = _mix(albedo, np.array((0.55, 0.34, 0.24))[None, None, :], line_mask * 0.75)
        tint = _smoothstep(0.58, 0.72, _fbm(width, height, 3 if light else 5, 2, rng=rng))
        albedo = _mix(albedo, np.array((0.72, 0.78, 0.66))[None, None, :], tint * 0.18)
        height_field = _add_craters(0.25 * mottling, 8 if not light else 4, 0.5, 2.0 if not light else 1.0, 0.22, rng)
        height_field += 0.10 * lineae
        roughness = 0.62 + 0.18 * (1.0 - mottling)
        return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
                'normal_strength': 1.5}

    if name == 'callisto':
        noise = _fbm(width, height, 4 if light else 6, 3, rng=rng)
        height_field = _add_craters(0.35 * noise, 68 if not light else 26, 0.9 if not light else 0.5,
                                    7.5 if not light else 2.2, 0.6, rng)
        albedo = np.array((0.38, 0.38, 0.37)) * (0.82 + 0.28 * noise)[..., None]
        roughness = 0.80 + 0.14 * (1.0 - noise)
        return {'albedo': albedo, 'height': height_field, 'roughness': roughness,
                'normal_strength': 2.8}

    return _cratered_fields(name, (0.62, 0.62, 0.62), 26, 5.5, 0.42, light, 4, 26)


def _ganymede_fields():
    return _cratered_fields('ganymede', (0.70, 0.70, 0.68), 36, 6.0, 0.48, False, 5)


def _titan_fields():
    return _cratered_fields('titan', (0.72, 0.50, 0.28), 22, 5.0, 0.35, False, 4)


def _generic_moon_fields(name):
    colors = {
        'phobos': (0.28, 0.19, 0.11),
        'deimos': (0.34, 0.24, 0.14),
        'miranda': (0.86, 0.84, 0.80),
        'ariel': (0.78, 0.92, 0.90),
        'umbriel': (0.38, 0.44, 0.48),
        'titania': (0.72, 0.86, 0.90),
        'obelia': (0.54, 0.80, 0.90),
        'trisaga': (0.86, 0.94, 0.92),
        'proteus': (0.46, 0.49, 0.54),
        'nereid': (0.74, 0.73, 0.72),
    }
    base = colors.get(name, (0.62, 0.62, 0.62))
    return _cratered_fields(name, base, 24, 4.5, 0.38, False, 4)


def _moon_fields(name):
    light = _is_light()
    if name == 'moon':
        return _moon_special_fields('moon')
    if name == 'io':
        return _moon_special_fields('io')
    if name == 'europa':
        return _moon_special_fields('europa')
    if name == 'callisto':
        return _moon_special_fields('callisto')
    if name == 'ganymede':
        return _ganymede_fields()
    if name == 'titan':
        return _titan_fields()
    return _generic_moon_fields(name)


def _planet_fields(name):
    builders = {
        'earth': _earth_fields,
        'jupiter': _jupiter_fields,
        'saturn': _saturn_fields,
        'venus': _venus_fields,
        'uranus': _uranus_fields,
        'neptune': _neptune_fields,
        'mars': _mars_fields,
        'mercury': _mercury_fields,
    }
    builder = builders.get(name)
    if builder:
        return builder()
    return _cratered_fields(name, (0.55, 0.54, 0.52), 40, 6.0, 0.5, False, 5)


def _ring_fields():
    """Saturn's rings as RGBA: C, B, Cassini Division, A, and F ringlets."""
    size = _ring_size()
    rng = _rng('ring', 'saturn_ring')
    center = size / 2.0

    yy, xx = np.meshgrid(np.arange(size, dtype=np.float64), np.arange(size, dtype=np.float64), indexing='ij')
    dist = np.sqrt((xx - center) ** 2 + (yy - center) ** 2) / center

    # Ringlets: radial striation plus a slow radial envelope.
    radial_fbm = _fbm(1, 128, 4, 3, rng=rng).squeeze()
    radial_index = np.clip((dist * 128.0).astype(int), 0, 127)
    envelope = radial_fbm[radial_index]
    striation = 0.78 + 0.22 * np.sin(2.0 * np.pi * dist * 140.0 + 6.0 * envelope)

    zones = [
        # (lo, hi, brightness, opacity)
        (0.50, 0.608, 0.80, 0.62),   # C
        (0.608, 0.745, 1.00, 0.96),  # B
        (0.745, 0.792, 0.45, 0.16),  # Cassini Division
        (0.792, 0.958, 0.88, 0.90),  # A
        (0.958, 1.062, 0.72, 0.52),  # F
    ]

    albedo = np.zeros((size, size, 3), dtype=np.float64)
    alpha = np.zeros((size, size), dtype=np.float64)

    for lo, hi, brightness, opacity in zones:
        mask = (dist >= lo) & (dist < hi)
        if not np.any(mask):
            continue
        ring_alpha = np.clip(opacity * striation * envelope, 0.0, 1.0)
        ring_brightness = brightness * (0.72 + 0.28 * envelope) * striation
        albedo[mask] = np.stack([ring_brightness[mask],
                                 ring_brightness[mask] * 0.94,
                                 ring_brightness[mask] * 0.82], axis=-1)
        alpha[mask] = np.maximum(alpha[mask], ring_alpha[mask])

    return {'albedo': albedo, 'alpha': alpha, 'height': dist,
            'roughness': np.full((size, size), 0.62), 'normal_strength': 0.0}


# --- Per-body dispatch + public API -----------------------------------------

def _fields_for(kind, name):
    if kind == 'sun':
        return _sun_fields()
    if kind == 'planet':
        return _planet_fields(name)
    if kind == 'moon':
        return _moon_fields(name)
    if kind == 'ring':
        return _ring_fields()
    return None


def _fields_to_image(fields, variant):
    if variant == 'albedo':
        if 'alpha' in fields:
            alpha = np.clip(fields['alpha'], 0.0, 1.0)
            rgba = np.dstack([np.clip(fields['albedo'], 0.0, 1.0), alpha])
            return Image.fromarray(_rgb_to_uint8(rgba), mode='RGBA')
        return Image.fromarray(_rgb_to_uint8(fields['albedo']), mode='RGB')
    if variant == 'normal':
        strength = fields.get('normal_strength', 1.0)
        normal = _normal_map_from_height(fields['height'], strength)
        return Image.fromarray(_rgb_to_uint8(normal), mode='RGB')
    if variant == 'roughness':
        rough = np.clip(fields['roughness'], 0.0, 1.0)
        rgb = np.stack([rough, rough, rough], axis=-1)
        return Image.fromarray(_rgb_to_uint8(rgb), mode='RGB')
    return None


def cache_texture(filename, image):
    """Write a generated image to the cache directory and return the path."""
    cache_dir = _ensure_cache_dir()
    path = os.path.join(cache_dir, filename)
    image.save(path)
    return path


def _is_enabled(filename):
    from simulations.solar_system.backend.models import (
        get_enabled_moons,
        get_enabled_planets,
    )
    if filename == 'saturn_ring.png':
        return 'saturn' in get_enabled_planets()
    kind, name, variant = _parse_filename(filename)
    if kind == 'sun':
        return True
    if kind == 'planet':
        return name in get_enabled_planets()
    if kind == 'moon':
        return name in {m for moons in get_enabled_moons().values() for m in moons}
    return False


def _generate_and_cache(filename):
    if not _is_enabled(filename):
        return None
    if filename == 'sun.png':
        img = _generate_body_image('sun', 'sun', 'albedo')
    elif filename == 'sun_normal.png':
        img = _generate_body_image('sun', 'sun', 'normal')
    elif filename == 'sun_roughness.png':
        img = _generate_body_image('sun', 'sun', 'roughness')
    elif filename == 'saturn_ring.png':
        img = _generate_body_image('ring', 'saturn_ring', 'albedo')
    else:
        kind, name, variant = _parse_filename(filename)
        if kind is None:
            return None
        img = _generate_body_image(kind, name, variant)
    if img is None:
        return None
    cache_texture(filename, img)
    return img


def _generate_body_image(kind, name, variant):
    fields = _fields_for(kind, name)
    if fields is None:
        return None
    return _fields_to_image(fields, variant)


def _parse_filename(filename):
    if not filename.endswith('.png'):
        return None, None, None
    stem = filename[:-4]
    if stem.startswith('planet_'):
        suffix = 'albedo'
        body = stem[len('planet_'):]
        for tail in ('_normal', '_roughness'):
            if body.endswith(tail):
                name = body[:-len(tail)]
                variant = tail[1:]
                return 'planet', name, variant
        return 'planet', body, 'albedo'
    if stem.startswith('moon_'):
        body = stem[len('moon_'):]
        for tail in ('_normal', '_roughness'):
            if body.endswith(tail):
                name = body[:-len(tail)]
                variant = tail[1:]
                return 'moon', name, variant
        return 'moon', body, 'albedo'
    if stem in ('sun', 'sun_normal', 'sun_roughness'):
        return 'sun', 'sun', {'sun': 'albedo', 'sun_normal': 'normal', 'sun_roughness': 'roughness'}[stem]
    if stem == 'saturn_ring':
        return 'ring', 'saturn_ring', 'albedo'
    return None, None, None


def generate_sun_texture(server=True):
    """Generate/cache the Sun albedo texture."""
    return get_cached_texture('sun.png')


def generate_planet_texture(name, server=True):
    from simulations.solar_system.backend.models import get_enabled_planets
    if name not in get_enabled_planets():
        return None
    return get_cached_texture(f'planet_{name}.png')


def generate_moon_texture(name, server=True):
    from simulations.solar_system.backend.models import get_enabled_moons
    enabled = {moon for moons in get_enabled_moons().values() for moon in moons}
    if name not in enabled:
        return None
    return get_cached_texture(f'moon_{name}.png')


def generate_ring_texture(server=True):
    from simulations.solar_system.backend.models import get_enabled_planets
    if 'saturn' not in get_enabled_planets():
        return None
    return get_cached_texture('saturn_ring.png')


def expected_texture_files():
    """Config-driven list of every generated texture the current profile needs."""
    from simulations.solar_system.backend.models import (
        get_enabled_moons,
        get_enabled_planets,
    )
    files = ['sun.png', 'sun_normal.png', 'sun_roughness.png']
    planets = get_enabled_planets()
    for name in planets:
        files.append(f'planet_{name}.png')
        files.append(f'planet_{name}_normal.png')
        files.append(f'planet_{name}_roughness.png')
    if 'saturn' in planets:
        files.append('saturn_ring.png')
    for moons in get_enabled_moons().values():
        for name in moons:
            files.append(f'moon_{name}.png')
            files.append(f'moon_{name}_normal.png')
            files.append(f'moon_{name}_roughness.png')
    return files


def textures_present():
    """True when every expected texture is cached in the current profile."""
    cache_dir = _ensure_cache_dir()
    return all(os.path.isfile(os.path.join(cache_dir, f)) for f in expected_texture_files())


def get_cached_texture(filename):
    """Return a PIL Image for a cached (or generated) texture, else None."""
    cache_dir = _ensure_cache_dir()
    path = os.path.join(cache_dir, filename)
    if os.path.isfile(path):
        with Image.open(path) as img:
            return img.copy()
    img = _generate_and_cache(filename)
    return img


def generate_all_textures():
    """Generate any missing expected textures; returns {filename: filepath}."""
    cache_dir = _ensure_cache_dir()
    result = {}
    for filename in expected_texture_files():
        path = os.path.join(cache_dir, filename)
        if not os.path.isfile(path):
            img = _generate_and_cache(filename)
            if img is None:
                continue
        result[filename] = path
    return result


if __name__ == '__main__':
    generate_all_textures()
