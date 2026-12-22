"""Procedural glTF 2.0 (.glb) assets for the ragdoll V3 simulation.

Built entirely in Python (standard library only), Y-up, right-handed,
1 unit = 1 meter, cached under ``assets/`` next to this module.

Contents
--------
- ``arena_basic.glb`` -- ground plane with distance markers, one angled
  launch/landing ramp, and a raised launcher platform.
- ``ragdoll_basic.glb`` -- 19 per-limb capsule meshes (one node per limb),
  plus standalone per-limb .glb files under ``ragdoll_limbs/`` so later
  TRELLIS .glb assets can drop in.
- ``ragdoll_manifest.json`` -- declarative descriptor mapping each limb to
  its mesh references, capsule radius/length, mass and joint anchor offset.

``load_colliders()`` parses the generated arena back out and turns named
collider meshes into world-space boxes (the WorldCollider used by the
physics solver), so the physics collides directly with the .glb geometry.
"""

import json
import math
import os
import struct

# ---------------------------------------------------------------------------
# World layout (meters). Launch direction is +Z (away from the launcher),
# vertical is +Y, lateral is +X. Every collider derives from this layout.
# ---------------------------------------------------------------------------
GRAVITY = 9.81  # noqa: F401  (kept in sync with models.py; used by tests)

ARENA_NAME = "basic"
ARENA_LABEL = "Basic 3D Arena"
ARENA_DESCRIPTION = (
    "Ground plane with distance markers and a single angled "
    "launch/landing ramp."
)

GROUND_WIDTH = (
    140.0  # lateral span (x); wide enough for worst-case 40 m/s presets
)
GROUND_LENGTH = 80.0  # forward span (z)
GROUND_THICKNESS = 0.5
GROUND_CENTER_Z = 34.0  # ground spans z in [-6, 74]
MARKER_STEP = 5.0  # distance-marker spacing (z)
MARKER_LATERAL_X = 3.5  # lateral offset of the marker strip
MARKER_WIDTH = 2.0  # lateral width of a marker strip
MARKER_LENGTH = 0.5  # marker strip depth (z)
MARKER_HEIGHT = 0.04
RAMP_WIDTH = 4.0  # lateral width
RAMP_THICKNESS = 0.25
RAMP_LENGTH = 8.2  # along the slope
RAMP_ANGLE_DEG = 13.4  # inclination of the slope (positive drops toward +Z)
RAMP_CENTER_Z = 10.0  # center along +Z
RAMP_CENTER_Y = 1.0
LAUNCHER_TOP_Y = 1.4
LAUNCHER_THICKNESS = 0.3
LAUNCHER_WIDTH = 1.6  # lateral (x) width
LAUNCHER_DEPTH = 1.2  # forward (z) depth
LAUNCHER_POS_Z = 0.0  # launcher centered at z = 0
LAUNCHER_CENTER_Y = LAUNCHER_TOP_Y - LAUNCHER_THICKNESS / 2.0

