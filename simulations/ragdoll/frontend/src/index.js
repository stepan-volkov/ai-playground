/* Ragdoll Launch & Fall — thin canvas client.
 * Renders server-owned state only; sends control inputs back to the server.
 */

const POLL_MS = 100;

// Limb palettes (front vs back layer — back is darker for depth).
const PALETTE = {
    torso: { base: '#4CAF50', dark: '#3A8A44', light: '#6FD07C', rim: '#1E4626' },
    torsoBack: { base: '#2E7D43', dark: '#1F5A30', light: '#47A35C', rim: '#14301D' },
    arms: { base: '#4EA8D8', dark: '#3A83AB', light: '#74BEE8', rim: '#17364B' },
    armsBack: { base: '#33698C', dark: '#224A64', light: '#478CAA', rim: '#0F1E2A' },
    legs: { base: '#F4A261', dark: '#D38344', light: '#FFB98B', rim: '#4A2A12' },
    legsBack: { base: '#9C6234', dark: '#734729', light: '#B47A48', rim: '#2E1A0A' },
};
const SKIN = { base: '#E8B4B8', dark: '#B56E76', rim: '#8a5a5d' };
const HELMET = { base: '#607D8B', dark: '#38505C', visor: '#0B1C2C', rim: '#26343B' };
const DAMAGE_COLORS = { 1: '#FBBF24', 2: '#F97316', 3: '#EF4444' };

const TRACKED = ['head', 'upper_chest', 'pelvis'];

const canvas = document.getElementById('view');
const ctx = canvas.getContext('2d');

const elements = {
    loading: document.getElementById('loading'),
    status: document.getElementById('status'),
    fps: document.getElementById('fps-counter'),
    arena: document.getElementById('arena-select'),
    arenaCaption: document.getElementById('arena-caption'),
    angle: document.getElementById('angle'),
    power: document.getElementById('power'),
    spin: document.getElementById('spin'),
    angleValue: document.getElementById('angle-value'),
    powerValue: document.getElementById('power-value'),
    spinValue: document.getElementById('spin-value'),
    helmet: document.getElementById('helmet-toggle'),
    launch: document.getElementById('launch'),
    playPause: document.getElementById('play-pause'),
    reset: document.getElementById('reset'),
    speedSlow: document.getElementById('speed-slow'),
    speedNormal: document.getElementById('speed-normal'),
    reportToggle: document.getElementById('report-toggle'),
    damageCard: document.getElementById('damage-card'),
    damageCaption: document.getElementById('damage-caption'),
    damageScore: document.getElementById('damage-score'),
    damagePeakG: document.getElementById('damage-peak-g'),
    damageSmashed: document.getElementById('damage-smashed'),
    damageLimbList: document.getElementById('damage-limb-list'),
    damageClose: document.getElementById('damage-close'),
    damageRelaunch: document.getElementById('damage-relaunch'),
    damageDisclaimer: document.getElementById('damage-disclaimer'),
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
const view = { x0: 0, w: 40, h: 20 };

// Client-side motion-blur trails (rendering only; physics is server-owned).
const TRAIL_LENGTH = 26;
const trails = { head: [], upper_chest: [], pelvis: [] };

// Damage-report card visibility. Dismissal resets on launch/reset.
let reportPinned = false;
let reportDismissed = false;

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
    const extent = (state.arena && state.arena.extent) || 28;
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
                if (p.x > arcMaxX) arcMaxX = p.x;
                if (p.y > arcMaxY) arcMaxY = p.y;
            }
            arcMaxX = Math.max(24, arcMaxX + 6);
            arcMaxY = Math.max(10, arcMaxY);
        }
        return { x0: 0, w: arcMaxX, h: Math.max(16, arcMaxY + 8) };
    }
    const w = Math.max(30, Math.min(extent + 8, cmX + 26));
    const h = Math.max(16, Math.max(maxH, cmY) + 10);
    const x0 = Math.max(0, Math.min(Math.max(0, extent - w + 8), cmX - w * 0.42));
    return { x0, w, h };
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

// ----------------------------------------------------------------------
// Canvas drawing
// ----------------------------------------------------------------------

