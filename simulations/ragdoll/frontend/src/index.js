/*
 * Three.js 3D viewer for the ragdoll V3b simulation.
 *
 * Thin client: the server owns the authoritative physics state
 * (/ragdoll/state). This viewer:
 *   - polls the snapshot endpoint with a NON-overlapping fetch loop
 *   - keeps a ring buffer of recent snapshots (sim_time-stamped)
 *   - renders ~1.5 poll intervals behind the newest snapshot with
 *     velocity-assisted Hermite interpolation for positions and
 *     Quaternion.slerp for limb orientations (no micro-stutter)
 *   - drives a frame-rate-independent exponential-damping follow camera
 *   - hot-reloads .glb worlds / characters via the /ragdoll load endpoints
 *   - renders the X-Ray skeleton overlay + post-launch damage report card
 */

import * as THREE from 'three';
import { GLTFLoader } from './vendor/GLTFLoader.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const ASSETS_BASE = '/ragdoll/assets';
const POLL_MS = 33;                 // ~30 Hz polling (no overlapping timers)
const MAX_BUFFER = 120;             // snapshots kept in the ring buffer
const CAM_DAMP = 6.5;               // exponential follow damping (1/sec)
const DEFAULT_OFFSET = new THREE.Vector3(10, 7, -14);

// Fracture grade -> overlay color.
const GRADE_COLORS = {
    intact: 0xD9F6FF,
    contusion: 0xFACC15,
    hairline: 0xFB923C,
    dislocated: 0xF59E0B,
    displaced: 0xEF4444,
    comminuted: 0xDC2626,
};
const SEVERE_GRADES = new Set(['dislocated', 'displaced', 'comminuted']);
const GRADE_LABELS_UI = {
    intact: 'Intact',
    contusion: 'Contusion / Bruised',
    hairline: 'Hairline Fracture',
    dislocated: 'Dislocated',
    displaced: 'Displaced Fracture',
    comminuted: 'Comminuted / Severe Fracture',
};

// -----------------------------------------------------------------
// DOM refs
// -----------------------------------------------------------------
const $ = (id) => document.getElementById(id);
const canvas = $('webgl');
const overlay = $('loading-overlay');
const loadingText = $('loading-text');
const loadingError = $('loading-error');
const statusPill = $('status-pill');
const statusText = $('status-text');
const fpsBox = $('fps');
const tlCm = $('tl-cm');
const tlSpeed = $('tl-speed');
const tlMaxH = $('tl-maxh');
const tlDist = $('tl-dist');
const tlImpact = $('tl-impact');
const tlHits = $('tl-hits');
const sliders = { pitch: $('slider-pitch'), yaw: $('slider-yaw'), power: $('slider-power'), spin: $('slider-spin') };
const sliderValues = { pitch: $('val-pitch'), yaw: $('val-yaw'), power: $('val-power'), spin: $('val-spin') };
const launchBtn = $('launch-btn');
const resetBtn = $('reset-btn');
const pauseBtn = $('pause-btn');
const reportBtn = $('report-btn');
const xrayBtn = $('xray-btn');
const resetCamBtn = $('reset-cam-btn');
const speedButtons = Array.from(document.querySelectorAll('.seg [data-speed]'));
const worldSelect = $('world-select');
const characterSelect = $('character-select');
const reportCard = $('report-card');
const reportSummary = $('report-summary');
const reportDetail = $('report-detail');
const bodyDiagramSvg = $('body-diagram-svg');
const reportRelaunch = $('report-relaunch');

// -----------------------------------------------------------------
// Renderer, scene, camera
// -----------------------------------------------------------------
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.setClearColor(0x0e1320, 1);

const scene = new THREE.Scene();
scene.fog = new THREE.Fog(0x0e1320, 70, 180);

const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.1, 500);
camera.position.set(10, 7, -14);

const hemi = new THREE.HemisphereLight(0x9db4ff, 0x2a2318, 0.55);
scene.add(hemi);
const sun = new THREE.DirectionalLight(0xfff2d8, 2.1);
sun.position.set(24, 30, -12);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.camera.near = 1;
sun.shadow.camera.far = 130;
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

// -----------------------------------------------------------------
// State
// -----------------------------------------------------------------
const snapshotBuffer = [];
let latestState = null;
let prelaunch = true;
let paused = false;
let simSpeed = 1.0;
let frames = 0;
let lastFpsAt = performance.now();
let selectedBoneName = null;
let hoveredBoneName = null;
let xrayMode = false;
let reportOpen = false;
let currentWorldId = null;
let currentRagdollId = null;
let loading = { arena: false, ragdoll: false };
let boneVisuals = new Map();
let propVisuals = new Map();
let debrisVisuals = new Map();
let spinnerVisuals = new Map();
let sweeperVisuals = new Map();
let arenaGroup = null;
let ragdollGroup = null;
const limbMeshes = new Map();
let trajectoryLine = null;
let previewSignature = '';
let schemaBuilt = false;

// -----------------------------------------------------------------
// Asset loading & hot-reload
// -----------------------------------------------------------------
function disposeGroup(group) {
    if (!group) return;
    group.traverse((child) => {
        if (child.isMesh) {
            if (child.geometry) child.geometry.dispose();
            if (child.material) {
                if (Array.isArray(child.material)) child.material.forEach(m => m.dispose());
                else child.material.dispose();
            }
        }
    });
    if (group.parent) group.parent.remove(group);
}

function isDynamicArenaMesh(child) {
    // Spinners and sweepers are physically simulated every frame — suppress the
    // static .glb copies so nothing is drawn twice.
    const role = child.userData && child.userData.role;
    return role === 'spinner' || role === 'sweep';
}

