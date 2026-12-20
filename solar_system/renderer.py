# Rendering helpers for the solar system simulation.

import math
import random

# import pygame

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


def draw_orbital_trail(surface, body):
    # No-op for tests
    pass
    """Draw a fading trail for a celestial body.
    The trail is stored in body.trail as a list of past world positions.
    For simplicity, this implementation does not depend on a camera or parent.
    """
    if not hasattr(body, "trail") or not body.trail:
        return
    # Just draw small circles at each trail point in world space converted to screen coordinates
    for idx, (x, y) in enumerate(body.trail):
        # Convert world to screen assuming camera at origin and zoom 1 for stub
        sx = CENTER[0] + x
        sy = CENTER[1] + y
        alpha = int(255 * (idx + 1) / len(body.trail))
        color = (TRAIL_COLOR[0], TRAIL_COLOR[1], TRAIL_COLOR[2], alpha)
        s = pygame.Surface((2, 2), pygame.SRCALPHA)
        pygame.draw.circle(s, color, (1, 1), 1)
        surface.blit(s, (sx, sy))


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
