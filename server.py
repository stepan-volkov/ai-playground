try:
    import http.server as http_server
except ImportError:
    import BaseHTTPServer as http_server
try:
    import socketserver
except ImportError:
    import SocketServer as socketserver
import json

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
                        self.simulation.speed_multiplier = speed_val
                    except ValueError:
                        pass
                if 'zoom' in params:
                    try:
                        zoom_val = float(params['zoom'][0])
                        zoom_val = max(0.2, min(8.0, zoom_val))
                        self.simulation.camera.zoom = zoom_val
                    except ValueError:
                        pass
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{}')
            else:
                self.send_response(404)
                self.end_headers()

        def render_html(self):
            # HTML page with control buttons for speed and zoom
            # HTML page with control buttons for speed and zoom
            return '''\n<!DOCTYPE html>\n<html>\n<head><title>Solar System Monitor</title>\n<style>\ncanvas { background: #000; display:block; margin:0 auto; }\n.controls { text-align:center; margin-top:10px; }\nbutton { margin:5px; }\n</style>\n</head>\n<body>\n<canvas id="scene" width="800" height="600"></canvas>\n<div class="controls">\n  <button id="speedDown">- Speed</button>\n  <button id="speedUp">+ Speed</button>\n  <button id="zoomOut">- Zoom</button>\n  <button id="zoomIn">+ Zoom</button>\n</div>\n<script>\n(function(){\n  const canvas=document.getElementById('scene');\n  const ctx=canvas.getContext('2d');\n  const width=canvas.width; const height=canvas.height;\n  function drawBodies(bodies){\n    ctx.clearRect(0,0,width,height);\n    bodies.forEach(b=>{\n      const x=b.x, y=b.y, r=b.radius;\n      ctx.beginPath();\n      ctx.arc(x, y, r, 0, 2*Math.PI);\n      ctx.fillStyle=b.color || '#fff';\n      ctx.fill();\n    });\n  }\n  function fetchState(){\n    return fetch('/solar-system/state').then(res=>res.json());\n  }\n  function update(){\n    fetchState().then(data=>{\n      drawBodies(data.map(b=>({x:b.x,y:b.y,radius:b.radius})));\n    }).catch(err=>{console.error(err);});\n  }\n  setInterval(update, 500);\n  // Control handlers\n  function setParam(param, value){\n    const url=`/solar-system/control?${param}=${value}`;\n    fetch(url).catch(err=>console.error(err));\n  }\n  document.getElementById('speedDown').addEventListener('click',()=>{setParam('speed',0.5)});\n  document.getElementById('speedUp').addEventListener('click',()=>{setParam('speed',2)});\n  document.getElementById('zoomOut').addEventListener('click',()=>{setParam('zoom',0.5)});\n  document.getElementById('zoomIn').addEventListener('click',()=>{setParam('zoom',2)});\n})();\n</script>\n</body>\n</html>\n'''  # end string
    

        def get_state(self):
            state = []
            for body in self.simulation.bodies + self.simulation.moons:
                sx, sy = self.simulation.screen_position(body)
                state.append({
                    'name': body.name,
                    'x': sx,
                    'y': sy,
                    'radius': body.radius * self.simulation.camera.zoom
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
