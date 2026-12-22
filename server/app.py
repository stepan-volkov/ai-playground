"""
Shared Flask application that hosts every simulation.
Simulation backends own state and rendering; this app routes and serves.
"""

import argparse

from flask import Flask, redirect

app = Flask(__name__)


@app.route('/')
def index():
    """Redirect to the solar-system simulation."""
    return redirect('/solar-system/')


_blueprint_registered = False


def start_solar_system():
    """Register the solar-system blueprint and start its simulation.

    Idempotent: safe to call from both the CLI entrypoint and the
    in-process test harness. Returns True when the simulation is available.
    """
    global _blueprint_registered
    from server.routes.solar_system import solar_system_bp, init_simulation

    if not _blueprint_registered:
        app.register_blueprint(solar_system_bp)
        _blueprint_registered = True
    return init_simulation()


def register_solar_system_routes():
    """Register the solar-system blueprint and start its simulation."""
    return start_solar_system()


def main():
    parser = argparse.ArgumentParser(description='Shared AI Playground server')
    parser.add_argument('--host', default='127.0.0.1', help='Bind host (default: 127.0.0.1)')
    parser.add_argument('--port', default=5000, type=int, help='Bind port (default: 5000)')
    args = parser.parse_args()

    register_solar_system_routes()
    print(f"Starting shared server on http://{args.host}:{args.port}/solar-system/")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == '__main__':
    main()
