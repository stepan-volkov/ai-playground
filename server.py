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
            else:
                self.send_response(404)
                self.end_headers()

        def render_html(self):
            return '''\n<!DOCTYPE html>\n<html>\n<head><title>Solar System Monitor</title>\n<style>\ncanvas { background: #000; display:block; margin:0 auto; }\n</style>\n</head>\n<body>\n<canvas id="scene" width="800" height="600"></canvas>\n<script>\n(function(){\n  const canvas=document.getElementById('scene');\n  const ctx=canvas.getContext('2d');\n  const width=canvas.width; const height=canvas.height;\n  function drawBodies(bodies){\n    ctx.clearRect(0,0,width,height);\n    bodies.forEach(b=>{\n      const x=b.x, y=b.y, r=b.radius;\n      ctx.beginPath();\n      ctx.arc(x, y, r, 0, 2*Math.PI);\n      ctx.fillStyle=b.color || '#fff';\n      ctx.fill();\n    });\n  }\n  function fetchState(){\n    const url='/solar-system/state';\n    if(window.fetch){\n      return fetch(url).then(res=>res.json());\n    } else {\n      return new Promise((resolve,reject)=>{\n        const xhr=new XMLHttpRequest();\n        xhr.open('GET',url,true);\n        xhr.onreadystatechange=function(){\n          if(xhr.readyState===4){\n            if(xhr.status===200){\n              resolve(JSON.parse(xhr.responseText));\n            } else {\n              reject(new Error('HTTP '+xhr.status));\n            }\n          }\n        };\n        xhr.send();\n      });\n    }\n  }\n  function update(){\n    fetchState().then(data=>{\n      drawBodies(data.map(b=>({x:b.x,y:b.y,radius:b.radius})));\n    }).catch(err=>{\n      console.error(err);\n    });\n  }\n  setInterval(update, 500);\n})();\n</script>\n</body>\n</html>\n'''  # end string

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