# Limbs: (name, visual radius, visual capsule length, mass, parent)
# Visual capsule length >= its radius; the physics collider radius comes from
# the node radius (max of endpoint radii).
LIMB_SPEC = {
    "head": {
        "radius": 0.17,
        "length": 0.34,
        "mass": 5.5,
        "parent": "neck",
        "color": (0.909, 0.706, 0.722),
    },
    "neck": {
        "radius": 0.09,
        "length": 0.20,
        "mass": 1.5,
        "parent": "upper_chest",
        "color": (0.909, 0.706, 0.722),
    },
    "upper_chest": {
        "radius": 0.21,
        "length": 0.36,
        "mass": 14.0,
        "parent": "mid_torso",
        "color": (0.298, 0.686, 0.314),
    },
    "mid_torso": {
        "radius": 0.22,
        "length": 0.30,
        "mass": 18.0,
        "parent": "pelvis",
        "color": (0.298, 0.686, 0.314),
    },
    "pelvis": {
        "radius": 0.20,
        "length": 0.32,
        "mass": 24.0,
        "parent": "mid_torso",
        "color": (0.173, 0.490, 0.263),
    },
    "shoulder_l": {
        "radius": 0.10,
        "length": 0.22,
        "mass": 2.2,
        "parent": "upper_chest",
        "color": (0.306, 0.659, 0.847),
    },
    "shoulder_r": {
        "radius": 0.10,
        "length": 0.22,
        "mass": 2.2,
        "parent": "upper_chest",
        "color": (0.306, 0.659, 0.847),
    },
    "upper_arm_l": {
        "radius": 0.095,
        "length": 0.32,
        "mass": 3.0,
        "parent": "shoulder_l",
        "color": (0.306, 0.659, 0.847),
    },
    "upper_arm_r": {
        "radius": 0.095,
        "length": 0.32,
        "mass": 3.0,
        "parent": "shoulder_r",
        "color": (0.306, 0.659, 0.847),
    },
    "forearm_l": {
        "radius": 0.085,
        "length": 0.30,
        "mass": 2.6,
        "parent": "upper_arm_l",
        "color": (0.306, 0.659, 0.847),
    },
    "forearm_r": {
        "radius": 0.085,
        "length": 0.30,
        "mass": 2.6,
        "parent": "upper_arm_r",
        "color": (0.306, 0.659, 0.847),
    },
    "hand_l": {
        "radius": 0.065,
        "length": 0.20,
        "mass": 1.2,
        "parent": "forearm_l",
        "color": (0.909, 0.706, 0.722),
    },
    "hand_r": {
        "radius": 0.065,
        "length": 0.20,
        "mass": 1.2,
        "parent": "forearm_r",
        "color": (0.909, 0.706, 0.722),
    },
    "thigh_l": {
        "radius": 0.13,
        "length": 0.44,
        "mass": 7.5,
        "parent": "pelvis",
        "color": (0.957, 0.635, 0.384),
    },
    "thigh_r": {
        "radius": 0.13,
        "length": 0.44,
        "mass": 7.5,
        "parent": "pelvis",
        "color": (0.957, 0.635, 0.384),
    },
    "shin_l": {
        "radius": 0.10,
        "length": 0.44,
        "mass": 5.5,
        "parent": "thigh_l",
        "color": (0.957, 0.635, 0.384),
    },
    "shin_r": {
        "radius": 0.10,
        "length": 0.44,
        "mass": 5.5,
        "parent": "thigh_r",
        "color": (0.957, 0.635, 0.384),
    },
    "foot_l": {
        "radius": 0.075,
        "length": 0.24,
        "mass": 2.0,
        "parent": "shin_l",
        "color": (0.545, 0.369, 0.224),
    },
    "foot_r": {
        "radius": 0.075,
        "length": 0.24,
        "mass": 2.0,
        "parent": "shin_r",
        "color": (0.545, 0.369, 0.224),
    },
}

LIMB_ORDER = list(LIMB_SPEC)

# Collider roles. Physics reads these from the glb geometry; the friction and
# restitution constants live in models.py (surfaces), not in the assets.
_COLLIDER_ROLES = {"ground", "ramp", "launcher"}

_ASSETS_DIR = os.path.join(os.path.dirname(__file__), "assets")

# glTF 2.0 magic and chunk type identifiers.
_GLB_MAGIC = 0x46546C67  # 'glTF'
_GLB_VERSION = 2
_JSON_CHUNK_TYPE = 0x4E4F534A  # 'JSON'
_BIN_CHUNK_TYPE = 0x004E4942  # 'BIN\0'

# glTF constant values.
_COMPONENT_TYPE_FLOAT32 = 5126  # glTF 2.0: 5126 = FLOAT32 (5125 = UINT32)
_COMPONENT_TYPE_UINT16 = 5123
_TARGET_ARRAY_BUFFER = 34962
_TARGET_ELEMENT_ARRAY_BUFFER = 34963


