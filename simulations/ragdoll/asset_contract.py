"""3D Asset Contract for locally-ingested TRELLIS .glb assets.

Enforced before a downloaded mesh is written into the manifest, hot-loaded
or handed to the physics engine. Contract sources:

- Coordinate system: right-handed, Y-up (+Y = vertical up, 1.0 unit = 1.0 m),
  +Z forward (the launch corridor runs along +Z; the character faces +Z).
- Arena world: normalize the bounding box so the corridor is ~40.0 m along +Z
  (uniform aspect ratio preserved), floor datum = minimum terrain elevation at
  the launch end (near Z = 0) rests at Y = 0.0 m, laterally centered at X = 0,
  launch zone near Z = 0.0 m.
- Ragdoll character: normalize total height (max_y - min_y) to 1.75 m, centered
  at (X = 0.0, Z = 0.0) with feet resting at Y = 0.0 m.
- All root node transforms are baked into vertex positions/normals, so no
  hidden scale/rotation matrices remain on scene nodes.
- Every .glb must pass glTF 2.0 header checks, non-NaN vertices and finite
  bounding boxes before it is committed to a manifest (corrupt files roll back
  to the active V3 procedural assets).
"""

import json
import math
import struct

# Contract constants
CORRIDOR_LENGTH_M = 40.0
CHARACTER_HEIGHT_M = 1.75
COLLISION_PROXY_MAX_TRIS = 8000
SAFE_SPAWN_Z_MIN = 1.0
SAFE_SPAWN_Z_MAX = 30.0
SAFE_SPAWN_TARGET_Z = 2.0
SAFE_SPAWN_FORWARD_CLEARANCE_M = 10.0
SAFE_SPAWN_MARGIN_M = 0.10
SAFE_SPAWN_ANCHOR_STEP_M = 0.25
SAFE_SPAWN_MAX_ANCHOR_HEIGHT_M = 10.0

GLTF_MAGIC = b"glTF"
GLTF_VERSION = 2
_JSON_CHUNK_TYPE = 0x4E4F534A  # "JSON"
_BIN_CHUNK_TYPE = 0x004E4942  # "BIN\0"

_COMPONENT_TYPE_FLOAT32 = 5126
_COMPONENT_TYPE_UINT16 = 5123
_COMPONENT_TYPE_UINT32 = 5125


class AssetContractError(ValueError):
    """Raised when an asset fails the 3D Asset Contract validation."""


def parse_glb_json(glb_bytes):
    """Parse a .glb file into (parsed JSON chunk, bin chunk bytes)."""
    if len(glb_bytes) < 12:
        raise AssetContractError(f"Not a .glb file: too short ({len(glb_bytes)} bytes)")
    magic, version, total_length = struct.unpack("<4sII", glb_bytes[:12])
    if magic != GLTF_MAGIC:
        raise AssetContractError(f"Not a .glb file: bad magic {magic!r}")
    if version != GLTF_VERSION:
        raise AssetContractError(
            f"Not a .glb file: glTF version {version} (expected {GLTF_VERSION})")
    if total_length != len(glb_bytes):
        raise AssetContractError(
            f"Not a .glb file: length mismatch (header says {total_length}, file is {len(glb_bytes)})")
    offset = 12
    json_bytes = None
    bin_bytes = None
    while offset + 8 <= len(glb_bytes):
        chunk_length = struct.unpack("<I", glb_bytes[offset:offset + 4])[0]
        chunk_type = struct.unpack("<I", glb_bytes[offset + 4:offset + 8])[0]
        chunk = glb_bytes[offset + 8:offset + 8 + chunk_length]
        if chunk_type == _JSON_CHUNK_TYPE:
            # Chunks are padded with NUL bytes / spaces per the glTF spec.
            json_bytes = chunk.rstrip(b"\x00").rstrip()
        elif chunk_type == _BIN_CHUNK_TYPE:
            bin_bytes = chunk
        # Chunks are 4-byte aligned: advance by 8 (header) + length padded to 4.
        offset += 8 + ((chunk_length + 3) & ~3)
    if json_bytes is None:
        raise AssetContractError("Not a .glb file: no JSON chunk")
    try:
        json_dict = json.loads(json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AssetContractError(f"Invalid JSON chunk: {exc}")
    return json_dict, bin_bytes


def _component_stride(component_type):
    return {
        _COMPONENT_TYPE_FLOAT32: 4,
        _COMPONENT_TYPE_UINT16: 2,
        _COMPONENT_TYPE_UINT32: 4,
    }.get(component_type)


def accessor_values(json_dict, bin_bytes, accessor_index):
    """Read accessor values into a flat list.

    Handles strided bufferViews and SCALAR/VEC2/VEC3/VEC4/MAT4 component types.
    """
    accessors = json_dict.get("accessors", [])
    if accessor_index < 0 or accessor_index >= len(accessors):
        raise AssetContractError(f"Accessor index {accessor_index} out of range")
    accessor = accessors[accessor_index]
    component_type = accessor.get("componentType")
    elem_bytes = _component_stride(component_type)
    if elem_bytes is None:
        raise AssetContractError(f"Unsupported componentType {component_type}")
    count = accessor["count"]
    t = accessor["type"]
    dim = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}.get(t)
    if dim is None:
        raise AssetContractError(f"Unsupported accessor type {t!r}")

    buffer_views = json_dict.get("bufferViews", [])
    view_index = accessor.get("bufferView")
    if view_index is None:
        raise AssetContractError(
            f"Accessor {accessor_index} has no bufferView (sparse accessors unsupported)")
    if view_index >= len(buffer_views):
        raise AssetContractError(
            f"Accessor {accessor_index} references out-of-range bufferView")
    view = buffer_views[view_index]
    byte_offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("stride") or dim * elem_bytes
    if bin_bytes is None:
        raise AssetContractError(f"Accessor {accessor_index} is missing the binary chunk")
    required = stride * count
    if byte_offset < 0 or byte_offset + required > len(bin_bytes):
        raise AssetContractError(
            f"Accessor {accessor_index} out of range (needed {required} bytes at {byte_offset}, "
            f"binary chunk is {len(bin_bytes)} bytes)")

    values = []
    elem = {_COMPONENT_TYPE_FLOAT32: "f",
            _COMPONENT_TYPE_UINT16: "H",
            _COMPONENT_TYPE_UINT32: "I"}.get(component_type)
    if elem is None:
        raise AssetContractError(f"Unsupported componentType {component_type}")
    if stride == dim * elem_bytes:
        # Contiguous payload: one bulk unpack.
        values = list(struct.unpack_from("<" + elem * (dim * count), bin_bytes, byte_offset))
    else:
        # Strided payload: read per element.
        for i in range(count):
            off = byte_offset + i * stride
            values.extend(struct.unpack_from("<" + elem * dim, bin_bytes, off))
    return values


