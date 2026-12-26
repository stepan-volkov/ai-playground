#!/usr/bin/env python3
"""Optimize raw TRELLIS.2 .glb assets into lightweight GLB.

Usage:
    python scripts/optimize_glb.py <raw.glb> [--output <path>]
        [--target-faces N] [--max-tex-size N]

Defaults:
    --target-faces   12000   (override per asset via CLI)
    --max-tex-size   512

What it does:
    * Decimates the mesh to the requested face count using ``pyvista``'s
      vtkDecimatePro (preserves UV coordinates and vertex normals exactly;
      the vtkQuadricDecimation filter cannot be used on these assets because
      it is a no-op for these meshes).
    * Resizes every embedded PBR texture larger than --max-tex-size with
      high-quality Lanczos resampling (aspect-ratio preserving).
    * Preserves the original node name and PBR material.

Output is a single-node .glb. Raw 1024 assets stay out of the repo
(simulations/biodefense/frontend/assets/raw/ is git-ignored); the optimized
output replaces it in simulations/biodefense/frontend/assets/.
"""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

import numpy as np
import pyvista as pv
import trimesh
from PIL import Image

# PBR texture slots on a trimesh PBRMaterial. Raw TRELLIS.2 assets only ship
# baseColorTexture and metallicRoughnessTexture; iterate defensively over the
# full set so a future asset with normal/occlusion/emissive is handled too.
TEXTURE_SLOTS = (
    "baseColorTexture",
    "metallicRoughnessTexture",
    "normalTexture",
    "emissiveTexture",
    "occlusionTexture",
    "clearcoatTexture",
    "sheenTexture",
    "transmissionTexture",
    "specularTexture",
)


def glb_json_meta(path):
    """Minimal GLB header check + JSON chunk reader (for node naming)."""
    with open(path, "rb") as fh:
        magic, _version, _length = struct.unpack("<III", fh.read(12))
        if magic != 0x46546C67:
            raise ValueError(f"Not a GLB file: {path}")
        while True:
            hdr = fh.read(8)
            if len(hdr) < 8:
                break
            chunk_len, chunk_type = struct.unpack("<I4s", hdr)
            if chunk_type == b"JSON":
                return json.loads(fh.read(chunk_len))
            fh.seek(chunk_len, 1)
    return {}


def node_name_from_glb(path):
    """Return the single-node name declared in the GLB, or None."""
    try:
        meta = glb_json_meta(path)
        scene_idx = meta.get("scene", 0)
        scenes = meta.get("scenes", [])
        if not scenes:
            return None
        scene = scenes[scene_idx]
        nodes = scene.get("nodes", [])
        if len(nodes) != 1:
            return None
        return meta["nodes"][nodes[0]].get("name")
    except Exception:
        return None


def load_polydata(path):
    """Load the single polygon mesh out of a raw TRELLIS.2 GLB.

    pyvista's GLB reader wraps the scene in a MultiBlock (Node_0 -> Mesh_0 ->
    PolyData), so walk the nested structure down to the innermost PolyData.
    """
    mb = pv.read(path)
    node = mb
    while True:
        vals = list(dict(node._items()).values())
        if len(vals) == 1 and isinstance(vals[0], pv.PolyData):
            return vals[0]
        node = vals[0]


def decimate_with_pyvista(polydata, target_faces):
    raw_faces = polydata.n_cells
    if raw_faces <= target_faces:
        return polydata
    reduction = 1.0 - target_faces / raw_faces
    return polydata.decimate_pro(reduction)


def resize_texture(img, max_size):
    if img.size[0] <= max_size and img.size[1] <= max_size:
        return img
    scale = max_size / max(img.size)
    new_size = (
        max(1, int(round(img.size[0] * scale))),
        max(1, int(round(img.size[1] * scale))),
    )
    return img.resize(new_size, Image.Resampling.LANCZOS)


