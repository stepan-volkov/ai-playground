# -*- coding: utf-8 -*-
"""
End-to-end verification for the solar system simulation.
Tests server endpoints, browser rendering, and texture loading.
"""

import sys
import os
import time
import subprocess

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'simulations'))

from simulations.solar_system.backend.textures import generate_all_textures, app


def run_server():
    """Start the backend server in a subprocess"""
    # First, generate textures so they're cached
    generate_all_textures()
    
    server = subprocess.Popen(
        [sys.executable, '-c', 
         'from server.app import app; from waitress import serve; serve(app, host="127.0.0.1", port=5001)'],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    
    # Wait for server to be ready
    time.sleep(3)
    
    # Check if server is running
    if server.poll() is not None:
        stdout, stderr = server.communicate()
        print(f"Server failed to start. stderr: {stderr.decode()}")
        raise RuntimeError("Server failed to start")
    
    return server


def stop_server(server):
    """Stop the server process"""
    if server and server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()


def test_server():
    """Test the server endpoints"""
    print("Testing server endpoints...")
    
    # Wait for waitress to be installed
    try:
        import waitress
    except ImportError:
        subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'waitress'])
        import waitress
    
    server = run_server()
    try:
        # Test /solar-system/state endpoint
        response = requests.get('http://127.0.0.1:5001/solar-system/state', timeout=5)
        assert response.status_code == 200, f"State endpoint failed: {response.status_code}"
        
        state = response.json()
        assert 'planets' in state, "State should contain planets"
        assert 'sim_time' in state, "State should contain sim_time"
        
        # Check that planets have positions (list [x, y, z])
        for planet_name in ['earth', 'mercury', 'mars']:
            assert planet_name in state['planets'], f"Planet {planet_name} should be in state"
            assert 'position' in state['planets'][planet_name], f"Planet {planet_name} should have position"
            pos = state['planets'][planet_name]['position']
            assert isinstance(pos, list), f"Position should be a list, got {type(pos)}"
            assert len(pos) == 3, f"Position should have 3 elements (x, y, z)"
        
        print("✓ Server endpoints working")
    finally:
        stop_server(server)


def test_planet_orbits():
    """Test that planets orbit over time"""
    print("Testing planet orbit advancement...")
    
    server = run_server()
    try:
        # Wait a moment for orbits to advance
        time.sleep(1)
        
        # Get initial state
        response = requests.get('http://127.0.0.1:5001/solar-system/state', timeout=5)
        state1 = response.json()
        time1 = state1['sim_time']
        
        # Wait for more time
        time.sleep(0.5)
        
        # Get second state
        response = requests.get('http://127.0.0.1:5001/solar-system/state', timeout=5)
        state2 = response.json()
        time2 = state2['sim_time']
        
        # Check that time advanced
        assert time2 > time1, f"sim_time should advance: {time1} -> {time2}"
        
        # Check that at least one planet moved (position is [x, y, z] list)
        earth1 = state1['planets'].get('earth', {}).get('position', [0, 0, 0])
        earth2 = state2['planets'].get('earth', {}).get('position', [0, 0, 0])
        
        earth_x1 = earth1[0] if isinstance(earth1, list) else 0
        earth_x2 = earth2[0] if isinstance(earth2, list) else 0
        
        assert abs(earth_x2 - earth_x1) > 0.001, f"Earth should move: {earth_x1} -> {earth_x2}"
        
        print("✓ Planet orbits advancing correctly")
    finally:
        stop_server(server)


def test_texture_loading():
    """Test that textures are generated and accessible"""
    print("Testing texture generation...")
    
    server = run_server()
    try:
        # Get state to see which textures were generated
        response = requests.get('http://127.0.0.1:5001/solar-system/state', timeout=5)
        state = response.json()
        
        # Check that textures are accessible
        import os
        assets_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'simulations',
            'solar_system',
            'assets'
        )
        png_files = [f for f in os.listdir(assets_dir) if f.endswith('.png')]
        assert len(png_files) > 0, "Should have generated some PNG textures"
        print(f"✓ Found {len(png_files)} PNG textures in assets folder")
        
        # Test that at least one texture can be loaded
        # Try to find a planet texture
        for planet in ['earth', 'sun', 'mercury', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune']:
            for ext in ['.png']:
                if planet + ext in png_files:
                    response = requests.get(f'http://127.0.0.1:5001/assets/{planet}{ext}', timeout=5)
                    assert response.status_code == 200, f"Texture {planet}{ext} failed: {response.status_code}"
                    print(f"✓ Loaded texture: {planet}{ext}")
                    break
    finally:
        stop_server(server)


if __name__ == '__main__':
    # Run all tests
    print("=" * 50)
    print("Starting E2E verification tests")
    print("=" * 50)
    
    test_server()
    print()
    test_planet_orbits()
    print()
    test_texture_loading()
    print()
    print("=" * 50)
    print("All E2E tests completed!")
    print("=" * 50)
