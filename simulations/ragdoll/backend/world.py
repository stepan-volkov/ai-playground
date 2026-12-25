"""Arena / world definitions + WorldCollider for the V3b ragdoll.

Three arena presets (Worlds), each declaring static geometry (the .glb
geometry) and dynamic props (breakable walls, stackable crates/barrels):

  mega_staircase   - multi-tier staircase, ramps, pillars, hurdles, bounce pads,
                     overhead crossbeams, secondary elevated platforms
  wall_gauntlet    - sequential low/mid/high breakable glass/brick wall rows with
                     stacked crate pyramids and barrel clusters
  pendulum_gauntlet - spinning pendulum hammers + lateral sweepers at staggered
                     depths/heights, bounce pads and crate clusters

Physics consumes :class:`WorldCollider` instances built by
``WorldCollider.from_manifest(manifest)`` so world scale is normalized to
meters and spawn points are validated (raycast downward) before the
launcher is placed.
"""

import math

LAUNCHER_TOP_Y = 1.4
GRAVITY = 9.81

SPAWN_X = 0.0
SPAWN_Z = 0.0
SPAWN_MARGIN = 0.10  # foot level above surface

WALL_PANEL_INTEGRITY = 100.0  # single-panel breakable wall integrity


def _static(name, role, center, size, rotation_x=0.0, color=None, extra=None):
    item = {
        "name": name,
        "role": role,
        "center": list(center),
        "size": list(size),
        "rotation_x": float(rotation_x),
    }
    if color is not None:
        item["color"] = list(color)
    if extra:
        item.update(extra)
    return item


def _spinner_spec(name, pivot, length, width, depth, speed, phase, color=(0.72, 0.44, 0.20)):
    return {
        "name": name,
        "role": "spinner",
        "pivot": list(pivot),
        "length": float(length),
        "width": float(width),
        "depth": float(depth),
        "speed": float(speed),
        "phase": float(phase),
        "color": list(color),
    }


def _sweep_spec(name, center_x, center_y, center_z, width, height, depth, amplitude, speed, phase, color=(0.55, 0.44, 0.28)):
    return {
        "name": name,
        "role": "sweep",
        "center": [float(center_x), float(center_y), float(center_z)],
        "size": [float(width), float(height), float(depth)],
        "rotation_x": 0.0,
        "amplitude": float(amplitude),
        "speed": float(speed),
        "phase": float(phase),
        "color": list(color),
    }


def _wall_spec(name, center, size, color=(0.55, 0.75, 0.92), kind="glass"):
    return {
        "name": name,
        "type": "wall",
        "kind": kind,
        "center": list(center),
        "size": list(size),
        "rotation_x": 0.0,
        "color": list(color),
    }


def _crate_spec(name, center, size=None, kind="crate"):
    color = (0.62, 0.45, 0.22) if kind == "crate" else (0.42, 0.48, 0.55)
    return {
        "name": name,
        "type": kind,
        "kind": kind,
        "center": list(center),
        "size": list(size if size is not None else [0.9, 0.9, 0.9]),
        "color": list(color),
    }


_COMMON_GROUND = {"width": 140.0, "length": 84.0, "center_z": 36.0}


def _ground_item():
    return _static(
        "ground", "ground",
        (0.0, -0.25, _COMMON_GROUND["center_z"]),
        (_COMMON_GROUND["width"], 0.5, _COMMON_GROUND["length"]),
        0.0, color=(0.220, 0.235, 0.275),
    )


def _launcher_item():
    return _static(
        "launcher", "launcher",
        (0.0, LAUNCHER_TOP_Y - 0.15, 0.0),
        (1.6, 0.3, 1.2),
        0.0, color=(0.396, 0.302, 0.216),
    )


def _markers():
    items = []
    for i in range(2, 13):
        z = i * 6.0
        items.append(_static(f"marker_{i}", "marker", (3.2, 0.02, z),
                             (2.2, 0.04, 0.5), 0.0, color=(0.96, 0.78, 0.29)))
    return items


def _staircase_item(i):
    z = 6.0 + i * 1.1
    height = 0.35 * (i + 1)
    return _static(f"stair_{i}", "stair", (0.0, height / 2.0, z),
                   (5.0, height, 1.05), 0.0, color=(0.36, 0.38, 0.44))


def _ramp_item(riser_rise, drop_y, rise_y, half_span, z, name):
    length = half_span * 2.0
    angle = math.atan2(rise_y - drop_y, length)
    center_y = (rise_y + drop_y) / 2.0
    return _static(name, "ramp", (0.0, center_y, z),
                   (4.2, 0.22, length), angle, color=(0.455, 0.396, 0.329))


