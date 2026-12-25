"""PropIngestor — Contract-enforcing ingestion for the four TRELLIS arena props.

Each normalized prop is written to ``assets/props/<prop_id>.glb`` (full-res,
PBR source preserved) plus ``assets/props/<prop_id>.collision_proxy.glb``
(decimated to <= 8,000 triangles), and registered in
``assets/props/prop_manifest.json`` (a.k.a. the pure prop index).

3D Asset Contract (per prop):
  * Coordinate System & Pivot: right-handed Y-up (+Y vertical), root node
    transforms baked into vertex positions/normals, base resting cleanly at
    Y = 0.0 m, centered laterally at X = 0.0 m and Z = 0.0 m.
  * Scale: uniform, proportional to the target proving-ground dimensions.
    The scale anchor is the target's largest dimension — the mapped mesh's
    largest span is scaled to the target's largest span. Actual post-scale
    dimensions are recorded in the manifest; they may differ from the target
    because uniform scaling preserves aspect ratio.
  * Collision proxy: deterministic stride subsampling to <= 8,000 triangles.
  * Validation: glTF 2.0 parse + non-NaN vertices + finite bounding box
    enforced before any file is written; a corrupt input leaves the
    existing assets untouched.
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
    validate_positions_flat,
)
from simulations.ragdoll.backend.repack import build_pbr_glb, load_pbr_source

PROPS_DIR = "props"
PROXY_MAX_TRIS = 8000

# Target dimensions (width X, height Y, depth Z) in meters.
TARGET_DIMS = {
    "prop_ramp": (4.5, 1.8, 5.0),
    "prop_wall": (3.6, 2.4, 0.6),
    "prop_crate": (1.4, 1.4, 1.4),
    "prop_barrel": (0.85, 1.2, 0.85),
}

PROP_META = {
    "prop_ramp": {
        "name": "Jump Ramp",
        "description": "Weathered wide landscape-style launch jump ramp (symmetric trough profile).",
        "role": "ramp",
        "mass_kg": 120.0,
    },
    "prop_wall": {
        "name": "Brick Barrier Wall",
        "description": "Weathered red-brick rectangular barrier panel, breakable on impact.",
        "role": "wall",
        "mass_kg": 40.0 * 3.6 * 2.4 * 0.6,
    },
    "prop_crate": {
        "name": "Wooden Cargo Crate",
        "description": "Rough-sawn wooden cargo crate, stackable.",
        "role": "crate",
        "mass_kg": 45.0,
    },
    "prop_barrel": {
        "name": "Steel Oil Drum",
        "description": "Dented glossy red painted steel oil drum, rolling.",
        "role": "barrel",
        "mass_kg": 25.0,
    },
}

PROPS = ("prop_ramp", "prop_wall", "prop_crate", "prop_barrel")


def _axis_map_for(spans, target):
    """Pair mesh spans (descending) with target spans (descending).

    Deterministic axis remap: the largest mesh span maps to the largest
    target dimension, the smallest to the smallest. Returns {old_axis: new_axis}
    where 0 = X (lateral), 1 = Y (vertical), 2 = Z (forward).
    """
    spans = (float(spans[0]), float(spans[1]), float(spans[2]))
    target = (float(target[0]), float(target[1]), float(target[2]))
    mesh_order = sorted(range(3), key=lambda i: -spans[i])
    target_order = sorted(range(3), key=lambda i: -target[i])
    if spans[mesh_order[0]] < 1e-6:
        raise AssetContractError("Prop mesh has no spatial extent")
    return {mesh_order[k]: target_order[k] for k in range(3)}


def _remap_positions(positions, mapping):
    out = []
    for i in range(0, len(positions), 3):
        old = (positions[i], positions[i + 1], positions[i + 2])
        new = [0.0, 0.0, 0.0]
        for old_ax, new_ax in mapping.items():
            new[new_ax] = old[old_ax]
        out.extend(new)
    return out


def _scale_flat(positions, factor):
    return [p * factor for p in positions]


def _decimate(records, max_tris=PROXY_MAX_TRIS):
    """Deterministic stride subsampling of triangle records."""
    total = sum(len(r["triangles"]) for r in records)
    if total <= max_tris:
        return [{**r, "triangles": list(r["triangles"])} for r in records]
    stride = math.ceil(total / max_tris)
    out = []
    for rec in records:
        tris = [t for j, t in enumerate(rec["triangles"]) if j % stride == 0]
        out.append({**rec, "triangles": tris})
    return out


def _combined_glb_bytes(prop_id, records, images, textures, materials, samplers, grey_proxy=False):
    """Build one combined .glb from normalized records (full PBR or gray proxy)."""
    all_positions = []
    all_normals = []
    all_uvs = []
    indices = []
    node_base = 0
    has_normals = False
    has_uvs = False
    for rec in records:
        all_positions.extend(rec["positions"])
        if rec.get("normals"):
            all_normals.extend(rec["normals"])
            has_normals = True
        if rec.get("uvs"):
            all_uvs.extend(rec["uvs"])
            has_uvs = True
        for (a, b, c) in rec["triangles"]:
            indices.extend((a + node_base, b + node_base, c + node_base))
        node_base += len(rec["positions"]) // 3
    if has_normals and len(all_normals) != len(all_positions):
        has_normals = False  # mismatched normal volume -> drop, recompute on import
    if grey_proxy:
        gray = {"name": "proxy-gray",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.55, 0.55, 0.55, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.9,
                }}
        meshes = [{
            "name": prop_id,
            "material_index": 0,
            "positions": all_positions,
            "normals": None,
            "uvs": None,
            "indices": indices,
            "extras": {"role": "collision", "prop_id": prop_id},
        }]
        nodes = [{"name": prop_id, "mesh_index": 0,
                  "extras": {"role": "collision", "prop_id": prop_id}}]
        return build_pbr_glb(meshes, nodes, [], [], [gray], [],
                            generator="ai-playground ragdoll collision proxy")
    meshes = [{
        "name": prop_id,
        "material_index": 0 if materials else None,
        "positions": all_positions,
        "normals": all_normals if has_normals else None,
        "uvs": all_uvs if has_uvs else None,
        "indices": indices,
        "extras": {"role": PROP_META[prop_id]["role"], "prop_id": prop_id},
    }]
    nodes = [{"name": prop_id, "mesh_index": 0,
              "extras": {"role": PROP_META[prop_id]["role"], "prop_id": prop_id}}]
    return build_pbr_glb(
        meshes, nodes, images, textures, materials, samplers,
        generator=f"ai-playground ragdoll prop {prop_id}",
    )


class PropIngestor:
    """Contract-enforcing ingestion pipeline for one TRELLIS prop .glb."""

    def __init__(self, prop_id, source_path, assets_dir=None):
        if prop_id not in PROPS:
            raise AssetContractError(
                f"Unknown prop_id {prop_id!r} (have: {sorted(PROPS)})")
        self.prop_id = prop_id
        self.source_path = source_path
        self.assets_dir = assets_dir or os.path.join(
            os.path.dirname(__file__), "assets")

    def _load_source(self):
        if self.source_path is None or not os.path.isfile(self.source_path):
            raise AssetContractError(
                f"Prop source .glb not found: {self.source_path!r}")
        with open(self.source_path, "rb") as f:
            return f.read()

    def _normalize_records(self, records, target_dims):
        """Remap axes, scale uniformly, translate base to Y=0, center X/Z."""
        flat = []
        for rec in records:
            flat.extend(rec["positions"])
        mn = bbox_of_flat(flat)
        if mn is None:
            raise AssetContractError("Prop mesh has no vertices")
        spans = (mn[1] - mn[0], mn[3] - mn[2], mn[5] - mn[4])
        mapping = _axis_map_for(spans, target_dims)
        mapped = []
        for rec in records:
            mapped.append({
                **rec,
                "positions": _remap_positions(rec["positions"], mapping),
                "normals": _remap_positions(rec["normals"], mapping) if rec["normals"] else [],
            })
        flat = []
        for rec in mapped:
            flat.extend(rec["positions"])
        mn = bbox_of_flat(flat)
        mapped_spans = (mn[1] - mn[0], mn[3] - mn[2], mn[5] - mn[4])
        target_max = max(target_dims)
        actual_max = max(mapped_spans)
        if actual_max < 1e-6:
            raise AssetContractError("Prop mesh has no extent after axis remap")
        scale = target_max / actual_max
        for rec in mapped:
            rec["positions"] = _scale_flat(rec["positions"], scale)
        flat = []
        for rec in mapped:
            flat.extend(rec["positions"])
        mn = bbox_of_flat(flat)
        y_min = mn[2]
        for rec in mapped:
            rec["positions"] = [
                (p - y_min if i % 3 == 1 else p)
                for i, p in enumerate(rec["positions"])
            ]
        flat = []
        for rec in mapped:
            flat.extend(rec["positions"])
        mn = bbox_of_flat(flat)
        x_center = (mn[0] + mn[1]) / 2.0
        z_center = (mn[4] + mn[5]) / 2.0
        for rec in mapped:
            rec["positions"] = [
                (p - x_center if i % 3 == 0 else (p - z_center if i % 3 == 2 else p))
                for i, p in enumerate(rec["positions"])
            ]
        flat = []
        for rec in mapped:
            flat.extend(rec["positions"])
        mn = bbox_of_flat(flat)
        spans = (mn[1] - mn[0], mn[3] - mn[2], mn[5] - mn[4])
        return mapped, spans, scale

    def _combined_glb(self, records, images, textures, materials, samplers,
                      proxy_decimated=False):
        glb_bytes = _combined_glb_bytes(
            self.prop_id, records, images, textures, materials, samplers,
            grey_proxy=proxy_decimated,
        )
        return glb_bytes

    def ingest(self):
        """Full pipeline. Returns the prop manifest entry."""
        glb_bytes = self._load_source()
        validate_glb_bytes(glb_bytes, expect_meshes=1)

        json_dict, bin_bytes = parse_glb_json(glb_bytes)
        baked = bake_world_transforms(json_dict, bin_bytes, per_node=True)
        records = baked["per_node"]
        if not records:
            raise AssetContractError("Prop .glb contains no geometry")

        images, textures, materials, samplers = load_pbr_source(glb_bytes)

        target_dims = TARGET_DIMS[self.prop_id]
        mapped, spans, scale = self._normalize_records(records, target_dims)

        # Combined-geometry validation (positions must be finite + nondegenerate).
        flat = []
        for rec in mapped:
            flat.extend(rec["positions"])
        validate_positions_flat(flat, label=f"{self.prop_id} positions")

        mn = bbox_of_flat(flat)
        if mn[2] < -1e-6:
            raise AssetContractError("Normalized prop has vertices below Y=0")
        if abs((mn[0] + mn[1]) / 2.0) > 5e-4 or abs((mn[4] + mn[5]) / 2.0) > 5e-4:
            raise AssetContractError("Normalized prop not centered at X=Z=0")

        out_dir = os.path.join(self.assets_dir, PROPS_DIR)
        os.makedirs(out_dir, exist_ok=True)

        # Full-res PBR GLB (atomic).
        full_bytes = self._combined_glb(mapped, images, textures, materials, samplers,
                                        proxy_decimated=False)
        path = os.path.join(out_dir, f"{self.prop_id}.glb")
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(full_bytes)
        os.replace(tmp, path)

        # Collision proxy (decimated, gray).
        proxy_records = _decimate([
            {**rec, "positions": list(rec["positions"]),
                    "triangles": list(rec["triangles"])}
            for rec in mapped
        ], PROXY_MAX_TRIS)
        proxy_bytes = self._combined_glb(proxy_records, None, None, None, None,
                                         proxy_decimated=True)
        proxy_path = os.path.join(out_dir, f"{self.prop_id}.collision_proxy.glb")
        tmp = proxy_path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(proxy_bytes)
        os.replace(tmp, proxy_path)

        # Validate BOTH outputs before committing the manifest.
        validate_glb_bytes(full_bytes, expect_meshes=1)
        validate_glb_bytes(proxy_bytes, expect_meshes=1)

        meta = PROP_META[self.prop_id]
        entry = {
            "prop_id": self.prop_id,
            "name": meta["name"],
            "description": meta["description"],
            "role": meta["role"],
            "target_dims_m": list(target_dims),
            "actual_dims_m": [spans[0], spans[1], spans[2]],
            "scale_factor": scale,
            "mass_kg": meta["mass_kg"],
            "materials": len(materials),
            "textures": len(textures),
            "images": len(images),
            "source_tris": sum(len(r["triangles"]) for r in mapped),
            "proxy_tris": sum(len(r["triangles"]) for r in proxy_records),
            "glb": f"props/{self.prop_id}.glb",
            "collision_proxy": f"props/{self.prop_id}.collision_proxy.glb",
            "asset_contract": "v1",
        }
        return entry



def ingest_all_props(source_dir=None, assets_dir=None):
    """Ingest ALL props and write their manifest.

    Args:
      source_dir: directory holding the raw <prop_id>.glb downloads
        (defaults to <assets_dir>/trellis/props).
      assets_dir: output asset root (defaults to the packaged assets dir).

    Returns the written prop index manifest dict.
    """
    root = assets_dir or os.path.join(os.path.dirname(__file__), "assets")
    if source_dir is None:
        source_dir = os.path.join(root, "trellis", PROPS_DIR)
    entries = []
    for prop_id in PROPS:
        ingestor = PropIngestor(prop_id, os.path.join(source_dir, f"{prop_id}.glb"),
                                assets_dir=root)
        entries.append(ingestor.ingest())
    index = {
        "version": "4.0.0",
        "props": entries,
        "summary": {
            "prop_count": len(entries),
            "triangle_counts": {e["prop_id"]: e["source_tris"] for e in entries},
            "proxy_tri_counts": {e["prop_id"]: e["proxy_tris"] for e in entries},
        },
    }
    out_dir = os.path.join(root, PROPS_DIR)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "prop_manifest.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    os.replace(tmp, path)
    return index
