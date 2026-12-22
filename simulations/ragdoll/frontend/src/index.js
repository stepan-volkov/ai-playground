/* Ragdoll Launch & Fall — thin canvas client.
 * Renders server-owned state only; sends control inputs back to the server.
 */

const POLL_MS = 100;
const SEGMENT_COLORS = {
    torso: '#4CAF50',
    arms: '#4EA8D8',
    legs: '#F4A261',
};

const canvas = document.getElementById('view');
const ctx = canvas.getContext('2d');

const elements = {
    loading: document.getElementById('loading'),
    status: document.getElementById('status'),
    fps: document.getElementById('fps-counter'),
    angle: document.getElementById('angle'),
    power: document.getElementById('power'),
    spin: document.getElementById('spin'),
    angleValue: document.getElementById('angle-value'),
    powerValue: document.getElementById('power-value'),
    spinValue: document.getElementById('spin-value'),
    launch: document.getElementById('launch'),
    playPause: document.getElementById('play-pause'),
    reset: document.getElementById('reset'),
    speedSlow: document.getElementById('speed-slow'),
    speedNormal: document.getElementById('speed-normal'),
    telemetryTime: document.getElementById('telemetry-time'),
    telemetryHeight: document.getElementById('telemetry-height'),
    telemetrySpeed: document.getElementById('telemetry-speed'),
    telemetryPeak: document.getElementById('telemetry-peak'),
    telemetryDistance: document.getElementById('telemetry-distance'),
    telemetryState: document.getElementById('telemetry-state'),
};

let latestState = null;
let lastError = null;
let fps = 0;
let fpsFrames = 0;
let fpsLastTime = performance.now();

// Camera (auto-fit view in world units; smoothly interpolated).
const view = { x0: 0, w: 60, h: 30, y0: 0 };

// Client-side motion trails (rendering only; physics state is server-owned).
const TRAIL_LENGTH = 24;
const trails = { head: [], chest: [], pelvis: [] };

const TRACKED = ['head', 'chest', 'pelvis'];

const nodeByName = (state) => {
    const map = new Map();
    for (const node of state.nodes) map.set(node.name, node);
    return map;
};

function resizeCanvas() {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(rect.width * dpr));
    canvas.height = Math.max(1, Math.round(rect.height * dpr));
    canvas.style.width = rect.width + 'px';
    canvas.style.height = rect.height + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function targetView(state) {
    const telemetry = state.telemetry || {};
    const maxH = telemetry.max_height || 0;
    const cmX = telemetry.cm_x || 0;
    const cmY = telemetry.cm_y || 0;
    if (!state.launched) {
        // Frame the launcher and the predicted arc before launch.
        let arcMaxX = 24;
        let arcMaxY = 10;
        if (state.preview && state.preview.length >= 2) {
            arcMaxX = 0;
            arcMaxY = 0;
            for (const p of state.preview) {
                if (p[0] > arcMaxX) arcMaxX = p[0];
                if (p[1] > arcMaxY) arcMaxY = p[1];
            }
            arcMaxX = Math.max(24, arcMaxX + 6);
            arcMaxY = Math.max(10, arcMaxY);
        }
        return { x0: 0, w: arcMaxX, h: Math.max(16, arcMaxY + 8) };
    }
    const w = Math.max(30, cmX + 22);
    const h = Math.max(16, Math.max(maxH, cmY) + 9);
    const x0 = Math.max(0, cmX - w * 0.4);
    return { x0, w, h };
}

function cameraTargets(state) {
    return targetView(state);
}

function worldToScreen(viewBox, x, y, cssW, cssH) {
    const bottomSpace = 34;
    const scale = Math.min(cssW / viewBox.w, (cssH - bottomSpace) / viewBox.h);
    const offsetX = (cssW - viewBox.w * scale) / 2;
    const offsetY = cssH - bottomSpace - viewBox.h * scale + (bottomSpace * 0.35);
    return {
        x: offsetX + (x - viewBox.x0) * scale,
        y: offsetY + viewBox.h * scale - y * scale,
        scale,
    };
}

