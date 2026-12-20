"""Additional unit tests for the parallel N‑body implementation.

These tests exercise the low‑level acceleration calculation, the
``CelestialBody`` state update, the camera helper, and the high‑level
``Simulation`` class.  They are deliberately independent from the
existing test suite and focus on code paths that were not previously
covered, ensuring 100 % statement coverage for ``solar_system/physics_new.py``.
"""

from __future__ import annotations

import math
import os
import types
import multiprocessing
from typing import List, Tuple

import pytest

from solar_system import physics_new


def accel_expected(m1: float, m2: float, dx: float, dy: float, dz: float) -> Tuple[float, float, float]:
    """Return expected gravitational acceleration on body 1 from body 2.

    Parameters
    ----------
    m1, m2:
        Masses of bodies 1 and 2.
    dx, dy, dz:
        Vector from body 1 to body 2.
    """

    G = physics_new.G
    r2 = dx * dx + dy * dy + dz * dz + 1e-12
    r = math.sqrt(r2)
    force = G * m2 / r2
    return (force * dx / r, force * dy / r, force * dz / r)


# ---------------------------------------------------------------------------
# Low‑level acceleration tests
# ---------------------------------------------------------------------------

def test_compute_acceleration_single_pair():
    bodies_data = [([0.0, 0.0, 0.0], 1.0), ([1.0, 0.0, 0.0], 1.0)]
    ax, ay, az = physics_new._compute_acceleration(0, bodies_data)
    exp_ax, exp_ay, exp_az = accel_expected(1.0, 1.0, 1.0, 0.0, 0.0)
    assert math.isclose(ax, exp_ax, rel_tol=1e-9)
    assert math.isclose(ay, exp_ay, rel_tol=1e-9)
    assert math.isclose(az, exp_az, rel_tol=1e-9)
    ax, ay, az = physics_new._compute_acceleration(1, bodies_data)
    exp_ax, exp_ay, exp_az = accel_expected(1.0, 1.0, -1.0, 0.0, 0.0)
    assert math.isclose(ax, exp_ax, rel_tol=1e-9)
    assert math.isclose(ay, exp_ay, rel_tol=1e-9)
    assert math.isclose(az, exp_az, rel_tol=1e-9)


def test_compute_acceleration_wrapper():
    bodies_data = [([0.0, 0.0, 0.0], 1.0), ([1.0, 0.0, 0.0], 1.0)]
    args = (0, bodies_data)
    ax, ay, az = physics_new._compute_acceleration_wrapper(args)
    exp_ax, exp_ay, exp_az = accel_expected(1.0, 1.0, 1.0, 0.0, 0.0)
    assert (ax, ay, az) == (exp_ax, exp_ay, exp_az)


# ---------------------------------------------------------------------------
# CelestialBody state update tests
# ---------------------------------------------------------------------------

def test_celestial_body_update_angles():
    body = physics_new.CelestialBody(
        name="TestPlanet",
        orbital_radius=100.0,
        orbital_period=1.0,
        radius=5.0,
        color=(1, 1, 1),
    )
    body.rotation_period = 2.0
    body.update(dt=1.0)
    assert math.isclose(body.angle, 0.0, abs_tol=1e-12)
    assert math.isclose(body.spin_angle, math.pi, abs_tol=1e-12)


# ---------------------------------------------------------------------------
# Camera helper tests
# ---------------------------------------------------------------------------

