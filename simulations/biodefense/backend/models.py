"""Strict Pydantic schemas for the biodefense simulation.

These are the strict contracts for inputs (``ActionRequest``), the config and
state responses and the persisted snapshot. Everything in this module is a
plain data model: no Flask, no physics, no I/O.
"""

from pydantic import BaseModel, ConfigDict

from simulations.biodefense.backend.config import (BUILDING_DEFS,
                                                   CORE_UPGRADES, ZOMBIE_TYPES,
                                                   BuildingDef, CoreUpgrade,
                                                   ZombieType)


class _StrictBase(BaseModel):
    """Base for every biodefense schema: strict types, extra keys forbidden."""

    model_config = ConfigDict(strict=True, extra="forbid")


class ThreatMarker(_StrictBase):
    """Edge-of-darkness marker for the active (or next) wave."""

    x: int
    y: int
    wave: int
    direction: str


class GoldDeposit(_StrictBase):
    """One gold deposit."""

    x: int
    y: int
    amount: int


class CommandCore(_StrictBase):
    """The Command Core: heart of the defense."""

    id: int = 0
    x: int
    y: int
    hp: float
    max_hp: int
    level: int
    vision_radius: float
    gold_per_sec: float
    last_damaged_tick: int = -1_000_000


class Building(_StrictBase):
    """A placed building (Barricade, RadarBeacon, GoldExtractor, ...)."""

    id: int
    type: str
    level: int
    x: int
    y: int
    hp: float
    max_hp: int
    aim_angle: float = 0.0
    last_damaged_tick: int = -1_000_000
    cooldown: float = 0.0
    gold_accum: float = 0.0
    invested: int = 0


class Zombie(_StrictBase):
    """A walking (or attacking) zombie."""

    id: int
    type: str
    x: float
    y: float
    vx: float
    vy: float
    hp: float
    max_hp: float
    hit_flash: float = 0.0
    attack_timer: float = 0.0


class WaveState(_StrictBase):
    """Runtime wave-director state."""

    current_wave: int = 0
    status: str = "idle"  # 'idle' | 'countdown' | 'active' | 'cleared'
    countdown: float = 0.0
    active_group_index: int = 0
    spawned_in_group: int = 0
    pending_spawns: int = 0
    spawn_timer: float = 0.0
    spawn_count: int = 0


class CombatEvent(_StrictBase):
    """Transient one-shot event (hits, kills, bites). Not persisted."""

    tick: int
    event: str
    source_id: int | None = None
    target_id: int | None = None
    target_type: str | None = None
    damage: float = 0.0
    gold_gained: float = 0.0


class ActionRequest(_StrictBase):
    """Inbound action from the browser."""

    action: str
    map_id: str | None = None
    tile_x: int | None = None
    tile_y: int | None = None
    building_type: str | None = None
    building_id: int | None = None
    slot_id: str | None = None
    speed: float | None = None


class GameConfigResponse(_StrictBase):
    """Static config + the selected map handed to the frontend."""

    grid_size: int
    map_id: str
    starting_gold: int
    total_waves: int
    zombie_types: dict[str, ZombieType] = dict(ZOMBIE_TYPES)
    building_defs: dict[str, BuildingDef] = dict(BUILDING_DEFS)
    core_upgrades: list[CoreUpgrade] = list(CORE_UPGRADES)
    available_maps: list[str] = []


class SimulationStateResponse(_StrictBase):
    """Live state snapshot served to the browser (GET /state)."""

    tick: int
    sim_time: float
    phase: str  # 'playing' | 'victory' | 'defeat'
    speed: float
    map_id: str
    gold: float
    core: CommandCore
    buildings: list[Building]
    zombies: list[Zombie]
    wave: WaveState
    fog_mask_base64: str
    fog_version: int
    threat_markers: list[ThreatMarker]
    events: list[CombatEvent]


class SaveGameSnapshot(_StrictBase):
    """Versioned, full-fidelity state persisted to a save slot."""

    version: int = 1
    map_id: str
    sim_time: float
    tick: int
    phase: str
    speed: float
    gold: float
    core: CommandCore
    buildings: list[Building]
    zombies: list[Zombie]
    wave: WaveState
    fog_version: int
    paused: bool = False


class SaveSlotMeta(_StrictBase):
    """Metadata row for one save slot (GET /saves list)."""

    slot_id: str
    saved_at: float
    map_id: str
    tick: int
    elapsed_sec: float
    wave: int
    gold: float


class SaveOpRequest(_StrictBase):
    """POST /saves envelope: op is one of save | load | import."""

    op: str
    slot_id: str
    snapshot: dict | None = None
