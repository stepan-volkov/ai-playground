#!/usr/bin/env python3
"""Split the optimized turret_laser.glb at its narrowest neck collar into a
multi-node GLB with a stationary "base" (tripod) and a rotating "head"
(weapon housing / barrels).

Usage:
    python scripts/split_turret_glb.py <asset_glb> [--out FILE]
    [--split-ratio R]

The split plane is horizontal (Y axis). ``split_y`` is auto-detected as the
height with the smallest mean radial distance of vertices near the middle of
the vertical bounding box (optional ``--split-ratio`` overrides this with
``ymin + ratio * height``). Both halves are capped so each is a closed,
manifold solid. UV coordinates are re-attached from an uncapped slice via
exact-position matching, and the PBR material is preserved.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import trimesh
import trimesh.intersections
import trimesh.transformations
import trimesh.visual


def _load_single_geometry(path: Path) -> trimesh.Trimesh:
    # Never process/fix the loaded mesh: keep vertex normals, UV seams,
    # and full-resolution PBR textures as shipped by the source asset.
    loaded = trimesh.load(str(path), process=False)
    if isinstance(loaded, trimesh.Scene):
        geoms = list(loaded.geometry.values())
    else:
        geoms = [loaded]
    if len(geoms) != 1:
        raise SystemExit(
            "expected a single-mesh model, "
            f"found {len(geoms)} geometry entries"
        )
    geom = geoms[0]
    if not isinstance(geom, trimesh.Trimesh):
        raise SystemExit(f"expected Trimesh, found {type(geom).__name__}")
    return geom


def _detect_split_y(mesh: trimesh.Trimesh, band: float = 0.015):
    """Return (split_y, mean_r, max_r, vertex_count) at the narrowest waist."""
    bounds = mesh.bounds
    ymin, ymax = bounds[0][1], bounds[1][1]
    height = ymax - ymin
    cx = (bounds[0][0] + bounds[1][0]) / 2.0
    cz = (bounds[0][2] + bounds[1][2]) / 2.0
    mid_y = (ymin + ymax) / 2.0
    vertices = mesh.vertices
    best = None
    for i in range(1200):
        frac = 0.2 + 0.6 * i / 1199.0
        y = ymin + frac * height
        band_mask = np.abs(vertices[:, 1] - y) < band * height
        n = int(band_mask.sum())
        if n < 12:
            continue
        r = np.sqrt(
            (vertices[band_mask, 0] - cx) ** 2
            + (vertices[band_mask, 2] - cz) ** 2
        )
        mean_r = float(r.mean())
        max_r = float(r.max())
        # narrowest first, then more vertices, then closer to middle height
        key = (mean_r, -n, abs(y - mid_y))
        if best is None or key < best[0]:
            best = (key, y, mean_r, max_r, n)
    if best is None:
        raise SystemExit(
            "could not detect a neck collar waist; no usable band found"
        )
    _, y, mean_r, max_r, n = best
    return y, mean_r, max_r, n


def _assign_uvs(
    capped: trimesh.Trimesh, uncapped: trimesh.Trimesh
) -> np.ndarray:
    """Assign each capped vertex the UV of the uncapped slice."""
    uncapped_uv = uncapped.visual.uv
    keyed = {}
    for verts, uv in zip(uncapped.vertices, uncapped_uv):
        key = (
            round(float(verts[0]), 7),
            round(float(verts[1]), 7),
            round(float(verts[2]), 7),
        )
        keyed[key] = uv
    out = np.zeros((len(capped.vertices), 2), dtype=np.float64)
    missing = 0
    for i, verts in enumerate(capped.vertices):
        key = (
            round(float(verts[0]), 7),
            round(float(verts[1]), 7),
            round(float(verts[2]), 7),
        )
        uv = keyed.get(key)
        if uv is None:
            missing += 1
            continue
        out[i] = uv
    if missing:
        print(
            f"  note: {missing} vertices had no matching UV (degenerate)",
            file=sys.stderr,
        )
    return out


def _build_part(mesh: trimesh.Trimesh, plane_origin, plane_normal, name: str):
    uncapped = trimesh.intersections.slice_mesh_plane(
        mesh, plane_normal, plane_origin, cap=False
    )
    capped = trimesh.intersections.slice_mesh_plane(
        mesh, plane_normal, plane_origin, cap=True
    )
    if capped is None or len(capped.faces) == 0:
        raise SystemExit(f"slice for {name!r} produced no geometry")
    uv = _assign_uvs(capped, uncapped)
    material = mesh.visual.material.copy()
    capped.visual = trimesh.visual.TextureVisuals(uv=uv, material=material)
    normals = capped.vertex_normals  # auto-computed averaged face normals
    if normals is not None:
        capped.vertex_normals = normals
    return capped


def _world_bounds(scene: trimesh.Scene):
    """Bounds of the scene after applying each node's transform."""
    flat = scene.to_mesh()
    return flat.bounds[0], flat.bounds[1]


