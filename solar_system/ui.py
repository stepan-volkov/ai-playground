# User interface elements for the solar system simulation.

import pygame

from .models import Simulation

# Placeholder functions for HUD and inspection card.
# These can be expanded for a full UI but are not used in the current tests.

def draw_hud(surface, simulation):
    """Render a simple HUD overlay showing zoom level and selected body."""
    font = pygame.font.SysFont("Arial", 14)
    zoom_text = "Zoom: %.2f x" % simulation.camera.zoom
    zoom_surf = font.render(zoom_text, True, (255, 255, 255))
    surface.blit(zoom_surf, (10, 10))
    if simulation.selected_body:
        name_text = "Selected: %s" % simulation.selected_body.name
        name_surf = font.render(name_text, True, (255, 255, 255))
        surface.blit(name_surf, (10, 30))
