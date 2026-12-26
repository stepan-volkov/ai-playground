"""
Shared Flask application that hosts every simulation.
Simulation backends own state and rendering; this app routes and serves.
"""

import argparse
import socket

from flask import Flask, redirect

app = Flask(__name__)

_SIMULATIONS = ('solar-system', 'ragdoll', 'biodefense')


def _lan_ip():
    """Best-effort LAN IPv4 guess for the startup hint; never fails."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('192.168.1.1', 80))
            return sock.getsockname()[0]
    except OSError:
        return None


# Where '/' should send the user. Defaults to the solar system so the
# existing contract stays; main() can point it at whatever is registered.
_root_target = '/solar-system/'


@app.route('/')
def index():
    """Redirect to the selected simulation viewer."""
    return redirect(_root_target)


_solar_registered = False
_solar_started = False
_ragdoll_registered = False
_ragdoll_started = False
_biodefense_registered = False
_biodefense_started = False


def start_solar_system():
    """Register the solar-system blueprint and start its simulation.

    Idempotent: safe to call from both the CLI entrypoint and the
    in-process test harness. Returns True when the simulation is available.
    """
    global _solar_registered, _solar_started
    from server.routes.solar_system import solar_system_bp, init_simulation

    if not _solar_registered:
        app.register_blueprint(solar_system_bp)
        _solar_registered = True
    if not _solar_started:
        _solar_started = init_simulation()
    return _solar_started


def start_ragdoll_simulation():
    """Register the ragdoll blueprint and start its simulation.

    Idempotent: safe to call from both the CLI entrypoint and the
    in-process test harness. Returns True when the simulation is available.
    """
    global _ragdoll_registered, _ragdoll_started
    from server.routes.ragdoll import ragdoll_bp, init_simulation

    if not _ragdoll_registered:
        app.register_blueprint(ragdoll_bp)
        _ragdoll_registered = True
    if not _ragdoll_started:
        _ragdoll_started = init_simulation()
    return _ragdoll_started


def start_biodefense_simulation():
    """Register the biodefense blueprint and start its simulation.

    Idempotent: safe to call from both the CLI entrypoint and the
    in-process test harness. Returns True when the simulation is available.
    """
    global _biodefense_registered, _biodefense_started
    from server.routes.biodefense import biodefense_bp, init_simulation

    if not _biodefense_registered:
        app.register_blueprint(biodefense_bp)
        _biodefense_registered = True
    if not _biodefense_started:
        _biodefense_started = init_simulation()
    return _biodefense_started


def register_solar_system_routes():
    """Register the solar-system blueprint and start its simulation."""
    return start_solar_system()


def register_ragdoll_routes():
    """Register the ragdoll blueprint and start its simulation."""
    return start_ragdoll_simulation()


def register_biodefense_routes():
    """Register the biodefense blueprint and start its simulation."""
    return start_biodefense_simulation()


def main():
    parser = argparse.ArgumentParser(description='Shared AI Playground server')
    parser.add_argument(
        '--host',
        default='0.0.0.0',
        help='Bind host (default: 0.0.0.0, reachable on LAN)',
    )
    parser.add_argument(
        '--port', default=5000, type=int, help='Bind port (default: 5000)'
    )
    parser.add_argument(
        '--simulation',
        default='all',
        choices=('solar-system', 'ragdoll', 'biodefense', 'all'),
        help='Which simulation to expose (default: all)',
    )
    args = parser.parse_args()

    global _root_target
    selected = []
    if args.simulation in ('solar-system', 'all'):
        start_solar_system()
        selected.append('solar-system')
    if args.simulation in ('ragdoll', 'all'):
        start_ragdoll_simulation()
        selected.append('ragdoll')
    if args.simulation in ('biodefense', 'all'):
        start_biodefense_simulation()
        selected.append('biodefense')
    _root_target = f'/{selected[0]}/' if selected else '/'

    print(f"Starting shared server on port {args.port}")
    for name in selected:
        print(f"  Local:  http://127.0.0.1:{args.port}/{name}/")
    if args.host in ('0.0.0.0', '::'):
        lan_host = _lan_ip() or '<LAN-IP>'
        for name in selected:
            print(f"  LAN:    http://{lan_host}:{args.port}/{name}/")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == '__main__':
    main()
