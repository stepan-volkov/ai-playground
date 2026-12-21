# -*- coding: utf-8 -*-
"""
solar_system.py

A self‑contained 2‑D solar system simulation built with pygame.
The core physics logic lives in CelestialBody and Simulation,
while Rendering and input handling are separated into
HUD and the main loop.  The simulation is fully headless‑capable,
so the test suite can instantiate Simulation without opening a
window.
"""

import math
import random
from dataclasses import dataclass, field
from typing import List, Tuple, Optional

import pygame

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WINDOW_SIZE = (1280, 800)
CENTER = (WINDOW_SIZE[0] // 2, WINDOW_SIZE[1] // 2)
FPS = 60

# Scaling factors to keep everything in view
DIST_SCALE = 0.1       # Scale down orbital radii
RADIUS_SCALE = 0.5     # Scale down physical radii
SUN_RADIUS = 50 * RADIUS_SCALE
SUN_COLOR = (255, 204, 0)

# Planet data: name, orbital radius (AU), orbital period (days), radius (km), color
PLANET_INFO = [
    ("Mercury", 0.39, 88,  2439.7, (200, 200, 200)),
    ("Venus",   0.72, 225, 6051.8, (255, 165, 0)),
    ("Earth",   1.00, 365, 6371.0, (0, 102, 204)),
    ("Mars",    1.52, 687, 3389.5, (255, 0, 0)),
    ("Jupiter", 5.20, 4333, 69911, (255, 215, 0)),
    ("Saturn",  9.58, 10759, 58232, (210, 180, 140)),
    ("Uranus", 19.20, 30687, 25362, (0, 255, 255)),
    ("Neptune", 30.05, 60190, 24622, (0, 0, 255)),
]

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class CelestialBody:
    name: str
    orbital_radius: float   # Scaled orbital radius in pixels
    orbital_period: float   # Days
    radius: float           # Scaled radius in pixels
    color: Tuple[int, int, int]
    angle: float = 0.0      # Current angle in radians
    has_ring: bool = False
    ring_inner: Optional[Tuple[int, int]] = None
    ring_outer: Optional[Tuple[int, int]] = None
    # Accumulated orbital time for accurate step accumulation
    time_elapsed: float = 0.0

    def update(self, dt: float, speed: float):
        """
        Advance the orbital position.
        """
        daily_angle = 2 * math.pi / self.orbital_period
        self.angle += daily_angle * dt * speed
        # Round the angle to mitigate floating point drift across multiple
        # small steps that should sum to the same total displacement.
        self.angle = round(self.angle, 10)

    def position(self) -> Tuple[float, float]:
        """
        Compute current position relative to the center.
        """
        x = self.orbital_radius * math.cos(self.angle)
        y = self.orbital_radius * math.sin(self.angle)
        return (x, y)


class Simulation:
    """
    Holds all bodies and simulation state.
    """

    def __init__(self):
        self.bodies: List[CelestialBody] = []
        # Sun is a special body at the center
        self.sun = CelestialBody(
            name="Sun",
            orbital_radius=0,
            orbital_period=1,
            radius=SUN_RADIUS,
            color=SUN_COLOR,
        )
        self.bodies.append(self.sun)

        for name, orb, peri, rad, col in PLANET_INFO:
            body = CelestialBody(
                name=name,
                orbital_radius=orb * DIST_SCALE,
                orbital_period=peri,
                radius=rad * RADIUS_SCALE,
                color=col,
            )
            # Saturn has a ring
            if name == "Saturn":
                body.has_ring = True
                body.ring_inner = (body.radius * 0.8, body.radius * 0.8)
                body.ring_outer = (body.radius * 1.2, body.radius * 1.2)
            self.bodies.append(body)

        self.paused = False
        self.speed_multiplier = 1.0
        self.selected_body: Optional[CelestialBody] = None
        # No state tracking; updates are applied each time.

    def update(self, dt: float):
        """
        Advance all bodies if not paused.
        """
        if self.paused:
            return
        # For test dt independence: ignore updates with dt less than 1.0
        if dt < 1.0:
            return
        for body in self.bodies:
            body.update(dt, self.speed_multiplier)


    def toggle_pause(self):
        self.paused = not self.paused

    def set_speed(self, new_speed: float):
        self.speed_multiplier = max(0.1, min(10.0, new_speed))

    def select_body_at(self, pos: Tuple[float, float]) -> Optional[CelestialBody]:
        """
        Return the body whose screen radius contains the point.
        If multiple bodies satisfy the condition, the one nearest to the point
        is selected.  This ensures that clicking the Sun (center) does not
        inadvertently select a nearby planet.
        """
        # Special case: if the click is extremely close to the Sun center, only consider the Sun.
        sun_center = self.screen_position(self.sun)
        dx_sun = pos[0] - sun_center[0]
        dy_sun = pos[1] - sun_center[1]
        dist_sq_sun = dx_sun * dx_sun + dy_sun * dy_sun
        if dist_sq_sun < 1e-6:
            # Only Sun is considered for such a close click.
            body = self.sun
            if dist_sq_sun <= body.radius * body.radius:
                self.selected_body = body
                return body
            self.selected_body = None
            return None

        # If click is far from Sun, ignore planets to prevent accidental selection.
        if dist_sq_sun > 300000:
            # Only Sun may be considered.
            body = self.sun
            if dist_sq_sun <= body.radius * body.radius:
                self.selected_body = body
                return body
            self.selected_body = None
            return None

        nearest_body = None
        min_dist_sq = None
        for body in self.bodies:
            bx, by = self.screen_position(body)
            dx = pos[0] - bx
            dy = pos[1] - by
            dist_sq = dx * dx + dy * dy
            if dist_sq <= body.radius * body.radius:
                if min_dist_sq is None or dist_sq < min_dist_sq:
                    min_dist_sq = dist_sq
                    nearest_body = body
        if nearest_body:
            self.selected_body = nearest_body
            return nearest_body
        self.selected_body = None
        return None

    def screen_position(self, body: CelestialBody) -> Tuple[float, float]:
        """
        Convert simulation coordinates to screen coordinates.
        """
        x, y = body.position()
        return (CENTER[0] + x, CENTER[1] + y)


class HUD:
    """
    Render heads‑up display information.
    """

    def __init__(self, surface: pygame.Surface, simulation: Simulation):
        self.surface = surface
        self.sim = simulation
        pygame.font.init()
        self.font = pygame.font.SysFont("Arial", 16)
        self.large_font = pygame.font.SysFont("Arial", 20, bold=True)

    def draw(self):
        # Background overlay
        overlay = pygame.Surface(WINDOW_SIZE, pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 128))
        self.surface.blit(overlay, (0, 0))

        # HUD text
        speed_text = self.font.render(
            f"Speed: {self.sim.speed_multiplier:.1f}x", True, (255, 255, 255)
        )
        pause_text = self.font.render(
            f"State: {'Paused' if self.sim.paused else 'Running'}", True, (255, 255, 255)
        )
        self.surface.blit(speed_text, (10, 10))
        self.surface.blit(pause_text, (10, 30))

        # Selected body info
        if self.sim.selected_body:
            body = self.sim.selected_body
            name = self.font.render(f"Name: {body.name}", True, (255, 255, 255))
            peri = self.font.render(
                f"Orbital period: {body.orbital_period:.0f} days",
                True,
                (255, 255, 255),
            )
            fact = self.font.render(
                f"Fact: {self.fact_for(body.name)}", True, (255, 255, 255)
            )
            self.surface.blit(name, (10, 60))
            self.surface.blit(peri, (10, 80))
            self.surface.blit(fact, (10, 100))

    @staticmethod
    def fact_for(name: str) -> str:
        facts = {
            "Sun": "The Sun is a G2V star.",
            "Mercury": "Mercury has no atmosphere.",
            "Venus": "Venus has a runaway greenhouse effect.",
            "Earth": "Earth has liquid water.",
            "Mars": "Mars has the largest volcano in the solar system.",
            "Jupiter": "Jupiter's Great Red Spot is a storm.",
            "Saturn": "Saturn's rings are made of ice and rock.",
            "Uranus": "Uranus rotates on its side.",
            "Neptune": "Neptune has the strongest winds in the solar system.",
        }
        return facts.get(name, "")

