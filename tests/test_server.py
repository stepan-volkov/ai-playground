import http.client
import threading
import time
import json
from solar_system.models import Simulation
from server import SolarSystemHandler
from functools import partial
import socketserver

# Start a simple HTTP server in a separate thread

def start_http_server(sim, host='127.0.0.1', port=8000):
    handler = partial(SolarSystemHandler, simulation=sim)
    httpd = socketserver.TCPServer((host, port), handler)
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()
    return httpd

import unittest

class TestServer(unittest.TestCase):
    def setUp(self):
        self.sim = Simulation()
        self.httpd = start_http_server(self.sim)
        # give server a moment to start
        time.sleep(0.1)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def test_state_endpoint(self):
        conn = http.client.HTTPConnection('127.0.0.1', 8000, timeout=5)
        conn.request('GET', '/sola-system/state')
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        data = json.loads(resp.read().decode())
        # There should be at least the sun
        names = {b['name'] for b in data}
        self.assertIn('Sun', names)
        # Each body should have x, y, radius
        for b in data:
            self.assertIn('x', b)
            self.assertIn('y', b)
            self.assertIn('radius', b)
        conn.close()

    def test_invalid_path(self):
        conn = http.client.HTTPConnection('127.0.0.1', 8000, timeout=5)
        conn.request('GET', '/invalid')
        resp = conn.getresponse()
        self.assertEqual(resp.status, 404)
        conn.close()
