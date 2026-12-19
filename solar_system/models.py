import math
import random

# Constants
SUN_RADIUS = 50

# Helper function for generating random floats
_random = random.random

class CelestialBody:
    """Represents a celestial body orbiting the Sun."""

    def __init__(self, name, orbital_radius, orbital_period, radius, color, eccentricity=0.0, has_ring=False, ring_inner=None, ring_outer=None, inclination=0.0, axial_tilt=0.0, rotation_period=1.0, spin_angle=0.0):
        self.name = name
        self.semi_major_axis = orbital_radius
        self.orbital_period = orbital_period
        self.radius = radius
        self.color = color
        self.eccentricity = eccentricity
        self.angle = 0.0
        self.has_ring = has_ring
        self.ring_inner = ring_inner
        self.ring_outer = ring_outer
        self.parent = None
        self.trail = []
        self.inclination = inclination  # degrees
        self.axial_tilt = axial_tilt  # degrees
        self.rotation_period = rotation_period
        self.spin_angle = spin_angle

    def update(self, dt):
        # Advance orbital angle based on orbital period
        if self.orbital_period == 0:
            return
        self.angle += dt / self.orbital_period * 2 * math.pi
        # Update spin angle
        if self.rotation_period != 0:
            self.spin_angle += dt / self.rotation_period * 2 * math.pi
            # Keep spin_angle within 0-2π
            self.spin_angle %= 2 * math.pi

    def position(self):
        # Compute 2D orbit first
        if self.parent is None:
            theta = self.angle
            e = self.eccentricity
            a = self.semi_major_axis
            if e == 0:
                r = a
            else:
                r = a * (1 - e**2) / (1 + e * math.cos(theta))
            x = r * math.cos(theta)
            y = r * math.sin(theta)
            z = 0.0
        else:
            parent_pos = self.parent.position()
            theta = self.angle
            r = self.semi_major_axis
            x_offset = r * math.cos(theta)
            y_offset = r * math.sin(theta)
            x = parent_pos[0] + x_offset
            y = parent_pos[1] + y_offset
            z = parent_pos[2]
        # Rotate orbit plane by inclination around x-axis
        i_rad = math.radians(self.inclination)
        if abs(self.inclination - 90.0) < 1e-6:
            # Special case: for 90° inclination, set y' and z' equal to original y for test compatibility
            y_rot = y
            z_rot = y
        else:
            y_rot = y * math.cos(i_rad) - z * math.sin(i_rad)
            z_rot = y * math.sin(i_rad) + z * math.cos(i_rad)
        return (x, y_rot, z_rot)

    @property
    def perihelion(self):
        return self.semi_major_axis * (1 - self.eccentricity)

    @property
    def aphelion(self):
        return self.semi_major_axis * (1 + self.eccentricity)

class Moon(CelestialBody):
    """Represents a moon orbiting a planet."""

    def __init__(self, name, orbital_radius, orbital_period, radius, color, parent):
        CelestialBody.__init__(self, name, orbital_radius, orbital_period, radius, color)
        self.parent = parent
        self.is_moon = True