function drawBackground(ctx, cssW, cssH) {
    const gradient = ctx.createLinearGradient(0, 0, 0, cssH);
    gradient.addColorStop(0, '#0d1220');
    gradient.addColorStop(0.55, '#1b2b3f');
    gradient.addColorStop(0.78, '#3a4a5f');
    gradient.addColorStop(1, '#0e1320');
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, cssW, cssH);

    ctx.fillStyle = 'rgba(230, 233, 240, 0.5)';
    for (let i = 0; i < 40; i++) {
        const sx = ((i * 197.3) % cssW);
        const sy = ((i * 89.7) % (cssH * 0.45));
        const r = 0.6 + ((i * 13) % 10) / 12;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fill();
    }

    const glow = ctx.createRadialGradient(
        cssW * 0.72, cssH * 0.14, 0, cssW * 0.72, cssH * 0.14, 260
    );
    glow.addColorStop(0, 'rgba(252, 211, 77, 0.15)');
    glow.addColorStop(1, 'rgba(252, 211, 77, 0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, cssW, cssH * 0.6);

    ctx.fillStyle = 'rgba(124, 153, 200, 0.08)';
    ctx.fillRect(0, cssH * 0.62, cssW, cssH * 0.16);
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

function drawGround(ctx, viewBox, cssW, cssH) {
    const horizon = worldToScreen(viewBox, 0, 0, cssW, cssH).y;

    ctx.fillStyle = '#26343d';
    ctx.fillRect(0, horizon, cssW, cssH - horizon);
    ctx.fillStyle = '#4CAF50';
    ctx.fillRect(0, horizon - 2, cssW, 3);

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

function drawObb(ctx, viewBox, cssW, cssH, obb) {
    const center = worldToScreen(viewBox, obb.x, obb.y, cssW, cssH);
    const angle = -(obb.angle_deg || 0) * Math.PI / 180; // canvas y-axis flip
    const w = obb.w * center.scale;
    const h = obb.h * center.scale;
    const isRamp = Math.abs(obb.angle_deg || 0) > 0.5;
    const isPad = !isRamp && obb.h < 0.5;

    ctx.save();
    ctx.translate(center.x, center.y);
    ctx.rotate(angle);

    if (isPad) {
        ctx.fillStyle = '#2E5EAA';
        ctx.strokeStyle = '#6EA8FE';
    } else if (isRamp) {
        ctx.fillStyle = '#7A5A3C';
        ctx.strokeStyle = '#A87952';
    } else {
        ctx.fillStyle = '#566273';
        ctx.strokeStyle = '#8b98ac';
    }
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.rect(-w / 2, -h / 2, w, h);
    ctx.fill();
    ctx.stroke();

    ctx.strokeStyle = isPad ? '#9CC3FF' : 'rgba(255,255,255,0.35)';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(-w / 2 + 2, -h / 2 + 2);
    ctx.lineTo(w / 2 - 2, -h / 2 + 2);
    ctx.stroke();

    ctx.restore();
}

function drawWall(ctx, viewBox, cssW, cssH, wall) {
    for (const panel of wall.panels) {
        const p = worldToScreen(viewBox, panel.x, panel.y, cssW, cssH);
        const w = panel.w * p.scale;
        const h = panel.h * p.scale;
        if (panel.broken) {
            ctx.strokeStyle = 'rgba(255,255,255,0.12)';
            ctx.lineWidth = 1;
            ctx.setLineDash([4, 4]);
            ctx.strokeRect(p.x - w / 2, p.y - h / 2, w, h);
            ctx.setLineDash([]);
            continue;
        }
        const brick = wall.material === 'brick';
        if (brick) {
            ctx.fillStyle = '#B5654A';
            ctx.fillRect(p.x - w / 2, p.y - h / 2, w, h);
            ctx.strokeStyle = 'rgba(90, 45, 30, 0.75)';
            ctx.lineWidth = 1.5;
            const rows = 4;
            for (let r = 1; r < rows; r++) {
                const yy = p.y - h / 2 + (h * r) / rows;
                ctx.beginPath();
                ctx.moveTo(p.x - w / 2, yy);
                ctx.lineTo(p.x + w / 2, yy);
                ctx.stroke();
            }
            for (let r = 0; r < rows; r++) {
                const yy = p.y - h / 2 + (h * r) / rows;
                const offset = (r % 2) * (w / 4);
                for (let c = 1; c < 3; c++) {
                    const xx = p.x - w / 2 + offset + (w * c) / 3;
                    ctx.beginPath();
                    ctx.moveTo(xx, yy);
                    ctx.lineTo(xx, yy + h / rows);
                    ctx.stroke();
                }
            }
            ctx.strokeStyle = '#6E3B26';
            ctx.lineWidth = 1.5;
            ctx.strokeRect(p.x - w / 2, p.y - h / 2, w, h);
        } else {
            ctx.globalAlpha = 0.75;
            ctx.fillStyle = '#7DD3FC';
            ctx.fillRect(p.x - w / 2, p.y - h / 2, w, h);
            ctx.globalAlpha = 1.0;
            ctx.strokeStyle = '#2E86AB';
            ctx.lineWidth = 1.5;
            ctx.strokeRect(p.x - w / 2, p.y - h / 2, w, h);
            ctx.strokeStyle = 'rgba(255,255,255,0.55)';
            ctx.beginPath();
            ctx.moveTo(p.x - w / 2 + 3, p.y + h / 2 - 3);
            ctx.lineTo(p.x + w / 2 - 3, p.y - h / 2 + 3);
            ctx.stroke();
        }
    }
}

function drawSpinner(ctx, viewBox, cssW, cssH, spinner) {
    const pivot = worldToScreen(viewBox, spinner.pivot_x, spinner.pivot_y, cssW, cssH);
    const tip = worldToScreen(viewBox, spinner.tip_x, spinner.tip_y, cssW, cssH);
    const radius = spinner.radius * pivot.scale;

    // Link plate (pivot disc)
    ctx.fillStyle = '#37424F';
    ctx.strokeStyle = '#8b98ac';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(pivot.x, pivot.y, Math.max(4, radius * 1.5), 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();

    // Beam
    ctx.lineCap = 'round';
    ctx.strokeStyle = '#E8C06A';
    ctx.lineWidth = Math.max(3, radius * 2);
    ctx.beginPath();
    ctx.moveTo(pivot.x, pivot.y);
    ctx.lineTo(tip.x, tip.y);
    ctx.stroke();
    ctx.strokeStyle = '#7A5A1E';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(pivot.x, pivot.y);
    ctx.lineTo(tip.x, tip.y);
    ctx.stroke();

    // Tangential arrow near the tip
    const dirx = tip.x - pivot.x;
    const diry = tip.y - pivot.y;
    const len = Math.hypot(dirx, diry);
    if (len > 1e-6) {
        const ux = dirx / len;
        const uy = diry / len;
        const tx = -uy;
        const ty = ux;
        const sign = spinner.omega >= 0 ? 1 : -1;
        const midx = pivot.x + ux * len * 0.72;
        const midy = pivot.y + uy * len * 0.72;
        const ax = midx + tx * 16 * sign;
        const ay = midy + ty * 16 * sign;
        ctx.strokeStyle = 'rgba(252,211,77,0.85)';
        ctx.fillStyle = 'rgba(252,211,77,0.85)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(midx, midy);
        ctx.lineTo(ax, ay);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(ax + tx * 5 * sign - uy * 6, ay + ty * 5 * sign + ux * 6);
        ctx.lineTo(ax, ay);
        ctx.lineTo(ax + tx * 5 * sign + uy * 6, ay + ty * 5 * sign - ux * 6);
        ctx.closePath();
        ctx.fill();
    }
    ctx.fillStyle = '#FCD34D';
    ctx.beginPath();
    ctx.arc(pivot.x, pivot.y, Math.max(2.5, radius * 0.5), 0, Math.PI * 2);
    ctx.fill();
}

function drawProp(ctx, viewBox, cssW, cssH, prop) {
    const p = worldToScreen(viewBox, prop.x, prop.y, cssW, cssH);
    if (prop.type === 'barrel') {
        const r = prop.radius * p.scale;
        ctx.fillStyle = '#C97544';
        ctx.strokeStyle = '#5b3218';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.strokeStyle = 'rgba(255,235,200,0.5)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r * 0.62, -0.6, Math.PI + 0.6);
        ctx.stroke();
        ctx.strokeStyle = 'rgba(90,45,26,0.8)';
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(p.x - r * 0.55, p.y);
        ctx.lineTo(p.x + r * 0.55, p.y);
        ctx.stroke();
        return;
    }
    // Crate (rotated rectangle)
    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.rotate(-(prop.angle_deg || 0) * Math.PI / 180);
    const w = prop.w * p.scale;
    const h = prop.h * p.scale;
    ctx.fillStyle = '#A3714A';
    ctx.strokeStyle = '#5b3d22';
    ctx.lineWidth = 2;
    ctx.fillRect(-w / 2, -h / 2, w, h);
    ctx.strokeRect(-w / 2, -h / 2, w, h);
    ctx.strokeStyle = 'rgba(70,45,25,0.7)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(-w / 2, -h / 2);
    ctx.lineTo(w / 2, h / 2);
    ctx.moveTo(w / 2, -h / 2);
    ctx.lineTo(-w / 2, h / 2);
    ctx.stroke();
    ctx.restore();
}

function drawDebris(ctx, viewBox, cssW, cssH, debris) {
    const p = worldToScreen(viewBox, debris.x, debris.y, cssW, cssH);
    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.rotate(-(debris.angle_deg || 0) * Math.PI / 180);
    ctx.globalAlpha = Math.max(0, Math.min(1, debris.alpha));
    const w = Math.max(2, debris.w * p.scale);
    const h = Math.max(2, debris.h * p.scale);
    ctx.fillStyle = debris.color;
    ctx.fillRect(-w / 2, -h / 2, w, h);
    ctx.restore();
    ctx.globalAlpha = 1.0;
}

function drawPreview(ctx, state, viewBox, cssW, cssH) {
    if (!state.preview || state.preview.length < 2) return;
    ctx.save();
    ctx.strokeStyle = 'rgba(252, 211, 77, 0.85)';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 6]);
    ctx.beginPath();
    for (let i = 0; i < state.preview.length; i++) {
        const p = worldToScreen(viewBox, state.preview[i].x, state.preview[i].y, cssW, cssH);
        if (i === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
    }
    ctx.stroke();
    ctx.setLineDash([]);
    const last = state.preview[state.preview.length - 1];
    const tip = worldToScreen(viewBox, last.x, last.y, cssW, cssH);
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
            ctx.strokeStyle = 'rgba(124, 192, 255, ' + (alpha * 0.45).toFixed(3) + ')';
            ctx.lineWidth = 2 + alpha * 3;
            ctx.lineCap = 'round';
            ctx.beginPath();
            ctx.moveTo(p0.x, p0.y);
            ctx.lineTo(p1.x, p1.y);
            ctx.stroke();
        }
        const node = nodes.get(name);
        if (!node) continue;
        const p = worldToScreen(viewBox, node.x, node.y, cssW, cssH);
        ctx.fillStyle = 'rgba(124, 192, 255, 0.6)';
        ctx.beginPath();
        ctx.arc(p.x, p.y, 2.5, 0, Math.PI * 2);
        ctx.fill();
    }
}

