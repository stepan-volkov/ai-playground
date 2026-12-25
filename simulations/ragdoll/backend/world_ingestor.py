"""Contract-enforcing ingestion pipeline for TRELLIS-generated arena worlds.

Every downloaded .glb is run through this module before being written to a
manifest and hot-loaded. The 3D Asset Contract (see asset_contract.py) is
enforced:

  * right-handed Y-up (+Y = vertical up, 1.0 unit = 1.0 m) and +Z forward
    (launch corridor runs along +Z, character faces +Z);
  * arena bounding box normalized to ~40.0 m along the +Z corridor,
    preserving uniform aspect ratio (uniform scale, no anisotropic remap);
  * minimum terrain elevation at the launch end rests cleanly at Y = 0.0 m
    (launch-end strip with centroids in z in [0, 4.0]), centered laterally at
    X = 0.0 m, launch zone near Z = 0.0 m;
  * collision proxy decimated to <= 8,000 triangles for fast physics raycasts
    while the full high-res .glb keeps its own PBR materials/textures;
  * safe spawn raycast downward near (X = 0.0, Z = 2.0) with verified forward
    clearance (>= 10 m unobstructed line-of-sight along +Z).

Validation failures raise AssetContractError and leave every existing
manifest and .glb untouched (atomic rollback): files are only committed
after the full-res geometry validates, and only inside temp directories.
"""

import json
import math
import os
import tempfile

from simulations.ragdoll.asset_contract import (
    AssetContractError,
    bake_world_transforms,
    bbox_of_flat,
    parse_glb_json,
    validate_glb_bytes,
    validate_positions_flat,
)
from simulations.ragdoll.backend.repack import build_pbr_glb, load_pbr_source

CORRIDOR_LENGTH_M = 40.0
LAUNCH_ZONE_STRIP_M = 4.0
COLLISION_PROXY_MAX_TRIS = 8000
SAFE_SPAWN_Z = 2.0
SAFE_SPAWN_Z_WINDOW = (1.0, 3.2)
MIN_CLEARANCE_M = 10.0
DEFAULT_MAX_WORLD_HEIGHT_M = 25.0

PROXY_GRAY_MATERIAL_FACTOR = [0.45, 0.45, 0.45, 1.0]


# ------------------------------------------------------------------------------
# Axis remapping (permutation only, no rotations or anisotropic scaling)
# ------------------------------------------------------------------------------
def _axis_mapping(spans):
    """Map (largest span -> Z corridor, smallest span -> Y up, rest -> X)."""
    spans = (float(spans[0]), float(spans[1]), float(spans[2]))
    order = sorted(range(3), key=lambda i: -spans[i])
    corridor_old, lateral_old, vertical_old = order[0], order[1], order[2]
    if spans[corridor_old] < 1e-6:
        raise AssetContractError("World has no corridor span (degenerate mesh)")
    return {
        "corridor": corridor_old,
        "lateral": lateral_old,
        "vertical": vertical_old,
        "to_new": {corridor_old: 2, lateral_old: 0, vertical_old: 1},
    }


def _remap_positions(positions, mapping):
    to_new = mapping["to_new"]
    out = []
    for i in range(0, len(positions), 3):
        old = (positions[i], positions[i + 1], positions[i + 2])
        new = [0.0, 0.0, 0.0]
        for old_ax, new_ax in to_new.items():
            new[new_ax] = old[old_ax]
        out.append(new[0])
        out.append(new[1])
        out.append(new[2])
    return out


def _remap_normals(normals, mapping):
    return _remap_positions(normals, mapping)


