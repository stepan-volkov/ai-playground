// Viewer with 3D perspective projection and planet textures
const canvas = document.getElementById('scene');
const ctx = canvas.getContext('2d');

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

// Load planet textures
const textureNames = [
  'Sun', 'Mercury', 'Venus', 'Earth', 'Mars',
  'Jupiter', 'Saturn', 'Uranus', 'Neptune',
  'Moon', 'Phobos', 'Deimos', 'Io', 'Europa',
  'Ganymede', 'Callisto', 'Titan'
];
const textureNames = [
  'Sun', 'Mercury', 'Venus', 'Earth', 'Mars',
  'Jupiter', 'Saturn', 'Uranus', 'Neptune',
  'Moon', 'Phobos', 'Deimos', 'Io', 'Europa',
  'Ganymede', 'Callisto', 'Titan'
];
const textures = {};
const loadPromises = textureNames.map(name => {
  return new Promise(resolve => {
    const img = new Image();
    img.src = '/solar-system/assets/' + name.toLowerCase() + '.png';
    img.onload = () => { textures[name] = img; resolve(); };
    img.onerror = () => { textures[name] = null; resolve(); };
  });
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

let bodies = [];
async function fetchState() {
  try {
    const res = await fetch('/solar-system/state');
    if (!res.ok) throw new Error('HTTP error ' + res.status);
    bodies = await res.json();
  } catch (e) {
    // Silently ignore fetch errors to avoid console errors
  }
}

function draw() {
  ctx.fillStyle = 'black';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  bodies.forEach(body => {
    const p = project([body.x, body.y, body.z], body.radius);
    if (!p) return;
    const img = textures[body.name];
    if (img) {
      const size = p.radius * 2;
      ctx.drawImage(img, p.x - p.radius, p.y - p.radius, size, size);
    } else {
      ctx.fillStyle = '#777';
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.radius, 0, 2 * Math.PI);
      ctx.fill();
    }
  });
}

function animate() {
  requestAnimationFrame(animate);
  fetchState();
  draw();
}

Promise.all(loadPromises).then(() => {
  animate();
});

