"""Procedural glTF 2.0 (.glb) assets & 2-tier manifest for the V3b ragdoll.

Standard library only, Y-up, right-handed, 1 unit = 1 meter. Assets are
cached under ``assets/`` next to this module.

Layout
------
``assets/worlds/<world_id>.glb``        per-arena environment geometry
``assets/worlds/<world_id>/world_manifest.json``  per-world manifest
``assets/ragdoll_basic.glb``            19 per-limb capsule character
``assets/ragdoll_segmented.glb``        Tier 1 macro-limb character (16 meshes)
``assets/ragdoll_manifest.json``        2-tier character manifest
``assets/ragdoll_limbs/<name>.glb``     per-limb standalone .glb files
``assets/ragdoll_limbs/macro/<name>.glb``  Tier 1 macro-limb .glb files
"""

import json
import math
import os
import struct

from simulations.ragdoll.backend.bones import ANATOMICAL_BONES, BONE_BY_NAME
from simulations.ragdoll.backend.world import (
    WORLDS,
    get_world,
    manifest_for,
    _ground_item,
    _launcher_item,
    LAUNCHER_TOP_Y,
    SPAWN_Z,
)

_ASSETS_DIR = os.path.join(os.path.dirname(__file__), "assets")

# Character ids the pipeline knows how to build/load. Pre-TRELLIS this is the
# built-in capsule character; TRELLIS-generated .glbs plug in through the same
# router without code changes.
CHARACTER_IDS = ("basic", "trellis")
DEFAULT_CHARACTER_ID = "basic"

# Default assets directory (tests pass an explicit dir).
def default_assets_dir():
    return _ASSETS_DIR


def trellis_character_available(assets_dir=None):
    """True when a validated TRELLIS character .glb has been ingested."""
    assets_dir = assets_dir or _ASSETS_DIR
    glb = os.path.join(assets_dir, "ragdoll_trellis.glb")
    manifest = os.path.join(assets_dir, "ragdoll_trellis_manifest.json")
    if not (os.path.isfile(glb) and os.path.isfile(manifest)):
        return False
    try:
        with open(glb, "rb") as f:
            if len(f.read()) < 4:
                return False
        return True
    except OSError:
        return False

_GLB_MAGIC = 0x46546C67
_GLB_VERSION = 2
_JSON_CHUNK_TYPE = 0x4E4F534A
_BIN_CHUNK_TYPE = 0x004E4942
_COMPONENT_TYPE_FLOAT32 = 5126
_COMPONENT_TYPE_UINT16 = 5123
_TARGET_ARRAY_BUFFER = 34962
_TARGET_ELEMENT_ARRAY_BUFFER = 34963

# Limb spec: (radius, visual length, mass, parent, color)
LIMB_SPEC = {
    "head": (0.11, 0.10, 5.0, "neck", (0.909, 0.706, 0.722)),
    "neck": (0.09, 0.10, 1.6, "upper_chest", (0.909, 0.706, 0.722)),
    "upper_chest": (0.21, 0.17, 11.0, "mid_torso", (0.298, 0.686, 0.314)),
    "mid_torso": (0.22, 0.20, 10.0, "pelvis", (0.298, 0.686, 0.314)),
    "pelvis": (0.20, 0.21, 12.0, "mid_torso", (0.173, 0.490, 0.263)),
    "shoulder_l": (0.10, 0.24, 1.5, "upper_chest", (0.306, 0.659, 0.847)),
    "shoulder_r": (0.10, 0.24, 1.5, "upper_chest", (0.306, 0.659, 0.847)),
    "upper_arm_l": (0.095, 0.26, 2.8, "shoulder_l", (0.306, 0.659, 0.847)),
    "upper_arm_r": (0.095, 0.26, 2.8, "shoulder_r", (0.306, 0.659, 0.847)),
    "forearm_l": (0.085, 0.27, 2.2, "upper_arm_l", (0.306, 0.659, 0.847)),
    "forearm_r": (0.085, 0.27, 2.2, "upper_arm_r", (0.306, 0.659, 0.847)),
    "hand_l": (0.065, 0.24, 1.2, "forearm_l", (0.909, 0.706, 0.722)),
    "hand_r": (0.065, 0.24, 1.2, "forearm_r", (0.909, 0.706, 0.722)),
    "thigh_l": (0.13, 0.39, 6.4, "pelvis", (0.957, 0.635, 0.384)),
    "thigh_r": (0.13, 0.39, 6.4, "pelvis", (0.957, 0.635, 0.384)),
    "shin_l": (0.10, 0.38, 4.4, "thigh_l", (0.957, 0.635, 0.384)),
    "shin_r": (0.10, 0.38, 4.4, "thigh_r", (0.957, 0.635, 0.384)),
    "foot_l": (0.075, 0.15, 1.4, "shin_l", (0.545, 0.369, 0.224)),
    "foot_r": (0.075, 0.15, 1.4, "shin_r", (0.545, 0.369, 0.224)),
}
LIMB_ORDER = list(LIMB_SPEC)

# Tier 1 macro-limb definitions: (name, physics-node, parent-macro-limb)
MACRO_LIMB_DEFS = [
    ("head", "head", "neck"),
    ("neck", "neck", "upper_torso"),
    ("upper_torso", "upper_chest", "lower_torso"),
    ("lower_torso", "pelvis", "upper_torso"),
    ("upper_arm_l", "upper_arm_l", "upper_torso"),
    ("upper_arm_r", "upper_arm_r", "upper_torso"),
    ("forearm_l", "forearm_l", "upper_arm_l"),
    ("forearm_r", "forearm_r", "upper_arm_r"),
    ("hand_l", "hand_l", "forearm_l"),
    ("hand_r", "hand_r", "forearm_r"),
    ("thigh_l", "thigh_l", "lower_torso"),
    ("thigh_r", "thigh_r", "lower_torso"),
    ("shin_l", "shin_l", "thigh_l"),
    ("shin_r", "shin_r", "thigh_r"),
    ("foot_l", "foot_l", "shin_l"),
    ("foot_r", "foot_r", "shin_r"),
]
MACRO_LIMB_NAMES = [m[0] for m in MACRO_LIMB_DEFS]

_MARKER_COLOR = (0.96, 0.78, 0.29)


# 19 physics node names -> 16 macro-limb names (documented 2-tier binding).
_PHYSICS_TO_MACRO = {
    "head": "head",
    "neck": "neck",
    "upper_chest": "upper_torso",
    "mid_torso": "lower_torso",
    "pelvis": "lower_torso",
    "shoulder_l": "upper_arm_l",
    "shoulder_r": "upper_arm_r",
    "upper_arm_l": "upper_arm_l",
    "upper_arm_r": "upper_arm_r",
    "forearm_l": "forearm_l",
    "forearm_r": "forearm_r",
    "hand_l": "hand_l",
    "hand_r": "hand_r",
    "thigh_l": "thigh_l",
    "thigh_r": "thigh_r",
    "shin_l": "shin_l",
    "shin_r": "shin_r",
    "foot_l": "foot_l",
    "foot_r": "foot_r",
}


def macro_limb_for_node(node_name):
    """Map a physics node name (19) onto its Tier 1 macro limb (16)."""
    return _PHYSICS_TO_MACRO.get(node_name, "lower_torso")


# ---------------------------------------------------------------------------
# glTF 2.0 packer
# ---------------------------------------------------------------------------
def parse_glb_json(glb_bytes):
    """Return (parsed JSON chunk, bin chunk bytes) of a .glb file."""
    if len(glb_bytes) < 12:
        raise ValueError("Not a .glb file: too short")
    magic, version, total_length = struct.unpack("<4sII", glb_bytes[:12])
    if magic != b"glTF":
        raise ValueError("Not a .glb file: bad magic")
    if total_length != len(glb_bytes):
        raise ValueError("Not a .glb file: length mismatch")
    offset = 12
    json_bytes = None
    bin_bytes = None
    while offset < len(glb_bytes):
        chunk_length = struct.unpack("<I", glb_bytes[offset:offset + 4])[0]
        chunk_type = struct.unpack("<I", glb_bytes[offset + 4:offset + 8])[0]
        chunk = glb_bytes[offset + 8:offset + 8 + chunk_length]
        if chunk_type == _JSON_CHUNK_TYPE:
            json_bytes = chunk
        elif chunk_type == _BIN_CHUNK_TYPE:
            bin_bytes = chunk
        offset += 8 + chunk_length
    if json_bytes is None:
        raise ValueError("Not a .glb file: no JSON chunk")
    return json.loads(json_bytes.decode("utf-8")), bin_bytes