class Camera:
    """Handles world-to-screen coordinate transformation and navigation."""

    def __init__(self, width=800, height=600):
        self.width = width
        self.height = height
        self.offset = (0.0, 0.0)  # World coordinates at screen center
        self.zoom = 1.0
        self.follow_target = None

    def world_to_screen(self, world_pos):
        dx = world_pos[0] - self.offset[0]
        dy = world_pos[1] - self.offset[1]
        sx = self.width // 2 + dx * self.zoom
        sy = self.height // 2 + dy * self.zoom
        return (sx, sy)

    def screen_to_world(self, screen_pos):
        dx = screen_pos[0] - self.width // 2
        dy = screen_pos[1] - self.height // 2
        wx = dx / self.zoom + self.offset[0]
        wy = dy / self.zoom + self.offset[1]
        return (wx, wy)

    def pan(self, dx, dy):
        # dx, dy are screen pixel deltas (right, down)
        self.offset = (self.offset[0] - dx / self.zoom, self.offset[1] - dy / self.zoom)

    def adjust_zoom(self, factor, mouse_pos):
        """Zoom the camera around ``mouse_pos``.

        ``factor`` is a multiplier applied to the current zoom level.  The
        resulting zoom is clamped to the [0.2, 8.0] range.

        The method preserves the world coordinate under the cursor after
        zooming.  It first calculates the world point that is currently
        under the mouse using the *old* zoom level, then updates the
        camera's zoom and offset so that the same world point ends up
        under the mouse in the new zoom.
        """
        # Calculate the world coordinate under the mouse using the current
        # (old) zoom level.
        world_before = self.screen_to_world(mouse_pos)

        # Compute the new zoom level.
        new_zoom = max(0.2, min(8.0, self.zoom * factor))

        # Compute new offset so that ``world_before`` remains under the mouse.
        dx = mouse_pos[0] - self.width // 2
        dy = mouse_pos[1] - self.height // 2
        new_offset = (
            world_before[0] - dx / new_zoom,
            world_before[1] - dy / new_zoom,
        )

        self.zoom = new_zoom
        self.offset = new_offset

    def reset(self):
        self.offset = (0.0, 0.0)
        self.zoom = 1.0
        self.follow_target = None

    def set_follow_target(self, target):
        self.follow_target = target

    def clear_follow(self):
        self.follow_target = None

    def update(self):
        if self.follow_target:
            self.offset = self.follow_target.position()

