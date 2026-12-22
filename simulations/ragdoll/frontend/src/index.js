/*
 * Three.js 3D viewer for the ragdoll V3a simulation.
 *
 * Thin client: the server owns the physics state (/ragdoll/state). This
 * script renders the arena and ragdoll from the server-supplied state and
 * sends user actions (/ragdoll/control). The arena and ragdoll meshes are
 * loaded from .glb files — no hardcoded primitives for the character or
 * arena.
 */

import * as THREE from 'three';
import { GLTFLoader } from './vendor/GLTFLoader.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const ASSETS_BASE = '/ragdoll/assets';
const FRONTEND_BASE = '/ragdoll/frontend';

const DEFAULT_OFFSET = new THREE.Vector3(10, 7, -14);
const FOLLOW_SMOOTH = 0.10;

const canvas = document.getElementById('webgl');
const overlay = document.getElementById('loading-overlay');
const loadingText = document.getElementById('loading-text');
const loadingError = document.getElementById('loading-error');

const statusPill = document.getElementById('status-pill');
const statusText = document.getElementById('status-text');
const fpsBox = document.getElementById('fps');
const tlCm = document.getElementById('tl-cm');
const tlSpeed = document.getElementById('tl-speed');
const tlMaxH = document.getElementById('tl-maxh');
const tlDist = document.getElementById('tl-dist');
const tlImpact = document.getElementById('tl-impact');
const tlHits = document.getElementById('tl-hits');

const sliders = {
    pitch: document.getElementById('slider-pitch'),
    yaw: document.getElementById('slider-yaw'),
    power: document.getElementById('slider-power'),
    spin: document.getElementById('slider-spin'),
};
const sliderValues = {
    pitch: document.getElementById('val-pitch'),
    yaw: document.getElementById('val-yaw'),
    power: document.getElementById('val-power'),
    spin: document.getElementById('val-spin'),
};
const launchBtn = document.getElementById('launch-btn');
const resetBtn = document.getElementById('reset-btn');
const pauseBtn = document.getElementById('pause-btn');
const resetCamBtn = document.getElementById('reset-cam-btn');
const speedButtons = [
    document.getElementById('speed-25'),
    document.getElementById('speed-100'),
];