async function loadArena(worldId) {
    loading.arena = true;
    const loader = new GLTFLoader();
    const gltf = await loader.loadAsync(`${ASSETS_BASE}/worlds/${worldId}.glb`);
    const group = gltf.scene;
    group.traverse((child) => {
        if (!child.isMesh) return;
        child.castShadow = true;
        child.receiveShadow = true;
        if (isDynamicArenaMesh(child)) child.visible = false;
    });
    disposeGroup(arenaGroup);
    arenaGroup = group;
    scene.add(arenaGroup);
    loading.arena = false;
    currentWorldId = worldId;
}

async function loadRagdoll(ragdollId) {
    loading.ragdoll = true;
    const loader = new GLTFLoader();
    const gltf = await loader.loadAsync(`${ASSETS_BASE}/ragdoll_${ragdollId}.glb`);
    const group = gltf.scene;
    limbMeshes.clear();
    group.traverse((child) => {
        if (child.isMesh) {
            child.castShadow = true;
            child.receiveShadow = false;
            const name = child.name || (child.userData ? child.userData.limb : null);
            if (name) limbMeshes.set(name, child);
        }
    });
    disposeGroup(ragdollGroup);
    ragdollGroup = group;
    scene.add(ragdollGroup);
    applySkinMode();
    loading.ragdoll = false;
    currentRagdollId = ragdollId;
    buildSkeletonOverlay();
}

function applySkinMode() {
    if (!ragdollGroup) return;
    ragdollGroup.traverse((child) => {
        if (!child.isMesh) return;
        const mats = Array.isArray(child.material) ? child.material : [child.material];
        for (const m of mats) {
            if (xrayMode) {
                m.transparent = true;
                m.opacity = 0.2;
                m.depthWrite = false;
            } else {
                m.transparent = false;
                m.opacity = 1;
                m.depthWrite = true;
            }
        }
    });
}

function showAssetError(message, err) {
    console.error(message, err);
    statusText.textContent = message + ' — check console for details';
    statusPill.className = 'pill paused';
    statusPill.textContent = 'Asset Error';
}

async function syncHotReload(state) {
    if (!state) return;
    if (state.world_id && state.world_id !== currentWorldId && !loading.arena) {
        try { await loadArena(state.world_id); } catch (e) { showAssetError(`World '${state.world_id}' failed to load`, e); }
    }
    if (state.ragdoll_id && state.ragdoll_id !== currentRagdollId && !loading.ragdoll) {
        try { await loadRagdoll(state.ragdoll_id); } catch (e) { showAssetError(`Character '${state.ragdoll_id}' failed to load`, e); }
    }
}

// -----------------------------------------------------------------
// Snapshot buffer + interpolation
// -----------------------------------------------------------------
let lastBufferedSimTime = null;

function pushSnapshot(state) {
    if (!state || typeof state.sim_time !== 'number') return;
    // Backwards-jump ⇒ flight reset (world/character swap, Reset, new launch).
    if (lastBufferedSimTime !== null && state.sim_time < lastBufferedSimTime - 0.5) {
        snapshotBuffer.length = 0;
        lastBufferedSimTime = null;
    }
    if (lastBufferedSimTime !== null && state.sim_time <= lastBufferedSimTime) return;
    lastBufferedSimTime = state.sim_time;
    snapshotBuffer.push(state);
    if (snapshotBuffer.length > MAX_BUFFER) snapshotBuffer.shift();
}

function lerpScalar(a, b, t) { return a + (b - a) * t; }

function sampleInterpolated() {
    if (snapshotBuffer.length === 0) return null;
    const newest = snapshotBuffer[snapshotBuffer.length - 1];
    if (snapshotBuffer.length === 1) return newest;

    // Render slightly behind the newest snapshot (~1.5 poll intervals).
    const oldest = snapshotBuffer[0];
    const count = snapshotBuffer.length;
    const avgInterval = Math.max(0.02, (newest.sim_time - oldest.sim_time) / Math.max(1, count - 1));
    const target = newest.sim_time - 1.5 * avgInterval;

    if (target <= oldest.sim_time) return oldest;
    if (target >= newest.sim_time) return newest;

    let i = 0;
    while (i < snapshotBuffer.length - 2 && snapshotBuffer[i + 1].sim_time <= target) i++;
    const s0 = snapshotBuffer[i];
    const s1 = snapshotBuffer[i + 1];
    const dt = Math.max(1e-6, s1.sim_time - s0.sim_time);
    const t = Math.min(1, Math.max(0, (target - s0.sim_time) / dt));
    return interpolateSnapshot(s0, s1, t, dt);
}

