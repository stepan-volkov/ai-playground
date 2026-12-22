"""
Orbital simulation logic for the solar system.
All heavy computation runs on the Python backend server.
"""

import time
from threading import Lock

import numpy as np

from simulations.solar_system.backend.asteroids import AsteroidBelt
from simulations.solar_system.backend.models import (
    ASTEROID_BELT,
    MOONS,
    PLANETS,
    light_mode_enabled,
)

# Simulation state (authoritative, guarded by state_lock).
sim_state = {
    'sim_time': 0.0,
    'paused': False,
    'speed': 1.0,
    'dt': 1.0 / 60.0,
    'last_update': 0.0,
}
state_lock = Lock()


def _full_profiles():
    planets = {name: dict(params) for name, params in PLANETS.items()}
    moons = {parent: {moon: dict(params) for moon, params in moons.items()}
             for parent, moons in MOONS.items()}
    return planets, moons


def _light_profile():
    """The lightweight test profile: Sun + Earth + Moon + 25 asteroids."""
    planets = {'earth': dict(PLANETS['earth'])}
    moons = {'earth': {moon: dict(params) for moon, params in MOONS['earth'].items()}}
    belt = dict(ASTEROID_BELT)
    belt['count'] = belt['light_count']
    return planets, moons, belt


class OrbitalSimulation:
    """Orbital simulation: 3D positions for sun, planets, moons, and the belt."""

    def __init__(self, planets=None, moons=None, asteroid_config=None, light=None):
        if light is None:
            light = light_mode_enabled()

        if planets is None and moons is None and asteroid_config is None:
            # Fresh instance; derive everything from the requested profile.
            if light:
                planets, moons, belt = _light_profile()
                self.asteroid_belt = AsteroidBelt(belt)
            else:
                planets, moons = _full_profiles()
                self.asteroid_belt = AsteroidBelt(dict(ASTEROID_BELT))
        else:
            # Explicit overrides; derive only what was not supplied.
            full_planets, full_moons = _full_profiles()
            if planets is None:
                planets = dict(_light_profile()[0]) if light else full_planets
            if moons is None:
                moon_source = dict(_light_profile()[1]) if light else full_moons
                moons = {parent: moons_for_parent for parent, moons_for_parent in moon_source.items()
                         if parent in planets}
            if asteroid_config is None:
                asteroid_config = dict(ASTEROID_BELT)
                if light:
                    asteroid_config['count'] = asteroid_config['light_count']
            self.asteroid_belt = AsteroidBelt(asteroid_config)

        self.planets = {name: dict(params) for name, params in planets.items()}
        self.moons = {parent: {moon: dict(params) for moon, params in moons.items()}
                      for parent, moons in moons.items()}

        self.planet_angles = {name: 0.0 for name in self.planets}
        self.moon_angles = {}
        self._init_moon_angles()

    def _init_moon_angles(self):
        """Initialize moon angles for every enabled planet with moons."""
        self.moon_angles = {}
        for planet, moons in self.moons.items():
            if planet in self.planets and moons:
                self.moon_angles[planet] = {moon: 0.0 for moon in moons}

    def advance(self, dt, speed=1.0):
        """Advance orbits by dt seconds at the given speed multiplier."""
        # sim_time accumulates the same scaled delta.
        for name, params in self.planets.items():
            self.planet_angles[name] = (
                self.planet_angles[name] + params['velocity'] * speed * dt
            ) % (2 * np.pi)

        for planet, moons in self.moons.items():
            if planet not in self.planets or not moons:
                continue
            for moon_name, moon_params in moons.items():
                moon_angle = self.moon_angles.get(planet, {}).get(moon_name, 0.0)
                self.moon_angles[planet][moon_name] = (
                    moon_angle + moon_params['velocity'] * speed * dt
                ) % (2 * np.pi)

        self.asteroid_belt.advance(dt * speed)

    def update(self, dt, speed=1.0):
        """Update orbital positions (kept as alias for advance())."""
        self.advance(dt, speed)

    def reset(self):
        """Reset all angles, phases, and times to zero."""
        self.planet_angles = {name: 0.0 for name in self.planets}
        self._init_moon_angles()
        self.asteroid_belt.reset()

    def get_planet_position(self, name):
        """Get absolute planet position in 3D space (ecliptic plane, y=0)."""
        if name not in self.planets:
            return [0.0, 0.0, 0.0]
        angle = self.planet_angles[name]
        distance = self.planets[name]['distance']
        return [float(distance * np.cos(angle)), 0.0, float(distance * np.sin(angle))]

    def get_moon_position(self, planet, moon):
        """Get absolute moon position in 3D space."""
        if planet not in self.planets or moon not in self.moons.get(planet, {}):
            return [0.0, 0.0, 0.0]
        planet_pos = self.get_planet_position(planet)
        moon_angle = self.moon_angles.get(planet, {}).get(moon, 0.0)
        distance = self.moons[planet][moon]['distance']
        return [
            float(planet_pos[0] + distance * np.cos(moon_angle)),
            float(planet_pos[1]),
            float(planet_pos[2] + distance * np.sin(moon_angle)),
        ]

    def serialize_state(self):
        """Compact serializable state for the /state endpoint."""
        planets = {}
        for name, params in self.planets.items():
            entry = {
                'position': self.get_planet_position(name),
                'angle': self.planet_angles[name],
                'radius': params['radius'],
                'color': params['color'],
                'distance': params['distance'],
                'velocity': params['velocity'],
                'texture': f'planet_{name}.png',
            }
            if params.get('has_rings'):
                entry['has_rings'] = True
                entry['ring_inner'] = params.get('ring_inner')
                entry['ring_outer'] = params.get('ring_outer')
            planets[name] = entry

        moons = {}
        for planet, moon_list in self.moons.items():
            if planet not in self.planets or not moon_list:
                continue
            moons[planet] = {}
            for moon_name, moon_params in moon_list.items():
                moons[planet][moon_name] = {
                    'position': self.get_moon_position(planet, moon_name),
                    'angle': self.moon_angles.get(planet, {}).get(moon_name, 0.0),
                    'radius': moon_params['radius'],
                    'color': moon_params['color'],
                    'distance': moon_params['distance'],
                    'velocity': moon_params['velocity'],
                    'texture': f'moon_{moon_name}.png',
                }

        return {
            'sim_time': sim_state['sim_time'],
            'paused': sim_state['paused'],
            'speed': sim_state['speed'],
            'planets': planets,
            'moons': moons,
            'asteroids': self.asteroid_belt.to_state(),
        }


def simulation_loop():
    """Background loop: advances the simulation clock at ~60 Hz."""
    last_update = time.time()

    while True:
        current_time = time.time()
        dt = current_time - last_update
        last_update = current_time

        # Clamp dt so a hiccup cannot teleport the planets across their orbts.
        dt = min(max(dt, 0.0), 0.5)

        with state_lock:
            if not sim_state['paused'] and dt > 0.0:
                sim_state['sim_time'] += dt * sim_state['speed']
                sim.advance(dt, sim_state['speed'])

        time.sleep(1.0 / 60.0)


# Shared simulation instance (module-level, created once per process).
sim = OrbitalSimulation()
