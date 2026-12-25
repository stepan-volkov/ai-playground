"""Hybrid TRELLIS World builder.

Composes the `arena_trellis_hybrid` world: procedural runway geometry
(ground, launch pad, side curbs, painted distance markers, impact wall) plus
instanced TRELLIS prop meshes (instanced via physics box colliders), written
to ``assets/worlds/arena_trellis_hybrid.glb`` (static environment) and
``assets/worlds/arena_trellis_hybrid/world_manifest.json``.

Launch layout (Z increases forward along the corridor, launch pad at Z=0):

  Z =  0    Launch launch pad (elevated 1.4 m slingshot)
  Z = +10   Zone 1 - Jump ramp (prop_ramp) with flanking oil-drum clusters
  Z = +18   Zone 2 - Three breakable brick barrier walls (prop_wall, breakable)
  Z = +26   Zone 3 - Cargo crate pyramid (45 kg) + oil drums (25 kg)
  Z = +35   Zone 4 - Secondary jump ramp into a reinforced impact wall

Ramps are static geometry (baked into the environment .glb); their physics
is modelled as rotated ramp boxes matching the symmetric trough profile of
the TRELLIS ramp mesh.
"""

import json
import math
import os

from simulations.ragdoll.asset_contract import (
    AssetContractError,
    bake_world_transforms,
    bbox_of_flat,
    parse_glb_json,
    validate_glb_bytes,
)
from simulations.ragdoll.backend.assets import _build_box
from simulations.ragdoll.backend.repack import build_pbr_glb, load_pbr_source

HYBRID_WORLD_ID = "arena_trellis_hybrid"

# Layout constants (meters)
RUNWAY_WIDTH = 14.0
RUNWAY_LENGTH = 62.0
RUNWAY_CENTER_Z = 25.0
LAUNCHER_TOP_Y = 1.4
LAUNCHER_HEIGHT = 0.3
MARKER_SPACING = 10.0
MARKER_COUNT = 5
CURB_WIDTH = 0.4
CURB_HEIGHT = 0.3
CURB_OFFSET_X = 7.1
RAMP_Z_ONE = 10.0
RAMP_Z_FOUR = 35.0
RAMP_WIDTH = 2.62           # actual width of the scaled TRELLIS ramp mesh
RAMP_HALF_LEN = 2.5         # actual half-length of the scaled mesh
RAMP_ENHANCED_TORCH = False  # reserved
RAMP_RISE = 1.6             # rise of the raised end (visual)
RAMP_FLAT_BASE = 0.15       # flat trough floor height
WALL_Z = 18.0
WALL_X = (-4.0, 0.0, 4.0)
WALL_WIDTH = 3.6
WALL_HEIGHT = 1.65           # actual scaled height of the wall mesh
WALL_THICK = 0.25
PYRAMID_Z = 26.0
PYRAMID_ROW1_X = (-1.5, 0.0, 1.5)
PYRAMID_ROW2_X = (-0.75, 0.75)
PYRAMID_ROW3_X = (0.0,)
CRATE_SIZE = 1.4
CRATE_MASS = 45.0
BARREL_Z_ONE = 24.5
BARREL_Z_TWO = 27.5
BARREL_X = (-2.6, 2.6)
BARREL_MASS = 25.0
BARREL_HEIGHT = 1.2
IMPACT_WALL_Z = 47.5
IMPACT_WALL_WIDTH = 8.0
IMPACT_WALL_HEIGHT = 4.0
SPAWN_POINT = {"x": 0.0, "y": LAUNCHER_TOP_Y + 0.2, "z": 0.0}


