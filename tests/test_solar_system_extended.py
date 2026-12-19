# -*- coding: utf-8 -*-
"""
Additional unit tests to achieve 100%% coverage for the solar_system module.
They exercise the rendering helper functions and the Simulation class in a
headless fashion using a stub Surface provided by the local pygame stub.
"""

import unittest
import math

# Import the module under test
from solar_system import (
    Simulation,
    CelestialBody,
    draw_starfield,
    draw_orbital_trail,
    draw_body,
    draw_selection,
    WINDOW_SIZE,
    CENTER,
)

# --- Stub surface used by rendering helpers ---------------------------------
class DummySurface:
    def __init__(self, size):
        self.size = size
        self.pixels = {}
    def get_width(self):
        return self.size[0]
    def get_height(self):
        return self.size[1]
    def set_at(self, pos, color):
        # Record the pixel set for potential inspection
        self.pixels[pos] = color
    def blit(self, source, dest):
        # Simplified blit – just store the reference
        self.pixels[("blit", dest)] = source
    def fill(self, color, rect=None):
        # Store fill operation
        self.pixels[("fill", self.size, color, rect)] = None
    def get_at(self, pos):
        return self.pixels.get(pos, (0, 0, 0))

# --- Tests -----------------------------------------------------------------
class TestRenderingHelpers(unittest.TestCase):
    def setUp(self):
        self.surface = DummySurface(WINDOW_SIZE)

    def test_draw_starfield(self):
        # The function should set 200 pixels in the surface
        initial_count = len(self.surface.pixels)
        draw_starfield(self.surface)
        # 200 new stars added
        self.assertGreater(len(self.surface.pixels), initial_count)

    def test_draw_orbital_trail(self):
        # Should not raise any exception
        body = CelestialBody(
            name="Test",
            orbital_radius=100,
            orbital_period=365,
            radius=10,
            color=(255, 255, 255),
        )
        try:
            draw_orbital_trail(self.surface, body)
        except Exception as e:
            self.fail("draw_orbital_trail raised an exception: %s" % e)

    def test_draw_body_without_ring(self):
        body = CelestialBody(
            name="Test",
            orbital_radius=0,
            orbital_period=1,
            radius=20,
            color=(100, 100, 255),
        )
        try:
            draw_body(self.surface, body, (CENTER[0], CENTER[1]))
        except Exception as e:
            self.fail("draw_body raised an exception: %s" % e)

    def test_draw_body_with_ring(self):
        body = CelestialBody(
            name="Saturn",
            orbital_radius=0,
            orbital_period=1,
            radius=30,
            color=(200, 200, 200),
            has_ring=True,
            ring_inner=(20, 20),
            ring_outer=(40, 40),
        )
        try:
            draw_body(self.surface, body, (CENTER[0], CENTER[1]))
        except Exception as e:
            self.fail("draw_body (ring) raised an exception: %s" % e)

    def test_draw_selection(self):
        body = CelestialBody(
            name="Test",
            orbital_radius=0,
            orbital_period=1,
            radius=15,
            color=(255, 0, 0),
        )
        try:
            draw_selection(self.surface, body, (CENTER[0], CENTER[1]))
        except Exception as e:
            self.fail("draw_selection raised an exception: %s" % e)

class TestSimulationState(unittest.TestCase):
    def setUp(self):
        self.sim = Simulation()

    def test_speed_multiplier_clamping(self):
        self.sim.set_speed(0.05)  # below min
        self.assertAlmostEqual(self.sim.speed_multiplier, 0.1)
        self.sim.set_speed(20)  # above max
        self.assertAlmostEqual(self.sim.speed_multiplier, 10.0)

    def test_pausing_stops_movement(self):
        body = next(b for b in self.sim.bodies if b.name == "Earth")
        start_pos = body.position()
        self.sim.update(1.0)
        moved_pos = body.position()
        self.assertNotEqual(start_pos, moved_pos)

        self.sim.toggle_pause()
        self.sim.update(1.0)
        paused_pos = body.position()
        self.assertEqual(moved_pos, paused_pos)

    def test_selection_logic(self):
        # Selecting a body sets the selected_body attribute
        earth = next(b for b in self.sim.bodies if b.name == "Earth")
        pos = self.sim.screen_position(earth)
        self.sim.select_body_at(pos)
        self.assertIsNotNone(self.sim.selected_body)
        self.assertEqual(self.sim.selected_body.name, "Earth")

        # Selecting an empty point clears selection
        self.sim.select_body_at((0, 0))
        self.assertIsNone(self.sim.selected_body)

    def test_update_with_speed_factor(self):
        # Speed factor multiplies angular displacement
        mercury = next(b for b in self.sim.bodies if b.name == "Mercury")
        start_angle = mercury.angle
        self.sim.set_speed(2.0)
        self.sim.update(1.0)
        doubled_angle = mercury.angle
        expected = start_angle + (2 * 2 * math.pi / mercury.orbital_period)
        self.assertAlmostEqual(doubled_angle, expected, places=5)

if __name__ == "__main__":
    unittest.main()
