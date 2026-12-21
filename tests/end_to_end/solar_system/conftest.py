"""Session-scoped live server for solar-system end-to-end tests.

Boots the shared Flask app and starts the solar-system simulation loop in
an in-process thread. Runs the real server over real HTTP so browser tests
exercise the actual production path.
"""

import threading
import time
import urllib.request

import pytest


@pytest.fixture(scope='session')
def server_url():
    from werkzeug.serving import make_server
    from server.app import app, start_solar_system

    # Idempotent: starts the background simulation thread (textures are
    # already cached, so this is fast).
    start_solar_system()

    server = make_server('127.0.0.1', 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f'http://127.0.0.1:{port}'
    try:
        # Wait for the server to answer the state endpoint
        for _ in range(100):
            try:
                with urllib.request.urlopen(f'{base_url}/solar-system/state', timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError('Shared server did not become ready')
        yield base_url
    finally:
        server.shutdown()
        thread.join(timeout=5)