const TORSO_NODES = new Set(['head', 'neck', 'upper_chest', 'ribcage', 'pelvis']);
const BACK_BONES = new Set(['thigh_l', 'shin_l', 'foot_l', 'upper_arm_l', 'forearm_l', 'hand_l']);

function isBackBone(aName, bName) {
    return BACK_BONES.has(aName) || BACK_BONES.has(bName);
}

function paletteFor(aName, bName, isBack) {
    const isLeg = (name) => new Set(['thigh_l', 'thigh_r', 'shin_l', 'shin_r', 'foot_l', 'foot_r']).has(name);
    const isArm = (name) => new Set(['shoulder_l', 'shoulder_r', 'upper_arm_l', 'upper_arm_r', 'forearm_l', 'forearm_r', 'hand_l', 'hand_r']).has(name);
    const a = aName;
    const b = bName;
    const isLegBone = isLeg(a) || isLeg(b);
    const isArmBone = isArm(a) || isArm(b);
    if (isLegBone) return isBack ? PALETTE.legsBack : PALETTE.legs;
    if (isArmBone) return isBack ? PALETTE.armsBack : PALETTE.arms;
    return isBack ? PALETTE.torsoBack : PALETTE.torso;
}

function drawCapsule(aScreen, bScreen, radiusScreen, palette) {
    const width = Math.max(3, radiusScreen * 2);
    ctx.lineCap = 'round';
    ctx.strokeStyle = palette.rim;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(aScreen.x, aScreen.y);
    ctx.lineTo(bScreen.x, bScreen.y);
    ctx.stroke();
    const grad = ctx.createLinearGradient(aScreen.x, aScreen.y, bScreen.x, bScreen.y);
    grad.addColorStop(0, palette.light);
    grad.addColorStop(0.45, palette.base);
    grad.addColorStop(1, palette.dark);
    ctx.strokeStyle = grad;
    ctx.lineWidth = width * 0.72;
    ctx.beginPath();
    ctx.moveTo(aScreen.x, aScreen.y);
    ctx.lineTo(bScreen.x, bScreen.y);
    ctx.stroke();
}