function setStatus(message) {
    lastError = message;
    if (message) {
        elements.status.textContent = message;
        elements.status.style.display = 'block';
    } else {
        elements.status.style.display = 'none';
    }
}

async function postControl(action, payload) {
    const body = Object.assign({ action }, payload || {});
    try {
        const response = await fetch('/ragdoll/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            setStatus(data.error || 'Control rejected (' + response.status + ')');
            return null;
        }
        setStatus(null);
        return data;
    } catch (error) {
        setStatus('Could not reach the simulation server.');
        return null;
    }
}

let sliderTimer = null;
function debouncePreset() {
    clearTimeout(sliderTimer);
    sliderTimer = setTimeout(() => {
        const preset = {
            angle_deg: parseFloat(elements.angle.value),
            power_mps: parseFloat(elements.power.value),
            spin_rads: parseFloat(elements.spin.value),
        };
        postControl('set_preset', preset);
    }, 150);
}

function updateSliderLabels() {
    const angle = parseFloat(elements.angle.value);
    const power = parseFloat(elements.power.value);
    const spin = parseFloat(elements.spin.value);
    elements.angleValue.textContent = angle.toFixed(0) + '°';
    elements.powerValue.textContent = power.toFixed(1) + ' m/s';
    elements.spinValue.textContent = spin.toFixed(1) + ' rad/s';
}

async function poll() {
    try {
        const response = await fetch('/ragdoll/state', { cache: 'no-store' });
        if (!response.ok) throw new Error('status ' + response.status);
        const state = await response.json();
        state._pollTs = performance.now();
        latestState = state;
        lastError = null;
        elements.loading.style.display = 'none';
        elements.status.style.display = 'none';
    } catch (error) {
        const message = 'Reconnecting to /ragdoll/state…';
        if (lastError !== message) setStatus(message);
    }
}

function drawBackground(ctx, cssW, cssH) {
    const gradient = ctx.createLinearGradient(0, 0, 0, cssH);
    gradient.addColorStop(0, '#0d1220');
    gradient.addColorStop(0.55, '#1b2b3f');
    gradient.addColorStop(0.78, '#3a4a5f');
    gradient.addColorStop(1, '#0e1320');
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, cssW, cssH);

    // Faint stars (deterministic positions)
    ctx.fillStyle = 'rgba(230, 233, 240, 0.5)';
    for (let i = 0; i < 40; i++) {
        const sx = ((i * 197.3) % cssW);
        const sy = ((i * 89.7) % (cssH * 0.45));
        const r = 0.6 + ((i * 13) % 10) / 12;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fill();
    }

    // Soft sun glow in the upper sky
    const glow = ctx.createRadialGradient(
        cssW * 0.72, cssH * 0.14, 0, cssW * 0.72, cssH * 0.14, 260
    );
    glow.addColorStop(0, 'rgba(252, 211, 77, 0.15)');
    glow.addColorStop(1, 'rgba(252, 211, 77, 0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, cssW, cssH * 0.6);

    // Faint horizon glow
    ctx.fillStyle = 'rgba(124, 153, 200, 0.08)';
    ctx.fillRect(0, cssH * 0.62, cssW, cssH * 0.16);
}

function drawGround(ctx, viewBox, cssW, cssH, groundY) {
    const origin = worldToScreen(viewBox, 0, 0, cssW, cssH);
    const horizon = origin.y;

    // Dirt band below ground
    ctx.fillStyle = '#26343d';
    ctx.fillRect(0, horizon, cssW, cssH - horizon);
    // Grass line
    ctx.fillStyle = '#4CAF50';
    ctx.fillRect(0, horizon - 2, cssW, 3);

    // Distance markers every 5 meters
    ctx.strokeStyle = 'rgba(230, 233, 240, 0.35)';
    ctx.fillStyle = 'rgba(230, 233, 240, 0.75)';
    ctx.font = '11px Courier New, monospace';
    ctx.textAlign = 'center';
    const tickEvery = 5;
    for (let x = 0; x <= viewBox.x0 + viewBox.w; x += tickEvery) {
        if (x < 0) continue;
        const px = worldToScreen(viewBox, x, 0, cssW, cssH).x;
        if (px < -20 || px > cssW + 20) continue;
        ctx.beginPath();
        ctx.moveTo(px, horizon - 2);
        ctx.lineTo(px, horizon + 8);
        ctx.stroke();
        ctx.fillText(x + 'm', px, horizon + 16);
    }
}