# ------------------------------------------------------------------------------
# Raycasts (pure Python, global flat positions)
# ------------------------------------------------------------------------------
def _downcast(positions, tris, x, z, y_max, y_min=-5.0):
    """Down-ray from (x, y_max, z); returns the top surface Y or None."""
    best = None
    for (a, b, c) in tris:
        ax = positions[a * 3]
        ay = positions[a * 3 + 1]
        az = positions[a * 3 + 2]
        bx = positions[b * 3]
        by = positions[b * 3 + 1]
        bz = positions[b * 3 + 2]
        cx = positions[c * 3]
        cy = positions[c * 3 + 1]
        cz = positions[c * 3 + 2]
        z_lo = min(az, bz, cz)
        z_hi = max(az, bz, cz)
        if z < z_lo or z > z_hi:
            continue
        x_lo = min(ax, bx, cx)
        x_hi = max(ax, bx, cx)
        if x < x_lo or x > x_hi:
            continue
        ex = bx - ax
        ey = by - ay
        ez = bz - az
        fx = cx - ax
        fy = cy - ay
        fz = cz - az
        nx = ey * fz - ez * fy
        ny = ez * fx - ex * fz
        nz = ex * fy - ey * fx
        nn = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nn < 1e-12:
            continue
        nx /= nn
        ny /= nn
        nz /= nn
        if ny <= 0.05:
            continue
        const = nx * ax + ny * ay + nz * az
        denom = -ny
        t = (const - (nx * x + ny * y_max + nz * z)) / denom
        if t < 0.0:
            continue
        hit_y = y_max - t
        if hit_y < y_min:
            continue
        wx = x - ax
        wy = hit_y - ay
        wz = z - az
        dot_e = ex * ex + ey * ey + ez * ez
        if dot_e < 1e-12:
            continue
        dot_e_f = ex * fx + ey * fy + ez * fz
        dot_f = fx * fx + fy * fy + fz * fz
        dot_w_e = wx * ex + wy * ey + wz * ez
        dot_w_f = wx * fx + wy * fy + wz * fz
        denom2 = dot_e * dot_f - dot_e_f * dot_e_f
        if abs(denom2) < 1e-12:
            continue
        u = (dot_w_e * dot_f - dot_e_f * dot_w_f) / denom2
        v = (dot_e * dot_w_f - dot_e_f * dot_w_e) / denom2
        if u < -1e-4 or v < -1e-4 or u + v > 1.0 + 1e-4:
            continue
        if best is None or hit_y > best:
            best = hit_y
    return best


def _forward_clearance(positions, tris, x, y, z, max_distance):
    """Ray along +Z from (x, y, z); returns first-hit distance or inf."""
    best = float("inf")
    for (a, b, c) in tris:
        ax = positions[a * 3]
        ay = positions[a * 3 + 1]
        az = positions[a * 3 + 2]
        bx = positions[b * 3]
        by = positions[b * 3 + 1]
        bz = positions[b * 3 + 2]
        cx = positions[c * 3]
        cy = positions[c * 3 + 1]
        cz = positions[c * 3 + 2]
        z_lo = min(az, bz, cz)
        z_hi = max(az, bz, cz)
        if z_hi <= z or z_lo >= z + max_distance:
            continue
        x_lo = min(ax, bx, cx)
        x_hi = max(ax, bx, cx)
        if x < x_lo - 0.05 or x > x_hi + 0.05:
            continue
        ex = bx - ax
        ey = by - ay
        ez = bz - az
        fx = cx - ax
        fy = cy - ay
        fz = cz - az
        nx = ey * fz - ez * fy
        ny = ez * fx - ex * fz
        nz = ex * fy - ey * fx
        nn = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nn < 1e-12:
            continue
        nx /= nn
        ny /= nn
        nz /= nn
        if abs(nz) < 0.05:
            continue
        const = nx * ax + ny * ay + nz * az
        denom = nz  # ray direction (0, 0, 1)
        t = (const - (nz * z + nx * x + ny * y)) / denom
        if t <= 0.0 or t > max_distance:
            continue
        wx = x - ax
        wy = y - ay
        wz = (z + t) - az
        dot_e = ex * ex + ey * ey + ez * ez
        if dot_e < 1e-12:
            continue
        dot_e_f = ex * fx + ey * fy + ez * fz
        dot_f = fx * fx + fy * fy + fz * fz
        dot_w_e = wx * ex + wy * ey + wz * ez
        dot_w_f = wx * fx + wy * fy + wz * fz
        denom2 = dot_e * dot_f - dot_e_f * dot_e_f
        if abs(denom2) < 1e-12:
            continue
        u = (dot_w_e * dot_f - dot_e_f * dot_w_f) / denom2
        v = (dot_e * dot_w_f - dot_e_f * dot_w_e) / denom2
        if u < -1e-4 or v < -1e-4 or u + v > 1.0 + 1e-4:
            continue
        if t < best:
            best = t
    return best


