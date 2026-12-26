"""Pathfinding wrapper + crowd separation tests."""

import numpy as np

from simulations.biodefense.backend.pathfinding import (Pathfinder,
                                                        crowd_separation)


def test_straight_open_path():
    pf = Pathfinder(10)
    path = pf.find_path((0, 0), (9, 0), set())
    assert path is not None
    assert path[0] == (0, 0)
    assert path[-1] == (9, 0)


def test_obstacle_avoidance():
    pf = Pathfinder(10)
    # Wall across the map with a gap at col 5.
    obstacles = {(5, y) for y in range(10) if y != 5}
    path = pf.find_path((0, 0), (9, 0), obstacles)
    assert path is not None
    assert (5, 5) in path


def test_fallback_through_buildings_when_walled_off():
    pf = Pathfinder(10)
    buildings = {(5, y) for y in range(10)}  # full vertical wall
    path = pf.find_path((0, 0), (9, 0), set(), buildings)
    assert path is not None
    # Fallback path must route through the building wall.
    assert any(t in buildings for t in path)


def test_cache_hit_is_deterministic():
    pf = Pathfinder(10)
    first = pf.find_path((0, 0), (9, 0), set())
    second = pf.find_path((0, 0), (9, 0), set())
    assert first == second


def test_invalidate_cache_clears():
    pf = Pathfinder(10)
    pf.find_path((0, 0), (9, 0), set())
    pf.invalidate_cache()
    # After invalidation a fresh lookup must still succeed.
    assert pf.find_path((0, 0), (9, 0), set()) is not None


def test_crowd_separation_empty_and_single():
    assert crowd_separation(np.zeros((0, 2)), 1.0).shape == (0, 2)
    single = crowd_separation(np.array([[3.0, 3.0]]), 1.0)
    assert single.shape == (1, 2)
    assert np.allclose(single, 0.0)


def test_crowd_separation_repels_close_pair():
    positions = np.array([[5.0, 5.0], [5.3, 5.0]])
    pushed = crowd_separation(positions, min_distance=1.0)
    assert pushed.shape == (2, 2)
    # First zombie pushed left, second pushed right.
    assert pushed[0, 0] < 0.0
    assert pushed[1, 0] > 0.0


def test_crowd_separation_ignores_far_apart_pair():
    positions = np.array([[0.0, 0.0], [8.0, 8.0]])
    pushed = crowd_separation(positions, min_distance=1.0)
    assert np.allclose(pushed, 0.0)
