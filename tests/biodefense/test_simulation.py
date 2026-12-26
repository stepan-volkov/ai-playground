"""Engine tests: actions, waves, gold, combat, snapshots."""

import base64
import math
import os
import tempfile

import pytest

from server.app import app
from server.routes.biodefense import biodefense_bp
from simulations.biodefense.backend.config import CORE_UPGRADES
from simulations.biodefense.backend.maps import MAP_PRESETS, get_map
from simulations.biodefense.backend.models import ActionRequest, Zombie
from simulations.biodefense.backend.simulation import (BiodefenseSimulation,
                                                       biodefense_sim)


@pytest.fixture
def sim():
    fresh = BiodefenseSimulation()
    fresh.reset()
    return fresh


def _req(**kwargs):
    return ActionRequest.model_validate(kwargs)


def test_initial_state(sim):
    assert sim.phase == "playing"
    assert sim.gold == float(get_map(sim.map_id).starting_gold)
    assert sim.core.hp == float(CORE_UPGRADES[0].max_hp)
    assert sim.wave.status == "countdown"
    assert sim.tick == 0


def test_place_building_deducts_gold(sim):
    result = sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    assert result["placed"] is True
    assert sim.gold < float(get_map(sim.map_id).starting_gold)
    assert sim.buildings[0].type == "Barricade"


def test_place_building_rejected_on_unrevealed_tile(sim):
    with pytest.raises(ValueError):
        sim.action(_req(
            action="place_building",
            tile_x=60, tile_y=60, building_type="Barricade",
        ))


def test_place_building_rejected_on_obstacle(sim):
    # Outpost obstacle rect (24,26) spans (24-29, 26).
    with pytest.raises(ValueError):
        sim.action(_req(
            action="place_building",
            tile_x=25, tile_y=26, building_type="Barricade",
        ))


def test_place_building_requires_funds(sim):
    sim.gold = 1.0
    with pytest.raises(ValueError):
        sim.action(_req(
            action="place_building",
            tile_x=32, tile_y=28, building_type="PulseCannon",
        ))


def test_gold_extractor_requires_deposit_tile(sim):
    with pytest.raises(ValueError):
        sim.action(_req(
            action="place_building",
            tile_x=32, tile_y=28, building_type="GoldExtractor",
        ))
    result = sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=25, building_type="GoldExtractor",
    ))
    assert result["placed"] is True


def test_fog_mask_is_full_grid(sim):
    state = sim.state_dict()
    mask_bytes = base64.b64decode(state["fog_mask_base64"])
    assert len(mask_bytes) == sim.map.grid_size * sim.map.grid_size
    assert state["fog_version"] >= 1


def test_place_invalidates_fog_and_bumps_version(sim):
    first = sim.state_dict()
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    second = sim.state_dict()
    assert second["fog_version"] > first["fog_version"]