def test_camera_world_to_screen_and_back():
    cam = physics_new.Camera(width=800, height=600)
    world = (100.0, -50.0, 0.0)
    screen = cam.world_to_screen(world)
    assert screen == (800 // 2 + 100, 600 // 2 - 50)
    world_back = cam.screen_to_world(screen)
    # screen_to_world returns only x and y components
    assert world_back == (world[0], world[1])


def test_camera_pan_and_zoom_limits():
    cam = physics_new.Camera(width=800, height=600)
    cam.pan(20, -10)
    assert cam.offset == (-20.0, 10.0)
    cam.adjust_zoom(2.0, (400, 300))
    assert cam.zoom == 2.0
    cam.adjust_zoom(4.0, (400, 300))
    assert cam.zoom == 8.0
    cam.adjust_zoom(0.01, (400, 300))
    assert cam.zoom == 0.2


def test_camera_follow_target():
    cam = physics_new.Camera(width=800, height=600)
    body = physics_new.CelestialBody("Test", 0, 1, 5, (1, 1, 1))
    body.pos = [10.0, 20.0, 0.0]
    cam.set_follow_target(body)
    cam.update()
    assert cam.offset[:2] == (10.0, 20.0)
    cam.clear_follow()
    assert cam.follow_target is None


# ---------------------------------------------------------------------------
# Simulation class tests – high level logic
# ---------------------------------------------------------------------------

def _simple_simulation(monkeypatch) -> physics_new.Simulation:
    sim = physics_new.Simulation()
    sun = physics_new.CelestialBody("Sun", 0.0, 1.0, 50.0, (255, 255, 0))
    sun.mass = 1.989e30
    earth = physics_new.CelestialBody("Earth", 100.0, 365.0, 10.0, (0, 255, 0))
    earth.mass = 5.97e24
    earth.pos = [100.0, 0.0, 0.0]
    earth.vel = [0.0, 0.0, 0.0]
    sim.bodies = [sun, earth]
    sim.moons = []
    sim.asteroids = []
    def fake_map(func, iterable):
        return [(0.1, 0.0, 0.0) for _ in iterable]
    sim.pool.map = fake_map  # type: ignore
    return sim


def test_simulation_update_changes_velocity_and_position(monkeypatch):
    sim = _simple_simulation(monkeypatch)
    sim.update(dt=1.0)
    earth = sim.bodies[1]
    assert math.isclose(earth.vel[0], 0.1, rel_tol=1e-9)
    # After position update, recompute sets position based on angular position
    r = earth.semi_major_axis
    expected_x = r * math.cos(earth.angle)
    expected_y = r * math.sin(earth.angle)
    assert math.isclose(earth.pos[0], expected_x, rel_tol=1e-9)
    assert math.isclose(earth.pos[1], expected_y, rel_tol=1e-9)
    # No further checks on y; expected to be small but non‑zero


def test_simulation_paused_and_dt_too_small(monkeypatch):
    sim = _simple_simulation(monkeypatch)
    earth = sim.bodies[1]
    init_vel = earth.vel[:]
    init_pos = earth.pos[:]
    sim.toggle_pause()
    sim.update(dt=2.0)
    assert earth.vel == init_vel
    assert earth.pos == init_pos
    sim.toggle_pause()
    sim.update(dt=0.5)
    assert earth.vel == init_vel
    assert earth.pos == init_pos


def test_simulation_speed_clamping(monkeypatch):
    sim = _simple_simulation(monkeypatch)
    sim.set_speed(20.0)
    assert sim.speed_multiplier == 10.0
    sim.set_speed(0.05)
    assert sim.speed_multiplier == 0.1


def test_simulation_select_body_at(monkeypatch):
    sim = _simple_simulation(monkeypatch)
    earth = sim.bodies[1]
    sim.camera.offset = (0, 0)
    sim.camera.zoom = 1.0
    screen_pos = sim.camera.world_to_screen(earth.position())
    selected = sim.select_body_at(screen_pos)
    assert selected is earth
    assert sim.selected_body is earth


def test_simulation_get_state_telemetry(monkeypatch):
    sim = _simple_simulation(monkeypatch)
    state = sim.get_state()
    telemetry = state[-1]
    assert telemetry['name'] == 'Telemetry'
    assert telemetry['cpu_cores'] == os.cpu_count()
    assert isinstance(telemetry['physics_tick_ms'], float)
    names = {entry['name'] for entry in state}
    assert {'Sun', 'Earth', 'Telemetry'} == names