def _ramp_slope_item(name, z, center_y=0.9, angle_deg=29.0, half_len=2.5, width=2.62):
    """Rotated ramp box approximating the symmetric ramp mesh profile.

    The mesh is a symmetric trough (raised ends, flat floor); we model it
    as two slope boxes (back and front) plus a flat trough floor.
    """
    angle = math.radians(angle_deg)
    rise = 2.0 * math.tan(angle) * half_len  # rise across half-length
    # Back half (descending toward +Z) and front half (ascending toward +Z).
    items = []
    z_lo, z_hi = z - half_len, z + half_len
    # Back slope: from (z_lo, 2.0*rise/2) down to (z, ~flat) — approximated with
    # one rotated box tilted -angle about X (+Z end dips down).
    rise_back = 1.45
    run_back = half_len
    angle_back = math.atan2(rise_back, run_back)
    slope_len_back = math.hypot(rise_back, run_back) + 0.3
    items.append({
        "name": f"{name}_back",
        "role": "ramp",
        "center": [0.0, RAMP_FLAT_BASE + rise_back / 2.0, z - run_back / 2.0],
        "size": [width, 0.25, slope_len_back],
        "rotation_x": float(angle_back),
        "color": [0.455, 0.396, 0.329],
    })
    items.append({
        "name": f"{name}_front",
        "role": "ramp",
        "center": [0.0, RAMP_FLAT_BASE + rise_back / 2.0, z + run_back / 2.0],
        "size": [width, 0.25, slope_len_back],
        "rotation_x": float(-angle_back),
        "color": [0.455, 0.396, 0.329],
    })
    items.append({
        "name": f"{name}_floor",
        "role": "ramp",
        "center": [0.0, RAMP_FLAT_BASE / 2.0, z],
        "size": [width, RAMP_FLAT_BASE, 1.0],
        "rotation_x": 0.0,
        "color": [0.455, 0.396, 0.329],
    })
    return items


def _ground():
    return {
        "name": "ground", "role": "ground",
        "center": [0.0, -0.25, RUNWAY_CENTER_Z],
        "size": [RUNWAY_WIDTH, 0.5, RUNWAY_LENGTH],
        "rotation_x": 0.0,
        "color": [0.110, 0.115, 0.125],
    }


def _launcher():
    return {
        "name": "launcher", "role": "launcher",
        "center": [0.0, LAUNCHER_TOP_Y - LAUNCHER_HEIGHT / 2.0, 0.0],
        "size": [1.6, LAUNCHER_HEIGHT, 1.2],
        "rotation_x": 0.0,
        "color": [0.396, 0.302, 0.216],
    }


def _curbs():
    items = []
    for x in (-CURB_OFFSET_X, CURB_OFFSET_X):
        items.append({
            "name": f"curb_x{x:+.1f}", "role": "curb",
            "center": [x, CURB_HEIGHT / 2.0, RUNWAY_CENTER_Z],
            "size": [CURB_WIDTH, CURB_HEIGHT, RUNWAY_LENGTH],
            "rotation_x": 0.0,
            "color": [0.46, 0.46, 0.52],
        })
    return items


def _markers():
    items = []
    for i in range(1, MARKER_COUNT + 1):
        z = i * MARKER_SPACING
        items.append({
            "name": f"marker_{i * 10}m", "role": "marker",
            "center": [5.5, 0.02, z],
            "size": [2.2, 0.04, 0.5],
            "rotation_x": 0.0,
            "color": [0.96, 0.78, 0.29],
        })
    return items


def _impact_wall():
    return {
        "name": "impact_wall", "role": "wall",
        "kind": "brick",
        "center": [0.0, IMPACT_WALL_HEIGHT / 2.0, IMPACT_WALL_Z],
        "size": [IMPACT_WALL_WIDTH, IMPACT_WALL_HEIGHT, 1.0],
        "rotation_x": 0.0,
        "color": [0.36, 0.34, 0.36],
    }


def _static_items():
    items = [_ground(), _launcher()]
    items.extend(_curbs())
    items.extend(_markers())
    items.extend(_ramp_slope_item("ramp_zone_1", RAMP_Z_ONE))
    items.extend(_ramp_slope_item("ramp_zone_4", RAMP_Z_FOUR))
    items.append(_impact_wall())
    return items


