"""Re-pack a 3D .glb with baked vertex transforms while preserving PBR assets.

The 3D Asset Contract requires that the normalized output mesh keep the
source's embedded PBR materials (baseColor / normal / roughness textures) —
not just a flat color. ``build_pbr_glb`` rewrites the binary payload (positions,
normals, UVs, indices) while copying the source materials, textures and images
verbatim (re-indexed into the new buffer), so Babylon.js renders the ingested
mesh with the original metallic/roughness/normal-map shading.
"""

import base64
import json
import struct

_JSON_CHUNK_TYPE = 0x4E4F534A  # "JSON"
_BIN_CHUNK_TYPE = 0x004E4942  # "BIN\0"
_COMPONENT_TYPE_FLOAT32 = 5126
_COMPONENT_TYPE_UINT16 = 5123
_COMPONENT_TYPE_UINT32 = 5125
_TARGET_ARRAY_BUFFER = 34963
_TARGET_ELEMENT_ARRAY_BUFFER = 34962


def _pack_indices(indices):
    indices = list(indices)
    if indices and max(indices) <= 65535:
        return struct.pack("<" + "H" * len(indices), *indices), _COMPONENT_TYPE_UINT16
    return struct.pack("<" + "I" * len(indices), *indices), _COMPONENT_TYPE_UINT32


def load_pbr_source(glb_bytes):
    """Copy PBR assets from a source .glb into a repackable structure.

    Returns (images, textures, materials, samplers) where images is a list of
    dicts with either ``uri`` (verbatim) or ``_payload_bytes`` (embedded image,
    copied into the new buffer).
    """
    from simulations.ragdoll.asset_contract import parse_glb_json

    json_dict, bin_bytes = parse_glb_json(glb_bytes)
    buffer_views = json_dict.get("bufferViews", [])
    images = []
    for img in json_dict.get("images", []):
        if "uri" in img:
            images.append({"mimeType": img.get("mimeType", "image/png"),
                           "uri": img["uri"]})
            continue
        view_idx = img.get("bufferView")
        if view_idx is None or view_idx >= len(buffer_views):
            raise ValueError("glTF image has no valid bufferView")
        view = buffer_views[view_idx]
        offset = view.get("byteOffset", 0)
        length = view.get("byteLength", 0)
        payload = bin_bytes[offset: offset + length]
        if not payload:
            raise ValueError("glTF image payload is empty")
        images.append({"mimeType": img.get("mimeType", "image/png"),
                       "_payload_bytes": payload})
    return images, list(json_dict.get("textures", [])), list(json_dict.get("materials", [])), list(json_dict.get("samplers", []))