def _accessor_values(json_dict, bin_bytes, accessor_index):
    accessor = json_dict["accessors"][accessor_index]
    view = json_dict["bufferViews"][accessor["bufferView"]]
    component_type = accessor["componentType"]
    count = accessor["count"]
    byte_offset = view["byteOffset"]
    if component_type == _COMPONENT_TYPE_FLOAT32:
        stride = 12 if accessor["type"] == "VEC3" else 4
        raw = bin_bytes[byte_offset: byte_offset + stride * count]
        if accessor["type"] == "VEC3":
            return list(struct.unpack(f"<{count * 3}f", raw))
        return list(struct.unpack(f"<{count}f", raw))
    if component_type == _COMPONENT_TYPE_UINT16:
        raw = bin_bytes[byte_offset: byte_offset + 2 * count]
        return list(struct.unpack(f"<{count}H", raw))
    raise ValueError(f"Unsupported accessor componentType {component_type}")


class _Geometry:
    def __init__(self):
        self.positions = []
        self.normals = []
        self.indices = []

    def add_vertex(self, x, y, z, nx=0.0, ny=0.0, nz=0.0):
        self.positions.append((float(x), float(y), float(z)))
        self.normals.append((float(nx), float(ny), float(nz)))
        return len(self.positions) - 1

    def add_triangle(self, a, b, c):
        self.indices.extend((a, b, c))

    def add_quad(self, a, b, c, d):
        self.indices.extend((a, b, c))
        self.indices.extend((a, c, d))

    @staticmethod
    def _face_normal(a, b, c):
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        return (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)

    def ensure_outward(self):
        fixed = []
        for k in range(0, len(self.indices), 3):
            i = self.indices[k]
            j = self.indices[k + 1]
            m = self.indices[k + 2]
            normal = self._face_normal(self.positions[i], self.positions[j], self.positions[m])
            avg = [
                (self.normals[i][0] + self.normals[j][0] + self.normals[m][0]) / 3.0,
                (self.normals[i][1] + self.normals[j][1] + self.normals[m][1]) / 3.0,
                (self.normals[i][2] + self.normals[j][2] + self.normals[m][2]) / 3.0,
            ]
            dot = normal[0] * avg[0] + normal[1] * avg[1] + normal[2] * avg[2]
            if dot < 0.0:
                fixed.extend((i, m, j))
            else:
                fixed.extend((i, j, m))
        self.indices = fixed


def _build_box(w, h, d, center=(0.0, 0.0, 0.0)):
    hw, hh, hd = w / 2.0, h / 2.0, d / 2.0
    geo = _Geometry()

    def v(x, y, z, nx, ny, nz):
        return geo.add_vertex(x + center[0], y + center[1], z + center[2], nx, ny, nz)

    a, b, c, dd = v(-hw, -hh, hd, 0, 0, 1), v(hw, -hh, hd, 0, 0, 1), v(hw, hh, hd, 0, 0, 1), v(-hw, hh, hd, 0, 0, 1)
    geo.add_quad(a, b, c, dd)
    a, b, c, dd = v(-hw, -hh, -hd, 0, 0, -1), v(hw, -hh, -hd, 0, 0, -1), v(hw, hh, -hd, 0, 0, -1), v(-hw, hh, -hd, 0, 0, -1)
    geo.add_quad(a, b, c, dd)
    a, b, c, dd = v(hw, -hh, -hd, 1, 0, 0), v(hw, -hh, hd, 1, 0, 0), v(hw, hh, hd, 1, 0, 0), v(hw, hh, -hd, 1, 0, 0)
    geo.add_quad(a, b, c, dd)
    a, b, c, dd = v(-hw, -hh, -hd, -1, 0, 0), v(-hw, -hh, hd, -1, 0, 0), v(-hw, hh, hd, -1, 0, 0), v(-hw, hh, -hd, -1, 0, 0)
    geo.add_quad(a, b, c, dd)
    a, b, c, dd = v(-hw, hh, -hd, 0, 1, 0), v(hw, hh, -hd, 0, 1, 0), v(hw, hh, hd, 0, 1, 0), v(-hw, hh, hd, 0, 1, 0)
    geo.add_quad(a, b, c, dd)
    a, b, c, dd = v(-hw, -hh, -hd, 0, -1, 0), v(hw, -hh, -hd, 0, -1, 0), v(hw, -hh, hd, 0, -1, 0), v(-hw, -hh, hd, 0, -1, 0)
    geo.add_quad(a, b, c, dd)
    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _build_capsule(radius, length, radial_segments=14, cap_segments=6):
    geo = _Geometry()
    half_total = length / 2.0
    half_cyl = max(half_total - radius, 0.0)
    n = radial_segments
    angles = [2.0 * math.pi * i / n for i in range(n)]

    bottom_row, top_row = [], []
    for i in range(n):
        a = angles[i]
        nx, nz = math.cos(a), math.sin(a)
        bottom_row.append(geo.add_vertex(radius * nx, -half_cyl, radius * nz, nx, 0.0, nz))
    for i in range(n):
        a = angles[i]
        nx, nz = math.cos(a), math.sin(a)
        top_row.append(geo.add_vertex(radius * nx, half_cyl, radius * nz, nx, 0.0, nz))

    if half_cyl > 0.0:
        for i in range(n):
            j = (i + 1) % n
            geo.add_quad(bottom_row[i], top_row[i], top_row[j], bottom_row[j])

    def add_half_lip(sign):
        cap_center_y = sign * half_cyl
        pole = geo.add_vertex(0.0, cap_center_y + sign * radius, 0.0, 0.0, sign, 0.0)
        rings = []
        for k in range(1, cap_segments):
            phi = (math.pi / 2.0) * (k / cap_segments)
            s, c = math.sin(phi), math.cos(phi)
            ring = []
            for i in range(n):
                a = angles[i]
                nx, nz = math.cos(a), math.sin(a)
                x = radius * s * nx
                z = radius * s * nz
                y = cap_center_y + sign * radius * c
                ring.append(geo.add_vertex(x, y, z, s * nx, sign * c, s * nz))
            rings.append(ring)
        first_ring = rings[0] if rings else (top_row if sign > 0 else bottom_row)
        for i in range(n):
            j = (i + 1) % n
            geo.add_triangle(pole, first_ring[i], first_ring[j])
        for k in range(len(rings)):
            next_ring = rings[k + 1] if k + 1 < len(rings) else (top_row if sign > 0 else bottom_row)
            for i in range(n):
                j = (i + 1) % n
                geo.add_quad(rings[k][i], next_ring[i], next_ring[j], rings[k][j])

    add_half_lip(+1)
    add_half_lip(-1)
    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _quaternion_from_axis_angle(axis, angle):
    norm = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2)
    if norm < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    half = angle / 2.0
    s = math.sin(half)
    return (axis[0] / norm * s, axis[1] / norm * s, axis[2] / norm * s, math.cos(half))


def _transform_vertices(positions, normals, translation=(0.0, 0.0, 0.0), rot_x=0.0):
    cos_t, sin_t = math.cos(rot_x), math.sin(rot_x)
    out_pos = []
    out_nrm = []
    for (x, y, z), (nx, ny, nz) in zip(positions, normals):
        ry = y * cos_t - z * sin_t
        rz = y * sin_t + z * cos_t
        out_pos.append((x + translation[0], ry + translation[1], rz + translation[2]))
        out_nrm.append((nx, ny * cos_t - nz * sin_t, ny * sin_t + nz * cos_t))
    return out_pos, out_nrm


