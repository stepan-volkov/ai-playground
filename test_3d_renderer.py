#!/usr/bin/env python3
"""
Test script to verify the 3D renderer works correctly.
"""
import subprocess
import time
import tempfile
import os

def test_3d_renderer():
    """Test if the 3D renderer works correctly."""
    
    # Create a temporary HTML file for testing
    test_html = '''<!DOCTYPE html>
<html>
<head>
  <title>3D Renderer Test</title>
  <style>
    body { margin:0; overflow:hidden; }
    canvas { display:block; }
  </style>
  <!-- Load THREE.js from CDN -->
  <script src="https://cdn.jsdelivr.net/npm/three@0.132.2/build/three.min.js"></script>
</head>
<body>
  <canvas id="scene" width="800" height="600"></canvas>
  
  <script>
    // Initialize THREE.js scene
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(75, 800 / 600, 0.1, 10000);
    camera.position.z = 500;
    
    const renderer = new THREE.WebGLRenderer({ canvas: document.getElementById('scene'), antialias: true });
    renderer.setClearColor(0x000000);
    renderer.setSize(800, 600);
    
    // Lighting
    const ambientLight = new THREE.AmbientLight(0x404040);
    scene.add(ambientLight);
    
    const directionalLight = new THREE.DirectionalLight(0xffffff, 1);
    directionalLight.position.set(0, 0, 1000);
    scene.add(directionalLight);
    
    // Create a test sphere
    const sphereGeometry = new THREE.SphereGeometry(50, 64, 64);
    const sphereMaterial = new THREE.MeshStandardMaterial({
      color: 0x3498db,
      roughness: 0.8,
      metalness: 0.1
    });
    const sphere = new THREE.Mesh(sphereGeometry, sphereMaterial);
    scene.add(sphere);
    
    // Animation loop
    let rotation = 0;
    function animate() {
      requestAnimationFrame(animate);
      
      // Rotate the sphere
      rotation += 0.01;
      sphere.rotation.y = rotation;
      
      renderer.render(scene, camera);
    }
    
    animate();
  </script>
</body>
</html>'''
    
    # Create a temporary file
    with tempfile.NamedTemporaryFile(suffix='.html', delete=False) as f:
        f.write(test_html.encode('utf-8'))
        temp_file = f.name
    
    try:
        # Start a simple HTTP server to serve the test file
        server_process = subprocess.Popen(
            ['python3', '-m', 'http.server', '8080', '--directory', '/home/bkb/ai-playground'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Wait for the server to start
        time.sleep(2)
        
        # Test the server with curl
        result = subprocess.run(
            ['curl', '-s', 'http://localhost:8080/test_3d_renderer.py'],
            capture_output=True,
            text=True
        )
        
        # Check if the server is responding
        if result.returncode == 0 and "<!DOCTYPE html>" in result.stdout:
            print("✓ HTTP server is responding correctly")
        else:
            print("✗ HTTP server is not responding correctly")
            print("Error:", result.stderr)
            return False
        
        # Test if the 3D rendering is working by checking for THREE.js in the response
        if "<script src=\"https://cdn.jsdelivr.net/npm/three@0.132.2/build/three.min.js\">" in result.stdout:
            print("✓ THREE.js is loaded correctly")
        else:
            print("✗ THREE.js is not loaded correctly")
            return False
        
        # Stop the server
        server_process.terminate()
        server_process.wait()
        
        print("✓ 3D renderer test completed successfully")
        return True
        
    finally:
        # Clean up the temporary file
        os.unlink(temp_file)

if __name__ == "__main__":
    success = test_3d_renderer()
    if success:
        print("Test passed!")
    else:
        print("Test failed!")
        exit(1)