function drawMountains(ctx, viewBox, cssW, cssH) {
    const horizon = worldToScreen(viewBox, 0, 0, cssW, cssH).y;
    const ridges = [
        { color: 'rgba(54, 70, 88, 0.5)', amp: 70, phase: 1.3 },
        { color: 'rgba(40, 52, 66, 0.7)', amp: 110, phase: 4.1 },
    ];
    for (const ridge of ridges) {
        ctx.fillStyle = ridge.color;
        ctx.beginPath();
        ctx.moveTo(-40, horizon);
        for (let x = -40; x <= cssW + 40; x += 26) {
            const t = x / cssW;
            const h = (Math.sin(t * 6.5 + ridge.phase) * 0.5 + 0.5) * ridge.amp + 14;
            ctx.lineTo(x, horizon - h);
        }
        ctx.lineTo(cssW + 40, horizon);
        ctx.closePath();
        ctx.fill();
    }
}

function drawLauncher(ctx, state, viewBox, cssW, cssH) {
    const launcher = state.launcher;
    const top = worldToScreen(viewBox, launcher.x, launcher.top_y, cssW, cssH);
    const base = worldToScreen(viewBox, launcher.x, 0, cssW, cssH);
    const scale = top.scale;
    const w = 2.4 * scale;
    const h = (base.y - top.y);

    ctx.fillStyle = '#5b6a7d';
    ctx.strokeStyle = '#8e9bb0';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(top.x - w / 2, top.y);
    ctx.lineTo(top.x + w / 2, top.y);
    ctx.lineTo(top.x + w / 2, base.y);
    ctx.lineTo(top.x - w / 2, base.y);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();

    // Highlight edge
    ctx.strokeStyle = '#FCD34D';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(top.x - w / 2, top.y);
    ctx.lineTo(top.x + w / 2, top.y);
    ctx.stroke();

    ctx.fillStyle = 'rgba(252, 211, 77, 0.85)';
    ctx.font = '11px Courier New, monospace';
    ctx.textAlign = 'center';
    ctx.fillText('LAUNCHER', top.x, top.y - 8);
}

