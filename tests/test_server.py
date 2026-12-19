try:
    import http.client as http_client
except ImportError:
    import httplib as http_client

import threading

import types
# Ensure http.client is available for tests
class Dummy: pass
http = Dummy()
http.client = http_client
import time
import json
from solar_system.models import Simulation
from server import make_handler
try:
    import socketserver
except ImportError:
    import SocketServer as socketserver


# Start a simple HTTP server in a separate thread

def start_http_server(sim, host='127.0.0.1', port=8000):
    handler_class = make_handler(sim)
    httpd = socketserver.TCPServer((host, port), handler_class)
    server_thread = threading.Thread(target=httpd.serve_forever)
    server_thread.daemon = True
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
        conn.request('GET', '/solar-system/state')
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        data = json.loads(resp.read().decode())
        # There should be at least the sun
        names = {b['name'] for b in data}
        self.assertIn('Sun', names)
        # Each body should have x, y, z and radius
        for b in data:
            self.assertIn('x', b)
            self.assertIn('y', b)
            self.assertIn('z', b)
            self.assertIn('radius', b)
        conn.close()

    def test_invalid_path(self):
        conn = http.client.HTTPConnection('127.0.0.1', 8000, timeout=5)
        conn.request('GET', '/invalid')
        resp = conn.getresponse()
        self.assertEqual(resp.status, 404)
        conn.close()
