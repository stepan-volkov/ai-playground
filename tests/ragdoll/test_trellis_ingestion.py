"""Offline tests for the TRELLIS .glb ingestion pipeline (V4).

All fixtures are written locally — no network or create_3d_model calls.

Covers:
  - PropIngestor normalization (arbitrary offset/scale, Y=0 base, X/Z
    centering, uniform aspect ratio, proxy decimation, corrupt-source
    rollback).
  - CharacterIngestor against a synthetic T-pose fixture (arbitrary scale,
    non-zero offset, 1.75 m height, feet at Y=0, valid combined/per-node
    /per-macro GLBs, manifest structure, local-pivot round-trip).
  - The `arena_trellis_hybrid` world manifest (16 statics + 14 props,
    zone layout, breakable walls, masses, WorldCollider load).
"""

import json
import math
import os
import struct

import pytest

from simulations.ragdoll.asset_contract import (
    AssetContractError,
    bbox_of_flat,
    parse_glb_json,
    validate_glb_bytes,
    bake_world_transforms,
)
from simulations.ragdoll.backend.assets import (
    LIMB_ORDER,
    MACRO_LIMB_DEFS,
    load_world_manifest,
)
from simulations.ragdoll.backend.character_ingestor import CharacterIngestor
from simulations.ragdoll.backend.prop_ingestor import (
    PROXY_MAX_TRIS,
    PropIngestor,
    TARGET_DIMS,
    _axis_map_for,
)
from simulations.ragdoll.backend.world import from_manifest
from tests.ragdoll.fixture_glb import (
    build_glb_for_boxes,
    build_tpose_fixture,
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
ASSETS_DIR = os.path.join(
    REPO_ROOT, "simulations", "ragdoll", "backend", "assets"
)

RAMP_FIXTURE_CENTER = (6.1, 2.4, 3.2)
RAMP_FIXTURE_SIZE = (3.0, 2.0, 1.2)


def _hand_rotate(quat, vec):
    """Independent quaternion-vector rotation (Hamilton product form)."""
    qx, qy, qz, qw = quat
    tx = 2.0 * (qy * vec[2] - qz * vec[1])
    ty = 2.0 * (qz * vec[0] - qx * vec[2])
    tz = 2.0 * (qx * vec[1] - qy * vec[0])
    return (
        vec[0] + qw * tx + (qy * tz - qz * ty),
        vec[1] + qw * ty + (qz * tx - qx * tz),
        vec[2] + qw * tz + (qx * ty - qy * tx),
    )


def _write_glb(path, glb_bytes):
    with open(path, "wb") as f:
        f.write(glb_bytes)
    return str(path)


def _glb_meshes_and_nodes(glb_bytes):
    json_dict, _bin = parse_glb_json(glb_bytes)
    return json_dict.get("meshes", []), json_dict.get("nodes", [])


# --------------------------------------------------------------------------
# PropIngestor
# --------------------------------------------------------------------------


class TestPropIngestor:
    def test_normalize_arbitrary_offsets_and_scale(self, tmp_path):
        """A raw, unnormalized fixture prop is rescaled/centered/base-pinned."""
        src_path = tmp_path / "prop_ramp.glb"
        _write_glb(
            src_path,
            build_glb_for_boxes(
                [(RAMP_FIXTURE_CENTER, RAMP_FIXTURE_SIZE)], generator="prop-test"
            ),
        )
        entry = PropIngestor("prop_ramp", str(src_path), assets_dir=str(tmp_path)).ingest()

        # The raw mesh's largest span (X=3.0) maps to the largest target
        # span (Z=5.0); uniform scaling preserves aspect ratio.
        expected_max = max(TARGET_DIMS["prop_ramp"])  # 5.0 m
        assert entry["actual_dims_m"][2] == pytest.approx(expected_max, abs=1e-3)
        assert entry["actual_dims_m"][0] == pytest.approx(
            RAMP_FIXTURE_SIZE[1] * expected_max / RAMP_FIXTURE_SIZE[0], abs=1e-3
        )
        assert entry["actual_dims_m"][1] == pytest.approx(
            RAMP_FIXTURE_SIZE[2] * expected_max / RAMP_FIXTURE_SIZE[0], abs=1e-3
        )

        # Full-res GLB validates and is centered with the base at Y=0.
        full = tmp_path / "props" / "prop_ramp.glb"
        full_bytes = open(full, "rb").read()
        validate_glb_bytes(full_bytes, expect_meshes=1)
        json_dict, _bin = parse_glb_json(full_bytes)
        baked = bake_world_transforms(json_dict, _bin, per_node=True)
        positions = []
        for rec in baked["per_node"]:
            positions.extend(rec["positions"])
        assert positions
        mn = bbox_of_flat(positions)
        assert mn[2] == pytest.approx(0.0, abs=1e-4), "base must rest at Y=0"
        assert abs((mn[0] + mn[1]) / 2.0) < 1e-3, "X not centered"
        assert abs((mn[4] + mn[5]) / 2.0) < 1e-3, "Z not centered"
        assert abs(mn[3] - entry["actual_dims_m"][1]) < 1e-3

        # Manifest-like entry shape matches the contract.
        assert entry["prop_id"] == "prop_ramp"
        assert entry["asset_contract"] == "v1"
        assert entry["mass_kg"] == pytest.approx(120.0)
        assert entry["proxy_tris"] <= PROXY_MAX_TRIS

    def test_collision_proxy_is_decimated_and_valid(self, tmp_path):
        """Proxy GLB is valid and never exceeds the triangle budget."""
        src_path = tmp_path / "prop_crate.glb"
        _write_glb(
            src_path,
            build_glb_for_boxes(
                [((3.0, 1.2, 1.6), (1.3, 1.3, 1.3))], generator="prop-test"
            ),
        )
        entry = PropIngestor("prop_crate", str(src_path), assets_dir=str(tmp_path)).ingest()

        proxy = tmp_path / "props" / "prop_crate.collision_proxy.glb"
        assert proxy.exists()
        proxy_bytes = open(proxy, "rb").read()
        validate_glb_bytes(proxy_bytes, expect_meshes=1)

        # The fixture has 12 triangles, far below the budget.
        assert entry["proxy_tris"] <= PROXY_MAX_TRIS

        # source_tris recorded and equals the analytic 12 triangles.
        assert entry["source_tris"] == 12

    def test_axis_map_rank_pairs_spans(self):
        mapping = _axis_map_for((3.0, 2.0, 1.2), TARGET_DIMS["prop_ramp"])
        # Largest mesh span (X) -> largest target span (Z).
        assert mapping[0] == 2
        # Smallest mesh span (Z) -> smallest target span (Y).
        assert mapping[2] == 1

    def test_corrupt_source_leaves_existing_assets_untouched(self, tmp_path):
        """A corrupt .glb source raises and writes nothing."""
        existing_props = tmp_path / "props"
        existing_props.mkdir()
        sentinel = existing_props / "prop_ramp.glb"
        sentinel.write_bytes(b"pre-existing sentinel - do not overwrite")
        sentinel_mtime = sentinel.stat().st_mtime_ns

        corrupt = tmp_path / "prop_ramp.glb"
        corrupt.write_bytes(b"not-a-real-glb" + b"\x00" * 64)

        with pytest.raises(AssetContractError):
            PropIngestor("prop_ramp", str(corrupt), assets_dir=str(tmp_path)).ingest()

        # Pre-existing assets untouched; no new files scattered.
        assert sentinel.read_bytes() == b"pre-existing sentinel - do not overwrite"
        assert sentinel.stat().st_mtime_ns == sentinel_mtime
        assert not (existing_props / "prop_ramp.collision_proxy.glb").exists()

    def test_missing_source_raises(self, tmp_path):
        with pytest.raises(AssetContractError):
            PropIngestor(
                "prop_barrel", str(tmp_path / "does-not-exist.glb"),
                assets_dir=str(tmp_path),
            ).ingest()


# --------------------------------------------------------------------------
# CharacterIngestor (synthetic T-pose fixture)
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tpose_assets(tmp_path_factory):
    """One ingestion per module; tests read the shared outputs."""
    tmp = tmp_path_factory.mktemp("tpose")
    src = tmp / "tpose.glb"
    build_tpose_fixture(str(src))
    assets = tmp / "assets"
    manifest = CharacterIngestor(
        str(src), assets_dir=str(assets), character_id="fixture"
    ).build()
    return src, assets, manifest


class TestCharacterIngestor:
    def test_normalized_height_and_feet(self, tpose_assets):
        _, _, manifest = tpose_assets
        assert manifest["height_normalized_m"] == pytest.approx(1.75, abs=1e-3)
        assert manifest["feet_at"] == [0.0, 0.0, 0.0]
        assert manifest["coordinate_system"] == "right-handed Y-up, 1 unit = 1 meter"
        assert manifest["physics_frame_scale"] == pytest.approx(
            manifest["height_physics_m"] / 1.75, abs=1e-6
        )

    def test_manifest_structure(self, tpose_assets):
        _, _, manifest = tpose_assets
        assert manifest["summary"]["physics_limb_count"] == 19
        assert manifest["summary"]["macro_limb_count"] == 16
        assert manifest["summary"]["skeleton_count"] >= 45
        assert len(manifest["physics_limbs"]) == 19
        assert len(manifest["tiers"]["tier_1_macro_limbs"]) == 16
        assert len(manifest["tiers"]["tier_2_skeleton"]) >= 45
        assert {limb["name"] for limb in manifest["physics_limbs"]} == set(LIMB_ORDER)
        assert {macro["name"] for macro in manifest["tiers"]["tier_1_macro_limbs"]} == {
            d[0] for d in MACRO_LIMB_DEFS
        }
        # Physics limbs carry pivot-anchor metadata.
        for limb in manifest["physics_limbs"]:
            assert limb["pivot"] == "parent"
            assert len(limb["anchor_pos"]) == 3
            assert len(limb["anchor_quat"]) == 4
            assert limb["anchor_pos"][1] >= 0.0

    def test_skeleton_bones_have_parents_and_macros(self, tpose_assets):
        _, _, manifest = tpose_assets
        bone_names = {b["name"] for b in manifest["tiers"]["tier_2_skeleton"]}
        assert len(bone_names) >= 45
        macro_names = {macro["name"] for macro in manifest["tiers"]["tier_1_macro_limbs"]}
        from simulations.ragdoll.backend.assets import macro_limb_for_node
        for bone in manifest["tiers"]["tier_2_skeleton"]:
            parent = bone.get("parent_bone")
            if parent is not None:
                assert parent in bone_names
            if bone.get("macro_limb") is not None:
                assert macro_limb_for_node(bone["macro_limb"]) in macro_names

    def test_combined_and_per_node_and_per_macro_glbs_validate(self, tpose_assets):
        _, assets, _ = tpose_assets
        combined_bytes = open(assets / "ragdoll_trellis.glb", "rb").read()
        combined_meshes, _ = _glb_meshes_and_nodes(combined_bytes)
        assert len(combined_meshes) == 19
        # Combined GLB must carry the segmented/per-node metadata.
        validate_glb_bytes(combined_bytes, expect_meshes=1)

        for name in LIMB_ORDER:
            path = assets / "ragdoll_limbs_trellis" / f"{name}.glb"
            assert path.exists(), f"missing per-node GLB for {name}"
            validate_glb_bytes(open(path, "rb").read(), expect_meshes=1)

        for macro in [d[0] for d in MACRO_LIMB_DEFS]:
            path = assets / "ragdoll_limbs_trellis" / "macro" / f"{macro}.glb"
            assert path.exists(), f"missing per-macro GLB for {macro}"
            validate_glb_bytes(open(path, "rb").read(), expect_meshes=1)

    def test_combined_glb_carries_textures(self, tpose_assets):
        # The fixture's embedded PBR textures are preserved verbatim.
        _, assets, _ = tpose_assets
        combined_bytes = open(assets / "ragdoll_trellis.glb", "rb").read()
        json_dict, _bin = parse_glb_json(combined_bytes)
        images = json_dict.get("images") or []
        assert images, "combined GLB should carry image data"
        assert all(img.get("uri", "").startswith("data:image/") for img in images)
        for name in LIMB_ORDER:
            per_node_bytes = open(assets / "ragdoll_limbs_trellis" / f"{name}.glb", "rb").read()
            per_node_json, _ = parse_glb_json(per_node_bytes)
            assert (per_node_json.get("images") or []), f"{name}: lost PBR texture"

    def test_local_frames_round_trip_into_mesh_frame(self, tpose_assets):
        """Un-apply the local frame with an independent quaternion math.

        The local geometry must resolve back into the normalized 1.75 m
        mesh frame (feet at 0) with no drift past 1.75 m or below Y=0.
        This validates the parent-joint-pivot anchor + quat + k_scale
        contract end-to-end rather than trusting the manifest alone.
        """
        _, assets, manifest = tpose_assets
        k = manifest["physics_frame_scale"]
        for limb in manifest["physics_limbs"]:
            name = limb["name"]
            glb = open(
                assets / "ragdoll_limbs_trellis" / f"{name}.glb", "rb"
            ).read()
            json_dict, bin_bytes = parse_glb_json(glb)
            validate_glb_bytes(glb, expect_meshes=1)
            baked = bake_world_transforms(json_dict, bin_bytes, per_node=True)
            flat = []
            for rec in baked["per_node"]:
                flat.extend(rec["positions"])
            anchor = limb["anchor_pos"]
            quat = limb["anchor_quat"]
            out = []
            for i in range(0, len(flat), 3):
                p = (flat[i], flat[i + 1], flat[i + 2])
                rotated = _hand_rotate(quat, (p[0] / k, p[1] / k, p[2] / k))
                out.extend([
                    anchor[0] + rotated[0],
                    anchor[1] + rotated[1],
                    anchor[2] + rotated[2],
                ])
            mn = bbox_of_flat(out)
            assert mn is not None
            assert mn[2] >= -1e-4, (
                f"{name}: geometry dips below Y=0 ({mn[2]})"
            )
            assert mn[3] <= 1.751, (
                f"{name}: geometry exceeds the 1.75 m headroom ({mn[3]})"
            )
            assert abs(mn[0]) <= 1.35 and abs(mn[1]) <= 1.35, (
                f"{name}: geometry escapes the corridor ({mn})"
            )

    def test_per_node_triangle_counts_preserved(self, tpose_assets):
        """Each physics limb GLB reports a non-zero triangle count."""
        _, assets, manifest = tpose_assets
        for limb in manifest["physics_limbs"]:
            glb = open(
                assets / "ragdoll_limbs_trellis" / f"{limb['name']}.glb", "rb"
            ).read()
            json_dict, _bin = parse_glb_json(glb)
            prim = json_dict["meshes"][0]["primitives"][0]
            accessor_idx = prim["indices"]
            accessor = json_dict["accessors"][accessor_idx]
            assert accessor["count"] > 0
            assert limb["triangle_count"] > 0


# --------------------------------------------------------------------------
# Hybrid world manifest
# --------------------------------------------------------------------------


class TestHybridWorldManifest:
    def test_loads_and_zones(self):
        manifest = load_world_manifest("arena_trellis_hybrid", ASSETS_DIR)
        assert manifest["world_id"] == "arena_trellis_hybrid"
        assert len(manifest["static_geometry"]) == 16
        assert len(manifest["props"]) == 14
        assert manifest["trellis"]["provenance"] == "hybrid"

        zones = manifest["trellis"]["zones"]
        assert zones["zone_1"]["z"] == pytest.approx(10.0)
        assert zones["zone_2"]["z"] == pytest.approx(18.0)
        assert zones["zone_3"]["z"] == pytest.approx(26.0)
        assert zones["zone_4"]["z"] == pytest.approx(35.0)

        props = manifest["props"]
        walls = [p for p in props if p["type"] == "wall"]
        assert len(walls) == 3
        assert all(p["kind"] == "brick" for p in walls)
        assert all(p.get("glb") == "props/prop_wall.glb" for p in walls)

        crates = [p for p in props if p["type"] == "crate"]
        assert len(crates) == 6
        assert all(p.get("mass") == pytest.approx(45.0) for p in crates)
        assert all(p.get("glb") == "props/prop_crate.glb" for p in crates)

        barrels = [p for p in props if p["type"] == "barrel"]
        assert len(barrels) == 5
        assert all(p.get("mass") == pytest.approx(25.0) for p in barrels)
        assert all(p.get("glb") == "props/prop_barrel.glb" for p in barrels)

    def test_prop_glbs_exist_and_validate(self):
        manifest = load_world_manifest("arena_trellis_hybrid", ASSETS_DIR)
        for prop in manifest["props"]:
            glb_rel = prop.get("glb")
            assert glb_rel, f"{prop['name']} has no glb path"
            path = os.path.join(ASSETS_DIR, glb_rel)
            assert os.path.isfile(path), f"missing prop GLB: {glb_rel}"
            validate_glb_bytes(open(path, "rb").read(), expect_meshes=1)

    def test_world_collider_loads(self):
        manifest = load_world_manifest("arena_trellis_hybrid", ASSETS_DIR)
        collider = from_manifest(manifest)
        assert collider.spawn_point is not None
        spawn = collider.spawn_point
        assert spawn["safe"], "hybrid world spawn must validate safe"
        assert spawn["y"] >= spawn["surface_y"] + 0.1 - 1e-6


class TestHybridWorldBuild:
    """End-to-end hybrid world composition from fixture-normalized props."""

    def test_build_hybrid_world_from_fixture_ramp(self, tmp_path):
        from simulations.ragdoll.backend import hybrid_world

        # Stage a fixture ramp via the same PropIngestor path production uses.
        src = tmp_path / "prop_ramp.glb"
        _write_glb(
            src,
            build_glb_for_boxes(
                [((6.1, 2.4, 3.2), (3.0, 2.0, 1.2))], generator="prop-test"
            ),
        )
        PropIngestor("prop_ramp", str(src), assets_dir=str(tmp_path)).ingest()

        manifest = hybrid_world.build(assets_dir=str(tmp_path))

        # Manifest structure
        assert manifest["world_id"] == "arena_trellis_hybrid"
        assert manifest["glb_sha1"]
        assert len(manifest["static_geometry"]) == 16
        assert len(manifest["props"]) == 14
        assert manifest["environment_glb"] == "worlds/arena_trellis_hybrid.glb"

        # World GLB exists, validates, and returns to the builder without error.
        glb_bytes = open(tmp_path / "worlds" / "arena_trellis_hybrid.glb", "rb").read()
        validate_glb_bytes(glb_bytes, expect_meshes=1)
        assert json.dumps(manifest)  # serializable

        # Collider spawn safe on the built manifest.
        collider = from_manifest(manifest)
        spawn = collider.spawn_point
        assert spawn and spawn.get("safe"), "spawn must validate safe"
        assert spawn["y"] >= spawn["surface_y"] + 0.1 - 1e-6


class TestBreakableHybridWalls:
    """Direct-impact shatter of the hybrid world's breakable brick walls."""

    def test_center_wall_shatters_on_direct_impact(self, tmp_path):
        from simulations.ragdoll.backend import hybrid_world
        from simulations.ragdoll.backend.physics import Physics

        manifest = hybrid_world.build_manifest()
        out_dir = tmp_path / "worlds" / "arena_trellis_hybrid"
        out_dir.mkdir(parents=True)
        (out_dir / "world_manifest.json").write_text(json.dumps(manifest))

        physics = Physics(
            world_id="arena_trellis_hybrid",
            character_id="basic",
            assets_dir=str(tmp_path),
        )
        assert physics.launch(velocity=(0.0, 5.5, 15.0), spin_rads=0.0)

        for _ in range(90 * 6):
            physics.step()
            if physics.settled and physics.steps > 90 * 2:
                break

        telemetry = physics.telemetry()
        # Center wall at X=0, Z=18 took the direct hit and shattered.
        assert telemetry["obstacles_smashed"] >= 1
        center = next(p for p in physics.props if p.name == "wall_brick_2")
        assert center.shattered
        assert len(physics.debris) > 0
        # Flanking walls and crates remain intact.
        flank = next(p for p in physics.props if p.name == "wall_brick_3")
        assert not flank.shattered