function drawPreview(ctx, state, viewBox, cssW, cssH) {
    if (!state.preview || state.preview.length < 2) return;
    ctx.save();
    ctx.strokeStyle = 'rgba(252, 211, 77, 0.85)';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 6]);
    ctx.beginPath();
    for (let i = 0; i < state.preview.length; i++) {
        const p = worldToScreen(viewBox, state.preview[i][0], state.preview[i][1], cssW, cssH);
        if (i === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
    }
    ctx.stroke();
    ctx.setLineDash([]);
    const last = state.preview[state.preview.length - 1];
    const tip = worldToScreen(viewBox, last[0], last[1], cssW, cssH);
    ctx.fillStyle = 'rgba(252, 211, 77, 0.9)';
    ctx.beginPath();
    ctx.arc(tip.x, tip.y, 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
}

function drawTrails(ctx, state, viewBox, cssW, cssH) {
    const nodes = nodeByName(state);
    for (const name of TRACKED) {
        const trail = trails[name];
        if (trail.length < 2) continue;
        for (let i = 1; i < trail.length; i++) {
            const p0 = worldToScreen(viewBox, trail[i - 1].x, trail[i - 1].y, cssW, cssH);
            const p1 = worldToScreen(viewBox, trail[i].x, trail[i].y, cssW, cssH);
            const alpha = i / trail.length;
            ctx.strokeStyle = `rgba(124, 192, 255, ${alpha * 0.45})`;
            ctx.lineWidth = 2 + alpha * 3;
            ctx.lineCap = 'round';
            ctx.beginPath();
            ctx.moveTo(p0.x, p0.y);
            ctx.lineTo(p1.x, p1.y);
            ctx.stroke();
        }
        const p = worldToScreen(viewBox, nodes.get(name).x, nodes.get(name).y, cssW, cssH);
        ctx.fillStyle = 'rgba(124, 192, 255, 0.6)';
        ctx.beginPath();
        ctx.arc(p.x, p.y, 2.5, 0, Math.PI * 2);
        ctx.fill();
    }
}

function segmentColor(a, b) {
    // Return a palette color for a bone pair.
    const torsoBones = new Set(['head', 'neck', 'chest', 'pelvis']);
    const legBones = new Set(['thigh_l', 'thigh_r', 'shin_l', 'shin_r']);
    if (torsoBones.has(a) && torsoBones.has(b)) return SEGMENT_COLORS.torso;
    if (legBones.has(a) || legBones.has(b)) return SEGMENT_COLORS.legs;
    if (['upper_arm_l', 'upper_arm_r', 'forearm_l', 'forearm_r'].includes(a) ||
        ['upper_arm_l', 'upper_arm_r', 'forearm_l', 'forearm_r'].includes(b)) {
        return SEGMENT_COLORS.arms;
    }
    return SEGMENT_COLORS.torso;
}

function drawRagdoll(ctx, state, viewBox, cssW, cssH) {
    const nodes = nodeByName(state);
    const bonds = state.bonds;

    // Bones as thick lines
    for (const bond of bonds) {
        const a = nodes.get(bond.a);
        const b = nodes.get(bond.b);
        if (!a || !b) continue;
        const pa = worldToScreen(viewBox, a.x, a.y, cssW, cssH);
        const pb = worldToScreen(viewBox, b.x, b.y, cssW, cssH);
        ctx.strokeStyle = segmentColor(bond.a, bond.b);
        ctx.lineWidth = Math.max(2, 4 * ((pa.scale + pb.scale) / 2) / 40);
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.stroke();
    }

    // Head (drawn above bones)
    const head = nodes.get('head');
    if (head) {
        const p = worldToScreen(viewBox, head.x, head.y, cssW, cssH);
        const r = Math.max(6, head.r * p.scale);
        ctx.fillStyle = '#E8B4B8';
        ctx.strokeStyle = '#8a5a5d';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        // Eyes
        ctx.fillStyle = '#2b1c1f';
        const eyeOffset = r * 0.32;
        const eyeR = Math.max(1.2, r * 0.13);
        ctx.beginPath();
        ctx.arc(p.x - eyeOffset, p.y - r * 0.15, eyeR, 0, Math.PI * 2);
        ctx.arc(p.x + eyeOffset, p.y - r * 0.15, eyeR, 0, Math.PI * 2);
        ctx.fill();
    }

    // Joints
    for (const node of state.nodes) {
        const p = worldToScreen(viewBox, node.x, node.y, cssW, cssH);
        const r = Math.max(3, node.r * p.scale * 0.55);
        ctx.fillStyle = '#111a26';
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.85)';
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
    }
}

function updateHud(state) {
    // Telemetry
    elements.telemetryTime.textContent = state.sim_time.toFixed(2) + ' s';
    elements.telemetryHeight.textContent = state.telemetry.height.toFixed(2) + ' m';
    elements.telemetrySpeed.textContent = state.telemetry.speed.toFixed(1) + ' m/s';
    elements.telemetryPeak.textContent = state.telemetry.peak_impact_g.toFixed(1) + ' g';
    elements.telemetryDistance.textContent = state.telemetry.distance.toFixed(1) + ' m';

    // State label
    let stateLabel = 'Ready';
    if (state.settled) stateLabel = 'Settled';
    else if (!state.launched) stateLabel = 'Standing';
    else if (state.paused) stateLabel = 'Paused';
    else stateLabel = 'In Flight';
    elements.telemetryState.textContent = stateLabel;

    // Buttons
    elements.playPause.textContent = state.paused ? 'Resume' : 'Pause';
    elements.playPause.classList.toggle('resume', state.paused);

    const slow = state.speed <= 0.26;
    const normal = Math.abs(state.speed - 1.0) < 0.01;
    elements.speedSlow.classList.toggle('active', slow);
    elements.speedNormal.classList.toggle('active', normal);

    // Sliders reflect current preset (after server round-trip)
    if (document.activeElement !== elements.angle) elements.angle.value = state.preset.angle_deg;
    if (document.activeElement !== elements.power) elements.power.value = state.preset.power_mps;
    if (document.activeElement !== elements.spin) elements.spin.value = state.preset.spin_rads;
    updateSliderLabels();
}

