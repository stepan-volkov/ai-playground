"""Pydantic-validated map presets for the biodefense simulation.

All maps live on a 64x64 grid. Each map declares obstacles (rectangles), a
Command Core position, gold deposits (at least one inside the core's initial
vision radius, plus richer deposits hidden in dark patches), perimeter spawn
zones, starting gold and an ordered wave schedule.

Spawn zones must touch the perimeter band. Deposits must not sit inside the
Command Core's vision radius beyond the seeded near one — the first deposit
is guaranteed to reveal an early gold source; the rest live in dark patches.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, model_validator

from simulations.biodefense.backend.config import CORE_UPGRADES, ZOMBIE_TYPES
from simulations.biodefense.backend.models import GoldDeposit, StationaryProp

GRID_SIZE = 64


class ObstacleRect(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    x: int
    y: int
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    def tiles(self) -> list[tuple[int, int]]:
        return [(self.x + dx, self.y + dy)
                for dx in range(self.w)
                for dy in range(self.h)]


class SpawnZone(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: str
    x: int
    y: int
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    def tiles(self) -> list[tuple[int, int]]:
        return [(self.x + dx, self.y + dy)
                for dx in range(self.w)
                for dy in range(self.h)]


class WaveSpawn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    zombie_type: str
    count: int = Field(ge=1)
    interval_sec: float = Field(gt=0.0)


class WaveSpec(BaseModel):
    """One scheduled wave: ordered spawn groups and a start countdown."""

    model_config = ConfigDict(strict=True, extra="forbid")

    wave_number: int = Field(ge=1)
    name: str
    delay_sec: float = Field(ge=0.0)
    spawn_zone: str | None = None  # None = cycle through all map zones
    spawns: list[WaveSpawn]

    @model_validator(mode="after")
    def _check_spawns(self) -> "WaveSpec":
        if not self.spawns:
            raise ValueError("A wave must have at least one spawn group")
        for group in self.spawns:
            if group.zombie_type not in ZOMBIE_TYPES:
                raise ValueError(f"Unknown zombie type: {group.zombie_type}")
        return self

    def total_count(self) -> int:
        return sum(group.count for group in self.spawns)


def _ws(zombie_type, count, interval_sec):
    """Shorthand for one spawn group."""
    return WaveSpawn(
        zombie_type=zombie_type,
        count=count,
        interval_sec=interval_sec,
    )


class MapPreset(BaseModel):
    """One validated map preset."""

    model_config = ConfigDict(strict=True, extra="forbid")

    id: str
    name: str
    description: str
    grid_size: int = GRID_SIZE
    obstacles: list[ObstacleRect]
    core_pos: tuple[int, int]
    gold_deposits: list[GoldDeposit]
    props: list[StationaryProp] = []
    spawn_zones: list[SpawnZone]
    starting_gold: int = Field(ge=0)
    waves: list[WaveSpec]

    @model_validator(mode="after")
    def _check_layout(self) -> "MapPreset":
        size = self.grid_size
        if size != GRID_SIZE:
            raise ValueError(f"grid_size must be {GRID_SIZE}")
        obstacles: set[tuple[int, int]] = set()
        for rect in self.obstacles:
            if rect.x < 0 or rect.y < 0:
                raise ValueError("Obstacle coordinates must be non-negative")
            if rect.x + rect.w > size or rect.y + rect.h > size:
                raise ValueError("Obstacle rect out of bounds")
            for tx, ty in rect.tiles():
                obstacles.add((tx, ty))
        cx, cy = self.core_pos
        if cx < 0 or cy < 0 or cx >= size or cy >= size:
            raise ValueError("core_pos out of bounds")
        if (cx, cy) in obstacles:
            raise ValueError("core_pos must not be inside an obstacle")
        if not self.spawn_zones:
            raise ValueError("A map needs at least one spawn zone")
        for zone in self.spawn_zones:
            if zone.x < 0 or zone.y < 0:
                raise ValueError("spawn zone must be non-negative")
            if zone.x + zone.w > size or zone.y + zone.h > size:
                raise ValueError("spawn zone out of bounds")
            touches_perimeter = (
                zone.x == 0 or zone.y == 0
                or zone.x + zone.w == size or zone.y + zone.h == size
            )
            if not touches_perimeter:
                raise ValueError("spawn zones must touch the grid perimeter")
        for deposit in self.gold_deposits:
            if deposit.x < 0 or deposit.y < 0:
                raise ValueError("deposit out of bounds")
            if deposit.x >= size or deposit.y >= size:
                raise ValueError("deposit out of bounds")
            if (deposit.x, deposit.y) in obstacles:
                raise ValueError("deposit must not sit inside an obstacle")
            if (deposit.x, deposit.y) == (cx, cy):
                raise ValueError("deposit must not sit on the core tile")
        prop_tiles: set[tuple[int, int]] = set()
        for prop in self.props:
            if prop.x < 0 or prop.y < 0 or prop.x >= size or prop.y >= size:
                raise ValueError("prop out of bounds")
            if (prop.x, prop.y) in obstacles:
                raise ValueError("prop must not sit inside an obstacle")
            if (prop.x, prop.y) == (cx, cy):
                raise ValueError("prop must not sit on the core tile")
            for deposit in self.gold_deposits:
                if (deposit.x, deposit.y) == (prop.x, prop.y):
                    raise ValueError("prop must not sit on a deposit tile")
                    break
            if (prop.x, prop.y) in prop_tiles:
                raise ValueError("two props cannot share a tile")
            prop_tiles.add((prop.x, prop.y))
        # Seed balance: >= 1 deposit inside the core's initial vision radius
        # and >= 1 richer deposit hidden in a dark patch.
        initial_vision = CORE_UPGRADES[0].vision_radius
        near = [d for d in self.gold_deposits
                if math.dist((d.x, d.y), (cx, cy)) <= initial_vision]
        far = [d for d in self.gold_deposits
               if math.dist((d.x, d.y), (cx, cy)) > initial_vision]
        if not near:
            raise ValueError(
                "Map needs at least one deposit inside the core's initial "
                "vision radius"
            )
        if not far:
            raise ValueError(
                "Map needs at least one richer deposit hidden in a dark patch"
            )
        if not self.waves:
            raise ValueError("Map needs at least one wave")
        numbers = [wave.wave_number for wave in self.waves]
        if numbers != sorted(numbers):
            raise ValueError("Waves must be numbered in order")
        if len(set(numbers)) != len(numbers):
            raise ValueError("Wave numbers must be unique")
        return self

    def blocked_tiles(self) -> set[tuple[int, int]]:
        blocked: set[tuple[int, int]] = set()
        for rect in self.obstacles:
            for tx, ty in rect.tiles():
                blocked.add((tx, ty))
        for prop in self.props:
            if prop.blocking:
                blocked.add((prop.x, prop.y))
        return blocked

    def is_blocked(self, x: int, y: int) -> bool:
        for rect in self.obstacles:
            if rect.x <= x < rect.x + rect.w:
                if rect.y <= y < rect.y + rect.h:
                    return True
        for prop in self.props:
            if prop.blocking and prop.x == x and prop.y == y:
                return True
        return False

    def is_walkable(self, x: int, y: int) -> bool:
        size = self.grid_size
        if x < 0 or y < 0 or x >= size or y >= size:
            return False
        return not self.is_blocked(x, y)

    def deposit_at(self, x: int, y: int) -> GoldDeposit | None:
        for deposit in self.gold_deposits:
            if deposit.x == x and deposit.y == y:
                return deposit
        return None

    def spawn_zone(self, zone_id: str) -> SpawnZone | None:
        for zone in self.spawn_zones:
            if zone.id == zone_id:
                return zone
        return None


# ----------------------------------------------------------------------------
# Map presets
# ----------------------------------------------------------------------------

_OUTPOST = MapPreset(
    id="outpost-perimeter",
    name="Outpost Perimeter",
    description="A walled outpost with four openings facing the corners.",
    obstacles=[
        ObstacleRect(x=24, y=26, w=6, h=1),
        ObstacleRect(x=36, y=26, w=6, h=1),
        ObstacleRect(x=24, y=38, w=6, h=1),
        ObstacleRect(x=36, y=38, w=6, h=1),
        ObstacleRect(x=26, y=24, w=1, h=6),
        ObstacleRect(x=26, y=36, w=1, h=6),
        ObstacleRect(x=38, y=24, w=1, h=6),
        ObstacleRect(x=38, y=36, w=1, h=6),
        ObstacleRect(x=14, y=20, w=1, h=1),
        ObstacleRect(x=47, y=43, w=1, h=1),
        ObstacleRect(x=49, y=16, w=1, h=1),
        ObstacleRect(x=11, y=45, w=1, h=1),
    ],
    core_pos=(32, 32),
    gold_deposits=[
        GoldDeposit(x=32, y=25, amount=120),
        GoldDeposit(x=7, y=9, amount=260),
        GoldDeposit(x=54, y=11, amount=280),
        GoldDeposit(x=10, y=54, amount=300),
        GoldDeposit(x=53, y=53, amount=340),
        GoldDeposit(x=58, y=34, amount=240),
    ],
    props=[
        StationaryProp(x=33, y=27, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=20, y=44, prop_type="tree", glb_key="prop_tree",
                       blocking=False),
        StationaryProp(x=9, y=33, prop_type="house", glb_key="prop_house",
                       blocking=False),
        StationaryProp(x=46, y=52, prop_type="car", glb_key="prop_car",
                       rotation_y=1.57, blocking=False),
        StationaryProp(x=44, y=20, prop_type="debris", glb_key="prop_debris",
                       blocking=False),
    ],
    spawn_zones=[
        SpawnZone(id="north", x=28, y=0, w=8, h=3),
        SpawnZone(id="south", x=28, y=61, w=8, h=3),
        SpawnZone(id="west", x=0, y=28, w=3, h=8),
        SpawnZone(id="east", x=61, y=28, w=3, h=8),
    ],
    starting_gold=220,
    waves=[
        WaveSpec(wave_number=1, name="Probe", delay_sec=4.0,
                 spawns=[_ws("shambler", 3, 1.5)]),
        WaveSpec(wave_number=2, name="Walk of Shame", delay_sec=22.0,
                 spawns=[
                     _ws("shambler", 5, 1.2),
                     _ws("runner", 2, 2.0),
                 ]),
        WaveSpec(wave_number=3, name="The Chase", delay_sec=22.0,
                 spawns=[
                     _ws("runner", 3, 1.5),
                     _ws("brute", 1, 2.0),
                 ]),
        WaveSpec(wave_number=4, name="Spitter Swarm", delay_sec=22.0,
                 spawns=[
                     _ws("shambler", 8, 0.9),
                     _ws("spitter", 2, 2.5),
                 ]),
        WaveSpec(wave_number=5, name="Brutal Cross", delay_sec=22.0,
                 spawns=[
                     _ws("runner", 4, 1.0),
                     _ws("brute", 1, 3.0),
                     _ws("spitter", 2, 2.0),
                 ]),
        WaveSpec(wave_number=6, name="Final Assault", delay_sec=24.0,
                 spawns=[
                     _ws("brute", 1, 4.0),
                     _ws("shambler", 4, 1.0),
                     _ws("runner", 3, 1.2),
                     _ws("spitter", 2, 2.0),
                 ]),
    ],
)

_TWIN = MapPreset(
    id="twin-chokepoints",
    name="Twin Chokepoints",
    description="A hard wall with two chokepoints guarding the core.",
    obstacles=[
        ObstacleRect(x=6, y=30, w=12, h=3),
        ObstacleRect(x=22, y=30, w=15, h=3),
        ObstacleRect(x=41, y=30, w=16, h=3),
        ObstacleRect(x=5, y=10, w=2, h=2),
        ObstacleRect(x=56, y=50, w=2, h=2),
    ],
    core_pos=(32, 46),
    gold_deposits=[
        GoldDeposit(x=32, y=40, amount=120),
        GoldDeposit(x=8, y=8, amount=260),
        GoldDeposit(x=54, y=9, amount=290),
        GoldDeposit(x=7, y=58, amount=270),
        GoldDeposit(x=55, y=55, amount=310),
    ],
    props=[
        StationaryProp(x=19, y=31, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=37, y=31, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=12, y=44, prop_type="car", glb_key="prop_car",
                       rotation_y=1.57, blocking=False),
        StationaryProp(x=54, y=44, prop_type="tree", glb_key="prop_tree",
                       blocking=False),
        StationaryProp(x=22, y=44, prop_type="debris", glb_key="prop_debris",
                       blocking=False),
        StationaryProp(x=46, y=16, prop_type="house", glb_key="prop_house",
                       blocking=False),
    ],
    spawn_zones=[
        SpawnZone(id="north", x=26, y=0, w=8, h=3),
        SpawnZone(id="west", x=0, y=28, w=3, h=8),
        SpawnZone(id="east", x=61, y=28, w=3, h=8),
    ],
    starting_gold=200,
    waves=[
        WaveSpec(wave_number=1, name="Probe", delay_sec=4.0,
                 spawns=[_ws("shambler", 4, 1.3)]),
        WaveSpec(wave_number=2, name="Double Trouble", delay_sec=20.0,
                 spawns=[
                     _ws("shambler", 5, 1.1),
                     _ws("runner", 2, 2.2),
                 ]),
        WaveSpec(wave_number=3, name="The Chase", delay_sec=20.0,
                 spawns=[
                     _ws("runner", 4, 1.2),
                     _ws("brute", 1, 3.0),
                 ]),
        WaveSpec(wave_number=4, name="Spitter Swarm", delay_sec=22.0,
                 spawns=[
                     _ws("shambler", 6, 0.9),
                     _ws("spitter", 3, 2.5),
                 ]),
        WaveSpec(wave_number=5, name="Brutal Cross", delay_sec=22.0,
                 spawns=[
                     _ws("brute", 1, 4.0),
                     _ws("runner", 4, 1.3),
                     _ws("spitter", 2, 2.5),
                 ]),
    ],
)

_CROSS = MapPreset(
    id="containment-crossroads",
    name="Containment Crossroads",
    description="Cross-shaped corridors with the core in the central cross.",
    obstacles=[
        ObstacleRect(x=0, y=0, w=29, h=28),
        ObstacleRect(x=35, y=0, w=29, h=28),
        ObstacleRect(x=0, y=36, w=29, h=28),
        ObstacleRect(x=35, y=36, w=29, h=28),
    ],
    core_pos=(32, 32),
    gold_deposits=[
        GoldDeposit(x=34, y=29, amount=140),
        GoldDeposit(x=32, y=6, amount=280),
        GoldDeposit(x=4, y=32, amount=290),
        GoldDeposit(x=58, y=32, amount=310),
        GoldDeposit(x=32, y=58, amount=330),
    ],
    props=[
        StationaryProp(x=33, y=27, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=7, y=32, prop_type="car", glb_key="prop_car",
                       rotation_y=1.57, blocking=False),
        StationaryProp(x=47, y=32, prop_type="house", glb_key="prop_house",
                       blocking=False),
        StationaryProp(x=31, y=57, prop_type="tree", glb_key="prop_tree",
                       blocking=False),
        StationaryProp(x=31, y=7, prop_type="debris", glb_key="prop_debris",
                       blocking=False),
    ],
    spawn_zones=[
        SpawnZone(id="north", x=29, y=0, w=6, h=3),
        SpawnZone(id="south", x=29, y=61, w=6, h=3),
        SpawnZone(id="west", x=0, y=29, w=3, h=6),
        SpawnZone(id="east", x=61, y=29, w=3, h=6),
    ],
    starting_gold=240,
    waves=[
        WaveSpec(wave_number=1, name="Probe", delay_sec=4.0,
                 spawns=[_ws("shambler", 4, 1.4)]),
        WaveSpec(wave_number=2, name="Double Trouble", delay_sec=20.0,
                 spawns=[
                     _ws("shambler", 6, 1.1),
                     _ws("runner", 2, 2.0),
                 ]),
        WaveSpec(wave_number=3, name="The Chase", delay_sec=20.0,
                 spawns=[
                     _ws("runner", 4, 1.3),
                     _ws("spitter", 2, 2.5),
                 ]),
        WaveSpec(wave_number=4, name="Brutal Cross", delay_sec=20.0,
                 spawns=[
                     _ws("brute", 1, 3.0),
                     _ws("runner", 4, 1.2),
                 ]),
        WaveSpec(wave_number=5, name="Spitter Swarm", delay_sec=22.0,
                 spawns=[
                     _ws("shambler", 8, 0.8),
                     _ws("spitter", 3, 2.2),
                 ]),
        WaveSpec(wave_number=6, name="Final Assault", delay_sec=24.0,
                 spawns=[
                     _ws("brute", 2, 2.5),
                     _ws("shambler", 6, 0.9),
                     _ws("runner", 4, 1.0),
                 ]),
        WaveSpec(wave_number=7, name="The End", delay_sec=26.0,
                 spawns=[
                     _ws("brute", 1, 3.0),
                     _ws("brute", 1, 4.0),
                     _ws("spitter", 3, 2.0),
                     _ws("runner", 4, 1.0),
                 ]),
    ],
)


_TEST_ARENA = MapPreset(
    id="test_arena",
    name="Sandbox Test Arena",
    description="Open infinite-gold sandbox with mixed waves for testing.",
    obstacles=[
        ObstacleRect(x=4, y=4, w=8, h=4),
        ObstacleRect(x=52, y=4, w=8, h=4),
        ObstacleRect(x=4, y=56, w=8, h=4),
        ObstacleRect(x=52, y=56, w=8, h=4),
    ],
    core_pos=(32, 32),
    gold_deposits=[
        GoldDeposit(x=32, y=27, amount=120),
        GoldDeposit(x=58, y=8, amount=400),
        GoldDeposit(x=2, y=2, amount=450),
        GoldDeposit(x=58, y=55, amount=500),
        GoldDeposit(x=2, y=55, amount=520),
    ],
    props=[
        StationaryProp(x=18, y=32, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=44, y=41, prop_type="wall", glb_key="prop_wall",
                       blocking=True),
        StationaryProp(x=48, y=46, prop_type="car", glb_key="prop_car",
                       rotation_y=1.57, blocking=False),
        StationaryProp(x=56, y=20, prop_type="tree", glb_key="prop_tree",
                       blocking=False),
        StationaryProp(x=21, y=50, prop_type="house", glb_key="prop_house",
                       blocking=False),
        StationaryProp(x=8, y=21, prop_type="debris", glb_key="prop_debris",
                       blocking=False),
    ],
    spawn_zones=[
        SpawnZone(id="north", x=28, y=0, w=8, h=3),
        SpawnZone(id="south", x=28, y=61, w=8, h=3),
        SpawnZone(id="west", x=0, y=28, w=3, h=8),
        SpawnZone(id="east", x=61, y=28, w=3, h=8),
    ],
    starting_gold=999999,
    waves=[
        WaveSpec(wave_number=1, name="Proving Ground", delay_sec=4.0,
                 spawns=[_ws("shambler", 3, 1.5)]),
        WaveSpec(wave_number=2, name="Runner Sprint", delay_sec=10.0,
                 spawns=[_ws("runner", 4, 1.0)]),
        WaveSpec(wave_number=3, name="Spitter Lens", delay_sec=12.0,
                 spawns=[_ws("spitter", 3, 2.0)]),
        WaveSpec(wave_number=4, name="Brutal Cross", delay_sec=12.0,
                 spawns=[
                     _ws("brute", 2, 2.5),
                     _ws("runner", 3, 1.2),
                 ]),
        WaveSpec(wave_number=5, name="Mixed Test Pattern", delay_sec=14.0,
                 spawns=[
                     _ws("shambler", 5, 0.9),
                     _ws("runner", 3, 1.2),
                     _ws("spitter", 3, 2.2),
                     _ws("brute", 1, 3.0),
                 ]),
    ],
)

MAP_PRESETS: dict[str, MapPreset] = {
    m.id: m for m in [_OUTPOST, _TWIN, _CROSS, _TEST_ARENA]
}
DEFAULT_MAP_ID = "outpost-perimeter"


def get_map(map_id: str) -> MapPreset:
    """Look up a map preset by id (KeyError if unknown)."""
    return MAP_PRESETS[map_id]


def list_map_ids() -> list[str]:
    return list(MAP_PRESETS)
