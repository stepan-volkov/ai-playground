"""Contract-enforcing ingestion pipeline for TRELLIS-generated ragdoll characters.

Every downloaded .glb is run through this module before being written to a
manifest and hot-loaded. The 3D Asset Contract (see asset_contract.py) is
enforced:

  * right-handed Y-up (+Y = vertical up, 1.0 unit = 1.0 m) and +Z forward
    (launch corridor runs along +Z, character faces +Z);
  * total character height (max_y - min_y) normalized to 1.75 m, centered at
    (X = 0.0, Z = 0.0) with feet resting at Y = 0.0 m;
  * every limb sub-mesh is transformed so its local origin (0, 0, 0) sits
    directly on its anatomical parent joint (shoulder socket for the upper
    arm, elbow hinge for the forearm, hip socket for the thigh, knee hinge
    for the shin, ...) — the local +Y axis always points from the parent
    joint toward the child joint;
  * watertight slice caps close the open cross-sections at every band
    boundary (triangulated fan caps with outward normals);
  * source PBR textures / materials / UVs are preserved verbatim;
  * validation (glTF 2.0 header, non-NaN vertices, finite bounding box)
    happens before anything is committed — corrupt files raise
    AssetContractError and leave the active V3 assets untouched.

The pipeline produces:

  * ragdoll_trellis.glb                  combined 19-physics-node character
  * ragdoll_segmented_trellis.glb        16 macro-limb segmented character
  * ragdoll_limbs_trellis/<name>.glb      per-physics-node standalone limbs
  * ragdoll_limbs_trellis/macro/<name>.glb  per-macro-limb standalone limbs
  * ragdoll_trellis_manifest.json        2-tier manifest (tier_1 macro + tier_2 skeleton)
"""

import json
import math
import os

from simulations.ragdoll.asset_contract import (
    AssetContractError,
    _quat_mul,
    _rotate_vec3,
    bake_world_transforms,
    bbox_of_flat,
    parse_glb_json,
    validate_glb_bytes,
    validate_positions_flat,
)
from simulations.ragdoll.backend.repack import build_pbr_glb, load_pbr_source

CHARACTER_HEIGHT_M = 1.75
MIN_HEIGHT_M = 0.5
MAX_HEIGHT_M = 3.0

# ---- Anatomical band boundaries (normalized mesh frame: feet at 0, 1.75 m tall) ----
# Central segments (spine + legs + feet) use y-band clipping with a lateral
# corridor so they never share a triangle with the arms; arm segments are
# sliced by x-band (the T-pose arms run along +/-X). The anatomical midpoints
# below come from the physics joint positions (see _physics_pose_in_mesh_frame())
# so the slices line up with the skeleton junctions.
CENTRAL_BANDS = {
    "head":        (1.544, 1.750),
    "neck":        (1.420, 1.544),
    "upper_chest": (1.150, 1.420),
    "mid_torso":   (0.980, 1.150),
    "pelvis":      (0.750, 0.980),
    "thigh":       (0.400, 0.750),
    "shin":        (0.130, 0.400),
    "foot":        (0.000, 0.130),
}

# Lateral corridor: torso/neck/head/pelvis stay inside |X| <= this width;
# everything beyond it belongs to the arms. The arm spans a wider corridor
# (0.22 m half-width) because the T-pose arms sit at |X| >= 0.22.
TORSO_HALF_WIDTH = 0.22

# Arm x-bands (right arm, positive X). Mirror for the left arm.
ARM_X_BANDS = {
    "shoulder":  (0.22, 0.36),
    "upper_arm": (0.36, 0.55),
    "forearm":   (0.55, 0.72),
    "hand":      (0.72, 1.00),
}


def _split_node_name(name):
    if name.endswith("_l"):
        return name[:-2], "l"
    if name.endswith("_r"):
        return name[:-2], "r"
    return name, None


def _region_planes(name, side=None):
    """Clipping-plane set for one physics node.

    Each plane is (axis, sign, bound); the kept region is
    { p : sign * p[axis] <= bound } (right-handed, Y-up, positions in the
    normalized mesh frame).

    - central nodes (head/neck/chest/torso/pelvis): y-band + corridor |X| <= 0.22
    - legs (thigh/shin/foot): y-band + side split at X = 0 (left X < 0, right X >= 0)
    - arms (shoulder/upper_arm/forearm/hand): x-band on the correct side
    """
    base, side = _split_node_name(name)
    if side is None:
        side = "r" if name.endswith("_r") else ("l" if name.endswith("_l") else None)
    if base in ARM_X_BANDS:
        lo, hi = ARM_X_BANDS[base]
        if side == "l":
            # X in [-hi, -lo]
            return [(0, 1, -lo), (0, -1, hi)]
        # Default (right, or central fallback): X in [lo, hi]
        return [(0, 1, hi), (0, -1, -lo)]
    lo, hi = CENTRAL_BANDS[base]
    planes = [(1, 1, hi), (1, -1, -lo)]
    if base in ("thigh", "shin", "foot"):
        if side == "r":
            planes.append((0, -1, 0.0))   # X >= 0
        elif side == "l":
            planes.append((0, 1, 0.0))    # X <= 0
    else:
        planes.append((0, 1, TORSO_HALF_WIDTH))
        planes.append((0, -1, TORSO_HALF_WIDTH))
    return planes


def _region_planes_for_node(node_name):
    return _region_planes(node_name)


def _region_planes_for_macro(macro_name, node_names):
    """Union region of all physics nodes covering a macro limb.

    Two-node macro limbs (e.g. upper_arm covers shoulder + upper_arm)
    produce a single box over the combined extents, matching the physics
    node union.
    """
    base_nodes = [_split_node_name(n) for n in node_names]
    sides = {s for _, s in base_nodes}
    if len(sides) == 1:
        side = next(iter(sides)) or None
    else:
        side = None
    bases = [b for b, _ in base_nodes]
    side = side if side is not None else ("r" if "_r" in node_names[0] else "l")
    if all(b in ARM_X_BANDS for b in bases):
        lo = min(ARM_X_BANDS[b][0] for b in bases)
        hi = max(ARM_X_BANDS[b][1] for b in bases)
        if side == "l":
            return [(0, 1, -lo), (0, -1, hi)]
        return [(0, 1, hi), (0, -1, -lo)]
    lo = min(CENTRAL_BANDS[b][0] for b in bases)
    hi = max(CENTRAL_BANDS[b][1] for b in bases)
    planes = [(1, 1, hi), (1, -1, -lo)]
    if all(b in ("thigh", "shin", "foot") for b in bases):
        if side == "r":
            planes.append((0, -1, 0.0))   # X >= 0
        elif side == "l":
            planes.append((0, 1, 0.0))    # X <= 0
    else:
        planes.append((0, 1, TORSO_HALF_WIDTH))
        planes.append((0, -1, TORSO_HALF_WIDTH))
    return planes


def _plane_outward_normal(plane):
    """Outward direction (unit) for a region half-space (axis, sign, bound)."""
    axis, sign, _ = plane
    n = [0.0, 0.0, 0.0]
    n[axis] = sign
    return tuple(n)


def _is_plane_const(plane):
    """True if this plane's axis is vertical (Y) like the legacy bands."""
    return plane[0] == 1


