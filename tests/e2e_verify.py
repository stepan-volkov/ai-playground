import threading
import time
import socket
import sys
import os
# Ensure server module is importable
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import start_server
from solar_system.models import Simulation
from playwright.sync_api import sync_playwright


def wait_for_server(host, port, timeout=5):
    """Wait until a TCP connection can be established to host:port."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False

def run_e2e():
    sim = Simulation()
    # Start server on port 8888
    server_thread = threading.Thread(target=start_server, args=(sim, '127.0.0.1', 8888), daemon=True)
    server_thread.start()
    if not wait_for_server('127.0.0.1', 8888):
        raise RuntimeError('Server not ready')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--disable-gpu', '--no-sandbox'])
        page = browser.new_page()
        errors = []
        page.on('console', lambda msg: errors.append(msg))
        page.on('pageerror', lambda msg: errors.append(msg))
        page.goto('http://127.0.0.1:8888/solar-system', wait_until='load')
        # Wait for assets to load
        time.sleep(3)
        # Print console errors for debugging
        print("Console errors:", errors)
        # Verify canvas exists and has non-zero dimensions
        canvas = page.query_selector('canvas')
        assert canvas, "Canvas not found"
        width = page.eval_on_selector('canvas', 'el => el.width')
        height = page.eval_on_selector('canvas', 'el => el.height')
        assert width > 0 and height > 0, "Canvas has zero dimensions"
        browser.close()
    print("E2E test passed")

if __name__ == "__main__":
    run_e2e()
