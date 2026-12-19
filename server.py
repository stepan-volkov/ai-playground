import http.server
import socketserver
import json

# Allow reuse of address to avoid port binding errors in tests
socketserver.TCPServer.allow_reuse_address = True

# Factory to create a handler that holds a reference to the simulation

def make_handler(simulation):
    class SolarSystemHandler(http.server.BaseHTTPRequestHandler):
        def __init__(self, request, client_address, server):
            self.simulation = simulation
            super().__init__(request, client_address, server)

        def do_GET(self):
            if self.path in ('/sola-system', '/sola-system/'):
                self.send_response(200)
                self.send_header('Content-type', 'text/html')
                self.end_headers()
                self.wfile.write(self.render_html().encode('utf-8'))
            elif self.path == '/sola-system/state':
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(self.get_state()).encode('utf-8'))
            else:
                self.send_response(404)
                self.end_headers()

        def render_html(self):
            return '''
<!DOCTYPE html>
<html>
<head><title>Solar System Monitor</title>
<style>
canvas { background: #000; display:block; margin:0 auto; }
</style>
</head>
<body>
<canvas id="scene" width="800" height="600"></canvas>
<script>
const canvas=document.getElementById('scene');
const ctx=canvas.getContext('2d');
const width=canvas.width; const height=canvas.height;
function drawBodies(bodies){
  ctx.clearRect(0,0,width,height);
  bodies.forEach(b=>{
    const x=b.x, y=b.y, r=b.radius;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 2*Math.PI);
    ctx.fillStyle=b.color || '#fff';
    ctx.fill();
  });
}
async function update(){
  const res=await fetch('/sola-system/state');
  const data=await res.json();
  drawBodies(data.map(b=>({x:b.x,y:b.y,r:b.radius})))
}
setInterval(update, 500);
</script>
</body>
</html>
'''

        def get_state(self):
            state = []
            for body in self.simulation.bodies:
                sx, sy = self.simulation.screen_position(body)
                state.append({
                    'name': body.name,
                    'x': sx,
                    'y': sy,
                    'radius': body.radius * self.simulation.camera.zoom
                })
            return state

    return SolarSystemHandler


def start_server(simulation, host='0.0.0.0', port=8000):
    handler_class = make_handler(simulation)
    httpd = socketserver.TCPServer((host, port), handler_class)
    httpd.serve_forever()