def _props():
    props = []
    # Zone 2: three breakable brick walls.
    for i, x in enumerate(WALL_X):
        props.append({
            "name": f"wall_brick_{i+1}",
            "type": "wall",
            "kind": "brick",
            "center": [x, WALL_HEIGHT / 2.0, WALL_Z],
            "size": [WALL_WIDTH, WALL_HEIGHT, WALL_THICK],
            "color": [0.74, 0.42, 0.30],
            "glb": "props/prop_wall.glb",
            "mass": 40.0 * WALL_WIDTH * WALL_HEIGHT * WALL_THICK,
        })
    # Zone 3: crate pyramid + steel drums.
    for x in PYRAMID_ROW1_X:
        props.append({"name": f"crate_r1_x{x:+.1f}", "type": "crate", "kind": "crate",
                      "center": [x, CRATE_SIZE / 2.0, PYRAMID_Z],
                      "size": [CRATE_SIZE, CRATE_SIZE, CRATE_SIZE],
                      "color": [0.62, 0.45, 0.22], "glb": "props/prop_crate.glb",
                      "mass": CRATE_MASS})
    for x in PYRAMID_ROW2_X:
        props.append({"name": f"crate_r2_x{x:+.1f}", "type": "crate", "kind": "crate",
                      "center": [x, 1.5 * CRATE_SIZE, PYRAMID_Z],
                      "size": [CRATE_SIZE, CRATE_SIZE, CRATE_SIZE],
                      "color": [0.62, 0.45, 0.22], "glb": "props/prop_crate.glb",
                      "mass": CRATE_MASS})
    for x in PYRAMID_ROW3_X:
        props.append({"name": "crate_r3_x0.0", "type": "crate", "kind": "crate",
                      "center": [x, 2.5 * CRATE_SIZE, PYRAMID_Z],
                      "size": [CRATE_SIZE, CRATE_SIZE, CRATE_SIZE],
                      "color": [0.62, 0.45, 0.22], "glb": "props/prop_crate.glb",
                      "mass": CRATE_MASS})
    for i, (x, z) in enumerate([(BARREL_X[0], BARREL_Z_ONE), (BARREL_X[1], BARREL_Z_ONE),
                                 (BARREL_X[0], BARREL_Z_TWO), (BARREL_X[1], BARREL_Z_TWO),
                                 (0.0, 27.0)]):
        props.append({"name": f"barrel_z{z:.1f}_x{x:+.1f}", "type": "barrel", "kind": "barrel",
                      "center": [x, BARREL_HEIGHT / 2.0, z],
                      "size": [0.80, BARREL_HEIGHT, 0.80],
                      "color": [0.85, 0.25, 0.22], "glb": "props/prop_barrel.glb",
                      "mass": BARREL_MASS})
    return props


def build_manifest(spawn_validation=None):
    """Return the serializable world_manifest dict for the hybrid world."""
    return {
        "world_id": HYBRID_WORLD_ID,
        "name": "TRELLIS Hybrid Proving Ground",
        "description": "Procedural 60 m dark-asphalt runway with instanced TRELLIS "
                        "props: jump ramps, breakable brick walls, crate pyramid, oil drums.",
        "environment_glb": "worlds/arena_trellis_hybrid.glb",
        "scale_meters": 1.0,
        "spawn_point": dict(SPAWN_POINT),
        "static_geometry": _static_items(),
        "props": _props(),
        "spawn_validation": spawn_validation,
        "trellis": {
            "provenance": "hybrid",
            "props_glb": ["props/prop_wall.glb", "props/prop_crate.glb", "props/prop_barrel.glb", "props/prop_ramp.glb"],
            "zones": {
                "zone_1": {"z": RAMP_Z_ONE, "type": "ramp_+_barrels"},
                "zone_2": {"z": WALL_Z, "type": "breakable_brick_walls"},
                "zone_3": {"z": PYRAMID_Z, "type": "crate_pyramid_+_drums"},
                "zone_4": {"z": RAMP_Z_FOUR, "type": "ramp_+_impact_wall"},
            },
        },
    }