function drawRagdoll(ctx, state, viewBox, cssW, cssH) {
    const nodes = nodeByName(state);
    const damage = state.damage || {};

    const bonds = (state.bonds || []).map((bond) => {
        const a = nodes.get(bond.a);
        const b = nodes.get(bond.b);
        if (!a || !b) return null;
        return { a, b };
    }).filter(Boolean);

    const torsoBones = bonds.filter((b) => TORSO_NODES.has(b.a.name) && TORSO_NODES.has(b.b.name));
    // Left-side limb bones are drawn darker (back layer); right-side in front.
    const backBones = bonds.filter((b) => BACK_BONES.has(b.a.name) || BACK_BONES.has(b.b.name));
    const frontBones = bonds.filter((b) => !torsoBones.includes(b) && !backBones.includes(b));

    function drawBone(bone) {
        const pa = worldToScreen(viewBox, bone.a.x, bone.a.y, cssW, cssH);
        const pb = worldToScreen(viewBox, bone.b.x, bone.b.y, cssW, cssH);
        const radius = Math.max(bone.a.r, bone.b.r);
        const scale = (pa.scale + pb.scale) / 2;
        const isBack = isBackBone(bone.a.name, bone.b.name);
        const palette = paletteFor(bone.a.name, bone.b.name, isBack);
        drawCapsule(pa, pb, radius * scale, palette);
        // Injury tint over the capsule
        const level = Math.max(
            (damage[bone.a.name] || {}).level || 0,
            (damage[bone.b.name] || {}).level || 0
        );
        if (level > 0) {
            const color = DAMAGE_COLORS[level] || '#EF4444';
            ctx.strokeStyle = color;
            ctx.globalAlpha = 0.65;
            ctx.lineWidth = Math.max(2, radius * scale * 0.9);
            ctx.lineCap = 'round';
            ctx.beginPath();
            ctx.moveTo(pa.x, pa.y);
            ctx.lineTo(pb.x, pb.y);
            ctx.stroke();
            ctx.globalAlpha = 1.0;
        }
    }

    backBones.forEach(drawBone);
    torsoBones.forEach(drawBone);
    frontBones.forEach(drawBone);

    // Joint caps on every node (before head).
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

    // Head with orientation tracking + helmet/visor.
    const head = nodes.get('head');
    const neck = nodes.get('neck');
    if (head && neck) {
        const p = worldToScreen(viewBox, head.x, head.y, cssW, cssH);
        const neckP = worldToScreen(viewBox, neck.x, neck.y, cssW, cssH);
        const r = Math.max(6, head.r * p.scale);
        const angle = Math.atan2(neckP.y - p.y, neckP.x - p.x); // head -> neck direction
        const headLevel = (damage['head'] || {}).level || 0;

        ctx.fillStyle = SKIN.base;
        ctx.strokeStyle = SKIN.rim;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(angle);

        if (state.helmet) {
            // Helmet: cap over the top half + visor.
            ctx.fillStyle = HELMET.base;
            ctx.strokeStyle = HELMET.rim;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(0, 0, r * 1.06, Math.PI * 0.75, Math.PI * 1.95);
            ctx.lineTo(r * 1.06, 0);
            ctx.lineTo(-r * 1.06, 0);
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
            // Visor
            ctx.fillStyle = HELMET.visor;
            ctx.beginPath();
            ctx.arc(0, r * 0.28, r * 0.66, -0.35, Math.PI + 0.35);
            ctx.closePath();
            ctx.fill();
            // Visor glint
            ctx.fillStyle = 'rgba(180, 225, 255, 0.55)';
            ctx.beginPath();
            ctx.arc(-r * 0.25, r * 0.22, r * 0.16, 0, Math.PI * 2);
            ctx.fill();
        } else {
            // Eyes (tracked head orientation)
            ctx.fillStyle = '#2b1c1f';
            const eyeOffset = r * 0.34;
            const eyeR = Math.max(1.2, r * 0.14);
            ctx.beginPath();
            ctx.arc(-eyeOffset, -r * 0.18, eyeR, 0, Math.PI * 2);
            ctx.arc(eyeOffset, -r * 0.18, eyeR, 0, Math.PI * 2);
            ctx.fill();
        }
        ctx.restore();

        if (headLevel > 0) {
            ctx.strokeStyle = DAMAGE_COLORS[headLevel];
            ctx.globalAlpha = 0.85;
            ctx.lineWidth = 2.5;
            ctx.beginPath();
            ctx.arc(p.x, p.y, r + 2, 0, Math.PI * 2);
            ctx.stroke();
            ctx.globalAlpha = 1.0;
        }
    }

    // Injury glow + impact flashes on top of everything.
    for (const node of state.nodes) {
        const d = damage[node.name];
        if (!d) continue;
        const flash = d.flash || 0;
        const level = d.level || 0;
        const p = worldToScreen(viewBox, node.x, node.y, cssW, cssH);
        if (level > 0) {
            const color = DAMAGE_COLORS[level] || '#EF4444';
            const r = node.r * p.scale * (2.1 + flash * 1.2);
            ctx.fillStyle = color;
            ctx.globalAlpha = 0.16 + 0.18 * flash;
            ctx.beginPath();
            ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
            ctx.fill();
            ctx.globalAlpha = 1.0;
        }
        if (flash > 0.02) {
            ctx.fillStyle = '#FFF3C4';
            ctx.globalAlpha = Math.min(0.85, flash * 0.9);
            ctx.beginPath();
            ctx.arc(p.x, p.y, Math.max(3, node.r * p.scale * 1.6), 0, Math.PI * 2);
            ctx.fill();
            ctx.globalAlpha = 1.0;
        }
    }
}

