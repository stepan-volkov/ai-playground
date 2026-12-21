"""
Data models for solar system simulation.
Contains planet and moon data definitions.
"""

# Orbital parameters for planets
PLANETS = {
    'mercury': {'radius': 2440, 'distance': 57.9e6, 'velocity': 47.4, 'color': '#A5A5A5', 'normal': '#C0C0C0', 'roughness': 0.8},
    'venus': {'radius': 6052, 'distance': 108.2e6, 'velocity': 35.0, 'color': '#E3BB76', 'normal': '#D4AF37', 'roughness': 0.6},
    'earth': {'radius': 6371, 'distance': 149.6e6, 'velocity': 29.8, 'color': '#6B93D6', 'normal': '#87CEEB', 'roughness': 0.5},
    'mars': {'radius': 3390, 'distance': 227.9e6, 'velocity': 24.1, 'color': '#C1440E', 'normal': '#CD5C5C', 'roughness': 0.7},
    'jupiter': {'radius': 69911, 'distance': 778.6e6, 'velocity': 13.1, 'color': '#D8CA9D', 'normal': '#E6D5B8', 'roughness': 0.4},
    'saturn': {'radius': 58232, 'distance': 1433.5e6, 'velocity': 9.7, 'color': '#F4D03F', 'normal': '#D4AC0D', 'roughness': 0.5, 'has_rings': True, 'ring_inner': 70000, 'ring_outer': 140000},
    'uranus': {'radius': 25362, 'distance': 2872.5e6, 'velocity': 6.8, 'color': '#7FFFD4', 'normal': '#87CEFA', 'roughness': 0.5},
    'neptune': {'radius': 24622, 'distance': 4495.1e6, 'velocity': 5.4, 'color': '#4169E1', 'normal': '#4682B4', 'roughness': 0.5}
}

# Orbital parameters for moons
MOONS = {
    'mercury': [],
    'venus': [],
    'earth': {'moon': {'radius': 1737, 'distance': 384400, 'velocity': 1.02, 'color': '#DDDDDD', 'normal': '#E8E8E8', 'roughness': 0.9}},
    'mars': {'phobos': {'radius': 11, 'distance': 9376, 'velocity': 2.14, 'color': '#8B4513', 'normal': '#A0522D', 'roughness': 0.8},
              'deimos': {'radius': 6, 'distance': 23463, 'velocity': 1.77, 'color': '#654321', 'normal': '#8B4513', 'roughness': 0.8}},
    'jupiter': {'io': {'radius': 1821, 'distance': 421700, 'velocity': 10.5, 'color': '#FFD700', 'normal': '#FFA500', 'roughness': 0.6},
                'europa': {'radius': 1560, 'distance': 671034, 'velocity': 8.3, 'color': '#F0E68C', 'normal': '#FFFFE0', 'roughness': 0.7},
                'ganymede': {'radius': 2634, 'distance': 1070412, 'velocity': 7.1, 'color': '#C0C0C0', 'normal': '#D3D3D3', 'roughness': 0.6},
                'callisto': {'radius': 2410, 'distance': 1882709, 'velocity': 6.2, 'color': '#696969', 'normal': '#808080', 'roughness': 0.7}},
    'saturn': {'titan': {'radius': 2575, 'distance': 1221870, 'velocity': 5.6, 'color': '#D2691E', 'normal': '#CD853F', 'roughness': 0.6}},
    'uranus': {'miranda': {'radius': 235, 'distance': 129120, 'velocity': 10.5, 'color': '#F0F8FF', 'normal': '#FFFFFF', 'roughness': 0.7},
               'ariel': {'radius': 578, 'distance': 191032, 'velocity': 9.1, 'color': '#E0FFFF', 'normal': '#F0FFFF', 'roughness': 0.6},
               'umbriel': {'radius': 584, 'distance': 266300, 'velocity': 8.5, 'color': '#778899', 'normal': '#99AABB', 'roughness': 0.7},
               'titania': {'radius': 788, 'distance': 436000, 'velocity': 7.6, 'color': '#B0E0E6', 'normal': '#CAF0F5', 'roughness': 0.6},
               'obelia': {'radius': 584, 'distance': 583520, 'velocity': 6.8, 'color': '#87CEEB', 'normal': '#B0E0E6', 'roughness': 0.7}},
    'neptune': {'trisaga': {'radius': 320, 'distance': 354990, 'velocity': 8.7, 'color': '#E0FFFF', 'normal': '#F0FFFF', 'roughness': 0.7},
                'proteus': {'radius': 420, 'distance': 500090, 'velocity': 7.5, 'color': '#708090', 'normal': '#808080', 'roughness': 0.7},
                'nereid': {'radius': 170, 'distance': 5010000, 'velocity': 4.5, 'color': '#C0C0C0', 'normal': '#D3D3D3', 'roughness': 0.7}}
}

# Sun parameters
SUN = {
    'radius': 696000,
    'color': '#FFFFF0',
    'normal': '#FFFFFF',
    'roughness': 0.3
}
