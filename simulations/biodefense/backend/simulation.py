"""Pure-Python 60 Hz biodefense engine.

ZERO Flask imports. All state lives inside one :class:`BiodefenseSimulation`
instance, so tests can build fresh instances without touching global state.
The module-level ``biodefense_sim`` singleton is used by the HTTP routes.

Each SIM tick (60 Hz) in order: wave director -> gold tick -> turrets ->
zombies -> repair. Terminal phases (victory / defeat) freeze the world.
"""

from __future__ import annotations

import base64
import math
import threading
import time

import numpy as np

from simulations.biodefense.backend.config import (BUILDING_DEFS,
                                                   CORE_UPGRADES, ZOMBIE_TYPES)
from simulations.biodefense.backend.maps import (DEFAULT_MAP_ID, get_map,
                                                 list_map_ids)
from simulations.biodefense.backend.models import (ActionRequest, Building,
                                                   CombatEvent, CommandCore,
                                                   GameConfigResponse,
                                                   SaveGameSnapshot,
                                                   ThreatMarker, WaveState,
                                                   Zombie)
from simulations.biodefense.backend.pathfinding import (Pathfinder,
                                                        crowd_separation)

TICK_RATE = 60
TICK_SECONDS = 1.0 / TICK_RATE
MIN_SPEED = 0.25
MAX_SPEED = 2.0
DEFAULT_SPEED = 1.0
GAME_VERSION = 1
REPAIR_DELAY_SEC = 2.0
BITE_INTERVAL_SEC = 1.0
ZOMBIE_ATTACK_RANGE = 1.35
MAX_EVENTS = 25
# Keep CombatEvents in the /state payload briefly enough for a ~20 Hz client
# poll (50 ms) to receive every shot: 15 ticks = 0.25 s at 60 Hz.
EVENT_RETENTION_TICKS = 15

_REPAIR_TICKS = int(REPAIR_DELAY_SEC * TICK_RATE)


def _building_tile_distance(x0: float, y0: float, b: Building) -> float:
    return math.hypot(x0 - (b.x + 0.5), y0 - (b.y + 0.5))