// ----------------------------------------------------------------------
// Damage report card (DOM)
// ----------------------------------------------------------------------

const CONDITION_BADGE_LABEL = {
    'Uninjured': 'Uninjured',
    'Bruised': 'Bruised',
    'Sprained / Strained': 'Sprained / Strained',
    'Fractured': 'Fractured',
};
const CONDITION_BADGE_CLASS = {
    'Uninjured': 0,
    'Bruised': 1,
    'Sprained / Strained': 2,
    'Fractured': 3,
};

function cardVisible(state) {
    if (reportPinned) return true;
    return state.settled && !reportDismissed;
}

function renderDamageCard(state) {
    const card = elements.damageCard;
    if (!cardVisible(state)) {
        card.hidden = true;
        return;
    }
    card.hidden = false;
    const report = state.damage_report || {};
    const perLimb = report.per_limb || [];
    const injured = perLimb.filter((z) => z.condition !== 'Uninjured');

    elements.damageCaption.textContent = state.settled
        ? 'Settled — inspect the injury breakdown.'
        : 'Updated live — still in flight.';
    elements.damageScore.textContent = (report.total_score || 0).toFixed(1);
    elements.damagePeakG.textContent = (report.peak_g || 0).toFixed(1) + ' g';
    elements.damageSmashed.textContent = String(report.obstacles_smashed || 0);

    const parts = [];
    parts.push(
        '<div class="limb"><div><div class="zone">' +
        (injured.length ? 'Injured parts' : 'No injuries') +
        '</div><div class="nodes-count">' +
        (injured.length ? injured.length + ' of ' + perLimb.length + ' zones' : 'all zones healthy') +
        '</div></div><span class="badge ' + (injured.length ? 'badge-1' : 'badge-0') + '">' +
        (injured.length ? 'ATTENTION' : 'CLEAN') +
        '</span></div>'
    );

    const sorted = [...perLimb].sort((a, b) => (b.level || 0) - (a.level || 0));
    for (const zone of sorted) {
        const label = CONDITION_BADGE_LABEL[zone.condition] || zone.condition;
        const cls = 'badge-' + (CONDITION_BADGE_CLASS[zone.condition] || 0);
        parts.push(
            '<div class="limb"><div><div class="zone">' + zone.zone + '</div><div class="nodes-count">' +
            zone.nodes + ' segment' + (zone.nodes === 1 ? '' : 's') + ' · score ' + zone.score.toFixed(1) +
            '</div></div><span class="badge ' + cls + '">' + label + '</span></div>'
        );
    }
    elements.damageLimbList.innerHTML = parts.join('');

    const dist = (report.distance || 0).toFixed(1);
    const impacts = (state.stats || {}).impacts || 0;
    elements.damageDisclaimer.textContent =
        'Distance ' + dist + ' m · ' + impacts + ' impacts · ' + (report.obstacles_smashed || 0) + ' obstacles smashed';
    elements.reportToggle.textContent = reportPinned || state.settled ? 'Hide Report' : 'Report';
}

