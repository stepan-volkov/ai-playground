"""Map preset validation tests."""

import math

import pytest

from simulations.biodefense.backend.maps import (DEFAULT_MAP_ID, GRID_SIZE,
                                                 MAP_PRESETS, get_map,
                                                 list_map_ids)


def test_presets_present():
    assert set(MAP_PRESETS) == {
        "outpost-perimeter",
        "twin-chokepoints",
        "containment-crossroads",
        "test_arena",
    }
    assert DEFAULT_MAP_ID in MAP_PRESETS


def test_list_map_ids_matches_keys():
    assert set(list_map_ids()) == set(MAP_PRESETS)


def test_get_map_returns_preset():
    assert get_map(DEFAULT_MAP_ID).id == DEFAULT_MAP_ID


def test_unknown_map_raises():
    with pytest.raises(KeyError):
        get_map("does-not-exist")


@pytest.mark.parametrize("preset_id", list(MAP_PRESETS))
def test_map_layout_contracts(preset_id):
    preset = MAP_PRESETS[preset_id]
    size = preset.grid_size
    assert size == GRID_SIZE

    blocked = preset.blocked_tiles()
    cx, cy = preset.core_pos
    assert (cx, cy) not in blocked
    assert preset.is_walkable(cx, cy)

    # Spawn zones must touch the perimeter band.
    for zone in preset.spawn_zones:
        touches = (
            zone.x == 0 or zone.y == 0
            or zone.x + zone.w == size or zone.y + zone.h == size
        )
        assert touches

    # Deposits: never in obstacle/core; >= 1 near (inside core vision),
    # >= 1 far (hidden in dark patch).
    obstacle_tiles = blocked
    near = []
    far = []
    for d in preset.gold_deposits:
        assert (d.x, d.y) not in obstacle_tiles
        assert (d.x, d.y) != (cx, cy)
        dist = math.dist((d.x, d.y), (cx, cy))
        (near if dist <= 8.0 else far).append(d)
    assert near, "map needs at least one deposit in core vision"
    assert far, "map needs at least one far deposit"

    # Waves: ordered and unique.
    numbers = [w.wave_number for w in preset.waves]
    assert numbers == sorted(numbers)
    assert len(set(numbers)) == len(numbers)
    total = 0
    for wave in preset.waves:
        assert wave.spawns  # at least one group
        total += wave.total_count()
    assert total > 0


def test_all_presets_have_props():
    for preset_id, preset in MAP_PRESETS.items():
        assert preset.props, f"{preset_id} must ship prop scenery"


@pytest.mark.parametrize("preset_id", list(MAP_PRESETS))
def test_props_are_valid_and_consistent(preset_id):
    preset = MAP_PRESETS[preset_id]
    size = preset.grid_size
    seen_tiles = set()
    obstacle_tiles = {
        (ox + dx, oy + dy)
        for oy, ox, w, h in ((o.y, o.x, o.w, o.h) for o in preset.obstacles)
        for dy in range(h)
        for dx in range(w)
    }
    core_xy = tuple(preset.core_pos)
    deposit_tiles = {(d.x, d.y) for d in preset.gold_deposits}

    for prop in preset.props:
        # tile inside grid, unique, not on obstacle/deposit/core
        assert 0 <= prop.x < size
        assert 0 <= prop.y < size
        tile = (prop.x, prop.y)
        assert tile not in seen_tiles, (
            f"{preset_id}: duplicate prop tile {tile}")
        seen_tiles.add(tile)
        assert tile not in obstacle_tiles
        assert tile not in deposit_tiles
        assert tile != core_xy
        # blocking props must be part of the blocked set
        if prop.blocking:
            assert tile in preset.blocked_tiles()
        assert prop.glb_key == f"prop_{prop.prop_type}"
        # rotation_y is radians; recorded values are small, sane angles
        assert abs(prop.rotation_y) <= 2 * math.pi


@pytest.mark.parametrize("preset_id", list(MAP_PRESETS))
def test_presets_have_house_and_wall_props(preset_id):
    preset = MAP_PRESETS[preset_id]
    props = preset.props
    types = {p.prop_type for p in props}
    assert "wall" in types, (
        f"{preset_id}: expected at least one ruined-wall prop")
    assert "house" in types, (
        f"{preset_id}: expected at least one ruined-house prop")
    assert len(props) >= 5, f"{preset_id}: expected >= 5 props"


def test_test_arena_has_showcase_props():
    preset = get_map("test_arena")
    types = {p.prop_type for p in preset.props}
    # showcase chokepoints: wall + car + tree + house + debris
    assert {"wall", "car", "tree", "house", "debris"} <= types
    assert len(preset.props) >= 5