def _pillar_item(x, z, height=6.5):
    return _static(f"pillar_x{x:+.0f}_z{z:.0f}", "pillar",
                   (x, height / 2.0, z), (0.45, height, 0.45), 0.0,
                   color=(0.62, 0.64, 0.70))


def _hurdle_item(z, x=0.0, width=5.0):
    return _static(f"hurdle_z{z:.0f}", "hurdle", (x, 0.30, z),
                   (width, 0.6, 0.35), 0.0, color=(0.78, 0.35, 0.22))


def _bounce_pad_item(x, z, tilt_deg=24.0, width=2.4, depth=1.6):
    return _static(f"bounce_pad_x{x:.1f}_z{z:.0f}", "bounce", (x, 0.14, z),
                   (width, 0.24, depth), math.radians(tilt_deg),
                   color=(0.18, 0.62, 0.35))


def _beam_item(z, y, width=14.0, name="crossbeam"):
    return _static(f"{name}_z{z:.0f}", "beam", (0.0, y, z),
                   (width, 0.8, 0.8), 0.0, color=(0.46, 0.50, 0.60))


def _platform_item(x, y, z, size=3.0):
    return _static(f"platform_x{x:+.0f}_z{z:.0f}", "platform", (x, y, z),
                   (size, 0.35, size), 0.0, color=(0.40, 0.50, 0.62))


def _staircase_arena():
    items = [_ground_item(), _launcher_item()]
    items += [_staircase_item(i) for i in range(10)]
    items.append(_ramp_item(None, 0.6, 3.6, 4.6, 26.0, "landing_ramp"))
    items.append(_ramp_item(None, 1.2, 4.0, 5.0, 36.0, "upper_ramp"))
    for x in (-3.0, 3.0):
        for z in (18.0, 26.0, 34.0):
            items.append(_pillar_item(x, z))
    items.append(_hurdle_item(22.0, 0.0, 5.0))
    items.append(_hurdle_item(29.0, -0.5, 4.4))
    items.append(_bounce_pad_item(-1.4, 31.0, 26.0))
    items.append(_bounce_pad_item(1.4, 33.0, 26.0))
    items.append(_beam_item(24.0, 7.6))
    items.append(_beam_item(36.0, 9.2, 13.0))
    items.append(_platform_item(-3.4, 4.6, 40.0, 3.0))
    items.append(_platform_item(3.2, 3.4, 44.0, 2.6))
    items += _markers()
    return (
        "mega_staircase",
        "Mega Staircase & Ramp Canyon",
        "Wide, towering mega staircase with staggered landing ramps, vertical pillars, "
        "low hurdles, angled bounce pads, overhead crossbeams and elevated platforms.",
        items,
        [],
    )


def _wall_gauntlet_arena():
    items = [_ground_item(), _launcher_item(),
             _bounce_pad_item(-1.2, 9.5, 24.0),
             _bounce_pad_item(1.2, 30.5, 24.0)]
    items += _markers()

    props = []
    for row, (z, y, h, kind) in enumerate([
        (13.0, 6.50, 6.00, "glass"),
        (22.0, 5.25, 5.50, "brick"),
        (31.0, 2.00, 3.40, "glass"),
    ]):
        for col, x in enumerate((-2.4, 0.0, 2.4)):
            props.append(_wall_spec(
                f"row{row+1}_panel{col+1}",
                (x, y, z),
                (2.35, h, 0.25),
                color=(0.58, 0.76, 0.93) if kind == "glass" else (0.74, 0.42, 0.30),
                kind=kind,
            ))

    # Central pyramid on the launch corridor (clips low straight shots);
    # matching side pyramids catch yaw lanes. Barrels fill the far ground lane.
    props.append(_crate_spec("crate_a1", (0.0, 0.45, 17.3)))
    props.append(_crate_spec("crate_a2", (0.0, 0.45, 18.7)))
    props.append(_crate_spec("crate_a3", (0.0, 1.35, 18.0)))
    props.append(_crate_spec("crate_b1", (-2.1, 0.45, 17.5)))
    props.append(_crate_spec("crate_b2", (-2.1, 0.45, 18.6)))
    props.append(_crate_spec("crate_b3", (-2.1, 1.35, 18.0)))

    props.append(_crate_spec("barrel_c1", (-1.7, 0.40, 27.5), size=[0.55, 0.80, 0.55], kind="barrel"))
    props.append(_crate_spec("barrel_c2", (1.7, 0.40, 27.5), size=[0.55, 0.80, 0.55], kind="barrel"))
    props.append(_crate_spec("barrel_c3", (0.0, 0.40, 28.7), size=[0.55, 0.80, 0.55], kind="barrel"))

    return (
        "wall_gauntlet",
        "Dense Breakable Wall & Crate Gauntlet",
        "Three sequential rows of wide multi-panel glass/brick breakable walls across "
        "low/mid/high trajectories, interleaved with stackable crate pyramids, barrels "
        "and bounce pads.",
        items,
        props,
    )