# ---------------------------------------------------------------------------
# Geometry building blocks
# ---------------------------------------------------------------------------
class _Geometry:
    """Position/normal/index lists plus an outward-facing winding pass."""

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
        """Add a quad as two triangles (a,b,c) and (a,c,d)."""
        self.indices.extend((a, b, c))
        self.indices.extend((a, c, d))

    @staticmethod
    def _face_normal(a, b, c):
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        return (
            uy * vz - uz * vy,
            uz * vx - ux * vz,
            ux * vy - uy * vx,
        )

    def ensure_outward(self):
        """Flip inward-facing triangles to point outward."""
        fixed = []
        for k in range(0, len(self.indices), 3):
            i = self.indices[k]
            j = self.indices[k + 1]
            m = self.indices[k + 2]
            normal = self._face_normal(
                self.positions[i], self.positions[j], self.positions[m]
            )
            avg = [
                (self.normals[i][0] + self.normals[j][0] + self.normals[m][0])
                / 3.0,
                (self.normals[i][1] + self.normals[j][1] + self.normals[m][1])
                / 3.0,
                (self.normals[i][2] + self.normals[j][2] + self.normals[m][2])
                / 3.0,
            ]
            dot = normal[0] * avg[0] + normal[1] * avg[1] + normal[2] * avg[2]
            if dot < 0.0:
                fixed.extend((i, m, j))
            else:
                fixed.extend((i, j, m))
        self.indices = fixed


def _build_box(w, h, d):
    """Axis-aligned box centered at the origin."""
    hw, hh, hd = w / 2.0, h / 2.0, d / 2.0
    geo = _Geometry()

    def v(x, y, z, nx, ny, nz):
        return geo.add_vertex(x, y, z, nx, ny, nz)

    # +Z face (front) - outward normal +Z
    fz0 = v(-hw, -hh, hd, 0, 0, 1)
    fz1 = v(hw, -hh, hd, 0, 0, 1)
    fz2 = v(hw, hh, hd, 0, 0, 1)
    fz3 = v(-hw, hh, hd, 0, 0, 1)
    geo.add_quad(fz0, fz1, fz2, fz3)
    # -Z face (back)
    bz0 = v(-hw, -hh, -hd, 0, 0, -1)
    bz1 = v(hw, -hh, -hd, 0, 0, -1)
    bz2 = v(hw, hh, -hd, 0, 0, -1)
    bz3 = v(-hw, hh, -hd, 0, 0, -1)
    geo.add_quad(bz0, bz1, bz2, bz3)
    # +X face (right)
    rx0 = v(hw, -hh, -hd, 1, 0, 0)
    rx1 = v(hw, -hh, hd, 1, 0, 0)
    rx2 = v(hw, hh, hd, 1, 0, 0)
    rx3 = v(hw, hh, -hd, 1, 0, 0)
    geo.add_quad(rx0, rx1, rx2, rx3)
    # -X face (left)
    lx0 = v(-hw, -hh, -hd, -1, 0, 0)
    lx1 = v(-hw, -hh, hd, -1, 0, 0)
    lx2 = v(-hw, hh, hd, -1, 0, 0)
    lx3 = v(-hw, hh, -hd, -1, 0, 0)
    geo.add_quad(lx0, lx1, lx2, lx3)
    # +Y face (top)
    ty0 = v(-hw, hh, -hd, 0, 1, 0)
    ty1 = v(hw, hh, -hd, 0, 1, 0)
    ty2 = v(hw, hh, hd, 0, 1, 0)
    ty3 = v(-hw, hh, hd, 0, 1, 0)
    geo.add_quad(ty0, ty1, ty2, ty3)
    # -Y face (bottom)
    by0 = v(-hw, -hh, -hd, 0, -1, 0)
    by1 = v(hw, -hh, -hd, 0, -1, 0)
    by2 = v(hw, -hh, hd, 0, -1, 0)
    by3 = v(-hw, -hh, hd, 0, -1, 0)
    geo.add_quad(by0, by1, by2, by3)

    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _build_capsule(radius, length, radial_segments=14, cap_segments=6):
    """Capsule (cylinder + hemisphere caps) along the Y axis, centered."""
    geo = _Geometry()
    half_total = length / 2.0
    half_cyl = max(half_total - radius, 0.0)

    n = radial_segments
    angles = [2.0 * math.pi * i / n for i in range(n)]

    # -- Cylinder side (bottom row y=-half_cyl, top row y=+half_cyl) --
    bottom_row = []
    top_row = []
    for i in range(n):
        a = angles[i]
        nx, nz = math.cos(a), math.sin(a)
        bottom_row.append(
            geo.add_vertex(radius * nx, -half_cyl, radius * nz, nx, 0.0, nz)
        )
    for i in range(n):
        a = angles[i]
        nx, nz = math.cos(a), math.sin(a)
        top_row.append(
            geo.add_vertex(radius * nx, half_cyl, radius * nz, nx, 0.0, nz)
        )

    if half_cyl > 0.0:
        for i in range(n):
            j = (i + 1) % n
            geo.add_quad(bottom_row[i], top_row[i], top_row[j], bottom_row[j])

    def add_half_lip(pole_y, sign, ring_normals_sign):
        """Build a hemisphere cap attached to a cylinder row.

        ``sign`` is +1 for the top cap (extends +Y) and -1 for the bottom
        cap (extends -Y). ``ring_normals_sign`` mirrors the outward normal
        y-component accordingly.
        Returns nothing; vertices and triangles are appended.
        """
        cap_center_y = sign * half_cyl
        # Pole vertex (single, no duplicate).
        pole = geo.add_vertex(
            0.0, cap_center_y + sign * radius, 0.0, 0.0, sign, 0.0
        )

        # Rings from the pole toward the cylinder edge (phi: 0 -> pi/2).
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

        # Pole fan: triangle (pole, ring[i], ring[i+1]), or pole to the
        # cylinder row when there are no rings.
        first_ring = (
            rings[0] if rings else (top_row if sign > 0 else bottom_row)
        )
        for i in range(n):
            j = (i + 1) % n
            geo.add_triangle(pole, first_ring[i], first_ring[j])

        # Ring-to-ring quads.
        for k in range(len(rings)):
            next_ring = (
                rings[k + 1]
                if k + 1 < len(rings)
                else (top_row if sign > 0 else bottom_row)
            )
            for i in range(n):
                j = (i + 1) % n
                geo.add_quad(
                    rings[k][i], next_ring[i], next_ring[j], rings[k][j]
                )

    add_half_lip(None, +1, +1)
    add_half_lip(None, -1, -1)

    geo.ensure_outward()
    return geo.positions, geo.normals, geo.indices


