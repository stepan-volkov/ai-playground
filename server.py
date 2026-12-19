try:
    import http.server as http_server
except ImportError:
    import BaseHTTPServer as http_server
try:
    import socketserver
except ImportError:
    import SocketServer as socketserver
import json
import math

# Allow reuse of address to avoid port binding errors in tests
socketserver.TCPServer.allow_reuse_address = True

# Factory to create a handler that holds a reference to the simulation

def make_handler(simulation):
    class SolarSystemHandler(http_server.BaseHTTPRequestHandler):
        def __init__(self, request, client_address, server):
            self.simulation = simulation
            http_server.BaseHTTPRequestHandler.__init__(self, request, client_address, server)

        def do_GET(self):
            if self.path in ('/solar-system', '/solar-system/'):
                self.send_response(200)
                self.send_header('Content-type', 'text/html')
                self.end_headers()
                self.wfile.write(self.render_html().encode('utf-8'))
            elif self.path == '/solar-system/state':
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(self.get_state()).encode('utf-8'))
            elif self.path.startswith('/solar-system/control'):
                from urllib.parse import urlparse, parse_qs
                query = urlparse(self.path).query
                params = parse_qs(query)
                if 'speed' in params:
                    try:
                        speed_val = float(params['speed'][0])
                        self.simulation.set_speed(speed_val)
                    except ValueError:
                        pass
                if 'pause' in params:
                    if params['pause'][0] in ('1', 'true', 'True'):
                        self.simulation.toggle_pause()
                if 'reset' in params:
                    if params['reset'][0] in ('1', 'true', 'True'):
                        self.simulation.reset()
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{}')
            elif self.path.startswith('/solar-system/assets/'):
                asset_path = self.path[len('/solar-system/assets/'):]  # strip prefix
                file_path = os.path.join(os.path.dirname(__file__), 'solar-system', 'assets', asset_path)
                base_dir = os.path.join(os.path.dirname(__file__), 'solar-system', 'assets')
                if not file_path.startswith(base_dir):
                    self.send_response(403)
                    self.end_headers()
                    return
                if not os.path.isfile(file_path):
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    with open(file_path, 'rb') as f:
                        content = f.read()
                    ext = os.path.splitext(file_path)[1].lower()
                    mime = {
                        '.js': 'application/javascript',
                        '.png': 'image/png',
                        '.jpg': 'image/jpeg',
                        '.jpeg': 'image/jpeg',
                        '.css': 'text/css',
                    }.get(ext, 'application/octet-stream')
                    self.send_response(200)
                    self.send_header('Content-type', mime)
                    self.send_header('Content-length', str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                except Exception:
                    self.send_response(500)
                    self.end_headers()
                    return
            else:
                self.send_response(404)
                self.end_headers()

        def render_html(self):
            # Return the 3D viewer page.
            return '''\
<!DOCTYPE html>
<html>
<head>
  <title>Solar System 3D Viewer</title>
  <style>
    body { margin:0; overflow:hidden; }
    canvas { display:block; }
  </style>
</head>
<body>
  <canvas id="scene" width="800" height="600"></canvas>
  <script src="/solar-system/assets/three.min.js"></script>
  <script src="/solar-system/assets/viewer.js"></script>
</body>
</html>
'''
    

        def get_state(self):
            state = []
            for body in self.simulation.bodies + self.simulation.moons:
                pos3d = body.position()
                sx, sy = self.simulation.camera.world_to_screen(pos3d)
                # Approximate velocity magnitude
                v_theta = 2 * math.pi / body.orbital_period * self.simulation.speed_multiplier
                r = math.hypot(pos3d[0], pos3d[1])
                vx = -r * math.sin(body.angle) * v_theta
                vy = r * math.cos(body.angle) * v_theta
                # Rotate velocity by inclination
                i_rad = math.radians(body.inclination)
                vy_rot = vy * math.cos(i_rad) - 0 * math.sin(i_rad)
                vz_rot = vy * math.sin(i_rad) + 0 * math.cos(i_rad)
                state.append({
                    'name': body.name,
                    'x': pos3d[0],
                    'y': pos3d[1],
                    'z': pos3d[2],
                    'vx': vx,
                    'vy': vy_rot,
                    'vz': vz_rot,
                    'radius': body.radius * self.simulation.camera.zoom,
                    'semi_major_axis': body.semi_major_axis,
                    'eccentricity': body.eccentricity,
                    'inclination': body.inclination,
                    'axial_tilt': body.axial_tilt,
                    'rotation_angle': body.spin_angle,
                })
            return state

    return SolarSystemHandler


import os

def start_server(simulation, host='0.0.0.0', port=8000):
    # If running as non-root, bind to 8000 instead of 80 to avoid permissions issues
    if os.geteuid() != 0 and port == 80:
        port = 8000
    handler_class = make_handler(simulation)
    httpd = socketserver.TCPServer((host, port), handler_class)
    httpd.serve_forever()