def test_upgrade_building(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    building_id = sim.buildings[0].id
    result = sim.action(_req(
        action="upgrade_building", building_id=building_id,
    ))
    assert result["level"] == 2
    b = sim.buildings[0]
    assert b.level == 2
    assert b.hp == b.max_hp
    assert b.invested == 40 + 80


def test_upgrade_building_max_tier_rejected(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    building_id = sim.buildings[0].id
    sim.gold = 1e5
    sim.action(_req(action="upgrade_building", building_id=building_id))
    sim.action(_req(action="upgrade_building", building_id=building_id))
    with pytest.raises(ValueError):
        sim.action(_req(action="upgrade_building", building_id=building_id))


def test_upgrade_core(sim):
    result = sim.action(_req(action="upgrade_core"))
    assert result["level"] == 2
    assert sim.core.level == 2
    assert sim.gold == pytest.approx(
        float(get_map(sim.map_id).starting_gold) - 200.0
    )


def test_sell_building_refunds_50_percent(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    building_id = sim.buildings[0].id
    beginning_gold = sim.gold
    result = sim.action(_req(action="sell_building", building_id=building_id))
    assert result["refund"] == math.floor(0.5 * 40)
    assert sim.gold == pytest.approx(beginning_gold + result["refund"])
    assert sim.buildings == []


def test_set_speed_validation(sim):
    result = sim.action(_req(action="set_speed", speed=2.0))
    assert result["speed"] == 2.0
    with pytest.raises(ValueError):
        sim.action(_req(action="set_speed", speed=999.0))
    with pytest.raises(ValueError):
        sim.action(_req(action="set_speed"))


def test_trigger_wave_starts_countdown(sim):
    result = sim.action(_req(action="trigger_wave"))
    assert result["triggered"] is True
    assert sim.wave.status == "countdown"


def test_trigger_wave_rejected_when_active(sim):
    sim.action(_req(action="trigger_wave"))
    sim.step(0.5)  # countdown -> active
    assert sim.wave.status == "active"
    with pytest.raises(ValueError):
        sim.action(_req(action="trigger_wave"))


def test_select_map_switches_and_resets(sim):
    result = sim.action(_req(action="select_map", map_id="twin-chokepoints"))
    assert result["map_id"] == "twin-chokepoints"
    assert sim.map_id == "twin-chokepoints"
    assert sim.tick == 0


def test_select_unknown_map_rejected(sim):
    with pytest.raises(ValueError):
        sim.action(_req(action="select_map", map_id="nope"))


def test_action_reset(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    sim.step(1.0)
    result = sim.action(_req(action="reset"))
    assert result["reset"] is True
    assert sim.buildings == []
    assert sim.tick == 0


def test_unknown_action_rejected(sim):
    with pytest.raises(ValueError):
        sim.action(_req(action="definitely-not-an-action"))


def test_step_advances_time_and_gold(sim):
    # Core trickle: 0.5 gold/sec, whole floors only.
    sim.step(2.0)
    assert sim.tick >= 110  # 2.0 s at speed 1.0 -> ~120 ticks
    assert sim.gold > float(get_map(sim.map_id).starting_gold)


def test_wave_starts_and_spawns_zombies(sim):
    sim.step(4.5)  # initial countdown is 4.0 s
    assert sim.wave.status == "active"
    assert len(sim.zombies) >= 1


def test_zombie_bite_damages_core_and_defeat(sim):
    sim.core.hp = 5.0
    zombie = Zombie(
        id=1, type="shambler",
        x=32.2, y=32.5, vx=0.0, vy=0.0,
        hp=60.0, max_hp=60.0,
    )
    sim.zombies = [zombie]
    sim._accumulator = 1.0  # force tick
    sim.step(0.0)
    assert sim.core.hp <= 0.0
    assert sim.phase == "defeat"


def test_terminal_phase_freezes_world(sim):
    sim.phase = "victory"
    sim.tick = 5
    sim.step(0.5)
    assert sim.tick == 5  # no time advanced in terminal phase


def test_victory_freeze_is_genuine(sim):
    # After phase flips to victory, further steps are no-ops.
    sim.reset()
    sim.phase = "defeat"
    before = sim.sim_time
    sim.step(0.5)
    assert sim.sim_time == before


def test_snapshot_export_import_round_trip(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    sim.step(1.0)
    snapshot = sim.export_snapshot()

    restored = BiodefenseSimulation()
    restored.import_snapshot(snapshot)
    assert restored.gold == pytest.approx(sim.gold)
    assert restored.tick == sim.tick
    assert restored.map_id == sim.map_id
    assert restored.buildings[0].id == sim.buildings[0].id
    assert restored.buildings[0].type == "Barricade"


def test_import_rejects_bad_version(sim):
    snapshot = sim.export_snapshot()
    snapshot["version"] = 99
    with pytest.raises(ValueError):
        sim.import_snapshot(snapshot)


def test_import_rejects_malformed(sim):
    with pytest.raises(Exception):
        sim.import_snapshot({"bogus": True})


def test_conflicting_places_blocked(sim):
    sim.action(_req(
        action="place_building",
        tile_x=32, tile_y=28, building_type="Barricade",
    ))
    with pytest.raises(ValueError):
        sim.action(_req(
            action="place_building",
            tile_x=32, tile_y=28, building_type="LaserTurret",
        ))

# ---------------------------------------------------------------------------
# Phase 4: comprehensice coverage
# ---------------------------------------------------------------------------


def test_all_map_presets_reveal_deposit_at_tick_zero():
    """Every map preset must have >=1 deposit in the initial core vision."""
    for map_id, preset in MAP_PRESETS.items():
        fresh = BiodefenseSimulation(map_id)
        fresh.reset()
        revealed = [
            d for d in preset.gold_deposits
            if fresh.is_revealed(d.x, d.y)
        ]
        assert revealed, f"{map_id} has no revealed deposit at tick 0"
        assert len(revealed) >= 1


def test_tick_rate_is_60hz(sim):
    """One second of game time advances ~60 ticks at speed 1.0."""
    sim.step(1.0)
    assert 58 <= sim.tick <= 60


def test_gold_extraction_from_revealed_deposit(sim):
    """A GoldExtractor on the revealed deposit generates income later."""
    result = sim.action(_req(
        action="place_building", tile_x=32, tile_y=25,
        building_type="GoldExtractor",
    ))
    assert result["placed"] is True
    placed_gold = sim.gold
    sim.step(2.0)
    # Extractor tier 1 (1.0/sec) + core trickle (0.5/sec) -> ~3 whole gold.
    assert sim.gold >= placed_gold + 2.0


def test_edge_of_darkness_placement_window():
    """Tiles just inside the vision circle are placeable; outside is not."""
    fresh = BiodefenseSimulation()
    fresh.reset()
    core_x, core_y = fresh.core.x, fresh.core.y
    near = None
    far = None
    for dy in range(-10, 11):
        for dx in range(-10, 11):
            if near and far:
                break
            tx, ty = core_x + dx, core_y + dy
            if not fresh.map.is_walkable(tx, ty):
                continue
            d = ((tx - (core_x + 0.5)) ** 2
                 + (ty - (core_y + 0.5)) ** 2) ** 0.5
            if near is None and 6.5 < d <= 8.0:
                near = (tx, ty)
            if far is None and d > 9.0:
                far = (tx, ty)
        if near and far:
            break
    assert near is not None, "test setup failed: no edge tile found"
    assert far is not None, "test setup failed: no dark tile found"
    assert fresh.is_revealed(*near)
    assert not fresh.is_revealed(*far)
    result = fresh.action(_req(
        action="place_building", tile_x=near[0], tile_y=near[1],
        building_type="Barricade",
    ))
    assert result["placed"] is True
    with pytest.raises(ValueError):
        fresh.action(_req(
            action="place_building", tile_x=far[0], tile_y=far[1],
            building_type="Barricade",
        ))


def test_tower_vision_pushback_outweighs_combat_towers():
    """RadarBeacon reveals a wider radius than any combat tower."""
    fresh_radar = BiodefenseSimulation()
    fresh_radar.reset()
    fresh_radar.action(_req(
        action="place_building", tile_x=32, tile_y=26,
        building_type="RadarBeacon",
    ))
    radar_revealed = sum(
        1 for i in range(64) for j in range(64)
        if fresh_radar.is_revealed(i, j)
    )

    fresh_laser = BiodefenseSimulation()
    fresh_laser.reset()
    fresh_laser.action(_req(
        action="place_building", tile_x=32, tile_y=26,
        building_type="LaserTurret",
    ))
    laser_revealed = sum(
        1 for i in range(64) for j in range(64)
        if fresh_laser.is_revealed(i, j)
    )

    assert radar_revealed > laser_revealed


def test_crowd_separation_pushes_close_pair_apart():
    fresh = BiodefenseSimulation()
    fresh.reset()
    z1 = Zombie(id=1, type="shambler", x=20.0, y=30.0, vx=0, vy=0,
                hp=60.0, max_hp=60.0)
    z2 = Zombie(id=2, type="shambler", x=20.2, y=30.0, vx=0, vy=0,
                hp=60.0, max_hp=60.0)
    fresh.zombies = [z1, z2]
    d0 = math.hypot(z1.x - z2.x, z1.y - z2.y)
    fresh.step(0.5)
    d1 = math.hypot(z1.x - z2.x, z1.y - z2.y)
    assert d1 > d0


def test_anti_walling_zombie_attacks_wall():
    """A fully-walled-off zombie must melee the wall (structure damage)."""
    fresh = BiodefenseSimulation()
    fresh.reset()
    fresh.gold = 1e5
    core_x, core_y = 32, 32
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            fresh.action(_req(
                action="place_building", tile_x=core_x + dx,
                tile_y=core_y + dy, building_type="Barricade",
            ))
    zombie = Zombie(id=1, type="shambler", x=core_x + 0.5, y=core_y - 3.5,
                    vx=0, vy=0, hp=200.0, max_hp=200.0)
    fresh.zombies = [zombie]
    fresh.step(5.0)
    damaged = [b for b in fresh.buildings if b.hp < b.max_hp]
    assert damaged, "zombie should have damaged the wall"


def test_strongest_then_nearest_targeting(sim):
    """Turret prefers the strongest zombie (not the nearest weak one)."""
    sim.action(_req(
        action="place_building", tile_x=32, tile_y=28,
        building_type="LaserTurret",
    ))
    weak = Zombie(id=1, type="runner", x=28.5, y=28.5, vx=0, vy=0,
                  hp=20.0, max_hp=20.0)
    strong = Zombie(id=2, type="brute", x=31.5, y=30.5, vx=0, vy=0,
                    hp=100.0, max_hp=100.0)
    sim.zombies = [weak, strong]
    sim.step(0.1)
    assert strong.hp < 100.0
    assert weak.hp == 20.0


def test_passive_auto_repair_after_delay(sim):
    sim.action(_req(
        action="place_building", tile_x=32, tile_y=28,
        building_type="Barricade",
    ))
    building = sim.buildings[0]
    building.hp = 250.0
    building.last_damaged_tick = sim.tick - 130  # long out of combat
    sim.step(1.0)
    # 2-second repair delay elapsed -> repair kicks in (0.5/sec tier 1).
    assert building.hp > 250.0


def test_upgrade_to_max_tier_accepted(sim):
    sim.action(_req(
        action="place_building", tile_x=32, tile_y=28,
        building_type="LaserTurret",
    ))
    building_id = sim.buildings[0].id
    sim.gold = 1e5
    r1 = sim.action(_req(action="upgrade_building", building_id=building_id))
    assert r1["level"] == 2
    r2 = sim.action(_req(action="upgrade_building", building_id=building_id))
    assert r2["level"] == 3
    with pytest.raises(ValueError):
        sim.action(_req(action="upgrade_building", building_id=building_id))


def test_snapshot_round_trip_persists_paused_flag(sim):
    sim.action(_req(action="pause"))
    assert sim.paused is True
    snapshot = sim.export_snapshot()
    restored = BiodefenseSimulation()
    restored.import_snapshot(snapshot)
    assert restored.paused is True
    sim.action(_req(action="resume"))


def test_snapshot_round_trip_includes_phase(sim):
    sim.action(_req(action="trigger_wave"))
    sim.step(0.3)
    snapshot = sim.export_snapshot()
    restored = BiodefenseSimulation()
    restored.import_snapshot(snapshot)
    assert restored.map_id == sim.map_id
    assert restored.phase == sim.phase
    assert restored.gold == pytest.approx(sim.gold)
    assert restored.wave.status == sim.wave.status


def _register_biodefense_routes():
    if not any(getattr(b, "name", "") == "biodefense"
               for b in app.blueprints.values()):
        app.register_blueprint(biodefense_bp)


def test_flask_state_endpoint_shape():
    _register_biodefense_routes()
    with app.test_client() as client:
        resp = client.get("/biodefense/state")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "fog_mask_base64" in data
        assert "paused" in data
        assert "threat_markers" in data
        assert "events" in data


def test_flask_action_pause_resume_round_trip():
    _register_biodefense_routes()
    biodefense_sim.reset()
    with app.test_client() as client:
        resp = client.post("/biodefense/action", json={"action": "pause"})
        assert resp.status_code == 200
        assert resp.get_json()["result"]["paused"] is True
        resp = client.post("/biodefense/action", json={"action": "resume"})
        assert resp.status_code == 200
        assert resp.get_json()["result"]["paused"] is False


def test_flask_saves_round_trip():
    """End-to-end save/load through the Flask blueprint."""
    _register_biodefense_routes()
    biodefense_sim.reset()
    with tempfile.TemporaryDirectory() as tmp_dir:
        old = os.environ.get("BIODEFENSE_SAVES_DIR")
        os.environ["BIODEFENSE_SAVES_DIR"] = tmp_dir
        try:
            with app.test_client() as client:
                resp = client.post(
                    "/biodefense/saves",
                    json={"op": "save", "slot_id": "e2e"},
                )
                assert resp.status_code == 200
                resp = client.get("/biodefense/saves")
                ids = [s["slot_id"] for s in resp.get_json()["saves"]]
                assert "e2e" in ids
                resp = client.post(
                    "/biodefense/saves",
                    json={"op": "load", "slot_id": "e2e"},
                )
                assert resp.status_code == 200
        finally:
            if old is None:
                os.environ.pop("BIODEFENSE_SAVES_DIR", None)
            else:
                os.environ["BIODEFENSE_SAVES_DIR"] = old


def test_test_arena_loads_and_allows_free_scaling():
    """test_arena: infinite-gold sandbox that loads and scales freely."""
    fresh = BiodefenseSimulation(map_id="test_arena")
    assert fresh.map_id == "test_arena"
    assert fresh.map.name == "Sandbox Test Arena"
    assert fresh.gold == 999999.0
    assert fresh.phase == "playing"
    assert fresh.core.x == 32 and fresh.core.y == 32

    # Generous starting lit area: the initial reveal covers the seeded
    # near deposit and the tiles around the CommandCore.
    assert fresh.is_revealed(32, 28)
    assert fresh.map.deposit_at(32, 27) is not None
    assert fresh.is_revealed(32, 27)

    # The lit area leaves edge tiles dark.
    assert not fresh.is_revealed(2, 2)
    assert not fresh.is_revealed(58, 55)

    # Open lanes: corners are obstacle-blocked, cardinal directions are clear.
    assert not fresh.map.is_walkable(6, 6)
    assert fresh.map.is_walkable(32, 4)
    assert fresh.map.is_walkable(4, 32)

    # Placing and upgrading a turret is unlimited by gold.
    placed = fresh.action(_req(
        action="place_building", tile_x=35, tile_y=32,
        building_type="LaserTurret",
    ))
    assert placed["placed"] is True
    assert fresh.gold < 999999.0
    turret_id = fresh.buildings[0].id
    fresh.action(_req(action="upgrade_building", building_id=turret_id))
    fresh.action(_req(action="upgrade_building", building_id=turret_id))
    b = fresh.buildings[0]
    assert b.level == 3
    assert b.invested == 90 + 160 + 280

    # Upgrading the core to max tier is also unlimited.
    fresh.action(_req(action="upgrade_core"))
    fresh.action(_req(action="upgrade_core"))
    assert fresh.core.level == 3
    assert fresh.gold == 999999.0 - 90.0 - 160.0 - 280.0 - 200.0 - 450.0

    # Repeatable mixed test waves triggerable via Next Wave.
    trig = fresh.action(_req(action="trigger_wave"))
    assert trig["triggered"] is True
    assert fresh.wave.status == "countdown"