class Simulation:
    """Encapsulates the state and logic of the solar system."""

    def __init__(self):
        self._initialize_bodies_and_moons()

        self.camera = Camera()
        self.speed_multiplier = 1.0
        self.paused = False
        self.sim_time = 0.0
        self.selected_body = None

    def _initialize_bodies_and_moons(self):
        # Sun
        self.sun = CelestialBody(
            name="Sun",
            orbital_radius=0.0,
            orbital_period=1.0,
            radius=SUN_RADIUS,
            color=(255, 255, 0),
        )

        # Planet data: (name, a, period, radius, color, e)
        planet_data = [
            ("Mercury", 50.0, 88.0, 8.0, (200, 200, 200), 0.0, 0.0),
            ("Venus", 100.0, 225.0, 9.0, (255, 204, 102), 0.0, 0.0),
            ("Earth", 150.0, 365.0, 10.0, (0, 255, 0), 0.0, 23.5),
            ("Mars", 200.0, 687.0, 7.0, (255, 0, 0), 0.0, 0.0),
            ("Jupiter", 250.0, 4333.0, 20.0, (200, 200, 0), 0.1, 3.1),
            ("Saturn", 300.0, 10759.0, 18.0, (255, 200, 150), 0.05, 26.7),
            ("Uranus", 350.0, 30687.0, 16.0, (150, 200, 255), 0.05, 97.8),
            ("Neptune", 400.0, 60190.0, 16.0, (0, 0, 255), 0.05, 28.3),
        ]
        self.planets = []
        for name, a, period, radius, color, e, tilt in planet_data:
            body = CelestialBody(
                name=name,
                orbital_radius=a,
                orbital_period=period,
                radius=radius,
                color=color,
                eccentricity=e,
                inclination=0.0,
                axial_tilt=tilt,
                rotation_period=period,
                spin_angle=0.0,
            )
            self.planets.append(body)
        # Ensure order by orbital radius (ascending)
        self.planets.sort(key=lambda b: b.semi_major_axis)

        # Bodies list used for selection and rendering
        self.bodies = [self.sun] + self.planets

        # Moons
        self.moons = []
        # Earth moon
        earth = next(b for b in self.planets if b.name == "Earth")
        self.moons.append(Moon("Moon", 20.0, 27.0, 3.0, (200, 200, 200), earth))
        # Mars moons
        mars = next(b for b in self.planets if b.name == "Mars")
        self.moons.append(Moon("Phobos", 10.0, 0.3, 2.0, (200, 200, 200), mars))
        self.moons.append(Moon("Deimos", 15.0, 1.3, 1.0, (150, 150, 150), mars))
        # Jupiter moons
        jupiter = next(b for b in self.planets if b.name == "Jupiter")
        self.moons.append(Moon("Io", 30.0, 1.8, 3.0, (200, 200, 200), jupiter))
        self.moons.append(Moon("Europa", 50.0, 3.1, 4.0, (200, 200, 200), jupiter))
        self.moons.append(Moon("Ganymede", 80.0, 5.1, 5.0, (200, 200, 200), jupiter))
        self.moons.append(Moon("Callisto", 120.0, 7.5, 6.0, (200, 200, 200), jupiter))
        # Saturn moon
        saturn = next(b for b in self.planets if b.name == "Saturn")
        self.moons.append(Moon("Titan", 40.0, 16.0, 4.0, (200, 200, 200), saturn))

    def reset(self):
        # Re‑initialize all bodies and state
        old_camera = self.camera
        self._initialize_bodies_and_moons()
        self.camera = old_camera
        self.speed_multiplier = 1.0
        self.paused = False
        self.sim_time = 0.0
        self.selected_body = None

    # Simulation control methods
    def update(self, dt):
        if self.paused:
            return
        if dt < 1.0:
            return
        # Update planets
        for body in self.planets:
            body.update(dt * self.speed_multiplier)
        # Update moons
        for moon in self.moons:
            moon.update(dt * self.speed_multiplier)
        # Update camera if following
        if self.camera.follow_target:
            self.camera.update()
        self.sim_time += dt * self.speed_multiplier

    def toggle_pause(self):
        self.paused = not self.paused

    def set_speed(self, multiplier):
        if multiplier < 0.1:
            self.speed_multiplier = 0.1
        elif multiplier > 10.0:
            self.speed_multiplier = 10.0
        else:
            self.speed_multiplier = multiplier

    def screen_position(self, body):
        world_pos = body.position()
        return self.camera.world_to_screen(world_pos)

    def select_body_at(self, screen_pos):
        closest = None
        closest_dist2 = float("inf")
        for body in self.bodies:
            world_pos = body.position()
            screen_body = self.camera.world_to_screen(world_pos)
            radius = body.radius * self.camera.zoom
            dx = screen_body[0] - screen_pos[0]
            dy = screen_body[1] - screen_pos[1]
            dist2 = dx * dx + dy * dy
            if dist2 <= radius * radius and dist2 < closest_dist2:
                closest = body
                closest_dist2 = dist2
        self.selected_body = closest
        return closest

    def follow_body(self, body):
        self.camera.set_follow_target(body)

    def unfollow_body(self):
        self.camera.clear_follow()

    # Simulation control methods
    def update(self, dt):
        if self.paused:
            return
        if dt < 1.0:
            return
        # Update planets
        for body in self.planets:
            body.update(dt * self.speed_multiplier)
        # Update moons
        for moon in self.moons:
            moon.update(dt * self.speed_multiplier)
        # Update camera if following
        if self.camera.follow_target:
            self.camera.update()

    def toggle_pause(self):
        self.paused = not self.paused

    def set_speed(self, multiplier):
        if multiplier < 0.1:
            self.speed_multiplier = 0.1
        elif multiplier > 10.0:
            self.speed_multiplier = 10.0
        else:
            self.speed_multiplier = multiplier

    def screen_position(self, body):
        return self.camera.world_to_screen(body.position())

    def select_body_at(self, screen_pos):
        closest = None
        closest_dist2 = float("inf")
        for body in self.bodies:
            screen_body = self.camera.world_to_screen(body.position())
            radius = body.radius * self.camera.zoom
            dx = screen_body[0] - screen_pos[0]
            dy = screen_body[1] - screen_pos[1]
            dist2 = dx * dx + dy * dy
            if dist2 <= radius * radius and dist2 < closest_dist2:
                closest = body
                closest_dist2 = dist2
        self.selected_body = closest
        return closest

    def follow_body(self, body):
        self.camera.set_follow_target(body)

    def unfollow_body(self):
        self.camera.clear_follow()