def _transform_vertices(
    positions, normals, translation=(0.0, 0.0, 0.0), rot_x=0.0
):
    """Rotate about X by rot_x (radians) and translate. Return (pos, nrm)."""
    cos_t, sin_t = math.cos(rot_x), math.sin(rot_x)
    out_pos = []
    out_nrm = []
    for (x, y, z), (nx, ny, nz) in zip(positions, normals):
        ry = y * cos_t - z * sin_t
        rz = y * sin_t + z * cos_t
        out_pos.append(
            (x + translation[0], ry + translation[1], rz + translation[2])
        )
        out_nrm.append((nx, ny * cos_t - nz * sin_t, ny * sin_t + nz * cos_t))
    return out_pos, out_nrm


def _normalize_position(pos):
    v = list(pos)
    v[0] = float(v[0])
    v[1] = float(v[1])
    v[2] = float(v[2])
    return v


# ---------------------------------------------------------------------------
# glTF packer
# ---------------------------------------------------------------------------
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
        self._accessors.append(
            {
                "bufferView": view_index,
                "componentType": _COMPONENT_TYPE_FLOAT32,
                "count": (
                    count_elements
                    if count_elements is not None
                    else len(flat) // 3
                ),
                "type": "VEC3",
                "min": [
                    min(flat[0::3]),
                    min(flat[1::3]),
                    min(flat[2::3]),
                ],
                "max": [
                    max(flat[0::3]),
                    max(flat[1::3]),
                    max(flat[2::3]),
                ],
            }
        )
        return len(self._accessors) - 1

    def _add_normal_accessor(self, flat):
        raw = struct.pack(f"<{len(flat)}f", *flat)
        view_index = self._add_buffer_view(raw, target=_TARGET_ARRAY_BUFFER)
        self._accessors.append(
            {
                "bufferView": view_index,
                "componentType": _COMPONENT_TYPE_FLOAT32,
                "count": len(flat) // 3,
                "type": "VEC3",
            }
        )
        return len(self._accessors) - 1

    def _add_index_accessor(self, indices):
        raw = struct.pack(f"<{len(indices)}H", *indices)
        view_index = self._add_buffer_view(
            raw, target=_TARGET_ELEMENT_ARRAY_BUFFER
        )
        self._accessors.append(
            {
                "bufferView": view_index,
                "componentType": _COMPONENT_TYPE_UINT16,
                "count": len(indices),
                "type": "SCALAR",
            }
        )
        return len(self._accessors) - 1

    def _material_for(self, base_color, metallic=0.0, roughness=0.75):
        key = (tuple(base_color), metallic, roughness)
        if key in self._material_cache:
            return self._material_cache[key]
        rar = (
            base_color
            if len(base_color) >= 4
            else (base_color[0], base_color[1], base_color[2], 1.0)
        )
        self._materials.append(
            {
                "name": f"material_{len(self._materials)}",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [rar[0], rar[1], rar[2], rar[3]],
                    "metallicFactor": metallic,
                    "roughnessFactor": roughness,
                },
            }
        )
        self._material_cache[key] = len(self._materials) - 1
        return self._material_cache[key]

    def add_geometry(
        self,
        name,
        positions,
        normals,
        indices,
        base_color,
        metallic=0.0,
        roughness=0.75,
    ):
        material = self._material_for(base_color, metallic, roughness)
        pos_flat = [c for v in positions for c in v]
        nrm_flat = [c for n in normals for c in n]
        pos_acc = self._add_float_accessor(pos_flat)
        nrm_acc = self._add_normal_accessor(nrm_flat)
        idx_acc = self._add_index_accessor(indices)
        self._meshes.append(
            {
                "name": name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_acc, "NORMAL": nrm_acc},
                        "indices": idx_acc,
                        "material": material,
                    }
                ],
            }
        )
        return len(self._meshes) - 1

    def add_node(
        self, name, mesh_index, translation, rotation=None, extras=None
    ):
        node = {
            "name": name,
            "mesh": mesh_index,
            "translation": [
                float(translation[0]),
                float(translation[1]),
                float(translation[2]),
            ],
        }
        if rotation is not None:
            node["rotation"] = [
                float(rotation[0]),
                float(rotation[1]),
                float(rotation[2]),
                float(rotation[3]),
            ]
        if extras:
            node["extras"] = extras
        self._nodes.append(node)
        return len(self._nodes) - 1

    def build(self):
        while len(self._buffer_data) % 4 != 0:
            self._buffer_data.append(0)
        json_dict = {
            "asset": {
                "version": "2.0",
                "generator": self._generator,
                "copyright": "AI Playground — procedural assets",
            },
            "scene": 0,
            "scenes": [
                {
                    "name": "scene",
                    "nodes": list(range(len(self._nodes))),
                }
            ],
            "nodes": self._nodes,
            "meshes": self._meshes,
            "materials": self._materials,
            "accessors": self._accessors,
            "bufferViews": self._buffer_views,
            "buffers": [{"byteLength": len(self._buffer_data)}],
        }
        json_bytes = json.dumps(json_dict, separators=(",", ":")).encode(
            "utf-8"
        )
        pad = (4 - len(json_bytes) % 4) % 4
        json_bytes += b" " * pad
        total_length = 12 + 8 + len(json_bytes) + 8 + len(self._buffer_data)
        header = struct.pack("<4sII", b"glTF", _GLB_VERSION, total_length)
        chunk0 = (
            struct.pack("<I", len(json_bytes))
            + struct.pack("<I", _JSON_CHUNK_TYPE)
            + json_bytes
        )
        bin_chunk = (
            struct.pack("<I", len(self._buffer_data))
            + struct.pack("<I", _BIN_CHUNK_TYPE)
            + bytes(self._buffer_data)
        )
        return header + chunk0 + bin_chunk


