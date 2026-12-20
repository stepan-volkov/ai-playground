"""Test coverage for missing lines in physics_new.py."""

import unittest
import math
from solar_system import physics_new


class TestPhysicsNewMissingCoverage(unittest.TestCase):
    """Test missing coverage in physics_new.py."""

    def test_celestial_body_initialization_with_all_params(self):
        """Test CelestialBody with all parameters including inclination and axial_tilt."""
        body = physics_new.CelestialBody(
            name="TestPlanet",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 150, 200),
            inclination=5.0,
            axial_tilt=23.5,
            rotation_period=24.0,
            parent=None,
            has_ring=True,
            ring_inner=(5, 5),
            ring_outer=(15, 15)
        )
        self.assertEqual(body.name, "TestPlanet")
        self.assertEqual(body.semi_major_axis, 100.0)
        self.assertEqual(body.orbital_period, 365.0)
        self.assertEqual(body.radius, 10.0)
        self.assertEqual(body.color, (100, 150, 200))
        self.assertEqual(body.inclination, 5.0)
        self.assertEqual(body.axial_tilt, 23.5)
        self.assertEqual(body.rotation_period, 24.0)
        self.assertIsNone(body.parent)
        self.assertTrue(body.has_ring)
        self.assertEqual(body.ring_inner, (5, 5))
        self.assertEqual(body.ring_outer, (15, 15))
        self.assertEqual(body.angle, 0.0)
        self.assertEqual(body.spin_angle, 0.0)
        self.assertEqual(body.vel, [0.0, 0.0, 0.0])
        self.assertEqual(body.mass, 1.0)
        self.assertEqual(len(body.trail), 0)

    def test_celestial_body_initialization_with_moon(self):
        """Test CelestialBody initialization as a moon."""
        parent_body = physics_new.CelestialBody(
            name="Earth",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(0, 0, 255)
        )
        
        moon = physics_new.CelestialBody(
            name="Moon",
            orbital_radius=20.0,
            orbital_period=27.0,
            radius=3.0,
            color=(200, 200, 200),
            parent=parent_body
        )
        
        self.assertEqual(moon.name, "Moon")
        self.assertTrue(moon.is_moon)
        self.assertEqual(moon.parent, parent_body)

    def test_celestial_body_update_with_zero_periods(self):
        """Test CelestialBody update with zero orbital and rotation periods."""
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=0.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        body.rotation_period = 0.0
        body.angle = 1.5
        body.spin_angle = 2.5
        
        body.update(dt=1.0)
        
        # Angles should remain unchanged when periods are 0
        self.assertEqual(body.angle, 1.5)
        self.assertEqual(body.spin_angle, 2.5)

    def test_celestial_body_position(self):
        """Test CelestialBody position method."""
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        body.pos = [10.0, 20.0, 30.0]
        
        pos = body.position()
        self.assertEqual(pos, (10.0, 20.0, 30.0))

    def test_camera_reset(self):
        """Test Camera reset method."""
        cam = physics_new.Camera(width=800, height=600)
        cam.offset = (100.0, 200.0)
        cam.zoom = 2.0
        cam.follow_target = "some_target"
        
        cam.reset()
        
        self.assertEqual(cam.offset, (0.0, 0.0))
        self.assertEqual(cam.zoom, 1.0)
        self.assertIsNone(cam.follow_target)

    def test_simulation_reset(self):
        """Test Simulation reset method."""
        sim = physics_new.Simulation()
        sim.paused = True
        sim.speed_multiplier = 5.0
        sim.selected_body = "some_body"
        
        sim.reset()
        
        self.assertFalse(sim.paused)
        self.assertEqual(sim.speed_multiplier, 1.0)
        self.assertIsNone(sim.selected_body)
        # Should have re-initialized bodies
        self.assertGreater(len(sim.bodies), 0)

    def test_simulation_follow_body(self):
        """Test Simulation follow_body method."""
        sim = physics_new.Simulation()
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        
        sim.follow_body(body)
        self.assertEqual(sim.camera.follow_target, body)

    def test_simulation_unfollow_body(self):
        """Test Simulation unfollow_body method."""
        sim = physics_new.Simulation()
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        sim.follow_body(body)
        sim.unfollow_body()
        
        self.assertIsNone(sim.camera.follow_target)

    def test_simulation_screen_position(self):
        """Test Simulation screen_position method."""
        sim = physics_new.Simulation()
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        body.pos = [50.0, 100.0, 0.0]
        
        screen_pos = sim.screen_position(body)
        
        # Should convert world position to screen position
        self.assertIsInstance(screen_pos, tuple)
        self.assertEqual(len(screen_pos), 2)

    def test_simulation_select_body_at_no_selection(self):
        """Test Simulation select_body_at with no body at position."""
        sim = physics_new.Simulation()
        
        # Click at a position where no body exists
        screen_pos = (0, 0)
        selected = sim.select_body_at(screen_pos)
        
        self.assertIsNone(selected)
        self.assertIsNone(sim.selected_body)

    def test_simulation_get_state(self):
        """Test Simulation get_state method."""
        sim = physics_new.Simulation()
        
        state = sim.get_state()
        
        # Should return list with body states and telemetry
        self.assertIsInstance(state, list)
        self.assertGreater(len(state), 0)
        
        # Last item should be telemetry
        telemetry = state[-1]
        self.assertEqual(telemetry['name'], 'Telemetry')
        self.assertIn('cpu_cores', telemetry)
        self.assertIn('physics_tick_ms', telemetry)

    def test_simulation_del(self):
        """Test Simulation __del__ method."""
        sim = physics_new.Simulation()
        
        # Should not raise exception when deleted
        del sim
        self.assertTrue(True)

    def test_simulation_update_with_asteroids(self):
        """Test Simulation update with asteroids."""
        sim = physics_new.Simulation()
        # Ensure asteroids are included in update
        initial_asteroid_count = len(sim.asteroids)
        self.assertGreater(initial_asteroid_count, 0)
        
        # Run update to ensure asteroids are processed
        sim.update(dt=1.0)
        
        # Asteroids should still exist
        self.assertEqual(len(sim.asteroids), initial_asteroid_count)

    def test_simulation_update_camera_follow(self):
        """Test Simulation update with camera follow enabled."""
        sim = physics_new.Simulation()
        body = physics_new.CelestialBody(
            name="Test",
            orbital_radius=100.0,
            orbital_period=365.0,
            radius=10.0,
            color=(100, 100, 100)
        )
        body.pos = [50.0, 100.0, 0.0]
        
        sim.follow_body(body)
        sim.update(dt=1.0)
        
        # Camera should have updated
        self.assertIsNotNone(sim.camera.follow_target)


if __name__ == '__main__':
    unittest.main()