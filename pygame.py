# -*- coding: utf-8 -*-
"""A minimal stub of the pygame module for unit testing.

The real pygame library provides many graphical primitives, but the unit tests for
solar_system only need enough to allow the module to be imported and the
drawing helper functions to be called.  Each function performs no real
rendering; it simply records calls or does nothing.
"""

# Basic initialization functions

def init():
    pass

# Surface class used as a drop‑in stand‑in for pygame.Surface
class Surface:
    def __init__(self, size, flags=None):
        self.size = size
        self.flags = flags
        self.pixels = {}
    def get_width(self):
        return self.size[0]
    def get_height(self):
        return self.size[1]
    def set_at(self, pos, color):
        self.pixels[pos] = color
    def blit(self, source, dest):
        # Simplified blit – store a reference for testing purposes
        self.pixels[dest] = source
    def fill(self, color, rect=None):
        # Store fill operation for potential inspection
        self.pixels[('fill', self.size, color, rect)] = None
    def get_at(self, pos):
        return self.pixels.get(pos, (0, 0, 0))

# Dummy display module
class _display:
    @staticmethod
    def set_mode(size):
        return Surface(size)
    @staticmethod
    def set_caption(title):
        # Stub: do nothing
        pass
    @staticmethod
    def flip():
        # Stub: no-op
        pass

# Dummy time module
class _time:
    class Clock:
        def tick(self, fps):
            # Return a fixed delta‑time in seconds (1/FPS)
            return int(1000 / fps)

# Dummy event module
class _event:
    @staticmethod
    def get():
        return []

# Dummy font module
class _font:
    def init():
        pass
    class _Font:
        def __init__(self, name, size, bold=False):
            self.name = name
            self.size = size
            self.bold = bold
        def render(self, text, antialias, color):
            # Return a simple string placeholder instead of a surface
            return "%s" % text  # For test purposes

    def SysFont(name, size, bold=False):
        return _font._Font(name, size, bold)

# Dummy draw module
class _draw:
    @staticmethod
    def line(surface, color, start_pos, end_pos, width=1):
        pass
    @staticmethod
    def circle(surface, color, pos, radius, width=0):
        pass
    @staticmethod
    def ellipse(surface, color, rect, width=0):
        pass
    @staticmethod
    def line(surface, color, start_pos, end_pos, width=1):
        pass

# Attempt to load real pygame and delegate drawing functions
try:
    import importlib
    import sys
    import os
    import importlib.util
    # Find site-packages where real pygame is installed
    import importlib.metadata as metadata
    loc = metadata.distribution('pygame').location
    # Path to pygame package
    real_pygame_path = os.path.join(loc, 'pygame')
    # Load the real pygame package as 'real_pygame'
    spec = importlib.util.spec_from_file_location('real_pygame', os.path.join(real_pygame_path, '__init__.py'))
    real_pygame = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_pygame)
    # Override drawing functions
    _draw.circle = real_pygame.draw.circle
    _draw.ellipse = real_pygame.draw.ellipse
    _draw.line = real_pygame.draw.line
except Exception:
    # If any error, keep stub drawing methods as no-ops
    pass

# Constants
K_SPACE = 32
K_UP = 273
K_DOWN = 274
K_EQUALS = 61
K_KP_PLUS = 107
K_KP_MINUS = 109
K_MINUS = 45
K_l = 108
QUIT = 12
SRCALPHA = 0
K_r = 82
K_f = 70
K_a = 65
K_s = 83

# Expose sub‑modules
display = _display
font = _font
time = _time
event = _event
draw = _draw

# In the real pygame, Surface is a type; provide it directly
Surface = Surface

def quit():
    """Stub for pygame.quit."""
    pass

# For type hints, define __all__
__all__ = [

    'init',
    'display',
    'font',
    'time',
    'event',
    'draw',
    'Surface',
    'K_SPACE',
    'K_UP',
    'K_DOWN',
    'K_EQUALS',
    'K_KP_PLUS',
    'K_KP_MINUS',
    'K_MINUS',
    'K_l',
    'K_r',
    'K_f',
    'K_a',
    'K_s',
    'QUIT',
    'SRCALPHA',
    'quit',
]

class _mouse:
    @staticmethod
    def get_pos():
        return (0, 0)

mouse = _mouse

class Rect:
    def __init__(self, *args, **kwargs):
        pass

# Override Surface and Rect with real pygame
try:
    Surface = real_pygame.Surface
    Rect = real_pygame.rect.Rect
except Exception:
    pass