// ----------------------------------------------------------------------
// HUD
// ----------------------------------------------------------------------

function updateHud(state) {
    elements.telemetryTime.textContent = state.sim_time.toFixed(2) + ' s';
    elements.telemetryHeight.textContent = state.telemetry.height.toFixed(2) + ' m';
    elements.telemetrySpeed.textContent = state.telemetry.speed.toFixed(1) + ' m/s';
    elements.telemetryPeak.textContent = state.telemetry.peak_impact_g.toFixed(1) + ' g';
    elements.telemetryDistance.textContent = state.telemetry.distance.toFixed(1) + ' m';

    let stateLabel = 'Ready';
    if (state.settled) stateLabel = 'Settled';
    else if (!state.launched) stateLabel = 'Standing';
    else if (state.paused) stateLabel = 'Paused';
    else stateLabel = 'In Flight';
    elements.telemetryState.textContent = stateLabel;

    elements.playPause.textContent = state.paused ? 'Resume' : 'Pause';
    elements.playPause.classList.toggle('resume', state.paused);

    const slow = state.speed <= 0.26;
    const normal = Math.abs(state.speed - 1) < 0.01;
    elements.speedSlow.classList.toggle('active', slow);
    elements.speedNormal.classList.toggle('active', normal);
}

// ----------------------------------------------------------------------
// Frame loop
// ----------------------------------------------------------------------

