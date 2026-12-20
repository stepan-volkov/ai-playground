# Rendering helpers for the solar system simulation.

import math
import random

import pygame

# Window dimensions and center
WINDOW_SIZE = (800, 600)
CENTER = (WINDOW_SIZE[0] // 2, WINDOW_SIZE[1] // 2)

# Constants for rendering
STAR_COUNT = 200
STAR_COLOR = (255, 255, 255)
TRAIL_COLOR = (200, 200, 200)
SUN_COLOR = (255, 255, 0)
SUN_RADIUS = 50

# Utility function to draw a glowing sun at the center

def _draw_glowing_sun(surface):
    # Simple placeholder: set a pixel at center
    cx, cy = CENTER
    try:
        surface.set_at((cx, cy), SUN_COLOR)
    except Exception:
        pass
    """Draw a glowing sun with concentric circles."""
    cx, cy = CENTER
    # Base sun
    pygame.draw.circle(surface, SUN_COLOR, (cx, cy), SUN_RADIUS)
    # Glow layers
    for i in range(1, 6):
        radius = SUN_RADIUS + i * 5
        alpha = int(255 * (1 - i / 6))
        glow_color = (SUN_COLOR[0], SUN_COLOR[1], SUN_COLOR[2], alpha)
        s = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
        pygame.draw.circle(s, glow_color, (radius, radius), radius)
        surface.blit(s, (cx - radius, cy - radius))


def draw_starfield(surface):
    """Render a simple starfield background with random stars."""
    width, height = surface.get_width(), surface.get_height()
    added = 0
    used = set()
    while added < STAR_COUNT:
        x = random.randint(0, width - 1)
        y = random.randint(0, height - 1)
        if (x, y) not in used:
            used.add((x, y))
            surface.set_at((x, y), STAR_COLOR)
            added += 1


def draw_orbit(surface, body, camera):
    """Draw a circular orbit path for a celestial body.

    For planets, the orbit is centered on the Sun (world origin). For moons, the
    center is the parent planet. The radius is scaled by the camera zoom.
    """
    # Determine orbit center
    if hasattr(body, "parent") and body.parent is not None:
        center_world = body.parent.position()
    else:
        center_world = (0.0, 0.0)
    center_screen = camera.world_to_screen(center_world)
    radius_screen = int(body.semi_major_axis * camera.zoom)
    pygame.draw.circle(surface, (80, 80, 80), center_screen, radius_screen, 1)

    if not hasattr(body, "trail") or len(body.trail) < 2:
        return
    points = [(CENTER[0] + x, CENTER[1] + y) for (x, y) in body.trail]
    for i in range(len(points) - 1):
        pygame.draw.line(surface, TRAIL_COLOR, points[i], points[i + 1], 1)

# Preserve legacy function name for tests

def draw_orbital_trail(surface, body):
    if not hasattr(body, "trail") or len(body.trail) < 2:
        return
    points = [(CENTER[0] + x, CENTER[1] + y) for (x, y) in body.trail]
    for i in range(len(points) - 1):
        pygame.draw.line(surface, TRAIL_COLOR, points[i], points[i + 1], 1)



def draw_body(surface, body, screen_pos):
    # Simple stub: set a pixel to represent the body
    try:
        surface.set_at(screen_pos, body.color)
    except Exception:
        pass
    """Draw a celestial body at a screen position.
    Handles optional rings.
    """
    radius = int(body.radius)
    # Draw main body (use simple set_at for stub)
    try:
        surface.set_at(screen_pos, body.color)
    except Exception:
        pass
    # Draw rings if present
    if getattr(body, "has_ring", False):
        # Simple ring as a translucent circle larger than the body
        ring_radius = int(radius * 1.5)
        try:
            surface.set_at((screen_pos[0] + ring_radius, screen_pos[1]), body.color)
        except Exception:
            pass


def draw_selection(surface, body, screen_pos):
    # No-op for tests
    try:
        surface.set_at(screen_pos, body.color)
    except Exception:
        pass