// Velocity-assisted Hermite interpolation for positions; the classic
// hermite basis with dt-scaled velocities smooths per-tick motion without
// overshoot. Orientations use Quaternion.slerp.
function interpolateSnapshot(s0, s1, t, dt) {
    const out = { ...s1 };

    const s0Nodes = new Map((s0.nodes || []).map(n => [n.name, n]));
    const nodes = [];
    for (const n1 of (s1.nodes || [])) {
        const n0 = s0Nodes.get(n1.name) || n1;
        const h00 = 2 * t * t * t - 3 * t * t + 1;
        const h10 = t * t * t - 2 * t * t + t;
        const h01 = -2 * t * t * t + 3 * t * t;
        const h11 = t * t * t - t * t;
        const ax = h00 * n0.x + h10 * dt * n0.vx + h01 * n1.x + h11 * dt * n1.vx;
        const ay = h00 * n0.y + h10 * dt * n0.vy + h01 * n1.y + h11 * dt * n1.vy;
        const az = h00 * n0.z + h10 * dt * n0.vz + h01 * n1.z + h11 * dt * n1.vz;
        const q0 = new THREE.Quaternion(n0.qx, n0.qy, n0.qz, n0.qw);
        const q1 = new THREE.Quaternion(n1.qx, n1.qy, n1.qz, n1.qw);
        if (q0.dot(q1) < 0) q1.set(-q1.x, -q1.y, -q1.z, -q1.w);
        const q = new THREE.Quaternion().copy(q0).slerp(q1, t);
        nodes.push({ ...n1, x: ax, y: ay, z: az, qx: q.x, qy: q.y, qz: q.z, qw: q.w });
    }
    out.nodes = nodes;

    const s0Bones = new Map((s0.bones || []).map(b => [b.name, b]));
    out.bones = (s1.bones || []).map(b1 => {
        const b0 = s0Bones.get(b1.name) || b1;
        return {
            ...b1,
            x: lerpScalar(b0.x, b1.x, t),
            y: lerpScalar(b0.y, b1.y, t),
            z: lerpScalar(b0.z, b1.z, t),
            dx: lerpScalar(b0.dx || 0, b1.dx || 0, t),
            dy: lerpScalar(b0.dy || 0, b1.dy || 0, t),
            dz: lerpScalar(b0.dz || 0, b1.dz || 0, t),
        };
    });
    return out;
}

// -----------------------------------------------------------------
// Procedural overlays
// -----------------------------------------------------------------
const UP = new THREE.Vector3(0, 1, 0);
const tmpVec = new THREE.Vector3();
const tmpQuat = new THREE.Quaternion();

function buildSkeletonOverlay() {
    // Recreate bone visuals lazily on first state arrival; ensureSkeleton
    // reuses them. Called on character swap so stale bone meshes are dropped.
    for (const [name, vis] of boneVisuals) {
        scene.remove(vis.group);
        vis.sphere.geometry.dispose(); vis.sphere.material.dispose();
        vis.shaft.geometry.dispose(); vis.shaft.material.dispose();
    }
    boneVisuals.clear();
}

function ensureBoneVisual(name) {
    let vis = boneVisuals.get(name);
    if (vis) return vis;
    const group = new THREE.Group();
    const sphere = new THREE.Mesh(
        new THREE.SphereGeometry(0.055, 10, 10),
        new THREE.MeshStandardMaterial({ color: 0xD9F6FF, emissive: 0xD9F6FF, emissiveIntensity: 0.55, roughness: 0.35, transparent: true, opacity: 0.95 })
    );
    const shaft = new THREE.Mesh(
        new THREE.CylinderGeometry(0.022, 0.022, 0.4, 6),
        new THREE.MeshStandardMaterial({ color: 0xD9F6FF, emissive: 0xD9F6FF, emissiveIntensity: 0.5, roughness: 0.4, transparent: true, opacity: 0.9 })
    );
    group.add(sphere);
    group.add(shaft);
    group.renderOrder = 5;
    scene.add(group);
    vis = { group, sphere, shaft };
    boneVisuals.set(name, vis);
    return vis;
}

function updateBones(state, time) {
    const seen = new Set();
    for (const bone of (state.bones || [])) {
        seen.add(bone.name);
        const vis = ensureBoneVisual(bone.name);
        const col = GRADE_COLORS[bone.grade] || GRADE_COLORS.intact;
        vis.sphere.material.color.setHex(col);
        vis.sphere.material.emissive.setHex(col);
        vis.shaft.material.color.setHex(col);
        vis.shaft.material.emissive.setHex(col);

        const severe = SEVERE_GRADES.has(bone.grade);
        const selected = bone.name === selectedBoneName || bone.name === hoveredBoneName;
        const pulse = severe ? 1 + 0.38 * Math.sin(time * 6.0) : 1;
        vis.group.scale.setScalar((selected ? 2.0 : 1.0) * pulse);

        const dir = tmpVec.set(bone.dx || 0, bone.dy || 1, bone.dz || 0);
        if (dir.lengthSq() < 1e-12) dir.set(0, 1, 0);
        dir.normalize();
        tmpQuat.setFromUnitVectors(UP, dir);

        const r = Math.max(0.03, bone.r || 0.03);
        vis.sphere.scale.setScalar(1 + r * 0.6);
        const shaftLen = Math.max(0.24, r * 4.4);
        vis.shaft.scale.set(1, shaftLen / 0.4, 1);
        vis.shaft.quaternion.copy(tmpQuat);
        const half = shaftLen * 0.5;
        vis.shaft.position.set(dir.x * half, dir.y * half - r * 0.25, dir.z * half);
        vis.group.position.set(bone.x, bone.y, bone.z);

        vis.sphere.material.emissiveIntensity = selected ? 1.5 : (severe ? 0.85 : 0.5);
        vis.shaft.material.emissiveIntensity = selected ? 1.5 : 0.6;
    }
    for (const [name, vis] of boneVisuals) {
        if (!seen.has(name)) {
            scene.remove(vis.group);
            vis.sphere.geometry.dispose(); vis.sphere.material.dispose();
            vis.shaft.geometry.dispose(); vis.shaft.material.dispose();
            boneVisuals.delete(name);
        }
    }
}

