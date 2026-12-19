// 2D Canvas renderer for solar system state
const canvas = document.getElementById('scene');
const ctx = canvas.getContext('2d');

// Camera parameters for simple pan/zoom
let offsetX = 0;
let offsetY = 0;
let zoom = 1;

// Handle mouse events for pan and zoom
let isDragging = false;
let lastX = 0;
let lastY = 0;
canvas.addEventListener('mousedown', e => {
    isDragging = true;
    lastX = e.clientX;
    lastY = e.clientY;
});
canvas.addEventListener('mousemove', e => {
    if (!isDragging) return;
    const dx = e.clientX - lastX;
    const dy = e.clientY - lastY;
    offsetX += dx;
    offsetY += dy;
    lastX = e.clientX;
    lastY = e.clientY;
});
canvas.addEventListener('mouseup', () => { isDragging = false; });
canvas.addEventListener('mouseout', () => { isDragging = false; });
canvas.addEventListener('wheel', e => {
    e.preventDefault();
    const delta = Math.sign(e.deltaY) * 0.1;
    zoom = Math.max(0.1, Math.min(5, zoom - delta));
});

function drawBodies(bodies) {
    // Clear canvas
    ctx.fillStyle = 'black';
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    bodies.forEach(body => {
        // Convert 3D coordinates to 2D screen (simple orthographic projection)
        const scale = 50 * zoom;
        const x = canvas.width / 2 + (body.x * scale) + offsetX;
        const y = canvas.height / 2 + (body.y * scale) + offsetY;
        const radius = Math.max(2, body.radius * 2 * zoom);
        // Assign a color based on name (deterministic hash)
        const color = stringToColor(body.name);
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, 2 * Math.PI);
        ctx.fill();
    });
}

function stringToColor(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
        hash = str.charCodeAt(i) + ((hash << 5) - hash);
    }
    let color = '#';
    for (let i = 0; i < 3; i++) {
        const value = (hash >> (i * 8)) & 0xFF;
        color += ('00' + value.toString(16)).slice(-2);
    }
    return color;
}

async function fetchState() {
    try {
        const res = await fetch('/solar-system/state');
        const data = await res.json();
        drawBodies(data);
    } catch (e) {
        // Silently ignore fetch errors to avoid console errors
    }
}

function animate() {
    requestAnimationFrame(animate);
    fetchState();
}
animate();
