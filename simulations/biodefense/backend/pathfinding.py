"""Grid pathfinding and crowd-separation steering for biodefense.

Thin wrapper around the ``pathfinding`` package: cached A* routes with an
automatic fallback that routes through player buildings (melee attack) when
all open routes to the Core are walled off. Also provides a numpy-vectorized
local crowd-separation steering helper.
"""

from __future__ import annotations

import numpy as np
from pathfinding.core.grid import Grid
from pathfinding.finder.a_star import AStarFinder

DEFAULT_GRID_SIZE = 64


class Pathfinder:
    """Re-usable A* pathfinder over the game grid.

    Instances cache path lookups keyed by ``(start, end, allow_buildings)``.
    Call :meth:`invalidate_cache` whenever the set of blocked tiles or
    buildings changes.
    """

    def __init__(self, grid_size: int = DEFAULT_GRID_SIZE) -> None:
        self.grid_size = grid_size
        self._cache: dict[tuple[tuple[int, int], tuple[int, int], bool],
                          list[tuple[int, int]] | None] = {}

    def invalidate_cache(self) -> None:
        self._cache.clear()

    def _build_grid(
        self,
        obstacles: set[tuple[int, int]],
        buildings: set[tuple[int, int]] | None = None,
        allow_buildings: bool = False,
    ) -> Grid:
        grid = Grid(self.grid_size, self.grid_size)
        for x, y in obstacles:
            if 0 <= x < self.grid_size and 0 <= y < self.grid_size:
                grid.update_node(x, y, walkable=False)
        if buildings and not allow_buildings:
            for x, y in buildings:
                if 0 <= x < self.grid_size and 0 <= y < self.grid_size:
                    grid.update_node(x, y, walkable=False)
        return grid

    def find_path(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        obstacles: set[tuple[int, int]],
        buildings: set[tuple[int, int]] | None = None,
        allow_buildings: bool = False,
    ) -> list[tuple[int, int]] | None:
        """Return a tile path start -> end (inclusive), or None.

        When ``allow_buildings`` is false and no open route exists, retries
        with buildings treated as passable (melee fallback). On that retry,
        any building tiles in the returned path are attackable by the walker.
        """
        key = (start, end, allow_buildings)
        if key in self._cache:
            return self._cache[key]
        grid = self._build_grid(obstacles, buildings, allow_buildings)
        path = self._a_star(grid, start, end)
        if path is None and not allow_buildings and buildings:
            path = self._a_star(
                self._build_grid(obstacles, buildings, True),
                start, end
            )
            if path is not None:
                # Through-building fallback: remember the path but mark it
                # clearly (callers know any building tile is attackable).
                path = list(path)
        self._cache[key] = path
        return path

    def _a_star(
        self,
        grid: Grid,
        start: tuple[int, int],
        end: tuple[int, int],
    ) -> list[tuple[int, int]] | None:
        sx, sy = start
        ex, ey = end
        if not (0 <= sx < self.grid_size and 0 <= sy < self.grid_size):
            return None
        if not (0 <= ex < self.grid_size and 0 <= ey < self.grid_size):
            return None
        if sx == ex and sy == ey:
            return [(sx, sy)]
        if not grid.walkable(sx, sy) or not grid.walkable(ex, ey):
            return None
        try:
            path, _runs = AStarFinder(diagonal_movement=True).find_path(
                grid.node(sx, sy), grid.node(ex, ey), grid
            )
        except Exception:
            return None
        if not path:
            return None
        return [(n.x, n.y) for n in path]


def crowd_separation(
    positions: np.ndarray,
    min_distance: float,
    strength: float = 1.0,
    max_push: float = 1.5,
) -> np.ndarray:
    """Numpy-vectorized local crowd-separation steering.

    ``positions`` is an (N, 2) array of tile coordinates. Returns an (N, 2)
    array of repulsion vectors: zombie ``i`` is pushed away from every zombie
    within ``min_distance``. Zero for isolated zombies and empty arrays.
    """
    positions = np.asarray(positions, dtype=np.float64)
    if positions.size == 0:
        return np.zeros((0, 2), dtype=np.float64)
    if positions.shape[0] == 1:
        return np.zeros((1, 2), dtype=np.float64)
    delta = positions[:, None, :] - positions[None, :, :]  # (N, N, 2)
    dist = np.linalg.norm(delta, axis=2)  # (N, N)
    close = (dist > 0.0) & (dist < min_distance)
    np.fill_diagonal(close, False)
    if not close.any():
        return np.zeros((positions.shape[0], 2), dtype=np.float64)
    safe = np.maximum(dist, 1e-6)
    unit = delta / safe[..., None]
    overlap = np.clip(min_distance - dist, 0.0, None)
    push = (unit * overlap[..., None]).sum(axis=1)
    norm = np.linalg.norm(push, axis=1)
    scale = np.where(
        norm > 0.0,
        np.minimum(1.0, strength / np.maximum(norm, 1e-6)),
        0.0,
    )
    out = push * scale[:, None]
    out_norm = np.linalg.norm(out, axis=1)
    capped = np.clip(out_norm, 0.0, max_push)
    ratio = np.where(out_norm > 0.0, capped / np.maximum(out_norm, 1e-6), 0.0)
    return out * ratio[:, None]
