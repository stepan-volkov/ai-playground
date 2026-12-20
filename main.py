# Main entry point for the solar system simulation.

import sys
import time
import threading

import pygame

from solar_system.models import Simulation
from solar_system.renderer import draw_starfield, draw_body, draw_selection, _draw_glowing_sun, draw_orbital_trail
from solar_system.ui import draw_hud
from server import start_server

# Helper to draw orbit paths for planets and moons

def draw_orbit(surface, body, camera):
    """Draw a circular orbit path for a celestial body.

    For planets, the orbit is centered on the Sun (world origin).
    For moons, it is centered on the parent planet.
    """
    if hasattr(body, "parent") and body.parent is not None:
        center_world = body.parent.position()
    else:
        center_world = (0.0, 0.0)
    center_screen = camera.world_to_screen(center_world)
    radius = int(body.semi_major_axis)
    pygame.draw.circle(surface, (80, 80, 80), center_screen, radius, 1)

# Helper to determine if a body is in front of the Sun from the camera's view

def is_in_front(body, camera):
    """Return True if *body* is on the visible side of the Sun.

    The camera offset vector is used as the viewing direction.  If the
    offset is zero (camera centered on the Sun), all bodies are
    considered visible.
    """
    offset = camera.offset
    if offset == (0.0, 0.0):
        return True
    cam_dir = (-offset[0], -offset[1])
    pos = body.position()
    dot = pos[0] * cam_dir[0] + pos[1] * cam_dir[1]
    return dot >= 0


# Constants for the main loop
FPS = 60
WINDOW_SIZE = (800, 600)


def main():
    pygame.init()
    screen = pygame.display.set_mode(WINDOW_SIZE)
    pygame.display.set_caption("Solar System Simulation V2")

    clock = pygame.time.Clock()
    sim = Simulation()
    sim_time_accum = 0.0

    # Start HTTP monitoring server in background
    threading.Thread(target=start_server, args=(sim, '0.0.0.0', 8000), daemon=True).start()

    # Input state
    dragging = False
    last_mouse_pos = None

    running = True
    while running:
        dt = clock.tick(FPS) / 1000.0  # delta time in seconds
        # Accumulate simulation time to step in discrete 1.0‑second increments
        sim_time_accum += dt
        while sim_time_accum >= 1.0:
            sim.update(1.0)
            sim_time_accum -= 1.0

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1:  # left click
                    pos = pygame.mouse.get_pos()
                    sim.select_body_at(pos)
                elif event.button == 3:  # right click start pan
                    dragging = True
                    last_mouse_pos = pygame.mouse.get_pos()
                elif event.button == 4:  # wheel up
                    sim.camera.adjust_zoom(1.1, pygame.mouse.get_pos())
                elif event.button == 5:  # wheel down
                    sim.camera.adjust_zoom(0.9, pygame.mouse.get_pos())
            elif event.type == pygame.MOUSEBUTTONUP:
                if event.button == 3:
                    dragging = False
            elif event.type == pygame.MOUSEMOTION and dragging:
                mx, my = pygame.mouse.get_pos()
                lx, ly = last_mouse_pos
                dx, dy = mx - lx, my - ly
                sim.camera.pan(dx, dy)
                last_mouse_pos = (mx, my)
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_SPACE:
                    sim.toggle_pause()
                elif event.key == pygame.K_r:
                    sim.camera.reset()
                elif event.key == pygame.K_f:
                    if sim.selected_body:
                        sim.follow_body(sim.selected_body)
                    else:
                        sim.unfollow_body()
                elif event.key == pygame.K_a:
                    # Example: change speed with keys
                    if sim.speed_multiplier < 10.0:
                        sim.set_speed(sim.speed_multiplier * 2)
                elif event.key == pygame.K_s:
                    if sim.speed_multiplier > 0.1:
                        sim.set_speed(sim.speed_multiplier / 2)

        # Update simulation
        sim.update(dt)

        # Render
        screen.fill((0, 0, 0))
        draw_starfield(screen)
        _draw_glowing_sun(screen)

        # Draw orbits
        # Draw circular orbits
        for body in sim.bodies[1:]:  # skip Sun
            draw_orbit(screen, body, sim.camera)
        for moon in sim.moons:
            draw_orbit(screen, moon, sim.camera)
        # Draw bodies, respecting occlusion
        for body in sim.bodies:
            if is_in_front(body, sim.camera):
                pos = sim.screen_position(body)
                draw_body(screen, body, pos)
        for moon in sim.moons:
            if is_in_front(moon, sim.camera):
                pos = sim.screen_position(moon)
                draw_body(screen, moon, pos)

        # Draw selection highlight
        if sim.selected_body:
            pos = sim.screen_position(sim.selected_body)
            draw_selection(screen, sim.selected_body, pos)

        # HUD
        draw_hud(screen, sim)

        pygame.display.flip()

    pygame.quit()

if __name__ == "__main__":
    main()
