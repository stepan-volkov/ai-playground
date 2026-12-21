"""
Shared Flask application for hosting simulations.
Routes simulations to their respective backends.
"""

from flask import Flask, jsonify, send_from_directory
import os

app = Flask(__name__, static_folder='assets', static_url_path='/assets')

# Configuration
TEXTURE_CACHE_DIR = os.path.join(os.path.dirname(__file__), 'texture_cache')
os.makedirs(TEXTURE_CACHE_DIR, exist_ok=True)


# Shared asset serving
@app.route('/assets/<path:filename>')
def serve_asset(filename):
    """Serve static assets (textures, scripts, etc.)"""
    return send_from_directory(app.static_folder, filename)


# Default route - redirect to solar system
@app.route('/')
def index():
    """Redirect to solar system simulation"""
    return app.send_static_file('index.html')


# Placeholder for future simulations
def register_simulation_routes(simulation_name, blueprint):
    """
    Register routes for a new simulation.
    
    Args:
        simulation_name: Name of the simulation (e.g., 'solar-system')
        blueprint: Flask blueprint with routes to register
    """
    app.register_blueprint(blueprint, url_prefix='/%s' % simulation_name)


if __name__ == '__main__':
    print("Starting shared server...")
    app.run(host='0.0.0.0', port=5000, debug=False)