def _verify_split_scene(out_path, cx, split_y, cz) -> None:
    """Re-load the exported GLB and print the scene graph node names.

    Verifies that the exported file explicitly contains two distinct named
    child nodes, "base" (lower tripod) and "head" (upper weapon housing),
    with "head" positioned at the neck-joint pivot (cx, split_y, cz) and its
    vertices in that local frame.
    """
    exported = trimesh.load(str(out_path), process=False)
    if not isinstance(exported, trimesh.Scene):
        raise SystemExit("exported turret GLB is not a Scene")

    node_names = set(exported.graph.nodes)
    if "base" not in node_names:
        raise SystemExit("exported scene is missing the 'base' node")
    if "head" not in node_names:
        raise SystemExit("exported scene is missing the 'head' node")
    geometry_nodes = set(exported.graph.nodes_geometry)
    if "base" not in geometry_nodes or "head" not in geometry_nodes:
        raise SystemExit("'base' and 'head' must carry geometry")

    print()
    print("=== Exported scene graph ===")
    for name in sorted(geometry_nodes):
        tf, geom_name = exported.graph.get(name)
        geom = exported.geometry[geom_name]
        print(
            f"  node {name!r}: {len(geom.faces)} faces, "
            f"{len(geom.vertices)} verts, translation "
            f"({tf[0, 3]:.4f}, {tf[1, 3]:.4f}, {tf[2, 3]:.4f})"
        )

    # The two nodes must be distinct nodes carrying distinct geometry.
    base_tf, base_geom_name = exported.graph.get("base")
    head_tf, head_geom_name = exported.graph.get("head")
    if base_geom_name == head_geom_name:
        raise SystemExit("'base' and 'head' must carry distinct geometry")

    if not np.allclose(
        [base_tf[0, 3], base_tf[1, 3], base_tf[2, 3]], [0.0, 0.0, 0.0],
        atol=1e-4,
    ):
        raise SystemExit(
            "base node must be stationary at the origin, got "
            f"({base_tf[0, 3]:.4f}, {base_tf[1, 3]:.4f}, {base_tf[2, 3]:.4f})"
        )

    # head node: translation == collar point
    if not np.allclose(
        [head_tf[0, 3], head_tf[1, 3], head_tf[2, 3]], [cx, split_y, cz],
        atol=1e-4,
    ):
        raise SystemExit(
            "head node translation must be the collar "
            f"({cx:.4f}, {split_y:.4f}, {cz:.4f}), got "
            f"({head_tf[0, 3]:.4f}, {head_tf[1, 3]:.4f}, {head_tf[2, 3]:.4f})"
        )

    base_faces = len(exported.geometry[base_geom_name].faces)
    head_geom = exported.geometry[head_geom_name]
    head_y = head_geom.vertices[:, 1]

    # head vertices must live in the collar-local frame: the cut plane maps
    # to local y == 0 and everything else is above it.
    if head_y.min() > 1e-5:
        raise SystemExit(
            f"head local frame is wrong: min y = {head_y.min():.6f} "
            "(expected ~0)"
        )
    if head_y.max() <= 0.0:
        raise SystemExit(
            "head local frame has no geometry above the cut plane")

    print(f"  base node: {base_faces} faces (stationary, world coords)")
    print(
        f"  head node: {len(head_geom.faces)} faces, local pivot "
        f"(0, 0, 0) at collar ({cx:.4f}, {split_y:.4f}, {cz:.4f})"
    )
    print(
        f"  head local frame: y [{head_y.min():.4f}, {head_y.max():.4f}]  "
        f"x [{head_geom.vertices[:, 0].min():.4f}, "
        f"{head_geom.vertices[:, 0].max():.4f}]  "
        f"z [{head_geom.vertices[:, 2].min():.4f}, "
        f"{head_geom.vertices[:, 2].max():.4f}]"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Split the turret model into base + head nodes"
    )
    parser.add_argument(
        "asset_glb",
        type=Path,
        help="optimized turret GLB to split",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output path (default: overwrite input)",
    )
    parser.add_argument(
        "--split-ratio",
        type=float,
        default=None,
        help=(
            "override neck collar detection with y = ymin + ratio * height"
            " (0 < ratio < 1)"
        ),
    )
    args = parser.parse_args()
    out_path = args.out if args.out is not None else args.asset_glb

    mesh = _load_single_geometry(args.asset_glb)
    bounds = mesh.bounds
    height = bounds[1][1] - bounds[0][1]
    mid_y = (bounds[1][1] + bounds[0][1]) / 2.0
    cx = (bounds[0][0] + bounds[1][0]) / 2.0
    cz = (bounds[0][2] + bounds[1][2]) / 2.0

    if args.split_ratio is not None:
        if not (0.0 < args.split_ratio < 1.0):
            raise SystemExit(
                "--split-ratio must be between 0 and 1 (exclusive)"
            )
        split_y = bounds[0][1] + args.split_ratio * height
        detection = f"explicit ratio {args.split_ratio:.3f}"
    else:
        split_y, mean_r, max_r, n = _detect_split_y(mesh)
        detection = f"auto (mean {mean_r:.4f}, max {max_r:.4f}, n={n})"
    print(f"split_y = {split_y:.4f} ({detection}; bbox mid {mid_y:.4f})")

    before_faces = len(mesh.faces)
    before_bytes = args.asset_glb.stat().st_size

    # Upper part ("head"): positive normal side of the plane.
    head_capped = _build_part(
        mesh, np.array([0.0, split_y, 0.0]), np.array([0.0, 1.0, 0.0]), "head"
    )
    # Lower part ("base"): negative normal side of the plane.
    base_capped = _build_part(
        mesh, np.array([0.0, split_y, 0.0]), np.array([0.0, -1.0, 0.0]), "base"
    )

    # Head local origin sits at the collar point; base keeps world coordinates.
    head_local = head_capped.vertices - np.array(
        [cx, split_y, cz], dtype=np.float64
    )
    head_geom = trimesh.Trimesh(
        vertices=head_local,
        faces=head_capped.faces.copy(),
        process=False,
        visual=trimesh.visual.TextureVisuals(
            uv=head_capped.visual.uv.copy(),
            material=head_capped.visual.material.copy(),
        ),
    )
    normals = head_geom.vertex_normals
    if normals is not None:
        head_geom.vertex_normals = normals

    scene = trimesh.Scene()
    scene.add_geometry(base_capped, node_name="base")
    transform = trimesh.transformations.translation_matrix([cx, split_y, cz])
    scene.add_geometry(head_geom, node_name="head", transform=transform)
    scene.export(str(out_path), file_type="glb")

    _verify_split_scene(out_path, cx, split_y, cz)

    after_bytes = out_path.stat().st_size
    after_faces = len(base_capped.faces) + len(head_capped.faces)

    print()
    print("=== Split result (turret_laser.glb) ===")
    print(f"  before: faces={before_faces}  bytes={before_bytes}")
    print(f"  after : faces={after_faces}  bytes={after_bytes}")
    print(
        f"  base  : faces={len(base_capped.faces)}"
        "  (stationary, world coords)"
    )
    print(
        f"  head  : faces={len(head_capped.faces)} "
        "(rotary, local origin at collar)"
    )
    print(
        f"  head node transform: translation "
        f"({cx:.4f}, {split_y:.4f}, {cz:.4f})"
    )
    print()

    # Before/after stats for all three final assets. The turret's output
    # is the --out file (the raw input is the "before"); core/zombie were
    # copied verbatim into the same directory as the turret output.
    print("=== Final assets (before / after) ===")
    out_dir = out_path.parent
    for asset, before, after_path in [
        ("core.glb", None, out_dir / "core.glb"),
        ("turret_laser.glb", (before_faces, before_bytes), out_path),
        ("zombie_shambler.glb", None, out_dir / "zombie_shambler.glb"),
    ]:
        path = after_path
        if not path.exists():
            continue
        after = trimesh.load(str(path))
        geoms = (
            list(after.geometry.values())
            if isinstance(after, trimesh.Scene)
            else [after]
        )
        total_faces = int(sum(len(g.faces) for g in geoms))
        total_bytes = path.stat().st_size
        min_v, max_v = _world_bounds(after)
        print(asset)
        if before is not None:
            print(f"  before: faces={before[0]}  bytes={before[1]}")
        print(f"  after : faces={total_faces}  bytes={total_bytes}")
        print(f"  bounds min=({min_v[0]:.4f}, {min_v[1]:.4f}, {min_v[2]:.4f})")
        print(f"         max=({max_v[0]:.4f}, {max_v[1]:.4f}, {max_v[2]:.4f})")
        if isinstance(after, trimesh.Scene):
            nodes = ", ".join(
                f"{k}({len(v.faces)}f)" for k, v in after.geometry.items()
            )
            print(f"  nodes: {nodes}")
        print()


if __name__ == "__main__":
    main()
