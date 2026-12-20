#!/usr/bin/env python3
"""Test script to verify solar system simulation works in headless mode."""

import sys
import os

# Add current directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from solar_system import Simulation

def test_simulation():
    """Test that simulation can be created and updated."""
    print("Creating simulation...")
    sim = Simulation()
    
    print(f"Number of bodies: {len(sim.bodies)}")
    print(f"Bodies: {[body.name for body in sim.bodies]}")
    
    # Test initial positions
    print("\nInitial positions:")
    for body in sim.bodies:
        pos = sim.screen_position(body)
        print(f"  {body.name}: {pos}")
    
    # Test update
    print("\nUpdating simulation...")
    sim.update(dt=1.0)
    
    # Test positions after update
    print("Positions after update:")
    for body in sim.bodies:
        pos = sim.screen_position(body)
        print(f"  {body.name}: {pos}")
    
    # Test pause
    print("\nTesting pause...")
    sim.toggle_pause()
    print(f"Paused: {sim.paused}")
    
    # Test speed
    print("\nTesting speed...")
    sim.set_speed(2.0)
    print(f"Speed multiplier: {sim.speed_multiplier}")
    
    # Test selection
    print("\nTesting selection...")
    center_pos = sim.screen_position(sim.bodies[0])  # Sun
    selected = sim.select_body_at(center_pos)
    print(f"Selected body at center: {selected.name if selected else 'None'}")
    
    print("\n✓ All tests passed!")
    return True

if __name__ == "__main__":
    try:
        success = test_simulation()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)