# Physics nodes (19) and their side (l = left at x < 0, r = right at x > 0;
# None = central).
PHYSICS_NODE_SIDES = {
    "head": None, "neck": None, "upper_chest": None, "mid_torso": None, "pelvis": None,
    "shoulder_l": "l", "shoulder_r": "r",
    "upper_arm_l": "l", "upper_arm_r": "r",
    "forearm_l": "l", "forearm_r": "r",
    "hand_l": "l", "hand_r": "r",
    "thigh_l": "l", "thigh_r": "r",
    "shin_l": "l", "shin_r": "r",
    "foot_l": "l", "foot_r": "r",
}

# Macro-limb -> physics nodes it covers (in 19-node order).
MACRO_NODES = {
    "head":        ["head"],
    "neck":        ["neck"],
    "upper_torso": ["upper_chest"],
    "lower_torso": ["mid_torso", "pelvis"],
    "upper_arm_l": ["shoulder_l", "upper_arm_l"],
    "upper_arm_r": ["shoulder_r", "upper_arm_r"],
    "forearm_l":   ["forearm_l"],
    "forearm_r":   ["forearm_r"],
    "hand_l":      ["hand_l"],
    "hand_r":      ["hand_r"],
    "thigh_l":     ["thigh_l"],
    "thigh_r":     ["thigh_r"],
    "shin_l":      ["shin_l"],
    "shin_r":      ["shin_r"],
    "foot_l":      ["foot_l"],
    "foot_r":      ["foot_r"],
}

# Anatomical parent joint anchor per mesh/node (the joint its local origin
# sits on). Values are physics node names.
ANCHOR_PARENT = {
    "head": "neck",
    "neck": "upper_chest",
    "upper_chest": "mid_torso",
    "mid_torso": "pelvis",
    "pelvis": "mid_torso",
    "shoulder_l": "upper_chest",
    "shoulder_r": "upper_chest",
    "upper_arm_l": "shoulder_l",
    "upper_arm_r": "shoulder_r",
    "forearm_l": "upper_arm_l",
    "forearm_r": "upper_arm_r",
    "hand_l": "forearm_l",
    "hand_r": "forearm_r",
    "thigh_l": "pelvis",
    "thigh_r": "pelvis",
    "shin_l": "thigh_l",
    "shin_r": "thigh_r",
    "foot_l": "shin_l",
    "foot_r": "shin_r",
    "upper_torso": "mid_torso",
    "lower_torso": "mid_torso",
    "upper_arm_l": "shoulder_l",
    "upper_arm_r": "shoulder_r",
    "forearm_l": "upper_arm_l",
    "forearm_r": "upper_arm_r",
    "hand_l": "forearm_l",
    "hand_r": "forearm_r",
    "thigh_l": "pelvis",
    "thigh_r": "pelvis",
    "shin_l": "thigh_l",
    "shin_r": "thigh_r",
    "foot_l": "shin_l",
    "foot_r": "shin_r",
}

def _axis_mapping(spans, vertical_axis=None, forward_axis=None):
    """Map a raw character mesh to right-handed Y-up / +Z forward.

    The default rule keeps the tallest span up and the smallest span as
    the forward direction, leaving the remaining axis lateral.  Callers
    for A-posed / unusual meshes may pass explicit ``vertical_axis`` and
    ``forward_axis``; the remaining axis becomes lateral.  Returns a
    {old_axis: new_axis} dict, where 0 = X (lateral), 1 = Y (vertical),
    2 = Z (forward).
    """
    spans = (float(spans[0]), float(spans[1]), float(spans[2]))
    if vertical_axis is not None:
        if not (0 <= vertical_axis <= 2):
            raise AssetContractError(f"Invalid vertical_axis {vertical_axis}")
        vertical_old = int(vertical_axis)
    else:
        vertical_old = max(range(3), key=lambda i: spans[i])

    if forward_axis is not None:
        if not (0 <= forward_axis <= 2):
            raise AssetContractError(f"Invalid forward_axis {forward_axis}")
        forward_old = int(forward_axis)
        if forward_old == vertical_old:
            raise AssetContractError(f"Vertical and forward axes cannot be the same ({vertical_old})")
        lateral_old = next(i for i in range(3) if i not in (vertical_old, forward_old))
    else:
        remaining = [i for i in range(3) if i != vertical_old]
        # Default: the smaller non-vertical span is the forward axis
        # (front-to-back thickness); the other is lateral.
        forward_old = min(remaining, key=lambda i: spans[i])
        lateral_old = next(i for i in remaining if i != forward_old)

    if spans[vertical_old] < 1e-6:
        raise AssetContractError("Character has no vertical span (degenerate mesh)")
    return {
        vertical_old: 1,
        lateral_old: 0,
        forward_old: 2,
    }


def _remap_positions(positions, mapping):
    out = []
    for i in range(0, len(positions), 3):
        old = (positions[i], positions[i + 1], positions[i + 2])
        new = [0.0, 0.0, 0.0]
        for old_ax, new_ax in mapping.items():
            new[new_ax] = old[old_ax]
        out.extend(new)
    return out


def _remap_normals(normals, mapping):
    return _remap_positions(normals, mapping)


def _lerp3(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _lerp_uv(a, b, t):
    if a is None or b is None:
        return None
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _clip_poly_to_half_space(verts, axis, sign, bound):
    """Sutherland-Hodgman clip of a polygon against a single half-space.

    kept region: {  p : sign * p[axis] <= bound }. Vertices are dicts with
    "p" (3D) and optional "n"/"uv". Returns the ordered list of points.
    """
    if not verts:
        return []
    new = []
    n = len(verts)
    for i in range(n):
        cur = verts[i]
        prev = verts[(i - 1) % n]
        cur_key = sign * cur["p"][axis]
        prev_key = sign * prev["p"][axis]
        if (abs(cur["p"][0] - prev["p"][0]) < 1e-15
            and abs(cur["p"][1] - prev["p"][1]) < 1e-15
            and abs(cur["p"][2] - prev["p"][2]) < 1e-15):
            continue
        cur_ok = cur_key <= bound
        prev_ok = prev_key <= bound
        if cur_ok:
            if not prev_ok:
                t = (bound - prev_key) / (cur_key - prev_key)
                new.append({
                    "p": _lerp3(prev["p"], cur["p"], t),
                    "n": _lerp3(prev.get("n") or (0.0, 1.0, 0.0), cur.get("n") or (0.0, 1.0, 0.0), t),
                    "uv": _lerp_uv(prev.get("uv"), cur.get("uv"), t),
                })
            new.append(dict(cur))
        else:
            if prev_ok:
                t = (bound - prev_key) / (cur_key - prev_key)
                new.append({
                    "p": _lerp3(prev["p"], cur["p"], t),
                    "n": _lerp3(prev.get("n") or (0.0, 1.0, 0.0), cur.get("n") or (0.0, 1.0, 0.0), t),
                    "uv": _lerp_uv(prev.get("uv"), cur.get("uv"), t),
                })
    return new


# --------------------------------------------------------------------------
# Physics pose in the normalized (1.75 m) mesh frame
# --------------------------------------------------------------------------

_PHYSICS_TOWER_M = 1.570  # physics pose: feet to head (see _compute_bounds())


def _physics_tower_height():
    """Total physics pose height (feet -> head node) in meters."""
    from simulations.ragdoll.backend.models import spawn_positions, FOOT_Y
    raw = spawn_positions()
    foot = min(raw[n][1] for n in raw)
    head = max(raw[n][1] for n in raw)
    return head - foot


def _physics_pose_in_mesh_frame():
    """Physics spawn pose expressed in the normalized mesh frame.

    The mesh frame has feet at Y=0, head top at 1.75 m, X/Z centered.
    The physics pose spans the same X/Z (feet centered at X=0, Z=0) with
    a 1.570 m tower; we scale it by 1.75 / tower to express the physics
    joint positions in the mesh frame (uniform scaling keeps aspect).
    """
    from simulations.ragdoll.backend.models import spawn_positions, FOOT_Y
    raw = spawn_positions()
    tower = _physics_tower_height()
    k = CHARACTER_HEIGHT_M / tower
    anchors = {}
    for name, (x, y, z) in raw.items():
        anchors[name] = (x * k, (y - FOOT_Y) * k, z * k)
    return anchors


# --------------------------------------------------------------------------
# Nearest-segment assignment + anatomical band clipping
# --------------------------------------------------------------------------

def _rotation_from_up_to_local(direction):
    """Quaternion (x, y, z, w) rotating +Y to `direction`.

    Local copy of physics.py's helper (kept self-contained so the ingestor
    does not depend on the physics engine's internals).
    """
    import math as _math

    def _length(v):
        return _math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])

    def _normalize(v):
        length = _length(v)
        if length < 1e-12:
            return (0.0, 0.0, 0.0)
        return (v[0] / length, v[1] / length, v[2] / length)

    d = _normalize(direction)
    ay = d[1]
    if ay >= 1.0 - 1e-8:
        return (0.0, 0.0, 0.0, 1.0)
    if ay <= -1.0 + 1e-8:
        return (1.0, 0.0, 0.0, 0.0)
    axis_len_sq = d[2] * d[2] + d[0] * d[0]
    if axis_len_sq < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    axis_len = _math.sqrt(axis_len_sq)
    w = _math.sqrt((1.0 + ay) * 0.5)
    v = _math.sqrt(max(0.0, (1.0 - ay) * 0.5))
    return (d[2] / axis_len * v, 0.0, -d[0] / axis_len * v, w)