function ensurePropVisual(name) {
    let vis = propVisuals.get(name);
    if (vis) return vis;
    vis = {
        box: new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1),
            new THREE.MeshStandardMaterial({ color: 0xC8A45C, roughness: 0.85, metalness: 0.02 })),
        cylinder: new THREE.Mesh(new THREE.CylinderGeometry(0.5, 0.5, 1, 14),
            new THREE.MeshStandardMaterial({ color: 0xB4552D, roughness: 0.7, metalness: 0.15 })),
        group: new THREE.Group(),
    };
    vis.box.visible = false;
    vis.cylinder.visible = false;
    vis.group.add(vis.box, vis.cylinder);
    vis.box.castShadow = vis.cylinder.castShadow = true;
    vis.box.receiveShadow = vis.cylinder.receiveShadow = true;
    scene.add(vis.group);
    propVisuals.set(name, vis);
    return vis;
}

function updateProps(state) {
    const seen = new Set();
    for (const prop of (state.props || [])) {
        seen.add(prop.name);
        const vis = ensurePropVisual(prop.name);
        const isBarrel = prop.kind === 'barrel';
        vis.box.visible = !isBarrel;
        vis.cylinder.visible = isBarrel;
        const isWall = prop.kind === 'wall';
        const color = prop.color || [0.78, 0.64, 0.36];
        const hex = (Math.round(color[0] * 255) << 16) | (Math.round(color[1] * 255) << 8) | Math.round(color[2] * 255);
        if (isBarrel) {
            const [sx, sy, sz] = prop.size;
            const r = Math.max(sx, sz) / 2;
            vis.cylinder.scale.set(r * 2, sy, r * 2);
            vis.cylinder.material.color.setHex(hex);
        } else {
            vis.box.scale.set(prop.size[0], prop.size[1], prop.size[2]);
            vis.box.material.color.setHex(hex);
            vis.box.material.transparent = isWall;
            vis.box.material.opacity = isWall ? 0.6 : 1.0;
            vis.box.material.depthWrite = !isWall;
        }
        vis.group.rotation.set(prop.angle_x || 0, 0, prop.angle_z || 0);
        vis.group.position.set(prop.center[0], prop.center[1], prop.center[2]);
    }
    for (const [name, vis] of propVisuals) {
        if (!seen.has(name)) {
            scene.remove(vis.group);
            vis.box.geometry.dispose(); vis.box.material.dispose();
            vis.cylinder.geometry.dispose(); vis.cylinder.material.dispose();
            propVisuals.delete(name);
        }
    }
}

function ensureDebrisVisual(name) {
    let vis = debrisVisuals.get(name);
    if (vis) return vis;
    vis = {
        box: new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1),
            new THREE.MeshStandardMaterial({ color: 0x8A93A6, roughness: 0.9 })),
    };
    vis.box.castShadow = true;
    vis.box.receiveShadow = true;
    scene.add(vis.box);
    debrisVisuals.set(name, vis);
    return vis;
}

function updateDebris(state) {
    const seen = new Set();
    for (const shard of (state.debris || [])) {
        seen.add(shard.name);
        const vis = ensureDebrisVisual(shard.name);
        vis.box.scale.set(shard.size[0], shard.size[1], shard.size[2]);
        const color = shard.color || [0.54, 0.58, 0.65];
        vis.box.material.color.setRGB(color[0], color[1], color[2]);
        vis.box.position.set(shard.x, shard.y, shard.z);
        vis.box.rotation.set(shard.angle_x || 0, 0, shard.angle_z || 0);
    }
    for (const [name, vis] of debrisVisuals) {
        if (!seen.has(name)) {
            scene.remove(vis.box);
            vis.box.geometry.dispose(); vis.box.material.dispose();
            debrisVisuals.delete(name);
        }
    }
}

function ensureSpinnerVisual(name) {
    let vis = spinnerVisuals.get(name);
    if (vis) return vis;
    vis = { mesh: new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1),
        new THREE.MeshStandardMaterial({ color: 0xB2692E, roughness: 0.5, metalness: 0.4 })) };
    vis.mesh.castShadow = true;
    vis.mesh.receiveShadow = true;
    scene.add(vis.mesh);
    spinnerVisuals.set(name, vis);
    return vis;
}

function updateSpinners(state) {
    const seen = new Set();
    for (const spinner of (state.spinners || [])) {
        seen.add(spinner.name);
        const vis = ensureSpinnerVisual(spinner.name);
        const [sx, sy, sz] = spinner.size;
        vis.mesh.scale.set(sx, sy, sz);
        vis.mesh.rotation.set(0, 0, Math.PI + (spinner.rotation_x || 0));
        vis.mesh.position.set(spinner.center[0], spinner.center[1], spinner.center[2]);
        const color = spinner.color || [0.72, 0.44, 0.20];
        vis.mesh.material.color.setRGB(color[0], color[1], color[2]);
    }
    for (const [name, vis] of spinnerVisuals) {
        if (!seen.has(name)) {
            scene.remove(vis.mesh);
            vis.mesh.geometry.dispose(); vis.mesh.material.dispose();
            spinnerVisuals.delete(name);
        }
    }
}

function ensureSweeperVisual(name) {
    let vis = sweeperVisuals.get(name);
    if (vis) return vis;
    vis = { mesh: new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1),
        new THREE.MeshStandardMaterial({ color: 0x8C7A59, roughness: 0.55, metalness: 0.2 })) };
    vis.mesh.castShadow = true;
    vis.mesh.receiveShadow = true;
    scene.add(vis.mesh);
    sweeperVisuals.set(name, vis);
    return vis;
}