def _strip_tris(tris, positions, z0, z1, upward_only=False, overlap=False):
    """Indices of triangles overlapping the launch-end strip.

    When overlap is set, any triangle whose z-range intersects [z0, z1) is
    selected (centroid may lie outside the strip — e.g. a long flat runway).
    When upward_only is set, only faces whose normal points upward (ny > 0.05)
    are selected — used for the floor datum so the mesh bottom does not drag
    the datum below the terrain surface.
    """
    out = []
    for tri_idx, (a, b, c) in enumerate(tris):
        az = positions[a * 3 + 2]
        bz = positions[b * 3 + 2]
        cz = positions[c * 3 + 2]
        if overlap:
            if max(az, bz, cz) <= z0 or min(az, bz, cz) >= z1:
                continue
        else:
            centroid_z = (az + bz + cz) / 3.0
            if not (z0 <= centroid_z < z1):
                continue
        ax = positions[a * 3]
        ay = positions[a * 3 + 1]
        az = positions[a * 3 + 2]
        bx = positions[b * 3]
        by = positions[b * 3 + 1]
        bz = positions[b * 3 + 2]
        cx = positions[c * 3]
        cy = positions[c * 3 + 1]
        cz_ = positions[c * 3 + 2]
        ex = bx - ax
        ey = by - ay
        ez = bz - az
        fx = cx - ax
        fy = cy - ay
        fz = cz_ - az
        nx = ey * fz - ez * fy
        ny = ez * fx - ex * fz
        nz = ex * fy - ey * fx
        nn = math.sqrt(nx * nx + ny * ny + nz * nz)
        if upward_only:
            if nn < 1e-12 or (ny / nn) <= 0.05:
                continue
        out.append(tri_idx)
    return out


def _safe_spawn_scan(positions, tris, z_window=SAFE_SPAWN_Z_WINDOW, z_step=0.5,
                     minimum_clearance=MIN_CLEARANCE_M):
    """Lowest anchor height in the window with >= minimum_clearance forwards."""
    candidates = []
    z = z_window[0]
    while z <= z_window[1] + 1e-9:
        candidates.append(z)
        z += z_step
    for z in candidates:
        surface = _downcast(positions, tris, 0.0, z, 60.0)
        if surface is None:
            continue
        height = max(1.5, surface + 0.2)
        while height <= surface + 10.0:
            clear = _forward_clearance(positions, tris, 0.0, height, z, 12.0)
            if clear >= minimum_clearance:
                return {
                    "z": z,
                    "y": height,
                    "surface_y": surface,
                    "clearance_distance": clear if math.isfinite(clear) else 12.0,
                    "method": "safe_spawn_scan",
                }
            height += 0.5
    return None


def _compact_record(rec):
    """Drop vertices not referenced by the record's triangles."""
    used = set()
    for (a, b, c) in rec["triangles"]:
        used.add(a)
        used.add(b)
        used.add(c)
    old_to_new = {}
    new_pos = []
    new_nrm = []
    new_uv = []
    for v in sorted(used):
        new_idx = len(old_to_new)
        old_to_new[v] = new_idx
        new_pos.append(rec["positions"][v * 3])
        new_pos.append(rec["positions"][v * 3 + 1])
        new_pos.append(rec["positions"][v * 3 + 2])
        if rec["normals"]:
            new_nrm.append(rec["normals"][v * 3])
            new_nrm.append(rec["normals"][v * 3 + 1])
            new_nrm.append(rec["normals"][v * 3 + 2])
        if rec["uvs"]:
            new_uv.append(rec["uvs"][v * 2])
            new_uv.append(rec["uvs"][v * 2 + 1])
    new_tris = []
    for (a, b, c) in rec["triangles"]:
        new_tris.append((old_to_new[a], old_to_new[b], old_to_new[c]))
    return {
        **rec,
        "positions": new_pos,
        "normals": new_nrm,
        "uvs": new_uv,
        "triangles": new_tris,
    }


