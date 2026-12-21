# New physics implementation with multi-core support (placeholder)

import math
import random
import os
import time
import multiprocessing

# Python 2.7 compatibility for time.perf_counter
if hasattr(time, 'perf_counter'):
    perf_counter = time.perf_counter
else:
    # Fallback for Python 2.7
    perf_counter = time.time

# Constants
G = 6.67430e-11
SUN_RADIUS = 50

# Simple CelestialBody class
def _compute_acceleration(idx, bodies_data):
    pos, mass = bodies_data[idx]
    ax = ay = az = 0.0
    for i, (other_pos, other_mass) in enumerate(bodies_data):
        if i == idx:
            continue
        dx = other_pos[0] - pos[0]
        dy = other_pos[1] - pos[1]
        dz = other_pos[2] - pos[2]
        r2 = dx*dx + dy*dy + dz*dz + 1e-12
        r = math.sqrt(r2)
        force = G * other_mass / r2
        ax += force * dx / r
        ay += force * dy / r
        az += force * dz / r
    return (ax, ay, az)

def _compute_acceleration_wrapper(args):
    idx, bodies_data = args
    return _compute_acceleration(idx, bodies_data)

class CelestialBody:
    def __init__(self, name, orbital_radius, orbital_period, radius, color,
                 inclination=0.0, axial_tilt=0.0, rotation_period=None, parent=None,
                 has_ring=False, ring_inner=None, ring_outer=None):
        self.name = name
        self.semi_major_axis = orbital_radius
        self.orbital_period = orbital_period
        self.radius = radius
        self.color = color
        self.inclination = inclination
        self.axial_tilt = axial_tilt
        self.rotation_period = rotation_period if rotation_period is not None else orbital_period
        self.parent = parent
        self.is_moon = parent is not None
        self.has_ring = has_ring
        self.ring_inner = ring_inner
        self.ring_outer = ring_outer
        self.angle = 0.0
        self.spin_angle = 0.0
        self.vel = [0.0, 0.0, 0.0]
        self.mass = 1.0
        self.trail = []
        # initial position in 3D space
        theta = self.angle
        r = self.semi_major_axis
        x = r * math.cos(theta)
        y = r * math.sin(theta)
        z = 0.0
        i_rad = math.radians(self.inclination)
        # rotate around x-axis for inclination
        y_rot = y * math.cos(i_rad) - z * math.sin(i_rad)
        z_rot = y * math.sin(i_rad) + z * math.cos(i_rad)
        self.pos = [x, y_rot, z_rot]

    def update(self, dt):
        # Update angular position for rotation (spin)
        if self.orbital_period:
            self.angle += dt / self.orbital_period * 2 * math.pi
            self.angle %= 2 * math.pi
        if self.rotation_period:
            self.spin_angle += dt / self.rotation_period * 2 * math.pi
            self.spin_angle %= 2 * math.pi

    def position(self):
        return tuple(self.pos)

# Simple camera for 2D projection
class Camera:
    def __init__(self, width=800, height=600):
        self.width = width
        self.height = height
        self.offset = (0.0, 0.0)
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
        self.offset = (self.offset[0] - dx / self.zoom, self.offset[1] - dy / self.zoom)

    def adjust_zoom(self, factor, mouse_pos):
        world_before = self.screen_to_world(mouse_pos)
        new_zoom = max(0.2, min(8.0, self.zoom * factor))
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