def _triangle_geometric_normal(p0, p1, p2):
    """Face normal of the triangle (p0, p1, p2)."""
    import math as _math

    ax = p1[0] - p0[0]
    ay = p1[1] - p0[1]
    az = p1[2] - p0[2]
    bx = p2[0] - p1[0]
    by = p2[1] - p1[1]
    bz = p2[2] - p1[2]
    nx = ay * bz - az * by
    ny = az * bx - ax * bz
    nz = ax * by - ay * bx
    length = _math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-12:
        return (0.0, 1.0, 0.0)
    return (nx / length, ny / length, nz / length)


def _segment_of(node_name, pose):
    """Physics-chain segment for a node (mesh frame): (anchor, axis, L).

    anchor = parent joint (head -> neck), axis = normalize(child - anchor),
    L = |child - anchor|.
    """
    from simulations.ragdoll.backend.models import BONES

    parent = None
    for (a, b, _len) in BONES:
        if b == node_name:
            parent = a
            break
    if parent is None:
        parent = "neck" if node_name == "head" else None
    if parent is None:
        raise AssetContractError(f"No parent joint for node {node_name}")
    anchor = pose[parent]
    child = pose[node_name]
    direction = (child[0] - anchor[0], child[1] - anchor[1], child[2] - anchor[2])
    L = math.sqrt(direction[0] * direction[0] + direction[1] * direction[1] + direction[2] * direction[2])
    if L < 1e-6:
        raise AssetContractError(f"Degenerate segment for node {node_name}")
    axis = (direction[0] / L, direction[1] / L, direction[2] / L)
    return anchor, axis, L


def _clip_triangle_to_region(tri, planes):
    """Clip a triangle to the convex region defined by `planes`.

    `planes` is a list of (axis, sign, bound) half-spaces. Returns a
    (polygon_verts, clipped_any) tuple: polygon_verts is the ordered
    list of 3D vertex dicts (or None when the triangle is fully outside),
    clipped_any is True when any plane actually cut the triangle — the
    caller uses this to know whether caps along the plane are needed.
    """
    verts = []
    for i, v in enumerate(tri["positions"]):
        verts.append({
            "p": v,
            "n": tri["normals"][i] if tri["normals"] else None,
            "uv": tri["uvs"][i] if tri["uvs"] else None,
        })
    polygon = verts
    clipped_any = False
    for (axis, sign, bound) in planes:
        before = len(polygon)
        new_poly = _clip_poly_to_half_space(polygon, axis, sign, bound)
        if not new_poly:
            return None, True
        if len(new_poly) != before or any(
            abs(sign * new_poly[i]["p"][axis] - bound) < 1e-9
            for i in range(len(new_poly))
        ):
            clipped_any = True
        polygon = new_poly
    # Dedup consecutive identical vertices and strip degenerate slivers.
    deduped = []

    def _same(a, b):
        return (abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9 and abs(a[2] - b[2]) < 1e-9)

    for v in polygon:
        q = v["p"]
        if not deduped or not _same(deduped[-1]["p"], q):
            deduped.append(v)
    while len(deduped) > 2 and _same(deduped[0]["p"], deduped[-1]["p"]):
        deduped.pop()
    if len(deduped) < 3:
        return None, clipped_any
    return deduped, clipped_any


# Watertight cap building
# --------------------------------------------------------------------------

def _edge_key(a, b):
    """Undirected edge key."""
    a_key = (round(a[0], 6), round(a[1], 6), round(a[2], 6))
    b_key = (round(b[0], 6), round(b[1], 6), round(b[2], 6))
    return min(a_key, b_key), max(a_key, b_key)


def _poly_2d_frame(points):
    """Build a 2D basis (e1, e2, centroid) for a flat polygon (3D dicts).

    The frame is built in the plane of the polygon: e1 spans the longest
    horizontal direction, e2 = normal x e1. Falls back to a world axis when
    the polygon is degenerate.
    """
    raw = [v["p"] if isinstance(v, dict) else v for v in points]
    n = len(raw)
    cx = sum(p[0] for p in raw) / n
    cy = sum(p[1] for p in raw) / n
    cz = sum(p[2] for p in raw) / n
    centroid = (cx, cy, cz)
    # Longest-span edge among consecutive vertices.
    best = (-1.0, None, None)
    for i in range(n):
        a = raw[i]
        b = raw[(i + 1) % n]
        d2 = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2
        if d2 > best[0]:
            best = (d2, i, (a, b))
    i = best[1]
    a = raw[i]
    b = raw[(i + 1) % n]
    e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    len1 = math.sqrt(e1[0] ** 2 + e1[1] ** 2 + e1[2] ** 2)
    if len1 < 1e-15:
        e1 = (1.0, 0.0, 0.0)
        len1 = 1.0
    e1 = (e1[0] / len1, e1[1] / len1, e1[2] / len1)
    # Find a third non-collinear point to get the plane normal.
    normal = None
    for p in raw:
        v = (p[0] - centroid[0], p[1] - centroid[1], p[2] - centroid[2])
        cross = (
            e1[1] * v[2] - e1[2] * v[1],
            e1[2] * v[0] - e1[0] * v[2],
            e1[0] * v[1] - e1[1] * v[0],
        )
        if abs(cross[0]) + abs(cross[1]) + abs(cross[2]) > 1e-15:
            normal = cross
            break
    if normal is None:
        normal = (0.0, 0.0, 1.0)
    n_len = math.sqrt(normal[0] ** 2 + normal[1] ** 2 + normal[2] ** 2)
    normal = (normal[0] / n_len, normal[1] / n_len, normal[2] / n_len)
    # e2 = normal x e1
    e2 = (
        normal[1] * e1[2] - normal[2] * e1[1],
        normal[2] * e1[0] - normal[0] * e1[2],
        normal[0] * e1[1] - normal[1] * e1[0],
    )
    e2_len = math.sqrt(e2[0] ** 2 + e2[1] ** 2 + e2[2] ** 2)
    if e2_len < 1e-15:
        e2 = (0.0, 1.0, 0.0)
    else:
        e2 = (e2[0] / e2_len, e2[1] / e2_len, e2[2] / e2_len)
    return e1, e2, centroid


