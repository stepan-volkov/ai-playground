"""Synthetic .glb builders for offline ingestion tests (stdlib only).

Builders construct small, valid glTF 2.0 files that model the TRELLIS
output contract: raw, unnormalized geometry with arbitrary scale and offset.
All fixtures are local and offline — no network or create_3d_model calls.
"""

import json
import math
import struct


def _pad4(b):
    return (4 - (len(b) % 4)) % 4

def _png_1x1_data_uri():
    """A minimal valid 1x1 white PNG as an embedded data URI (stdlib only)."""
    import base64
    import zlib

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    idat = zlib.compress(b"\x00\xFF\xFF\xFF\xFF")
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", idat)
           + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")




_QUADS = [
    ([0.0, 1.0, 0.0], [(-1, 1, -1), (1, 1, -1), (1, 1, 1), (-1, 1, 1)]),
    ([0.0, -1.0, 0.0], [(-1, -1, -1), (-1, -1, 1), (1, -1, 1), (1, -1, -1)]),
    ([0.0, 0.0, 1.0], [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]),
    ([0.0, 0.0, -1.0], [(-1, -1, -1), (-1, 1, -1), (1, 1, -1), (1, -1, -1)]),
    ([-1.0, 0.0, 0.0], [(-1, -1, -1), (-1, 1, -1), (-1, 1, 1), (-1, -1, 1)]),
    ([1.0, 0.0, 0.0], [(1, -1, 1), (1, 1, 1), (1, 1, -1), (1, -1, -1)]),
]


def _pyramid_tris(cx, cz, half_w, half_d, base_y, apex_y, apex_down=False,
                  include_top=False, include_bottom=False):
    """Emit the 4 sloped side triangles of a pyramid.

    base_y/apex_y are raw world coordinates (before any fixture scaling).
    apex_down=True puts the apex below the base (feet); otherwise the apex
    is above the base (head). ``include_top``/``include_bottom`` add a
    2-triangle cap on the base for the feet/head. Returns list of
    (p1, p2, p3) 3D tuples.
    """
    base_corners = [
        (cx - half_w, base_y, cz - half_d),
        (cx + half_w, base_y, cz - half_d),
        (cx + half_w, base_y, cz + half_d),
        (cx - half_w, base_y, cz + half_d),
    ]
    apex = (cx, apex_y, cz)
    tris = []
    for i in range(4):
        a = base_corners[i]
        b = base_corners[(i + 1) % 4]
        # outward normal: cross(apex->b, apex->a); flip if it points inward
        ax, ay, az = apex[0] - a[0], apex[1] - a[1], apex[2] - a[2]
        bx, by, bz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        n = (ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx)
        out_dir = (a[0] - apex[0], a[1] - apex[1], a[2] - apex[2])
        if (n[0] * out_dir[0] + n[1] * out_dir[1] + n[2] * out_dir[2]) < 0:
            tris.append((b, a, apex))
        else:
            tris.append((a, b, apex))
    if include_top:
        # flat cap at the base of an apex-down pyramid (foot top ridge)
        for (i0, i1, i2) in ((0, 2, 1), (0, 3, 2)):
            tris.append((base_corners[i0], base_corners[i1], base_corners[i2]))
    if include_bottom:
        # flat cap at the base of an apex-up pyramid (head bottom, closed)
        for (i0, i1, i2) in ((0, 1, 2), (0, 2, 3)):
            tris.append((base_corners[i0], base_corners[i1], base_corners[i2]))
    return tris