def validate_glb_bytes(glb_bytes, expect_meshes=None):
    """Validate a .glb against the 3D Asset Contract.

    Returns (json_dict, bin_bytes) on success. Raises AssetContractError with
    the exact failure message otherwise.
    """
    json_dict, bin_bytes = parse_glb_json(glb_bytes)

    asset = json_dict.get("asset")
    if not asset:
        raise AssetContractError("Missing 'asset' in glTF JSON chunk")

    def _major_version(value):
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            try:
                return int(value.split(".", 1)[0])
            except ValueError:
                return None
        return None

    version = _major_version(asset.get("version"))
    if version != GLTF_VERSION:
        raise AssetContractError(
            f"glTF asset version {asset.get('version')!r} (expected 2)")

    nodes = json_dict.get("nodes", [])
    meshes = json_dict.get("meshes", [])
    if not nodes:
        raise AssetContractError("glTF has no nodes")
    if not meshes:
        raise AssetContractError("glTF has no meshes")

    if expect_meshes is not None and len(meshes) < expect_meshes:
        raise AssetContractError(f"glTF expected {expect_meshes} meshes, found {len(meshes)}")

    if bin_bytes is None:
        raise AssetContractError("glTF missing binary chunk")

    total_triangles = 0
    for mi, mesh in enumerate(meshes):
        prims = mesh.get("primitives", [])
        if not prims:
            raise AssetContractError(f"Mesh {mi} ({mesh.get('name')!r}) has no primitives")
        for pi, prim in enumerate(prims):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi} missing POSITION attribute")
            positions = accessor_values(json_dict, bin_bytes, attrs["POSITION"])
            if len(positions) % 3 != 0:
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi}: position accessor length {len(positions)} not a multiple of 3")
            if len(positions) < 9:
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi}: too few vertices ({len(positions) // 3})")
            if any(not math.isfinite(v) for v in positions):
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi}: non-finite vertices (NaN/Inf)")
            xs = positions[0::3]
            ys = positions[1::3]
            zs = positions[2::3]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            min_z, max_z = min(zs), max(zs)
            if not all(math.isfinite(v) for v in (min_x, max_x, min_y, max_y, min_z, max_z)):
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi}: non-finite bounding box")
            if any(span <= 0.0 for span in (max_x - min_x, max_y - min_y, max_z - min_z)):
                raise AssetContractError(
                    f"Mesh {mi} primitive {pi}: degenerate bounding box")
            total_triangles += _triangle_count(json_dict, bin_bytes, prim, len(positions) // 3)
            if "NORMAL" in attrs:
                normals = accessor_values(json_dict, bin_bytes, attrs["NORMAL"])
                if len(normals) != len(positions):
                    raise AssetContractError(
                        f"Mesh {mi} primitive {pi}: normal count {len(normals)} != position count {len(positions)}")
                if any(not math.isfinite(v) for v in normals):
                    raise AssetContractError(
                        f"Mesh {mi} primitive {pi}: non-finite normals")

    if total_triangles <= 0:
        raise AssetContractError("glTF contains no triangles")

    return json_dict, bin_bytes


def _triangle_count(json_dict, bin_bytes, prim, vertex_count):
    idx = prim.get("indices")
    if idx is not None:
        indices = accessor_values(json_dict, bin_bytes, idx)
        return len(indices) // 3
    return vertex_count // 3


def bbox_of_flat(positions):
    """Return (min_x, max_x, min_y, max_y, min_z, max_z) for a flat [x,y,z,...] list."""
    if len(positions) % 3 != 0 or not positions:
        return None
    xs = positions[0::3]
    ys = positions[1::3]
    zs = positions[2::3]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def validate_positions_flat(positions, label="positions"):
    """Validate a flat [x, y, z, ...] vertex list against the contract."""
    if len(positions) % 3 != 0:
        raise AssetContractError(f"{label}: vertex count not a multiple of 3")
    if len(positions) < 9:
        raise AssetContractError(f"{label}: too few vertices")
    if any(not math.isfinite(v) for v in positions):
        raise AssetContractError(f"{label}: non-finite vertices (NaN/Inf)")
    bbox = bbox_of_flat(positions)
    if bbox is None:
        raise AssetContractError(f"{label}: empty vertex list")
    min_x, max_x, min_y, max_y, min_z, max_z = bbox
    if not all(math.isfinite(v) for v in bbox):
        raise AssetContractError(f"{label}: non-finite bounding box")
    if (max_x - min_x) <= 0.0 or (max_y - min_y) <= 0.0 or (max_z - min_z) <= 0.0:
        raise AssetContractError(f"{label}: degenerate bounding box")
    return bbox


def _quat_mul(a, b):
    """Hamilton product a*b of (x, y, z, w) quaternions."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def _rotate_vec3(v, q):
    """Rotate vector v = (x, y, z) by quaternion q = (qx, qy, qz, qw)."""
    qx, qy, qz, qw = q
    tx = 2.0 * (qy * v[2] - qz * v[1])
    ty = 2.0 * (qz * v[0] - qx * v[2])
    tz = 2.0 * (qx * v[1] - qy * v[0])
    return (
        v[0] + qw * tx + (qy * tz - qz * ty),
        v[1] + qw * ty + (qz * tx - qx * tz),
        v[2] + qw * tz + (qx * ty - qy * tx),
    )


def bake_world_transforms(json_dict, bin_bytes, per_node=False):
    """Bake every node's local TRS into world-space vertex arrays.

    Returns a dict:
      positions: flat [x, y, z, ...] (world space, concatenated across nodes)
      normals:   flat [nx, ny, nz, ...] (world space; may be empty)
      uvs:       flat [u, v, ...] (world space-tangent; may be empty)
      triangles: list of (v0, v1, v2) index triples into positions
      per_node:  per (node, primitive) list when per_node=True, else None
    """

    meshes = json_dict.get("meshes", [])
    nodes = json_dict.get("nodes", [])

    parent_map = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            parent_map[child] = i

    world_t = {}
    world_r = {}
    world_s = {}

    def _node_transform(i):
        node = nodes[i]
        t = node.get("translation") or [0.0, 0.0, 0.0]
        r = node.get("rotation") or [0.0, 0.0, 0.0, 1.0]
        s = node.get("scale") or [1.0, 1.0, 1.0]
        if len(t) != 3:
            t = [0.0, 0.0, 0.0]
        if len(r) != 4:
            r = [0.0, 0.0, 0.0, 1.0]
        if len(s) != 3:
            s = [1.0, 1.0, 1.0]

        if i in parent_map:
            pi = parent_map[i]
            if pi not in world_t:
                _node_transform(pi)
            pt = world_t[pi]
            pr = world_r[pi]
            ps = world_s[pi]
            local_t = _rotate_vec3((t[0], t[1], t[2]), pr)
            wt = (pt[0] + local_t[0] * ps[0],
                  pt[1] + local_t[1] * ps[1],
                  pt[2] + local_t[2] * ps[2])
            wr = _quat_mul(pr, (r[0], r[1], r[2], r[3]))
            ws = (ps[0] * s[0], ps[1] * s[1], ps[2] * s[2])
        else:
            wt = (float(t[0]), float(t[1]), float(t[2]))
            wr = (float(r[0]), float(r[1]), float(r[2]), float(r[3]))
            ws = (float(s[0]), float(s[1]), float(s[2]))
        norm = math.sqrt(wr[0] * wr[0] + wr[1] * wr[1] + wr[2] * wr[2] + wr[3] * wr[3])
        if norm > 1e-12:
            wr = (wr[0] / norm, wr[1] / norm, wr[2] / norm, wr[3] / norm)
        world_t[i] = wt
        world_r[i] = wr
        world_s[i] = ws

    for i in range(len(nodes)):
        if i not in world_t:
            _node_transform(i)

    positions = []
    normals = []
    uvs = []
    triangles = []
    per_node_records = [] if per_node else None

    for i, node in enumerate(nodes):
        mesh_idx = node.get("mesh")
        if mesh_idx is None:
            continue
        if mesh_idx >= len(meshes):
            raise AssetContractError(f"Node {i} references missing mesh {mesh_idx}")
        mesh = meshes[mesh_idx]
        wt, wr, ws = world_t[i], world_r[i], world_s[i]
        for pi, prim in enumerate(mesh.get("primitives", [])):
            prim_v_start = len(positions) // 3 if per_node else None
            prim_tri_start = len(triangles) if per_node else None
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                raise AssetContractError(f"Mesh {mesh_idx} primitive {pi} missing POSITION")
            pos = accessor_values(json_dict, bin_bytes, attrs["POSITION"])
            has_normals = "NORMAL" in attrs
            nrm = accessor_values(json_dict, bin_bytes, attrs["NORMAL"]) if has_normals else None
            has_uv = "TEXCOORD_0" in attrs
            uv = accessor_values(json_dict, bin_bytes, attrs["TEXCOORD_0"]) if has_uv else None

            v_base = len(positions)
            n_v = len(pos) // 3
            for i_v in range(n_v):
                k = i_v * 3
                x = pos[k] * ws[0]
                y = pos[k + 1] * ws[1]
                z = pos[k + 2] * ws[2]
                wx, wy, wz = _rotate_vec3((x, y, z), wr)
                positions.append(wx + wt[0])
                positions.append(wy + wt[1])
                positions.append(wz + wt[2])
                if has_normals:
                    nx = nrm[k]
                    ny = nrm[k + 1]
                    nz = nrm[k + 2]
                    nx, ny, nz = _rotate_vec3((nx, ny, nz), wr)
                    ln = math.sqrt(nx * nx + ny * ny + nz * nz)
                    if ln > 1e-12:
                        nx, ny, nz = nx / ln, ny / ln, nz / ln
                    else:
                        nx, ny, nz = 0.0, 1.0, 0.0
                    normals.append(nx)
                    normals.append(ny)
                    normals.append(nz)
                if has_uv:
                    uvs.append(uv[i_v * 2])
                    uvs.append(uv[i_v * 2 + 1])

            idx = prim.get("indices")
            if idx is not None:
                idx_values = accessor_values(json_dict, bin_bytes, idx)
                tri_count = len(idx_values) // 3
                for k in range(0, tri_count * 3, 3):
                    triangles.append((
                        v_base + int(idx_values[k]),
                        v_base + int(idx_values[k + 1]),
                        v_base + int(idx_values[k + 2]),
                    ))
            else:
                for k in range(0, n_v, 3):
                    triangles.append((v_base + k, v_base + k + 1, v_base + k + 2))

            if per_node:
                prim_v_end = len(positions) // 3
                prim_position_slice = positions[prim_v_start * 3:prim_v_end * 3]
                prim_normal_slice = normals[prim_v_start * 3:prim_v_end * 3] if has_normals else []
                prim_uv_slice = uvs[prim_v_start * 2:prim_v_end * 2] if has_uv else []
                prim_tris = []
                for (a, b, c) in triangles[prim_tri_start:]:
                    prim_tris.append((a - prim_v_start, b - prim_v_start, c - prim_v_start))
                per_node_records.append({
                    "node_index": i,
                    "mesh_index": mesh_idx,
                    "primitive_index": pi,
                    "name": node.get("name", f"node_{i}"),
                    "extras": dict(node.get("extras") or {}),
                    "material": prim.get("material"),
                    "positions": prim_position_slice,
                    "normals": prim_normal_slice,
                    "uvs": prim_uv_slice,
                    "triangles": prim_tris,
                })

    return {
        "positions": positions,
        "normals": normals,
        "uvs": uvs,
        "triangles": triangles,
        "nodes": nodes,
        "meshes": meshes,
        "per_node": per_node_records,
    }