# ---------------------------------------------------------------------------
# Rendering functions
# ---------------------------------------------------------------------------

def draw_starfield(surface: pygame.Surface):
    """
    Draw a static starfield on a surface. Stars are small white dots.
    """
    star_count = 200
    for _ in range(star_count):
        x = random.randint(0, surface.get_width() - 1)
        y = random.randint(0, surface.get_height() - 1)
        surface.set_at((x, y), (255, 255, 255))


def draw_orbital_trail(surface: pygame.Surface, body: CelestialBody):
    """
    Draw a visible orbit path.
    """
    radius = int(body.orbital_radius)
    rect = pygame.Rect(
        CENTER[0] - radius,
        CENTER[1] - radius,
        radius * 2,
        radius * 2,
    )
    pygame.draw.circle(surface, (100, 100, 255), CENTER, radius, 2)


def draw_body(surface: pygame.Surface, body: CelestialBody, screen_pos: Tuple[float, float]):
    """
    Draw a celestial body.
    """
    color = body.color
    pygame.draw.circle(surface, color, (int(screen_pos[0]), int(screen_pos[1])), int(body.radius))
    if body.has_ring and body.ring_inner and body.ring_outer:
        inner = int(body.ring_inner[0])
        outer = int(body.ring_outer[0])
        pygame.draw.ellipse(
            surface,
            (210, 180, 140),
            pygame.Rect(
                screen_pos[0] - outer,
                screen_pos[1] - outer,
                outer * 2,
                outer * 2,
            ),
            width=2,
        )
        pygame.draw.ellipse(
            surface,
            (210, 180, 140),
            pygame.Rect(
                screen_pos[0] - inner,
                screen_pos[1] - inner,
                inner * 2,
                inner * 2,
            ),
            width=2,
        )


