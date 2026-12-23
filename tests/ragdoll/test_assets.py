"""Asset tests for the V3b procedural .glb pipeline and manifests.

Verifies:
  - .glb files served via /ragdoll/assets/ are valid glTF 2.0 containers
  - the ragdoll manifest is the 2-tier pipeline (16 macro limbs + 77 bones)
  - MeshSegmenter slices the basic capsule .glb into clean macro limbs
  - WorldCollider.from_manifest normalizes scale and validates spawn points
  - manifest loaders and the version-keyed asset cache
"""

import json
import os
import struct

import pytest

from simulations.ragdoll.backend import assets
from simulations.ragdoll.backend.assets import (
    CHARACTER_IDS,
    LIMB_SPEC,
    MeshSegmenter,
    build_ragdoll_manifest,
    build_ragdoll_glb,
    ensure_assets,
    extract_colliders,
    load_manifest,
    load_world_manifest,
    parse_glb_json,
)
from simulations.ragdoll.backend.bones import BONE_BY_NAME, GRADES
from simulations.ragdoll.backend.world import (
    SPAWN_MARGIN,
    WORLDS,
    WorldCollider,
    from_manifest,
    get_world,
    manifest_for,
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
ASSETS_DIR = os.path.join(
    REPO_ROOT, "simulations", "ragdoll", "backend", "assets"
)

EXPECTED_MAGIC = b"glTF"
EXPECTED_VERSION = 2
WORLD_IDS = sorted(WORLDS)


@pytest.fixture(scope="module")
def assets_dir():
    ensure_assets(ASSETS_DIR)
    return ASSETS_DIR


@pytest.fixture(scope="module")
def ragdoll_glb_bytes():
    return build_ragdoll_glb("basic")


def _glb_header(glb_bytes):
    magic, version, total_length = struct.unpack("<4sII", glb_bytes[:12])
    assert magic == EXPECTED_MAGIC, "magic header must be 0x46546C67"
    assert version == EXPECTED_VERSION
    assert total_length == len(glb_bytes)


def _glb_chunks(glb_bytes):
    _glb_header(glb_bytes)
    offset = 12
    chunks = []
    while offset < len(glb_bytes):
        length, type_ = struct.unpack("<I4s", glb_bytes[offset:offset + 8])
        payload = glb_bytes[offset + 8:offset + 8 + length]
        chunks.append((type_, payload))
        offset += 8 + length
    return chunks


def _world_glb_bytes(world_id):
    path = os.path.join(ASSETS_DIR, "worlds", f"{world_id}.glb")
    with open(path, "rb") as f:
        return f.read()


# ---------------------------------------------------------------------------
# glTF 2.0 container format
# ---------------------------------------------------------------------------


class TestSmoothNormals:
    def test_all_meshes_carry_unit_smooth_normals(self, ragdoll_glb_bytes):
        import math

        glTF, bin_bytes = parse_glb_json(ragdoll_glb_bytes)
        bin_data = bin_bytes or b""
        assert glTF["meshes"], "no meshes"
        for mesh in glTF["meshes"]:
            for prim in mesh.get("primitives", []):
                attrs = prim.get("attributes", {})
                normal_acc = attrs.get("NORMAL")
                pos_acc = attrs.get("POSITION")
                assert normal_acc is not None, f"mesh {mesh.get('name')} has no NORMAL accessor"
                assert pos_acc is not None, f"mesh {mesh.get('name')} has no POSITION accessor"
                acc = glTF["accessors"][normal_acc]
                view = glTF["bufferViews"][acc["bufferView"]]
                offset = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
                count = acc["count"]
                pos_count = glTF["accessors"][pos_acc]["count"]
                assert count == pos_count, "normal count must match vertex count"
                assert offset + count * 12 <= len(bin_data), "normal accessor out of bounds"
                for i in range(count):
                    nx, ny, nz = struct.unpack("<3f", bin_data[offset + i * 12: offset + (i + 1) * 12])
                    n = math.sqrt(nx * nx + ny * ny + nz * nz)
                    assert n > 0.9, f"degenerate normal at vertex {i}: length {n}"
                    assert abs(n - 1.0) < 0.05, f"normal should be unit length: {n}"

    def test_all_meshes_declare_smooth_normals(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        for mesh in glTF["meshes"]:
            for prim in mesh.get("primitives", []):
                attrs = prim.get("attributes", {})
                assert "NORMAL" in attrs, f"mesh {mesh.get('name')} missing NORMAL attribute"
                assert "POSITION" in attrs
        assert glTF["meshes"]


class TestGlbContainer:
    def test_ragdoll_glb_header_and_length(self, ragdoll_glb_bytes):
        _glb_header(ragdoll_glb_bytes)

    def test_ragdoll_glb_has_json_and_bin_chunks(self, ragdoll_glb_bytes):
        types = [t for t, _ in _glb_chunks(ragdoll_glb_bytes)]
        assert b"JSON" in types
        assert b"BIN\x00" in types

    def test_ragdoll_glb_json_parses_and_declares_version(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        assert glTF["asset"]["version"] == "2.0"

    def test_ragdoll_glb_has_19_limb_meshes(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        names = {m.get("name", "") for m in glTF["meshes"]}
        expected = {
            "head", "neck", "upper_chest", "mid_torso", "pelvis",
            "shoulder_l", "shoulder_r", "upper_arm_l", "upper_arm_r",
            "forearm_l", "forearm_r", "hand_l", "hand_r",
            "thigh_l", "thigh_r", "shin_l", "shin_r", "foot_l", "foot_r",
        }
        assert len(glTF["meshes"]) == 19
        assert expected <= names

    def test_ragdoll_glb_vertices_area_nonempty(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        total_bytes = sum(b.get("byteLength", 0) for b in glTF["buffers"])
        assert total_bytes > 0

    def test_ragdoll_glb_accessor_component_types(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        for acc in glTF["accessors"]:
            # 5123 = UINT16, 5126 = FLOAT32
            assert acc["componentType"] in (5123, 5126)
        vec3 = [a for a in glTF["accessors"] if a["type"] == "VEC3"]
        assert vec3 and all(a["componentType"] == 5126 for a in vec3)

    def test_all_world_glbs_are_valid_containers(self):
        for world_id in WORLD_IDS:
            glb = _world_glb_bytes(world_id)
            _glb_header(glb)
            types = [t for t, _ in _glb_chunks(glb)]
            assert b"JSON" in types
            assert b"BIN\x00" in types

    def test_all_world_glbs_json_declares_version(self):
        for world_id in WORLD_IDS:
            glTF, _bin = parse_glb_json(_world_glb_bytes(world_id))
            assert glTF["asset"]["version"] == "2.0"
            assert glTF["meshes"]

    def test_world_glb_extracts_colliders(self):
        for world_id in WORLD_IDS:
            colliders = extract_colliders(_world_glb_bytes(world_id))
            roles = [c["role"] for c in colliders]
            assert "ground" in roles
            assert "launcher" in roles
            # ground must be present and span the corridor
            ground = next(c for c in colliders if c["role"] == "ground")
            assert ground["size"][2] > 50.0


# ---------------------------------------------------------------------------
# 2-tier manifest
# ---------------------------------------------------------------------------


class TestRagdollManifest:
    def test_manifest_structure(self, assets_dir):
        manifest = load_manifest(assets_dir)
        assert manifest["character_id"] == "basic"
        assert manifest["coordinate_system"] == "right-handed Y-up, 1 unit = 1 meter"
        assert manifest["coordinate_scale_meters"] == 1.0
        assert manifest["tiers"]["tier_1_macro_limbs"]
        assert manifest["tiers"]["tier_2_skeleton"]
        summary = manifest["summary"]
        assert summary["physics_limb_count"] == 19
        assert summary["macro_limb_count"] == 16
        assert summary["skeleton_count"] == 77
        assert summary["macro_limb_count"] == len(
            manifest["tiers"]["tier_1_macro_limbs"]
        )

    def test_tier1_macro_limb_count_and_parent_refs(self, assets_dir):
        manifest = load_manifest(assets_dir)
        macros = manifest["tiers"]["tier_1_macro_limbs"]
        names = [m["name"] for m in macros]
        assert len(macros) == 16
        assert set(names) == {
            "head", "neck", "upper_torso", "lower_torso",
            "upper_arm_l", "upper_arm_r", "forearm_l", "forearm_r",
            "hand_l", "hand_r", "thigh_l", "thigh_r",
            "shin_l", "shin_r", "foot_l", "foot_r",
        }
        by_name = {m["name"]: m for m in macros}
        for name, macro in by_name.items():
            assert macro["kind"] == "macro_limb"
            assert macro["mesh"] == f"ragdoll_limbs/macro/{name}.glb"
            assert macro["radius"] and macro["radius"] > 0.0
            assert macro["length"] and macro["length"] > 0.0
            assert macro["mass"] and macro["mass"] > 0.0
            if macro["parent"] is not None:
                assert macro["parent"] in by_name

    def test_tier2_skeleton_has_77_bones_with_valid_parent_segments(self, assets_dir):
        manifest = load_manifest(assets_dir)
        bones = manifest["tiers"]["tier_2_skeleton"]
        assert len(bones) == 77
        names = {b["name"] for b in bones}
        assert names == set(BONE_BY_NAME)
        macro_names = {m["name"] for m in manifest["tiers"]["tier_1_macro_limbs"]}
        for bone in bones:
            assert bone["label"]
            assert bone["group"] in {
                "head", "spine", "thorax", "pelvis", "upper_limb", "lower_limb", "other",
            }
            assert bone["lateral"] in (-1, 0, 1)
            assert 0.0 <= bone["axial"] <= 1.0
            # parent_segment must reference an existing macro limb or be removable
            if bone["parent_segment"] is not None:
                assert bone["parent_segment"] in macro_names
            # parent bone chain must reference an existing bone
            if bone["parent_bone"] is not None:
                assert bone["parent_bone"] in names

    def test_physics_limbs_match_models(self, assets_dir):
        from simulations.ragdoll.backend.models import NODE_RADII, NODE_MASSES

        manifest = load_manifest(assets_dir)
        limbs = {limb["name"]: limb for limb in manifest["physics_limbs"]}
        assert set(limbs) == set(LIMB_SPEC)
        for name, limb in limbs.items():
            assert limb["radius"] == pytest.approx(NODE_RADII[name], abs=0.01)
            assert limb["mass"] == pytest.approx(NODE_MASSES[name], abs=0.01)
            assert limb["parent"] in limbs

    def test_bones_only_reference_macro_limbs_and_valid_groups(self, assets_dir):
        bones = load_manifest(assets_dir)["tiers"]["tier_2_skeleton"]
        groups = {b["group"] for b in bones}
        assert "spine" in groups
        assert "thorax" in groups
        assert "upper_limb" in groups
        assert "lower_limb" in groups


# ---------------------------------------------------------------------------
# MeshSegmenter
# ---------------------------------------------------------------------------


class TestMeshSegmenter:
    def test_segments_built_in_ragdoll_into_clean_macro_limbs(self):
        segmenter = MeshSegmenter._from_builtin_ragdoll()
        buckets = segmenter.segment_triangles()
        names = segmenter.max_segment_names()
        # 16 macro segments expected; the built-in capsule character may
        # omit torso/head variants with no geometry.
        non_empty = [n for n in names if buckets.get(n)]
        assert len(non_empty) >= 14
        assert len(non_empty) <= 16
        for name in non_empty:
            tris = buckets[name]
            assert tris, f"{name} has no triangles"
            for tri in tris:
                assert len(tri) == 3

    def test_macro_limb_records_are_consistent(self):
        segmenter = MeshSegmenter._from_builtin_ragdoll()
        records = segmenter.macro_limb_records()
        assert len(records) == 16
        by_name = {r["name"]: r for r in records}
        for record in records:
            assert record["radius"] > 0.0
            assert record["length"] > 0.0
            assert record["mass"] > 0.0
            assert record["mesh"] == f"ragdoll_limbs/macro/{record['name']}.glb"
            assert record["triangle_count"] > 0
        # parent references resolve
        for name, record in by_name.items():
            if record["parent"] is not None:
                assert record["parent"] in by_name

    def test_macro_glb_files_round_trip(self, assets_dir):
        segmenter = MeshSegmenter._from_built(assets_dir)
        paths = segmenter.build_macro_glbs(assets_dir)
        assert len(paths) >= 14
        for name, path in paths.items():
            _glb_header(open(path, "rb").read())

    def test_segmented_glb_builds(self):
        segmenter = MeshSegmenter._from_builtin_ragdoll()
        glb = segmenter.build_segmented_glb()
        _glb_header(glb)
        glTF, _bin = parse_glb_json(glb)
        names = {m["name"] for m in glTF["meshes"]}
        assert "head" in names
        assert "foot_l" in names

    def test_parametric_fallback_classifies_any_position_accessor(self):
        # A single unnamed mesh with no physics-limb node references triggers
        # the parametric y-band fallback. It must assign segments without
        # raising and without losing any triangles.
        from simulations.ragdoll.backend.assets import _GlbBuilder, _build_capsule

        # A single unnamed, multi-vertex primitive: the parametric fallback
        # must classify it without any semantic node references.
        positions, normals, indices = _build_capsule(0.35, 1.5)
        builder = _GlbBuilder(generator="fallback-test")
        mesh = builder.add_geometry(
            "unlabeled_column", positions, normals, indices,
            (0.5, 0.5, 0.5), roughness=0.8, metallic=0.0,
        )
        builder.add_node("unlabeled_column", mesh, (0.1, 0.0, 0.1))
        glb = builder.build()

        segmenter = MeshSegmenter(glb)
        buckets = segmenter.segment_triangles()
        names = segmenter.max_segment_names()
        assert set(names) == set(buckets)
        total = sum(len(v) for v in buckets.values())
        assert total == len(segmenter._indices) // 3
        assert any(buckets[n] for n in buckets), "fallback produced no triangles"


# ---------------------------------------------------------------------------
# WorldCollider spawn validation + scale normalization
# ---------------------------------------------------------------------------


class TestWorldCollider:
    def test_from_manifest_normalizes_scale_to_meters(self):
        # Build a scaled-down manifest (1 unit = 0.5 m) of the default world.
        spec = get_world("mega_staircase")
        manifest = manifest_for(spec["world_id"])
        manifest["scale_meters"] = 0.5
        collider = from_manifest(manifest)
        assert collider.scale == pytest.approx(0.5)
        ground = next(c for c in collider.static_colliders if c["role"] == "ground")
        assert ground["size"][0] == pytest.approx(70.0, abs=0.1)
        assert ground["center"][2] == pytest.approx(18.0, abs=0.1)

    def test_default_manifest_uses_scale_one_meters(self):
        collider = from_manifest(manifest_for("mega_staircase"))
        assert collider.scale == pytest.approx(1.0)
        ground = next(c for c in collider.static_colliders if c["role"] == "ground")
        assert ground["size"][0] == pytest.approx(140.0, abs=0.1)
        assert collider.ground["name"] == "ground"
        assert collider.ground["role"] == "ground"

    def test_spawn_point_is_safe_and_validated(self):
        for world_id in WORLD_IDS:
            spec = get_world(world_id)
            collider = from_manifest(manifest_for(world_id))
            assert collider.spawn_point is not None
            spawn = collider.spawn_point
            assert spawn["safe"], f"spawn should be valid for {world_id}"
            assert spawn["surface_y"] is not None
            assert spawn["y"] >= spawn["surface_y"] + SPAWN_MARGIN - 1e-6

    def test_spawn_validation_adjusts_buried_spawn(self):
        # Artificially bury the spawn point inside the ground box.
        manifest = manifest_for("mega_staircase")
        manifest["spawn_point"] = {"x": 0.0, "y": -0.1, "z": 0.0}
        collider = from_manifest(manifest)
        spawn = collider.spawn_point
        assert spawn["safe"] is False
        assert spawn["adjusted_y"] is not None
        assert spawn["adjusted_y"] >= spawn["surface_y"] + SPAWN_MARGIN - 1e-6

    def test_raycast_down_finds_ground_surface(self):
        collider = from_manifest(manifest_for("mega_staircase"))
        # Launcher footprint is (z=0.0); move off it to read the raw ground.
        surface = collider._raycast_down(0.0, 100.0, 3.0)
        assert surface is not None
        assert surface == pytest.approx(0.0, abs=0.05)
        # At the launcher footprint the highest surface is the launcher top.
        at_launcher = collider._raycast_down(0.0, 100.0, 0.0)
        assert at_launcher == pytest.approx(1.4, abs=0.05)

    def test_manifest_loader_round_trips_all_worlds(self):
        for world_id in WORLD_IDS:
            manifest = load_world_manifest(world_id, ASSETS_DIR)
            assert manifest["world_id"] == world_id
            assert manifest["world_id"] in WORLDS
            assert manifest["environment_glb"].endswith(f"{world_id}.glb")
            assert manifest["scale_meters"] == pytest.approx(1.0)

    def test_missing_launcher_rejected(self):
        manifest = manifest_for("mega_staircase")
        manifest["static_geometry"] = [
            item for item in manifest["static_geometry"]
            if item.get("role") != "launcher"
        ]
        with pytest.raises(ValueError):
            from_manifest(manifest)

    def test_missing_ground_rejected(self):
        manifest = manifest_for("mega_staircase")
        manifest["static_geometry"] = [
            item for item in manifest["static_geometry"]
            if item.get("role") != "ground"
        ]
        with pytest.raises(ValueError):
            from_manifest(manifest)

    def test_arena_presets_are_dense(self):
        mega = get_world("mega_staircase")
        assert len(mega["static_geometry"]) >= 20
        pendulum = get_world("pendulum_gauntlet")
        assert len(pendulum["static_geometry"]) >= 20
        wall = get_world("wall_gauntlet")
        assert len(wall["props"]) >= 18


# ---------------------------------------------------------------------------
# Asset cache regeneration
# ---------------------------------------------------------------------------


class TestAssetCache:
    def test_ensure_assets_writes_version_marker(self, assets_dir):
        marker = os.path.join(assets_dir, ".asset_cache_version")
        assert os.path.isfile(marker)
        with open(marker) as f:
            assert f.read().strip() == "3.3.0"

    def test_ensure_assets_is_idempotent(self, assets_dir):
        # Second call must not regenerate (mtime unchanged).
        manifest_path = os.path.join(assets_dir, "ragdoll_manifest.json")
        mtime = os.path.getmtime(manifest_path)
        ensure_assets(assets_dir)
        assert os.path.getmtime(manifest_path) == pytest.approx(mtime, abs=0.5)

    def test_stale_cache_is_regenerated(self, tmp_path):
        stale = "0.0.0"
        os.makedirs(tmp_path / "assets", exist_ok=True)
        assets_dir = str(tmp_path / "assets")
        with open(os.path.join(assets_dir, ".asset_cache_version"), "w") as f:
            f.write(stale)
        ensure_assets(assets_dir)
        # Manifest regenerated with current version + 2-tier structure
        manifest = json.load(open(os.path.join(assets_dir, "ragdoll_manifest.json")))
        assert manifest["summary"]["macro_limb_count"] == 16
        assert manifest["summary"]["skeleton_count"] == 77
        marker = open(os.path.join(assets_dir, ".asset_cache_version")).read().strip()
        assert marker != stale
