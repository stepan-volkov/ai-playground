"""
Shared Flask application for hosting simulations.
Routes simulations to their respective backends.
"""

import sys
import os

# Add the project root to Python path to ensure proper imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, jsonify, send_from_directory, redirect

app = Flask(__name__, static_folder='assets', static_url_path='/assets')

# Configuration
TEXTURE_CACHE_DIR = os.path.join(os.path.dirname(__file__), 'texture_cache')
os.makedirs(TEXTURE_CACHE_DIR, exist_ok=True)


# Shared asset serving
@app.route('/assets/<path:filename>')
def serve_asset(filename):
    """Serve static assets (textures, scripts, etc.)"""
    return send_from_directory(app.static_folder, filename)


# Default route - redirect to the solar system simulation
@app.route('/')
def index():
    """Redirect to the solar system simulation"""
    return redirect('/solar-system/')


# Register solar system routes
def register_solar_system_routes():
    """Register the solar system simulation routes"""
    from server.routes.solar_system import solar_system_bp, init_simulation
    app.register_blueprint(solar_system_bp, url_prefix='/solar-system')
    return init_simulation


register_solar_system_routes()


def start_solar_system():
    """Start the solar system simulation clock and background thread"""
    from server.routes.solar_system import init_simulation
    init_simulation()


if __name__ == '__main__':
    # Register all simulation routes when starting the server
    start_solar_system()
    print("Starting shared server...")
    app.run(host='0.0.0.0', port=5000, debug=False)
