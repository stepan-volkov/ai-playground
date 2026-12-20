from .physics_new import Simulation, CelestialBody, SUN_RADIUS, Camera

# Re-export for backward compatibility
Moon = CelestialBody
__all__ = ["Simulation", "CelestialBody", "Moon", "SUN_RADIUS", "Camera"]
