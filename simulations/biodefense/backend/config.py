"""Pydantic-validated static definitions for the biodefense simulation.

Single source of truth for zombie archetypes, building definitions (Lv. 1-3
tiers) and core upgrade tiers. All values are validated at import time so a
broken definition fails loudly in the test suite, not in a live session.

All builds are grid-based (1 tile = 1 unit). Speeds are tiles per second.
"""

from pydantic import (BaseModel, ConfigDict, Field, field_validator,
                      model_validator)

MAX_TIER_LEVELS = 3


class ZombieType(BaseModel):
    """One zombie archetype.

    ``armor`` is a flat damage reduction per turret hit (never reduces damage
    below zero). ``structure_damage`` and ``core_damage`` are the flat
    per-bite amounts. ``gold_bounty`` is the gold paid to the player on kill.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    zombie_type: str
    display_name: str
    hp: int = Field(gt=0)
    speed: float = Field(gt=0.0)
    armor: float = Field(ge=0.0)
    structure_damage: float = Field(ge=0.0)
    core_damage: float = Field(ge=0.0)
    gold_bounty: int = Field(ge=0)
    scale: float = Field(gt=0.0)
    tint: str
    glb_key: str

    @field_validator("tint")
    @classmethod
    def _validate_tint(cls, value: str) -> str:
        if not value.startswith("#") or len(value) not in (4, 7):
            raise ValueError("tint must be a hex color string")
        try:
            int(value[1:], 16)
        except ValueError as exc:
            raise ValueError("tint must be a hex color string") from exc
        return value


class BuildingTier(BaseModel):
    """One Lv. 1-3 tier of a building."""

    model_config = ConfigDict(strict=True, extra="forbid")

    level: int = Field(ge=1, le=MAX_TIER_LEVELS)
    cost: int = Field(gt=0)
    max_hp: int = Field(gt=0)
    auto_repair_per_sec: float = Field(ge=0.0)
    vision_radius: float = Field(ge=0.0)
    attack_range: float = Field(ge=0.0)
    damage: float = Field(ge=0.0)
    fire_rate: float = Field(ge=0.0)
    gold_per_sec: float = Field(ge=0.0)
    glb_key: str


class BuildingDef(BaseModel):
    """A building type with exactly three tiers (Lv. 1-3)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    building_type: str
    display_name: str
    description: str
    tiers: dict[int, BuildingTier]

    @model_validator(mode="after")
    def _check_tiers(self) -> "BuildingDef":
        if set(self.tiers) != {1, 2, 3}:
            raise ValueError("Building tiers must be exactly Lv. 1-3")
        for level, tier in self.tiers.items():
            if tier.level != level:
                raise ValueError("tier.level must match its tier key")
        return self

    def tier(self, level: int) -> BuildingTier:
        return self.tiers[level]