def _pendulum_gauntlet_arena():
    items = [_ground_item(), _launcher_item(),
             _beam_item(14.0, 8.8, 12.5, "upper_beam")]
    items += _markers()

    spinners = [
        _spinner_spec("pendulum_0", (-2.5, 7.2, 10.0), 3.6, 1.3, 0.5, 1.55, 0.0),
        _spinner_spec("pendulum_1", (2.5, 7.0, 14.0), 3.4, 1.3, 0.5, -1.35, 0.9),
        _spinner_spec("pendulum_2", (0.0, 7.4, 18.0), 3.8, 1.4, 0.5, 1.30, 1.7),
        _spinner_spec("pendulum_3", (-2.5, 7.0, 22.0), 3.5, 1.3, 0.5, 1.70, 2.6),
        _spinner_spec("pendulum_4", (2.5, 7.2, 26.0), 3.5, 1.3, 0.5, -1.45, 0.4),
        _spinner_spec("pendulum_5", (0.0, 7.6, 31.0), 3.9, 1.4, 0.5, 1.25, 2.2),
    ]
    items.extend(spinners)

    items.append(_sweep_spec("sweeper_0", 0.0, 0.75, 12.5, 7.0, 0.35, 0.4, 2.2, 1.9, 0.0))
    items.append(_sweep_spec("sweeper_1", 0.0, 0.75, 24.5, 7.0, 0.35, 0.4, 2.2, -1.6, 1.4))

    items.append(_bounce_pad_item(-1.5, 18.5, 25.0))
    items.append(_bounce_pad_item(1.5, 28.5, 25.0))

    props = [
        _crate_spec("crate_sweep_a", (1.9, 0.45, 11.5)),
        _crate_spec("crate_sweep_b", (-1.9, 0.45, 19.0)),
        _crate_spec("crate_sweep_c", (1.9, 0.45, 21.5)),
        _crate_spec("crate_sweep_d", (-1.9, 0.45, 29.5)),
    ]

    return (
        "pendulum_gauntlet",
        "Gauntlet of Spinning Pendulums & Sweepers",
        "Array of spinning pendulum hammers and lateral sweeping bars at staggered "
        "depths, heights and lateral offsets — plus bounce pads and destructible crate clusters.",
        items,
        props,
    )


def _build_worlds():
    worlds = {}
    for spec in [_staircase_arena(), _wall_gauntlet_arena(), _pendulum_gauntlet_arena()]:
        world_id, label, desc, items, props = spec
        worlds[world_id] = {
            "world_id": world_id,
            "name": label,
            "description": desc,
            "environment_glb": f"worlds/{world_id}.glb",
            "scale_meters": 1.0,
            "spawn_point": {"x": SPAWN_X, "y": LAUNCHER_TOP_Y + 0.1, "z": SPAWN_Z},
            "static_geometry": items,
            "props": props,
            "spawn_validation": None,  # filled by from_manifest
        }
    return worlds


WORLDS = _build_worlds()
DEFAULT_WORLD_ID = "mega_staircase"

# TRELLIS-generated photorealistic arenas. These are authored by the
# WorldIngestor/hybrid builder, not the procedural builder, so they are
# registered here for lookup/validation only and are never rebuilt by
# ensure_assets.
TRELLIS_WORLD_IDS = ("trellis_arena", "arena_trellis_hybrid")

