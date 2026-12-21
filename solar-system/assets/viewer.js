(function(){
// 3D Solar System Viewer using THREE.js
const canvas = document.getElementById('scene');

// Initialize THREE.js scene
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(75, canvas.width / canvas.height, 0.1, 10000);
camera.position.z = 500;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setClearColor(0x000000);
renderer.setSize(canvas.width, canvas.height);

// Lighting - Sun at center
const ambientLight = new THREE.AmbientLight(0x404040); // Soft ambient light for night side
scene.add(ambientLight);

// Directional light for sun
const sunLight = new THREE.DirectionalLight(0xffffff, 1);
sunLight.position.set(0, 0, 0);
sunLight.castShadow = true;
scene.add(sunLight);

// Enable shadows
renderer.shadowMap.enabled = true;

// Function to create a 3D sphere with texture
function createSphere(name, position, radius, texture, tilt = 0) {
  // Create sphere geometry with high segments for smooth texture
  const geometry = new THREE.SphereGeometry(radius, 64, 64);
  
  // Create material with texture
  const material = new THREE.MeshStandardMaterial({
    map: new THREE.CanvasTexture(texture),
    roughness: 0.8,
    metalness: 0.1
  });
  
  // Create mesh
  const sphere = new THREE.Mesh(geometry, material);
  
  // Position the sphere
  sphere.position.set(position[0], position[1], position[2]);
  
  // Apply axial tilt by rotating around X axis
  sphere.rotation.x = tilt * (Math.PI / 180);
  
  // Add to scene
  scene.add(sphere);
  
  // Store rotation info for axial tilt
  const body = {
    name: name,
    mesh: sphere,
    position: position,
    radius: radius,
    texture: texture,
    tilt: tilt,
    rotation: 0
  };
  
  celestialBodies.push(body);
  
  return body;
}

// Function to create ring system for Saturn and Uranus
function createRings(planetName, position, innerRadius, outerRadius) {
  const ringGeometry = ringGeometries[planetName];
  
  // Create ring material
  const ringMaterial = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    side: THREE.DoubleSide,
    transparent: true,
    opacity: 0.7
  });
  
  // Create ring mesh
  const rings = new THREE.Mesh(ringGeometry, ringMaterial);
  rings.position.set(position[0], position[1], position[2]);
  
  // Add to scene
  scene.add(rings);
  
  return rings;
}

// Camera state
let yaw = 0; // horizontal angle
let pitch = 0; // vertical angle
let distance = 400; // distance from origin
let panX = 0; // pan offset X
let panY = 0; // pan offset Y

// Mouse interaction state
let isDragging = false;
let dragMode = null; // 'rotate' or 'pan'
let lastX = 0;
let lastY = 0;

// Load planet textures

// --- UI Elements ---
const body = document.body;
body.style.position = 'relative';

// UI container for controls
const uiContainer = document.createElement('div');
uiContainer.style.position = 'absolute';
uiContainer.style.top = '10px';
uiContainer.style.left = '10px';
uiContainer.style.background = 'rgba(0,0,0,0.5)';
uiContainer.style.color = 'white';
uiContainer.style.padding = '5px 10px';
uiContainer.style.fontFamily = 'sans-serif';
uiContainer.style.zIndex = '10';
body.appendChild(uiContainer);

// Play/Pause button
let isPaused = false;
const playPauseBtn = document.createElement('button');
playPauseBtn.textContent = 'Pause';
playPauseBtn.style.marginRight = '5px';
playPauseBtn.onclick = () => {
  fetch('/solar-system/control?pause=1')
    .then(() => {
      isPaused = !isPaused;
      playPauseBtn.textContent = isPaused ? 'Play' : 'Pause';
    });
};
uiContainer.appendChild(playPauseBtn);

// Speed slider
const speedInput = document.createElement('input');
speedInput.type = 'range';
speedInput.min = '0.1';
speedInput.max = '10';
speedInput.step = '0.1';
speedInput.value = '1';
speedInput.style.marginRight = '5px';
speedInput.oninput = () => {
  fetch(`/solar-system/control?speed=${speedInput.value}`)
    .then(() => {
      // Update button text to indicate current speed
      playPauseBtn.title = `Speed: ${speedInput.value}x`;
    });
};
uiContainer.appendChild(speedInput);

// Reset button
const resetBtn = document.createElement('button');
resetBtn.textContent = 'Reset View';
resetBtn.onclick = () => {
  fetch('/solar-system/control?reset=1')
    .then(() => {
      // Reset camera state
      yaw = 0; pitch = 0; distance = 400; panX = 0; panY = 0;
    });
};
uiContainer.appendChild(resetBtn);