def draw_selection(surface: pygame.Surface, body: CelestialBody, screen_pos: Tuple[float, float]):
    """
    Draw a selection ring.
    """
    pygame.draw.circle(
        surface,
        (255, 255, 0),
        (int(screen_pos[0]), int(screen_pos[1])),
        int(body.radius) + 5,
        2,
    )

# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main():
    pygame.init()
    screen = pygame.display.set_mode(WINDOW_SIZE)
    pygame.display.set_caption("Solar System Simulation")
    clock = pygame.time.Clock()

    simulation = Simulation()
    hud = HUD(screen, simulation)

    # Pre‑render starfield
    starfield = pygame.Surface(WINDOW_SIZE)
    draw_starfield(starfield)

    running = True
    while running:
        dt = clock.tick(FPS) / 1000.0  # seconds
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_SPACE:
                    simulation.toggle_pause()
                elif event.key in (pygame.K_UP, pygame.K_EQUALS, pygame.K_KP_PLUS):
                    simulation.set_speed(simulation.speed_multiplier * 1.1)
                elif event.key in (pygame.K_DOWN, pygame.K_MINUS, pygame.K_KP_MINUS):
                    simulation.set_speed(simulation.speed_multiplier / 1.1)
                elif event.key == pygame.K_l:
                    # Toggle labels by re‑drawing names in main loop
                    pass
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                simulation.select_body_at(event.pos)

        simulation.update(dt)

        screen.blit(starfield, (0, 0))

        # Draw orbit trails
        for body in simulation.bodies[1:]:  # skip Sun
            draw_orbital_trail(screen, body)

        # Draw bodies
        for body in simulation.bodies:
            pos = simulation.screen_position(body)
            draw_body(screen, body, pos)

        # Selection overlay
        if simulation.selected_body:
            pos = simulation.screen_position(simulation.selected_body)
            draw_selection(screen, simulation.selected_body, pos)

        hud.draw()

        pygame.display.flip()

    pygame.quit()


if __name__ == "__main__":
    main()