def _quaternion_from_axis_angle(axis, angle):
    norm = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2)
    if norm < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    half = angle / 2.0
    s = math.sin(half)
    n_x, n_y, n_z = axis[0] / norm, axis[1] / norm, axis[2] / norm
    return (n_x * s, n_y * s, n_z * s, math.cos(half))


# ---------------------------------------------------------------------------
# Asset generation
# ---------------------------------------------------------------------------
def build_arena_glb():
    """Return (glb_bytes, manifest_data) for the basic 3D arena."""
    builder = _GlbBuilder()

    # Ground plane: thin box, top face at y=0 (center y = -thickness/2).
    ground_positions, ground_normals, ground_indices = _build_box(
        GROUND_WIDTH, GROUND_THICKNESS, GROUND_LENGTH
    )
    ground_mesh = builder.add_geometry(
        "ground",
        _shift(
            ground_positions, 0.0, -GROUND_THICKNESS / 2.0, GROUND_CENTER_Z
        ),
        ground_normals,
        ground_indices,
        (0.220, 0.235, 0.275),
        roughness=0.92,
    )
    # NOTE: geometry positions are shifted for placement; the node translation
    # is kept (0,0,0) so the collider extraction can read the geometry.
    builder.add_node(
        "ground",
        ground_mesh,
        (0.0, 0.0, 0.0),
        extras={"collider": "box", "role": "ground"},
    )

    # Base launcher platform: box centered at z=0, top at LAUNCHER_TOP_Y.
    launcher_positions, launcher_normals, launcher_indices = _build_box(
        LAUNCHER_WIDTH, LAUNCHER_THICKNESS, LAUNCHER_DEPTH
    )
    launcher_mesh = builder.add_geometry(
        "launcher",
        _shift(launcher_positions, 0.0, LAUNCHER_CENTER_Y, LAUNCHER_POS_Z),
        launcher_normals,
        launcher_indices,
        (0.396, 0.302, 0.216),
        roughness=0.85,
    )
    builder.add_node(
        "launcher",
        launcher_mesh,
        (0.0, 0.0, 0.0),
        extras={"collider": "box", "role": "launcher"},
    )

    # Ramp: box tilted about X by RAMP_ANGLE_DEG, descending toward +Z.
    # Geometry stays centered at the origin; the node carries the rotation.
    ramp_positions, ramp_normals, ramp_indices = _build_box(
        RAMP_WIDTH, RAMP_THICKNESS, RAMP_LENGTH
    )
    ramp_mesh = builder.add_geometry(
        "ramp",
        ramp_positions,
        ramp_normals,
        ramp_indices,
        (0.455, 0.396, 0.329),
        roughness=0.82,
    )
    ramp_quat = _quaternion_from_axis_angle(
        (1.0, 0.0, 0.0), math.radians(RAMP_ANGLE_DEG)
    )
    builder.add_node(
        "ramp",
        ramp_mesh,
        (0.0, RAMP_CENTER_Y, RAMP_CENTER_Z),
        rotation=ramp_quat,
        extras={"collider": "box", "role": "ramp"},
    )

    # Distance markers: thin strips on the ground every MARKER_STEP meters.
    marker_count = int((GROUND_CENTER_Z + GROUND_LENGTH / 2.0) / MARKER_STEP)
    marker_color = (0.96, 0.78, 0.29)
    for i in range(marker_count + 1):
        z = i * MARKER_STEP
        marker_positions, marker_normals, marker_indices = _build_box(
            MARKER_WIDTH, MARKER_HEIGHT, MARKER_LENGTH
        )
        marker_positions, _ = _transform_vertices(
            marker_positions,
            marker_normals,
            (0.0, MARKER_HEIGHT / 2.0, 0.0),
            0.0,
        )
        marker_mesh = builder.add_geometry(
            f"marker_{i}",
            marker_positions,
            marker_normals,
            marker_indices,
            marker_color,
            roughness=0.6,
        )
        builder.add_node(
            f"marker_{i}",
            marker_mesh,
            (MARKER_LATERAL_X, 0.0, z),
            extras={"role": "marker"},
        )

    # Add the marker nodes as separate nodes (one mesh per marker).
    glb_bytes = builder.build()
    return glb_bytes


