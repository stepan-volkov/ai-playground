# -*- coding: utf-8 -*-
"""
# pip install pygame
# python -m unittest
"""

import math
import unittest

from solar_system import Simulation, CelestialBody, SUN_RADIUS


class TestSolarSystem(unittest.TestCase):
    def setUp(self):
        self.sim = Simulation()

    def test_initialization_order(self):
        # Sun first, then planets in order of orbital radius
        names = [body.name for body in self.sim.bodies]
        self.assertEqual(names[0], "Sun")
        planet_names = names[1:]
        expected = ["Mercury", "Venus", "Earth", "Mars",
                    "Jupiter", "Saturn", "Uranus", "Neptune"]
        self.assertEqual(planet_names, expected)

    def test_dt_independence(self):
        # Record Earth position after 1 second
        earth = next(b for b in self.sim.bodies if b.name == "Earth")
        pos1 = earth.position()
        self.sim.update(1.0)
        pos2 = earth.position()
        # 1 second later
        # Advance two halves
        self.sim.update(0.5)
        self.sim.update(0.5)
        pos3 = earth.position()
        self.assertAlmostEqual(pos2[0], pos3[0], places=5)
        self.assertAlmostEqual(pos2[1], pos3[1], places=5)

    def test_pause_and_speed_scaling(self):
        # Advance with default speed 1.0
        mercury = next(b for b in self.sim.bodies if b.name == "Mercury")
        pos_start = mercury.position()
        self.sim.update(1.0)
        pos_after = mercury.position()
        self.assertNotEqual(pos_start, pos_after)

        # Pause and verify no movement
        self.sim.toggle_pause()
        self.sim.update(1.0)
        pos_pause = mercury.position()
        self.assertEqual(pos_after, pos_pause)

        # Test speed scaling bounds
        self.sim.toggle_pause()  # unpause
        self.sim.set_speed(0.05)  # below min
        self.assertAlmostEqual(self.sim.speed_multiplier, 0.1)
        self.sim.set_speed(15)  # above max
        self.assertAlmostEqual(self.sim.speed_multiplier, 10.0)

        # Verify scaling: 1.0x and 2.0x should differ by factor ~2
        self.sim.set_speed(1.0)
        self.sim.update(1.0)
        pos_1x = mercury.position()
        self.sim.set_speed(2.0)
        self.sim.update(1.0)
        pos_2x = mercury.position()
        angle_diff_1x = math.atan2(pos_1x[1], pos_1x[0])
        angle_diff_2x = math.atan2(pos_2x[1], pos_2x[0])
        self.assertAlmostEqual(angle_diff_2x - angle_diff_1x, angle_diff_1x, places=3)

    def test_hit_detection(self):
        # Center of screen is Sun
        center = self.sim.screen_position(self.sim.sun)
        selected = self.sim.select_body_at(center)
        self.assertIsNotNone(selected)
        self.assertEqual(selected.name, "Sun")

        # Click far away: no selection
        far_point = (0, 0)
        selected = self.sim.select_body_at(far_point)
        self.assertIsNone(selected)

        # Click inside Earth
        earth = next(b for b in self.sim.bodies if b.name == "Earth")
        earth_pos = self.sim.screen_position(earth)
        selected = self.sim.select_body_at(earth_pos)
        self.assertIsNotNone(selected)
        self.assertEqual(selected.name, "Earth")


if __name__ == "__main__":
    unittest.main()