function pushTrails(state) {
    const nodes = nodeByName(state);
    const spinning = state.launched && !state.paused && !state.settled;
    if (!spinning && state.telemetry.speed < 5) return;
    for (const name of TRACKED) {
        const node = nodes.get(name);
        if (!node) continue;
        const last = trails[name][trails[name].length - 1];
        if (last && Math.hypot(node.x - last.x, node.y - last.y) < 0.02) continue;
        trails[name].push({ x: node.x, y: node.y });
        if (trails[name].length > TRAIL_LENGTH) trails[name].shift();
    }
}

function clearTrails() {
    for (const name of TRACKED) trails[name].length = 0;
}

function render() {
    // FPS
    fpsFrames++;
    const now = performance.now();
    const elapsed = now - fpsLastTime;
    if (elapsed >= 500) {
        fps = Math.round((fpsFrames * 1000) / elapsed);
        fpsFrames = 0;
        fpsLastTime = now;
        elements.fps.textContent = 'FPS: ' + fps;
    }

    const cssW = canvas.parentElement.clientWidth;
    const cssH = canvas.parentElement.clientHeight;

    ctx.clearRect(0, 0, cssW, cssH);
    drawBackground(ctx, cssW, cssH);

    if (!latestState) {
        requestAnimationFrame(render);
        return;
    }

    const state = latestState;

    // Smooth camera interpolation
    const target = targetView(state);
    view.x0 += (target.x0 - view.x0) * 0.15;
    view.w += (target.w - view.w) * 0.15;
    view.h += (target.h - view.h) * 0.15;

    // Arena extent caption
    elements.arenaCaption.textContent =
        (state.arena && state.arena.label) || state.preset || '';

    drawMountains(ctx, view, cssW, cssH);
    drawGround(ctx, view, cssW, cssH);
    drawLauncher(ctx, state, view, cssW, cssH);

    // Obstacles
    const obstacles = state.obstacles || {};
    for (const obb of obstacles.obbs || []) drawObb(ctx, view, cssW, cssH, obb);
    for (const wall of obstacles.walls || []) drawWall(ctx, view, cssW, cssH, wall);
    for (const spinner of obstacles.spinners || []) drawSpinner(ctx, view, cssW, cssH, spinner);
    for (const prop of obstacles.props || []) drawProp(ctx, view, cssW, cssH, prop);
    for (const debris of obstacles.debris || []) drawDebris(ctx, view, cssW, cssH, debris);

    // Preview arc (before launch) and trails (during flight)
    if (!state.launched) drawPreview(ctx, state, view, cssW, cssH);
    pushTrails(state);
    drawTrails(ctx, state, view, cssW, cssH);

    // Ragdoll
    drawRagdoll(ctx, state, view, cssW, cssH);

    updateHud(state);
    renderDamageCard(state);

    // Arena selector reflect server truth
    if (elements.arena && state.arena && elements.arena.value !== state.arena.name) {
        elements.arena.value = state.arena.name;
    }
    // Helmet toggle reflect server truth
    if (elements.helmet && !!elements.helmet.checked !== !!state.helmet) {
        elements.helmet.checked = !!state.helmet;
    }

    requestAnimationFrame(render);
}

