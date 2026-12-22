"""Arena presets for the ragdoll simulation.

Three selectable presets, each a self-contained list of physical obstacles:

- 'staircase-ramp': a 3-step staircase, an angled ramp downhill, and an
  elevated launch platform (static OBBs with configurable friction/restitution).
- 'wall-gauntlet': three breakable brick walls (multi-segment panels with a
  structural impact-force threshold) plus a staircase for variety.
- 'pendulum-course': two motorized rotating spinners (kinematic beams), an
  elevated high-restitution launch pad, and a stack of dynamic crates.

The physics engine consumes the dicts returned here; nothing here mutates
state directly. A fresh call returns fully-independent copies so tests and
repeated resets never share mutable obstacles.
"""

import math

ARENA_ORDER = ['staircase-ramp', 'wall-gauntlet', 'pendulum-course']

ARENA_PRESETS = {
    'staircase-ramp': {
        'name': 'staircase-ramp',
        'label': 'Staircase & Ramp',
        'description': 'Slide down a stepped staircase and tumble off a steep ramp.',
        'extent': 27.0,
        'obbs': [
            # Staircase steps (ascending)
            {'x': 6.9, 'y': 0.35, 'w': 1.6, 'h': 0.70, 'angle_deg': 0.0, 'friction': 0.85, 'restitution': 0.25},
            {'x': 8.6, 'y': 0.70, 'w': 1.6, 'h': 1.40, 'angle_deg': 0.0, 'friction': 0.85, 'restitution': 0.25},
            {'x': 10.3, 'y': 1.05, 'w': 1.6, 'h': 2.10, 'angle_deg': 0.0, 'friction': 0.85, 'restitution': 0.25},
            # Downhill ramp (descends toward the right)
            {'x': 15.4, 'y': 0.80, 'w': 6.4, 'h': 0.26, 'angle_deg': -13.0, 'friction': 0.45, 'restitution': 0.45},
            # Elevated platform (launch-pad style bounce)
            {'x': 23.0, 'y': 0.75, 'w': 4.0, 'h': 0.30, 'angle_deg': 0.0, 'friction': 0.60, 'restitution': 0.55},
        ],
        'spinner': None,
        'props': [],
        'walls': [],
    },
    'wall-gauntlet': {
        'name': 'wall-gauntlet',
        'label': 'Breakable Wall Gauntlet',
        'description': 'A run of three brick barriers that fracture on impact.',
        'extent': 25.5,
        'obbs': [
            {'x': 5.6, 'y': 0.70, 'w': 1.6, 'h': 1.40, 'angle_deg': 0.0, 'friction': 0.80, 'restitution': 0.20},
        ],
        'spinner': None,
        'props': [
            {'type': 'barrel', 'x': 7.6, 'y': 0.35, 'radius': 0.35, 'mass': 4.5,
             'friction': 0.55, 'restitution': 0.55, 'angle_deg': 0.0, 'angle_dir': 1.0},
        ],
        'walls': [
            {'x': 11.6, 'y': 0.0, 'width': 2.4, 'height': 1.7, 'cols': 3, 'rows': 2,
             'threshold': 5.5, 'material': 'brick'},
            {'x': 17.2, 'y': 0.0, 'width': 2.4, 'height': 1.7, 'cols': 3, 'rows': 2,
             'threshold': 5.5, 'material': 'brick'},
            {'x': 22.8, 'y': 0.0, 'width': 2.4, 'height': 1.7, 'cols': 3, 'rows': 2,
             'threshold': 5.5, 'material': 'brick'},
        ],
    },
    'pendulum-course': {
        'name': 'pendulum-course',
        'label': 'Spinning Pendulum Course',
        'description': 'Two motorized spinners plus an elevated bounce pad and crates.',
        'extent': 28.0,
        'obbs': [
            {'x': 27.2, 'y': 0.90, 'w': 4.4, 'h': 0.28, 'angle_deg': 0.0, 'friction': 0.60, 'restitution': 0.70},
            {'x': 8.7, 'y': 0.65, 'w': 3.2, 'h': 0.26, 'angle_deg': 18.0, 'friction': 0.55, 'restitution': 0.40},
        ],
        'spinner': [
            {'pivot_x': 13.2, 'pivot_y': 2.9, 'length': 2.3, 'radius': 0.13,
             'omega': 2.6, 'angle': 0.80, 'gravity': 0.0},
            {'pivot_x': 19.6, 'pivot_y': 3.1, 'length': 2.5, 'radius': 0.13,
             'omega': -2.2, 'angle': 2.30, 'gravity': 0.0},
        ],
        'props': [
            {'type': 'crate', 'x': 9.2, 'y': 0.50, 'w': 1.0, 'h': 1.0, 'mass': 6.0,
             'friction': 0.80, 'restitution': 0.25, 'angle_deg': -12.0, 'angle_dir': 1.0},
            {'type': 'crate', 'x': 10.4, 'y': 0.45, 'w': 0.9, 'h': 0.9, 'mass': 5.0,
             'friction': 0.80, 'restitution': 0.25, 'angle_deg': 18.0, 'angle_dir': -1.0},
            {'type': 'barrel', 'x': 11.4, 'y': 0.35, 'radius': 0.35, 'mass': 4.5,
             'friction': 0.55, 'restitution': 0.55, 'angle_deg': 0.0, 'angle_dir': 1.0},
        ],
        'walls': [],
    },
}

# Debris shards spawned when a wall panel fractures. These are purely
# visual—each shard carries gravity, a fling velocity, a rotation, and a
# fade-out lifetime.
DEBRIS_SHARD_COUNT = 6
DEBRIS_LIFE_SECONDS = 8.0
DEBRIS_COLORS = {
    'brick': ['#B5654A', '#D08361', '#8E4E3A', '#C0674C', '#E0A276', '#A0522D'],
    'glass': ['#7DD3FC', '#BAE6FD', '#38BDF8', '#E0F2FE', '#6EC1E4', '#93C5FD'],
}


def get_arena_names():
    """Return the ordered list of selectable arena names."""
    return list(ARENA_ORDER)


def get_arena_names_with_labels():
    """Return (name, label) tuples for the arena selector."""
    return [(name, ARENA_PRESETS[name]['label']) for name in ARENA_ORDER]


def get_arena(name):
    """Return a fresh, independent copy of the arena definition.

    Raises KeyError for unknown arena names (callers validate first).
    """
    if name not in ARENA_PRESETS:
        raise KeyError(name)
    source = ARENA_PRESETS[name]
    arena = {
        'name': source['name'],
        'label': source['label'],
        'description': source['description'],
        'extent': source['extent'],
        'obbs': [dict(o) for o in source['obbs']],
        'spinner': [dict(s) for s in source['spinner']] if source['spinner'] else [],
        'props': [dict(p) for p in source['props']],
        'walls': [],
    }
    for wall in source['walls']:
        wall_copy = dict(wall)
        wall_copy['panels_remaining'] = wall['cols'] * wall['rows']
        arena['walls'].append(wall_copy)
    return arena