def _decimate(records, max_tris=COLLISION_PROXY_MAX_TRIS):
    """Deterministic stride subsampling of the record triangles."""
    total = sum(len(r["triangles"]) for r in records)
    if total <= max_tris:
        return [_compact_record(r) for r in records]
    stride = math.ceil(total / max_tris)
    kept = []
    for rec in records:
        tris = [t for j, t in enumerate(rec["triangles"]) if j % stride == 0]
        kept.append({**rec, "triangles": tris})
    return [_compact_record(r) for r in kept]


def _build_world_glb(records, images, textures, materials, samplers, world_id):
    meshes = []
    nodes = []
    for rec in records:
        positions = rec["positions"]
        normals = rec["normals"] if rec["normals"] else None
        uvs = rec["uvs"] if rec["uvs"] else None
        tris = rec["triangles"]
        indices = [i for tri in tris for i in tri]
        meshes.append({
            "name": rec["name"],
            "material_index": rec.get("material"),
            "positions": positions,
            "normals": normals,
            "uvs": uvs,
            "indices": indices,
        })
        nodes.append({
            "name": rec["name"],
            "mesh_index": len(meshes) - 1,
            "extras": {"role": "wall", "world_source": "trellis",
                       "world_node": rec["name"]},
        })
    return build_pbr_glb(meshes, nodes, images, textures, materials, samplers,
                         generator=f"ai-playground ragdoll world {world_id}")


def _build_proxy_glb(records):
    meshes = []
    for rec in records:
        positions = rec["positions"]
        normals = rec["normals"] if rec["normals"] else None
        indices = [i for tri in rec["triangles"] for i in tri]
        meshes.append({
            "name": rec["name"],
            "material_index": None,
            "positions": positions,
            "normals": normals,
            "uvs": None,
            "indices": indices,
        })
    nodes = [{"name": m["name"], "mesh_index": i} for i, m in enumerate(meshes)]
    gray = {"name": "proxy-gray",
            "pbrMetallicRoughness": {
                "baseColorFactor": PROXY_GRAY_MATERIAL_FACTOR,
                "metallicFactor": 0.0,
                "roughnessFactor": 0.9,
            }}
    return build_pbr_glb(meshes, nodes, [], [], [gray], [],
                         generator="ai-playground ragdoll collision proxy")