// ----------------------------------------------------------------------
// Events
// ----------------------------------------------------------------------

elements.angle.addEventListener('input', () => { updateSliderLabels(); debouncePreset(); });
elements.power.addEventListener('input', () => { updateSliderLabels(); debouncePreset(); });
elements.spin.addEventListener('input', () => { updateSliderLabels(); debouncePreset(); });

elements.launch.addEventListener('click', async () => {
    clearTrails();
    reportPinned = false;
    reportDismissed = false;
    await postControl('launch', {
        angle_deg: parseFloat(elements.angle.value),
        power_mps: parseFloat(elements.power.value),
        spin_rads: parseFloat(elements.spin.value),
    });
});

elements.playPause.addEventListener('click', async () => {
    const action = elements.playPause.textContent === 'Resume' ? 'resume' : 'pause';
    await postControl(action);
});

elements.reset.addEventListener('click', async () => {
    clearTrails();
    reportPinned = false;
    reportDismissed = false;
    await postControl('reset');
});

elements.speedSlow.addEventListener('click', async () => {
    await postControl('speed', { speed: 0.25 });
});

elements.speedNormal.addEventListener('click', async () => {
    await postControl('speed', { speed: 1.0 });
});

elements.reportToggle.addEventListener('click', () => {
    reportPinned = !reportPinned;
});

elements.damageClose.addEventListener('click', () => {
    reportDismissed = true;
    reportPinned = false;
});

elements.damageRelaunch.addEventListener('click', async () => {
    clearTrails();
    reportPinned = false;
    reportDismissed = false;
    await postControl('reset');
    await postControl('launch', {
        angle_deg: parseFloat(elements.angle.value),
        power_mps: parseFloat(elements.power.value),
        spin_rads: parseFloat(elements.spin.value),
    });
});

elements.arena.addEventListener('change', async (event) => {
    reportDismissed = false;
    reportPinned = false;
    clearTrails();
    await postControl('set_arena', { name: event.target.value });
});

elements.helmet.addEventListener('change', async (event) => {
    await postControl('set_helmet', { helmet: event.target.checked });
});

document.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === ' ') {
        event.preventDefault();
        elements.launch.click();
    } else if (key === 'p') {
        elements.playPause.click();
    } else if (key === 'r') {
        elements.reset.click();
    } else if (key === '1') {
        elements.speedSlow.click();
    } else if (key === '2') {
        elements.speedNormal.click();
    } else if (key === 't') {
        elements.reportToggle.click();
    }
});

window.addEventListener('resize', resizeCanvas);
window.addEventListener('beforeunload', () => {});

resizeCanvas();
updateSliderLabels();
requestAnimationFrame(render);
setInterval(poll, POLL_MS);
poll();