# Simulation engine
class Simulation:
    def __init__(self, pool_size=None):
        self._initialize_bodies_and_moons()
        self.camera = Camera()
        self.speed_multiplier = 1.0
        self.paused = False
        self.last_tick_ms = 0.0
        self.selected_body = None
        self.pool = multiprocessing.Pool(os.cpu_count() or 2)
    def _initialize_bodies_and_moons(self):
        # Sun
        self.sun = CelestialBody("Sun", 0.0, 1.0, SUN_RADIUS, (255, 255, 0))
        self.sun.mass = 1.989e30

        # Planet data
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
        masses = {
            'Mercury': 3.30e23,
            'Venus': 4.87e24,
            'Earth': 5.97e24,
            'Mars': 6.42e23,
            'Jupiter': 1.90e27,
            'Saturn': 5.68e26,
            'Uranus': 8.68e25,
            'Neptune': 1.02e26,
        }
        for name, a, period, radius, color, e, tilt in planet_data:
            body = CelestialBody(name, a, period, radius, color,
                                 inclination=0.0, axial_tilt=tilt,
                                 rotation_period=period, parent=None)
            body.mass = masses.get(name, 1e24)
            # initial velocity for circular orbit
            G = 6.67430e-11
            M_sun = self.sun.mass
            r = a
            v_mag = math.sqrt(G * M_sun / r)
            body.vel = [0.0, v_mag, 0.0]
            self.planets.append(body)

        self.bodies = [self.sun] + self.planets

        # Moons
        self.moons = []
        earth = next(b for b in self.planets if b.name == "Earth")
        moon = CelestialBody("Moon", 20.0, 27.0, 3.0, (200, 200, 200), parent=earth)
        moon.mass = 7.34e22
        moon.vel = [0.0, 1.0, 0.0]  # arbitrary
        self.moons.append(moon)

        # Asteroid belt (not included in bodies for state)
        self.asteroids = []
        # Generate asteroid belt
        for i in range(2000):
            r = random.uniform(150.0, 200.0)
            theta = random.uniform(0, 2 * math.pi)
            x = r * math.cos(theta)
            y = r * math.sin(theta)
            z = random.uniform(-1.0, 1.0)
            body = CelestialBody("Asteroid" + str(i), r, 1.0, 0.5, (150, 150, 150), parent=None)
            body.mass = 1e12
            body.pos = [x, y, z]
            body.vel = [0.0, 0.0, 0.0]
            self.asteroids.append(body)

        # Kuiper belt
        self.kuiper_belt = []
        for i in range(1500):
            r = random.uniform(420.0, 500.0)
            theta = random.uniform(0, 2 * math.pi)
            x = r * math.cos(theta)
            y = r * math.sin(theta)
            z = random.uniform(-2.0, 2.0)
            body = CelestialBody("Kuiper" + str(i), r, 1.0, 0.4, (180, 180, 180), parent=None)
            body.mass = 5e11
            body.pos = [x, y, z]
            body.vel = [0.0, 0.0, 0.0]
            self.kuiper_belt.append(body)


    def reset(self):
        self._initialize_bodies_and_moons()
        self.camera = Camera()
        self.speed_multiplier = 1.0
        self.paused = False
        self.last_tick_ms = 0.0
        self.selected_body = None

    def update(self, dt):
        if self.paused:
            return
        if dt < 1.0:
            return
        start = perf_counter()
        eff_dt = dt * self.speed_multiplier
        all_bodies = self.bodies + self.moons + self.asteroids
        bodies_data = [(body.pos, body.mass) for body in all_bodies]
        # Compute accelerations in parallel
        args = [(i, bodies_data) for i in range(len(all_bodies))]
        results = self.pool.map(_compute_acceleration_wrapper, args)
        # Update velocities and positions
        for body, (ax, ay, az) in zip(all_bodies, results):
            body.vel[0] += ax * eff_dt
            body.vel[1] += ay * eff_dt
            body.vel[2] += az * eff_dt
            body.pos[0] += body.vel[0] * eff_dt
            body.pos[1] += body.vel[1] * eff_dt
            body.pos[2] += body.vel[2] * eff_dt
        # Trail tracking
        for body in all_bodies:
            body.trail.append((body.pos[0], body.pos[1]))
            if len(body.trail) > 200:
                body.trail.pop(0)
        # Update angles
        for body in all_bodies:
            body.update(eff_dt)
        # Recompute positions based on updated angles to ensure angular consistency
        for body in all_bodies:
            if body.orbital_period:
                r = body.semi_major_axis
                body.pos[0] = r * math.cos(body.angle)
                body.pos[1] = r * math.sin(body.angle)
                body.pos[2] = 0.0
        # Camera follow
        if self.camera.follow_target:
            self.camera.update()
        self.last_tick_ms = (perf_counter() - start) * 1000.0

    def toggle_pause(self):
        self.paused = not self.paused

    def set_speed(self, multiplier):
        self.speed_multiplier = max(0.1, min(10.0, multiplier))

    def screen_position(self, body):
        world = body.position()
        return self.camera.world_to_screen(world)

    def select_body_at(self, screen_pos):
        closest = None
        closest_dist2 = float('inf')
        for body in self.bodies + self.moons:
            world = body.position()
            screen_body = self.camera.world_to_screen(world)
            radius = body.radius * self.camera.zoom
            dx = screen_body[0] - screen_pos[0]
            dy = screen_body[1] - screen_pos[1]
            dist2 = dx*dx + dy*dy
            if dist2 <= radius*radius and dist2 < closest_dist2:
                closest = body
                closest_dist2 = dist2
        self.selected_body = closest
        return closest

    def follow_body(self, body):
        self.camera.set_follow_target(body)

    def unfollow_body(self):
        self.camera.clear_follow()

    def get_state(self):
        state = []
        for body in self.bodies + self.moons:
            pos = body.position()
            state.append({
                'name': body.name,
                'x': pos[0],
                'y': pos[1],
                'z': pos[2],
                'radius': body.radius,
                'rotation_angle': body.spin_angle,
            })
        # telemetry
        state.append({
            'name': 'Telemetry',
            'x': 0.0,
            'y': 0.0,
            'z': 0.0,
            'radius': 0.0,
            'cpu_cores': os.cpu_count(),
            'physics_tick_ms': self.last_tick_ms,
        })
        return state

    def __del__(self):
        try:
            self.pool.close()
            self.pool.join()
        except Exception:
            pass

# Expose classes for import
__all__ = ['Simulation', 'CelestialBody', 'SUN_RADIUS', 'Camera']