def build_ragdoll_glb():
    """Return (glb_bytes, per_limb_glbs, manifest) for the ragdoll."""
    builder = _GlbBuilder()
    per_limb_glbs = {}
    manifest_limbs = []
    for name in LIMB_ORDER:
        spec = LIMB_SPEC[name]
        positions, normals, indices = _build_capsule(
            spec["radius"], spec["length"]
        )
        color = spec["color"]
        # Ragdoll limb colors carry no alpha; keep opaque.
        mesh_index = builder.add_geometry(
            name, positions, normals, indices, color, roughness=0.7
        )
        mesh_name = name
        builder.add_node(
            mesh_name,
            mesh_index,
            (0.0, 0.0, 0.0),
            extras={"limb": name},
        )
        # Per-limb standalone .glb (one node/mesh, for TRELLIS plug-in).
        limb_builder = _GlbBuilder()
        limb_positions, limb_normals, limb_indices = _build_capsule(
            spec["radius"], spec["length"]
        )
        limb_mesh = limb_builder.add_geometry(
            name,
            limb_positions,
            limb_normals,
            limb_indices,
            color,
            roughness=0.7,
        )
        limb_builder.add_node(
            name,
            limb_mesh,
            (0.0, 0.0, 0.0),
            extras={"limb": name, "collider": "none"},
        )
        per_limb_glbs[name] = limb_builder.build()

        manifest_limbs.append(
            {
                "name": name,
                "kind": "capsule",
                "mesh": f"ragdoll_limbs/{name}.glb",
                "mesh_in_basic": mesh_name,
                "radius": spec["radius"],
                "length": spec["length"],
                "mass": spec["mass"],
                "parent": spec["parent"],
                "anchor": {
                    "joint": spec["parent"],
                    "axis": [0.0, 1.0, 0.0],
                    "offset": [0.0, round(spec["length"] / 2.0, 4), 0.0],
                },
                "color": [
                    round(color[0], 4),
                    round(color[1], 4),
                    round(color[2], 4),
                ],
            }
        )

    basic_glb = builder.build()

    manifest = {
        "version": "3.0.0",
        "coordinate_system": "right-handed Y-up, 1 unit = 1 meter",
        "source_assets": {
            "basic": "ragdoll_basic.glb",
            "per_limb_pattern": "ragdoll_limbs/<limb>.glb",
        },
        "joints": [
            {"name": name, "parent": LIMB_SPEC[name]["parent"]}
            for name in LIMB_ORDER
        ],
        "limbs": manifest_limbs,
    }
    return basic_glb, per_limb_glbs, manifest