def _load_prop_geometry(glb_path):
    """Load a normalized prop GLB: (positions, normals, uvs, triangles, images,
    textures, materials, samplers). Only call for already-normalized GLBs."""
    with open(glb_path, "rb") as f:
        raw = f.read()
    validate_glb_bytes(raw, expect_meshes=1)
    json_dict, bin_bytes = parse_glb_json(raw)
    baked = bake_world_transforms(json_dict, bin_bytes, per_node=True)
    records = baked["per_node"]
    if not records:
        raise AssetContractError("Prop GLB contains no geometry")
    images, textures, materials, samplers = load_pbr_source(raw)
    # Flatten to one record but keep local offset bookkeeping.
    positions = []
    normals = []
    uvs = []
    triangles = []
    for rec in records:
        base = len(positions) // 3
        positions.extend(rec["positions"])
        normals.extend(rec["normals"])
        uvs.extend(rec["uvs"])
        for (a, b, c) in rec["triangles"]:
            triangles.append((a + base, b + base, c + base))
    return positions, normals, uvs, triangles, images, textures, materials, samplers


def _build_ramp_meshes(positions, normals, uvs, triangles, z_offset):
    """Translate ramp geometry to (0, 0, z_offset) and build one mesh entry."""
    flat_positions = []
    for p in positions:
        flat_positions.append(p)
    new_positions = list(positions)
    for i in range(0, len(new_positions), 3):
        new_positions[i + 2] += z_offset
    indices = []
    for (a, b, c) in triangles:
        indices.extend((a, b, c))
    return {
        "name": "ramp",
        "positions": new_positions,
        "normals": normals,
        "uvs": uvs,
        "indices": indices,
        "extras": {"role": "ramp", "collider": "box", "world_source": "trellis"},
    }, {
        "name": "ramp",
        "mesh_index": None,  # set by caller
        "extras": {"role": "ramp", "collider": "box", "world_source": "trellis"},
    }


