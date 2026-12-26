"""Static-definition validation tests (import-time + curated balance)."""

from simulations.biodefense.backend.config import (BUILDING_DEFS,
                                                   CORE_UPGRADE_LEVELS,
                                                   CORE_UPGRADES, ZOMBIE_TYPES)


def test_zombie_type_keys_exact():
    assert set(ZOMBIE_TYPES) == {"shambler", "runner", "brute", "spitter"}


def test_zombie_fields_complete_and_positive():
    for z in ZOMBIE_TYPES.values():
        assert z.hp > 0
        assert z.speed > 0.0
        assert z.scale > 0.0
        assert z.tint.startswith("#")
        assert z.glb_key


def test_building_def_keys_exact():
    assert set(BUILDING_DEFS) == {
        "Barricade", "RadarBeacon", "GoldExtractor",
        "LaserTurret", "PulseCannon",
    }


def test_each_building_has_tiers_1_to_3():
    for d in BUILDING_DEFS.values():
        assert set(d.tiers) == {1, 2, 3}
        for level, tier in d.tiers.items():
            assert tier.level == level
            assert tier.cost > 0
            assert tier.max_hp > 0


def test_radar_beacon_vision_is_2_5_to_3_x_turret_average():
    laser = BUILDING_DEFS["LaserTurret"]
    pulse = BUILDING_DEFS["PulseCannon"]
    radar = BUILDING_DEFS["RadarBeacon"]
    for level in (1, 2, 3):
        turret_avg = (laser.tier(level).vision_radius
                      + pulse.tier(level).vision_radius) / 2.0
        ratio = radar.tier(level).vision_radius / turret_avg
        assert 2.5 <= ratio <= 3.0


def test_non_turret_buildings_do_not_attack():
    for name in ("RadarBeacon", "Barricade", "GoldExtractor"):
        for tier in BUILDING_DEFS[name].tiers.values():
            assert tier.attack_range == 0.0
            assert tier.damage == 0.0


def test_core_upgrades_ordered_and_scaling():
    assert CORE_UPGRADE_LEVELS == {1, 2, 3}
    by_level = {t.level: t for t in CORE_UPGRADES}
    levels = sorted(by_level)
    assert levels == [1, 2, 3]
    vis = [by_level[i].vision_radius for i in levels]
    hp = [by_level[i].max_hp for i in levels]
    gold = [by_level[i].gold_per_sec for i in levels]
    assert vis == sorted(vis)
    assert hp == sorted(hp)
    assert gold == sorted(gold)
    assert by_level[1].cost == 0
