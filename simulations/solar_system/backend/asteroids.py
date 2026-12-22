"""
Main-asteroid-belt generation and orbit state.

Each asteroid rides a 3D Keplerian orbit (fixed longitude of perihelion,
constant inclination) with deterministic, seed-stable per-body parameters.
The server owns the state; the browser only renders what arrives in
/solar-system/state.
"""

import math

from simulations.solar_system.backend.models import ASTEROID_BELT

_TWO_PI = 2.0 * math.pi


def _solve_kepler(mean_anomaly, eccentricity, epsilon=1e-8, max_iterations=20):
    """Solve M = E - e*sin(E) for the eccentric anomaly with Newton iterations."""
    mean_anomaly = math.fmod(mean_anomaly, _TWO_PI)
    if mean_anomaly < 0.0:
        mean_anomaly += _TWO_PI
    eccentric = mean_anomaly if eccentricity < 0.8 else math.pi
    for _ in range(max_iterations):
        delta = (eccentric - eccentricity * math.sin(eccentric) - mean_anomaly) / (1.0 - eccentricity * math.cos(eccentric))
        eccentric -= delta
        if abs(delta) < epsilon:
            break
    return eccentric


def _lcg_state(seed):
    state = int(seed) & 0x7FFFFFFF

    def rand():
        nonlocal state
        state = (state * 1103515245 + 12345) % (2 ** 31)
        return state / float(2 ** 31)

    return rand


class AsteroidBelt:
    """Deterministic, seed-stable main-belt asteroid population."""

    def __init__(self, config=None):
        self.config = dict(config or ASTEROID_BELT)
        self.count = int(self.config['count'])
        self._build()

    def _build(self):
        seed = int(self.config.get('seed', 42))
        rand = _lcg_state(seed)

        semi_min = float(self.config['semi_major_min'])
        semi_max = float(self.config['semi_major_max'])
        ecc_max = float(self.config['eccentricity_max'])
        inc_max = math.radians(float(self.config['inclination_max_deg']))
        min_size = float(self.config['min_size'])
        max_size = float(self.config['max_size'])
        reference_axis = float(self.config.get('reference_axis', 149.6e6))
        reference_velocity = float(self.config.get('reference_velocity', 29.8))

        self.semi_major_axis = []
        self.eccentricity = []
        self.inclination = []
        self.size = []
        self.angular_velocity = []
        initial_phase = []

        for _ in range(self.count):
            a = semi_min + (semi_max - semi_min) * rand()
            e = ecc_max * rand()
            inc = inc_max * rand()
            size = min_size + (max_size - min_size) * rand()
            phase = _TWO_PI * rand()
            # Keplerian toy scale: shorter orbits move faster.
            n = reference_velocity * (reference_axis / a) ** 1.5
            self.semi_major_axis.append(a)
            self.eccentricity.append(e)
            self.inclination.append(inc)
            self.size.append(size)
            self.angular_velocity.append(n)
            initial_phase.append(phase)

        self._initial_phase = initial_phase
        self.phase = list(initial_phase)

    def advance(self, dt):
        """Advance the whole belt by elapsed time in simulated seconds."""
        if dt <= 0.0:
            return
        for i in range(self.count):
            self.phase[i] = (self.phase[i] + self.angular_velocity[i] * dt) % _TWO_PI

    def reset(self):
        """Restore the belt to its initial deterministic configuration."""
        self.phase = list(self._initial_phase)

    def positions(self):
        """Return absolute positions as a flat list [x, y, z, ...]."""
        result = [0.0] * (3 * self.count)
        for i in range(self.count):
            a = self.semi_major_axis[i]
            e = self.eccentricity[i]
            inc = self.inclination[i]
            eccentric = _solve_kepler(self.phase[i], e)
            x = a * (math.cos(eccentric) - e)
            y = a * math.sqrt(1.0 - e * e) * math.sin(eccentric)
            # Orbit plane tilted by inclination about the x-axis: the
            # ecliptic plane is y=0 (x/z plane); the transverse direction
            # stays mostly in the ecliptic with elevation proportional to sin(inc).
            result[3 * i] = x
            result[3 * i + 1] = y * math.sin(inc)
            result[3 * i + 2] = y * math.cos(inc)
        return result

    def to_state(self):
        return {
            'count': self.count,
            'positions': self.positions(),
            'sizes': [float(size) for size in self.size],
        }