function updateSweepers(state) {
    const seen = new Set();
    for (const sweeper of (state.sweepers || [])) {
        seen.add(sweeper.name);
        const vis = ensureSweeperVisual(sweeper.name);
        const [sx, sy, sz] = sweeper.size;
        vis.mesh.scale.set(sx, sy, sz);
        vis.mesh.position.set(sweeper.center[0], sweeper.center[1], sweeper.center[2]);
        vis.mesh.rotation.set(sweeper.rotation_x || 0, 0, 0);
        const color = sweeper.color || [0.55, 0.44, 0.28];
        vis.mesh.material.color.setRGB(color[0], color[1], color[2]);
    }
    for (const [name, vis] of sweeperVisuals) {
        if (!seen.has(name)) {
            scene.remove(vis.mesh);
            vis.mesh.geometry.dispose(); vis.mesh.material.dispose();
            sweeperVisuals.delete(name);
        }
    }
}

function disposeDynamicOverlays() {
    for (const map of [boneVisuals, propVisuals, debrisVisuals, spinnerVisuals, sweeperVisuals]) {
        for (const [name, vis] of map) {
            const group = vis.group || vis.mesh || vis.box;
            if (group && group.parent) scene.remove(group);
            for (const k of Object.keys(vis)) {
                const v = vis[k];
                if (v && v.geometry) v.geometry.dispose();
                if (v && v.material && v.material.dispose) v.material.dispose();
            }
        }
        map.clear();
    }
}

// -----------------------------------------------------------------
// Trajectory preview line
// -----------------------------------------------------------------
function buildTrajectoryLine(preview) {
    const signature = preview && preview.length ? `${preview.length}:${preview[0].x.toFixed(2)}:${preview[0].y.toFixed(2)}` : '';
    if (signature === previewSignature) return;
    previewSignature = signature;

    if (trajectoryLine) {
        trajectoryLine.geometry.dispose();
        trajectoryLine.material.dispose();
        scene.remove(trajectoryLine);
        trajectoryLine = null;
    }
    if (!preview || preview.length < 2) return;
    const points = preview.map(p => new THREE.Vector3(p.x, p.y, p.z));
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    const material = new THREE.LineDashedMaterial({
        color: 0xFCD34D, dashSize: 0.55, gapSize: 0.35, linewidth: 2,
        transparent: true, opacity: 0.95,
    });
    trajectoryLine = new THREE.Line(geometry, material);
    trajectoryLine.computeLineDistances();
    scene.add(trajectoryLine);
}

// -----------------------------------------------------------------
// Damage report card (SVG body diagram + detail panel)
// -----------------------------------------------------------------
function boneLateral(name) {
    if (name.endsWith('_l')) return -1;
    if (name.endsWith('_r')) return 1;
    return 0;
}

function schematicBonePos(name, lat) {
    if (name === 'cranium') return [100, 22];
    if (name === 'mandible') return [100, 42];
    if (name.startsWith('cervical_')) return [100, 57 + parseInt(name.split('_')[1], 10) * 5.5];
    if (name.startsWith('thoracic_')) return [100, 104 + parseInt(name.split('_')[1], 10) * 6.2];
    if (name.startsWith('lumbar_')) return [100, 182 + parseInt(name.split('_')[1], 10) * 6.0];
    if (name === 'sacrum') return [100, 216];
    if (name === 'sternum') return [100, 148];
    if (name === 'upper_ribcage_l' || name === 'upper_ribcage_r') return [100 + (name.endsWith('_l') ? -1 : 1) * 30, 128];
    if (name === 'lower_ribcage_l' || name === 'lower_ribcage_r') return [100 + (name.endsWith('_l') ? -1 : 1) * 28, 168];
    if (name === 'clavicle_l' || name === 'clavicle_r') return [100 + (name.endsWith('_l') ? -1 : 1) * 35, 104];
    if (name === 'scapula_l' || name === 'scapula_r') return [100 + (name.endsWith('_l') ? -1 : 1) * 41, 120];
    if (name === 'ilium_l' || name === 'ilium_r') return [100 + (name.endsWith('_l') ? -1 : 1) * 15, 232];
    if (name.startsWith('humerus_')) return [100 + lat * 57, 148];
    if (name.startsWith('radius_')) return [100 + lat * 57, 182];
    if (name.startsWith('ulna_')) return [100 + lat * 63, 184];
    if (name.startsWith('wrist_')) return [100 + lat * 59, 206];
    if (name.startsWith('hand_')) return [100 + lat * 59, 230];
    if (name.startsWith('femur_')) return [100 + lat * 19, 262];
    if (name.startsWith('patella_')) return [100 + lat * 19, 292];
    if (name.startsWith('tibia_')) return [100 + lat * 20, 322];
    if (name.startsWith('fibula_')) return [100 + lat * 25, 324];
    if (name.startsWith('ankle_')) return [100 + lat * 20, 344];
    if (name.startsWith('foot_')) return [100 + lat * 22, 364];
    return [100, 200];
}

function buildBodySchema() {
    if (schemaBuilt) return;
    bodyDiagramSvg.innerHTML = `
        <g opacity="0.9">
            <circle cx="100" cy="24" r="17" fill="none" stroke="rgba(255,255,255,0.35)" stroke-width="1.5"/>
            <path d="M78 44 L122 44 L128 148 L116 236 L84 236 L72 148 Z" fill="rgba(255,255,255,0.05)" stroke="rgba(255,255,255,0.28)" stroke-width="1.5"/>
            <path d="M78 62 L44 98 M122 62 L156 98" stroke="rgba(255,255,255,0.28)" stroke-width="1.5" fill="none"/>
            <path d="M44 98 L40 154 M156 98 L160 154" stroke="rgba(255,255,255,0.28)" stroke-width="1.5" fill="none"/>
            <path d="M86 236 L82 322 M114 236 L118 322" stroke="rgba(255,255,255,0.28)" stroke-width="1.5" fill="none"/>
            <path d="M82 322 L80 372 M118 322 L120 372" stroke="rgba(255,255,255,0.28)" stroke-width="1.5" fill="none"/>
            <rect x="72" y="367" width="15" height="9" rx="3" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.25)"/>
            <rect x="113" y="367" width="15" height="9" rx="3" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.25)"/>
        </g>`;
    schemaBuilt = true;
}