TRELLIS_WORLDS = {
    "trellis_arena": {
        "world_id": "trellis_arena",
        "name": "TRELLIS Photoreal Arena",
        "description": "Photorealistic TRELLIS-generated crash-test proving ground.",
        "environment_glb": "worlds/trellis_arena.glb",
        "scale_meters": 1.0,
        "spawn_point": {"x": SPAWN_X, "y": LAUNCHER_TOP_Y + 0.1, "z": SPAWN_Z},
        "static_geometry": [],
        "props": [],
        "spawn_validation": None,
    },
    "arena_trellis_hybrid": {
        "world_id": "arena_trellis_hybrid",
        "name": "TRELLIS Hybrid Proving Ground",
        "description": "Procedural 60 m dark-asphalt runway with instanced TRELLIS props: "
                        "jump ramps, breakable brick walls, crate pyramid, oil drums.",
        "environment_glb": "worlds/arena_trellis_hybrid.glb",
        "scale_meters": 1.0,
        "spawn_point": {"x": SPAWN_X, "y": LAUNCHER_TOP_Y + 0.2, "z": SPAWN_Z},
        "static_geometry": [],
        "props": [],
        "spawn_validation": None,
    },
}


# Merged registry used by the /ragdoll/worlds endpoint and get_world():
# built-in procedural arenas plus TRELLIS-generated arenas.
WORLD_REGISTRY = {**WORLDS, **TRELLIS_WORLDS}


def get_world(world_id=None):
    """Return the world spec dict for `world_id` (falls back to default)."""
    if world_id is None:
        world_id = DEFAULT_WORLD_ID
    spec = WORLDS.get(world_id) or TRELLIS_WORLDS.get(world_id)
    if spec is None:
        raise KeyError(f"Unknown world_id: {world_id!r} (have: {sorted(WORLDS)} + TRELLIS: {sorted(TRELLIS_WORLDS)})")
    return spec


def manifest_for(world_id=None):
    """Return a serializable world_manifest dict for `world_id`."""
    spec = get_world(world_id)
    return {
        "world_id": spec["world_id"],
        "name": spec["name"],
        "description": spec["description"],
        "environment_glb": spec["environment_glb"],
        "scale_meters": spec["scale_meters"],
        "spawn_point": dict(spec["spawn_point"]),
        "static_geometry": spec["static_geometry"],
        "props": [dict(p) for p in spec["props"]],
        "spawn_validation": spec.get("spawn_validation"),
    }


def from_manifest(manifest):
    """Build a WorldCollider from a manifest dict (used by /world/load)."""
    return WorldCollider(manifest=manifest)