def build(assets_dir=None):
    """Build the hybrid world GLB + manifest. Returns the manifest dict."""
    assets_dir = assets_dir or os.path.join(
        os.path.dirname(__file__), "assets")
    manifest = build_manifest()

    # ---- GLB ----------------------------------------------------------
    # Collect meshes: procedural boxes first, then instanced ramp meshes.
    all_meshes = []
    all_nodes = []
    all_images = []
    all_textures = []
    all_materials = []
    all_samplers = []
    material_key_to_index = {}

    def _ensure_material(color, roughness=0.78, metallic=0.10):
        key = (tuple(color), roughness, metallic)
        if key in material_key_to_index:
            return material_key_to_index[key]
        idx = len(all_materials)
        all_materials.append({
            "name": f"procedural_{idx}",
            "pbrMetallicRoughness": {
                "baseColorFactor": [color[0], color[1], color[2], 1.0],
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
        })
        material_key_to_index[key] = idx
        return idx

    def _flatten(positions):
        out = []
        for v in positions:
            out.extend(v)
        return out

    def _flatten_normals(normals):
        out = []
        for n in normals:
            out.extend(n)
        return out

    def _add_box_mesh(item):
        w, h, d = item["size"]
        angle = float(item.get("rotation_x", 0.0))
        if abs(angle) > 1e-9:
            positions, normals, indices = _build_box(w, h, d, center=(0.0, 0.0, 0.0))
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            rotated = []
            for (x, y, z) in positions:
                ny = y * cos_a - z * sin_a
                nz = y * sin_a + z * cos_a
                rotated.append((x + item["center"][0],
                                ny + item["center"][1],
                                nz + item["center"][2]))
            rotated_normals = []
            for (x, y, z) in normals:
                ny = y * cos_a - z * sin_a
                nz = y * sin_a + z * cos_a
                rotated_normals.append((x, ny, nz))
            positions = rotated
            normals = rotated_normals
        else:
            positions, normals, indices = _build_box(
                w, h, d,
                center=(item["center"][0], item["center"][1], item["center"][2]))
        role = item["role"]
        extras = {"role": role, "collider": "box"}
        if item.get("kind"):
            extras["kind"] = item["kind"]
        material = _ensure_material(
            item.get("color", (0.40, 0.42, 0.47)),
            roughness=0.78, metallic=0.10)
        mesh_idx = len(all_meshes)
        all_meshes.append({
            "name": item["name"],
            "material_index": material,
            "positions": _flatten(positions),
            "normals": _flatten_normals(normals),
            "uvs": None,
            "indices": list(indices),
            "extras": extras,
        })
        all_nodes.append({"name": item["name"], "mesh_index": mesh_idx,
                          "extras": extras})

    for item in manifest["static_geometry"]:
        if item["role"] == "ramp":
            continue  # ramps rendered via instanced TRELLIS meshes below
        _add_box_mesh(item)

    # ---- Instanced TRELLIS ramp meshes (Zone 1 and Zone 4) --------------------
    prop_dir = os.path.join(assets_dir, "props")
    ramp_glb = os.path.join(prop_dir, "prop_ramp.glb")
    if not os.path.isfile(ramp_glb):
        raise AssetContractError(
            f"prop_ramp.glb not ingested at {ramp_glb!r} — run the PropIngestor first")
    ramp_pos, ramp_nrm, ramp_uv, ramp_tris, ramp_images, ramp_textures, ramp_mats, ramp_samplers = _load_prop_geometry(ramp_glb)
    ramp_material_index_in_combined = len(all_materials)
    for m in ramp_mats:
        all_materials.append(m)
    for img in ramp_images:
        all_images.append(img)
    for tex in ramp_textures:
        all_textures.append(tex)
    for smp in ramp_samplers:
        all_samplers.append(smp)
    for z_off, zone_name in ((RAMP_Z_ONE, "zone_1"), (RAMP_Z_FOUR, "zone_4")):
        positions = list(ramp_pos)
        for i in range(0, len(positions), 3):
            positions[i + 2] += z_off
        indices = []
        for (a, b, c) in ramp_tris:
            indices.extend((a, b, c))
        mesh_idx = len(all_meshes)
        all_meshes.append({
            "name": f"ramp_{zone_name}",
            "material_index": ramp_material_index_in_combined,
            "positions": positions,
            "normals": ramp_nrm,
            "uvs": ramp_uv,
            "indices": indices,
            "extras": {"role": "ramp", "world_source": "trellis", "zone": zone_name},
        })
        all_nodes.append({
            "name": f"ramp_{zone_name}",
            "mesh_index": mesh_idx,
            "extras": {"role": "ramp", "world_source": "trellis", "zone": zone_name},
        })

    # ---- Write GLB ----------------------------------------------------
    glb_bytes = build_pbr_glb(
        all_meshes, all_nodes, all_images, all_textures, all_materials, all_samplers,
        generator="ai-playground ragdoll hybrid TRELLIS world",
    )
    validate_glb_bytes(glb_bytes, expect_meshes=1)

    out_dir = os.path.join(assets_dir, "worlds", HYBRID_WORLD_ID)
    os.makedirs(out_dir, exist_ok=True)
    glb_path = os.path.join(assets_dir, "worlds", f"{HYBRID_WORLD_ID}.glb")
    tmp = glb_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(glb_bytes)
    os.replace(tmp, glb_path)

    # ---- Write manifest ------------------------------------------------
    manifest["environment_glb"] = f"worlds/{HYBRID_WORLD_ID}.glb"
    manifest["glb_sha1"] = _sha1(glb_bytes)

    manifest_path = os.path.join(out_dir, "world_manifest.json")
    tmp = manifest_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    os.replace(tmp, manifest_path)

    return manifest


def _sha1(data):
    import hashlib
    return hashlib.sha1(data).hexdigest()


def ensure_hybrid_world(assets_dir=None):
    """Build (write) + return the hybrid world manifest if the manifest or GLB
    is missing. Import assets->ingestion is done lazily so tests do not
    require a live assets dir."""
    assets_dir = assets_dir or os.path.join(
        os.path.dirname(__file__), "assets")
    manifest_path = os.path.join(assets_dir, "worlds", HYBRID_WORLD_ID, "world_manifest.json")
    glb_path = os.path.join(assets_dir, "worlds", f"{HYBRID_WORLD_ID}.glb")
    if os.path.isfile(manifest_path) and os.path.isfile(glb_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return build(assets_dir)