function syncDiagramSelection() {
    for (const dot of bodyDiagramSvg.querySelectorAll('circle.bone-dot')) {
        const active = dot.dataset.name === selectedBoneName || dot.dataset.name === hoveredBoneName;
        dot.setAttribute('stroke', active ? '#ffffff' : '#0e1320');
        dot.setAttribute('stroke-width', dot.dataset.name === selectedBoneName ? '2.6' : '1.3');
    }
}

function buildBodyDiagram(bones) {
    buildBodySchema();
    const existing = new Map();
    for (const node of bodyDiagramSvg.querySelectorAll('circle.bone-dot')) existing.set(node.dataset.name, node);
    const seen = new Set();
    for (const bone of bones) {
        seen.add(bone.name);
        const [sx, sy] = schematicBonePos(bone.name, boneLateral(bone.name));
        const col = '#' + (GRADE_COLORS[bone.grade] || GRADE_COLORS.intact).toString(16).padStart(6, '0');
        let dot = existing.get(bone.name);
        if (!dot) {
            dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
            dot.setAttribute('class', 'bone-dot');
            dot.setAttribute('r', '4.6');
            dot.dataset.name = bone.name;
            dot.addEventListener('mouseenter', () => { hoveredBoneName = bone.name; syncDiagramSelection(); updateReportDetail(); });
            dot.addEventListener('mouseleave', () => { hoveredBoneName = null; syncDiagramSelection(); updateReportDetail(); });
            dot.addEventListener('click', () => {
                selectedBoneName = (selectedBoneName === bone.name) ? null : bone.name;
                syncDiagramSelection();
                updateReportDetail();
            });
            bodyDiagramSvg.appendChild(dot);
        }
        dot.setAttribute('cx', sx.toFixed(1));
        dot.setAttribute('cy', sy.toFixed(1));
        dot.setAttribute('fill', col);
        let title = dot.querySelector('title');
        if (!title) {
            title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
            dot.appendChild(title);
        }
        title.textContent = bone.label || bone.name;
    }
    for (const [name, dot] of existing) {
        if (!seen.has(name)) dot.remove();
    }
    syncDiagramSelection();
}

function updateReportSummary(state) {
    const report = state.damage_report || {};
    const bones = state.bones || [];
    const injured = bones.filter(b => b.grade !== 'intact');
    const severe = bones.filter(b => SEVERE_GRADES.has(b.grade));
    reportSummary.innerHTML = `
        <span class="chip">Hits <b>${report.hits || 0}</b></span>
        <span class="chip">Peak <b>${(report.peak_impact_speed || 0).toFixed(1)} m/s</b></span>
        <span class="chip">Bones <b>${injured.length}</b></span>
        ${severe.length ? `<span class="chip" style="border-color:#ef444488; color:#fca5a5;">Severe <b>${severe.length}</b></span>` : ''}
        <span class="chip">Obstacles <b>${(state.telemetry && state.telemetry.obstacle_hits) || 0}</b></span>`;
}

function updateReportDetail() {
    if (!latestState) {
        reportDetail.innerHTML = '<div class="empty">Hover or click a bone…</div>';
        return;
    }
    const bones = latestState.bones || [];
    const report = latestState.damage_report || {};
    const wantName = hoveredBoneName || selectedBoneName;
    const bone = bones.find(b => b.name === wantName);
    if (!bone) {
        const injured = bones.filter(b => b.grade !== 'intact');
        const severe = bones.filter(b => SEVERE_GRADES.has(b.grade));
        reportDetail.innerHTML = `
            <div class="empty">
                ${injured.length ? `${injured.length} bone${injured.length === 1 ? '' : 's'} injured${severe.length ? ` — ${severe.length} severe` : ''}` : 'No bone injuries this run'}<br><br>Hover or click a bone to inspect it.'}
            </div>`;
        return;
    }
    const rec = (report.bones || {})[wantName];
    const grade = bone.grade || 'intact';
    const col = '#' + (GRADE_COLORS[grade] || GRADE_COLORS.intact).toString(16).padStart(6, '0');
    const cause = rec && rec.impact_cause ? rec.impact_cause : '—';
    const peakG = rec && rec.peak_g !== undefined ? rec.peak_g : 0.0;
    const impulse = rec && rec.impulse_ns !== undefined ? rec.impulse_ns : 0.0;
    const ts = rec && rec.timestamp !== undefined ? rec.timestamp.toFixed(2) : '—';
    reportDetail.innerHTML = `
        <h4>${bone.label || bone.name}</h4>
        <span class="grade-badge" style="background:${col}22; color:${col}; border:1px solid ${col}88;">${GRADE_LABELS_UI[grade] || grade}</span>
        <div class="row"><span class="k">Peak G</span><span>${peakG.toFixed(1)} g</span></div>
        <div class="row"><span class="k">Impulse</span><span>${impulse.toFixed(1)} N·s</span></div>
        <div class="row"><span class="k">Cause</span><span>${cause}</span></div>
        <div class="row"><span class="k">Timestamp</span><span>${ts} s</span></div>
        <div class="row"><span class="k">Group</span><span>${bone.group}</span></div>
        <div class="row"><span class="k">Lateral</span><span>${bone.lateral > 0 ? 'Right' : (bone.lateral < 0 ? 'Left' : 'Center')}</span></div>
        ${rec && rec.dislocated ? '<div class="row"><span class="k">Joint</span><span>Dislocated</span></div>' : ''}`;
}