def optimize(raw_path, output_path, target_faces, max_tex_size):
    raw_path = Path(raw_path)
    output_path = Path(output_path)
    before_bytes = raw_path.stat().st_size

    # Load raw geometry via trimesh (for material + node identity)
    raw_scene = trimesh.load(str(raw_path))
    if isinstance(raw_scene, trimesh.Scene):
        if len(raw_scene.geometry) != 1:
            raise ValueError(
                "Expected a single-geometry scene, "
                f"got {len(raw_scene.geometry)}"
            )
        raw_geom = next(iter(raw_scene.geometry.values()))
        node_name = node_name_from_glb(raw_path) or "geometry_0"
    else:
        raw_geom = raw_scene
        node_name = node_name_from_glb(raw_path) or "geometry_0"

    # Load the real polydata for decimation
    polydata = load_polydata(raw_path)
    raw_faces = polydata.n_cells
    raw_bounds = np.array(
        [
            [
                polydata.bounds.x_min,
                polydata.bounds.y_min,
                polydata.bounds.z_min,
            ],
            [
                polydata.bounds.x_max,
                polydata.bounds.y_max,
                polydata.bounds.z_max,
            ],
        ]
    )

    out_poly = decimate_with_pyvista(polydata, target_faces)
    # sanity: all-faces-triangle mesh guaranteed by vtkDecimatePro
    new_points = out_poly.points
    # out_poly.faces is a flat legacy-format connectivity array
    # ([3,  i0,  i1,  i2] per triangle for an all-triangle mesh).
    faces_legacy = np.asarray(out_poly.faces).reshape(-1, 4)[:, 1:]
    new_faces = faces_legacy.astype(np.int64)
    new_texcoords = out_poly.point_data["TEXCOORD_0"]
    new_normals = out_poly.point_data["NORMAL"]

    # New geometry (process=False keeps trimesh from merging/re-normalizing)
    new_geom = trimesh.Trimesh(
        vertices=new_points,
        faces=new_faces,
        process=False,
        visual=None,
    )
    new_geom.visual = trimesh.visual.TextureVisuals(
        uv=np.asarray(new_texcoords, dtype=np.float64),
        material=raw_geom.visual.material.copy(),
    )

    # Resize PBR textures larger than --max-tex-size (Lanczos)
    mat = new_geom.visual.material
    for slot in TEXTURE_SLOTS:
        img = getattr(mat, slot, None)
        if isinstance(img, Image.Image):
            resized = resize_texture(img, max_tex_size)
            if resized is not img:
                setattr(mat, slot, resized)

    # Preserve the (decimation-consistent) vertex normals as-is.
    if new_normals is not None:
        new_geom.vertex_normals = np.asarray(new_normals, dtype=np.float64)

    scene = trimesh.Scene()
    scene.add_geometry(new_geom, node_name=node_name)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    scene.export(str(output_path))

    after_bytes = output_path.stat().st_size
    after_bounds = np.array(
        [
            [
                new_points[:, 0].min(),
                new_points[:, 1].min(),
                new_points[:, 2].min(),
            ],
            [
                new_points[:, 0].max(),
                new_points[:, 1].max(),
                new_points[:, 2].max(),
            ],
        ]
    )
    return {
        "raw_path": str(raw_path),
        "output_path": str(output_path),
        "node_name": node_name,
        "faces_before": raw_faces,
        "faces_after": len(new_faces),
        "bytes_before": before_bytes,
        "bytes_after": after_bytes,
        "bounds_before": raw_bounds,
        "bounds_after": after_bounds,
    }


def print_report(stats):
    print(f"Optimized: {stats['raw_path']}")
    print(f"  output:      {stats['output_path']}")
    print(f"  node name:   {stats['node_name']}")
    print(
        f"  faces:       {stats['faces_before']:>8} -> "
        f"{stats['faces_after']:>8}"
    )
    print(
        f"  file size:   {stats['bytes_before']:>12,} -> "
        f"{stats['bytes_after']:>12,} bytes"
    )
    bb, ba = stats["bounds_before"], stats["bounds_after"]
    print(
        f"  bounds min:  ({bb[0, 0]:.4f}, {bb[0, 1]:.4f}, {bb[0, 2]:.4f})"
        f" -> ({ba[0, 0]:.4f}, {ba[0, 1]:.4f}, {ba[0, 2]:.4f})"
    )
    print(
        f"  bounds max:  ({bb[1, 0]:.4f}, {bb[1, 1]:.4f}, {bb[1, 2]:.4f})"
        f" -> ({ba[1, 0]:.4f}, {ba[1, 1]:.4f}, {ba[1, 2]:.4f})"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Decimate a raw TRELLIS.2 .glb and resize PBR textures."
    )
    parser.add_argument("raw_path", help="Path to the raw .glb file")
    parser.add_argument(
        "--output",
        help="Output .glb path (default: optimized next to raw file)",
    )
    parser.add_argument(
        "--target-faces",
        type=int,
        default=12000,
        help="Target face count (default: 12000)",
    )
    parser.add_argument(
        "--max-tex-size",
        type=int,
        default=512,
        help="Max texture dimension (default: 512)",
    )
    args = parser.parse_args()

    raw_path = Path(args.raw_path)
    output_path = (
        Path(args.output)
        if args.output
        else raw_path.with_name("optimized_" + raw_path.name)
    )
    stats = optimize(
        raw_path, output_path, args.target_faces, args.max_tex_size
    )
    print_report(stats)

    # Sanity check — a bad step must fail loudly, not write a broken asset.
    if stats["faces_after"] > stats["faces_before"]:
        raise SystemExit(
            f"ERROR: face count grew unexpectedly: {stats['faces_before']} -> "
            f"{stats['faces_after']}"
        )


if __name__ == "__main__":
    main()