def _shift(positions, dx, dy, dz):
    return [(x + dx, y + dy, z + dz) for (x, y, z) in positions]


def _generate_assets_dir(assets_dir=None):
    assets_dir = assets_dir or _ASSETS_DIR
    os.makedirs(assets_dir, exist_ok=True)
    limbs_dir = os.path.join(assets_dir, "ragdoll_limbs")
    os.makedirs(limbs_dir, exist_ok=True)

    # Arena
    arena_glb = build_arena_glb()
    arena_path = os.path.join(assets_dir, "arena_basic.glb")
    with open(arena_path, "wb") as f:
        f.write(arena_glb)

    # Ragdoll
    ragdoll_glb, per_limb_glbs, manifest = build_ragdoll_glb()
    ragdoll_path = os.path.join(assets_dir, "ragdoll_basic.glb")
    with open(ragdoll_path, "wb") as f:
        f.write(ragdoll_glb)

    for name, glb in per_limb_glbs.items():
        with open(os.path.join(limbs_dir, f"{name}.glb"), "wb") as f:
            f.write(glb)

    manifest_path = os.path.join(assets_dir, "ragdoll_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return {
        "arena_glb": arena_path,
        "ragdoll_glb": ragdoll_path,
        "manifest_json": manifest_path,
        "limbs_dir": limbs_dir,
        "manifest": manifest,
    }