function setReportOpen(open) {
    reportOpen = open;
    reportCard.classList.toggle('hidden', !open);
    reportBtn.classList.toggle('active', open);
    reportBtn.setAttribute('aria-pressed', String(open));
}

function setXrayMode(on) {
    xrayMode = on;
    xrayBtn.classList.toggle('active', on);
    xrayBtn.setAttribute('aria-pressed', String(on));
    applySkinMode();
}

// -----------------------------------------------------------------
// Telemetry / HUD
// -----------------------------------------------------------------
function updateTelemetry(state) {
    const tel = state.telemetry || {};
    tlCm.textContent = tel.center_of_mass_x !== undefined
        ? `${tel.center_of_mass_x.toFixed(1)}, ${tel.center_of_mass_y.toFixed(2)}, ${tel.center_of_mass_z.toFixed(1)}`
        : '—';
    tlSpeed.textContent = tel.speed !== undefined ? `${tel.speed.toFixed(1)} m/s` : '—';
    tlMaxH.textContent = tel.max_height !== undefined ? `${tel.max_height.toFixed(1)} m` : '—';
    tlDist.textContent = tel.distance_from_start !== undefined ? `${tel.distance_from_start.toFixed(1)} m` : '—';
    tlImpact.textContent = tel.max_impact_speed !== undefined ? `${tel.max_impact_speed.toFixed(1)} m/s` : '—';
    const hits = (tel.ground_hits || 0) + (tel.ramp_hits || 0) + (tel.launcher_hits || 0) + (tel.obstacle_hits || 0);
    tlHits.textContent = `${hits}`;

    if (!state.launched) {
        statusPill.className = 'pill pre'; statusPill.textContent = 'Pre-launch';
        statusText.textContent = 'Ready — drag sliders, then Launch';
    } else if (state.paused) {
        statusPill.className = 'pill paused'; statusPill.textContent = 'Paused';
        statusText.textContent = 'Paused by user';
    } else if (state.settled) {
        statusPill.className = 'pill settled'; statusPill.textContent = 'Settled';
        statusText.textContent = 'Ragdoll landed — Reset or Launch again';
    } else {
        statusPill.className = 'pill flight'; statusPill.textContent = 'In flight';
        statusText.textContent = 'Flying';
    }
}

// -----------------------------------------------------------------
// Server polling (non-overlapping, no setInterval stacking)
// -----------------------------------------------------------------
let fetching = false;
let reportAutoPrimed = false;

async function fetchState() {
    if (fetching) return;  // never stack overlapping requests
    fetching = true;
    try {
        const resp = await fetch('/ragdoll/state', { cache: 'no-store' });
        if (!resp.ok) throw new Error(`state HTTP ${resp.status}`);
        const state = await resp.json();
        latestState = state;
        pushSnapshot(state);
        prelaunch = !state.launched;
        paused = !!state.paused;
        simSpeed = state.speed || 1.0;

        // Auto-open the report card once settled; close it on fresh launch.
        if (state.settled && state.launched && !reportAutoPrimed) {
            setReportOpen(true);
            reportAutoPrimed = true;
        } else if (!state.settled) {
            reportAutoPrimed = false;
        }

        buildBodyDiagram(state.bones);
        updateReportSummary(state);
        updateReportDetail();
        renderStateFrame(state);
        syncHotReload(state);
    } catch (err) {
        statusText.textContent = 'Connection error — retrying';
        statusPill.textContent = 'Offline';
        statusPill.className = 'pill paused';
    } finally {
        fetching = false;
        setTimeout(fetchState, POLL_MS);
    }
}

function renderStateFrame(state) {
    updateTelemetry(state);
    buildTrajectoryLine(state.preview);
    pauseBtn.textContent = paused ? 'Resume' : 'Pause';
    if (state.world_id && state.world_id !== worldSelect.value && !loading.arena) {
        worldSelect.value = state.world_id;
    }
    if (state.ragdoll_id && state.ragdoll_id !== characterSelect.value && !loading.ragdoll) {
        characterSelect.value = state.ragdoll_id;
    }
}

// -----------------------------------------------------------------
// Controls
// -----------------------------------------------------------------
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
for (const el of Object.values(sliders)) el.addEventListener('input', onSliderInput);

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
        statusPill.className = 'pill paused';
        return null;
    }
}

async function hotReloadWorld(worldId) {
    worldSelect.value = worldId;
    const resp = await fetch('/ragdoll/world/load', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ world_id: worldId }),
    });
    if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        statusText.textContent = `World load failed: ${body.error || resp.status}`;
        return null;
    }
    const result = await resp.json();
    setReportOpen(false);
    selectedBoneName = null;
    hoveredBoneName = null;
    return result;
}

async function hotReloadCharacter(characterId) {
    characterSelect.value = characterId;
    const resp = await fetch('/ragdoll/character/load', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ragdoll_id: characterId }),
    });
    if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        statusText.textContent = `Character load failed: ${body.error || resp.status}`;
        return null;
    }
    const result = await resp.json();
    setReportOpen(false);
    selectedBoneName = null;
    hoveredBoneName = null;
    return result;
}

worldSelect.addEventListener('change', async () => { await hotReloadWorld(worldSelect.value); });
characterSelect.addEventListener('change', async () => { await hotReloadCharacter(characterSelect.value); });

