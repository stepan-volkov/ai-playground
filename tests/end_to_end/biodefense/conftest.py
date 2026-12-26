"""Session-scoped live server for biodefense end-to-end tests.

Boots a dedicated Flask app for biodefense (not the shared solar-system app)
and the biodefense 60 Hz simulation thread in an in-process daemon thread.
Runs the real server over real HTTP so browser tests exercise the actual
production path (index + frontend assets + state).

A dedicated app keeps the biodefense e2e suite independent of the shared
``server.app`` singleton, so it cannot corrupt or deadlock the solar-system
end-to-end suite in the same pytest process.
"""

import threading
import time
import urllib.request

import pytest


@pytest.fixture(scope="session")
def server_url():
    from flask import Flask
    from werkzeug.serving import make_server

    from server.routes.biodefense import biodefense_bp, init_simulation

    app = Flask(__name__)
    app.register_blueprint(biodefense_bp)

    # Idempotent: starts the background 60 Hz simulation thread.
    init_simulation()

    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(
                    f"{base_url}/biodefense/state", timeout=1
                ) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("Shared server did not become ready")
        yield base_url
    finally:
        server.shutdown()
        thread.join(timeout=5)