def build_pbr_glb(meshes, nodes, images, textures, materials, samplers,
                 generator="ai-playground ragdoll assets"):
    """Build a glTF 2.0 .glb from per-mesh geometry.

    Args:
      meshes: list of dicts with keys:
        name (str), material_index (int|None),
        positions (flat [x,y,z,...]), normals (flat or None),
        uvs (flat or None), indices (flat or None), extras (dict, optional)
      nodes: list of dicts with keys:
        name (str), mesh_index (int), extras (dict, optional)
      images: list of image dicts from load_pbr_source
      textures: list of texture dicts from the source ({source, sampler, ...})
      materials: list of source material dicts (kept verbatim)
      samplers: list of source sampler dicts (kept verbatim)
      generator: string for the asset generator info

    Returns: glb_bytes
    """
    # ---- assemble the buffer -----------------------------------------------
    buffer_bytes = bytearray()
    buffer_views = []
    # Images are embedded as base64 data URIs (no bufferView), which Babylon.js
    # loads reliably and keeps the .glb self-contained.

    # Geometry: per mesh, one bufferView each for positions/normals/uvs/indices.
    for mesh in meshes:
        while len(buffer_bytes) % 4:
            buffer_bytes.append(0)
        mesh["_pos_view"] = len(buffer_views)
        pos_bytes = struct.pack("<" + "f" * len(mesh["positions"]), *mesh["positions"])
        buffer_views.append({"buffer": 0, "byteOffset": len(buffer_bytes),
                             "byteLength": len(pos_bytes),
                             "target": _TARGET_ARRAY_BUFFER})
        buffer_bytes.extend(pos_bytes)

        if mesh.get("normals"):
            while len(buffer_bytes) % 4:
                buffer_bytes.append(0)
            mesh["_nrm_view"] = len(buffer_views)
            nrm_bytes = struct.pack("<" + "f" * len(mesh["normals"]), *mesh["normals"])
            buffer_views.append({"buffer": 0, "byteOffset": len(buffer_bytes),
                                 "byteLength": len(nrm_bytes),
                                 "target": _TARGET_ARRAY_BUFFER})
            buffer_bytes.extend(nrm_bytes)

        if mesh.get("uvs"):
            while len(buffer_bytes) % 4:
                buffer_bytes.append(0)
            mesh["_uv_view"] = len(buffer_views)
            uv_bytes = struct.pack("<" + "f" * len(mesh["uvs"]), *mesh["uvs"])
            buffer_views.append({"buffer": 0, "byteOffset": len(buffer_bytes),
                                 "byteLength": len(uv_bytes),
                                 "target": _TARGET_ARRAY_BUFFER})
            buffer_bytes.extend(uv_bytes)

        if mesh.get("indices"):
            while len(buffer_bytes) % 4:
                buffer_bytes.append(0)
            mesh["_idx_view"] = len(buffer_views)
            idx_bytes, _idx_component = _pack_indices(mesh["indices"])
            buffer_views.append({"buffer": 0, "byteOffset": len(buffer_bytes),
                                 "byteLength": len(idx_bytes),
                                 "target": _TARGET_ELEMENT_ARRAY_BUFFER})
            buffer_bytes.extend(idx_bytes)

    # ---- build accessors (one per geometry part, referencing final views) ---
    accessors = []
    for mesh in meshes:
        n_pos = len(mesh["positions"]) // 3
        mesh["_pos_accessor"] = len(accessors)
        accessors.append({"bufferView": mesh["_pos_view"],
                          "componentType": _COMPONENT_TYPE_FLOAT32,
                          "count": n_pos, "type": "VEC3"})
        if mesh.get("normals"):
            mesh["_nrm_accessor"] = len(accessors)
            accessors.append({"bufferView": mesh["_nrm_view"],
                              "componentType": _COMPONENT_TYPE_FLOAT32,
                              "count": len(mesh["normals"]) // 3, "type": "VEC3"})
        if mesh.get("uvs"):
            mesh["_uv_accessor"] = len(accessors)
            accessors.append({"bufferView": mesh["_uv_view"],
                              "componentType": _COMPONENT_TYPE_FLOAT32,
                              "count": len(mesh["uvs"]) // 2, "type": "VEC2"})
        if mesh.get("indices"):
            idx = list(mesh["indices"])
            mesh["_idx_accessor"] = len(accessors)
            idx_component = _COMPONENT_TYPE_UINT16 if len(set(idx)) <= 65535 else _COMPONENT_TYPE_UINT32
            accessors.append({"bufferView": mesh["_idx_view"],
                              "componentType": idx_component,
                              "count": len(idx), "type": "SCALAR"})

    # ---- build primitives / meshes / nodes ----------------------------------
    new_meshes = []
    for mesh in meshes:
        prim = {"attributes": {"POSITION": mesh["_pos_accessor"]},
                "mode": 4}
        if mesh.get("normals"):
            prim["attributes"]["NORMAL"] = mesh["_nrm_accessor"]
        if mesh.get("uvs"):
            prim["attributes"]["TEXCOORD_0"] = mesh["_uv_accessor"]
        if mesh.get("indices"):
            prim["indices"] = mesh["_idx_accessor"]
        if mesh.get("material_index") is not None:
            prim["material"] = mesh["material_index"]
        new_meshes.append({"name": mesh.get("name", "mesh"), "primitives": [prim]})

    new_nodes = []
    for i, node in enumerate(nodes):
        entry = {"name": node.get("name", f"node_{i}"), "mesh": node["mesh_index"]}
        extras = node.get("extras")
        if extras:
            entry["extras"] = extras
        new_nodes.append(entry)

    # ---- images (re-encode embedded payloads as base64 data URIs) -----------
    new_images = []
    for img in images:
        if "uri" in img:
            new_images.append({"mimeType": img.get("mimeType", "image/png"),
                               "uri": img["uri"]})
            continue
        mime = img.get("mimeType", "image/png")
        b64 = base64.b64encode(img["_payload_bytes"]).decode("ascii")
        new_images.append({"mimeType": mime,
                           "uri": f"data:{mime};base64,{b64}"})

    # Textures: copy verbatim — source image indices are preserved because the
    # image array is in the same order with the same (re-indexed) bufferViews.
    new_textures = []
    for tex in textures:
        entry = dict(tex)
        if "source" in entry and entry["source"] < len(new_images):
            entry["source"] = entry["source"]
        new_textures.append(entry)

    new_json = {
        "asset": {"version": "2.0", "generator": generator},
        "scenes": [{"nodes": list(range(len(new_nodes)))}],
        "scene": 0,
        "nodes": new_nodes,
        "meshes": new_meshes,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(buffer_bytes)}],
        "images": new_images,
        "textures": new_textures,
        "materials": materials,
        "samplers": samplers,
    }

    json_bytes = json.dumps(new_json, separators=(",", ":")).encode("utf-8")
    pad = (4 - len(json_bytes) % 4) % 4
    json_bytes += b" " * pad

    total = 12 + 8 + len(json_bytes) + 8 + len(buffer_bytes)
    glb_header = struct.pack("<4sII", b"glTF", 2, total)
    json_chunk_header = struct.pack("<II", len(json_bytes), _JSON_CHUNK_TYPE)
    bin_chunk_header = struct.pack("<II", len(buffer_bytes), _BIN_CHUNK_TYPE)
    return glb_header + json_chunk_header + json_bytes + bin_chunk_header + buffer_bytes