def _poly2d_coords(points, e1, e2, centroid):
    raw = [v["p"] if isinstance(v, dict) else v for v in points]
    out = []
    for p in raw:
        vx = p[0] - centroid[0]
        vy = p[1] - centroid[1]
        vz = p[2] - centroid[2]
        out.append((vx * e1[0] + vy * e1[1] + vz * e1[2],
                    vx * e2[0] + vy * e2[1] + vz * e2[2]))
    return out


def _signed_area2d(coords):
    area2 = 0.0
    n = len(coords)
    for i in range(n):
        a = coords[i]
        b = coords[(i + 1) % n]
        area2 += a[0] * b[1] - b[0] * a[1]
    return area2


def _cross2d(p1, p2, p3):
    ax = p2[0] - p1[0]
    ay = p2[1] - p1[1]
    bx = p3[0] - p2[0]
    by = p3[1] - p2[1]
    return ax * by - ay * bx


def _contains2d(p, a, b, c):
    d1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    d2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
    d3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
    ref = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    sign = ref > 0
    return ((d1 > 0) if sign else (d1 < 0)) and ((d2 > 0) if sign else (d2 < 0)) and ((d3 > 0) if sign else (d3 < 0))


def _triangulate_polygon(points):
    """Ear-clipping triangulation of a simple polygon with 'p' vertices.

    Works in the polygon's own plane frame (arbitrary orientation). Falls
    back to a fan when no ear can be found. Returns a list of
    (v1, v2, v3) vertex dicts.
    """
    def _dup_key(p):
        return (round(p[0], 6), round(p[1], 6), round(p[2], 6))

    verts = []
    for v in points:
        key = _dup_key(v["p"] if isinstance(v, dict) else v)
        if not verts or _dup_key(verts[-1]["p"] if isinstance(verts[-1], dict) else verts[-1]) != key:
            verts.append(v)
    if len(verts) > 3 and _dup_key(verts[0]["p"] if isinstance(verts[0], dict) else verts[0]) == _dup_key(verts[-1]["p"] if isinstance(verts[-1], dict) else verts[-1]):
        verts.pop()
    if len(verts) < 3:
        return []

    e1, e2, centroid = _poly_2d_frame(verts)
    coords = _poly2d_coords(verts, e1, e2, centroid)
    area2 = _signed_area2d(coords)
    if abs(area2) < 1e-18:
        return []
    orientation = 1 if area2 > 0 else -1
    work = list(range(len(verts)))
    tris = []

    def _contains_point(k, idx):
        p = coords[k]
        a = coords[idx[0]]
        b = coords[idx[1]]
        c = coords[idx[2]]
        return _contains2d(p, a, b, c)

    def _ear_ok(i, work_list):
        n = len(work_list)
        i0 = work_list[(i - 1) % n]
        i1 = work_list[i]
        i2 = work_list[(i + 1) % n]
        cross = _cross2d(coords[i0], coords[i1], coords[i2])
        if cross * orientation <= 0:
            return False
        for k in work_list:
            if k == i0 or k == i1 or k == i2:
                continue
            if _contains_point(k, (i0, i1, i2)):
                return False
        return True

    safety = 0
    while len(work) >= 3 and safety < 1000:
        safety += 1
        n = len(work)
        ear = None
        for i in range(n):
            if _ear_ok(i, work):
                ear = i
                break
        if ear is None:
            # Fallback: fan from the first work vertex.
            for j in range(1, len(work) - 1):
                tris.append((verts[work[0]], verts[work[j]], verts[work[j + 1]]))
            break
        i0 = work[(ear - 1) % n]
        i1 = work[ear]
        i2 = work[(ear + 1) % n]
        tris.append((verts[i0], verts[i1], verts[i2]))
        work.pop(ear)

    return tris


def _fan_from_first_vertex(poly):
    """Backward-compatible convex fan (kept for tests)."""
    return _triangulate_polygon(poly)


def _key(p):
    return (round(p[0], 6), round(p[1], 6), round(p[2], 6))


def _connected_rim_loops(rim_edges):
    """Group rim edges into connected loops (edge-graph connected components)."""
    points = {}
    edges = []

    def _point_key(p):
        return _key(p)

    for a, b in rim_edges:
        ka, kb = _point_key(a), _point_key(b)
        if ka == kb:
            continue
        points[ka] = a
        points[kb] = b
        edges.append((ka, kb))

    adjacency = {}
    for ka, kb in edges:
        adjacency.setdefault(ka, []).append(kb)
        adjacency.setdefault(kb, []).append(ka)

    visited = set()
    loops = []

    for start_edge in edges:
        key = tuple(sorted(start_edge))
        if key in visited:
            continue
        start = start_edge[0]
        current = start_edge[1]
        prev = start_edge[0]
        loop = [start, current]
        visited.add(tuple(sorted((start, current))))
        steps = 0
        while steps < 20000:
            steps += 1
            if current == start:
                break
            candidates = [nxt for nxt in adjacency.get(current, []) if tuple(sorted((current, nxt))) not in visited]
            if not candidates:
                break
            next_ = candidates[0]
            visited.add(tuple(sorted((current, next_))))
            loop.append(next_)
            prev, current = current, next_
        if len(loop) >= 3 and loop[0] == loop[-1]:
            loops.append(loop[:-1])
    return loops


def _cap_loop_points(rim_edges):
    """Return list of ordered 3D point lists for each connected rim loop."""
    loops = _connected_rim_loops(rim_edges)
    out = []
    for loop in loops:
        pts = []
        for p in loop:
            if not pts or _key(p) != _key(pts[-1]):
                pts.append(p)
        if len(pts) >= 3 and _key(pts[0]) != _key(pts[-1]):
            out.append(pts)
    if out:
        return out
    # Fallback: centroid-sort all distinct points by angle. Point coords
    # may live on any axis plane, so sort with a plane-aware basis.
    distincts = []
    for a, b in rim_edges:
        for p in (a, b):
            if not any(_key(p) == _key(q) for q in distincts):
                distincts.append(p)
    if len(distincts) < 3:
        return []
    e1, e2, centroid = _poly_2d_frame([{"p": p} for p in distincts])
    coords = _poly2d_coords([{"p": p} for p in distincts], e1, e2, centroid)
    ordered = sorted(zip(distincts, coords), key=lambda pc: math.atan2(pc[1][1], pc[1][0]))
    return [list(p for p, _ in ordered)] if ordered else []


