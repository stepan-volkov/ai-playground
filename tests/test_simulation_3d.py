import unittest
from solar_system.models import Simulation, CelestialBody

class TestSimulation3D(unittest.TestCase):
    def setUp(self):
        self.sim = Simulation()

    def test_position_is_3d(self):
        # Pick a body and check that position returns 3 values
        body = next(b for b in self.sim.bodies if b.name == "Mercury")
        pos = body.position()
        self.assertEqual(len(pos), 3)
        self.assertIsInstance(pos[0], float)
        self.assertIsInstance(pos[1], float)
        self.assertIsInstance(pos[2], float)

    def test_rotation_angle_updates(self):
        body = next(b for b in self.sim.bodies if b.name == "Earth")
        initial_angle = body.spin_angle
        self.sim.update(1.0)
        self.assertNotEqual(body.spin_angle, initial_angle)

    def test_inclination_effect_on_z(self):
        # Create a body with 90° inclination, should have z component roughly equal to y
        body = CelestialBody(
            name="TestBody",
            orbital_radius=10.0,
            orbital_period=10.0,
            radius=1.0,
            color=(255,255,255),
            inclination=90.0,
        )
        pos = body.position()
        # z should be close to y (since inclined 90 degrees)
        self.assertAlmostEqual(pos[2], pos[1], places=5)

if __name__ == "__main__":
    unittest.main()
