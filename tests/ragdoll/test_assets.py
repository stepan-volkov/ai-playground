"""Asset tests for the V3a procedural .glb arena and ragdoll assets.

Verifies the .glb files the server serves via /ragdoll/assets/ are valid
glTF 2.0 binary containers: correct magic, non-empty vertex/index buffers,
Y-up right-handed meters, a declared manifest, and colliders extracted from
the .glb geometry itself.
"""

import math
import os
import struct

import pytest

from simulations.ragdoll.backend.assets import (
    GROUND_CENTER_Z,
    GROUND_LENGTH,
    GROUND_THICKNESS,
    GROUND_WIDTH,
    LAUNCHER_TOP_Y,
    RAMP_ANGLE_DEG,
    RAMP_LENGTH,
    RAMP_WIDTH,
    extract_colliders,
    ensure_assets,
    load_colliders,
    load_manifest,
    parse_glb_json,
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
ASSETS_DIR = os.path.join(
    REPO_ROOT, "simulations", "ragdoll", "backend", "assets"
)

EXPECTED_MAGIC = b"glTF"
EXPECTED_VERSION = 2
LBM_COUNT = 19


@pytest.fixture(scope="module")
def assets_dir():
    ensure_assets(ASSETS_DIR)
    return ASSETS_DIR


@pytest.fixture(scope="module")
def arena_glb_bytes(assets_dir):
    with open(os.path.join(assets_dir, "arena_basic.glb"), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def ragdoll_glb_bytes(assets_dir):
    with open(os.path.join(assets_dir, "ragdoll_basic.glb"), "rb") as f:
        return f.read()


@pytest.fixture(scope="module")
def manifest(assets_dir):
    return load_manifest(assets_dir)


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


# ---------------------------------------------------------------------------
# .glb container format
# ---------------------------------------------------------------------------


class TestGlbContainer:
    def test_arena_glb_magic_version_and_length(self, arena_glb_bytes):
        _glb_header(arena_glb_bytes)

    def test_ragdoll_glb_magic_version_and_length(self, ragdoll_glb_bytes):
        _glb_header(ragdoll_glb_bytes)

    def test_arena_glb_has_json_and_bin_chunks(self, arena_glb_bytes):
        chunks = _glb_chunks(arena_glb_bytes)
        types = [t for t, _ in chunks]
        assert b"JSON" in types
        assert b"BIN\x00" in types

    def test_ragdoll_glb_has_json_and_bin_chunks(self, ragdoll_glb_bytes):
        chunks = _glb_chunks(ragdoll_glb_bytes)
        types = [t for t, _ in chunks]
        assert b"JSON" in types
        assert b"BIN\x00" in types

    def test_arena_glb_json_parses_and_declares_version(self, arena_glb_bytes):
        glTF, _bin = parse_glb_json(arena_glb_bytes)
        assert glTF["asset"]["version"] == "2.0"

    def test_ragdoll_glb_json_parses_and_declares_version(
        self, ragdoll_glb_bytes
    ):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        assert glTF["asset"]["version"] == "2.0"

    def test_arena_glb_declares_meshes_with_buffers(self, arena_glb_bytes):
        glTF, _bin = parse_glb_json(arena_glb_bytes)
        assert glTF["meshes"], "arena .glb must contain at least one mesh"
        assert glTF["buffers"]
        total_bytes = sum(b.get("byteLength", 0) for b in glTF["buffers"])
        assert total_bytes > 0

    def test_arena_glb_has_nonzero_vertex_buffer(self, arena_glb_bytes):
        glTF, _bin = parse_glb_json(arena_glb_bytes)
        total_bytes = sum(b.get("byteLength", 0) for b in glTF["buffers"])
        assert total_bytes > 0

    def test_ragdoll_glb_has_19_limb_meshes(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        names = [m.get("name", "") for m in glTF["meshes"]]
        assert len(glTF["meshes"]) == LBM_COUNT
        for name in (
            "head",
            "neck",
            "upper_chest",
            "mid_torso",
            "pelvis",
            "shoulder_l",
            "shoulder_r",
            "upper_arm_l",
            "upper_arm_r",
            "forearm_l",
            "forearm_r",
            "hand_l",
            "hand_r",
            "thigh_l",
            "thigh_r",
            "shin_l",
            "shin_r",
            "foot_l",
            "foot_r",
        ):
            assert name in names

    def test_ragdoll_glb_vertex_buffer_nonempty(self, ragdoll_glb_bytes):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        total_bytes = sum(b.get("byteLength", 0) for b in glTF["buffers"])
        assert total_bytes > 0

    def test_arena_glb_accessor_components_are_float32_and_uint16(
        self, arena_glb_bytes
    ):
        # glTF 2.0 componentType: 5126 = FLOAT32, 5123 = UINT16.
        # 5125 is UINT32 (must NOT be used for float data).
        glTF, _bin = parse_glb_json(arena_glb_bytes)
        for acc in glTF["accessors"]:
            assert acc["componentType"] in (5123, 5126), (
                f"unexpected componentType {acc['componentType']} in accessor"
            )
        vec3 = [acc for acc in glTF["accessors"] if acc["type"] == "VEC3"]
        scalar = [acc for acc in glTF["accessors"] if acc["type"] == "SCALAR"]
        assert vec3, "expected VEC3 accessors in the arena .glb"
        assert scalar, "expected SCALAR accessor (indices) in the arena .glb"
        assert all(acc["componentType"] == 5126 for acc in vec3)
        assert all(acc["componentType"] == 5123 for acc in scalar)

    def test_ragdoll_glb_accessor_components_are_float32_and_uint16(
        self, ragdoll_glb_bytes
    ):
        glTF, _bin = parse_glb_json(ragdoll_glb_bytes)
        for acc in glTF["accessors"]:
            assert acc["componentType"] in (5123, 5126), (
                f"unexpected componentType {acc['componentType']} in accessor"
            )
        vec3 = [acc for acc in glTF["accessors"] if acc["type"] == "VEC3"]
        scalar = [acc for acc in glTF["accessors"] if acc["type"] == "SCALAR"]
        assert all(acc["componentType"] == 5126 for acc in vec3)
        assert all(acc["componentType"] == 5123 for acc in scalar)


# ---------------------------------------------------------------------------
# Y-up, 1 unit = 1 meter
# ---------------------------------------------------------------------------


class TestCoordinateSystem:
    def test_ragdoll_manifest_declares_y_up_meters(self, manifest):
        assert (
            manifest["coordinate_system"].lower()
            == "right-handed y-up, 1 unit = 1 meter"
        )

    def test_arena_ground_top_is_at_y_zero(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        ground = next(c for c in colliders if c["role"] == "ground")
        cx, cy, cz = ground["center"]
        sx, sy, sz = ground["size"]
        assert cy + sy / 2.0 == pytest.approx(0.0, abs=0.01)
        assert sy == pytest.approx(GROUND_THICKNESS, abs=0.01)
        assert sx == pytest.approx(GROUND_WIDTH, abs=0.5)
        assert sz == pytest.approx(GROUND_LENGTH, abs=0.5)
        assert cz == pytest.approx(GROUND_CENTER_Z, abs=1.0)

    def test_launcher_top_at_expected_height(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        launcher = next(c for c in colliders if c["role"] == "launcher")
        cy = launcher["center"][1]
        sy = launcher["size"][1]
        assert cy + sy / 2.0 == pytest.approx(LAUNCHER_TOP_Y, abs=0.01)

    def test_ramp_is_rotated(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        ramp = next(c for c in colliders if c["role"] == "ramp")
        assert ramp["rotation_x"] == pytest.approx(
            math.radians(RAMP_ANGLE_DEG), abs=0.02
        )
        assert ramp["size"][2] == pytest.approx(RAMP_LENGTH, abs=0.5)
        assert ramp["size"][0] == pytest.approx(RAMP_WIDTH, abs=0.5)

    def test_meters_are_plain_units(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        ground = next(c for c in colliders if c["role"] == "ground")
        assert ground["size"][2] > 50.0  # plain meters, not cm or unitless


# ---------------------------------------------------------------------------
# Per-limb .glb files and manifest
# ---------------------------------------------------------------------------


class TestLimbAssets:
    def test_ragdoll_basic_glb_loads_all_19_limb_meshes(
        self, ragdoll_glb_bytes
    ):
        names = {
            m["name"] for m in parse_glb_json(ragdoll_glb_bytes)[0]["meshes"]
        }
        assert {
            "head",
            "neck",
            "upper_chest",
            "mid_torso",
            "pelvis",
            "shoulder_l",
            "shoulder_r",
            "upper_arm_l",
            "upper_arm_r",
            "forearm_l",
            "forearm_r",
            "hand_l",
            "hand_r",
            "thigh_l",
            "thigh_r",
            "shin_l",
            "shin_r",
            "foot_l",
            "foot_r",
        } <= names

    def test_per_limb_glb_files_exist(self, assets_dir):
        limbs_dir = os.path.join(assets_dir, "ragdoll_limbs")
        assert os.path.isdir(limbs_dir)
        for name in (
            "head",
            "neck",
            "upper_chest",
            "mid_torso",
            "pelvis",
            "shoulder_l",
            "shoulder_r",
            "upper_arm_l",
            "upper_arm_r",
            "forearm_l",
            "forearm_r",
            "hand_l",
            "hand_r",
            "thigh_l",
            "thigh_r",
            "shin_l",
            "shin_r",
            "foot_l",
            "foot_r",
        ):
            path = os.path.join(limbs_dir, f"{name}.glb")
            assert os.path.isfile(path), f"missing per-limb asset {name}.glb"
            with open(path, "rb") as f:
                _glb_header(f.read())

    def test_manifest_structure(self, manifest):
        assert manifest["version"] == "3.0.0"
        assert (
            manifest["coordinate_system"].lower()
            == "right-handed y-up, 1 unit = 1 meter"
        )
        assert (
            isinstance(manifest["joints"], list)
            and len(manifest["joints"]) == LBM_COUNT
        )
        assert (
            isinstance(manifest["limbs"], list)
            and len(manifest["limbs"]) == LBM_COUNT
        )
        assert "basic" in manifest["source_assets"]
        assert manifest["source_assets"]["basic"] == "ragdoll_basic.glb"

    def test_manifest_limb_entries_complete(self, manifest):
        limb_by_name = {limb["name"]: limb for limb in manifest["limbs"]}
        assert len(limb_by_name) == LBM_COUNT
        for name, limb in limb_by_name.items():
            assert limb["kind"] == "capsule"
            assert limb["mesh"] == f"ragdoll_limbs/{name}.glb"
            assert limb["mesh_in_basic"] == name
            assert limb["radius"] > 0.0
            assert limb["length"] > 0.0
            assert limb["mass"] > 0.0
            assert limb["parent"] in limb_by_name
            anchor = limb["anchor"]
            assert anchor["joint"] == limb["parent"]
            assert len(anchor["axis"]) == 3
            assert len(anchor["offset"]) == 3

    def test_manifest_joints_match_limb_parents(self, manifest):
        limb_parent = {
            limb["name"]: limb["parent"] for limb in manifest["limbs"]
        }
        for joint in manifest["joints"]:
            assert limb_parent[joint["name"]] == joint["parent"]

    def test_manifest_limb_masses_match_physics(self, manifest):
        from simulations.ragdoll.backend.models import NODE_MASSES

        for limb in manifest["limbs"]:
            assert limb["mass"] == pytest.approx(
                NODE_MASSES[limb["name"]], abs=0.01
            )

    def test_manifest_limb_radii_match_physics(self, manifest):
        from simulations.ragdoll.backend.models import NODE_RADII

        for limb in manifest["limbs"]:
            assert limb["radius"] == pytest.approx(
                NODE_RADII[limb["name"]], abs=0.01
            )


# ---------------------------------------------------------------------------
# Colliders extracted from the arena .glb
# ---------------------------------------------------------------------------


class TestColliderExtraction:
    def test_collider_count_and_roles(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        roles = sorted(c["role"] for c in colliders)
        assert roles == ["ground", "launcher", "ramp"]

    def test_colliders_are_loadable(self, assets_dir):
        colliders = load_colliders(assets_dir)
        assert len(colliders) == 3
        roles = [c["role"] for c in colliders]
        assert roles[0] == "ground"  # ground sorted first

    def test_ground_collider_spans(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        ground = next(c for c in colliders if c["role"] == "ground")
        assert ground["center"][0] == pytest.approx(0.0, abs=0.01)
        assert ground["center"][2] == pytest.approx(GROUND_CENTER_Z, abs=0.01)
        assert ground["size"][0] == pytest.approx(GROUND_WIDTH, abs=0.5)
        assert ground["size"][2] == pytest.approx(GROUND_LENGTH, abs=0.5)

    def test_launcher_collider_position(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        launcher = next(c for c in colliders if c["role"] == "launcher")
        cx, cy, cz = launcher["center"]
        assert cx == pytest.approx(0.0, abs=0.05)
        assert cz == pytest.approx(0.0, abs=0.05)
        assert cy == pytest.approx(LAUNCHER_TOP_Y - 0.15, abs=0.1)

    def test_markers_excluded_from_physics_colliders(self, arena_glb_bytes):
        colliders = extract_colliders(arena_glb_bytes)
        names = [c.get("name", "") for c in colliders]
        assert not any("marker" in n for n in names)

    def test_glb_assets_returned_by_ensure(self, assets_dir):
        assert os.path.isfile(os.path.join(assets_dir, "arena_basic.glb"))
        assert os.path.isfile(os.path.join(assets_dir, "ragdoll_basic.glb"))
        assert os.path.isfile(
            os.path.join(assets_dir, "ragdoll_manifest.json")
        )

    def test_built_glb_has_valid_json_payload(self, arena_glb_bytes):
        glTF, _bin = parse_glb_json(arena_glb_bytes)
        assert "nodes" in glTF
        assert "meshes" in glTF
        marker_meshes = [
            m for m in glTF["meshes"] if "marker" in m.get("name", "")
        ]
        assert (
            marker_meshes
        ), "expected distance-marker meshes in the arena .glb"