def _segment_geometry(triangles, planes, context=""):
    """Build the clipped geometry for one anatomical region.

    triangles: source-mesh triangles (positions/normals/uvs) in the
    normalized mesh frame. `planes` is the region definition: a list of
    (axis, sign, bound) half-spaces keeping { p : sign * p[axis] <= bound }.
    No centroid assignment is done — every triangle intersecting the
    region is clipped, so adjacent segments share exact boundary geometry.

    Returns {"positions","normals","uvs","triangles","triangle_count"} or
    None if no geometry remains. Raises AssetContractError if the resulting
    mesh is not watertight.
    """
    clipped = []
    for tri in triangles:
        result = _clip_triangle_to_region(tri, planes)
        if result:
            polygon, clipped_any = result
            if polygon and len(polygon) >= 3:
                clipped.append((polygon, clipped_any))

    # Drop degenerate shell polygons lying entirely in a kept plane. The
    # cap pass already triangulates those rim loops; emitting the flat
    # polygon as shell would double the rim-edge counts.
    def _flat_on_plane(poly):
        for (axis, sign, bound) in planes:
            if all(abs(sign * v["p"][axis] - bound) < 1e-9 for v in poly):
                return True
        return False

    clipped = [(poly, clipped_any) for poly, clipped_any in clipped
               if not _flat_on_plane(poly)]

    if not clipped:
        return None

    flat_positions = []
    flat_uvs = []
    flat_triangles = []
    vert_index = {}

    def _add_vertex(v):
        p = v["p"]
        key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
        idx = vert_index.get(key)
        if idx is not None:
            return idx
        idx = len(flat_positions) // 3
        vert_index[key] = idx
        flat_positions.extend((p[0], p[1], p[2]))
        uv = v.get("uv")
        if uv:
            flat_uvs.extend((uv[0], uv[1]))
        else:
            flat_uvs.extend((0.0, 0.0))
        return idx

    def _emit_tri(v1, v2, v3):
        i1 = _add_vertex(v1)
        i2 = _add_vertex(v2)
        i3 = _add_vertex(v3)
        flat_triangles.append((i1, i2, i3))

    # Interior shell: ear-clipping triangulation of each clipped polygon.
    for poly, _ in clipped:
        for (v1, v2, v3) in _triangulate_polygon(poly):
            _emit_tri(v1, v2, v3)

    # Caps: for each region plane, collect rim edges (both endpoints on
    # the plane) from the clipped shell, group into connected loops, and
    # triangulate each loop with the outward-facing winding.
    for plane_index, (axis, sign, bound) in enumerate(planes):
        rim_edges = set()
        for poly, _ in clipped:
            n = len(poly)
            for i in range(n):
                a = poly[i]["p"]
                b = poly[(i + 1) % n]["p"]
                if abs(sign * a[axis] - bound) < 1e-6 and abs(sign * b[axis] - bound) < 1e-6:
                    rim_edges.add(_edge_key(a, b))
        if not rim_edges:
            continue
        loops = _cap_loop_points(list(rim_edges))
        outward = _plane_outward_normal((axis, sign, bound))
        for loop_points in loops:
            vertices = [{"p": p, "n": None, "uv": None} for p in loop_points]
            for (v1, v2, v3) in _triangulate_polygon(vertices):
                n_geom = _triangle_geometric_normal(v1["p"], v2["p"], v3["p"])
                dot = (n_geom[0] * outward[0] + n_geom[1] * outward[1]
                       + n_geom[2] * outward[2])
                if dot < 0.0:
                    _emit_tri(v1, v3, v2)
                else:
                    _emit_tri(v1, v2, v3)

    # Per-vertex normals from incident face normals (smooth shading).
    flat_normals = [0.0] * (len(flat_positions) // 3 * 3)
    vert_count = len(flat_positions) // 3
    for (i1, i2, i3) in flat_triangles:
        tri_n = _triangle_geometric_normal(
            (flat_positions[i1 * 3], flat_positions[i1 * 3 + 1], flat_positions[i1 * 3 + 2]),
            (flat_positions[i2 * 3], flat_positions[i2 * 3 + 1], flat_positions[i2 * 3 + 2]),
            (flat_positions[i3 * 3], flat_positions[i3 * 3 + 1], flat_positions[i3 * 3 + 2]),
        )
        for idx in (i1, i2, i3):
            flat_normals[idx * 3] += tri_n[0]
            flat_normals[idx * 3 + 1] += tri_n[1]
            flat_normals[idx * 3 + 2] += tri_n[2]
    for idx in range(vert_count):
        nx = flat_normals[idx * 3]
        ny = flat_normals[idx * 3 + 1]
        nz = flat_normals[idx * 3 + 2]
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length < 1e-12:
            flat_normals[idx * 3] = 0.0
            flat_normals[idx * 3 + 1] = 1.0
            flat_normals[idx * 3 + 2] = 0.0
        else:
            flat_normals[idx * 3] = nx / length
            flat_normals[idx * 3 + 1] = ny / length
            flat_normals[idx * 3 + 2] = nz / length

    _assert_watertight(flat_positions, flat_triangles, context=context)

    return {
        "positions": flat_positions,
        "normals": flat_normals,
        "uvs": flat_uvs,
        "triangles": flat_triangles,
        "triangle_count": len(flat_triangles),
    }


def _assert_watertight(positions, triangles, context=""):
    """Every undirected edge must appear exactly twice.
    Edges are keyed on geometric position (rounded), not vertex index,
    since fan triangulation re-states vertices per triangle."""
    def pos(i):
        return (round(positions[i * 3], 6), round(positions[i * 3 + 1], 6), round(positions[i * 3 + 2], 6))

    edge_count = {}
    for (a, b, c) in triangles:
        for (x, y) in ((a, b), (b, c), (c, a)):
            key = tuple(sorted([pos(x), pos(y)]))
            edge_count[key] = edge_count.get(key, 0) + 1
    for (xa, xb), count in edge_count.items():
        if count != 2:
            raise AssetContractError(
                f"Slice not watertight{(' (' + context + ')') if context else ''}: "
                f"edge {xa}->{xb} appears {count} times "
                f"across {len(triangles)} triangles"
            )


# --------------------------------------------------------------------------
# Local-frame transforms
# --------------------------------------------------------------------------

def _local_frame_transform(geometry, anchor, spawn_quat, k_scale):
    """Express mesh-frame geometry in the physics frame relative to anchor.

    local_physics = k * R_spawn^T * (p_mesh - anchor)
      where p_mesh is the vertex position in the normalized mesh frame,
      anchor is the parent joint position in the normalized mesh frame,
      R_spawn rotates local +Y to the child-direction, and k is the
      mesh->physics scale factor (physics_tower / 1.75).

    Returns {"positions","normals","uvs","triangles"}.
    """
    from simulations.ragdoll.asset_contract import _rotate_vec3

    qx, qy, qz, qw = spawn_quat
    inv_quat = (-qx, -qy, -qz, qw)

    positions = []
    normals = []
    uvs = []
    for i in range(0, len(geometry["positions"]), 3):
        p = (geometry["positions"][i], geometry["positions"][i + 1], geometry["positions"][i + 2])
        rel = (p[0] - anchor[0], p[1] - anchor[1], p[2] - anchor[2])
        lv = _rotate_vec3(rel, inv_quat)
        lx = lv[0] * k_scale
        ly = lv[1] * k_scale
        lz = lv[2] * k_scale
        positions.append(lx)
        positions.append(ly)
        positions.append(lz)
    for i in range(0, len(geometry["normals"]), 3):
        n = (geometry["normals"][i], geometry["normals"][i + 1], geometry["normals"][i + 2])
        ln = _rotate_vec3(n, inv_quat)
        length = math.sqrt(ln[0] * ln[0] + ln[1] * ln[1] + ln[2] * ln[2])
        if length < 1e-12:
            normals.extend((0.0, 1.0, 0.0))
        else:
            normals.extend((ln[0] / length, ln[1] / length, ln[2] / length))
    uvs = list(geometry["uvs"])

    return {
        "positions": positions,
        "normals": normals,
        "uvs": uvs,
        "triangles": list(geometry["triangles"]),
        "triangle_count": len(geometry["triangles"]),
    }


def _anchor_for_node(node_name, pose):
    """Anchor position (mesh frame) for a physics node — its parent joint."""
    from simulations.ragdoll.backend.models import BONES
    parent_name = None
    for (a, b, _len) in BONES:
        if b == node_name:
            parent_name = a
            break
    if parent_name is None:
        # head has no physics parent; its anchor is the neck joint
        parent_name = "neck"
    return pose[parent_name]


def _spawn_quat_for_node(node_name, pose):
    """Spawn quaternion for a physics node (mesh frame)."""
    from simulations.ragdoll.backend.models import BONES
    parent_name = None
    for (a, b, _len) in BONES:
        if b == node_name:
            parent_name = a
            break
    if parent_name is None:
        parent_name = "neck"
    anchor = pose[parent_name]
    child = pose[node_name]
    direction = (child[0] - anchor[0], child[1] - anchor[1], child[2] - anchor[2])
    return _rotation_from_up_to_local(direction)


def _anchor_for_macro(macro_name, pose):
    """Anchor position (mesh frame) for a macro limb."""
    first_node = MACRO_NODES[macro_name][0]
    return _anchor_for_node(first_node, pose)


def _spawn_quat_for_macro(macro_name, pose):
    """Spawn quaternion for a macro limb — uses the primary physics node."""
    first_node = MACRO_NODES[macro_name][0]
    return _spawn_quat_for_node(first_node, pose)


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------

def _flat_of_records(records):
    """Flatten per-record positions/triangles into (positions, triangles)."""
    positions = []
    triangles = []
    base = 0
    for rec in records:
        positions.extend(rec["positions"])
        for (a, b, c) in rec["triangles"]:
            triangles.append((base + a, base + b, base + c))
        base += len(rec["positions"]) // 3
    return positions, triangles


class CharacterIngestor:
    """Contract-enforcing ingestion pipeline for one TRELLIS character .glb."""

    def __init__(self, source_path, assets_dir=None, character_id="trellis",
                 vertical_axis=None, forward_axis=None):
        self.source_path = source_path
        self.assets_dir = assets_dir or os.path.join(
            os.path.dirname(__file__), "assets")
        self.character_id = character_id
        self.vertical_axis = vertical_axis
        self.forward_axis = forward_axis

    def _load_source(self):
        if self.source_path is None:
            raise AssetContractError("CharacterIngestor.source_path is required")
        with open(self.source_path, "rb") as f:
            return f.read()

    def _normalize_mesh(self, records):
        """Remap axes, scale to 1.75 m, center X/Z, feet at Y=0.
        Returns (positions, triangles, records)."""
        positions_flat = []
        for rec in records:
            positions_flat.extend(rec["positions"])
        mn = bbox_of_flat(positions_flat)
        span_x = mn[1] - mn[0]
        span_y = mn[3] - mn[2]
        span_z = mn[5] - mn[4]
        if span_y < 1e-6:
            raise AssetContractError("Character mesh has near-zero vertical span")

        mapping = _axis_mapping((span_x, span_y, span_z),
                                vertical_axis=self.vertical_axis,
                                forward_axis=self.forward_axis)

        new_records = []
        for rec in records:
            new_records.append({
                **rec,
                "positions": _remap_positions(rec["positions"], mapping),
                "normals": _remap_normals(rec["normals"], mapping) if rec["normals"] else [],
            })

        positions, _ = _flat_of_records(new_records)
        mn = bbox_of_flat(positions)
        vertical_span = mn[3] - mn[2]
        if vertical_span < 1e-6:
            raise AssetContractError("Character has no vertical span after remap")
        scale = CHARACTER_HEIGHT_M / vertical_span
        for rec in new_records:
            rec["positions"] = [p * scale for p in rec["positions"]]
        positions, _ = _flat_of_records(new_records)

        # Feet at Y=0
        mn = bbox_of_flat(positions)
        y_min = mn[2]
        for rec in new_records:
            rec["positions"] = [
                (p - y_min if i % 3 == 1 else p)
                for i, p in enumerate(rec["positions"])
            ]
        positions, _ = _flat_of_records(new_records)

        # Center X and Z (bbox center -> 0)
        mn = bbox_of_flat(positions)
        x_center = (mn[0] + mn[1]) / 2.0
        z_center = (mn[4] + mn[5]) / 2.0
        for rec in new_records:
            rec["positions"] = [
                (p - x_center if i % 3 == 0 else (p - z_center if i % 3 == 2 else p))
                for i, p in enumerate(rec["positions"])
            ]
        positions, tris = _flat_of_records(new_records)

        # Validate geometry.
        validate_positions_flat(positions, label="normalized character positions")
        mn = bbox_of_flat(positions)
        height = mn[3] - mn[2]
        if abs(height - CHARACTER_HEIGHT_M) > 1e-3:
            raise AssetContractError(
                f"Normalized height {height:.4f} m does not match {CHARACTER_HEIGHT_M} m")
        if mn[2] < -1e-6:
            raise AssetContractError("Normalized mesh has vertices below Y=0")

        return positions, tris, new_records

    def build(self):
        """Full pipeline. Returns the manifest dict written to disk."""
        glb_bytes = self._load_source()
        validate_glb_bytes(glb_bytes, expect_meshes=1)

        json_dict, bin_bytes = parse_glb_json(glb_bytes)
        baked = bake_world_transforms(json_dict, bin_bytes, per_node=True)
        records = baked["per_node"]
        if not records:
            raise AssetContractError("Character .glb contains no geometry")

        # Keep source records raw for PBR preservation (materials/textures/images).
        images, textures, materials, samplers = load_pbr_source(glb_bytes)

        # Normalize.
        positions, tris, records_norm = self._normalize_mesh(records)
        positions, tris = _flat_of_records(records_norm)

        # Build per-triangle list with positions + normals + uvs (source-preserved).
        triangles = self._triangles_from_source(records_norm, tris)

        pose = _physics_pose_in_mesh_frame()
        tower = _physics_tower_height()
        if tower < 1.0 or tower > 2.2:
            raise AssetContractError(f"Physics tower height {tower:.3f} m out of bounds")
        k_scale = tower / CHARACTER_HEIGHT_M

        # Build each physics node + macro limb.
        from simulations.ragdoll.backend.assets import (
            MACRO_LIMB_DEFS, LIMB_ORDER, LIMB_SPEC,
        )

        # Build per-node geometry: clip ALL source triangles intersecting
        # the anatomical region (no centroid pre-assignment — shared edge
        # boundaries fall out of the clip itself), then cap every cut.
        node_geometry = {}
        for name in LIMB_ORDER:
            planes = _region_planes_for_node(name)
            if not planes:
                raise AssetContractError(f"Unknown physics node {name}")
            geometry = _segment_geometry(triangles, planes, context=f"node {name}")
            if geometry is None:
                raise AssetContractError(f"No geometry found for segment {name}")

            # Local frame anchored at the node's parent joint.
            anchor = _anchor_for_node(name, pose)
            quat = _spawn_quat_for_node(name, pose)
            local = _local_frame_transform(geometry, anchor, quat, k_scale)
            node_geometry[name] = {
                "geometry": geometry,
                "local": local,
                "anchor": anchor,
                "quat": quat,
            }

        # Build macro-limb geometry (union of constituent physics nodes).
        macro_geometry = {}
        for macro_name, _physics, _parent in MACRO_LIMB_DEFS:
            nodes = MACRO_NODES[macro_name]
            if not nodes:
                raise AssetContractError(f"No physics nodes for macro limb {macro_name}")
            planes = _region_planes_for_macro(macro_name, nodes)
            geometry = _segment_geometry(triangles, planes, context=f"macro {macro_name}")
            if geometry is None:
                raise AssetContractError(f"No geometry found for macro limb {macro_name}")

            anchor = _anchor_for_macro(macro_name, pose)
            quat = _spawn_quat_for_macro(macro_name, pose)
            local = _local_frame_transform(geometry, anchor, quat, k_scale)
            macro_geometry[macro_name] = {
                "geometry": geometry,
                "local": local,
                "anchor": anchor,
                "quat": quat,
            }

        # Write GLBs.
        wrote = self._write_glbs(record_positions=positions, json_dict=json_dict,
                                bin_bytes=bin_bytes, records=records_norm,
                                images=images, textures=textures,
                                materials=materials, samplers=samplers,
                                node_geometry=node_geometry,
                                macro_geometry=macro_geometry,
                                pose=pose, k_scale=k_scale)

        # Write manifest.
        manifest = self._build_manifest(node_geometry, macro_geometry,
                                        pose, k_scale, tower)
        manifest_path = os.path.join(self.assets_dir, "ragdoll_trellis_manifest.json")
        self._atomic_write_manifest(manifest_path, manifest)

        return manifest

    def _triangles_from_source(self, records_norm, tris):
        """Build per-triangle list with positions + normals + uvs from the
        normalized source records. Indices in tris refer to positions from
        the flat records."""
        # Flatten records into single positions/normals/uvs.
        flat_pos = []
        flat_nrm = []
        flat_uv = []
        flat_pos_base = 0
        for rec in records_norm:
            for i in range(0, len(rec["positions"]), 3):
                flat_pos.extend(rec["positions"][i:i + 3])
            for i in range(0, len(rec["normals"]), 3):
                flat_nrm.extend(rec["normals"][i:i + 3])
            for i in range(0, len(rec["uvs"]), 2):
                flat_uv.extend(rec["uvs"][i:i + 2])
        # Build flat tri list using base-relative indices from _flat_of_records.
        out = []
        for tri_idx, (a, b, c) in enumerate(tris):
            pos_a = flat_pos[a * 3:(a * 3) + 3]
            pos_b = flat_pos[b * 3:(b * 3) + 3]
            pos_c = flat_pos[c * 3:(c * 3) + 3]
            norm = None
            if flat_nrm:
                norm = [
                    flat_nrm[a * 3:(a * 3) + 3],
                    flat_nrm[b * 3:(b * 3) + 3],
                    flat_nrm[c * 3:(c * 3) + 3],
                ]
            else:
                face_n = _triangle_geometric_normal(pos_a, pos_b, pos_c)
                norm = [list(face_n), list(face_n), list(face_n)]
            uv = None
            if flat_uv:
                uv = [
                    flat_uv[a * 2:(a * 2) + 2],
                    flat_uv[b * 2:(b * 2) + 2],
                    flat_uv[c * 2:(c * 2) + 2],
                ]
            out.append({
                "positions": [list(pos_a), list(pos_b), list(pos_c)],
                "normals": norm,
                "uvs": uv,
            })
        return out

    def _write_glbs(self, record_positions, json_dict, bin_bytes, records,
                    images, textures, materials, samplers,
                    node_geometry, macro_geometry, pose, k_scale):
        """Build and write combined + per-node + per-macro .glb files."""
        os.makedirs(self.assets_dir, exist_ok=True)
        from simulations.ragdoll.backend.repack import build_pbr_glb
        from simulations.ragdoll.backend.assets import LIMB_ORDER, MACRO_LIMB_DEFS

        # Combine all per-node meshes into one .glb (physics-node meshes).
        from simulations.ragdoll.backend.assets import LIMB_SPEC
        nodes = []
        meshes = []
        for name in LIMB_ORDER:
            local = node_geometry[name]["local"]
            radius, length, mass, parent, color = LIMB_SPEC[name]
            flat_indices = []
            for (i0, i1, i2) in local["triangles"]:
                flat_indices.extend((i0, i1, i2))
            meshes.append({
                "name": name,
                "positions": local["positions"],
                "normals": local["normals"],
                "uvs": local["uvs"],
                "indices": flat_indices,
                "extras": {
                    "role": name,
                    "pivot": "parent",
                    "anchor": _anchor_name_for(name),
                    "radius": radius,
                    "length": length,
                    "mass": mass,
                    "parent": _anchor_name_for(name),
                },
                "material_index": 0,
                "has_uvs": bool(local["uvs"]),
                "has_normals": bool(local["normals"]),
            })
            nodes.append({
                "name": name,
                "mesh_index": len(meshes) - 1,
                "extras": {
                    "role": name,
                    "pivot": "parent",
                    "anchor": _anchor_name_for(name),
                    "radius": radius,
                    "length": length,
                    "mass": mass,
                    "parent": _anchor_name_for(name),
                },
            })

        combined_bytes = build_pbr_glb(
            meshes, nodes, images, textures, materials, samplers,
            generator="ai-playground ragdoll TRELLIS character (physics-node)",
        )
        combined_path = os.path.join(self.assets_dir, "ragdoll_trellis.glb")
        tmp_path = combined_path + ".tmp"
        with open(tmp_path, "wb") as f:
            f.write(combined_bytes)
        os.replace(tmp_path, combined_path)

        # Per-physics-node .glb files.
        per_node_paths = {}
        for name in LIMB_ORDER:
            local = node_geometry[name]["local"]
            local_indices = []
            for (i0, i1, i2) in local["triangles"]:
                local_indices.extend((i0, i1, i2))
            mesh_entry = {
                "name": name,
                "positions": local["positions"],
                "normals": local["normals"],
                "uvs": local["uvs"],
                "indices": local_indices,
                "extras": {"role": name, "pivot": "parent",
                           "anchor": _anchor_name_for(name)},
                "material_index": 0,
                "has_uvs": bool(local["uvs"]),
                "has_normals": bool(local["normals"]),
            }
            node_entry = {
                "name": name,
                "mesh_index": 0,
                "extras": {"role": name, "pivot": "parent",
                           "anchor": _anchor_name_for(name)},
            }
            path = os.path.join(self.assets_dir, "ragdoll_limbs_trellis", f"{name}.glb")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            bytes_ = build_pbr_glb([mesh_entry], [node_entry], images, textures,
                                  materials, samplers,
                                  generator=f"ai-playground ragdoll TRELLIS limb {name}")
            tmp_ = path + ".tmp"
            with open(tmp_, "wb") as f:
                f.write(bytes_)
            os.replace(tmp_, path)
            per_node_paths[name] = path

        # Per-macro .glb + combined segmented .glb (16 macro-limbs).
        per_macro_paths = {}
        macro_meshes = []
        macro_nodes = []
        for macro_name, _physics, _parent in MACRO_LIMB_DEFS:
            local = macro_geometry[macro_name]["local"]
            local_indices = []
            for (i0, i1, i2) in local["triangles"]:
                local_indices.extend((i0, i1, i2))
            mesh_entry = {
                "name": macro_name,
                "positions": local["positions"],
                "normals": local["normals"],
                "uvs": local["uvs"],
                "indices": local_indices,
                "extras": {"role": macro_name, "pivot": "parent",
                           "anchor": _anchor_name_for_macro(macro_name)},
                "material_index": 0,
                "has_uvs": bool(local["uvs"]),
                "has_normals": bool(local["normals"]),
            }
            macro_meshes.append(mesh_entry)
            macro_nodes.append({
                "name": macro_name,
                "mesh_index": len(macro_meshes) - 1,
                "extras": {"role": macro_name, "pivot": "parent",
                           "anchor": _anchor_name_for_macro(macro_name)},
            })
            path = os.path.join(self.assets_dir, "ragdoll_limbs_trellis", "macro", f"{macro_name}.glb")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            bytes_ = build_pbr_glb([mesh_entry], [macro_nodes[-1]], images, textures,
                                  materials, samplers,
                                  generator=f"ai-playground ragdoll TRELLIS macro {macro_name}")
            tmp_ = path + ".tmp"
            with open(tmp_, "wb") as f:
                f.write(bytes_)
            os.replace(tmp_, path)
            per_macro_paths[macro_name] = path

        segmented_bytes = build_pbr_glb(
            macro_meshes, macro_nodes, images, textures, materials, samplers,
            generator="ai-playground ragdoll TRELLIS character (macro-limb)",
        )
        segmented_path = os.path.join(self.assets_dir, "ragdoll_segmented_trellis.glb")
        tmp_s = segmented_path + ".tmp"
        with open(tmp_s, "wb") as f:
            f.write(segmented_bytes)
        os.replace(tmp_s, segmented_path)

        return {
            "combined": combined_path,
            "segmented": segmented_path,
            "per_node": per_node_paths,
            "per_macro": per_macro_paths,
        }

    def _build_manifest(self, node_geometry, macro_geometry, pose, k_scale, tower):
        """Build the 2-tier manifest dict."""
        from simulations.ragdoll.backend.assets import MACRO_LIMB_DEFS, LIMB_SPEC
        from simulations.ragdoll.backend.assets import macro_limb_for_node
        from simulations.ragdoll.backend.bones import ANATOMICAL_BONES, BONE_BY_NAME

        tier_1 = []
        for macro_name, _physics, macro_parent in MACRO_LIMB_DEFS:
            geom = macro_geometry[macro_name]["geometry"]
            positions = geom["positions"]
            mn = bbox_of_flat(positions)
            half_x = (mn[1] - mn[0]) / 2.0
            half_y = (mn[3] - mn[2]) / 2.0
            half_z = (mn[5] - mn[4]) / 2.0
            # Semantics: center & bbox_half_extents are in the mesh frame
            # (feet at Y=0); radius/length are capsule dimensions, matching
            # the V3 manifest contract. The pivot-anchored local frame is
            # carried in the .glb mesh data and exposed via anchor_* below.
            center = [round((mn[0] + mn[1]) / 2.0, 4), round((mn[2] + mn[3]) / 2.0, 4),
                      round((mn[4] + mn[5]) / 2.0, 4)]
            radius = max(half_x, half_z)
            length = mn[3] - mn[2]
            mass = 1.5 + (radius * length * 3.5)
            tier_1.append({
                "name": macro_name,
                "kind": "macro_limb",
                "mesh": f"ragdoll_limbs_trellis/macro/{macro_name}.glb",
                "radius": round(radius, 4),
                "length": round(length, 4),
                "mass": round(mass, 3),
                "parent": macro_parent,
                "parent_physics": _anchor_name_for_macro(macro_name),
                "center": [round(v, 4) for v in center],
                "pivot": "parent",
                "anchor": _anchor_name_for_macro(macro_name),
                "anchor_pos": list(macro_geometry[macro_name]["anchor"]),
                "anchor_quat": list(macro_geometry[macro_name]["quat"]),
                "triangle_count": geom["triangle_count"],
                "bbox_half_extents": [round(half_x, 4), round(half_y, 4), round(half_z, 4)],
            })

        physics_limbs = []
        for name, spec in LIMB_SPEC.items():
            radius, length, mass, parent, color = spec
            geom = node_geometry[name]["geometry"]  # mesh frame; dims come from LIMB_SPEC
            physics_limbs.append({
                "name": name,
                "radius": radius,
                "length": length,
                "mass": mass,
                "parent": parent,
                "parent_physics": parent,
                "color": list(color),
                "pivot": "parent",
                "anchor": _anchor_name_for(name),
                "anchor_pos": list(node_geometry[name]["anchor"]),
                "anchor_quat": list(node_geometry[name]["quat"]),
                "triangle_count": geom["triangle_count"],
            })

        tier_2 = []
        for bone in ANATOMICAL_BONES:
            tier_2.append({
                "name": bone["name"],
                "label": bone.get("label", bone["name"]),
                "group": bone.get("group", "other"),
                "parent_bone": bone.get("parent_bone"),
                "parent_segment": macro_limb_for_node(bone.get("macro_limb", "")),
                "macro_limb": bone.get("macro_limb"),
                "kind": bone.get("kind", "bone"),
                "lateral": bone.get("lateral", 0),
                "axial": bone.get("axial", 0.0),
                "radius": bone.get("radius", 0.0),
            })

        summary = {
            "physics_limb_count": len(physics_limbs),
            "macro_limb_count": len(tier_1),
            "skeleton_count": len(tier_2),
        }

        manifest = {
            "version": "4.0.0",
            "character_id": self.character_id,
            "world_id": None,
            "coordinate_system": "right-handed Y-up, 1 unit = 1 meter",
            "coordinate_scale_meters": 1.0,
            "height_normalized_m": CHARACTER_HEIGHT_M,
            "height_physics_m": tower,
            "physics_frame_scale": k_scale,
            "feet_at": [0.0, 0.0, 0.0],
            "source_assets": {
                "basic": "ragdoll_trellis.glb",
                "segmented": "ragdoll_segmented_trellis.glb",
                "limb_pattern": "ragdoll_limbs_trellis/<name>.glb",
                "macro_pattern": "ragdoll_limbs_trellis/macro/<name>.glb",
            },
            "tiers": {
                "tier_1_macro_limbs": tier_1,
                "tier_2_skeleton": tier_2,
            },
            "physics_limbs": physics_limbs,
            "summary": summary,
        }
        return manifest

    def _atomic_write_manifest(self, path, manifest):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(manifest, f, indent=2)
        os.replace(tmp, path)


def _anchor_name_for(name):
    """Anchor joint name for a physics node — its parent joint."""
    from simulations.ragdoll.backend.models import BONES
    for (a, b, _len) in BONES:
        if b == name:
            return a
    return "neck"


def _anchor_name_for_macro(macro_name):
    """Anchor physics joint name for a macro limb — its first node's parent."""
    return _anchor_name_for(MACRO_NODES[macro_name][0])