class CoreUpgrade(BaseModel):
    """One tier of the Command Core upgrade track (Lv. 1-3)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    level: int = Field(ge=1, le=MAX_TIER_LEVELS)
    cost: int = Field(ge=0)
    max_hp: int = Field(gt=0)
    vision_radius: float = Field(gt=0.0)
    gold_per_sec: float = Field(ge=0.0)
    description: str


def _t(level, cost, max_hp, auto_repair, vision, attack_range,
       damage, fire_rate, gold_per_sec, glb_key):
    """Shorthand constructor for a BuildingTier."""
    return BuildingTier(
        level=level,
        cost=cost,
        max_hp=max_hp,
        auto_repair_per_sec=auto_repair,
        vision_radius=vision,
        attack_range=attack_range,
        damage=damage,
        fire_rate=fire_rate,
        gold_per_sec=gold_per_sec,
        glb_key=glb_key,
    )


ZOMBIE_TYPES: dict[str, ZombieType] = {
    z.zombie_type: z
    for z in [
        ZombieType(
            zombie_type="shambler", display_name="Shambler",
            hp=60, speed=1.15, armor=0.0,
            structure_damage=6.0, core_damage=12.0,
            gold_bounty=8, scale=1.0,
            tint="#4daf4a", glb_key="zombie_shambler",
        ),
        ZombieType(
            zombie_type="runner", display_name="Runner",
            hp=32, speed=2.5, armor=0.0,
            structure_damage=3.0, core_damage=6.0,
            gold_bounty=6, scale=0.75,
            tint="#a3e635", glb_key="zombie_runner",
        ),
        ZombieType(
            zombie_type="brute", display_name="Brute",
            hp=260, speed=0.62, armor=3.0,
            structure_damage=22.0, core_damage=35.0,
            gold_bounty=26, scale=1.6,
            tint="#166534", glb_key="zombie_brute",
        ),
        ZombieType(
            zombie_type="spitter", display_name="Spitter",
            hp=55, speed=1.0, armor=0.0,
            structure_damage=9.0, core_damage=9.0,
            gold_bounty=14, scale=0.9,
            tint="#4d7c0f", glb_key="zombie_spitter",
        ),
    ]
}


BUILDING_DEFS: dict[str, BuildingDef] = {
    d.building_type: d
    for d in [
        BuildingDef(
            building_type="Barricade",
            display_name="Barricade",
            description="Sturdy wall that blocks zombie paths.",
            tiers={
                1: _t(1, 40, 500, 0.5, 1.5, 0.0, 0.0, 0.0, 0.0, "barricade"),
                2: _t(2, 80, 1000, 1.0, 2.0, 0.0, 0.0, 0.0, 0.0, "barricade"),
                3: _t(3, 160, 1800, 2.0, 2.5, 0.0, 0.0, 0.0, 0.0, "barricade"),
            },
        ),
        BuildingDef(
            building_type="RadarBeacon",
            display_name="Radar Beacon",
            description="Reveals a wide radius (~3x turret vision).",
            tiers={
                1: _t(1, 70, 180, 0.3, 14.0, 0.0, 0.0, 0.0, 0.0,
                      "radar_beacon"),
                2: _t(2, 140, 260, 0.6, 18.0, 0.0, 0.0, 0.0, 0.0,
                      "radar_beacon"),
                3: _t(3, 220, 360, 1.0, 21.5, 0.0, 0.0, 0.0, 0.0,
                      "radar_beacon"),
            },
        ),
        BuildingDef(
            building_type="GoldExtractor",
            display_name="Gold Extractor",
            description="Mines a gold deposit for a steady income.",
            tiers={
                1: _t(1, 60, 140, 0.2, 2.5, 0.0, 0.0, 0.0, 1.0,
                      "gold_extractor"),
                2: _t(2, 120, 220, 0.4, 3.0, 0.0, 0.0, 0.0, 2.0,
                      "gold_extractor"),
                3: _t(3, 200, 340, 0.6, 3.5, 0.0, 0.0, 0.0, 3.5,
                      "gold_extractor"),
            },
        ),
        BuildingDef(
            building_type="LaserTurret",
            display_name="Laser Turret",
            description="Fast single-target beam.",
            tiers={
                1: _t(1, 90, 220, 0.5, 5.5, 6.0, 14.0, 1.6, 0.0,
                      "turret_laser"),
                2: _t(2, 160, 320, 1.0, 7.0, 7.0, 28.0, 1.8, 0.0,
                      "laser_turret"),
                3: _t(3, 280, 450, 1.5, 8.0, 8.0, 52.0, 2.0, 0.0,
                      "laser_turret"),
            },
        ),
        BuildingDef(
            building_type="PulseCannon",
            display_name="Pulse Cannon",
            description="Slow heavy bursts against armored targets.",
            tiers={
                1: _t(1, 160, 200, 0.4, 4.5, 5.0, 32.0, 0.5, 0.0,
                      "pulse_cannon"),
                2: _t(2, 280, 300, 0.8, 5.5, 6.5, 58.0, 0.65, 0.0,
                      "pulse_cannon"),
                3: _t(3, 480, 420, 1.2, 6.5, 8.0, 100.0, 0.8, 0.0,
                      "pulse_cannon"),
            },
        ),
    ]
}


CORE_UPGRADES: list[CoreUpgrade] = [
    CoreUpgrade(
        level=1, cost=0, max_hp=300, vision_radius=8.0, gold_per_sec=0.5,
        description="Baseline core: modest vision and a slow gold trickle.",
    ),
    CoreUpgrade(
        level=2, cost=200, max_hp=550, vision_radius=10.5, gold_per_sec=1.0,
        description="Reinforced core: +vision, +max HP, +gold trickle.",
    ),
    CoreUpgrade(
        level=3, cost=450, max_hp=900, vision_radius=13.5, gold_per_sec=1.75,
        description="Fortified core: wide vision, heavy HP, strong trickle.",
    ),
]

CORE_UPGRADE_LEVELS = {tier.level for tier in CORE_UPGRADES}


def _validate_definitions() -> None:
    """Fail loudly on inconsistent definitions."""
    if set(ZOMBIE_TYPES) != {"shambler", "runner", "brute", "spitter"}:
        raise ValueError(
            "ZOMBIE_TYPES must contain shambler, runner, brute, spitter"
        )
    if set(BUILDING_DEFS) != {
        "Barricade", "RadarBeacon", "GoldExtractor",
        "LaserTurret", "PulseCannon",
    }:
        raise ValueError(
            "BUILDING_DEFS must contain Barricade, RadarBeacon, "
            "GoldExtractor, LaserTurret, PulseCannon"
        )
    if CORE_UPGRADE_LEVELS != {1, 2, 3}:
        raise ValueError("CORE_UPGRADES must contain levels 1-3")

    laser = BUILDING_DEFS["LaserTurret"]
    pulse = BUILDING_DEFS["PulseCannon"]
    radar = BUILDING_DEFS["RadarBeacon"]
    for level in (1, 2, 3):
        turret_avg = (laser.tier(level).vision_radius
                      + pulse.tier(level).vision_radius) / 2.0
        ratio = radar.tier(level).vision_radius / turret_avg
        if not (2.5 <= ratio <= 3.0):
            raise ValueError(
                f"RadarBeacon Lv.{level} vision "
                f"{radar.tier(level).vision_radius} should be ~2.5-3x "
                f"turret vision ({turret_avg:.2f})"
            )
        if radar.tier(level).attack_range != 0.0:
            raise ValueError("RadarBeacon must not attack")
    for name in ("Barricade", "GoldExtractor"):
        for level in (1, 2, 3):
            if BUILDING_DEFS[name].tier(level).attack_range != 0.0:
                raise ValueError(f"{name} must not attack")


_validate_definitions()