// Camera control hints
const hintDiv = document.createElement('div');
hintDiv.style.position = 'absolute';
hintDiv.style.bottom = '10px';
hintDiv.style.left = '10px';
hintDiv.style.background = 'rgba(0,0,0,0.5)';
hintDiv.style.color = 'white';
hintDiv.style.padding = '5px 10px';
hintDiv.style.fontFamily = 'sans-serif';
hintDiv.style.zIndex = '10';
hintDiv.innerHTML = `
  <b>Camera Controls</b><br>
  Left drag: rotate<br>
  Right drag: pan<br>
  Scroll: zoom
`;
body.appendChild(hintDiv);

// --- End UI Elements ---

// Load planet textures and 3D models from local assets
const textures = {};
const textureNames = [
  'Sun', 'Mercury', 'Venus', 'Earth', 'Mars',
  'Jupiter', 'Saturn', 'Uranus', 'Neptune',
  'Moon', 'Phobos', 'Deimos', 'Io', 'Europa',
  'Ganymede', 'Callisto', 'Titan'
];

// Load textures
const texturePromises = textureNames.map(name => {
  return new Promise(resolve => {
    const img = new Image();
    img.src = '/solar-system/assets/' + name.toLowerCase() + '.png';
    img.onload = () => { textures[name] = img; resolve(); };
    img.onerror = () => { textures[name] = null; resolve(); };
  });
});

// Load 3D models for rings (Saturn, Uranus)
const ringGeometries = {};
Promise.all([
  texturePromises,
  new Promise(resolve => {
    // Saturn rings
    const saturnRing = new THREE.TorusGeometry((250 + 300) / 2, (300 - 250) / 2, 32, 64);
    saturnRing.rotateX(Math.PI / 4); // Tilt rings
    ringGeometries['Saturn'] = saturnRing;
    
    // Uranus rings
    const uranusRing = new THREE.TorusGeometry((180 + 220) / 2, (220 - 180) / 2, 32, 64);
    uranusRing.rotateX(Math.PI * 1.2); // Tilt rings
    ringGeometries['Uranus'] = uranusRing;
    
    resolve();
  })
]).then(() => {
  animate();
});

// Prevent context menu on right-click
canvas.addEventListener('contextmenu', e => e.preventDefault());

canvas.addEventListener('mousedown', e => {
  isDragging = true;
  lastX = e.clientX;
  lastY = e.clientY;
  dragMode = e.button === 0 ? 'rotate' : e.button === 2 ? 'pan' : null;
});
canvas.addEventListener('mousemove', e => {
  if (!isDragging) return;
  const dx = e.clientX - lastX;
  const dy = e.clientY - lastY;
  if (dragMode === 'rotate') {
    yaw += dx * 0.005;
    pitch += dy * 0.005;
    const limit = Math.PI / 2 - 0.01;
    if (pitch > limit) pitch = limit;
    if (pitch < -limit) pitch = -limit;
  } else if (dragMode === 'pan') {
    panX += dx;
    panY += dy;
  }
  lastX = e.clientX;
  lastY = e.clientY;
});
canvas.addEventListener('mouseup', () => { isDragging = false; dragMode = null; });
canvas.addEventListener('mouseout', () => { isDragging = false; dragMode = null; });
canvas.addEventListener('wheel', e => {
  e.preventDefault();
  const delta = e.deltaY * 0.05;
  distance += delta;
  if (distance < 100) distance = 100;
  if (distance > 2000) distance = 2000;
});

// 3D to screen projection
function project(pos, radius) {
  const [x, y, z] = pos;
  const cosYaw = Math.cos(yaw), sinYaw = Math.sin(yaw);
  const cosPitch = Math.cos(pitch), sinPitch = Math.sin(pitch);
  // Rotate around Y then X
  let x1 = x * cosYaw + z * sinYaw;
  let z1 = -x * sinYaw + z * cosYaw;
  let y1 = y;
  let y2 = y1 * cosPitch - z1 * sinPitch;
  let z2 = y1 * sinPitch + z1 * cosPitch;
  z2 += distance;
  if (z2 <= 0) return null;
  const f = canvas.width / 2;
  const scale = f / z2;
  const sx = x1 * scale + canvas.width / 2 + panX;
  const sy = y2 * scale + canvas.height / 2 + panY;
  const sRadius = radius * scale;
  return {x: sx, y: sy, radius: sRadius};
}