class BiodefenseSimulation:
    """Authoritative biodefense state and fixed-timestep rules."""

    def __init__(self, map_id: str = DEFAULT_MAP_ID):
        self._load_map(map_id)

    # -- setup

    def _load_map(self, map_id: str) -> None:
        map_preset = get_map(map_id)
        core_level = CORE_UPGRADES[0]
        self.map = map_preset
        self.map_id = map_preset.id
        self.tick = 0
        self.sim_time = 0.0
        self.phase = "playing"
        self.speed = DEFAULT_SPEED
        self.gold = float(map_preset.starting_gold)
        self.core = CommandCore(
            x=map_preset.core_pos[0],
            y=map_preset.core_pos[1],
            hp=float(core_level.max_hp),
            max_hp=core_level.max_hp,
            level=1,
            vision_radius=core_level.vision_radius,
            gold_per_sec=core_level.gold_per_sec,
            last_damaged_tick=-1_000_000,
        )
        self.buildings: list[Building] = []
        self.zombies: list[Zombie] = []
        self.wave = WaveState(
            current_wave=0,
            status="countdown",
            countdown=float(map_preset.waves[0].delay_sec),
        )
        self.fog_version = 0
        self._events: list[CombatEvent] = []
        if not hasattr(self, '_next_event_id'):
            self._next_event_id = 1
        self._next_building_id = 1
        self._next_zombie_id = 1
        self._spawn_index = 0
        self._zombie_paths: dict[int, list[tuple[int, int]]] = {}
        self._core_gold_accum = 0.0
        self._pathfinder = Pathfinder(self.map.grid_size)
        self._revealed_hash: bytes | None = None
        self._fog_mask_cache = ""
        self._accumulator = 0.0
        self.paused = False

    def reset(self) -> None:
        self._load_map(self.map_id)

    def load_map(self, map_id: str) -> dict:
        if map_id not in list_map_ids():
            raise ValueError(f"Unknown map_id: {map_id}")
        self._load_map(map_id)
        return {"map_id": map_id}

    # -- fog of war

    def _fog_sources(self) -> list[tuple[float, float, float]]:
        sources = [
            (self.core.x + 0.5, self.core.y + 0.5, self.core.vision_radius)
        ]
        for b in self.buildings:
            tier = BUILDING_DEFS[b.type].tier(b.level)
            if tier.vision_radius > 0.0:
                sources.append((b.x + 0.5, b.y + 0.5, tier.vision_radius))
        return sources

    def _revealed_grid(self) -> np.ndarray:
        size = self.map.grid_size
        revealed = np.zeros((size, size), dtype=bool)
        yy, xx = np.meshgrid(np.arange(size), np.arange(size), indexing="ij")
        for sx, sy, radius in self._fog_sources():
            dist = np.sqrt((xx - sx) ** 2 + (yy - sy) ** 2)
            revealed |= dist <= radius
        return revealed

    def _fog_snapshot(self) -> tuple[str, int]:
        revealed = self._revealed_grid()
        content = revealed.tobytes()
        if self._revealed_hash != content:
            self._revealed_hash = content
            self.fog_version += 1
            self._fog_mask_cache = base64.b64encode(
                revealed.astype(np.uint8).tobytes()
            ).decode()
        return self._fog_mask_cache, self.fog_version

    def is_revealed(self, x: int, y: int) -> bool:
        if not (0 <= x < self.map.grid_size and 0 <= y < self.map.grid_size):
            return False
        return bool(self._revealed_grid()[y, x])

    # -- events / markers

    def _fresh_events(self) -> list[CombatEvent]:
        """Events retained in the /state payload: the just-emitted window."""
        cutoff = self.tick - EVENT_RETENTION_TICKS
        return [e for e in self._events if e.tick >= cutoff]

    def _emit(self, event: CombatEvent) -> None:
        # Monotonic id lets the client deduplicate the retained window of
        # events across polls (each event would otherwise repeat for up to
        # EVENT_RETENTION_TICKS / 60 s).
        event.id = self._next_event_id
        self._next_event_id += 1
        self._events.append(event)
        cutoff = self.tick - EVENT_RETENTION_TICKS
        self._events = [e for e in self._events if e.tick >= cutoff]
        if len(self._events) > MAX_EVENTS:
            del self._events[: len(self._events) - MAX_EVENTS]

    def _current_wave_spec(self):
        number = self.wave.current_wave
        if number < 1:
            return None
        for wave in self.map.waves:
            if wave.wave_number == number:
                return wave
        return None

    def _threat_markers(self) -> list[ThreatMarker]:
        if self.phase != "playing":
            return []
        if self.wave.status == "active":
            wave_number = self.wave.current_wave
        elif self.wave.status == "countdown":
            idx = self.wave.current_wave  # next wave, 0-based
            wave_number = (
                self.map.waves[idx].wave_number
                if 0 <= idx < len(self.map.waves) else 0
            )
        else:
            return []
        spec = self._current_wave_spec()
        zone_ids = {spec.spawn_zone} if (spec and spec.spawn_zone) else None
        markers: list[ThreatMarker] = []
        for zone in self.map.spawn_zones:
            if zone_ids is not None and zone.id not in zone_ids:
                continue
            markers.append(
                ThreatMarker(
                    x=zone.x + zone.w // 2,
                    y=zone.y + zone.h // 2,
                    wave=wave_number,
                    direction=zone.id,
                )
            )
        return markers

    # -- waves

    def _wave_tick(self) -> None:
        if self.phase != "playing":
            return
        if self.wave.status == "countdown":
            self.wave.countdown -= TICK_SECONDS
            if self.wave.countdown > 0.0:
                return
            idx = self.wave.current_wave  # next wave's 0-based index
            next_spec = (
                self.map.waves[idx] if 0 <= idx < len(self.map.waves) else None
            )
            if next_spec is None:
                self.wave.status = "idle"
                self.wave.countdown = 0.0
                self.phase = "victory"
                return
            self.wave.current_wave = next_spec.wave_number
            self.wave.status = "active"
            self.wave.active_group_index = 0
            self.wave.spawned_in_group = 0
            self.wave.pending_spawns = next_spec.total_count()
            self.wave.spawn_timer = 0.0
        elif self.wave.status == "active":
            spec = self._current_wave_spec()
            if spec is None:
                self.wave.status = "idle"
                return
            groups = spec.spawns
            if self.wave.active_group_index < len(groups):
                group = groups[self.wave.active_group_index]
                if self.wave.spawned_in_group < group.count:
                    self.wave.spawn_timer -= TICK_SECONDS
                    if self.wave.spawn_timer <= 0.0:
                        self._spawn_zombie(group)
                        self.wave.spawned_in_group += 1
                        self.wave.pending_spawns -= 1
                        self.wave.spawn_timer = group.interval_sec
                else:
                    self.wave.active_group_index += 1
                    self.wave.spawned_in_group = 0
                    self.wave.spawn_timer = 0.0
            total_waves = len(self.map.waves)
            if (
                self.wave.active_group_index >= len(groups)
                and self.wave.pending_spawns <= 0
                and not self.zombies
            ):
                if self.wave.current_wave >= total_waves:
                    self.wave.status = "cleared"
                    self.phase = "victory"
                else:
                    next_spec = self.map.waves[self.wave.current_wave]
                    self.wave.countdown = float(next_spec.delay_sec)
                    self.wave.status = "countdown"

    def _spawn_zombie(self, group) -> None:
        spec = self._current_wave_spec()
        if spec is not None and spec.spawn_zone is not None:
            zone = self.map.spawn_zone(spec.spawn_zone)
        else:
            zone = None
        if zone is None:
            zones = self.map.spawn_zones
            zone = zones[self._spawn_index % len(zones)]
        zone_tiles = zone.tiles()
        tx, ty = zone_tiles[self._spawn_index % len(zone_tiles)]
        self._spawn_index += 1
        zombie_type = ZOMBIE_TYPES[group.zombie_type]
        zombie = Zombie(
            id=self._next_zombie_id,
            type=group.zombie_type,
            x=tx + 0.5,
            y=ty + 0.5,
            vx=0.0,
            vy=0.0,
            hp=float(zombie_type.hp),
            max_hp=float(zombie_type.hp),
            hit_flash=0.0,
            attack_timer=0.0,
        )
        self._next_zombie_id += 1
        self.zombies.append(zombie)
        self._zombie_paths.pop(zombie.id, None)

    # -- combat

    def _turret_tick(self) -> None:
        for b in self.buildings:
            tier = BUILDING_DEFS[b.type].tier(b.level)
            if tier.attack_range <= 0.0 or tier.damage <= 0.0:
                continue
            aim_target = None
            best_key = None
            for z in self.zombies:
                dist = math.hypot(
                    z.x - (b.x + 0.5), z.y - (b.y + 0.5)
                )
                if dist > tier.attack_range:
                    continue
                # strongest first, then nearest
                key = (-z.hp, dist)
                if best_key is None or key < best_key:
                    best_key = key
                    aim_target = z
            if aim_target is None:
                b.cooldown = max(0.0, b.cooldown - TICK_SECONDS)
                continue
            b.aim_angle = math.atan2(
                aim_target.y - (b.y + 0.5),
                aim_target.x - (b.x + 0.5),
            )
            b.cooldown -= TICK_SECONDS
            if b.cooldown > 0.0:
                continue
            armor = ZOMBIE_TYPES[aim_target.type].armor
            damage = max(0.0, tier.damage - armor)
            aim_target.hp -= damage
            aim_target.hit_flash = 1.0
            self._emit(CombatEvent(
                tick=self.tick,
                event="hit",
                source_id=b.id,
                target_id=aim_target.id,
                target_type="zombie",
                damage=damage,
            ))
            b.cooldown = 1.0 / tier.fire_rate if tier.fire_rate > 0.0 else 0.0
            if aim_target.hp <= 0.0:
                self._kill_zombie(aim_target)

    def _kill_zombie(self, zombie: Zombie) -> None:
        if zombie not in self.zombies:
            return
        self.zombies.remove(zombie)
        self._zombie_paths.pop(zombie.id, None)
        bounty = ZOMBIE_TYPES[zombie.type].gold_bounty
        self.gold += float(bounty)
        self._emit(CombatEvent(
            tick=self.tick,
            event="kill",
            source_id=-1,
            target_id=zombie.id,
            target_type="zombie",
            damage=0.0,
            gold_gained=float(bounty),
        ))

    # -- melee

    def _building_at(self, x: int, y: int) -> Building | None:
        for b in self.buildings:
            if b.x == x and b.y == y:
                return b
        return None

    def _nearest_building_in_range(self, zombie: Zombie) -> Building | None:
        best = None
        best_dist = ZOMBIE_ATTACK_RANGE
        for b in self.buildings:
            dist = _building_tile_distance(zombie.x, zombie.y, b)
            if dist <= best_dist:
                best, best_dist = b, dist
        return best

    def _zombie_bite(self, zombie: Zombie) -> None:
        zombie_def = ZOMBIE_TYPES[zombie.type]
        target = self._nearest_building_in_range(zombie)
        if target is not None:
            target.hp -= zombie_def.structure_damage
            target.last_damaged_tick = self.tick
            self._emit(CombatEvent(
                tick=self.tick,
                event="structure_damaged",
                source_id=zombie.id,
                target_id=target.id,
                target_type="building",
                damage=zombie_def.structure_damage,
            ))
            if target.hp <= 0.0:
                self._destroy_building(target)
            return
        dist_core = math.hypot(
            zombie.x - (self.core.x + 0.5),
            zombie.y - (self.core.y + 0.5),
        )
        if dist_core <= ZOMBIE_ATTACK_RANGE:
            self.core.hp -= zombie_def.core_damage
            self.core.last_damaged_tick = self.tick
            self._emit(CombatEvent(
                tick=self.tick,
                event="core_damaged",
                source_id=zombie.id,
                target_id=self.core.id,
                target_type="core",
                damage=zombie_def.core_damage,
            ))
            if self.core.hp <= 0.0:
                self.core.hp = 0.0
                self.phase = "defeat"

    def _destroy_building(self, building: Building) -> None:
        if building in self.buildings:
            self.buildings.remove(building)
        self._pathfinder.invalidate_cache()
        self._zombie_paths.clear()

    # -- movement

    def _building_tiles(self) -> set[tuple[int, int]]:
        return {(b.x, b.y) for b in self.buildings}

    def _path_for(self, zombie: Zombie) -> list[tuple[int, int]]:
        cached = self._zombie_paths.get(zombie.id)
        if cached is not None:
            return cached
        start = (int(zombie.x), int(zombie.y))
        path = self._pathfinder.find_path(
            start,
            (self.core.x, self.core.y),
            self.map.blocked_tiles(),
            self._building_tiles(),
        )
        if path:
            idx = path.index(start) if start in path else 0
            path = path[idx:]
        self._zombie_paths[zombie.id] = path or []
        return self._zombie_paths[zombie.id]

    def _advance_path(self, zombie: Zombie) -> None:
        path = self._zombie_paths.get(zombie.id)
        if path:
            self._zombie_paths[zombie.id] = path[1:]

    def _check_melee(self, zombie: Zombie) -> None:
        """Bite the nearest building/core in range, if any."""
        self._zombie_bite(zombie)

    def _zombie_tick(self) -> None:
        if not self.zombies:
            return
        positions = np.array(
            [[z.x, z.y] for z in self.zombies], dtype=np.float64
        )
        separations = crowd_separation(
            positions, min_distance=1.1, strength=1.0
        )
        for index, zombie in enumerate(list(self.zombies)):
            if zombie not in self.zombies:
                continue
            zombie_def = ZOMBIE_TYPES[zombie.type]
            zombie.hit_flash = max(0.0, zombie.hit_flash - TICK_SECONDS * 4.0)
            zombie.attack_timer -= TICK_SECONDS
            if zombie.attack_timer <= 0.0:
                self._check_melee(zombie)
                zombie.attack_timer = BITE_INTERVAL_SEC
            if self.phase != "playing":
                continue
            path = self._path_for(zombie)
            if not path:
                continue
            current_tile = (int(zombie.x), int(zombie.y))
            while path and path[0] == current_tile:
                path = path[1:]
                self._zombie_paths[zombie.id] = path
            if not path:
                continue
            waypoint = path[0]
            wx, wy = waypoint[0] + 0.5, waypoint[1] + 0.5
            dx, dy = wx - zombie.x, wy - zombie.y
            dist = math.hypot(dx, dy)
            building_at_waypoint = self._building_at(
                waypoint[0], waypoint[1]
            )
            if building_at_waypoint is not None:
                # Melee fallback: walk up to the wall until in bite range,
                # then stop so the zombie bites it.
                if dist <= ZOMBIE_ATTACK_RANGE:
                    continue
            elif dist < 0.14:
                self._advance_path(zombie)
                continue
            vx, vy = dx / dist, dy / dist
            sep_x, sep_y = separations[index, 0], separations[index, 1]
            vx += sep_x * 0.55
            vy += sep_y * 0.55
            norm = math.hypot(vx, vy)
            if norm > 0.0:
                vx /= norm
                vy /= norm
            speed = zombie_def.speed
            zombie.x += vx * speed * TICK_SECONDS
            zombie.y += vy * speed * TICK_SECONDS
            zombie.vx = vx * speed
            zombie.vy = vy * speed

    # -- lifecycle

    def _gold_tick(self) -> None:
        for b in self.buildings:
            tier = BUILDING_DEFS[b.type].tier(b.level)
            if tier.gold_per_sec <= 0.0:
                continue
            b.gold_accum += tier.gold_per_sec * TICK_SECONDS
            whole = math.floor(b.gold_accum + 1e-9)
            if whole >= 1:
                self.gold += float(whole)
                b.gold_accum -= whole
        self._core_gold_accum += self.core.gold_per_sec * TICK_SECONDS
        whole = math.floor(self._core_gold_accum + 1e-9)
        if whole >= 1:
            self.gold += float(whole)
            self._core_gold_accum -= whole

    def _repair_tick(self) -> None:
        for b in self.buildings:
            tier = BUILDING_DEFS[b.type].tier(b.level)
            if tier.auto_repair_per_sec <= 0.0 or b.hp >= b.max_hp:
                continue
            if self.tick - b.last_damaged_tick < _REPAIR_TICKS:
                continue
            b.hp = min(
                b.max_hp,
                b.hp + tier.auto_repair_per_sec * TICK_SECONDS,
            )

    def _tick(self) -> None:
        if self.phase != "playing":
            return
        self.tick += 1
        self.sim_time += TICK_SECONDS
        self._wave_tick()
        self._gold_tick()
        self._turret_tick()
        self._zombie_tick()
        self._repair_tick()

    def step(self, dt: float) -> None:
        if self.phase != "playing" or self.paused:
            return
        self._accumulator += dt * self.speed
        while self._accumulator >= TICK_SECONDS:
            self._accumulator -= TICK_SECONDS
            self._tick()

    # -- snapshots

    def state_dict(self) -> dict:
        mask, version = self._fog_snapshot()
        return {
            "tick": self.tick,
            "sim_time": self.sim_time,
            "phase": self.phase,
            "speed": self.speed,
            "paused": self.paused,
            "map_id": self.map_id,
            "gold": self.gold,
            "core": self.core.model_dump(),
            "buildings": [b.model_dump() for b in self.buildings],
            "zombies": [z.model_dump() for z in self.zombies],
            "wave": self.wave.model_dump(),
            "fog_mask_base64": mask,
            "fog_version": version,
            "threat_markers": [m.model_dump() for m in self._threat_markers()],
            "events": [e.model_dump() for e in self._fresh_events()],
        }

    def export_snapshot(self) -> dict:
        return {
            "version": GAME_VERSION,
            "map_id": self.map_id,
            "sim_time": self.sim_time,
            "tick": self.tick,
            "phase": self.phase,
            "speed": self.speed,
            "gold": self.gold,
            "core": self.core.model_dump(),
            "buildings": [b.model_dump() for b in self.buildings],
            "zombies": [z.model_dump() for z in self.zombies],
            "wave": self.wave.model_dump(),
            "fog_version": self.fog_version,
            "paused": self.paused,
        }

    def import_snapshot(self, data) -> None:
        snapshot = (
            data if isinstance(data, SaveGameSnapshot)
            else SaveGameSnapshot.model_validate(data)
        )
        if snapshot.version != GAME_VERSION:
            raise ValueError(
                f"Unsupported snapshot version: {snapshot.version}"
            )
        self.map = get_map(snapshot.map_id)
        self.map_id = snapshot.map_id
        self.tick = snapshot.tick
        self.sim_time = snapshot.sim_time
        self.phase = snapshot.phase
        self.speed = snapshot.speed
        self.paused = snapshot.paused
        self.gold = snapshot.gold
        self.core = snapshot.core.model_copy(deep=True)
        self.buildings = [b.model_copy(deep=True) for b in snapshot.buildings]
        self.zombies = [z.model_copy(deep=True) for z in snapshot.zombies]
        self.wave = snapshot.wave.model_copy(deep=True)
        self.fog_version = snapshot.fog_version
        self._events = []
        self._next_building_id = (
            max((b.id for b in self.buildings), default=0) + 1
        )
        self._next_zombie_id = max((z.id for z in self.zombies), default=0) + 1
        self._spawn_index = self.wave.spawn_count
        self._zombie_paths = {}
        self._pathfinder = Pathfinder(self.map.grid_size)
        self._revealed_hash = None
        self._fog_mask_cache = ""
        self._accumulator = 0.0
        self._core_gold_accum = 0.0

    # -- actions

    def config_response(self) -> dict:
        response = GameConfigResponse(
            grid_size=self.map.grid_size,
            map_id=self.map_id,
            starting_gold=self.map.starting_gold,
            total_waves=len(self.map.waves),
            zombie_types=dict(ZOMBIE_TYPES),
            building_defs=dict(BUILDING_DEFS),
            core_upgrades=list(CORE_UPGRADES),
            available_maps=list_map_ids(),
        )
        return response.model_dump()

    def action(self, request: ActionRequest) -> dict:
        action = request.action
        if action == "select_map":
            return self._action_select_map(request)
        if action == "place_building":
            return self._action_place_building(request)
        if action == "upgrade_building":
            return self._action_upgrade_building(request)
        if action == "upgrade_core":
            return self._action_upgrade_core(request)
        if action == "sell_building":
            return self._action_sell_building(request)
        if action == "trigger_wave":
            return self._action_trigger_wave(request)
        if action == "set_speed":
            return self._action_set_speed(request)
        if action == "reset":
            return self._action_reset(request)
        if action == "pause":
            return self._action_pause()
        if action == "resume":
            return self._action_resume()
        raise ValueError(f"Unknown action: {action}")

    def _action_select_map(self, request: ActionRequest) -> dict:
        if request.map_id is None or not request.map_id.strip():
            raise ValueError("map_id is required for select_map")
        if request.map_id not in list_map_ids():
            raise ValueError(f"Unknown map_id: {request.map_id}")
        return self.load_map(request.map_id)

    def _action_place_building(self, request: ActionRequest) -> dict:
        if request.tile_x is None or request.tile_y is None:
            raise ValueError(
                "tile_x and tile_y are required for place_building"
            )
        if request.building_type is None:
            raise ValueError("building_type is required for place_building")
        def_ = BUILDING_DEFS.get(request.building_type)
        if def_ is None:
            raise ValueError(f"Unknown building_type: {request.building_type}")
        x, y = request.tile_x, request.tile_y
        if not self.map.is_walkable(x, y):
            raise ValueError("Tile is not walkable")
        if not self.is_revealed(x, y):
            raise ValueError("Tile is outside revealed territory")
        if self._building_at(x, y) is not None:
            raise ValueError("Tile is already occupied by a building")
        if (x, y) == (self.core.x, self.core.y):
            raise ValueError("Tile is occupied by the Command Core")
        for zombie in self.zombies:
            if (int(zombie.x), int(zombie.y)) == (x, y):
                raise ValueError("Tile is occupied by a zombie")
        deposit = self.map.deposit_at(x, y)
        if request.building_type == "GoldExtractor" and deposit is None:
            raise ValueError("GoldExtractor requires a gold deposit tile")
        tier = def_.tier(1)
        if self.gold < float(tier.cost):
            raise ValueError(f"Not enough gold: need {tier.cost}")
        self.gold -= float(tier.cost)
        building = Building(
            id=self._next_building_id,
            type=request.building_type,
            level=1,
            x=x,
            y=y,
            hp=float(tier.max_hp),
            max_hp=tier.max_hp,
            aim_angle=0.0,
            last_damaged_tick=-1_000_000,
            cooldown=0.0,
            gold_accum=0.0,
            invested=tier.cost,
        )
        self._next_building_id += 1
        self.buildings.append(building)
        self._pathfinder.invalidate_cache()
        self._zombie_paths.clear()
        self._fog_mask_cache = ""
        self._revealed_hash = None
        return {
            "placed": True,
            "building_id": building.id,
            "gold": self.gold,
            "fog_version": self._fog_snapshot()[1],
        }

    def _action_upgrade_building(self, request: ActionRequest) -> dict:
        building = self._find_building(request.building_id)
        if building is None:
            raise ValueError("building_id not found")
        def_ = BUILDING_DEFS[building.type]
        if building.level >= 3:
            raise ValueError("Building is already max tier")
        next_tier = def_.tier(building.level + 1)
        if self.gold < float(next_tier.cost):
            raise ValueError(
                f"Not enough gold to upgrade: need {next_tier.cost}"
            )
        self.gold -= float(next_tier.cost)
        building.invested += next_tier.cost
        building.level = next_tier.level
        building.max_hp = next_tier.max_hp
        building.hp = float(next_tier.max_hp)
        self._pathfinder.invalidate_cache()
        self._zombie_paths.clear()
        self._fog_mask_cache = ""
        self._revealed_hash = None
        return {
            "upgraded": True,
            "building_id": building.id,
            "level": building.level,
            "gold": self.gold,
        }

    def _action_upgrade_core(self, request: ActionRequest) -> dict:
        if self.phase != "playing":
            raise ValueError("Core cannot be upgraded in the current phase")
        if self.core.level >= 3:
            raise ValueError("Core is already max tier")
        next_tier = next(
            t for t in CORE_UPGRADES if t.level == self.core.level + 1
        )
        if self.gold < float(next_tier.cost):
            raise ValueError(
                f"Not enough gold to upgrade core: need {next_tier.cost}"
            )
        self.gold -= float(next_tier.cost)
        self.core.level = next_tier.level
        self.core.max_hp = next_tier.max_hp
        self.core.hp = float(next_tier.max_hp)
        self.core.vision_radius = next_tier.vision_radius
        self.core.gold_per_sec = next_tier.gold_per_sec
        self._fog_mask_cache = ""
        self._revealed_hash = None
        return {
            "upgraded": True,
            "level": self.core.level,
            "gold": self.gold,
        }

    def _action_sell_building(self, request: ActionRequest) -> dict:
        building = self._find_building(request.building_id)
        if building is None:
            raise ValueError("building_id not found")
        refund = math.floor(0.5 * building.invested)
        self.gold += float(refund)
        self.buildings.remove(building)
        self._pathfinder.invalidate_cache()
        self._zombie_paths.clear()
        self._fog_mask_cache = ""
        self._revealed_hash = None
        return {
            "sold": True,
            "building_id": building.id,
            "refund": refund,
            "gold": self.gold,
        }

    def _action_trigger_wave(self, request: ActionRequest) -> dict:
        if self.phase != "playing":
            raise ValueError("No waves to trigger in the current phase")
        if self.wave.status == "active":
            raise ValueError("Wave is already active")
        if self.wave.status == "cleared":
            raise ValueError("All waves are done")
        self.wave.status = "countdown"
        self.wave.countdown = 0.0
        return {
            "triggered": True,
            "wave": self.wave.current_wave or (
                self.map.waves[0].wave_number if self.map.waves else 0
            ),
        }

    def _action_set_speed(self, request: ActionRequest) -> dict:
        if request.speed is None:
            raise ValueError("speed is required for set_speed")
        if not math.isfinite(request.speed):
            raise ValueError("speed must be finite")
        if not MIN_SPEED <= request.speed <= MAX_SPEED:
            raise ValueError(
                f"speed must be between {MIN_SPEED} and {MAX_SPEED}"
            )
        self.speed = request.speed
        return {"speed": self.speed}

    def _action_reset(self, request: ActionRequest) -> dict:
        self.reset()
        return {"reset": True, "sim_time": 0.0, "speed": self.speed}

    def _action_pause(self) -> dict:
        self.paused = True
        return {"paused": True}

    def _action_resume(self) -> dict:
        self.paused = False
        return {"paused": False}

    def _find_building(self, building_id):
        if building_id is None:
            return None
        for b in self.buildings:
            if b.id == building_id:
                return b
        return None


# Shared simulation instance (module-level, created once per process).
biodefense_sim = BiodefenseSimulation()
state_lock = threading.RLock()


def get_snapshot() -> dict:
    return biodefense_sim.state_dict()


def simulation_loop() -> None:
    """Advance the simulation at the wall-clock rate, scaled by speed.

    The loop sleeps at a 2x tick rate so the 60 Hz fixed-timestep accumulator
    tolerates jitter without drifting fast or slow.
    """
    last_update = time.time()
    while True:
        time.sleep(1.0 / (TICK_RATE * 2))
        now = time.time()
        dt = min(max(now - last_update, 0.0), 0.25)
        last_update = now
        if dt <= 0.0:
            continue
        biodefense_sim.step(dt)