class WorldCollider:
    """Static colliders + dynamic props parsed from a world manifest."""

    def __init__(self, manifest=None, world_id=None):
        if manifest is None:
            manifest = manifest_for(world_id)
        self.manifest = manifest
        self.world_id = manifest.get("world_id", DEFAULT_WORLD_ID)
        self.scale = float(manifest.get("scale_meters", 1.0))
        self.static_colliders = []
        self.spinners = []
        self.sweepers = []
        self.props = []
        for item in manifest.get("static_geometry", []):
            if item.get("role") == "marker":
                continue
            if item.get("role") == "spinner":
                self.spinners.append(self._scaled_spinner(item))
                continue
            if item.get("role") == "sweep":
                self.sweepers.append(self._scaled_static(item))
                continue
            self.static_colliders.append(self._scaled_static(item))
        self.props = [self._scaled_prop(p) for p in manifest.get("props", [])]
        self.spawn_point = self._validated_spawn(manifest.get("spawn_point", {}))
        manifest["spawn_validation"] = dict(self.spawn_point)
        # Static obstacle boxes (both static_colliders and props are physics-visible).
        self._colliders_from_manifest()

    # -- helpers ---------------------------------------------------------
    def _scaled_static(self, item):
        scale = self.scale
        return {
            "name": item.get("name", "?"),
            "role": item.get("role", "static"),
            "center": [c * scale for c in item["center"]],
            "size": [s * scale for s in item["size"]],
            "rotation_x": float(item.get("rotation_x", 0.0)),
            "color": item.get("color"),
            "extra": {k: v for k, v in item.items() if k not in
                      ("name", "role", "center", "size", "rotation_x", "color")},
        }

    def _scaled_spinner(self, item):
        scale = self.scale
        return {
            "name": item.get("name", "?"),
            "role": "spinner",
            "pivot": [p * scale for p in item["pivot"]],
            "length": float(item["length"]) * scale,
            "width": float(item["width"]) * scale,
            "depth": float(item["depth"]) * scale,
            "speed": float(item["speed"]),
            "phase": float(item["phase"]),
            "rotation_x": 0.0,
            "color": item.get("color"),
        }

    def _scaled_prop(self, prop):
        scale = self.scale
        p = dict(prop)
        p["center"] = [c * scale for c in prop["center"]]
        p["size"] = [s * scale for s in prop["size"]]
        return p

    def _raycast_down(self, x, y, z, min_y=-2.0):
        """Find the highest static or prop surface at (x, z) below y."""
        best_top = None
        for col in self.all_static_colliders():
            top = self._collider_top_at(col, x, z)
            if top is None:
                continue
            if top <= y and (best_top is None or top > best_top):
                best_top = top
        for prop in self.props:
            top = self._prop_top_at(prop, x, z)
            if top is None:
                continue
            if top <= y and (best_top is None or top > best_top):
                best_top = top
        return best_top

    def _collider_top_at(self, col, x, z):
        cx, cy, cz = col["center"]
        sx, sy, sz = col["size"]
        rot = col.get("rotation_x", 0.0)
        if abs(x - cx) > sx * 0.5 + 0.05 or abs(z - cz) > sz * 0.5 + 0.05:
            return None
        if abs(rot) < 1e-6:
            return cy + sy * 0.5
        # Rotated about X: surface is slightly tilted; approximate with the
        # highest end of the top face.
        local_dz = (z - cz) * 1.0
        cos_t, sin_t = math.cos(rot), math.sin(rot)
        return cy + sy * 0.5 * cos_t + abs(local_dz) * sin_t

    def _prop_top_at(self, prop, x, z):
        cx, cy, cz = prop["center"]
        sx, sy, sz = prop["size"]
        if abs(x - cx) > sx * 0.5 + 0.05 or abs(z - cz) > sz * 0.5 + 0.05:
            return None
        return cy + sy * 0.5

    def _buried_surface(self, sx, sy, sz):
        """Top of any box (static or prop) whose footprint contains (sx, sz)
        and whose y-range contains the spawn point — i.e. the spawn is
        INSIDE an obstacle."""
        best = None
        for col in self.all_static_colliders():
            cx, cy, cz = col["center"]
            sx2, sy2, sz2 = col["size"]
            if abs(sx - cx) > sx2 * 0.5 + 0.05:
                continue
            if abs(sz - cz) > sz2 * 0.5 + 0.05:
                continue
            bottom = cy - sy2 * 0.5
            top = cy + sy2 * 0.5
            if bottom <= sy <= top and (best is None or top > best):
                best = top
        for prop in self.props:
            cx, cy, cz = prop["center"]
            px, py, pz = prop["size"]
            if abs(sx - cx) > px * 0.5 + 0.05:
                continue
            if abs(sz - cz) > pz * 0.5 + 0.05:
                continue
            bottom = cy - py * 0.5
            top = cy + py * 0.5
            if bottom <= sy <= top and (best is None or top > best):
                best = top
        return best

    def _validated_spawn(self, spawn_point):
        sx = float(spawn_point.get("x", 0.0))
        sz = float(spawn_point.get("z", 0.0))
        sy = float(spawn_point.get("y", LAUNCHER_TOP_Y + 0.1))
        # A spawn point buried inside an obstacle is never safe: raise it to
        # the top of the containing box instead of silently treating the
        # "no surface below" case as safe.
        buried = self._buried_surface(sx, sy, sz)
        surface = self._raycast_down(sx, sy, sz)
        if buried is not None:
            surface = buried if (surface is None or buried > surface) else surface
            if sy < surface + SPAWN_MARGIN:
                adjusted = surface + SPAWN_MARGIN
                return {"x": sx, "y": adjusted, "z": sz, "surface_y": surface,
                        "safe": False, "margin_m": SPAWN_MARGIN, "adjusted_y": adjusted}
        if surface is None:
            return {"x": sx, "y": sy, "z": sz, "surface_y": None,
                    "safe": True, "margin_m": None, "adjusted_y": None}
        margin = SPAWN_MARGIN
        safe_y = surface + margin
        safe = sy >= safe_y
        if not safe:
            adjusted = safe_y
            return {"x": sx, "y": adjusted, "z": sz, "surface_y": surface,
                    "safe": False, "margin_m": margin, "adjusted_y": adjusted}
        return {"x": sx, "y": sy, "z": sz, "surface_y": surface,
                "safe": True, "margin_m": margin, "adjusted_y": None}

    def all_static_colliders(self):
        return list(self.static_colliders)

    def _colliders_from_manifest(self):
        ground = next((c for c in self.static_colliders if c["role"] == "ground"), None)
        launcher = next((c for c in self.static_colliders if c["role"] == "launcher"), None)
        if ground is None:
            raise ValueError("world manifest missing ground collider")
        if launcher is None:
            raise ValueError("world manifest missing launcher collider")
        self.ground = ground
        self.launcher = launcher

    @classmethod
    def from_manifest(cls, manifest):
        return cls(manifest=manifest)