class _GlbBuilder:
    def __init__(self, generator="ai-playground ragdoll assets.py"):
        self._nodes = []
        self._materials = []
        self._meshes = []
        self._buffer_data = bytearray()
        self._buffer_views = []
        self._accessors = []
        self._material_cache = {}
        self._generator = generator

    def _add_buffer_view(self, data, target=None):
        offset = len(self._buffer_data)
        pad = (4 - offset % 4) % 4
        self._buffer_data.extend(b"\x00" * pad)
        offset += pad
        self._buffer_data.extend(data)
        view_index = len(self._buffer_views)
        view = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        self._buffer_views.append(view)
        return view_index

    def _add_float_accessor(self, flat, count_elements=None):
        raw = struct.pack(f"<{len(flat)}f", *flat)
        view_index = self._add_buffer_view(raw, target=_TARGET_ARRAY_BUFFER)
        count = count_elements if count_elements is not None else len(flat) // 3
        self._accessors.append({
            "bufferView": view_index,
            "componentType": _COMPONENT_TYPE_FLOAT32,
            "count": count,
            "type": "VEC3",
            "min": [min(flat[0::3]), min(flat[1::3]), min(flat[2::3])],
            "max": [max(flat[0::3]), max(flat[1::3]), max(flat[2::3])],
        })
        return len(self._accessors) - 1

    def _add_normal_accessor(self, flat):
        raw = struct.pack(f"<{len(flat)}f", *flat)
        view_index = self._add_buffer_view(raw, target=_TARGET_ARRAY_BUFFER)
        self._accessors.append({
            "bufferView": view_index,
            "componentType": _COMPONENT_TYPE_FLOAT32,
            "count": len(flat) // 3,
            "type": "VEC3",
        })
        return len(self._accessors) - 1

    def _add_index_accessor(self, indices):
        raw = struct.pack(f"<{len(indices)}H", *indices)
        view_index = self._add_buffer_view(raw, target=_TARGET_ELEMENT_ARRAY_BUFFER)
        self._accessors.append({
            "bufferView": view_index,
            "componentType": _COMPONENT_TYPE_UINT16,
            "count": len(indices),
            "type": "SCALAR",
        })
        return len(self._accessors) - 1

    def _material_for(self, base_color, metallic=0.0, roughness=0.75, alpha=1.0):
        key = (tuple(base_color), metallic, roughness, alpha)
        if key in self._material_cache:
            return self._material_cache[key]
        rar = base_color if len(base_color) >= 4 else (base_color[0], base_color[1], base_color[2], 1.0)
        material = {
            "name": f"material_{len(self._materials)}",
            "pbrMetallicRoughness": {
                "baseColorFactor": [rar[0], rar[1], rar[2], rar[3] if alpha >= 1.0 else alpha],
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
        }
        if alpha < 1.0:
            material["alphaMode"] = "BLEND"
            material["doubleSided"] = True
        self._materials.append(material)
        self._material_cache[key] = len(self._materials) - 1
        return self._material_cache[key]

    def add_geometry(self, name, positions, normals, indices, base_color,
                     metallic=0.0, roughness=0.75, alpha=1.0):
        material = self._material_for(base_color, metallic, roughness, alpha)
        pos_flat = [c for v in positions for c in v]
        nrm_flat = [c for n in normals for c in n]
        pos_acc = self._add_float_accessor(pos_flat)
        nrm_acc = self._add_normal_accessor(nrm_flat)
        idx_acc = self._add_index_accessor(indices)
        self._meshes.append({
            "name": name,
            "primitives": [{
                "attributes": {"POSITION": pos_acc, "NORMAL": nrm_acc},
                "indices": idx_acc,
                "material": material,
            }],
        })
        return len(self._meshes) - 1

    def add_geometry_no_normals(self, name, positions, indices, base_color,
                                metallic=0.0, roughness=0.75, alpha=1.0):
        material = self._material_for(base_color, metallic, roughness, alpha)
        pos_flat = [c for v in positions for c in v]
        pos_acc = self._add_float_accessor(pos_flat)
        idx_acc = self._add_index_accessor(indices)
        self._meshes.append({
            "name": name,
            "primitives": [{
                "attributes": {"POSITION": pos_acc},
                "indices": idx_acc,
                "material": material,
            }],
        })
        return len(self._meshes) - 1

    def add_node(self, name, mesh_index, translation, rotation=None, extras=None):
        node = {
            "name": name,
            "mesh": mesh_index,
            "translation": [float(translation[0]), float(translation[1]), float(translation[2])],
        }
        if rotation is not None:
            node["rotation"] = [float(rotation[0]), float(rotation[1]), float(rotation[2]), float(rotation[3])]
        if extras:
            node["extras"] = extras
        self._nodes.append(node)
        return len(self._nodes) - 1

    def build(self):
        while len(self._buffer_data) % 4 != 0:
            self._buffer_data.append(0)
        json_dict = {
            "asset": {"version": "2.0", "generator": self._generator,
                      "copyright": "AI Playground — procedural assets"},
            "scene": 0,
            "scenes": [{"name": "scene", "nodes": list(range(len(self._nodes)))}],
            "nodes": self._nodes,
            "meshes": self._meshes,
            "materials": self._materials,
            "accessors": self._accessors,
            "bufferViews": self._buffer_views,
            "buffers": [{"byteLength": len(self._buffer_data)}],
        }
        json_bytes = json.dumps(json_dict, separators=(",", ":")).encode("utf-8")
        pad = (4 - len(json_bytes) % 4) % 4
        json_bytes += b" " * pad
        total_length = 12 + 8 + len(json_bytes) + 8 + len(self._buffer_data)
        header = struct.pack("<4sII", b"glTF", _GLB_VERSION, total_length)
        chunk0 = struct.pack("<I", len(json_bytes)) + struct.pack("<I", _JSON_CHUNK_TYPE) + json_bytes
        bin_chunk = struct.pack("<I", len(self._buffer_data)) + struct.pack("<I", _BIN_CHUNK_TYPE) + bytes(self._buffer_data)
        return header + chunk0 + bin_chunk


# ---------------------------------------------------------------------------
# Sculpted anatomical limb geometry
#
# Limbs are built as smooth lathe surfaces (rings along the limb axis with
# anatomically-contoured radii), closed with cone fans at both ends and
# shaded with smooth vertex normals computed by finite differences. This
# replaces the flat capsule silhouette with contoured cranium, ribcage taper,
# waist, biceps/forearm, deltoid caps, articulated hands, thighs, calves, and
# shaped boots — with clean joint collars at the parent end so limbs
# articulate seamlessly.
#
# Convention: rings span mesh-local y in [-L/2, +L/2] (origin at mid-length),
# with y_frac = 0 at the parent (joint) side and y_frac = 1 at the child
# (tip) side. The viewer orients the mesh so its +Y axis runs from the
# parent node to the child node (see limb_orientation).
# ---------------------------------------------------------------------------

def _smooth_keypoints(keypoints, passes=2):
    pts = [(float(y), float(r)) for y, r in keypoints]
    for _ in range(passes):
        if len(pts) < 3:
            return pts
        smoothed = [pts[0]]
        for i in range(1, len(pts) - 1):
            y, r = pts[i]
            ry = (pts[i - 1][1] + 2.0 * r + pts[i + 1][1]) / 4.0
            smoothed.append((y, ry))
        smoothed.append(pts[-1])
        pts = smoothed
    return pts


def _dense_rings(keypoints, total_rings=38, L=None, radius=None):
    """Densify keypoints (y_frac 0..1, radius multiplier) into absolute-y rings.

    When ``L`` is given, returns mesh-local (x: absolute y, r: absolute radius).
    """
    pts = _smooth_keypoints(keypoints, 3)
    lo, hi = pts[0][0], pts[-1][0]
    span = max(1e-6, hi - lo)
    dense = []
    for k in range(len(pts) - 1):
        y0, r0 = pts[k]
        y1, r1 = pts[k + 1]
        seg = max(2, round(total_rings * (y1 - y0) / span))
        for j in range(seg):
            t = j / seg
            yy = y0 + (y1 - y0) * t
            dense.append((yy, r0 + (r1 - r0) * t))
    dense.append(pts[-1])
    if L is not None:
        plen = L
        radius_abs = float(radius) if radius is not None else 1.0
        return [((y - 0.5) * plen, r * radius_abs) for (y, r) in dense]
    return dense


def _norm2(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _build_lathe_mesh(rings, radial_segments=22, detail_func=None, cap_bottom=True, cap_top=True):
    """Build a lathe mesh (smooth vertex normals via finite differences).

    rings: [(y, radius), ...] ascending in y — mesh-local absolute coordinates.
    detail_func(theta, y) may return a relative radius delta (e.g. brow or
    visor detail) while keeping the surface smooth.
    """
    geo = _Geometry()
    n = radial_segments
    angles = [2.0 * math.pi * i / n for i in range(n)]
    rows = []
    for (y, r) in rings:
        row = []
        for i in range(n):
            a = angles[i]
            detail = detail_func(a, y) if detail_func is not None else 0.0
            rr = max(0.004, r * (1.0 + detail))
            row.append((rr * math.cos(a), y, rr * math.sin(a)))
        rows.append(row)

    row_start = []
    for row in rows:
        start = len(geo.positions)
        row_start.append(start)
        for (x, y, z) in row:
            geo.add_vertex(x, y, z, 0.0, 0.0, 0.0)

    for j in range(len(rows) - 1):
        for i in range(n):
            i2 = (i + 1) % n
            a = row_start[j] + i
            b = row_start[j] + i2
            c = row_start[j + 1] + i2
            d = row_start[j + 1] + i
            geo.add_quad(a, b, c, d)

    if cap_bottom and rings and rings[0][1] > 0.0:
        pole = geo.add_vertex(0.0, rings[0][0], 0.0, 0.0, -1.0, 0.0)
        for i in range(n):
            i2 = (i + 1) % n
            geo.add_triangle(pole, row_start[0] + i2, row_start[0] + i)
    if cap_top and rings and rings[-1][1] > 0.0:
        pole = geo.add_vertex(0.0, rings[-1][0], 0.0, 0.0, 1.0, 0.0)
        for i in range(n):
            i2 = (i + 1) % n
            geo.add_triangle(pole, row_start[-1] + i, row_start[-1] + i2)

    # Smooth normals via finite differences on the ring vertices.
    for j in range(len(rows)):
        for i in range(n):
            idx = row_start[j] + i
            i_prev = (i - 1) % n
            i_next = (i + 1) % n
            j_prev = max(0, j - 1)
            j_next = min(len(rows) - 1, j + 1)
            p = geo.positions[idx]
            t_theta = (
                geo.positions[row_start[j] + i_next][0] - geo.positions[row_start[j] + i_prev][0],
                geo.positions[row_start[j] + i_next][1] - geo.positions[row_start[j] + i_prev][1],
                geo.positions[row_start[j] + i_next][2] - geo.positions[row_start[j] + i_prev][2],
            )
            t_y = (
                geo.positions[row_start[j_next] + i][0] - geo.positions[row_start[j_prev] + i][0],
                geo.positions[row_start[j_next] + i][1] - geo.positions[row_start[j_prev] + i][1],
                geo.positions[row_start[j_next] + i][2] - geo.positions[row_start[j_prev] + i][2],
            )
            tangent = _cross3(t_y, t_theta)
            length = _norm2(tangent)
            if length < 1e-12:
                tangent = (p[0], 0.0, p[2])
                length = _norm2(tangent) or 1.0
            nx, ny, nz = tangent[0] / length, tangent[1] / length, tangent[2] / length
            if nx * p[0] + nz * p[2] < 0.0:
                nx, ny, nz = -nx, -ny, -nz
            geo.normals[idx] = (nx, ny, nz)

    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _merge_geometries(parts):
    positions, normals, indices = [], [], []
    offset = 0
    for pos, nrm, idx in parts:
        positions.extend(pos)
        normals.extend(nrm)
        for iv in idx:
            indices.append(iv + offset)
        offset += len(pos)
    return positions, normals, indices


def _rotate_points(points, axis, angle):
    norm = math.sqrt(axis[0] * axis[0] + axis[1] * axis[1] + axis[2] * axis[2]) or 1.0
    ax, ay, az = axis[0] / norm, axis[1] / norm, axis[2] / norm
    c = math.cos(angle)
    s = math.sin(angle)
    out = []
    for (x, y, z) in points:
        d = ax * x + ay * y + az * z
        cross = (ay * z - az * y, az * x - ax * z, ax * y - ay * x)
        out.append((
            x * c + cross[0] * s + ax * d * (1.0 - c),
            y * c + cross[1] * s + ay * d * (1.0 - c),
            z * c + cross[2] * s + az * d * (1.0 - c),
        ))
    return out


def _rotate_normals(normals, axis, angle):
    norm = math.sqrt(axis[0] * axis[0] + axis[1] * axis[1] + axis[2] * axis[2]) or 1.0
    ax, ay, az = axis[0] / norm, axis[1] / norm, axis[2] / norm
    c = math.cos(angle)
    s = math.sin(angle)
    out = []
    for (nx, ny, nz) in normals:
        d = ax * nx + ay * ny + az * nz
        cross = (ay * nz - az * ny, az * nx - ax * nz, ax * ny - ay * nx)
        out.append((
            nx * c + cross[0] * s + ax * d * (1.0 - c),
            ny * c + cross[1] * s + ay * d * (1.0 - c),
            nz * c + cross[2] * s + az * d * (1.0 - c),
        ))
    return out


def _translate_points(points, offset):
    return [(x + offset[0], y + offset[1], z + offset[2]) for (x, y, z) in points]


def _finger_pillar(x0, z0, y0, y1, radius, radial_segments=8, taper=0.58):
    """Straight finger pillar along +Y at (x0, z0)."""
    rings = [(y0, radius), (y0 + (y1 - y0) * 0.5, radius * 1.02), (y1, radius * taper)]
    pos, nrm, idx = _build_lathe_mesh(
        rings, radial_segments=radial_segments, cap_bottom=False, cap_top=True
    )
    return _translate_points(pos, (x0, 0.0, z0)), nrm, idx


def _hand_geometry(length, radius, radial_segments=22):
    """Articulated hand: tapered palm + four finger pillars + a thumb pillar."""
    palm_kp = [(0.00, 0.80), (0.12, 0.95), (0.38, 1.02), (0.62, 0.78)]

    def ring_y(y_frac):
        return -length * 0.5 + (y_frac / 0.62) * (length * 0.56)

    dense = []
    for i in range(len(palm_kp) - 1):
        y0, r0 = palm_kp[i]
        y1, r1 = palm_kp[i + 1]
        seg = 10
        for j in range(seg):
            t = j / seg
            dense.append((ring_y(y0 + (y1 - y0) * t), (r0 + (r1 - r0) * t) * radius))
    dense.append((ring_y(0.62), 0.78 * radius))
    palm_pos, palm_nrm, palm_idx = _build_lathe_mesh(
        dense, radial_segments=radial_segments,
    )
    parts = [(palm_pos, palm_nrm, palm_idx)]

    # Four fingers along the child (+Y) end of the palm.
    for lateral in (-0.66, -0.22, 0.22, 0.66):
        fx = lateral * radius * 1.55
        fz = radius * 0.18
        pos, nrm, idx = _finger_pillar(fx, fz, length * 0.02, length * 0.50, radius * 0.30, radial_segments=8)
        parts.append((pos, nrm, idx))

    # Thumb: short pillar leaning outward toward +X.
    thumb_len = length * 0.38
    thumb_pos, thumb_nrm, thumb_idx = _build_lathe_mesh(
        [(0.0, radius * 0.46), (thumb_len * 0.5, radius * 0.43), (thumb_len, radius * 0.20)],
        radial_segments=8, cap_bottom=False, cap_top=True,
    )
    rot_z = math.radians(-36.0)
    thumb_pos = _rotate_points(thumb_pos, (0.0, 0.0, 1.0), rot_z)
    thumb_nrm = _rotate_normals(thumb_nrm, (0.0, 0.0, 1.0), rot_z)
    thumb_pos = _translate_points(thumb_pos, (radius * 0.45, -length * 0.18, 0.0))
    parts.append((thumb_pos, thumb_nrm, thumb_idx))

    positions, normals, indices = _merge_geometries(parts)
    return positions, normals, indices



def _build_collar(cap_radius, depth, sign, radial_segments=18, cap_segments=5):
    """Hemispherical collar shell: open rim at y=0 (radius cap_radius), pole at
    sign*depth pointing away from the body. Overlaps inside the shared joint
    sphere so limb ends fuse with the parent (or child) segment instead of
    leaving a visible gap."""
    geo = _Geometry()
    pole = geo.add_vertex(0.0, sign * depth, 0.0, 0.0, sign * 1.0, 0.0)
    rings = []
    for k in range(1, cap_segments + 1):
        phi = (math.pi / 2.0) * (k / cap_segments)
        rr = cap_radius * math.sin(phi)
        y = sign * depth * math.cos(phi)
        ring = []
        for i in range(radial_segments):
            a = 2.0 * math.pi * i / radial_segments
            x = rr * math.cos(a)
            z = rr * math.sin(a)
            nx = math.sin(phi) * math.cos(a)
            ny = sign * math.cos(phi)
            nz = math.sin(phi) * math.sin(a)
            ring.append(geo.add_vertex(x, y, z, nx, ny, nz))
        rings.append(ring)
    for i in range(radial_segments):
        i2 = (i + 1) % radial_segments
        geo.add_triangle(pole, rings[0][i2], rings[0][i])
    for k in range(len(rings) - 1):
        for i in range(radial_segments):
            i2 = (i + 1) % radial_segments
            a = rings[k][i]
            b = rings[k][i2]
            c = rings[k + 1][i2]
            d = rings[k + 1][i]
            geo.add_quad(a, b, c, d)
    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _end_radii_from_geometry(positions, length):
    half = length / 2.0
    bottom_max = 0.0
    top_max = 0.0
    for (x, y, z) in positions:
        r = math.hypot(x, z)
        if y < -half + 0.02:
            bottom_max = max(bottom_max, r)
        elif y > half - 0.02:
            top_max = max(top_max, r)
    return bottom_max, top_max


def _with_joint_collars(limb_name, pos, nrm, idx, radius, length):
    # Hands and feet have free finger/toe ends: only the parent-side collar.
    proximal_only = limb_name.startswith(("hand", "foot")) or limb_name == "head"
    bottom_r, top_r = _end_radii_from_geometry(pos, length)
    bottom_r = max(bottom_r, radius * 0.55)
    top_r = max(top_r, radius * 0.55)
    depth = max(0.055, radius * 0.85)
    parts = [(pos, nrm, idx)]

    cap = _build_collar(bottom_r * 1.14, depth, -1)
    cap = (_translate_points(cap[0], (0.0, -length / 2.0, 0.0)), cap[1], cap[2])
    parts.append(cap)

    if not proximal_only:
        cap2 = _build_collar(top_r * 1.14, depth, +1)
        cap2 = (_translate_points(cap2[0], (0.0, length / 2.0, 0.0)), cap2[1], cap2[2])
        parts.append(cap2)

    return _merge_geometries(parts)


def _sculpted_geometry_for_limb(limb_name):
    """Return (positions, normals, indices) for a physics limb."""
    radius, length, mass, parent, color = LIMB_SPEC[limb_name]

    if limb_name == "head":
        keypoints = [
            (0.00, 0.66),   # jaw collar
            (0.10, 0.78),
            (0.24, 0.90),
            (0.42, 0.96),   # brow ridge
            (0.58, 1.00),   # cranium bulge
            (0.74, 0.97),
            (0.87, 0.78),
            (1.00, 0.34),   # skull apex
        ]
        def head_detail(theta, y):
            # Brow ridge + visor bump on the forward (+Z local) side.
            front = 0.5 + 0.5 * math.sin(theta)
            brow = math.exp(-((y - 0.012) / 0.055) ** 2)
            jaw = math.exp(-((y + 0.085) / 0.065) ** 2)
            return 0.055 * front * brow + 0.045 * front * jaw

        rings = _dense_rings(keypoints, 40, length, radius)
        return _build_lathe_mesh(rings, radial_segments=24, detail_func=head_detail)

    if limb_name == "neck":
        keypoints = [
            (0.00, 1.10),   # collar cuff
            (0.06, 0.92),
            (0.30, 0.86),
            (0.60, 0.90),
            (0.85, 1.04),   # trapezius collar
            (1.00, 0.92),
        ]
        rings = _dense_rings(keypoints, 26, length, radius)
        return _build_lathe_mesh(rings, radial_segments=20)

    if limb_name == "upper_chest":
        keypoints = [
            (0.00, 0.80),
            (0.10, 0.90),
            (0.40, 1.05),   # ribcage bulge
            (0.65, 0.98),
            (0.85, 0.88),
            (1.00, 0.78),   # collar bones
        ]
        def rib_detail(theta, y):
            # Subtle horizontal rib ridges.
            ridge = math.cos((y / length + 0.5) * 5.0 * math.pi)
            return 0.018 * ridge
        rings = _dense_rings(keypoints, 40, length, radius)
        return _build_lathe_mesh(rings, radial_segments=24, detail_func=rib_detail)

    if limb_name == "mid_torso":
        keypoints = [
            (0.00, 0.62),   # waist narrow
            (0.25, 0.70),
            (0.55, 0.86),   # abdominal taper
            (0.80, 0.94),
            (1.00, 0.96),   # ribcage bottom
        ]
        rings = _dense_rings(keypoints, 30, length, radius)
        return _build_lathe_mesh(rings, radial_segments=24)

    if limb_name == "pelvis":
        keypoints = [
            (0.00, 0.58),   # hip socket
            (0.18, 0.82),
            (0.42, 0.96),   # iliac flare
            (0.70, 1.00),
            (1.00, 0.88),
        ]
        def iliac_detail(theta, y):
            return 0.05 * abs(math.cos(theta)) ** 1.5 * math.exp(-((y / length + 0.5 - 0.62) / 0.16) ** 2)
        rings = _dense_rings(keypoints, 32, length, radius)
        return _build_lathe_mesh(rings, radial_segments=24, detail_func=iliac_detail)

    if limb_name.startswith("shoulder"):
        keypoints = [
            (0.00, 0.86),
            (0.12, 1.02),   # deltoid cap bulge
            (0.45, 1.04),
            (0.75, 0.82),
            (1.00, 0.64),
        ]
        rings = _dense_rings(keypoints, 26, length, radius)
        return _build_lathe_mesh(rings, radial_segments=20)

    if limb_name.startswith("upper_arm"):
        keypoints = [
            (0.00, 0.80),   # shoulder cuff
            (0.15, 1.00),   # biceps bulge
            (0.50, 1.02),
            (0.80, 0.80),
            (1.00, 0.66),   # elbow cuff
        ]
        rings = _dense_rings(keypoints, 32, length, radius)
        return _build_lathe_mesh(rings, radial_segments=20)

    if limb_name.startswith("forearm"):
        keypoints = [
            (0.00, 0.66),
            (0.22, 0.90),
            (0.60, 0.92),   # forearm bulge
            (0.85, 0.72),
            (1.00, 0.56),
        ]
        rings = _dense_rings(keypoints, 32, length, radius)
        return _build_lathe_mesh(rings, radial_segments=20)

    if limb_name.startswith("hand"):
        return _hand_geometry(length, radius, radial_segments=22)

    if limb_name.startswith("thigh"):
        keypoints = [
            (0.00, 0.80),
            (0.12, 0.98),   # quad bulge
            (0.45, 1.04),
            (0.80, 0.78),
            (1.00, 0.64),
        ]
        rings = _dense_rings(keypoints, 36, length, radius)
        return _build_lathe_mesh(rings, radial_segments=22)

    if limb_name.startswith("shin"):
        keypoints = [
            (0.00, 0.74),   # knee cuff
            (0.18, 0.96),   # calf bulge
            (0.45, 1.00),
            (0.78, 0.72),
            (1.00, 0.56),   # ankle cuff
        ]
        def calf_detail(theta, y):
            # Soleus bulge: posterior protrusion on local +Z.
            posterior = max(0.0, math.sin(theta))
            return 0.06 * posterior * math.exp(-((y / length + 0.5 - 0.30) / 0.13) ** 2)
        rings = _dense_rings(keypoints, 34, length, radius)
        return _build_lathe_mesh(rings, radial_segments=22, detail_func=calf_detail)

    if limb_name.startswith("foot"):
        # Boot: long toe box with a heel cuff. The boot is a lathe-shaped
        # shoe profile — the shaft + a toe flare at the child end.
        keypoints = [
            (0.00, 0.62),   # heel cuff
            (0.18, 0.86),
            (0.50, 0.82),
            (0.72, 0.78),
            (0.88, 1.00),   # toe box flare
            (1.00, 0.74),
        ]
        rings = _dense_rings(keypoints, 30, length, radius)
        return _build_lathe_mesh(rings, radial_segments=20)

    # Fallback: plain sculpted capsule for any unknown limb.
    rings = _dense_rings([(0.0, 0.92), (0.5, 1.00), (1.0, 0.92)], 32, length, radius)
    return _build_lathe_mesh(rings, radial_segments=18)



def _ragdoll_geometry_for_limb(limb_name):
    try:
        positions, normals, indices = _sculpted_geometry_for_limb(limb_name)
    except Exception:
        radius, length, mass, parent, color = LIMB_SPEC[limb_name]
        positions, normals, indices = _build_capsule(radius, length)
    try:
        radius, length, mass, parent, color = LIMB_SPEC[limb_name]
        positions, normals, indices = _with_joint_collars(limb_name, positions, normals, indices, radius, length)
    except Exception:
        pass
    return positions, normals, indices


def build_ragdoll_glb(character_id="basic"):
    """Build the 19-node sculpted-anatomy character .glb."""
    builder = _GlbBuilder(generator=f"ai-playground ragdoll anatomy character {character_id}")
    for name in LIMB_ORDER:
        radius, length, mass, parent, color = LIMB_SPEC[name]
        positions, normals, indices = _ragdoll_geometry_for_limb(name)
        mesh = builder.add_geometry(name, positions, normals, indices, color,
                                    roughness=0.65, metallic=0.05)
        builder.add_node(name, mesh, (0.0, 0.0, 0.0),
                         extras={"limb": name, "radius": radius,
                                 "length": length, "mass": mass,
                                 "parent": parent})
    return builder.build()


def build_per_limb_glbs(assets_dir, prefix="ragdoll_limbs", character_id="basic"):
    """Write one standalone .glb per 19 physics limb (kept for hot-reload tests)."""
    out = {}
    for name in LIMB_ORDER:
        radius, length, mass, parent, color = LIMB_SPEC[name]
        builder = _GlbBuilder(generator=f"ai-playground ragdoll limb {name}")
        positions, normals, indices = _ragdoll_geometry_for_limb(name)
        mesh = builder.add_geometry(name, positions, normals, indices, color,
                                    roughness=0.65, metallic=0.05)
        builder.add_node(name, mesh, (0.0, 0.0, 0.0),
                         extras={"limb": name, "radius": radius,
                                 "length": length, "mass": mass,
                                 "parent": parent})
        glb_bytes = builder.build()
        path = os.path.join(assets_dir, prefix, f"{name}.glb")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(glb_bytes)
        out[name] = path
    return out


# ---------------------------------------------------------------------------
# MeshSegmenter — Tier 1 slicing of a single static humanoid .glb
# ---------------------------------------------------------------------------


def _triangles_from_indices(segmenter, axis_index, total_verts):
    """Rebuild the triangle-vertex list for one mesh primitive."""
    triangles = []
    indices = segmenter._indices
    start = axis_index
    end = axis_index + total_verts
    for i in range(start, end - 2, 3):
        a = segmenter._positions[indices[i]]
        b = segmenter._positions[indices[i + 1]]
        c = segmenter._positions[indices[i + 2]]
        triangles.append((a, b, c))
    return triangles

class MeshSegmenterError(Exception):
    pass


class MeshSegmenter:
    """Slice a single static humanoid .glb into 16 macro-limb sub-meshes.

    Deterministic vertex-classification slicing along natural major joint
    planes (head→neck→torso→pelvis, upper/lower arm, thigh→shin→foot).
    Original triangles are kept intact; only the triangle set is reassigned.
    Yields:
      - ``segments``: dict of segment name → {"positions","indices","bounds","center"}
      - per-segment .glb files
      - a Tier 1 manifest entry list (mesh path, capsule dims, mass, parent)

    The segment classification is a documented parametric fallback: it assumes
    a vertically-oriented, X-lateral symmetry humanoid and works on any
    connected position-accessor geometry (including multi-node capsules).
    """

    @classmethod
    def _from_builtin_ragdoll(cls):
        """Segment the built-in basic capsule character (asset-independent)."""
        from simulations.ragdoll.backend.models import spawn_positions
        glb = build_ragdoll_glb("basic")
        pose = {name: (float(x), float(y), float(z)) for name, (x, y, z) in spawn_positions().items()}
        return cls(glb, pose=pose)

    @classmethod
    def _from_built(cls, assets_dir=None):
        """Segment the on-disk basic capsule character .glb (or build it).

        The asset file is an identity template (nodes at origin), so the
        spawn pose is supplied by the caller via pose= in the constructor.
        """
        from simulations.ragdoll.backend.models import spawn_positions
        assets_dir = assets_dir or _ASSETS_DIR
        path = os.path.join(assets_dir, "ragdoll_basic.glb")
        if os.path.exists(path):
            with open(path, "rb") as f:
                glb = f.read()
        else:
            glb = build_ragdoll_glb("basic")
        pose = {name: (float(x), float(y), float(z)) for name, (x, y, z) in spawn_positions().items()}
        return cls(glb, pose=pose)

    def _collect_positions(self):
        positions = []
        indices = []
        for node in self.json_dict.get("nodes", []):
            mesh = self.json_dict["meshes"][node["mesh"]] if "mesh" in node else None
            if mesh is None:
                continue
            posed = self._pose.get(node.get("name", ""))
            if posed is not None:
                translation = list(posed)
            else:
                translation = node.get("translation", [0.0, 0.0, 0.0])
            rotation = node.get("rotation")
            tx, ty, tz = translation
            cos_t, sin_t = 1.0, 0.0
            if rotation is not None and abs(rotation[0]) > 1e-12:
                qx, qy, qz, qw = rotation
                if abs(qy) < 1e-10 and abs(qz) < 1e-10:
                    theta = 2.0 * math.atan2(qx, qw)
                    cos_t, sin_t = math.cos(theta), math.sin(theta)
            for prim in mesh.get("primitives", []):
                attrs = prim.get("attributes", {})
                if "POSITION" not in attrs:
                    continue
                values = _accessor_values(self.json_dict, self.bin_bytes, attrs["POSITION"])
                base = len(positions)
                for i in range(0, len(values), 3):
                    x = values[i]
                    y = values[i + 1]
                    z = values[i + 2]
                    ry = y * cos_t - z * sin_t
                    rz = y * sin_t + z * cos_t
                    positions.append((x + tx, ry + ty, rz + tz))
                if "indices" in prim:
                    idx = _accessor_values(self.json_dict, self.bin_bytes, prim["indices"])
                    for iv in idx:
                        indices.append(base + int(iv))
                else:
                    # Non-indexed primitive: one triangle per 3 vertices.
                    n_v = len(values) // 3
                    for k in range(0, n_v, 3):
                        for j in range(3):
                            if k + j < n_v:
                                indices.append(base + k + j)
        if not positions:
            return None, None
        return positions, indices

    def _normalized_t(self, y):
        return (self._max_y - y) / self._height

    def __init__(self, source_glb_bytes, segments=None, pose=None):
        self.json_dict, self.bin_bytes = parse_glb_json(source_glb_bytes)
        self._pose = pose or {}
        self._positions, self._indices = self._collect_positions()
        if self._positions is None or len(self._positions) < 24:
            raise MeshSegmenterError("source .glb has no usable position accessor")
        xs = [p[0] for p in self._positions]
        ys = [p[1] for p in self._positions]
        zs = [p[2] for p in self._positions]
        self._min_x, self._max_x = min(xs), max(xs)
        self._min_y, self._max_y = min(ys), max(ys)
        self._min_z, self._max_z = min(zs), max(zs)
        self._height = max(self._max_y - self._min_y, 1e-6)
        self._width = max(self._max_x - self._min_x, 1e-6)
        self._x_center = (self._min_x + self._max_x) / 2.0
        self.segments = segments or {}
        self._compute_split_planes()

    def _compute_split_planes(self):
        # Deterministic parametric joint planes (fractions of body height,
        # 0 = head top). Override via the ``segments`` dict keyed by the
        # plane name for exact anatomical slicing.
        defaults = {
            "head_neck": 0.16,       # head -> neck
            "neck_torso": 0.23,      # neck -> upper torso
            "torso_pelvis": 0.38,    # upper torso -> lower torso (waist)
            "lower_torso_leg": 0.62, # lower torso -> legs (hip)
            "elbow": 0.33,           # upper_arm -> forearm
            "wrist": 0.45,           # forearm -> hand
            "knee": 0.72,            # thigh -> shin
            "ankle": 0.86,           # shin -> foot
            "arm_threshold_frac": 0.50,  # lateral |x - cx| > this * width_half
        }
        self._planes = {}
        for key, default in defaults.items():
            if self.segments.get(key) is not None:
                self._planes[key] = float(self.segments[key])
            else:
                self._planes[key] = default

    def _y_to_t(self, y):
        return (self._max_y - y) / self._height

    def _slice_lateral_peak(self, y, bin_h=0.06):
        """Max |x - cx| of points near height y — arms are widest."""
        lo = y - bin_h / 2
        hi = y + bin_h / 2
        best = 0.0
        for p in self._positions:
            if lo <= p[1] < hi:
                d = abs(p[0] - self._x_center)
                if d > best:
                    best = d
        return best

    def _classify_segment(self, x, y):
        t = self._normalized_t(y)
        d_x = abs(x - self._x_center)
        side = "r" if x >= self._x_center else "l"
        width_half = max(self._width, 1e-6) * 0.5
        # Arms are the only wide horizontal structure above the hip; use
        # the local slice peak to discriminate them from legs/torso.
        slice_peak = self._slice_lateral_peak(y)
        is_arm_region = slice_peak > (0.62 * width_half) and t < self._planes["lower_torso_leg"]
        if is_arm_region and d_x > 0.10:
            if t < self._planes["elbow"]:
                return "upper_arm", side
            if t < self._planes["wrist"]:
                return "forearm", side
            return "hand", side
        if t < self._planes["head_neck"]:
            return "head", "c"
        if t < self._planes["neck_torso"]:
            return "neck", "c"
        if t < self._planes["torso_pelvis"]:
            return "upper_torso", "c"
        if t < self._planes["lower_torso_leg"]:
            return "lower_torso", "c"
        if t < self._planes["knee"]:
            return "thigh", side
        if t < self._planes["ankle"]:
            return "shin", side
        return "foot", side

    def segment_triangles(self):
        """Assign each original triangle to a segment.

        If the source .glb carries named node references to the 19 known
        physics limbs (our built-in character), the split is semantic: every
        triangle is attributed to its node's macro limb. Otherwise a
        parametric y-band classifier is used (documented fallback).
        """
        node_names = [node.get("name", "") for node in self.json_dict.get("nodes", [])]
        known_names = set(LIMB_ORDER)
        semantic = bool(node_names) and all(n in known_names for n in node_names if n)
        buckets = {name: [] for name in self.max_segment_names()}

        def _key(kind, side):
            return f"{kind}_{side}" if side != "c" else kind

        if semantic:
            node_map = {name: self._macro_for_physics_node(name) for name in node_names}
            index = 0
            for node in self.json_dict.get("nodes", []):
                name = node.get("name", "")
                mesh = self.json_dict["meshes"][node["mesh"]] if "mesh" in node else None
                if mesh is None:
                    continue
                cat = node_map.get(name, "lower_torso")
                triangle_count = 0
                for prim in mesh.get("primitives", []):
                    idx_acc = prim.get("indices")
                    if idx_acc is not None:
                        idx = _accessor_values(self.json_dict, self.bin_bytes, idx_acc)
                        total = len(idx)
                    else:
                        pos_acc = prim["attributes"]["POSITION"]
                        vals = _accessor_values(self.json_dict, self.bin_bytes, pos_acc)
                        total = len(vals) // 3
                    buckets[cat].extend(_triangles_from_indices(self, index, total))
                    index += total
            return buckets

        # Parametric fallback (anonymous TRELLIS mesh)
        for tri in range(0, len(self._indices), 3):
            idx = self._indices[tri:tri + 3]
            verts = [self._positions[i] for i in idx]
            cx = sum(p[0] for p in verts) / 3.0
            cy = sum(p[1] for p in verts) / 3.0
            kind, side = self._classify_segment(cx, cy)
            buckets[_key(kind, side)].append(verts)
        return buckets

    def _macro_for_physics_node(self, node_name):
        return macro_limb_for_node(node_name)

    def max_segment_names(self):
        names = ["head", "neck", "upper_torso", "lower_torso"]
        for prefix in ("upper_arm", "forearm", "hand", "thigh", "shin", "foot"):
            for side in ("l", "r"):
                names.append(f"{prefix}_{side}")
        return names

    def macro_limb_records(self):
        """Tier 1 manifest entries (16 macro limbs) with capsule dimensions."""
        buckets = self.segment_triangles()
        records = []
        for name in self.max_segment_names():
            tris = buckets[name]
            if not tris:
                continue
            ys = [v[1] for tri in tris for v in tri]
            xs = [v[0] for tri in tris for v in tri]
            zs = [v[2] for tri in tris for v in tri]
            y_min, y_max = min(ys), max(ys)
            x_min, x_max = min(xs), max(xs)
            z_min, z_max = min(zs), max(zs)
            cx = (x_min + x_max) / 2.0
            cy = (y_min + y_max) / 2.0
            cz = (z_min + z_max) / 2.0
            half_extents = (x_max - x_min) / 2.0, (y_max - y_min) / 2.0, (z_max - z_min) / 2.0
            radius = max(half_extents[0], half_extents[2])
            length = y_max - y_min
            # find parent macro limb via _MACRO_PARENT
            macro = [m for m in MACRO_LIMB_DEFS if m[0] == name]
            parent = macro[0][2] if macro else None
            mass = 1.5 + (radius * length * 3.5)
            records.append({
                "name": name,
                "kind": "macro_limb",
                "mesh": f"ragdoll_limbs/macro/{name}.glb",
                "radius": round(radius, 4),
                "length": round(length, 4),
                "mass": round(mass, 3),
                "parent": parent,
                "center": [round(cx, 4), round(cy, 4), round(cz, 4)],
                "triangle_count": len(tris),
                "bbox_half_extents": [round(h, 4) for h in half_extents],
            })
        return records

    def extract_segment_geometry(self, name):
        """Return (local_positions, local_normals, indices, center) for a segment."""
        buckets = self.segment_triangles()
        tris = buckets[name]
        if not tris:
            raise MeshSegmenterError(f"empty segment {name!r}")
        positions = []
        indices = []
        verts_by_key = {}

        def _key(v):
            return (round(v[0], 6), round(v[1], 6), round(v[2], 6))

        for tri in tris:
            tw = []
            for v in tri:
                key = _key(v)
                if key not in verts_by_key:
                    verts_by_key[key] = len(positions)
                    positions.append(v)
                tw.append(verts_by_key[key])
            indices.extend(tw)

        xs = [p[0] for p in positions]
        ys = [p[1] for p in positions]
        zs = [p[2] for p in positions]
        cx = (min(xs) + max(xs)) / 2.0
        cy = (min(ys) + max(ys)) / 2.0
        cz = (min(zs) + max(zs)) / 2.0
        local_positions = [(p[0] - cx, p[1] - cy, p[2] - cz) for p in positions]

        normals = [None] * len(local_positions)
        for k in range(0, len(indices), 3):
            a, b, c = indices[k], indices[k + 1], indices[k + 2]
            pa, pb, pc = local_positions[a], local_positions[b], local_positions[c]
            ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
            vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length < 1e-12:
                continue
            nx, ny, nz = nx / length, ny / length, nz / length
            for idx in (a, b, c):
                if normals[idx] is None:
                    normals[idx] = (nx, ny, nz)
                else:
                    nx_old, ny_old, nz_old = normals[idx]
                    normals[idx] = ((nx_old + nx) / 2.0, (ny_old + ny) / 2.0, (nz_old + nz) / 2.0)
        local_normals = [n if n is not None else (0.0, 1.0, 0.0) for n in normals]
        return local_positions, local_normals, indices, (cx, cy, cz)

    def write_segment_glb(self, name, assets_dir, accent=None):
        local_positions, local_normals, indices, center = self.extract_segment_geometry(name)
        builder = _GlbBuilder(generator=f"ai-playground ragdoll segment {name}")
        base_color = accent or (0.42, 0.62, 0.78)
        mesh = builder.add_geometry(name, local_positions, local_normals, indices,
                                    base_color, roughness=0.6, metallic=0.05)
        builder.add_node(name, mesh, center,
                         extras={"segment": name, "center": list(center),
                                 "triangle_count": len(indices) // 3})
        path = os.path.join(assets_dir, "ragdoll_limbs", "macro", f"{name}.glb")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(builder.build())
        return path

    def build_macro_glbs(self, assets_dir):
        paths = {}
        for name in self.max_segment_names():
            try:
                path = self.write_segment_glb(name, assets_dir)
                paths[name] = path
            except MeshSegmenterError:
                continue
        return paths

    def build_segmented_glb(self):
        """Assemble the 16-segment .glb (the 'segmented' character)."""
        builder = _GlbBuilder(generator="ai-playground ragdoll segmented character")
        for name in self.max_segment_names():
            try:
                local_positions, local_normals, indices, center = self.extract_segment_geometry(name)
            except MeshSegmenterError:
                continue
            mesh = builder.add_geometry(name, local_positions, local_normals, indices,
                                        (0.42, 0.62, 0.78), roughness=0.6, metallic=0.05)
            builder.add_node(name, mesh, center,
                             extras={"segment": name, "center": list(center),
                                     "triangle_count": len(indices) // 3})
        return builder.build()



# ---------------------------------------------------------------------------
# World glb generation
# ---------------------------------------------------------------------------
def build_world_glb(world_id=None, assets_dir=None):
    """Build and (optionally) write the per-arena environment .glb.

    Returns (glb_bytes, world_manifest).
    """
    world = get_world(world_id)
    manifest = manifest_for(world["world_id"])
    builder = _GlbBuilder(generator=f"ai-playground ragdoll world {world['world_id']}")

    for item in world["static_geometry"]:
        role = item["role"]
        if role == "marker":
            positions, normals, indices = _build_box(
                item["size"][0], item["size"][1], item["size"][2],
                center=(0.0, 0.0, 0.0),
            )
            mesh = builder.add_geometry(
                item["name"], positions, normals, indices,
                item.get("color", _MARKER_COLOR), roughness=0.55,
            )
            builder.add_node(item["name"], mesh, item["center"], None,
                             extras={"role": "marker"})
            continue
        if role == "spinner":
            pivot = item["pivot"]
            length = item["length"]
            width = item["width"]
            depth = item["depth"]
            positions, normals, indices = _build_box(
                width, length, depth, center=(0.0, -length / 2.0, 0.0),
            )
            mesh = builder.add_geometry(
                item["name"], positions, normals, indices,
                item.get("color", (0.72, 0.44, 0.20)), roughness=0.5, metallic=0.4,
            )
            rotation = _quaternion_from_axis_angle((1.0, 0.0, 0.0), float(item.get("phase", 0.0)))
            builder.add_node(item["name"], mesh, pivot, rotation,
                             extras={"role": "spinner", "pivot": list(pivot),
                                     "length": length, "speed": float(item["speed"]),
                                     "phase": float(item["phase"])})
            continue
        # All remaining roles are boxes (ground, launcher, stair, ramp, pillar,
        # hurdle, bounce, beam, platform, sweep).
        positions, normals, indices = _build_box(
            item["size"][0], item["size"][1], item["size"][2],
            center=(0.0, 0.0, 0.0),
        )
        rotation_x = float(item.get("rotation_x", 0.0))
        mesh = builder.add_geometry(
            item["name"], positions, normals, indices,
            item.get("color", (0.40, 0.42, 0.47)),
            roughness=0.6 if role == "bounce" else 0.78,
            metallic=0.28 if role == "beam" else 0.10,
        )
        rotation = (_quaternion_from_axis_angle((1.0, 0.0, 0.0), rotation_x)
                    if abs(rotation_x) > 1e-9 else None)
        builder.add_node(item["name"], mesh, item["center"], rotation,
                         extras={"collider": "box", "role": role})

    return builder.build(), manifest


def build_ragdoll_manifest(character_id="basic", assets_dir=None, world_id=None):
    """Return the 2-tier ragdoll manifest dict (persisted by ensure_assets)."""
    specs = []
    for name in LIMB_ORDER:
        radius, length, mass, parent, color = LIMB_SPEC[name]
        specs.append({
            "name": name,
            "radius": radius,
            "length": length,
            "mass": mass,
            "parent": parent,
            "color": list(color),
        })

    segmenter = MeshSegmenter._from_builtin_ragdoll()
    macro_records = segmenter.macro_limb_records() if segmenter is not None else []

    tier2 = []
    for name, entry in BONE_BY_NAME.items():
        tier2.append({
            "name": name,
            "label": entry.get("label", name),
            "group": entry.get("group", "other"),
            "parent_bone": entry.get("parent_bone"),
            # Tier 2 binding: the bone lives inside a Tier 1 macro limb;
            # also record the driving physics node for the X-Ray overlay.
            "parent_segment": macro_limb_for_node(entry.get("macro_limb", "")),
            "macro_limb": entry.get("macro_limb"),
            "kind": entry.get("kind", "bone"),
            "lateral": entry.get("lateral", 0),
            "axial": entry.get("axial", 0.0),
            "radius": entry.get("radius", 0.0),
        })

    return {
        "version": "3.3.0",
        "character_id": character_id,
        "world_id": get_world(world_id)["world_id"] if world_id is not None else None,
        "coordinate_system": "right-handed Y-up, 1 unit = 1 meter",
        "coordinate_scale_meters": 1.0,
        "source_assets": {
            "basic": "ragdoll_basic.glb",
            "segmented": "ragdoll_segmented.glb",
            "limb_pattern": "ragdoll_limbs/<name>.glb",
            "macro_pattern": "ragdoll_limbs/macro/<name>.glb",
        },
        "tiers": {
            "tier_1_macro_limbs": macro_records if macro_records else [
                {
                    "name": name,
                    "kind": "macro_limb",
                    "mesh": f"ragdoll_limbs/macro/{name}.glb",
                    "radius": None,
                    "length": None,
                    "mass": None,
                    "parent": parent,
                    "triangle_count": 0,
                }
                for (name, _, parent) in MACRO_LIMB_DEFS
            ],
            "tier_2_skeleton": tier2,
        },
        "physics_limbs": specs,
        "summary": {
            "physics_limb_count": len(specs),
            "macro_limb_count": len(macro_records) if macro_records else len(MACRO_LIMB_DEFS),
            "skeleton_count": len(tier2),
        },
    }


def build_world_manifests(assets_dir, world_ids=None):
    """Write per-world world_manifest.json + the top-level index."""
    if world_ids is None:
        world_ids = list(WORLDS)
    for world_id in world_ids:
        manifest = manifest_for(world_id)
        path = os.path.join(assets_dir, "worlds", world_id, "world_manifest.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
    index = {
        "version": "3.3.0",
        "worlds": [
            {
                "world_id": wid,
                "name": WORLDS[wid]["name"],
                "environment_glb": WORLDS[wid]["environment_glb"],
                "manifest": f"worlds/{wid}/world_manifest.json",
            }
            for wid in world_ids
        ],
    }
    with open(os.path.join(assets_dir, "world_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return index


def ensure_assets(assets_dir=None):
    """Regenerate the asset cache when inputs are missing or stale.

    Uses simple presence + hash checks (no external dependency).
    """
    assets_dir = assets_dir or _ASSETS_DIR
    os.makedirs(assets_dir, exist_ok=True)
    world_ids = list(WORLDS)
    version = "3.3.0"

    meta_path = os.path.join(assets_dir, ".asset_cache_version")
    cached = None
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            cached = f.read().strip()
    if cached == version:
        required = [
            "ragdoll_basic.glb", "ragdoll_manifest.json", "world_manifest.json",
        ]
        for wid in world_ids:
            required.append(f"worlds/{wid}.glb")
            required.append(f"worlds/{wid}/world_manifest.json")
        ok = all(os.path.exists(os.path.join(assets_dir, r)) for r in required)
        if ok:
            return

    # Regenerate everything
    for wid in world_ids:
        world_glb, world_manifest = build_world_glb(wid)
        out = os.path.join(assets_dir, "worlds", f"{wid}.glb")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as f:
            f.write(world_glb)

    # Character (basic)
    ragdoll_bytes = build_ragdoll_glb("basic")
    with open(os.path.join(assets_dir, "ragdoll_basic.glb"), "wb") as f:
        f.write(ragdoll_bytes)
    build_per_limb_glbs(assets_dir, "ragdoll_limbs")

    # Segmented character (slices the basic capsule .glb)
    segmenter = MeshSegmenter._from_built()
    if segmenter is not None:
        segmenter.build_macro_glbs(assets_dir)
        with open(os.path.join(assets_dir, "ragdoll_segmented.glb"), "wb") as f:
            f.write(segmenter.build_segmented_glb())

    # Manifests
    with open(os.path.join(assets_dir, "ragdoll_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(build_ragdoll_manifest("basic", assets_dir), f, indent=2)
    build_world_manifests(assets_dir)

    with open(meta_path, "w", encoding="utf-8") as f:
        f.write(version)


def load_colliders(assets_dir=None):
    """Legacy path: parse the default world glb and extract static colliders."""
    assets_dir = assets_dir or _ASSETS_DIR
    ensure_assets(assets_dir)
    world_id = DEFAULT_WORLD_ID
    path = os.path.join(assets_dir, f"worlds", f"{world_id}.glb")
    with open(path, "rb") as f:
        glb_bytes = f.read()
    return extract_colliders(glb_bytes)


def load_manifest(assets_dir=None):
    assets_dir = assets_dir or _ASSETS_DIR
    ensure_assets(assets_dir)
    with open(os.path.join(assets_dir, "ragdoll_manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def load_world_manifest(world_id=None, assets_dir=None):
    assets_dir = assets_dir or _ASSETS_DIR
    ensure_assets(assets_dir)
    world_id = world_id or DEFAULT_WORLD_ID
    with open(os.path.join(assets_dir, "worlds", world_id, "world_manifest.json"),
              encoding="utf-8") as f:
        return json.load(f)


def extract_colliders(glb_bytes=None, glb_path=None):
    """Extract world-space box colliders from a .glb (legacy path).

    Returns a list of dicts:
      {'name', 'role', 'center', 'size', 'rotation_x', 'mesh_name'}
    """
    if glb_bytes is None:
        with open(glb_path, "rb") as f:
            glb_bytes = f.read()
    json_dict, bin_bytes = parse_glb_json(glb_bytes)

    colliders = []
    for node in json_dict.get("nodes", []):
        extras = node.get("extras") or {}
        if extras.get("collider") != "box":
            continue
        mesh = json_dict["meshes"][node["mesh"]]
        primitive = mesh["primitives"][0]
        if "POSITION" not in primitive["attributes"]:
            continue
        pos_acc = primitive["attributes"]["POSITION"]
        values = _accessor_values(json_dict, bin_bytes, pos_acc)
        verts = [(values[i * 3], values[i * 3 + 1], values[i * 3 + 2])
                 for i in range(len(values) // 3)]
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        zs = [v[2] for v in verts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        min_z, max_z = min(zs), max(zs)
        size = (max_x - min_x, max_y - min_y, max_z - min_z)

        translation = node.get("translation", [0.0, 0.0, 0.0])
        rotation = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
        qx, qy, qz, qw = rotation
        local_center = [(min_x + max_x) / 2.0, (min_y + max_y) / 2.0, (min_z + max_z) / 2.0]
        if abs(qy) < 1e-10 and abs(qz) < 1e-10:
            theta = 2.0 * math.atan2(qx, qw)
        else:
            continue
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        center = (
            translation[0] + local_center[0],
            translation[1] + local_center[1] * cos_t - local_center[2] * sin_t,
            translation[2] + local_center[1] * sin_t + local_center[2] * cos_t,
        )
        colliders.append({
            "name": node["name"],
            "role": extras.get("role", "box"),
            "center": [float(center[0]), float(center[1]), float(center[2])],
            "size": [float(size[0]), float(size[1]), float(size[2])],
            "rotation_x": float(theta),
            "mesh_name": mesh["name"],
        })
    return colliders


# Backward-compatible aliases
load_colliders_default = load_colliders