def _write_atomic(path, data):
    tmp_dir = os.path.dirname(path)
    os.makedirs(tmp_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".glb", dir=tmp_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _flat_of_records(records):
    positions = []
    tris = []
    for rec in records:
        base = len(positions) // 3
        for i in range(0, len(rec["positions"]), 3):
            positions.append(rec["positions"][i])
            positions.append(rec["positions"][i + 1])
            positions.append(rec["positions"][i + 2])
        for (a, b, c) in rec["triangles"]:
            tris.append((base + a, base + b, base + c))
    return positions, tris


class WorldIngestor:
    """Contract-enforcing ingestion of a TRELLIS .glb arena into a manifest."""

    def __init__(self, world_id="trellis_arena", assets_dir=None, source_path=None):
        self.world_id = world_id
        self.assets_dir = assets_dir or os.path.join(os.path.dirname(__file__), "assets")
        self.source_path = source_path

    def _load_source(self):
        if self.source_path is None:
            raise AssetContractError("WorldIngestor.source_path is required")
        with open(self.source_path, "rb") as f:
            return f.read()

    def ingest(self):
        """Full pipeline. Returns the manifest dict written to disk."""
        glb_bytes = self._load_source()
        self._validated = validate_glb_bytes(glb_bytes, expect_meshes=1)

        json_dict, bin_bytes = parse_glb_json(glb_bytes)
        baked = bake_world_transforms(json_dict, bin_bytes, per_node=True)
        records = baked["per_node"]
        if not records:
            raise AssetContractError("World .glb contains no geometry")

        images, textures, materials, samplers = load_pbr_source(glb_bytes)

        # ---- axis remap  -----------------------------------------------
        positions = []
        for rec in records:
            positions.extend(rec["positions"])
        mn = bbox_of_flat(positions)
        span_x = mn[1] - mn[0]
        span_y = mn[3] - mn[2]
        span_z = mn[5] - mn[4]
        if span_x < 1e-6 and span_z < 1e-6:
            raise AssetContractError("World mesh has near-zero span in two axes")
        mapping = _axis_mapping((span_x, span_y, span_z))

        new_records = []
        for rec in records:
            new_rec = {
                **rec,
                "positions": _remap_positions(rec["positions"], mapping),
                "normals": _remap_normals(rec["normals"], mapping) if rec["normals"] else [],
            }
            new_records.append(new_rec)

        # ---- uniform scale  ---------------------------------------------
        positions, _ = _flat_of_records(new_records)
        mn = bbox_of_flat(positions)
        corridor_span = mn[5] - mn[4]
        if corridor_span < 1e-6:
            raise AssetContractError("World has no corridor span after remap")
        scale = CORRIDOR_LENGTH_M / corridor_span
        for rec in new_records:
            rec["positions"] = [p * scale for p in rec["positions"]]
        positions, _ = _flat_of_records(new_records)

        # ---- corridor translation: min Z -> 0  --------------------------
        mn = bbox_of_flat(positions)
        z_min = mn[4]
        for rec in new_records:
            rec["positions"] = [
                (p - z_min if i % 3 == 2 else p)
                for i, p in enumerate(rec["positions"])
            ]
        positions, _ = _flat_of_records(new_records)

        # ---- launch-end floor datum (min strip Y -> 0)  -----------------
        strip_idx = _strip_tris(_flat_of_records(new_records)[1], positions, 0.0, LAUNCH_ZONE_STRIP_M, upward_only=True, overlap=True)
        if not strip_idx:
            raise AssetContractError(
                "No triangles found in the launch-end strip (z in [0, 4.0])")
        y_min = float("inf")
        tris = _flat_of_records(new_records)[1]
        for tri_idx in strip_idx:
            a, b, _c = tris[tri_idx]
            for v in (a, b):
                y = positions[v * 3 + 1]
                if y < y_min:
                    y_min = y
        if not math.isfinite(y_min):
            raise AssetContractError("Launch-end strip has no finite Y")
        for rec in new_records:
            rec["positions"] = [
                (p - y_min if i % 3 == 1 else p)
                for i, p in enumerate(rec["positions"])
            ]
        positions, tris = _flat_of_records(new_records)

        # ---- lateral centering (strip centroid X -> 0) ------------------
        strip_idx = _strip_tris(tris, positions, 0.0, LAUNCH_ZONE_STRIP_M, overlap=True)
        if not strip_idx:
            raise AssetContractError("No triangles found in the launch-end strip")
        x_lo = float("inf")
        x_hi = float("-inf")
        for tri_idx in strip_idx:
            a, b, c = tris[tri_idx]
            for v in (a, b, c):
                x = positions[v * 3]
                if x < x_lo:
                    x_lo = x
                if x > x_hi:
                    x_hi = x
        lateral_center = (x_lo + x_hi) / 2.0
        if not math.isfinite(lateral_center):
            raise AssetContractError("Launch-end lateral bounds not finite")
        for rec in new_records:
            rec["positions"] = [
                (p - lateral_center if i % 3 == 0 else p)
                for i, p in enumerate(rec["positions"])
            ]
        positions, tris = _flat_of_records(new_records)

        # ---- validation  ------------------------------------------------
        validate_positions_flat(positions, label="world positions (normalized)")
        mn = bbox_of_flat(positions)
        corridor_len = mn[5] - mn[4]
        height = mn[3] - mn[2]
        if corridor_len < 20.0 or corridor_len > 45.0:
            raise AssetContractError(
                f"Corridor length {corridor_len:.3f} m out of bounds [20, 45]")
        if height < 0.3 or height > DEFAULT_MAX_WORLD_HEIGHT_M:
            raise AssetContractError(
                f"World height {height:.3f} m out of bounds [0.3, {DEFAULT_MAX_WORLD_HEIGHT_M}]")

        # ---- collision proxy decimation  --------------------------------
        proxy_records = _decimate([
            {**r, "positions": list(r["positions"]),
                   "normals": list(r["normals"]),
                   "uvs": list(r["uvs"])}
            for r in new_records], COLLISION_PROXY_MAX_TRIS)

        # ---- safe spawn raycast  -----------------------------------------
        spawn = _safe_spawn_scan(positions, tris)
        if spawn is None:
            raise AssetContractError(
                "Safe spawn raycast failed: no anchor z in "
                f"{SAFE_SPAWN_Z_WINDOW} with >= {MIN_CLEARANCE_M} m forward clearance")

        # ---- write artifacts atomically  --------------------------------
        out_dir = os.path.join(self.assets_dir, "worlds", self.world_id)
        os.makedirs(out_dir, exist_ok=True)
        out_glb = os.path.join(self.assets_dir, "worlds", f"{self.world_id}.glb")
        proxy_glb = os.path.join(
            self.assets_dir, "worlds", f"{self.world_id}.collision_proxy.glb")
        manifest_path = os.path.join(out_dir, "world_manifest.json")

        full_res_bytes = _build_world_glb(
            new_records, images, textures, materials, samplers, self.world_id)
        validate_glb_bytes(full_res_bytes, expect_meshes=1)

        proxy_bytes = _build_proxy_glb(proxy_records)

        _write_atomic(out_glb, full_res_bytes)
        _write_atomic(proxy_glb, proxy_bytes)

        manifest = _build_manifest(
            self.world_id, spawn, height, mn, new_records, proxy_records,
            corridor_len, mapping)
        _write_atomic(manifest_path,
                      json.dumps(manifest, indent=2).encode("utf-8"))
        return manifest


def _build_manifest(world_id, spawn, height, mn, records, proxy_records,
                    corridor_len, mapping):
    anchor_y = spawn["y"]
    anchor_z = spawn["z"]
    width = max(24.0, mn[1] - mn[0])
    ground = {
        "name": "ground",
        "role": "ground",
        "center": [0.0, -0.25, 20.0],
        "size": [width, 0.5, 40.0],
        "rotation_x": 0.0,
    }
    launcher = {
        "name": "launcher",
        "role": "launcher",
        "center": [0.0, anchor_y - 0.25, anchor_z],
        "size": [1.6, 0.3, 1.2],
        "rotation_x": 0.0,
    }
    proxy_tri_count = sum(len(r["triangles"]) for r in proxy_records)
    return {
        "world_id": world_id,
        "name": "TRELLIS Arena",
        "description": "Photorealistic TRELLIS-generated arena, ingested via the "
                       "3D Asset Contract (1.0 unit = 1.0 m, right-handed Y-up, "
                       "+Z corridor, ~40 m launch corridor).",
        "environment_glb": f"worlds/{world_id}.glb",
        "full_res_glb": f"worlds/{world_id}.glb",
        "collision_proxy_glb": f"worlds/{world_id}.collision_proxy.glb",
        "scale_meters": 1.0,
        "spawn_point": {"x": 0.0, "y": anchor_y, "z": anchor_z},
        "static_geometry": [ground, launcher],
        "props": [],
        "spawn_validation": {
            "method": "safe_spawn_scan",
            "surface_y": spawn["surface_y"],
            "anchor_y": anchor_y,
            "anchor_z": anchor_z,
            "clearance_distance": spawn["clearance_distance"],
        },
        "diagnostics": {
            "corridor_length_m": corridor_len,
            "height_m": height,
            "proxy_triangles": proxy_tri_count,
            "full_res_mesh_count": len(records),
            "axes": {
                "corridor_axis": mapping["corridor"],
                "lateral_axis": mapping["lateral"],
                "vertical_axis": mapping["vertical"],
            },
        },
    }