// Reset only affects the authoritative server state; the rendered meshes keep
// their geometry and get repositioned by the next snapshot — stale debris,
// props and trauma counters are cleared server-side, and the viewer follows.
async function resetFlight({ relaunch = false } = {}) {
    await postControl({ action: 'reset' });
    setReportOpen(false);
    selectedBoneName = null;
    hoveredBoneName = null;
    if (relaunch) {
        const body = await postControl({ action: 'launch', ...currentPreset() });
        if (body && body.preset) applyPresetToSliders(body.preset);
    }
    await fetchState();
}

launchBtn.addEventListener('click', () => doLaunch());
reportRelaunch.addEventListener('click', async () => { await resetFlight({ relaunch: true }); });

async function doLaunch() {
    const body = await postControl({ action: 'launch', ...currentPreset() });
    if (body && body.preset) applyPresetToSliders(body.preset);
    if (body && body.launched) setReportOpen(false);
    await fetchState();
}

resetBtn.addEventListener('click', async () => { await resetFlight(); });
pauseBtn.addEventListener('click', async () => {
    const target = paused ? 'resume' : 'pause';
    await postControl({ action: target });
    await fetchState();
});
reportBtn.addEventListener('click', () => setReportOpen(!reportOpen));
xrayBtn.addEventListener('click', () => setXrayMode(!xrayMode));
resetCamBtn.addEventListener('click', resetCamera);

function syncSpeedButtons() {
    for (const btn of speedButtons) {
        btn.classList.toggle('active', parseFloat(btn.dataset.speed) === simSpeed);
    }
}
for (const btn of speedButtons) {
    btn.addEventListener('click', async () => {
        await postControl({ action: 'speed', speed: parseFloat(btn.dataset.speed) });
        syncSpeedButtons();
        await fetchState();
    });
}

function resetCamera() {
    const target = (latestState && latestState.nodes)
        ? pelvisTarget(latestState.nodes)
        : null;
    const aim = target ? new THREE.Vector3(target.x, target.y, target.z) : new THREE.Vector3(0, 2, 0);
    controls.target.copy(aim);
    camera.position.copy(aim).add(DEFAULT_OFFSET);
    controls.update();
}

window.addEventListener('keydown', (event) => {
    if (event.code === 'Space') {
        event.preventDefault();
        launchBtn.click();
    } else if (event.code === 'KeyR') {
        resetCamera();
    } else if (event.code === 'KeyX') {
        setXrayMode(!xrayMode);
    }
});

// -----------------------------------------------------------------
// Render loop
// -----------------------------------------------------------------
const clock = new THREE.Clock();
function pelvisTarget(nodes) {
    let pelvis = null, torso = null;
    for (const n of nodes) {
        if (n.name === 'pelvis') pelvis = n;
        if (!torso && (n.name === 'upper_torso' || n.name === 'mid_torso')) torso = n;
    }
    return pelvis || torso;
}

function applyInterpolated(state, dt) {
    // Character meshes.
    for (const node of (state.nodes || [])) {
        const mesh = limbMeshes.get(node.name);
        if (!mesh) continue;
        mesh.position.set(node.x, node.y, node.z);
        mesh.quaternion.set(node.qx, node.qy, node.qz, node.qw);
    }

    // Follow camera — frame-rate-independent exponential damping, locked onto
    // the interpolated pelvis/torso.
    if (dt > 0) {
        const src = pelvisTarget(state.nodes || []);
        if (src) {
            const desired = new THREE.Vector3(src.x, src.y, src.z);
            const delta = desired.clone().sub(controls.target);
            if (delta.lengthSq() > 1e-6) {
                const alpha = 1 - Math.exp(-CAM_DAMP * dt);
                controls.target.addScaledVector(delta, alpha);
                camera.position.addScaledVector(delta, alpha);
            }
        }
    }

    // Bones, debris, props, spinners, sweepers from the latest snapshot.
    updateBones(state, performance.now() / 1000);
    updateDebris(state);
    updateProps(state);
    updateSpinners(state);
    updateSweepers(state);
}

function animate() {
    requestAnimationFrame(animate);

    const now = performance.now();
    const dt = Math.min(0.05, clock.getDelta());

    frames++;
    if (now - lastFpsAt >= 500) {
        fpsBox.textContent = `${Math.round(frames / ((now - lastFpsAt) / 1000))} FPS`;
        frames = 0;
        lastFpsAt = now;
    }

    const sampled = sampleInterpolated();
    if (sampled) applyInterpolated(sampled, dt);

    controls.update();
    renderer.render(scene, camera);
}

window.addEventListener('resize', () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
});

// -----------------------------------------------------------------
// Boot
// -----------------------------------------------------------------
async function boot() {
    loadingText.textContent = 'Loading arena…';
    try {
        await loadArena('mega_staircase');
    } catch (err) {
        showLoadingError('Could not load the arena .glb — the server is unreachable or the asset is missing.');
        return;
    }
    try {
        await loadRagdoll('basic');
    } catch (err) {
        showLoadingError('Could not load the ragdoll .glb — the server is unreachable or the asset is missing.');
        return;
    }

    overlay.classList.add('hidden');

    await fetchState();
    if (latestState && latestState.preset) applyPresetToSliders(latestState.preset);
    if (latestState && latestState.world_id) worldSelect.value = latestState.world_id;
    if (latestState && latestState.ragdoll_id) characterSelect.value = latestState.ragdoll_id;

    syncSpeedButtons();
    requestAnimationFrame(animate);
}

function showLoadingError(message) {
    loadingText.textContent = 'Failed to load';
    loadingError.hidden = false;
    loadingError.textContent = message;
}

boot();

// Debug/test handle for headless browser verification.
window.__ragdoll = {
    get latest() { return latestState; },
    get sampled() { return sampleInterpolated(); },
    get buffer() { return snapshotBuffer.length; },
};
