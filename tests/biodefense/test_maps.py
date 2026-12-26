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