// ---------------------------------------------------------------
// Renderer, scene, camera
// ---------------------------------------------------------------
const renderer = new THREE.WebGLRenderer({ canvas: canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.setClearColor(0x0e1320, 1);

const scene = new THREE.Scene();
scene.fog = new THREE.Fog(0x0e1320, 60, 160);

const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.1, 500);
camera.position.set(10, 7, -14);

// Hemisphere fill + directional sun with shadows.
const hemi = new THREE.HemisphereLight(0x9db4ff, 0x2a2318, 0.55);
scene.add(hemi);
const sun = new THREE.DirectionalLight(0xfff2d8, 2.1);
sun.position.set(24, 30, -12);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.camera.near = 1;
sun.shadow.camera.far = 120;
sun.shadow.camera.left = -40;
sun.shadow.camera.right = 40;
sun.shadow.camera.top = 60;
sun.shadow.camera.bottom = -20;
sun.shadow.bias = -0.0002;
sun.shadow.normalBias = 0.03;
sun.target.position.set(0, 0, 30);
scene.add(sun, sun.target);

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.maxPolarAngle = Math.PI * 0.495;
controls.minDistance = 2;
controls.maxDistance = 120;
controls.target.set(0, 2, 0);

// Soft ground shadow catcher is the arena itself (receiveShadow meshes).
// ---------------------------------------------------------------

let arenaGroup = null;
let ragdollGroup = null;
const limbMeshes = new Map(); // limb name -> THREE.Mesh
let trajectoryLine = null;
let trajectoryMaterial = null;

let latestState = null;
let prelaunch = true;
let paused = false;
let simSpeed = 1.0;
let frames = 0;
let lastFpsAt = performance.now();
let followNow = true;


// ---------------------------------------------------------------
// Loading
// ---------------------------------------------------------------
function setLoadingError(message) {
    loadingText.textContent = 'Failed to load';
    loadingError.hidden = false;
    loadingError.textContent = message;
}

async function loadAssets() {
    const loader = new GLTFLoader();
    let arena, ragdoll;
    try {
        arena = await loader.loadAsync(`${ASSETS_BASE}/arena_basic.glb`);
    } catch (err) {
        setLoadingError('Could not load arena_basic.glb — the server is unreachable or the asset is missing.');
        throw err;
    }
    try {
        ragdoll = await loader.loadAsync(`${ASSETS_BASE}/ragdoll_basic.glb`);
    } catch (err) {
        setLoadingError('Could not load ragdoll_basic.glb — the server is unreachable or the asset is missing.');
        throw err;
    }

    arenaGroup = arena.scene;
    arenaGroup.traverse((child) => {
        if (child.isMesh) {
            child.castShadow = true;
            child.receiveShadow = true;
        }
    });
    scene.add(arenaGroup);

    ragdollGroup = ragdoll.scene;
    ragdollGroup.traverse((child) => {
        if (child.isMesh) {
            child.castShadow = true;
            child.receiveShadow = false;
            const name = child.name || (child.userData ? child.userData.limb : null);
            if (name) limbMeshes.set(name, child);
        }
    });
    scene.add(ragdollGroup);
}

function buildTrajectoryLine() {
    if (trajectoryLine) {
        trajectoryLine.geometry.dispose();
        trajectoryLine.material.dispose();
        scene.remove(trajectoryLine);
    }
    if (!latestState || !latestState.preview || latestState.preview.length < 2) {
        trajectoryLine = null;
        return;
    }
    const points = latestState.preview.map((p) => new THREE.Vector3(p.x, p.y, p.z));
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    trajectoryMaterial = new THREE.LineDashedMaterial({
        color: 0xFCD34D,
        dashSize: 0.55,
        gapSize: 0.35,
        linewidth: 2,
        transparent: true,
        opacity: 0.95,
    });
    trajectoryLine = new THREE.Line(geometry, trajectoryMaterial);
    trajectoryLine.computeLineDistances();
    scene.add(trajectoryLine);
}

// ---------------------------------------------------------------
// Server state polling
// ---------------------------------------------------------------
async function fetchState() {
    try {
        const resp = await fetch('/ragdoll/state', { cache: 'no-store' });
        if (!resp.ok) throw new Error(`state HTTP ${resp.status}`);
        latestState = await resp.json();
        renderState(latestState);
    } catch (err) {
        statusText.textContent = 'Connection error — retrying';
        statusPill.textContent = 'Offline';
        statusPill.className = 'pill settled';
    }
}

function renderState(state) {
    // Limp-pose meshes: position + quaternion from the server.
    for (const node of state.nodes) {
        const mesh = limbMeshes.get(node.name);
        if (!mesh) continue;
        mesh.position.set(node.x, node.y, node.z);
        mesh.quaternion.set(node.qx, node.qy, node.qz, node.qw);
    }
    prelaunch = !state.launched;
    paused = !!state.paused;
    simSpeed = state.speed;

    // Status pill.
    if (!state.launched) {
        statusPill.className = 'pill pre';
        statusPill.textContent = 'Pre-launch';
        statusText.textContent = 'Ready — drag sliders, then Launch';
    } else if (paused) {
        statusPill.className = 'pill flight';
        statusPill.textContent = 'Paused';
        statusText.textContent = 'Paused by user';
    } else if (state.settled) {
        statusPill.className = 'pill settled';
        statusPill.textContent = 'Settled';
        statusText.textContent = 'Ragdoll landed — Reset to launch again';
    } else {
        statusPill.className = 'pill flight';
        statusPill.textContent = 'In flight';
        statusText.textContent = state.settled ? 'Settling' : 'Flying';
    }

    // Telemetry panel.
    const tel = state.telemetry || {};
    tlCm.textContent = tel.center_of_mass_x !== undefined
        ? `${tel.center_of_mass_x.toFixed(1)}, ${tel.center_of_mass_y.toFixed(2)}, ${tel.center_of_mass_z.toFixed(1)}`
        : '—';
    tlSpeed.textContent = tel.speed !== undefined ? `${tel.speed.toFixed(1)} m/s` : '—';
    tlMaxH.textContent = tel.max_height !== undefined ? `${tel.max_height.toFixed(1)} m` : '—';
    tlDist.textContent = tel.distance_from_start !== undefined ? `${tel.distance_from_start.toFixed(1)} m` : '—';
    tlImpact.textContent = tel.max_impact_speed !== undefined ? `${tel.max_impact_speed.toFixed(1)} m/s` : '—';
    const hits = (tel.ground_hits || 0) + (tel.ramp_hits || 0) + (tel.launcher_hits || 0);
    tlHits.textContent = `${hits}`;
    fpsBox.textContent = fpsBox.textContent || '— FPS';

    // Trajectory arc (only pre-launch).
    if (!state.launched && state.preview && state.preview.length >= 2) {
        buildTrajectoryLine();
    } else if (trajectoryLine) {
        scene.remove(trajectoryLine);
        trajectoryLine = null;
    }
}

async function postControl(payload) {
    try {
        const resp = await fetch('/ragdoll/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!resp.ok) {
            const body = await resp.json().catch(() => ({}));
            throw new Error(body.error || `HTTP ${resp.status}`);
        }
        return await resp.json();
    } catch (err) {
        statusText.textContent = `Action failed: ${err.message}`;
        return null;
    }
}

// ---------------------------------------------------------------
// Slider bindings
// ---------------------------------------------------------------
function currentPreset() {
    return {
        angle_deg: parseFloat(sliders.pitch.value),
        yaw_deg: parseFloat(sliders.yaw.value),
        power_mps: parseFloat(sliders.power.value),
        spin_rads: parseFloat(sliders.spin.value),
    };
}
function updateSliderLabels(preset) {
    sliderValues.pitch.textContent = `${preset.angle_deg.toFixed(0)}°`;
    sliderValues.yaw.textContent = `${preset.yaw_deg >= 0 ? '+' : ''}${preset.yaw_deg.toFixed(0)}°`;
    sliderValues.power.textContent = `${preset.power_mps.toFixed(1)} m/s`;
    sliderValues.spin.textContent = `${preset.spin_rads.toFixed(1)} rad/s`;
}
function applyPresetToSliders(preset) {
    sliders.pitch.value = preset.angle_deg;
    sliders.yaw.value = preset.yaw_deg;
    sliders.power.value = preset.power_mps;
    sliders.spin.value = preset.spin_rads;
    updateSliderLabels(preset);
}

let sliderDebounce = null;
function onSliderInput() {
    const preset = currentPreset();
    updateSliderLabels(preset);
    clearTimeout(sliderDebounce);
    sliderDebounce = setTimeout(async () => {
        const body = await postControl({ action: 'set_preset', ...preset });
        if (body && body.preset) applyPresetToSliders(body.preset);
    }, 150);
}
for (const el of Object.values(sliders)) {
    el.addEventListener('input', onSliderInput);
}

// ---------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------
launchBtn.addEventListener('click', async () => {
    const body = await postControl({ action: 'launch', ...currentPreset() });
    if (body && body.preset) applyPresetToSliders(body.preset);
    await fetchState();
});
resetBtn.addEventListener('click', async () => {
    await postControl({ action: 'reset' });
    await fetchState();
});
resetCamBtn.addEventListener('click', resetCamera);

for (const btn of speedButtons) {
    btn.addEventListener('click', async () => {
        await postControl({ action: 'speed', speed: parseFloat(btn.dataset.speed) });
        syncSpeedButtons();
        await fetchState();
    });
}
function syncSpeedButtons() {
    for (const btn of speedButtons) {
        btn.classList.toggle('active', parseFloat(btn.dataset.speed) === simSpeed);
    }
}

pauseBtn.addEventListener('click', async () => {
    const target = paused ? 'resume' : 'pause';
    await postControl({ action: target });
    await fetchState();
});

function resetCamera() {
    const cm = latestState && latestState.telemetry ? latestState.telemetry : null;
    const target = cm
        ? new THREE.Vector3(cm.center_of_mass_x, cm.center_of_mass_y, cm.center_of_mass_z)
        : new THREE.Vector3(0, 2, 0);
    controls.target.copy(target);
    camera.position.copy(target).add(DEFAULT_OFFSET);
    controls.update();
}

window.addEventListener('keydown', (event) => {
    if (event.code === 'Space') {
        event.preventDefault();
        launchBtn.click();
    } else if (event.code === 'KeyR') {
        resetCamera();
    }
});

// ---------------------------------------------------------------
// Render loop
// ---------------------------------------------------------------
function animate(now) {
    requestAnimationFrame(animate);

    frames++;
    if (now - lastFpsAt >= 500) {
        const fps = Math.round(frames / ((now - lastFpsAt) / 1000));
        fpsBox.textContent = `${fps} FPS`;
        frames = 0;
        lastFpsAt = now;
    }

    const tel = latestState && latestState.telemetry;
    if (tel) {
        const desired = new THREE.Vector3(
            tel.center_of_mass_x, tel.center_of_mass_y, tel.center_of_mass_z
        );
        const delta = desired.clone().sub(controls.target);
        if (delta.lengthSq() > 0.0001) {
            const applied = delta.multiplyScalar(FOLLOW_SMOOTH);
            controls.target.add(applied);
            camera.position.add(applied);
        }
    }

    controls.update();
    renderer.render(scene, camera);

    // Pause button label sync.
    pauseBtn.textContent = paused ? 'Resume' : 'Pause';
}

// -------------------------------------------------------------------
// Boot
// -------------------------------------------------------------------
async function boot() {
    try {
        await loadAssets();
    } catch (err) {
        return; // error overlay already rendered
    }

    overlay.classList.add('hidden');

    // First state fetch (also primes sliders & status).
    await fetchState();
    if (latestState && latestState.preset) {
        applyPresetToSliders(latestState.preset);
    }

    // Poll the authoritative state.
    setInterval(fetchState, 60);
    requestAnimationFrame(animate);

    syncSpeedButtons();
}

window.addEventListener('resize', () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
});

boot();