def build_glb_for_boxes(boxes, generator="test-fixture", embed_pbr_texture=False):
    """Build a single-mesh .glb from boxes (each box = 6 quads = 12 tris).

    boxes: list of:
      (center=(cx, cy, cz), size=(sx, sy, sz))            -> box
      ("pyramid", (cx, cz), half_w, half_d, base_y, apex_y, apex_down, include_top)
        -> pyramid primitive (head, feet)
    """
    all_positions = []
    all_normals = []
    all_uvs = []
    all_indices = []

    # Simpler: keep the original box path unchanged, then add pyramids.
    for item in boxes:
        if isinstance(item, tuple) and item and item[0] == "pyramid":
            _, (cx, cz), half_w, half_d, base_y, apex_y, apex_down, include_top, include_bottom = item
            tris = _pyramid_tris(cx, cz, half_w, half_d, base_y, apex_y,
                                 apex_down, include_top, include_bottom)
            for (p1, p2, p3) in tris:
                ax, ay, az = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
                bx, by, bz = p3[0] - p2[0], p3[1] - p2[1], p3[2] - p2[2]
                n = (ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx)
                length = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
                if length < 1e-15:
                    n = (0.0, 1.0, 0.0)
                    length = 1.0
                n = (n[0] / length, n[1] / length, n[2] / length)
                # ensure outward (away from pyramid centre around the apex)
                centre = ((p1[0] + p2[0] + p3[0]) / 3.0, (p1[1] + p2[1] + p3[1]) / 3.0, (p1[2] + p2[2] + p3[2]) / 3.0)
                out_dir = (centre[0] - cx, centre[1] - apex_y, centre[2] - cz)
                if (n[0] * out_dir[0] + n[1] * out_dir[1] + n[2] * out_dir[2]) < 0:
                    p1, p2 = p2, p1
                    n = (-n[0], -n[1], -n[2])
                base = len(all_positions) // 3
                for (p, uv) in ((p1, (0.0, 0.0)), (p2, (1.0, 0.0)), (p3, (0.5, 1.0))):
                    all_positions.extend(p)
                    all_normals.extend(n)
                    all_uvs.extend(uv)
                all_indices.extend([base, base + 1, base + 2])
        else:
            center, size = item
            cx, cy, cz = center
            hx, hy, hz = size[0] / 2, size[1] / 2, size[2] / 2
            for normal, corners in _QUADS:
                base = len(all_positions) // 3
                for (ox, oy, oz) in corners:
                    all_positions.extend([cx + ox * hx, cy + oy * hy, cz + oz * hz])
                    all_normals.extend(normal)
                    all_uvs.extend([(ox + 1.0) / 2.0, (oy + 1.0) / 2.0])
                all_indices.extend([base, base + 1, base + 2])
                all_indices.extend([base, base + 2, base + 3])

    idx_comp = 5123 if len(all_positions) // 3 < 65535 else 5125
    pos_bytes = struct.pack("<%sf" % len(all_positions), *all_positions)
    nrm_bytes = struct.pack("<%sf" % len(all_normals), *all_normals)
    uv_bytes = struct.pack("<%sf" % len(all_uvs), *all_uvs)
    idx_fmt = "H" if idx_comp == 5123 else "I"
    idx_bytes = struct.pack("<%d%s" % (len(all_indices), idx_fmt), *all_indices)

    bin_bytes = bytearray()
    views = []
    accessors = []

    def add_view(data, target, comp, count, type_):
        nonlocal bin_bytes
        pad = (4 - len(bin_bytes) % 4) % 4
        bin_bytes += b"\x00" * pad
        view_idx = len(views)
        views.append({"buffer": 0, "byteOffset": len(bin_bytes),
                      "byteLength": len(data), "target": target})
        bin_bytes += data
        accessors.append({"bufferView": view_idx, "componentType": comp,
                         "count": count, "type": type_})
        return len(accessors) - 1

    pos_acc = add_view(pos_bytes, 34963, 5126, len(all_positions) // 3, "VEC3")
    nrm_acc = add_view(nrm_bytes, 34963, 5126, len(all_normals) // 3, "VEC3")
    uv_acc = add_view(uv_bytes, 34963, 5126, len(all_uvs) // 2, "VEC2")
    idx_acc = add_view(idx_bytes, 34962, idx_comp, len(all_indices), "SCALAR")

    json_dict = {
        "asset": {"version": 2, "generator": generator},
        "scenes": [{"nodes": [0]}],
        "scene": 0,
        "nodes": [{"name": "fixture", "mesh": 0}],
        "meshes": [{"name": "fixture-mesh", "primitives": [{
            "attributes": {"POSITION": pos_acc, "NORMAL": nrm_acc, "TEXCOORD_0": uv_acc},
            "indices": idx_acc,
        }]}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(bin_bytes)}],
        "materials": [{"name": "fixture-mat",
                       "pbrMetallicRoughness": {"baseColorFactor": [0.6, 0.6, 0.6, 1.0],
                                                  "metallicFactor": 0.0,
                                                  "roughnessFactor": 0.9}}],
    }
    if embed_pbr_texture:
        json_dict["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0, "texCoord": 0}
        json_dict["images"] = [{"uri": _png_1x1_data_uri()}]
        json_dict["samplers"] = [{"magFilter": 9729, "minFilter": 9987}]
        json_dict["textures"] = [{"sampler": 0, "source": 0}]
    json_bytes = json.dumps(json_dict).encode()
    json_bytes += b"\x00" * _pad4(json_bytes)
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    glb = struct.pack("<4sII", b"glTF", 2, total)
    glb += struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    glb += struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
    return glb


def build_humanoid_boxes(scale=1.3, offset=(2.0, 1.5, -1.2)):
    """Build an upright simplified humanoid as box fixtures (unnormalized).

    Each box sits strictly inside its anatomical y-band (normalized 1.75 m
    frame, feet at 0) with a small margin, so the segmenter's clipping never
    has to cut a box across a band boundary (it still exercises the
    clipping path when boxes do straddle). The boxes are scaled and
    translated so the ingestor must normalize them back. Returns the
    [(center, size), ...] list ready for build_glb_for_boxes.
    """
    def t(cx, cy, cz, sx, sy, sz):
        return ((cx, cy, cz), (sx, sy, sz))

    boxes = [
        t(0.0, 1.648, 0.0, 0.20, 0.185, 0.24),      # head (band 1.544-1.750)
        t(0.0, 1.482, 0.0, 0.09, 0.105, 0.09),      # neck (band 1.420-1.544)
        t(0.0, 1.285, 0.0, 0.30, 0.250, 0.19),      # upper chest (1.150-1.420)
        t(0.0, 1.065, 0.0, 0.29, 0.150, 0.18),      # mid torso (0.980-1.150)
        t(0.0, 0.865, 0.0, 0.34, 0.210, 0.20),      # pelvis (0.750-0.980)
        t(-0.285, 1.600, 0.0, 0.12, 0.280, 0.14),   # shoulder L (1.449-1.750)
        t(0.285, 1.600, 0.0, 0.12, 0.280, 0.14),    # shoulder R
        t(-0.350, 1.300, 0.0, 0.09, 0.280, 0.10),   # upper arm L (1.150-1.449)
        t(0.350, 1.300, 0.0, 0.09, 0.280, 0.10),    # upper arm R
        t(-0.415, 1.000, 0.0, 0.09, 0.280, 0.09),   # forearm L (0.850-1.150)
        t(0.415, 1.000, 0.0, 0.09, 0.280, 0.09),    # forearm R
        t(-0.470, 0.770, 0.0, 0.08, 0.140, 0.09),   # hand L (band 0.000-0.850)
        t(0.470, 0.770, 0.0, 0.08, 0.140, 0.09),    # hand R
        t(-0.160, 0.575, 0.0, 0.16, 0.330, 0.16),   # thigh L (0.400-0.750)
        t(0.160, 0.575, 0.0, 0.16, 0.330, 0.16),    # thigh R
        t(-0.160, 0.265, 0.0, 0.11, 0.250, 0.11),   # shin L (0.130-0.400)
        t(0.160, 0.265, 0.0, 0.11, 0.250, 0.11),    # shin R
        t(-0.160, 0.065, 0.03, 0.10, 0.110, 0.24),  # foot L (0.000-0.130)
        t(0.160, 0.065, 0.03, 0.10, 0.110, 0.24),   # foot R
    ]
    out = []
    for (cx, cy, cz), (sx, sy, sz) in boxes:
        out.append((
            (cx * scale + offset[0], cy * scale + offset[1], cz * scale + offset[2]),
            (sx * scale, sy * scale, sz * scale),
        ))
    return out


def build_humanoid_fixture(output_path, scale=1.3, offset=(2.0, 1.5, -1.2),
                          generator="test-humanoid-fixture"):
    """Write a synthetic humanoid .glb to output_path. Returns the path."""
    glb_bytes = build_glb_for_boxes(build_humanoid_boxes(scale=scale, offset=offset),
                                   generator=generator)
    with open(output_path, "wb") as f:
        f.write(glb_bytes)
    return output_path


def build_tpose_boxes(scale=1.35, offset=(2.0, 1.5, -1.2)):
    """Build a synthetic T-pose humanoid as fixture shapes (unnormalized).

    Arms extend horizontally along +/-X at shoulder height (the real
    TRELLIS contract), torso/pelvis run along Y, legs drop from the pelvis.
    The head and feet are 4-facet pyramids (open bottom for the head,
    apex-down foot sole) so no flat face lands exactly on a clip plane —
    that keeps the normalized mesh free of the degenerate flat-on-plane
    shell triangles. Torso/legs are boxes that stay strictly inside their
    anatomical bands so every clip/cap exercise comes from the pyramids.
    """
    def t(cx, cy, cz, sx, sy, sz):
        return ((cx, cy, cz), (sx, sy, sz))

    # (shape, cx, cy, cz, half_w, half_d, base_y, apex_y) — pyramids appended raw
    boxes = [
        # neck band 1.420-1.544 (strictly inside)
        t(0.0, 1.483, 0.0, 0.09, 0.12, 0.09),
        # upper chest band 1.150-1.420 (strictly inside)
        t(0.0, 1.285, 0.0, 0.32, 0.24, 0.20),
        # mid torso band 0.980-1.150 (strictly inside)
        t(0.0, 1.065, 0.0, 0.30, 0.16, 0.19),
        # pelvis band 0.750-0.980 (strictly inside)
        t(0.0, 0.865, 0.0, 0.34, 0.22, 0.22),
        # arms — shoulder band X in [0.22, 0.36]
        t(0.29, 1.55, 0.0, 0.12, 0.13, 0.12),
        t(-0.29, 1.55, 0.0, 0.12, 0.13, 0.12),
        # upper arm band X in [0.36, 0.55]
        t(0.455, 1.55, 0.0, 0.18, 0.11, 0.11),
        t(-0.455, 1.55, 0.0, 0.18, 0.11, 0.11),
        # forearm band X in [0.55, 0.72]
        t(0.625, 1.55, 0.0, 0.13, 0.10, 0.10),
        t(-0.625, 1.55, 0.0, 0.13, 0.10, 0.10),
        # hand band X in [0.72, 1.00]
        t(0.79, 1.55, 0.0, 0.12, 0.11, 0.10),
        t(-0.79, 1.55, 0.0, 0.12, 0.11, 0.10),
        # legs — strictly inside y bands, X split at 0
        t(-0.16, 0.560, 0.0, 0.16, 0.31, 0.16),   # thigh L (0.405-0.715)
        t(0.16, 0.560, 0.0, 0.16, 0.31, 0.16),   # thigh R
        t(-0.16, 0.265, 0.0, 0.11, 0.26, 0.11),  # shin L (0.135-0.395)
        t(0.16, 0.265, 0.0, 0.11, 0.26, 0.11),   # shin R
    ]
    pyramids = [
        # head: apex up to the mesh top, closed base just inside the band
        (0.0, 0.0, 0.11, 0.11, 1.555, 1.758, False, False, True),
        # feet: apex down (sole), closed top at the foot top
        (0.16, 0.03, 0.07, 0.12, 0.115, 0.000, True, True, False),
        (-0.16, 0.03, 0.07, 0.12, 0.115, 0.000, True, True, False),
    ]
    out = []
    for (cx, cy, cz), (sx, sy, sz) in boxes:
        out.append(((cx * scale + offset[0], cy * scale + offset[1], cz * scale + offset[2]),
                    (sx * scale, sy * scale, sz * scale)))
    for (cx, cz, half_w, half_d, base_y, apex_y, apex_down, include_top, include_bottom) in pyramids:
        out.append(("pyramid", (cx * scale + offset[0], cz * scale + offset[2]),
                    half_w * scale, half_d * scale,
                    base_y * scale + offset[1], apex_y * scale + offset[1],
                    apex_down, include_top, include_bottom))
    return out


def build_tpose_fixture(output_path, scale=1.35, offset=(2.0, 1.5, -1.2),
                        generator="test-tpose-fixture"):
    """Write a synthetic T-pose humanoid .glb to output_path. Returns the path."""
    glb_bytes = build_glb_for_boxes(build_tpose_boxes(scale=scale, offset=offset),
                                   generator=generator, embed_pbr_texture=True)
    with open(output_path, "wb") as f:
        f.write(glb_bytes)
    return output_path