function render() {
    const rect = canvas.parentElement.getBoundingClientRect();
    const cssW = rect.width;
    const cssH = rect.height;

    drawBackground(ctx, cssW, cssH);

    if (!latestState) {
        ctx.fillStyle = '#FCD34D';
        ctx.font = '16px Courier New, monospace';
        ctx.textAlign = 'center';
        ctx.fillText('Waiting for server state…', cssW / 2, cssH / 2);
        requestAnimationFrame(render);
        return;
    }

    const state = latestState;
    const target = cameraTargets(state);
    view.x0 += (target.x0 - view.x0) * 0.12;
    view.w += (target.w - view.w) * 0.12;
    view.h += (target.h - view.h) * 0.12;

    // Sample trails (once per frame, dedup by position)
    const nodes = nodeByName(state);
    for (const name of TRACKED) {
        const node = nodes.get(name);
        if (!node) continue;
        const last = trails[name][trails[name].length - 1];
        if (!last || Math.hypot(last.x - node.x, last.y - node.y) > 0.03) {
            trails[name].push({ x: node.x, y: node.y });
            if (trails[name].length > TRAIL_LENGTH) trails[name].shift();
        }
    }

    drawMountains(ctx, view, cssW, cssH);
    drawGround(ctx, view, cssW, cssH, 0);
    drawLauncher(ctx, state, view, cssW, cssH);
    drawPreview(ctx, state, view, cssW, cssH);
    drawTrails(ctx, state, view, cssW, cssH);
    drawRagdoll(ctx, state, view, cssW, cssH);

    // FPS counter
    fpsFrames += 1;
    const now = performance.now();
    if (now - fpsLastTime >= 500) {
        fps = Math.round(fpsFrames * 1000 / (now - fpsLastTime));
        fpsFrames = 0;
        fpsLastTime = now;
        elements.fps.textContent = 'FPS: ' + fps;
    }

    updateHud(state);

    requestAnimationFrame(render);
}

// ----------------------------------------------------------------------
// Events (controls are buttons/sliders; mouse/keyboard mirror them)
// ----------------------------------------------------------------------

const angleEl = elements.angle;
const powerEl = elements.power;
const spinEl = elements.spin;

[angleEl, powerEl, spinEl].forEach((el) => {
    el.addEventListener('input', () => {
        updateSliderLabels();
        debouncePreset();
    });
});

elements.launch.addEventListener('click', () => {
    for (const key of Object.keys(trails)) trails[key] = [];
    postControl('launch');
});

elements.playPause.addEventListener('click', () => {
    const paused = latestState ? latestState.paused : false;
    postControl(paused ? 'resume' : 'pause');
});

elements.reset.addEventListener('click', () => {
    // Reset trails so the view starts fresh
    for (const key of Object.keys(trails)) trails[key] = [];
    postControl('reset');
});

elements.speedSlow.addEventListener('click', () => postControl('speed', { speed: 0.25 }));

elements.speedNormal.addEventListener('click', () => postControl('speed', { speed: 1.0 }));

window.addEventListener('keydown', (e) => {
    if (e.target.matches('input, textarea, select, button')) return;
    if (e.code === 'Space') {
        e.preventDefault();
        const paused = latestState ? latestState.paused : false;
        postControl(paused ? 'resume' : 'pause');
    } else if (e.code === 'KeyL') {
        for (const key of Object.keys(trails)) trails[key] = [];
        postControl('launch');
    } else if (e.code === 'KeyR') {
        for (const key of Object.keys(trails)) trails[key] = [];
        postControl('reset');
    } else if (e.code === 'KeyS') {
        postControl('speed', { speed: 0.25 });
    } else if (e.code === 'Digit1') {
        postControl('speed', { speed: 1.0 });
    }
});

window.addEventListener('resize', resizeCanvas);

updateSliderLabels();
resizeCanvas();
setInterval(poll, POLL_MS);
requestAnimationFrame(render);