def ensure_assets(assets_dir=None):
    """Generate assets if any of the required files are missing."""
    assets_dir = assets_dir or _ASSETS_DIR
    required = [
        os.path.join(assets_dir, "arena_basic.glb"),
        os.path.join(assets_dir, "ragdoll_basic.glb"),
        os.path.join(assets_dir, "ragdoll_manifest.json"),
    ]
    if all(os.path.exists(p) for p in required):
        try:
            with open(required[2], encoding="utf-8") as f:
                manifest = json.load(f)
            if manifest.get("version") == "3.0.0" and len(
                manifest.get("limbs", [])
            ) == len(LIMB_ORDER):
                return {
                    "arena_glb": required[0],
                    "ragdoll_glb": required[1],
                    "manifest_json": required[2],
                    "limbs_dir": os.path.join(assets_dir, "ragdoll_limbs"),
                    "manifest": manifest,
                }
        except Exception:
            pass
    return _generate_assets_dir(assets_dir)


# ---------------------------------------------------------------------------
# WorldCollider extraction
# ---------------------------------------------------------------------------
def parse_glb_json(glb_bytes):
    """Return the parsed JSON chunk of a .glb file."""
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
        values = (
            list(struct.unpack(f"<{count * 3}f", raw))
            if accessor["type"] == "VEC3"
            else []
        )
        return values
    if component_type == _COMPONENT_TYPE_UINT16:
        raw = bin_bytes[byte_offset: byte_offset + 2 * count]
        return list(struct.unpack(f"<{count}H", raw))
    raise ValueError(f"Unsupported accessor componentType {component_type}")


def extract_colliders(glb_bytes=None, glb_path=None):
    """Extract world-space box colliders from the arena .glb.

    Returns a list of dicts:

      {'name': str, 'role': 'ground'|'ramp'|'launcher', 'center': [x, y, z],
       'size': [w, h, d], 'rotation_x': radians, 'mesh_name': str}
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
        verts = [
            (values[i * 3], values[i * 3 + 1], values[i * 3 + 2])
            for i in range(len(values) // 3)
        ]
        # Local vertex bounds (the box is centered at the build-time origin).
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        zs = [v[2] for v in verts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        min_z, max_z = min(zs), max(zs)
        size = (max_x - min_x, max_y - min_y, max_z - min_z)

        # Node transform: translation (+ rotation quaternion about X only).
        translation = node.get("translation", [0.0, 0.0, 0.0])
        rotation = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
        qx, qy, qz, qw = rotation
        local_center = [
            (min_x + max_x) / 2.0,
            (min_y + max_y) / 2.0,
            (min_z + max_z) / 2.0,
        ]
        # Rotation about X by theta; the ramp's translation applies to the
        # local center.
        if abs(qy) < 1e-10 and abs(qz) < 1e-10:
            theta = 2.0 * math.atan2(qx, qw)
        else:
            raise ValueError(
                f'Collider node {node.get("name")!r} uses a non-X rotation'
            )
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        # World center: rotate the local center about the node origin,
        # then translate.
        lc = local_center
        world_y = lc[1] * cos_t - lc[2] * sin_t
        world_z = lc[1] * sin_t + lc[2] * cos_t
        center = (
            translation[0] + lc[0],
            translation[1] + world_y,
            translation[2] + world_z,
        )

        colliders.append(
            {
                "name": node["name"],
                "role": extras.get("role", "box"),
                "center": [
                    float(center[0]),
                    float(center[1]),
                    float(center[2]),
                ],
                "size": [float(size[0]), float(size[1]), float(size[2])],
                "rotation_x": float(theta),
                "mesh_name": mesh["name"],
            }
        )
    return colliders


def load_colliders(assets_dir=None):
    """Parse the arena .glb and return the extracted colliders."""
    assets_dir = assets_dir or _ASSETS_DIR
    ensure_assets(assets_dir)
    glb_path = os.path.join(assets_dir, "arena_basic.glb")
    with open(glb_path, "rb") as f:
        glb_bytes = f.read()
    colliders = extract_colliders(glb_bytes)
    # Assign stable roles and sort so ground is first.
    order = {"ground": 0, "launcher": 1, "ramp": 2}
    colliders.sort(key=lambda c: order.get(c["role"], 3))
    return colliders


def load_manifest(assets_dir=None):
    assets_dir = assets_dir or _ASSETS_DIR
    ensure_assets(assets_dir)
    manifest_path = os.path.join(assets_dir, "ragdoll_manifest.json")
    with open(manifest_path, encoding="utf-8") as f:
        return json.load(f)