let celestialBodies = [];
let rings = {};

async function fetchState() {
  try {
    const res = await fetch('/solar-system/state');
    if (!res.ok) throw new Error('HTTP error ' + res.status);
    
    // Clear existing bodies
    celestialBodies.forEach(body => scene.remove(body.mesh));
    celestialBodies = [];
    
    // Remove existing rings
    for (const planet in rings) {
      if (rings[planet]) {
        scene.remove(rings[planet]);
        delete rings[planet];
      }
    }
    
    const data = await res.json();
    
    // Create 3D bodies for each celestial object
    data.forEach(body => {
      if (body.name === 'Telemetry') return; // Skip telemetry
      
      // Use the texture if available
      const texture = textures[body.name] || null;
      
      // Create the 3D sphere
      const sphere = createSphere(
        body.name, 
        [body.x, body.y, body.z], 
        body.radius, 
        texture, 
        body.axial_tilt || 0 // Use axial tilt for rotation
      );
      
      // Store additional body data (if available in the data)
      sphere.orbital_period = body.orbital_period || 1;
      sphere.rotation_period = body.rotation_period || sphere.orbital_period;
      sphere.rotation_angle = body.rotation_angle || 0;
      
      // Add rings for Saturn and Uranus
      if (body.name === "Saturn" || body.name === "Uranus") {
        const innerRadius = body.radius * 1.2;
        const outerRadius = body.radius * 1.8;
        rings[body.name] = createRings(body.name, [body.x, body.y, body.z], innerRadius, outerRadius);
      }
    });
    
  } catch (e) {
    console.error('Error fetching state:', e);
    // Silently ignore fetch errors to avoid console errors
  }
}

function updateCamera() {
  // Update camera position based on yaw, pitch, and distance
  camera.position.x = Math.sin(yaw) * Math.cos(pitch) * distance;
  camera.position.y = Math.sin(pitch) * distance;
  camera.position.z = Math.cos(yaw) * Math.cos(pitch) * distance;
  
  // Look at the center of the scene
  camera.lookAt(0, 0, 0);
}

// Animation variables for axial rotation
let lastTime = Date.now();

function animate() {
  requestAnimationFrame(animate);
  
  const now = Date.now();
  const deltaTime = now - lastTime;
  lastTime = now;
  
  if (now - lastFetchTime > 200) {
    fetchState();
    lastFetchTime = now;
  }
  
  // Update camera
  updateCamera();
  
  // Update axial rotation for all bodies
  celestialBodies.forEach(body => {
    if (body.rotation_period) {
      const rotationSpeed = 2 * Math.PI / (body.rotation_period * 60); // Convert days to seconds
      body.rotation += rotationSpeed * deltaTime / 1000; // Normalize to milliseconds
      
      // Apply rotation around the polar axis (Y axis)
      body.mesh.rotation.y = body.rotation;
    }
  });
  
  // Render the scene
  renderer.render(scene, camera);
}

let lastFetchTime = 0;
function animate() {
  requestAnimationFrame(animate);
  
  const now = Date.now();
  if (now - lastFetchTime > 200) {
    fetchState();
    lastFetchTime = now;
  }
  
  // Update camera
  updateCamera();
  
  // Update axial rotation for all bodies
  celestialBodies.forEach(body => {
    if (body.rotation_period) {
      const rotationSpeed = 2 * Math.PI / (body.rotation_period * 60); // Convert days to seconds
      body.rotation += rotationSpeed * (now - lastFetchTime) / 1000; // Normalize to milliseconds
      
      // Apply rotation around the polar axis (Y axis)
      body.mesh.rotation.y = body.rotation;
    }
  });
  
  // Render the scene
  renderer.render(scene, camera);
}

Promise.all([
  texturePromises,
  new Promise(resolve => {
    // Saturn rings
    const saturnRing = new THREE.RingBufferGeometry(250, 300, 32, 64, Math.PI * 1.8);
    saturnRing.rotateX(Math.PI / 4); // Tilt rings
    ringGeometries['Saturn'] = saturnRing;
    
    // Uranus rings
    const uranusRing = new THREE.RingBufferGeometry(180, 220, 32, 64, Math.PI * 2);
    uranusRing.rotateX(Math.PI * 1.2); // Tilt rings
    ringGeometries['Uranus'] = uranusRing;
    
    resolve();
  })
]).then(() => {
  animate();
});
})();

