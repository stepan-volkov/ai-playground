"""
Shared Flask application that hosts every simulation.
Simulation backends own state and rendering; this app routes and serves.
"""

import argparse
import socket

from flask import Flask, redirect

app = Flask(__name__)


def _lan_ip():
    """Best-effort LAN IPv4 guess for the startup hint; never fails."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('192.168.1.1', 80))
            return sock.getsockname()[0]
    except OSError:
        return None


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
    parser.add_argument('--host', default='0.0.0.0', help='Bind host (default: 0.0.0.0, reachable on LAN)')
    parser.add_argument('--port', default=5000, type=int, help='Bind port (default: 5000)')
    args = parser.parse_args()

    register_solar_system_routes()
    print(f"Starting shared server on port {args.port}")
    print(f"  Local:  http://127.0.0.1:{args.port}/solar-system/")
    if args.host in ('0.0.0.0', '::'):
        lan_host = _lan_ip() or '<LAN-IP>'
        print(f"  LAN:    http://{lan_host}:{args.port}/solar-system/")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == '__main__':
    main()
