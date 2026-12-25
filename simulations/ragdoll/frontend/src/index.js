/*
 * Babylon.js 3D viewer for the ragdoll V3c simulation.
 *
 * Thin client: the server owns the authoritative physics state. This viewer:
 *   - streams 90 Hz frames over Server-Sent Events (GET /ragdoll/stream),
 *     falling back to /ragdoll/state snapshots if SSE is unavailable
 *   - dead-reckons positions (pos + vel * dt) blended into incoming
 *     snapshots and slerps limb orientations so motion stays locked at the
 *     display refresh rate even when frames arrive late
 *   - drives a predictive velocity-lead chase camera with critically damped
 *     SmoothDamp smoothing and dynamic look-ahead follow distance
 *   - raycasts line-of-sight against arena obstacles and repositions / fades
 *     occluders so the ragdoll is always visible, then eases into a 35-45°
 *     landing inspection angle once settled
 *   - renders the X-Ray bone skeleton, damage report card and telemetry HUD
 *
 * Exposed debug handle: window.__ragdoll (used by headless verification).
 */

const ASSETS_BASE = '/ragdoll/assets';
const MAX_BUFFER = 16;           // ring buffer cap: 16 snapshots
const STREAM_RETRY_MS = 1000;   // SSE reconnect cadence
const INTERP_MAX_EXTRAPOLATE_MS = 150;   // bounded dead-reckoning cap
const PLAYOUT_MIN_MS = 35;      // playout delay floor (tight local Wi-Fi)
const PLAYOUT_MAX_MS = 180;     // playout delay ceiling (jittery mobile)
const BLEND_WINDOW_MS = 100;    // exponential error-blend window on packet recovery
const OPTIMISTIC_LAUNCH_MS = 80;  // local predicted motion after release

const C = window.RagdollCameraMath;

// Fracture grade -> overlay color (mirrored from physics GRADES payload).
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
// Screen projection helpers (used for dead-zone mapping + labels)
// -----------------------------------------------------------------
function projectToScreen(point) {
    try {
        const view = camera.getViewMatrix();
        const proj = camera.getProjectionMatrix();
        const m = new BABYLON.Matrix();
        view.multiplyToRef(proj, m);
        const p = BABYLON.Vector3.TransformCoordinates(point, m);
        if (!isFinite(p.x) || !isFinite(p.y) || !isFinite(p.z)) return null;
        if (p.z < -1.0 || p.z > 1.0) return null;
        const rect = canvas.getBoundingClientRect();
        return {
            x: (p.x * 0.5 + 0.5) * rect.width,
            y: (-p.y * 0.5 + 0.5) * rect.height,
            rect,
        };
    } catch (e) { return null; }
}

// Generous hit-sphere around the slingshot/ragdoll: grabbing inside it locks
// exclusively onto Slingshot Aiming (camera orbit disabled); touching outside
// locks exclusively onto Camera Orbit / Pinch-Zoom.
const HIT_SPHERE_RADIUS_PX = 120;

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
const tlPing = $('tl-ping');
const tlJitter = $('tl-jitter');
const tlBuffer = $('tl-buffer');
const signalDot = $('signal-dot');
const resetSlingshotBtn = $('reset-slingshot-btn');
const xrayBtn = $('xray-btn');
const speedButtons = Array.from(document.querySelectorAll('.seg [data-speed]'));
const worldSelect = $('world-select');
const characterSelect = $('character-select');
const pillArena = $('pill-arena');
const pillCharacter = $('pill-character');
const pillTelemetry = $('pill-telemetry');
const pillBill = $('pill-bill');
const pillBillBadge = $('pill-bill-badge');
const drawerArena = $('drawer-arena');
const drawerCharacter = $('drawer-character');
const drawerTelemetry = $('drawer-telemetry');
const hospitalSheet = $('hospital-sheet');
const sheetClose = $('sheet-close');
const sheetTotal = $('sheet-total');
const sheetTotalSub = $('sheet-total-sub');
const sheetChips = $('sheet-chips');
const sheetFilters = $('sheet-filters');
const sheetCategories = $('sheet-categories');
const btnReloadSheet = $('btn-reload-slingshot');
const btnXraySheet = $('btn-toggle-xray');
const speedSeg = document.querySelectorAll('.seg button');
const reportSummary = $('report-summary');
const reportDetail = $('report-detail');
const bodyDiagramSvg = $('body-diagram-svg');
const floatingLabels = $('floating-labels');
const vignetteEl = $('vignette');
const desaturateEl = $('desaturate');

// -----------------------------------------------------------------
// Babylon.js engine, scene, camera
// -----------------------------------------------------------------
const engine = new BABYLON.Engine(canvas, true, {
    stencil: false,
    antialias: true,
    adaptToDeviceRatio: true,
    limitDeviceRatio: 2,
});
// ------------------------------------------------------------------
// Procedural studio-outdoor equirectangular environment (offline).
// Drawn to a canvas and converted to a cubemap by EquiRectangularCubeTexture
// (no CDN fetches); drives IBL reflection on metallic joints, the tinted
// helmet visor, glass and steel drums so they read as real materials.
function buildStudioEnvironmentTexture() {
    const W = 1024, H = 512;
    const cnv = document.createElement('canvas');
    cnv.width = W; cnv.height = H;
    const ctx = cnv.getContext('2d');
    const grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0.00, '#0e1830');   // zenith — deep slate blue
    grad.addColorStop(0.36, '#2e4160');   // mid-sky
    grad.addColorStop(0.475, '#8ba3bb');  // hazy steel-blue horizon
    grad.addColorStop(0.495, '#efb473');  // warm sunset band
    grad.addColorStop(0.52, '#33405a');   // dark haze just under horizon
    grad.addColorStop(1.00, '#161c25');   // nadir — dark ground
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);
    // Warm sun disc slightly above the horizon, upper-right quadrant
    const sunU = W * 0.65, sunV = H * 0.46;
    const sun = ctx.createRadialGradient(sunU, sunV, 0, sunU, sunV, H * 0.95);
    sun.addColorStop(0.00, 'rgba(255, 248, 225, 1.00)');
    sun.addColorStop(0.05, 'rgba(255, 222, 165, 0.90)');
    sun.addColorStop(0.20, 'rgba(255, 192, 118, 0.38)');
    sun.addColorStop(0.60, 'rgba(255, 178, 100, 0.10)');
    sun.addColorStop(1.00, 'rgba(255, 178, 100, 0.00)');
    ctx.fillStyle = sun;
    ctx.fillRect(0, 0, W, H);
    // Soft studio "softbox" wall — a wide bright band just above the horizon
    const soft = ctx.createLinearGradient(0, H * 0.28, 0, H * 0.46);
    soft.addColorStop(0, 'rgba(205, 224, 246, 0.00)');
    soft.addColorStop(0.55, 'rgba(205, 224, 246, 0.40)');
    soft.addColorStop(1, 'rgba(205, 224, 246, 0.00)');
    ctx.fillStyle = soft;
    ctx.fillRect(0, H * 0.28, W, H * 0.18);
    return cnv.toDataURL('image/jpeg', 0.92);
}

const scene = new BABYLON.Scene(engine);
scene.clearColor = new BABYLON.Color4(0.012, 0.018, 0.035, 1);
scene.fogMode = BABYLON.Scene.FOGMODE_EXP2;
scene.fogDensity = 0.0038;
scene.fogColor = new BABYLON.Color3(0.012, 0.018, 0.035);
scene.ambientColor = new BABYLON.Color3(0.18, 0.18, 0.24);

// Lighting: warm key (shadow-casting) + cool fill + soft ambient.
const sun = new BABYLON.DirectionalLight('sun', new BABYLON.Vector3(-0.45, -1, 0.25), scene);
sun.position = new BABYLON.Vector3(24, 30, -12);
sun.intensity = 2.15;
sun.diffuse = new BABYLON.Color3(1.0, 0.933, 0.847);

const fill = new BABYLON.HemisphericLight('fill', new BABYLON.Vector3(0, 1, 0), scene);
fill.intensity = 0.62;
fill.diffuse = new BABYLON.Color3(0.62, 0.68, 0.82);
fill.groundColor = new BABYLON.Color3(0.16, 0.14, 0.11);

const rim = new BABYLON.DirectionalLight('rim', new BABYLON.Vector3(0.55, -0.35, 1), scene);
rim.intensity = 0.55;
rim.diffuse = new BABYLON.Color3(0.78, 0.86, 1.0);

// High-resolution PCF soft shadows (kernel blur + PCF filtering).
const shadows = new BABYLON.ShadowGenerator(4096, sun);
shadows.useKernelBlur = true;
shadows.usePercentageCloserFiltering = true;
shadows.setDarkness(0.38);
shadows.bias = 0.0010;
shadows.normalBias = 0.10;
shadows.transparencyShadow = false;

// Procedural IBL environment for crisp PBR reflections.
try {
    const envTexture = buildStudioEnvironmentTexture();
    scene.environmentTexture = new BABYLON.EquiRectangularCubeTexture(envTexture, scene, 256);
    scene.environmentIntensity = 0.90;
} catch (e) {
    console.warn('Procedural studio environment unavailable; continuing with analytic lighting', e);
}

// ACES filmic tone mapping, gentle contrast, warm exposure.
scene.imageProcessingConfiguration.toneMappingEnabled = true;
scene.imageProcessingConfiguration.toneMappingType = BABYLON.ImageProcessingConfiguration.TONEMAPPING_ACES;
scene.imageProcessingConfiguration.contrast = 1.08;
scene.imageProcessingConfiguration.exposure = 1.05;
scene.imageProcessingConfiguration.vignetteEnabled = false;

const camera = new BABYLON.ArcRotateCamera('camera', Math.PI * 0.5, Math.PI * 0.40, 17, new BABYLON.Vector3(0, 2, 0), scene);
camera.attachControl(canvas, true);
camera.lowerRadiusLimit = 2.2;
camera.upperRadiusLimit = 95;
camera.radiusLimit = 95;
camera.lowerBetaLimit = 0.08;
camera.upperBetaLimit = Math.PI * 0.52;
// Calibrated damping: gentle angular sensitivity so small pointer movements
// don't whip the camera, and softened pinch / wheel deltas for precision.
camera.angularSensibilityX = 1700;
camera.angularSensibilityY = 1700;
camera.inertia = 0.78;
camera.panningSensibility = 1000;
camera.panSpeed = 11;
camera.wheelDeltaPercentage = 0.45;
camera.pinchDeltaPercentage = 0.05;
camera.useInputToRotate = true;
camera.useInputToZoom = true;
camera.useInputToPan = true;
const CAM_FOV = 52;
camera.fov = CAM_FOV * Math.PI / 180 * 0.85; // keep slight FOV for orthographic feel
camera.minZ = 0.1;
camera.maxZ = 400;

const renderingPipeline = new BABYLON.DefaultRenderingPipeline('pipeline', true, scene, [camera]);
renderingPipeline.bloomEnabled = true;
renderingPipeline.bloomThreshold = 0.78;
renderingPipeline.bloomWeight = 0.22;
renderingPipeline.bloomScale = 0.32;
renderingPipeline.fxaaEnabled = true;
renderingPipeline.samples = 4;
renderingPipeline.depthOfFieldEnabled = false;
renderingPipeline.reflectionEnabled = false;
renderingPipeline.grainEnabled = false;

// Subtle Screen-Space Ambient Occlusion so feet/crates/bricks ground naturally.
// Attached to the same camera as the default pipeline; falls back cleanly
// when the engine lacks SSAO2 support.
let ssaoPipeline = null;
try {
    if (BABYLON.SSAO2RenderingPipeline && BABYLON.SSAO2RenderingPipeline.IsSupported) {
        ssaoPipeline = new BABYLON.SSAO2RenderingPipeline('ssao2', scene, 0.5, [camera]);
        ssaoPipeline.totalStrength = 1.0;
        ssaoPipeline.maxZ = 0.30;
        ssaoPipeline.radius = 1.4;
        ssaoPipeline.textureSamples = 8;
        ssaoPipeline.bypassBlur = false;
    }
} catch (e) {
    console.warn('SSAO pipeline unavailable; continuing without it', e);
}

// Physics-matched 90 Hz loop drives authoritative state; the render loop
// runs at the display refresh rate and interpolates.
let simTime = 0;             // newest server-published sim_time
let lastFpsAt = 0;           // fps meter tracking
let frames = 0;
let latestState = null;
let prelaunch = true;
let paused = false;
let simSpeed = 1.0;
let xrayMode = false;
let sheetOpen = false;
let sheetFilter = 'all';
let sheetSettleTimer = null;
let reportAutoPrimed = false;
let arenaDrawerOpen = false;
let characterDrawerOpen = false;
let telemetryDrawerOpen = false;
let currentWorldId = null;
let currentRagdollId = null;
let loading = { arena: false, ragdoll: false };

let snapshotBuffer = [];
let lastBufferedSimTime = null;
let sseConnected = false;
let sseEventSource = null;

let limbMeshes = new Map();   // limb name -> BABYLON.Mesh
const meshAnchors = new Map();  // limb name -> anchor node name (pivot-anchored meshes)
const limbBaseColors = new Map();  // limb name -> base albedo (captured at load)
let arenaGroup = null;
let ragdollGroup = null;
let boneVisuals = new Map();
let propVisuals = new Map();
let debrisVisuals = new Map();
let spinnerVisuals = new Map();
let sweeperVisuals = new Map();
let trajectoryLine = null;
let previewSignature = '';


// -----------------------------------------------------------------
// Procedural PBR materials + canvas textures
// -----------------------------------------------------------------
function makeStripesTexture_UNUSED(base, accent, direction = 'vertical') {
    const size = 256;
    const cnv = document.createElement('canvas');
    cnv.width = cnv.height = size;
    const ctx = cnv.getContext('2d');
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, size, size);
    const stripeWidth = direction === 'vertical' ? size / 14 : size / 14;
    const stripeSpacing = size / 7;
    ctx.fillStyle = accent;
    for (let y = -stripeSpacing; y < size + stripeSpacing; y += stripeSpacing) {
        if (direction === 'vertical') {
            ctx.fillRect(0, y, size, stripeWidth * 0.36);
        } else {
            ctx.fillRect(y, 0, stripeWidth * 0.36, size);
        }
    }
    // subtle panel seams
    ctx.strokeStyle = 'rgba(0,0,0,0.22)';
    ctx.lineWidth = 2;
    for (let y = 0; y <= size; y += size / 4) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(size, y); ctx.stroke();
    }
    const tex = new BABYLON.DynamicTexture('stripes' + direction, { width: size, height: size }, scene, true);
    const dctx = tex.getContext();
    dctx.drawImage(cnv, 0, 0);
    tex.update();
    tex.hasAlpha = false;
    tex.wrapU = BABYLON.Texture.WRAP_ADDRESSMODE;
    tex.wrapV = BABYLON.Texture.WRAP_ADDRESSMODE;
    return tex;
}

function pbrMaterial_UNUSED(name, { base, accent, metallic = 0.35, roughness = 0.45, emissive = false }) {
    const mat = new BABYLON.PBRMaterial(name, scene);
    mat.albedoColor = new BABYLON.Color3(base[0] / 255, base[1] / 255, base[2] / 255);
    mat.metallic = metallic;
    mat.roughness = roughness;
    mat.ambientColor = new BABYLON.Color3(base[0] / 255 * 0.35, base[1] / 255 * 0.35, base[2] / 255 * 0.35);
    if (accent) {
        mat.emissiveColor = new BABYLON.Color3(accent[0] / 255 * 0.16, accent[1] / 255 * 0.16, accent[2] / 255 * 0.16);
    }
    if (emissive) {
        mat.emissiveColor = new BABYLON.Color3(accent ? accent[0] / 255 : 0.8, accent ? accent[1] / 255 : 0.8, accent ? accent[2] / 255 : 0.8);
        mat.emissiveIntensity = 0.25;
    }
    return mat;
}

function accentMaterial_UNUSED(name, baseHex, accentHex) {
    const base = hexToRgb(baseHex);
    const accent = hexToRgb(accentHex);
    const mat = pbrMaterial(name, { base, accent, metallic: 0.55, roughness: 0.38 });
    const noise = makeStripesTexture(`rgb(${base[0]},${base[1]},${base[2]})`, `rgb(${accent[0]},${accent[1]},${accent[2]})`, 'vertical');
    mat.albedoTexture = noise;
    mat.metallic = 0.42;
    mat.roughness = 0.4;
    return mat;
}

function hexToRgb(hex) {
    const v = parseInt(hex.replace('#', ''), 16);
    return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

function carbonMaterial_UNUSED(name) {
    const mat = pbrMaterial(name, {
        base: hexToRgb('#14181f'), accent: null, metallic: 0.72, roughness: 0.36,
    });
    mat.ambientColor = new BABYLON.Color3(0.05, 0.055, 0.06);
    return mat;
}

function satinForceMaterial_UNUSED(name, hex) {
    const [r, g, b] = hexToRgb(hex);
    const mat = pbrMaterial(name, { base: [r, g, b], accent: null, metallic: 0.62, roughness: 0.32 });
    return mat;
}

function skeletonMaterial(name, emissiveHex = '#9BE2FF') {
    const [r, g, b] = hexToRgb(emissiveHex);
    const mat = new BABYLON.PBRMaterial(name, scene);
    mat.albedoColor = new BABYLON.Color3(0.05, 0.05, 0.07);
    mat.metallic = 0.15;
    mat.roughness = 0.4;
    mat.emissiveColor = new BABYLON.Color3(r / 255, g / 255, b / 255);
    mat.emissiveIntensity = 1.0;
    mat.alpha = 0.92;
    mat.backFaceCulling = false;
    return mat;
}

function emissiveMaterial_UNUSED(name, hex, intensity = 0.9) {
    const [r, g, b] = hexToRgb(hex);
    const mat = new BABYLON.PBRMaterial(name, scene);
    mat.albedoColor = new BABYLON.Color3(0.02, 0.02, 0.03);
    mat.metallic = 0.1;
    mat.roughness = 0.3;
    mat.emissiveColor = new BABYLON.Color3(r / 255, g / 255, b / 255);
    mat.emissiveIntensity = intensity;
    return mat;
}

// X-Ray bone visuals: archetypal meshes by bone kind
function boneMeshesFor_UNUSED(kind) {
    if (kind === 'arc') {
        return ['torus'];       // rib arches (half-torus)
    }
    if (kind === 'sphere') {
        return ['sphere'];
    }
    if (kind === 'capsule') {
        return ['cylinder'];
    }
    return ['capsule'];
}

// -----------------------------------------------------------------
// Asset loading & hot-reload
// -----------------------------------------------------------------
function disposeGroup(group) {
    if (!group) return;
    for (const child of group.getChildren(child => child instanceof BABYLON.Mesh)) {
        try { shadows.removeShadowCaster(child); } catch (e) {}
        try { child.dispose(false, true); } catch (e) { /* ignore */ }
    }
    try { group.dispose(false, true); } catch (e) { /* ignore */ }
}

async function loadArena(worldId) {
    loading.arena = true;
    try {
        const result = await BABYLON.SceneLoader.ImportMeshAsync('', `${ASSETS_BASE}/worlds/`, `${worldId}.glb`, scene);
        const group = new BABYLON.TransformNode('arena-group', scene);
        const meshes = (result.meshes || []).filter(m => m.name !== '__root__');
        for (const m of meshes) {
            const role = (m.metadata && m.metadata.gltf && m.metadata.gltf.extras && m.metadata.gltf.extras.role) || null;
            m.parent = group;
            m.receiveShadows = true;
            m.isVisible = true;
            if (role === 'spinner' || role === 'sweep') {
                m.isVisible = false; // dynamic overlays re-render these
                m.rollbackConfig = null;
            }
            // Ensure static obstacle geometry casts shadows
            if (role && ['wall', 'pillar', 'ramp', 'stair', 'bounce', 'beam', 'platform', 'launcher', 'hurdle'].indexOf(role) >= 0) {
                shadows.addShadowCaster(m, true);
            }
        }
        if (arenaGroup) { try { disposeGroup(arenaGroup); } catch (e) {} }
        arenaGroup = group;
        currentWorldId = worldId;
        resetObstacleCache();
        fadedObstacles.clear();
    } catch (err) {
        showAssetError(`World '${worldId}' failed to load`, err);
        throw err;
    } finally {
        loading.arena = false;
    }
}

function ensureSlingshotLazy() {
    if (!slingshotGroup) {
        try { ensureSlingshot(); } catch (e) { console.warn('slingshot build failed', e); }
    }
}

async function loadRagdoll(ragdollId) {
    loading.ragdoll = true;
    try {
        const result = await BABYLON.SceneLoader.ImportMeshAsync('', `${ASSETS_BASE}/`, `ragdoll_${ragdollId}.glb`, scene);
        const group = new BABYLON.TransformNode('ragdoll-group', scene);
        const meshes = (result.meshes || []).filter(m => m.name !== '__root__');
        limbMeshes.clear();
        limbBaseColors.clear();
        meshAnchors.clear();
        for (const m of meshes) {
            m.parent = group;
            m.isVisible = true;
            shadows.addShadowCaster(m, true);
            const role = m.name;
            limbMeshes.set(role, m);
            const extras = (m.metadata && m.metadata.gltf && m.metadata.gltf.extras) || {};
            if (extras.pivot === 'parent' && extras.anchor) meshAnchors.set(role, extras.anchor);
            // Clone the source material per limb so per-limb bruising/abrasion
            // tinting doesn't bleed across shared albedo materials.
            if (m.material) {
                try { m.material = m.material.clone('limb-mat-' + m.name); } catch (e) {}
                const srcAlbedo = m.material.albedoColor || m.material.diffuseColor;
                if (srcAlbedo) {
                    limbBaseColors.set(role, new BABYLON.Color3(srcAlbedo.r, srcAlbedo.g, srcAlbedo.b));
                }
            }
        }
        if (ragdollGroup) { try { disposeGroup(ragdollGroup); } catch (e) {} }
        ragdollGroup = group;
        try { teardownSpeedTrail(); } catch (e) {}
        currentRagdollId = ragdollId;
        // Transfer shadow casters for freshly loaded ragdoll
        applySkinMode();
        ensureSlingshotLazy();
    } catch (err) {
        showAssetError(`Character '${ragdollId}' failed to load`, err);
        throw err;
    } finally {
        loading.ragdoll = false;
    }
}

// Direct bond parent for each physics node (head is the root).
const LIMB_PARENT = {
    head: null,
    neck: 'head',
    upper_chest: 'neck',
    mid_torso: 'upper_chest',
    pelvis: 'mid_torso',
    shoulder_l: 'upper_chest',
    shoulder_r: 'upper_chest',
    upper_arm_l: 'shoulder_l',
    upper_arm_r: 'shoulder_r',
    forearm_l: 'upper_arm_l',
    forearm_r: 'upper_arm_r',
    hand_l: 'forearm_l',
    hand_r: 'forearm_r',
    thigh_l: 'pelvis',
    thigh_r: 'pelvis',
    shin_l: 'thigh_l',
    shin_r: 'thigh_r',
    foot_l: 'shin_l',
    foot_r: 'shin_r',
};

// 2-tier 1:1/19-node mapping (physics node -> macro limb) for tint lookup.
const MACRO_TO_PHYSICS = {
    head: ['head'], neck: ['neck'],
    upper_torso: ['upper_chest'], lower_torso: ['mid_torso', 'pelvis'],
    upper_arm_l: ['shoulder_l', 'upper_arm_l'], upper_arm_r: ['shoulder_r', 'upper_arm_r'],
    forearm_l: ['forearm_l'], forearm_r: ['forearm_r'],
    hand_l: ['hand_l'], hand_r: ['hand_r'],
    thigh_l: ['thigh_l'], thigh_r: ['thigh_r'],
    shin_l: ['shin_l'], shin_r: ['shin_r'],
    foot_l: ['foot_l'], foot_r: ['foot_r'],
};

const bruisePalette = new BABYLON.Color3(0.33, 0.08, 0.17);   // deep purple-crimson
const abrasionPalette = new BABYLON.Color3(0.46, 0.17, 0.09); // reddish-dark road-rash

// This minified Babylon build exposes Color3 components as r/g/b (the .x/.y/.z
// accessors are null), so lerp colors with explicit component math.
const BLACK_COLOR = new BABYLON.Color3(0, 0, 0);
function lerpColor(dst, target, t) {
    dst.set(
        dst.r + (target.r - dst.r) * t,
        dst.g + (target.g - dst.g) * t,
        dst.b + (target.b - dst.b) * t
    );
    return dst;
}

// Per-frame per-limb bruise / road-rash tinting. The physics node table keys the
// soft-tissue report by node name, so fold each macro-limb's contributing nodes
// and take the strongest intensity (never sum).
function applySkinTints(state, time) {
    if (!limbMeshes || !limbMeshes.size) return;
    const soft = (state.soft_tissue || {}).nodes || {};
    for (const [name, mesh] of limbMeshes) {
        const base = limbBaseColors.get(name);
        if (!base || !mesh || !mesh.material) continue;
        const mat = mesh.material;
        const nodes = MACRO_TO_PHYSICS[name] || [name];
        let bruise = 0.0, abrasion = 0.0;
        for (const node of nodes) {
            const st = soft[node];
            if (!st) continue;
            bruise = Math.max(bruise, st.bruise || 0);
            abrasion = Math.max(abrasion, st.abrasion || 0);
        }
        const maxI = Math.max(bruise, abrasion);
        const srcAlbedo = mat.albedoColor || mat.diffuseColor;
        if (!srcAlbedo) continue;
        if (maxI > 0.02) {
            const tint = (abrasion > bruise) ? abrasionPalette : bruisePalette;
            const target = BABYLON.Color3.Lerp(base, tint, Math.min(1, maxI * 0.92));
            lerpColor(srcAlbedo, target, 0.08);
            // Pulsing crimson trauma highlight on heavy bruises, and a steady
            // ember-ish glow for abrasion streaks.
            const pulse = bruise > 0.35 ? (0.42 + 0.26 * Math.sin(time * 7.0)) : 0;
            const glowR = Math.min(0.9, pulse + abrasion * 0.30);
            const glow = new BABYLON.Color3(glowR, 0.05, 0.07);
            if (mat.emissiveColor) { lerpColor(mat.emissiveColor, glow, 0.12); }
        } else {
            lerpColor(srcAlbedo, base, 0.06);
            if (mat.emissiveColor) {
                lerpColor(mat.emissiveColor, BLACK_COLOR, 0.10);
            }
        }
    }
}

function applySkinMode() {
    if (!ragdollGroup) return;
    for (const child of ragdollGroup.getChildren(child => child instanceof BABYLON.Mesh)) {
        const mats = Array.isArray(child.material) ? child.material : [child.material];
        for (const m of mats) {
            if (!m) continue;
            if (xrayMode) {
                m.alpha = 0.26;
                m.transparencyMode = BABYLON.Material.MATERIAL_ALPHABLEND;
                m.backFaceCulling = false;
            } else {
                m.alpha = 1.0;
                m.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
                m.backFaceCulling = true;
            }
            m.needAlphaBlending = xrayMode;
            m.useAlphaFromAlbedoTexture = false;
        }
    }
}

function showAssetError(message, err) {
    console.error(message, err);
    statusText.textContent = message + ' — check console for details';
    statusPill.className = 'pill paused';
    statusPill.textContent = 'Asset Error';
}

// -----------------------------------------------------------------
// Line-of-sight obstacle list (refreshed per frame; throttled scan)
// -----------------------------------------------------------------
let obstacleCache = { list: [], key: null, time: 0 };

function buildObstacleList() {
    // Collect AABB boxes of everything static in the arena (walls/ramps/pillars/stairs/launcher etc.)
    if (!arenaGroup) return [];
    const boxes = [];
    for (const child of arenaGroup.getChildren(child => child instanceof BABYLON.Mesh)) {
        if (!child.isVisible) continue;
        const role = (child.metadata && child.metadata.gltf && child.metadata.gltf.extras && child.metadata.gltf.extras.role) || null;
        if (role === 'spinner' || role === 'sweep') continue; // dynamic; skip for LOS
        if (!child.getBoundingInfo) continue;
        const min = child.getBoundingInfo().boundingBox.minimumWorld;
        const max = child.getBoundingInfo().boundingBox.maximumWorld;
        if (!min || !max || !isFinite(min.x) || !isFinite(max.x)) continue;
        const sx = max.x - min.x, sy = max.y - min.y, sz = max.z - min.z;
        if (sx * sy * sz < 0.2) continue;                     // tiny trims
        const minArr = [min.x, min.y, min.z];
        const maxArr = [max.x, max.y, max.z];
        boxes.push({ name: child.name || role, role, min: minArr, max: maxArr, box: { min: minArr, max: maxArr }, mesh: child });
    }
    return boxes;
}

function getObstacleList() {
    const now = performance.now();
    const worldKey = currentWorldId || 'none';
    if (obstacleCache.key === worldKey && now - obstacleCache.time < 250) return obstacleCache.list;
    const list = buildObstacleList();
    obstacleCache = { list, key: worldKey, time: now };
    window.__ragdollObstacles = list.map(e => ({ name: e.name, role: e.role, min: e.min, max: e.max, mesh: e.mesh }));
    return list;
}

function resetObstacleCache() { obstacleCache = { list: [], key: null, time: 0 }; }

// -----------------------------------------------------------------
// Snapshot buffer + interpolation (dead-reckoning)
// -----------------------------------------------------------------
// ---------------------------------------------------------------------
// StateInterpolator: compact-frame ring buffer + adaptive playout delay.
// Frames are sorted by sim_time; seq is used to drop late/duplicate packets.
// The interpolated pose is rended at (newest - playout_delay) using a
// velocity-assisted cubic Hermite spline for positions and quaternion slerp
// for rotations — the same curve the physics solver traces.
// ---------------------------------------------------------------------
let lastSeq = 0;
let lastArrivalMs = 0;
let staleRenderMode = false;
let errorBlend = null;
let lastRenderedPose = null;

// Live network-quality telemetry (populated by the ping loop + arrival sampler)
const network = {
    pingMs: 0,
    jitterMs: 0,
    smoothedFrameIntervalMs: 1000 / 45,
    bufferDelayMs: 0,
    signal: 'unknown',   // unknown | green | amber | red
};

function recordFrameInterval(arrivalMs) {
    if (lastArrivalMs && arrivalMs > lastArrivalMs) {
        const dt = arrivalMs - lastArrivalMs;
        if (dt > 0.5 && dt < 1000) {
            network.smoothedFrameIntervalMs = network.smoothedFrameIntervalMs * 0.75 + dt * 0.25;
        }
    }
    lastArrivalMs = arrivalMs;
}

function targetPlayoutDelayMs() {
    const frameInterval = network.smoothedFrameIntervalMs || (1 / 45 * 1000);
    return clampNum(1.5 * frameInterval + 2.0 * (network.jitterMs || 0), PLAYOUT_MIN_MS, PLAYOUT_MAX_MS);
}

let syntheticArrivalOverride = null;   // test-only: fake arrival timestamp

function pushSnapshot(state) {
    if (!state || typeof state.sim_time !== 'number') return;
    const now = (syntheticArrivalOverride !== null) ? syntheticArrivalOverride : performance.now();
    recordFrameInterval(now);
    const seq = typeof state.seq === 'number' ? state.seq : null;
    if (seq !== null && seq <= lastSeq) return;  // drop late/out-of-order/duplicate packets
    if (seq !== null) lastSeq = seq;
    // Reset the buffer on a catastrophic discontinuity (e.g. world/character
    // swap or a large reset) — the old frames would otherwise interpolate
    // across unrelated flight phases.
    if (lastBufferedSimTime !== null && state.sim_time < lastBufferedSimTime - 0.5) {
        snapshotBuffer = [];
        lastBufferedSimTime = null;
    }
    if (lastBufferedSimTime !== null && state.sim_time < lastBufferedSimTime) return;
    lastBufferedSimTime = state.sim_time;
    snapshotBuffer.push({ state, arrivalMs: now, seq });
    if (snapshotBuffer.length > MAX_BUFFER) snapshotBuffer.shift();
    // If we were in extrapolation mode (buffer stale), ramp a 100ms error
    // blend from the last rendered pose into this new interpolated pose so
    // recovery never snaps.
    if (staleRenderMode && lastRenderedPose) {
        errorBlend = { startedMs: now, pose: lastRenderedPose };
    }
    staleRenderMode = false;
}

function clampNum(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

function lerpScalar(a, b, t) { return a + (b - a) * t; }

function nodeSlerp(n0, n1, t, dt) {
    if (!n0) return n1;
    // Velocity-assisted cubic Hermite spline on positions — follows the true
    // parabolic arc instead of a chord shortcut; dt is in sim-seconds.
    const h00 = 2 * t * t * t - 3 * t * t + 1;
    const h10 = t * t * t - 2 * t * t + t;
    const h01 = -2 * t * t * t + 3 * t * t;
    const h11 = t * t * t - t * t;
    const ax = h00 * n0.x + h10 * dt * (n0.vx || 0) + h01 * n1.x + h11 * dt * (n1.vx || 0);
    const ay = h00 * n0.y + h10 * dt * (n0.vy || 0) + h01 * n1.y + h11 * dt * (n1.vy || 0);
    const az = h00 * n0.z + h10 * dt * (n0.vz || 0) + h01 * n1.z + h11 * dt * (n1.vz || 0);
    // Slerp rotations via BABYLON (unit-length, shortest-arc).
    const q0 = new BABYLON.Quaternion(n0.qx || 0, n0.qy || 0, n0.qz || 0, n0.qw !== undefined ? n0.qw : 1);
    const q1 = new BABYLON.Quaternion(n1.qx || 0, n1.qy || 0, n1.qz || 0, n1.qw !== undefined ? n1.qw : 1);
    const q = BABYLON.Quaternion.Slerp(q0, q1, t);
    return { ...n1, x: ax, y: ay, z: az, qx: q.x, qy: q.y, qz: q.z, qw: q.w };
}

function buildInterpolatedState(s0, s1, t, dt) {
    const s0Nodes = new Map((s0.nodes || []).map(n => [n.name, n]));
    const out = { ...s1 };
    out.nodes = (s1.nodes || []).map(n1 => nodeSlerp(s0Nodes.get(n1.name) || n1, n1, t, dt));
    const s0Bones = new Map((s0.bones || []).map(b => [b.name, b]));
    out.bones = (s1.bones || []).map(b1 => {
        const b0 = s0Bones.get(b1.name) || b1;
        return {
            ...b1,
            x: lerpScalar(b0.x, b1.x, t), y: lerpScalar(b0.y, b1.y, t), z: lerpScalar(b0.z, b1.z, t),
            dx: lerpScalar(b0.dx || 0, b1.dx || 0, t), dy: lerpScalar(b0.dy || 0, b1.dy || 0, t), dz: lerpScalar(b0.dz || 0, b1.dz || 0, t),
        };
    });
    out.debris = s1.debris;
    out.props = s1.props;
    out.spinners = s1.spinners;
    out.sweepers = s1.sweepers;
    return out;
}

function capturePose(sampled) {
    const nodes = new Map();
    for (const n of (sampled.nodes || [])) {
        nodes.set(n.name, { x: n.x, y: n.y, z: n.z, qx: n.qx, qy: n.qy, qz: n.qz, qw: n.qw });
    }
    return { nodes };
}

function blendPose(sampled) {
    if (!errorBlend) return null;
    const ageMs = performance.now() - errorBlend.startedMs;
    if (ageMs >= BLEND_WINDOW_MS) { errorBlend = null; return null; }
    const t = Math.min(1, ageMs / BLEND_WINDOW_MS);
    // Ease-out over exactly one blend window: smooth, no visible snap.
    const ease = 1 - (1 - t) * (1 - t);
    return { pose: errorBlend.pose, ease };
}

function applyPoseBlend(sampled, pose) {
    if (!pose || !pose.pose) return sampled;
    const blendedNodes = (sampled.nodes || []).map(n => {
        const from = pose.pose.nodes.get(n.name);
        if (!from) return n;
        const x = from.x + (n.x - from.x) * pose.ease;
        const y = from.y + (n.y - from.y) * pose.ease;
        const z = from.z + (n.z - from.z) * pose.ease;
        const q0 = new BABYLON.Quaternion(from.qx || 0, from.qy || 0, from.qz || 0, from.qw !== undefined ? from.qw : 1);
        const q1 = new BABYLON.Quaternion(n.qx || 0, n.qy || 0, n.qz || 0, n.qw !== undefined ? n.qw : 1);
        const q = BABYLON.Quaternion.Slerp(q0, q1, pose.ease);
        return { ...n, x, y, z, qx: q.x, qy: q.y, qz: q.z, qw: q.w };
    });
    const out = { ...sampled, nodes: blendedNodes };
    return out;
}

// Bounded, gravity-aware dead-reckoning extrapolation. dt is in sim-seconds
// (wall-clock dt scaled by time_scale) and is clamped to <= 150ms so limbs
// never drift through floors.
function extrapolate(state, dt, timeScale) {
    if (dt <= 0) return state;
    const dt_s = Math.min(dt, INTERP_MAX_EXTRAPOLATE_MS / 1000);
    const gravity = state.gravity || 9.81;
    const out = { ...state };
    out.nodes = (state.nodes || []).map(n => ({
        ...n,
        x: n.x + (n.vx || 0) * dt_s,
        y: n.y + (n.vy || 0) * dt_s - 0.5 * gravity * dt_s * dt_s,
        z: n.z + (n.vz || 0) * dt_s,
    }));
    out.bones = (state.bones || []).map(b => ({
        ...b,
        x: b.x + (b.dx || 0) * dt_s,
        y: b.y + (b.dy || 0) * dt_s - 0.5 * gravity * dt_s * dt_s,
        z: b.z + (b.dz || 0) * dt_s,
    }));
    out.debris = (state.debris || []).map(d => ({
        ...d,
        x: d.x + (d.vx || 0) * dt_s,
        y: d.y + (d.vy || 0) * dt_s - 0.5 * gravity * dt_s * dt_s,
        z: d.z + (d.vz || 0) * dt_s,
    }));
    return out;
}

// Render target: interpolate the two buffered frames straddling the playout
// time, or dead-reckon past the newest frame when the buffer is stale.
// `lastRenderedPose` is captured every call so a packet-recovery can blend
// back into the new pose instead of snapping.
function readSampled() {
    if (snapshotBuffer.length === 0) return null;
    const newest = snapshotBuffer[snapshotBuffer.length - 1];
    const now = performance.now();
    const delayMs = targetPlayoutDelayMs();
    const targetWall = now - delayMs;

    // Find the segment containing the playout wall time (first k whose upper
    // arrival is >= targetWall).
    let s0 = null, s1 = null;
    for (let k = 0; k < snapshotBuffer.length - 1; k++) {
        const a = snapshotBuffer[k], b = snapshotBuffer[k + 1];
        if (targetWall >= a.arrivalMs && targetWall <= b.arrivalMs) { s0 = a; s1 = b; break; }
    }

    let sampled = null;
    let mode = 'interpolate';

    if (s0 && s1) {
        const arrivalDt = Math.max(0.5, s1.arrivalMs - s0.arrivalMs);
        const t = clampNum((targetWall - s0.arrivalMs) / arrivalDt, 0, 1);
        const simDt = Math.max(1e-6, s1.state.sim_time - s0.state.sim_time);
        const timeScale = s1.state.time_scale || s0.state.time_scale || 1.0;
        // Interpolate in sim-time space — slow-motion advances the sim_time
        // gap at time_scale, so bullet-time runs in genuine slow motion.
        const targetSim = s0.state.sim_time + simDt * t;
        sampled = buildInterpolatedState(s0.state, s1.state, t, simDt);
        sampled.sim_time = targetSim;
        sampled.time_scale = timeScale;
    } else if (snapshotBuffer.length === 1) {
        // Only a single frame (just connected): extrapolate from it.
        const wallDt = Math.max(0, targetWall - newest.arrivalMs);
        const timeScale = newest.state.time_scale || 1.0;
        const simDt = Math.min(wallDt, INTERP_MAX_EXTRAPOLATE_MS) / 1000 * timeScale;
        sampled = extrapolate(newest.state, simDt, timeScale);
        sampled.sim_time = newest.state.sim_time + simDt;
        sampled.time_scale = timeScale;
        mode = 'extrapolate';
    } else {
        // Buffer stale (no frames arrived inside the playout window): dead-reckon.
        const wallDt = Math.max(0, targetWall - newest.arrivalMs);
        const timeScale = newest.state.time_scale || 1.0;
        const simDt = Math.min(wallDt, INTERP_MAX_EXTRAPOLATE_MS) / 1000 * timeScale;
        sampled = extrapolate(newest.state, simDt, timeScale);
        sampled.sim_time = newest.state.sim_time + simDt;
        sampled.time_scale = timeScale;
        mode = 'extrapolate';
    }

    staleRenderMode = (mode === 'extrapolate');
    const blend = blendPose(sampled);
    if (blend) sampled = applyPoseBlend(sampled, blend);
    lastRenderedPose = capturePose(sampled);
    return sampled;
}

// -----------------------------------------------------------------
// Slingshot: 3D fork, elastic bands, pouch + live aim state
// -----------------------------------------------------------------
const SS = window.RagdollSlingshotMath;
const aim = {
    active: false,
    rest: new BABYLON.Vector3(0, 1.95, 0),
    pull: new BABYLON.Vector3(0, 0, 0),
    pullRaw: new BABYLON.Vector3(0, 0, 0),
    pointerSpeed: 0,
    lastPoint: null,
    lastMoveMs: 0,
    planeNormal: null,
    planePoint: null,
    lastBailReason: null,
    trajectory: null,   // backend-computed obstacle-aware preview for the current pull
    trajectoryTimer: null,
};
let aiming = false;          // is the user dragging the ragdoll right now
let lastPreviewPostMs = 0;
let lastPreviewWeak = false;

// Slingshot meshes (built lazily once the scene is ready)
let slingshotGroup = null;
let slingshotFork = null;      // TransformNode
let ssForkTipL = null;
let ssForkTipR = null;
let ssPouch = null;
let ssBandL = null;
let ssBandR = null;
let ssRing = null;
let ringMaterial = null;
let bandMaterial = null;
const SS_REST = new BABYLON.Vector3(0, 1.95, 0);
const SS_BASE_Y = 1.4;

function ensureSlingshot() {
    if (slingshotGroup) return;
    slingshotGroup = new BABYLON.TransformNode('slingshot', scene);
    // Fork base + two tilted prongs
    const baseMat = new BABYLON.PBRMaterial('ss-base-mat', scene);
    baseMat.albedoColor = new BABYLON.Color3(0.32, 0.24, 0.16);
    baseMat.metallic = 0.25; baseMat.roughness = 0.6;

    const base = BABYLON.MeshBuilder.CreateBox('ss-base', { width: 0.9, height: 0.12, depth: 0.5 }, scene);
    base.position.set(0, SS_BASE_Y + 0.06, 0);
    base.material = baseMat;
    base.parent = slingshotGroup;
    shadows.addShadowCaster(base, true);

    const prongMat = new BABYLON.PBRMaterial('ss-prong-mat', scene);
    prongMat.albedoColor = new BABYLON.Color3(0.42, 0.31, 0.19);
    prongMat.metallic = 0.3; prongMat.roughness = 0.55;

    for (const side of [-1, 1]) {
        const prong = BABYLON.MeshBuilder.CreateCylinder('ss-prong-' + side,
            { diameter: 0.11, height: 0.86, tessellation: 10 }, scene);
        prong.position.set(side * 0.32, SS_BASE_Y + 0.12 + 0.43, 0);
        prong.rotation.z = side * -0.22;
        prong.rotation.x = -0.10;
        prong.material = prongMat;
        prong.parent = slingshotGroup;
        shadows.addShadowCaster(prong, true);
        // Deterministic tip offset matching the lean above.
        const tip = new BABYLON.Vector3(side * Math.sin(0.22) * 0.43, Math.cos(0.22) * 0.43, -0.10 * 0.43)
            .add(prong.position);
        if (side < 0) ssForkTipL = tip; else ssForkTipR = tip;
    }

    // Pouch: a small horizontal bar at chest height
    const pouchMat = new BABYLON.PBRMaterial('ss-pouch-mat', scene);
    pouchMat.albedoColor = new BABYLON.Color3(0.22, 0.16, 0.11);
    pouchMat.metallic = 0.2; pouchMat.roughness = 0.5;
    ssPouch = BABYLON.MeshBuilder.CreateBox('ss-pouch', { width: 0.52, height: 0.09, depth: 0.16 }, scene);
    ssPouch.material = pouchMat;
    ssPouch.position.copyFrom(SS_REST);
    ssPouch.parent = slingshotGroup;
    shadows.addShadowCaster(ssPouch, true);

    // Elastic bands: thin boxes oriented along the elastic strand.
    const bandMat = new BABYLON.StandardMaterial('ss-band-mat', scene);
    bandMaterial = bandMat;
    bandMat.diffuseColor = new BABYLON.Color3(0.78, 0.24, 0.20);
    bandMat.specularColor = new BABYLON.Color3(0.05, 0.05, 0.05);
    ssBandL = BABYLON.MeshBuilder.CreateBox('ss-band-l', { width: 0.05, height: 0.05, depth: 1 }, scene);
    ssBandL.material = bandMat;
    ssBandL.isPickable = false;
    ssBandR = BABYLON.MeshBuilder.CreateBox('ss-band-r', { width: 0.05, height: 0.05, depth: 1 }, scene);
    ssBandR.material = bandMat;
    ssBandR.isPickable = false;

    // Target ring for the predicted impact (only shown while aiming)
    ringMaterial = new BABYLON.StandardMaterial('ss-ring-mat', scene);
    ringMaterial.emissiveColor = new BABYLON.Color3(0.99, 0.83, 0.30);
    ringMaterial.disableLighting = true;
    ringMaterial.alphaMode = BABYLON.Engine.ALPHA_ADD;
    ringMaterial.alpha = 0.85;
    ssRing = BABYLON.MeshBuilder.CreateDisc('ss-ring', { radius: 0.22, tessellation: 28 }, scene);
    ssRing.rotation.x = Math.PI / 2;
    ssRing.material = ringMaterial;
    ssRing.isPickable = false;
    ssRing.isVisible = false;
}

function syncBand(band, tip, pouch) {
    const dir = pouch.subtract(tip);
    const len = dir.length();
    if (len < 0.02) { band.isVisible = false; return; }
    band.isVisible = true;
    band.position.copyFrom(tip.add(pouch).scale(0.5));
    band.lookAt(pouch);
    band.scaling.set(1, 1, len);
}

function syncSlingshotVisuals(pull) {
    if (!slingshotGroup) return;
    const pouchPos = SS_REST.add(pull);
    ssPouch.position.set(pouchPos.x, pouchPos.y, pouchPos.z);
    syncBand(ssBandL, ssForkTipL, pouchPos);
    syncBand(ssBandR, ssForkTipR, pouchPos);
    // Shift the elastic bands with tension: calm crimson at rest -> hot amber
    // at full pull, so the player reads power at a glance.
    const tension = Math.min(1, pull.length() / 1.3);
    if (bandMaterial && bandMaterial.diffuseColor) {
        const base = { r: 0.78, g: 0.24, b: 0.20 };
        const hot = { r: 1.00, g: 0.66, b: 0.12 };
        const c = bandMaterial.diffuseColor;
        c.set(base.r + (hot.r - base.r) * tension, base.g + (hot.g - base.g) * tension, base.b + (hot.b - base.b) * tension);
    }
}

// ---------- aim lifecycle ----------
function isSlingshotTarget(meshName) {
    if (!meshName) return false;
    return limbMeshes.has(meshName) || pickMatchesSlingshot(meshName);
}

function pointerRay(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    return scene.createPickingRay(x, y, BABYLON.Matrix.IdentityReadOnly, camera);
}

function restPointWorld() {
    const sp = latestState && latestState.spawn_point;
    // Empty canvas drag still needs a valid plane: fall back to a stable point.
    if (sp) return new BABYLON.Vector3(sp.x, (sp.y || 1.5) + 0.45, sp.z || 0);
    return new BABYLON.Vector3(0, 1.95, 0);
}

function aimPlaneFrom(rest) {
    // Plane facing the camera through the rest point.
    const fwd = camera.target.subtract(camera.position).normalize();
    return { normal: fwd, point: rest.clone() };
}

function aimPointOnPlane(raw) {
    // Ray-plane intersection (analytic). Returns Vector3 or null.
    const plane = aim.plane;
    if (!plane) return null;
    const denom = raw.direction.dot(plane.normal);
    if (Math.abs(denom) < 1e-8) return null;
    const toP = plane.point.subtract(raw.origin);
    const t = toP.dot(plane.normal) / denom;
    if (t <= 0) return null;
    return raw.origin.add(raw.direction.scale(t));
}

function pointerOnCanvas(event) {
    const rect = canvas.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
}

function startAim(event) {
    if (aiming) return;
    if (latestState && latestState.launched && !latestState.settled) return; // mid-flight
    if (latestState && latestState.settled) {
        // Grab the ragdoll after a landing: reload the slingshot then aim.
        resetFlightSilently();
    }
    collapseDrawers(); // clear the panel so it cannot occlude the 3D aim view
    aiming = true;
    aim.active = true;
    const rest = restPointWorld();
    // Pull is measured from the pouch/rest; the ragdoll is visual-offset only.
    SS_REST.set(rest.x, rest.y, rest.z);
    aim.rest = rest;
    aim.pull.set(0, 0, 0);
    aim.pullRaw.set(0, 0, 0);
    aim.pointerSpeed = 0;
    aim.lastPoint = null;
    aim.lastMoveMs = performance.now();
    aim.plane = aimPlaneFrom(rest);
    aim.trajectory = null;
    if (aim.trajectoryTimer) { clearTimeout(aim.trajectoryTimer); aim.trajectoryTimer = null; }
    lastPreviewWeak = false;
    camera.detachControl(canvas);
}

function updateAim(event) {
    if (!aiming) return;
    const raw = pointerRay(event.clientX, event.clientY);
    const point = aimPointOnPlane(raw);
    if (!point) {
        aim.lastBailReason = raw ? 't<=0 or denom~0' : 'no ray';
        return;
    }
    aim.lastBailReason = null;
    const now = performance.now();
    if (aim.lastPoint && now - aim.lastMoveMs > 0) {
        const dtm = Math.max(1, now - aim.lastMoveMs) / 1000;
        const dist = aim.lastPoint.subtract(point).length();
        aim.pointerSpeed = aim.pointerSpeed * 0.4 + (dist / dtm) * 0.6;
    }
    aim.lastPoint = point.clone();
    aim.lastMoveMs = now;
    const pull = point.subtract(aim.rest);
    // Screen-space displacement from the pouch rest point drives the
    // deadzone + viewport-relative normalized pull (see slingshot-math.js).
    const restXY = projectToScreen(aim.rest);
    const rect = canvas.getBoundingClientRect();
    const screenOffset = restXY ? [event.clientX - rect.left - restXY.x, event.clientY - rect.top - restXY.y] : null;
    const target = SS.normalizedPull([pull.x, pull.y, pull.z], screenOffset, rect.width, rect.height);
    aim.pullRaw.set(target[0], target[1], target[2]);
    if (now - lastPreviewPostMs > 80) {
        lastPreviewPostMs = now;
        const vel = SS.launchVelocity([aim.pullRaw.x, aim.pullRaw.y, aim.pullRaw.z]);
        const mag = Math.hypot(vel[0], vel[1], vel[2]);
        if (mag >= 1.0) {
            postControl({ action: 'preview', velocity: vel });
            fetchAimTrajectory(vel);
            lastPreviewWeak = false;
        } else {
            // Weak pull — below the launch threshold: the server rejects
            // preview for mag < 1.0 (and we don't want preview frames for a
            // pull that can't launch).  Clear any stale trajectory instead.
            if (!lastPreviewWeak) {
                lastPreviewWeak = true;
                postControl({ action: 'preview', velocity: null });
            }
            if (aim.trajectoryTimer) { clearTimeout(aim.trajectoryTimer); aim.trajectoryTimer = null; }
            aim.trajectory = null;
        }
    }
}

// Backend-computed obstacle-aware trajectory for the current pull, used to
// snap the Target Lock Reticle onto the predicted impact point.
function fetchAimTrajectory(vel) {
    if (aim.trajectoryTimer) clearTimeout(aim.trajectoryTimer);
    aim.trajectoryTimer = setTimeout(async () => {
        const mag = Math.hypot(vel[0], vel[1], vel[2]);
        if (!isFinite(mag) || mag < 1.0) { aim.trajectory = null; return; }
        try {
            const resp = await fetch(`/ragdoll/trajectory?velocity=${vel[0].toFixed(3)},${vel[1].toFixed(3)},${vel[2].toFixed(3)}`);
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const data = await resp.json();
            aim.trajectory = data;
            if (aiming) buildTrajectoryLine(data.points || []);
        } catch (e) { aim.trajectory = null; }
    }, 90);
}

function updateTargetRing() {
    if (!ssRing) return;
    if (!aiming) { ssRing.isVisible = false; return; }
    const traj = aim.trajectory;
    let impact = null;
    if (traj && traj.impact_point) {
        impact = traj.impact_point;
    } else {
        const preview = latestState && latestState.preview;
        if (preview && preview.length >= 2) impact = firstArcHit(preview);
    }
    if (!impact) { ssRing.isVisible = false; return; }
    ssRing.position.set(impact.x, impact.y, impact.z);
    const pulse = 1 + 0.10 * Math.sin(performance.now() * 0.008);
    ssRing.scaling.setAll(pulse);
    ssRing.isVisible = true;
}

function smoothAimPull(dt) {
    // Ease the displayed pull toward the raw target (fast snap).
    const k = 1 - Math.exp(-dt * 22);
    aim.pull.x += (aim.pullRaw.x - aim.pull.x) * k;
    aim.pull.y += (aim.pullRaw.y - aim.pull.y) * k;
    aim.pull.z += (aim.pullRaw.z - aim.pull.z) * k;
    syncSlingshotVisuals(aim.pull);
}

// Optimistic launch: local release feedback + predicted motion while the
// POST /ragdoll/control is in flight, so the user never waits on the network.
// Hands off to the authoritative server stream as soon as the launch frame
// arrives; cancels if the request fails.
let optimistic = null;  // { startMs, vel, spin }

function startOptimisticLaunch(velocity, spin) {
    optimistic = { startMs: performance.now(), vel: velocity, spin: spin || 0 };
}

function cancelOptimisticLaunch() {
    optimistic = null;
}

function optimisticPose() {
    if (!optimistic || !latestState) return null;
    const ageMs = performance.now() - optimistic.startMs;
    if (ageMs > OPTIMISTIC_LAUNCH_MS) { optimistic = null; return null; }
    if (latestState.launched) return null;  // authoritative stream already in charge
    const dt = ageMs / 1000;
    const gravity = (latestState && latestState.gravity) || 9.81;
    const v = optimistic.vel || [0, 0, 0];
    // Local kinematic prediction: rigid translation + slight pitch toward the
    // launch direction, the first ~80ms before the server takes over.
    const pitch = Math.min(0.22, dt * 1.6);
    const yawQ = Math.atan2(v[0] || 0, v[2] || 0);
    const sin = Math.sin(pitch / 2), cos = Math.cos(pitch / 2);
    const pqx = 0, pqy = -Math.sin(yawQ) * sin, pqz = Math.cos(yawQ) * sin, pqw = cos;
    const nodeDX = v[0] * dt, nodeDY = v[1] * dt - 0.5 * gravity * dt * dt, nodeDZ = v[2] * dt;
    const nodes = (latestState.nodes || []).map(n => {
        const q0 = new BABYLON.Quaternion(n.qx || 0, n.qy || 0, n.qz || 0, n.qw !== undefined ? n.qw : 1);
        const q = q0.multiply(new BABYLON.Quaternion(pqx, pqy, pqz, pqw));
        return {
            ...n,
            x: n.x + nodeDX, y: n.y + nodeDY, z: n.z + nodeDZ,
            qx: q.x, qy: q.y, qz: q.z, qw: q.w,
        };
    });
    const out = {
        ...latestState,
        nodes,
        launched: true,
        preview: [],
        sim_time: (latestState.sim_time || 0) + dt,
        time_scale: 1.0,
    };
    return out;
}

function endAim(cancelled) {
    if (!aiming) return;
    aiming = false;
    aim.active = false;
    const pullSnapshot = [aim.pullRaw.x, aim.pullRaw.y, aim.pullRaw.z];
    const mag = Math.hypot(pullSnapshot[0], pullSnapshot[1], pullSnapshot[2]);
    camera.attachControl(canvas, true);
    aim.pullRaw.set(0, 0, 0);
    aim.trajectory = null;
    if (aim.trajectoryTimer) { clearTimeout(aim.trajectoryTimer); aim.trajectoryTimer = null; }
    ssRing && (ssRing.isVisible = false);
    if (cancelled) {
        return;
    }
    if (mag < 0.15) { return; } // too small: cancel like a weak flick
    const velocity = SS.launchVelocity(pullSnapshot);
    const spin = SS.spinRads(pullSnapshot, Math.min(12, aim.pointerSpeed * 0.5));
    if (!SS.isLaunchable(velocity)) {
        statusText.textContent = 'Pull too weak to launch';
        statusPill.className = 'pill pre'; statusPill.textContent = 'Aim';
        return;
    }
    // Optimistic: snap the bands, start local predicted motion immediately.
    startOptimisticLaunch(velocity, spin);
    statusText.textContent = 'Launched — server stream takes over';
    postControl({ action: 'launch', velocity, spin_rads: spin }).then((body) => {
        if (!body || !body.launched) {
            cancelOptimisticLaunch();
            statusText.textContent = 'Launch failed — adjust the aim and retry';
            statusPill.className = 'pill paused';
        }
    }).catch(() => {
        cancelOptimisticLaunch();
        statusText.textContent = 'Launch failed — adjust the aim and retry';
        statusPill.className = 'pill paused';
    });
}

function clampPullVec(pull) {
    const mag = pull.length();
    if (mag <= SS.MAX_PULL) return [pull.x, pull.y, pull.z];
    const k = SS.MAX_PULL / mag;
    return [pull.x * k, pull.y * k, pull.z * k];
}

// First point along the arc where the ragdoll would land: the earliest
// obstacle hit (ray-AABB) or ground crossing, whichever comes first. Falls
// back to the arc's last point when the preview never leaves the air.
function firstArcHit(points) {
    const obs = getObstacleList();
    const n = points.length;
    let best = null;   // { arc, x, y, z }
    let arc = 0;
    for (let i = 1; i < n; i++) {
        const a = points[i - 1], b = points[i];
        const dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z;
        const segLen = Math.hypot(dx, dy, dz);
        if (segLen < 1e-9) continue;
        const dir = [dx / segLen, dy / segLen, dz / segLen];
        // Ground crossing
        if (a.y > 0 && b.y <= 0) {
            const frac = a.y / (a.y - b.y);
            const cand = { arc: arc + frac * segLen, x: a.x + dx * frac, y: 0.02, z: a.z + dz * frac };
            if (!best || cand.arc < best.arc) best = cand;
        }
        // Obstacle crossings along this segment
        for (const entry of obs) {
            const t = C.rayIntersectAABB([a.x, a.y, a.z], dir, { min: entry.min, max: entry.max });
            if (t !== null && t > 0 && t < segLen) {
                const cand = { arc: arc + t, x: a.x + dir[0] * t, y: a.y + dir[1] * t, z: a.z + dir[2] * t };
                if (!best || cand.arc < best.arc) best = cand;
            }
        }
        arc += segLen;
    }
    if (best) return best;
    const last = points[n - 1];
    return { x: last.x, y: Math.max(0.02, last.y), z: last.z };
}

// Ease the pouch/pull toward the raw target and push visuals every frame.
function tickSlingshot(dt) {
    if (!aiming) aim.pullRaw.set(0, 0, 0);
    const k = 1 - Math.exp(-dt * 22);
    aim.pull.x += (aim.pullRaw.x - aim.pull.x) * k;
    aim.pull.y += (aim.pullRaw.y - aim.pull.y) * k;
    aim.pull.z += (aim.pullRaw.z - aim.pull.z) * k;
    if (slingshotGroup) syncSlingshotVisuals(aim.pull);
    if (ssRing) updateTargetRing();
}

// Debug/test handle for headless verification (mirrors window.__ragdoll).
window.__aimDebug = {
    get aiming() { return aiming; },
    get pullRaw() { return [aim.pullRaw.x, aim.pullRaw.y, aim.pullRaw.z]; },
    get pull() { return [aim.pull.x, aim.pull.y, aim.pull.z]; },
    get lastPreviewPostMs() { return lastPreviewPostMs; },
    get plane() { return aim.plane ? { normal: [aim.plane.normal.x, aim.plane.normal.y, aim.plane.normal.z], point: [aim.plane.point.x, aim.plane.point.y, aim.plane.point.z] } : null; },
    get lastBailReason() { return aim.lastBailReason; },
    get ringVisible() { return ssRing ? ssRing.isVisible : false; },
    get ringPos() { return ssRing ? [ssRing.position.x, ssRing.position.y, ssRing.position.z] : null; },
};

// Slingshot pointer interaction — unified mouse/touch via pointer events.
// Gesture disambiguation: grabbing within the hit-sphere around the slingshot
// (or on its meshes/limbs) locks exclusively onto Slingshot Aiming — the
// camera is detached until release.  Any other canvas touch locks exclusively
// onto Camera Orbit / Pinch-Zoom.
function withinSlingshotHitSphere(clientX, clientY, rect) {
    const rest = restPointWorld();
    const projected = projectToScreen(rest);
    if (!projected) return false;
    const dx = clientX - rect.left - projected.x;
    const dy = clientY - rect.top - projected.y;
    return Math.hypot(dx, dy) <= HIT_SPHERE_RADIUS_PX;
}

function attachSlingshotInput() {
    // Window-capture phase: we never let the camera's own handler see a drag
    // that started on the ragdoll — that is what makes the slingshot feel
    // like one instrument rather than competing with the camera.
    window.addEventListener('pointerdown', (event) => {
        if (event.pointerType !== 'mouse') event.preventDefault();
        if (event.pointerType === 'mouse' && event.button !== 0) return;
        if (event.target !== canvas) return; // pills/drawers/sheet handle themselves
        const rect = canvas.getBoundingClientRect();
        const x = event.clientX - rect.left;
        const y = event.clientY - rect.top;
        if (x < 0 || y < 0 || x > rect.width || y > rect.height) return;
        // Tapping the canvas auto-collapses every open drawer / the sheet.
        collapseDrawers();
        let picked = null;
        try {
            picked = scene.pick(x, y, (m) => m instanceof BABYLON.Mesh && isSlingshotTarget(m.name));
        } catch (e) { picked = null; }
        const insideSphere = withinSlingshotHitSphere(event.clientX, event.clientY, rect);
        if (!(picked && picked.pickedMesh) && !insideSphere) return; // camera orbit proceeds
        event.stopPropagation();
        startAim(event);
    }, { capture: true, passive: false });

    window.addEventListener('pointermove', (event) => {
        if (!aiming) return;
        event.stopPropagation();
        updateAim(event);
    }, { capture: true, passive: true });

    window.addEventListener('pointerup', (event) => {
        if (!aiming) return;
        event.stopPropagation();
        endAim(false);
    }, { capture: true, passive: true });

    window.addEventListener('pointercancel', () => {
        if (!aiming) return;
        endAim(true);
    }, { capture: true, passive: true });
}

function pickMatchesSlingshot(name) {
    return name.startsWith('ss-prong') || name === 'ss-pouch' || name === 'ss-base';
}

// -----------------------------------------------------------------
// Server connection: EventSource primary, /ragdoll/state fallback
// -----------------------------------------------------------------
function sendSnapshot(state) {
    // Merge, don't replace: compact stream frames omit static metadata (arena,
    // preset, launcher, spawn_point, bonds, ...) after the first handshake —
    // keep the last known statics so the UI never sees a bare/partial frame.
    latestState = state
        ? Object.assign({}, latestState, state)
        : latestState;
    pushSnapshot(state);
    // Optimistic launch: as soon as the authoritative launch frame arrives
    // we hand the pose over to the server stream (drop local prediction).
    if (optimistic && latestState.launched) {
        optimistic = null;
    }
    network.bufferDelayMs = targetPlayoutDelayMs();
    prelaunch = !state.launched;
    paused = !!state.paused;
    simSpeed = state.speed || 1.0;
    simTime = state.sim_time || 0;

    if (state.settled && state.launched && !reportAutoPrimed) {
        reportAutoPrimed = true;
        // ~0.6s beat after settling before the statement slides in.
        if (sheetSettleTimer) { clearTimeout(sheetSettleTimer); }
        sheetSettleTimer = setTimeout(() => { setHospitalSheet(true); }, 600);
    } else if (!state.settled) {
        reportAutoPrimed = false;
        if (sheetSettleTimer) { clearTimeout(sheetSettleTimer); sheetSettleTimer = null; }
    }

    buildBodyDiagram(state.bones);
    updateInvoiceCard();
    updateReportSummary(state);
    updateReportDetail();
    updateTelemetry(state);
    buildTrajectoryLine(aiming ? (aim.trajectory && aim.trajectory.points ? aim.trajectory.points : (state.preview || [])) : null);
    syncSpeedButtons();
    if (state.world_id && state.world_id !== worldSelect.value && !loading.arena) worldSelect.value = state.world_id;
    syncHotReload(state);
    updateConnectionPill(true);
}

function updateConnectionPill(ok) {
    // Keep the pill tied to the latest snapshot; errors demote the pill.
    if (!ok) {
        statusPill.className = 'pill paused';
        statusPill.textContent = 'Offline';
    }
}

// Ping/jitter telemetry: measures the actual round trip to the authoritative
// server so the viewer can size the playout buffer and the signal dot.
let pingTimer = null;
let lastPingRttMs = null;
const PING_INTERVAL_MS = 1000;

function updateSignalDot() {
    if (!signalDot) return;
    const rtt = network.pingMs;
    const jitter = network.jitterMs || 0;
    let cls = 'unknown';
    if (rtt > 0) {
        if (rtt < 100 && jitter < 30) cls = 'green';
        else if (rtt < 200 && jitter < 60) cls = 'amber';
        else cls = 'red';
    }
    signalDot.className = `signal-dot ${cls}`;
    signalDot.title = rtt > 0 ? `Ping ${Math.round(rtt)} ms · Jitter ${Math.round(jitter)} ms` : 'Network';
    network.signal = cls;
}

async function pingOnce() {
    const t0 = performance.now();
    try {
        const resp = await fetch('/ragdoll/ping', { cache: 'no-store' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const body = await resp.json();
        if (typeof body.server_time !== 'number' || typeof body.sim_time !== 'number') throw new Error('bad ping payload');
        const rtt = performance.now() - t0;
        if (lastPingRttMs !== null && isFinite(lastPingRttMs)) {
            const delta = Math.abs(rtt - lastPingRttMs);
            network.jitterMs = network.jitterMs === 0 ? delta : network.jitterMs * 0.7 + delta * 0.3;
        }
        lastPingRttMs = rtt;
        network.pingMs = rtt;
        updateSignalDot();
    } catch (e) {
        if (signalDot) { signalDot.className = 'signal-dot unknown'; signalDot.title = 'Network'; }
        network.signal = 'unknown';
    } finally {
        pingTimer = setTimeout(pingOnce, PING_INTERVAL_MS);
    }
}

function startPingLoop() {
    if (pingTimer) return;
    pingOnce();
}

let sseRetryTimer = null;
function connectStream() {
    if (sseEventSource) { try { sseEventSource.close(); } catch (e) {} sseEventSource = null; }
    try {
        sseEventSource = new EventSource('/ragdoll/stream?hz=45');
    } catch (err) {
        console.warn('EventSource unavailable, falling back to polling');
        connectPolling();
        return;
    }
    sseEventSource.onopen = () => { sseConnected = true; };
    sseEventSource.onmessage = (event) => {
        sseConnected = true;
        try {
            const state = JSON.parse(event.data);
            sendSnapshot(state);
        } catch (err) { console.warn('bad SSE frame', err); }
    };
    sseEventSource.onerror = () => {
        sseConnected = false;
        updateConnectionPill(false);
        setTimeout(connectStream, STREAM_RETRY_MS);
    };
}

// ------- poll fallback -------------------------------------
let fetching = false;
async function fetchState() {
    if (fetching) return;
    fetching = true;
    try {
        const resp = await fetch('/ragdoll/state', { cache: 'no-store' });
        if (!resp.ok) throw new Error(`state HTTP ${resp.status}`);
        const state = await resp.json();
        sendSnapshot(state);
        updateConnectionPill(true);
    } catch (err) {
        updateConnectionPill(false);
        statusText.textContent = 'Connection error — retrying';
    } finally {
        fetching = false;
        setTimeout(fetchState, 150);
    }
}
function connectPolling() {
    if (!fetching && !sseConnected) {
        fetchState();
    }
}

// ------- hot-reload ----------------------------------------
let hotReloadInFlight = null;
function syncHotReload(state) {
    if (!state) return;
    if (state.world_id && state.world_id !== currentWorldId && !loading.arena && !hotReloadInFlight) {
        hotReloadInFlight = loadArena(state.world_id)
            .catch(e => showAssetError(`World '${state.world_id}' failed to load`, e))
            .finally(() => {
                hotReloadInFlight = null;
                // The first handshake frame can skip the character swap while the
                // arena is in flight; re-check now that nothing is in flight.
                syncHotReload(latestState);
            });
    }
    if (state.ragdoll_id && state.ragdoll_id !== currentRagdollId && !loading.ragdoll && !hotReloadInFlight) {
        hotReloadInFlight = loadRagdoll(state.ragdoll_id)
            .catch(e => showAssetError(`Character '${state.ragdoll_id}' failed to load`, e))
            .finally(() => {
                hotReloadInFlight = null;
                syncHotReload(latestState);
            });
    }
    if (state.ragdoll_id) refreshCharacterPills();
}

// -----------------------------------------------------------------
// Trajectory preview line
// -----------------------------------------------------------------
function buildTrajectoryLine(preview) {
    const signature = preview && preview.length ? `${preview.length}:${preview[0].x.toFixed(2)}:${preview[0].y.toFixed(2)}:${preview[preview.length - 1].x.toFixed(2)}:${preview[preview.length - 1].z.toFixed(2)}` : '';
    if (signature === previewSignature) return;
    previewSignature = signature;
    if (trajectoryLine) { try { trajectoryLine.dispose(); } catch (e) {} trajectoryLine = null; }
    if (!preview || preview.length < 2) return;
    const pts = preview.map(p => new BABYLON.Vector3(p.x, p.y, p.z));
    // Dashed tube-style ribbon: crisp ballistic arc with a visible head.
    const line = BABYLON.MeshBuilder.CreateDashedLines('trajectory', {
        points: pts,
        dashSize: 0.5,
        gapSize: 0.42,
        thickness: 6,
        color: new BABYLON.Color3(0.99, 0.83, 0.30),
        solidity: 0.9,
        glowTexture: '',
    }, scene);
    line.isPickable = false;
    // Uniform per-segment alpha so the dash ends don't fake a gradient.
    try {
        line.material = new BABYLON.StandardMaterial('trajectory-mat', scene);
        line.material.emissiveColor = new BABYLON.Color3(0.99, 0.83, 0.30);
        line.material.disableLighting = true;
        line.material.alphaMode = BABYLON.Engine.ALPHA_ADD;
    } catch (e) { /* leave default line material */ }
    trajectoryLine = line;
}

// -------------------------------------------------------------------------
// 3D floating $ labels + impacts + shockwave rings
// -------------------------------------------------------------------------
const activeLabels = [];
const seenImpactKeys = new Set();
let activeShockwaves = [];
let limbTrails = new Map();
const MAX_ACTIVE_LABELS = 12;

function humanizeStructure(s) {
    if (!s) return 'impact';
    const parts = String(s).toLowerCase().split('_').filter(Boolean);
    let side = '';
    if (parts.length && parts[parts.length - 1] === 'l') { side = 'L '; parts.pop(); }
    else if (parts.length && parts[parts.length - 1] === 'r') { side = 'R '; parts.pop(); }
    const t = parts.join(' ');
    return side ? side + t : t;
}

function spawnImpactLabels(state) {
    const events = state.impact_events || [];
    for (const ev of events) {
        const key = `${ev.t}|${ev.structure}|${ev.x}|${ev.y}|${ev.z}`;
        if (seenImpactKeys.has(key)) continue;
        seenImpactKeys.add(key);
        const usd = ev.usd_cost_delta || 0;
        if (!usd && !ev.structure) continue;
        const el = document.createElement('div');
        el.className = 'float-label';
        const chain = state.combo && state.combo.chain_hits ? state.combo.chain_hits : 0;
        const chainChip = chain >= 2
            ? `<div class="float-chip">×${Math.min(4, chain)} ${(ev.material || 'HIT').toUpperCase()} SMASH!</div>`
            : '';
        el.innerHTML = `<div class="float-title">+${fmtMoney(usd)}</div><div class="sub">${humanizeStructure(ev.structure)} · ${(ev.peak_g || 0).toFixed(1)} G</div>${chainChip}`;
        floatingLabels.appendChild(el);
        const label = { el, point: new BABYLON.Vector3(ev.x, ev.y + 0.45, ev.z), bornMs: performance.now() };
        activeLabels.push(label);
        setTimeout(() => {
            const i = activeLabels.indexOf(label);
            if (i >= 0) activeLabels.splice(i, 1);
            try { el.remove(); } catch (e) {}
        }, 2350);
        // Bound the active-label pool so a long run can't pile up DOM nodes.
        while (activeLabels.length > MAX_ACTIVE_LABELS) {
            const old = activeLabels.shift();
            try { old.el.remove(); } catch (e) {}
        }
        // Impact burst tuned to the material type (glass shards, wood splinters,
        // concrete dust, metal sparks, default warm impact).
        burstImpact([ev.x, ev.y, ev.z], 6 + (ev.shake || 0) * 22, ev.material || 'default');
        // Shockwave ring on high-G strikes / severe impacts.
        if ((ev.peak_g || 0) >= 12 || (ev.shake || 0) >= 0.5) {
            spawnShockwave([ev.x, ev.y, ev.z], ev.peak_g || 0);
        }
    }
}

function updateFloatingLabels() {
    const now = performance.now();
    for (const label of activeLabels) {
        const age = (now - label.bornMs) / 2350;
        const p = projectToScreen(label.point);
        if (!p || p.x < -40 || p.y < -60 || p.x > p.rect.width + 40 || p.y > p.rect.height + 40) {
            label.el.style.opacity = '0';
            continue;
        }
        const opacity = age < 0.12 ? age / 0.12 : (age > 0.78 ? Math.max(0, 1 - (age - 0.78) / 0.22) : 1);
        const rise = age * 30;
        const scale = age < 0.12 ? 0.7 + (age / 0.12) * 0.3 : 1;
        label.el.style.opacity = opacity.toFixed(3);
        label.el.style.transform = `translate(-50%,-100%) translate(${p.x.toFixed(1)}px, ${(p.y - rise).toFixed(1)}px) scale(${scale.toFixed(3)})`;
    }
}

let shockwaveMaterial = null;
function ensureShockwaveMaterial() {
    if (shockwaveMaterial) return shockwaveMaterial;
    try {
        shockwaveMaterial = new BABYLON.StandardMaterial('shockwave-mat', scene);
        shockwaveMaterial.emissiveColor = new BABYLON.Color3(1.0, 0.36, 0.22);
        shockwaveMaterial.disableLighting = true;
        shockwaveMaterial.alphaMode = BABYLON.Engine.ALPHA_ADD;
        shockwaveMaterial.backFaceCulling = false;
        shockwaveMaterial.wireframe = false;
    } catch (e) { shockwaveMaterial = null; }
    return shockwaveMaterial;
}

function spawnShockwave(position, peakG) {
    try {
        const mat = ensureShockwaveMaterial();
        if (!mat) return;
        const ring = BABYLON.MeshBuilder.CreateDisc('shockwave', { radius: 0.3, tessellation: 28 }, scene);
        ring.rotation.x = Math.PI / 2;
        ring.material = mat.clone('shockwave-clone');
        ring.material.alphaMode = BABYLON.Engine.ALPHA_ADD;
        ring.material.disableLighting = true;
        ring.isPickable = false;
        ring.position.set(position[0], position[1], position[2]);
        activeShockwaves.push({ mesh: ring, bornMs: performance.now(), peakG: peakG || 15 });
    } catch (e) { /* ring optional */ }
}

function updateShockwaves() {
    const now = performance.now();
    for (let i = activeShockwaves.length - 1; i >= 0; i--) {
        const sw = activeShockwaves[i];
        const t = (now - sw.bornMs) / 700;
        if (t >= 1) {
            try { sw.mesh.dispose(); } catch (e) {}
            activeShockwaves.splice(i, 1);
            continue;
        }
        const scale = 0.35 + t * 2.4;
        sw.mesh.scaling.set(scale, 1, scale);
        if (sw.mesh.material) sw.mesh.material.alpha = 0.9 * (1 - t);
    }
}

// -------------------------------------------------------------------------
// Material-tuned impact bursts (glass shards / wood splinters / dust / sparks)
// -------------------------------------------------------------------------
const IMPACT_PALETTES = {
    default:  { minSize: 0.05, maxSize: 0.26, maxLife: 0.62, c1: [1.0, 0.86, 0.50, 1.0], c2: [1.0, 0.48, 0.18, 0.85], dead: [1.0, 0.55, 0.12, 0.0], tex: 'ember' },
    glass:    { minSize: 0.03, maxSize: 0.12, maxLife: 0.50, c1: [0.96, 0.98, 1.0, 1.0], c2: [0.66, 0.87, 1.0, 0.90], dead: [0.50, 0.75, 1.00, 0.0], tex: 'shard' },
    wood:     { minSize: 0.07, maxSize: 0.20, maxLife: 0.80, c1: [0.62, 0.44, 0.24, 1.0], c2: [0.45, 0.30, 0.17, 0.85], dead: [0.30, 0.20, 0.12, 0.0], tex: 'dust' },
    concrete: { minSize: 0.10, maxSize: 0.34, maxLife: 1.05, c1: [0.74, 0.72, 0.66, 0.95], c2: [0.58, 0.55, 0.50, 0.75], dead: [0.45, 0.42, 0.38, 0.0], tex: 'dust' },
    metal:    { minSize: 0.03, maxSize: 0.14, maxLife: 0.45, c1: [1.0, 0.80, 0.40, 1.0], c2: [0.98, 0.55, 0.20, 0.90], dead: [0.85, 0.35, 0.10, 0.0], tex: 'spark' },
    bone:     { minSize: 0.04, maxSize: 0.18, maxLife: 0.50, c1: [0.96, 0.74, 0.66, 1.0], c2: [0.76, 0.41, 0.41, 0.90], dead: [0.55, 0.22, 0.20, 0.0], tex: 'ember' },
};

const impactSystems = new Map();

function impactTexture(kind) {
    const tex = new BABYLON.DynamicTexture('impact-tex-' + kind, { width: 64, height: 64 }, scene, true);
    tex.hasAlpha = true;
    const ctx = tex.getContext();
    const g = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
    if (kind === 'shard') {
        g.addColorStop(0, 'rgba(255,255,255,1)');
        g.addColorStop(0.35, 'rgba(190,225,255,0.85)');
        g.addColorStop(1, 'rgba(140,200,255,0)');
    } else if (kind === 'spark') {
        g.addColorStop(0, 'rgba(255,250,225,1)');
        g.addColorStop(0.30, 'rgba(255,180,80,0.9)');
        g.addColorStop(1, 'rgba(255,120,30,0)');
    } else if (kind === 'dust') {
        g.addColorStop(0, 'rgba(230,228,222,0.85)');
        g.addColorStop(0.55, 'rgba(185,180,168,0.45)');
        g.addColorStop(1, 'rgba(140,138,128,0)');
    } else {
        g.addColorStop(0, 'rgba(255,230,150,1)');
        g.addColorStop(0.45, 'rgba(255,150,60,0.55)');
        g.addColorStop(1, 'rgba(255,120,30,0)');
    }
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 64, 64);
    tex.update();
    return tex;
}

function ensureImpactSystem(kind) {
    const key = (IMPACT_PALETTES[kind] ? kind : 'default');
    if (impactSystems.has(key)) return impactSystems.get(key);
    try {
        const palette = IMPACT_PALETTES[key];
        const ps = new BABYLON.ParticleSystem('impact-' + key, 600, scene);
        ps.particleTexture = impactTexture(palette.tex);
        const phantom = new BABYLON.Mesh('impact-anchor-' + key, scene);
        phantom.isVisible = false;
        phantom.isPickable = false;
        ps.emitter = phantom;
        ps.minEmitBox = new BABYLON.Vector3(-0.10, -0.10, -0.10);
        ps.maxEmitBox = new BABYLON.Vector3(0.10, 0.10, 0.10);
        ps.minSize = palette.minSize;
        ps.maxSize = palette.maxSize;
        ps.minLifeTime = 0.22;
        ps.maxLifeTime = palette.maxLife;
        ps.emitRate = 0; // burst-only: no continuous idle glow
        ps.direction1 = new BABYLON.Vector3(-1, 0.35, -1).normalize();
        ps.direction2 = new BABYLON.Vector3(1, 1.25, 1).normalize();
        ps.minEmitPower = 2.4;
        ps.maxEmitPower = 7.0;
        ps.gravity = new BABYLON.Vector3(0, -5.5, 0);
        ps.minEmitRatio = 0.35;
        ps.maxEmitRatio = 1.0;
        ps.blendMode = BABYLON.ParticleSystem.BLENDMODE_ADD;
        ps.color1 = new BABYLON.Color4(palette.c1[0], palette.c1[1], palette.c1[2], palette.c1[3]);
        ps.color2 = new BABYLON.Color4(palette.c2[0], palette.c2[1], palette.c2[2], palette.c2[3]);
        ps.colorDead = new BABYLON.Color4(palette.dead[0], palette.dead[1], palette.dead[2], palette.dead[3]);
        ps.start();
        impactSystems.set(key, { ps, phantom });
    } catch (err) { console.warn('impact particle system unavailable', err); }
    return impactSystems.get(key) || null;
}

function burstImpact(position, strength, materialType) {
    const entry = ensureImpactSystem(materialType === 'glass' || materialType === 'wood' || materialType === 'concrete' || materialType === 'metal' || materialType === 'bone' ? materialType : 'default');
    if (!entry) return;
    try {
        entry.phantom.position.set(position[0], position[1], position[2]);
        entry.ps.manualEmitCount = Math.min(80, Math.floor(20 + strength * 1.8));
    } catch (err) { console.warn('impact burst failed', err); }
}



function teardownSpeedTrail() {
    for (const [, trail] of limbTrails) {
        try { trail.dispose(); } catch (e) {}
    }
    limbTrails.clear();
}

function ensureSpeedTrailFor(mesh, name) {
    if (limbTrails.has(name)) return;
    try {
        const trail = new BABYLON.TrailMesh('speed-trail-' + name, mesh, scene, {
            diameter: 0.12,
            length: 0.30,
            segments: 42,
            sections: 5,
            autoStart: true,
        });
        trail.isPickable = false;
        trail.isVisible = true;
        const mat = new BABYLON.StandardMaterial('speed-trail-mat-' + name, scene);
        mat.emissiveColor = new BABYLON.Color3(0.35, 0.75, 1.0);
        mat.disableLighting = true;
        mat.alphaMode = BABYLON.Engine.ALPHA_ADD;
        mat.alpha = 0.55;
        trail.material = mat;
        limbTrails.set(name, trail);
    } catch (err) { console.warn('speed trail unavailable', err); }
}

// Aerodynamic wind ribbons: light TrailMeshes off the arms + pelvis during
// high-speed flight. Cheap (few dozen quads) and additive-blended.
function syncSpeedTrails(speed) {
    const meshNames = ['pelvis', 'upper_arm_l', 'upper_arm_r', 'forearm_l', 'forearm_r'];
    if (speed < 4.5) { teardownSpeedTrail(); return; }
    for (const name of meshNames) {
        const mesh = limbMeshes.get(name);
        if (!mesh) continue;
        ensureSpeedTrailFor(mesh, name);
    }
}

// ---------------------------------------------------------------------------
// Bone skeleton overlay (X-Ray mode) — archetypal meshes by bone kind
// ---------------------------------------------------------------------------
function disposeBoneVisuals() {
    for (const [name, vis] of boneVisuals) {
        try { vis.mesh.dispose(); vis.mesh.material && vis.mesh.material.dispose(); } catch (e) {}
    }
    boneVisuals.clear();
}

function ensureBoneVisual(name, bone) {
    let vis = boneVisuals.get(name);
    if (vis) return vis;
    const kind = bone.kind || 'capsule';
    const emissive = '#9BE2FF';
    const mat = skeletonMaterial(name + '-mat', emissive);
    let mesh;
    if (kind === 'sphere') {
        mesh = BABYLON.MeshBuilder.CreateSphere(name, { diameter: 0.13, segments: 10 }, scene);
    } else if (kind === 'arc') {
        // Ribcage / scapula arches: a wide flat disc laid horizontally reads
        // as a rib seen from above (and avoids torus axis traps).
        const isRib = name.indexOf('ribcage') >= 0;
        mesh = BABYLON.MeshBuilder.CreateSphere(name, { diameter: isRib ? 0.30 : 0.20, segments: 12 }, scene);
        mesh.scaling.set(1.0, 0.24, 1.0);
    } else {
        mesh = BABYLON.MeshBuilder.CreateCapsule(name, { radius: 0.045, height: 0.22, tessellation: 8 }, scene);
    }
    mesh.material = mat;
    mesh.isPickable = false;
    mesh.isVisible = xrayMode;
    vis = { mesh, group: null, kind };
    boneVisuals.set(name, vis);
    return vis;
}

function updateBones(state, time) {
    const seen = new Set();
    const pelvisNode = (state.nodes || []).find(n => n.name === 'pelvis');
    for (const bone of (state.bones || [])) {
        seen.add(bone.name);
        const vis = ensureBoneVisual(bone.name, bone);
        const col = GRADE_COLORS[bone.grade] || GRADE_COLORS.intact;
        const mat = vis.mesh.material;
        if (mat) {
            try {
                mat.emissiveColor = new BABYLON.Color3(
                    ((col >> 16) & 255) / 255 * 0.85,
                    ((col >> 8) & 255) / 255 * 0.85,
                    (col & 255) / 255 * 0.85);
            } catch (e) {}
        }
        const severe = SEVERE_GRADES.has(bone.grade);
        const selected = bone.name === selectedBoneName || bone.name === hoveredBoneName;
        const pulse = severe ? 1 + 0.36 * Math.sin(time * 6.0) : 1;
        const baseScale = (selected ? 1.9 : 1.0) * pulse;
        const dir = BABYLON.Vector3.FromArray([bone.dx || 0, bone.dy || 1, bone.dz || 0]).normalize();
        // Each primitive's symmetry axis differs: torus arcs are +Z, capsules
        // are +Y, spheres are isotropic.
        let q;
        if (vis.kind === 'sphere' || vis.kind === 'arc') {
            q = new BABYLON.Quaternion();
        } else {
            q = BABYLON.Quaternion.FromUnitVectorsToRef(new BABYLON.Vector3(0, 1, 0), dir, new BABYLON.Quaternion());
        }
        vis.mesh.rotationQuaternion = q;
        vis.mesh.position.set(bone.x, bone.y, bone.z);
        const r = Math.max(0.02, bone.r || 0.06);
        const scale = baseScale * Math.max(0.8, r * 2.6);
        if (vis.kind === 'arc') {
            vis.mesh.scaling.set(scale, scale * 0.24, scale);
        } else {
            vis.mesh.scaling.setAll(scale);
        }
        vis.mesh.isVisible = xrayMode;
    }
    for (const [name, vis] of boneVisuals) {
        if (!seen.has(name)) { try { vis.mesh.dispose(); } catch (e) {} boneVisuals.delete(name); }
    }
}

// ---------------------------------------------------------------------------
// Dynamic overlays: props, debris, spinners, sweepers
// ---------------------------------------------------------------------------
// Dynamic overlays are drawn through hardware-instanced meshes: one hidden
// source mesh per (kind, color) bucket, with one InstancedMesh per entity.
// This keeps debris/props on a single instanced draw call per bucket while
// preserving per-color materials and per-entity transforms.
const instanceSources = new Map();

function overlaySourceKey(kind, color) {
    return kind + '|' + color.map((c) => c.toFixed(3)).join(',');
}

function getOverlaySource(kind, color) {
    const key = overlaySourceKey(kind, color);
    let src = instanceSources.get(key);
    if (src) return src;
    const isBarrel = kind === 'barrel';
    const mat = new BABYLON.PBRMaterial('overlay-mat-' + key, scene);
    mat.albedoColor = new BABYLON.Color3(color[0], color[1], color[2]);
    mat.useAlphaFromAlbedoTexture = false;
    if (kind === 'barrel') { mat.metallic = 0.3; mat.roughness = 0.55; }
    else if (kind === 'debris') { mat.metallic = 0.15; mat.roughness = 0.9; }
    else if (kind === 'spinner') {
        mat.metallic = 0.4; mat.roughness = 0.5;
        mat.emissiveColor = new BABYLON.Color3(1.0, 0.45, 0.12);
        mat.emissiveIntensity = 0.55;
    }
    else if (kind === 'sweeper') {
        mat.metallic = 0.2; mat.roughness = 0.55;
        mat.emissiveColor = new BABYLON.Color3(1.0, 0.62, 0.18);
        mat.emissiveIntensity = 0.45;
    }
    else if (kind === 'wall') {
        mat.metallic = 0.05; mat.roughness = 0.82;
        mat.alpha = 0.6;
        mat.transparencyMode = BABYLON.Material.MATERIAL_ALPHABLEND;
        mat.backFaceCulling = false;
    } else { mat.metallic = 0.05; mat.roughness = 0.82; }
    let mesh;
    if (isBarrel) {
        mesh = BABYLON.MeshBuilder.CreateCylinder('overlay-barrel', { diameterTop: 0.9, diameterBottom: 0.9, height: 1.1, tessellation: 14 }, scene);
    } else {
        mesh = BABYLON.MeshBuilder.CreateBox('overlay-' + kind, { width: 1, height: 1, depth: 1 }, scene);
    }
    mesh.material = mat;
    mesh.castShadows = true;
    mesh.receiveShadows = true;
    mesh.isVisible = false; // instances render; never the hidden source
    instanceSources.set(key, mesh);
    return mesh;
}

function makeOverlayInstance(name, kind, color) {
    const source = getOverlaySource(kind, color);
    const inst = new BABYLON.InstancedMesh(name, source);
    inst.castShadows = true;
    return { instance: inst, sourceKey: overlaySourceKey(kind, color) };
}

function ensureOverlayVisual(visualsMap, name, kind, color) {
    const sourceKey = overlaySourceKey(kind, color);
    let vis = visualsMap.get(name);
    if (vis && vis.sourceKey === sourceKey) return vis;
    if (vis) { try { vis.instance.dispose(); } catch (e) {} visualsMap.delete(name); }
    vis = makeOverlayInstance(name, kind, color);
    visualsMap.set(name, vis);
    return vis;
}

function disposeOverlayEntry(visualsMap, name, vis) {
    try { vis.instance.dispose(); } catch (e) {}
    visualsMap.delete(name);
}

// ---- TRELLIS instanced prop meshes -----------------------------------------
// Props with a `glb` path render as the actual high-detail TRELLIS mesh
// (embedded PBR textures) instead of the instanced overlay box. The physics
// box (center/size/rotation) is untouched; the mesh is wrapped in a parent
// TransformNode at the box center, with the mesh offset so its base sits on
// the box bottom — matching the V4 3D Asset Contract (zero floating/sunken).
const propMeshCache = new Map();   // glbPath -> { promise, meshes, failed }
const trellisPropVisuals = new Map(); // propName -> { parent, instance }

function loadPropMeshSource(glbPath) {
    let entry = propMeshCache.get(glbPath);
    if (entry && entry.meshes) return entry.meshes;
    if (entry && entry.promise) return null; // still loading
    entry = { promise: null, meshes: null, failed: false };
    propMeshCache.set(glbPath, entry);
    const slash = glbPath.lastIndexOf('/');
    const dir = glbPath.slice(0, slash);
    const file = glbPath.slice(slash + 1);
    entry.promise = BABYLON.SceneLoader.ImportMeshAsync('', `${ASSETS_BASE}/${dir}/`, file, scene)
        .then(result => {
            const meshes = (result.meshes || []).filter(m => m.name !== '__root__');
            for (const m of meshes) {
                // Do NOT hide the source — an unpickable, invisible but still
                // "loaded" mesh would be reused via createInstance; keep the
                // source in the scene graph so the instanced clones stay valid.
                m.isVisible = false;
                m.isPickable = false;
            }
            entry.meshes = meshes;
            return meshes;
        })
        .catch(e => {
            entry.failed = true;
            console.warn('TRELLIS prop failed to load', file, e);
            return [];
        });
    return null;
}

function ensureTrellisPropMesh(prop) {
    const meshes = loadPropMeshSource(prop.glb);
    if (!meshes || !meshes.length) return null;

    let vis = trellisPropVisuals.get(prop.name);
    if (vis && vis.signature !== prop.glb) {
        try { vis.instance.dispose(); } catch (e) {}
        try { vis.parent.dispose(); } catch (e) {}
        trellisPropVisuals.delete(prop.name);
        vis = null;
    }
    if (!vis) {
        const size = prop.size || [1, 1, 1];
        const parent = new BABYLON.TransformNode('trellis-prop-' + prop.name, scene);
        const instance = meshes[0].createInstance('trellis-prop-' + prop.name + '-instance');
        instance.parent = parent;
        instance.isVisible = true;
        instance.castShadows = true;
        instance.receiveShadows = true;
        instance.isPickable = false;
        // Offset the base so it sits on the box bottom (zero floating).
        instance.position.set(0, -size[1] * 0.5, 0);
        vis = { parent, instance, signature: prop.glb };
        trellisPropVisuals.set(prop.name, vis);
    }
    const size = prop.size || [1, 1, 1];
    vis.parent.position.set(prop.center[0], prop.center[1], prop.center[2]);
    vis.parent.rotation = new BABYLON.Vector3(prop.angle_x || 0, 0, prop.angle_z || 0);
    vis.instance.position.set(0, -size[1] * 0.5, 0);
    return vis;
}

function updateTrellisPropMeshes(props) {
    const seen = new Set();
    for (const prop of (props || [])) {
        seen.add(prop.name);
        if (!prop.glb) continue;
        const vis = ensureTrellisPropMesh(prop);
        if (!vis) continue;
        // Mark a resolved TRELLIS visual; updateProps skips the fallback box.
        prop._trellisReady = true;
    }
    for (const [name, vis] of trellisPropVisuals) {
        if (!seen.has(name)) {
            try { vis.instance.dispose(); } catch (e) {}
            try { vis.parent.dispose(); } catch (e) {}
            trellisPropVisuals.delete(name);
        }
    }
}

function disposeTrellisPropMeshes() {
    for (const [name, vis] of trellisPropVisuals) {
        try { vis.instance.dispose(); } catch (e) {}
        try { vis.parent.dispose(); } catch (e) {}
    }
    trellisPropVisuals.clear();
    for (const [path, entry] of propMeshCache) {
        for (const m of (entry.meshes || [])) { try { m.dispose(); } catch (e) {} }
    }
    propMeshCache.clear();
}

function ensurePropVisual(name, prop) {
    const color = prop.color || [0.78, 0.64, 0.36];
    const kind = prop.kind === 'barrel' ? 'barrel' : prop.kind === 'wall' ? 'wall' : 'prop';
    return ensureOverlayVisual(propVisuals, name, kind, color);
}

function updateProps(state) {
    const seen = new Set();
    updateTrellisPropMeshes(state.props);
    for (const prop of (state.props || [])) {
        seen.add(prop.name);
        if (prop.glb && prop._trellisReady) {
            // Swap the (one-frame) fallback instanced box for the TRELLIS mesh.
            const stale = propVisuals.get(prop.name);
            if (stale) { try { stale.instance.dispose(); } catch (e) {} propVisuals.delete(prop.name); }
            continue;
        }
        const vis = ensurePropVisual(prop.name, prop);
        const inst = vis.instance;
        inst.scaling.set(prop.size[0], prop.size[1], prop.size[2]);
        inst.rotation = prop.angle_x !== undefined
            ? new BABYLON.Vector3(prop.angle_x || 0, 0, prop.angle_z || 0)
            : new BABYLON.Vector3(0, 0, 0);
        inst.position.set(prop.center[0], prop.center[1], prop.center[2]);
    }
    for (const [name, vis] of propVisuals) {
        if (!seen.has(name)) disposeOverlayEntry(propVisuals, name, vis);
    }
}

function ensureDebrisVisual(name, shard) {
    const color = shard.color || [0.54, 0.58, 0.65];
    return ensureOverlayVisual(debrisVisuals, name, 'debris', color);
}

function updateDebris(state) {
    const seen = new Set();
    for (const shard of (state.debris || [])) {
        seen.add(shard.name);
        const vis = ensureDebrisVisual(shard.name, shard);
        const inst = vis.instance;
        inst.scaling.set(shard.size[0], shard.size[1], shard.size[2]);
        inst.rotation.set(shard.angle_x || 0, 0, shard.angle_z || 0);
        inst.position.set(shard.x, shard.y, shard.z);
    }
    for (const [name, vis] of debrisVisuals) {
        if (!seen.has(name)) disposeOverlayEntry(debrisVisuals, name, vis);
    }
}

function ensureSpinnerVisual(name, spinner) {
    const color = spinner.color || [0.70, 0.41, 0.18];
    return ensureOverlayVisual(spinnerVisuals, name, 'spinner', color);
}

function pulseHazardSource(kind, color, base, amp) {
    try {
        const src = getOverlaySource(kind, color);
        if (!src || !src.material) return;
        const t = performance.now() / 1000;
        src.material.emissiveIntensity = base * (0.62 + 0.38 * Math.sin(t * 5.2));
    } catch (e) {}
}

function updateSpinners(state) {
    const seen = new Set();
    for (const spinner of (state.spinners || [])) {
        seen.add(spinner.name);
        const vis = ensureSpinnerVisual(spinner.name, spinner);
        const inst = vis.instance;
        inst.scaling.set(spinner.size[0], spinner.size[1], spinner.size[2]);
        inst.rotation.set(0, 0, Math.PI + (spinner.rotation_x || 0));
        inst.position.set(spinner.center[0], spinner.center[1], spinner.center[2]);
        const color = spinner.color || [0.70, 0.41, 0.18];
        pulseHazardSource('spinner', color, 0.55, 1);
    }
    for (const [name, vis] of spinnerVisuals) {
        if (!seen.has(name)) disposeOverlayEntry(spinnerVisuals, name, vis);
    }
}

function ensureSweeperVisual(name, sweeper) {
    const color = sweeper.color || [0.55, 0.44, 0.28];
    return ensureOverlayVisual(sweeperVisuals, name, 'sweeper', color);
}

function updateSweepers(state) {
    const seen = new Set();
    for (const sweeper of (state.sweepers || [])) {
        seen.add(sweeper.name);
        const vis = ensureSweeperVisual(sweeper.name, sweeper);
        const inst = vis.instance;
        inst.scaling.set(sweeper.size[0], sweeper.size[1], sweeper.size[2]);
        inst.position.set(sweeper.center[0], sweeper.center[1], sweeper.center[2]);
        inst.rotation.set(sweeper.rotation_x || 0, 0, 0);
        const color = sweeper.color || [0.55, 0.44, 0.28];
        pulseHazardSource('sweeper', color, 0.45, 1);
    }
    for (const [name, vis] of sweeperVisuals) {
        if (!seen.has(name)) disposeOverlayEntry(sweeperVisuals, name, vis);
    }
}

function disposeDynamicOverlays() {
    for (const [name, vis] of boneVisuals) { try { vis.mesh && vis.mesh.dispose(); } catch (e) {} }
    for (const [name, vis] of propVisuals) { try { vis.instance.dispose(); } catch (e) {} }
    for (const [name, vis] of debrisVisuals) { try { vis.instance.dispose(); } catch (e) {} }
    for (const [name, vis] of spinnerVisuals) { try { vis.instance.dispose(); } catch (e) {} }
    for (const [name, vis] of sweeperVisuals) { try { vis.instance.dispose(); } catch (e) {} }
    boneVisuals.clear(); propVisuals.clear(); debrisVisuals.clear(); spinnerVisuals.clear(); sweeperVisuals.clear();
    // Keep the shared source meshes alive (they are lightweight and cached for reuse).
    disposeTrellisPropMeshes();
}
// ---------------------------------------------------------------------------
// Camera controller — velocity-lead chase + SmoothDamp + LOS solver + fades
// ---------------------------------------------------------------------------
let userZoomHoldMs = 0;

const cameraState = {
    targetPos: new BABYLON.Vector3(0, 1.6, 0),
    targetVel: new BABYLON.Vector3(0, 0, 0),
    radius: 22,
    betaVelocity: 0,
    radiusVelocity: 0,
    alphaVelocity: 0,
    userHoldUntilMs: 0,
    landedAtMs: -1,
    wasLanded: false,
    vantage: null,
    lastScanMs: 0,
};

function pelvisNode(state) {
    const nodes = state.nodes || [];
    for (const n of nodes) if (n.name === 'pelvis') return n;
    for (const n of nodes) if (n.name === 'upper_torso' || n.name === 'mid_torso') return n;
    return nodes[0] || null;
}

function midTorsoPoint(state) {
    const nodes = state.nodes || [];
    const pelvis = nodes.find(n => n.name === 'pelvis');
    if (!pelvis) return null;
    const neck = nodes.find(n => n.name === 'neck') || nodes.find(n => n.name === 'upper_chest');
    if (!neck) return [pelvis.x, pelvis.y, pelvis.z];
    return [
        (pelvis.x + neck.x) / 2,
        (pelvis.y + neck.y) / 2,
        (pelvis.z + neck.z) / 2,
    ];
}

function pelvisVelocity(state) {
    const p = (state.nodes || []).find(n => n.name === 'pelvis');
    if (!p) return new BABYLON.Vector3(0, 0, 0);
    return new BABYLON.Vector3(p.vx || 0, p.vy || 0, p.vz || 0);
}

let lastGaugedSpeed = 0;

// ---- obstacle fade state ----
const fadedObstacles = new Map(); // mesh -> { alpha, target }

function setObstacleAlpha(mesh, alpha) {
    if (!mesh || !mesh.material) return;
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const m of mats) {
        if (!m) continue;
        m.alpha = alpha;
        m.needAlphaBlending = alpha < 0.999;
        // .glb-loaded PBR materials ship with transparencyMode=OPAQUE, which
        // suppresses alpha blending in the renderer regardless of mat.alpha —
        // flip the mode or the fade is invisible.
        m.transparencyMode = alpha < 0.999 ? BABYLON.Material.MATERIAL_ALPHABLEND : BABYLON.Material.MATERIAL_OPAQUE;
        m.backFaceCulling = alpha > 0.4;
    }
}

function fadeObstacle(mesh, targetAlpha, dt) {
    let rec = fadedObstacles.get(mesh);
    if (!rec) { rec = { alpha: 1.0, target: 1.0 }; fadedObstacles.set(mesh, rec); }
    rec.target = targetAlpha;
    const next = rec.alpha + (rec.target - rec.alpha) * Math.min(1, dt * 9);
    if (Math.abs(next - rec.alpha) > 0.002) {
        rec.alpha = next;
        setObstacleAlpha(mesh, next);
    }
}

function fadeVisibleObstacles(state, camPos, dt) {
    const mid = midTorsoPoint(state);
    if (!mid) return;
    const obs = getObstacleList();
    // Sample a few anchor points across the ragdoll silhouette so a bounce pad or
    // wall that hides the feet/head still triggers the fade.
    const nodes = state.nodes || [];
    const pelvis = pelvisNode(state);
    const neck = nodes.find(n => n.name === 'neck') || nodes.find(n => n.name === 'upper_chest');
    const head = nodes.find(n => n.name === 'head');
    const anchors = [];
    if (pelvis) anchors.push([pelvis.x, pelvis.y, pelvis.z]);
    if (neck) anchors.push([neck.x, neck.y, neck.z]);
    if (head) anchors.push([head.x, head.y, head.z]);
    if (!anchors.length) anchors.push(mid);
    const seenFaded = new Set();
    for (const [ax, ay, az] of anchors) {
        const dist = Math.hypot(camPos[0] - ax, camPos[1] - ay, camPos[2] - az);
        if (dist < 0.4) continue;
        const dir = [(camPos[0] - ax) / dist, (camPos[1] - ay) / dist, (camPos[2] - az) / dist];
        for (const entry of obs) {
            const t = C.rayIntersectAABB([ax, ay, az], dir, { min: entry.min, max: entry.max });
            if (t !== null && t < dist - 0.35) {
                fadeObstacle(entry.mesh, 0.15, dt);
                seenFaded.add(entry.mesh);
            }
        }
    }
    // Also fade anything along the camera→ragdoll sightline segment. Rays from
    // the anchors can miss a blocker that sits in front of the ragdoll body
    // but doesn't cross a sample line.
    const viewDist = Math.hypot(camPos[0] - mid[0], camPos[1] - mid[1], camPos[2] - mid[2]);
    if (viewDist > 0.4) {
        const vDir = [(camPos[0] - mid[0]) / viewDist, (camPos[1] - mid[1]) / viewDist, (camPos[2] - mid[2]) / viewDist];
        for (const entry of obs) {
            const t = C.rayIntersectAABB([mid[0], mid[1], mid[2]], vDir, { min: entry.min, max: entry.max });
            if (t !== null && t < viewDist - 0.35) {
                fadeObstacle(entry.mesh, 0.15, dt);
                seenFaded.add(entry.mesh);
            }
        }
    }
    for (const [mesh] of fadedObstacles) {
        if (!seenFaded.has(mesh)) fadeObstacle(mesh, 1.0, dt);
    }
}

// ---- user interaction tracking ----
let lastUserRotateMs = 0;
canvas.addEventListener('pointerdown', () => { lastUserRotateMs = performance.now(); }, { capture: true });
canvas.addEventListener('wheel', () => { lastUserRotateMs = performance.now(); userZoomHoldMs = performance.now(); }, { capture: true, passive: true });
canvas.addEventListener('pointermove', () => { if (lastUserRotateMs) lastUserRotateMs = performance.now(); }, { capture: true, passive: true });

function cameraRig(state, dt) {
    const pelvis = pelvisNode(state);
    if (!pelvis) return;
    const mid = midTorsoPoint(state) || [pelvis.x, pelvis.y, pelvis.z];
    const vel = pelvisVelocity(state);
    const speed = vel.length();
    lastGaugedSpeed = speed;

    const landed = !!state.settled || (!!state.launched && speed < C.LANDING_SPEED_THRESHOLD);
    const ready = !state.launched;                 // slingshot loaded, awaiting flight
    const now = performance.now();

    const bulletTimeActive = !!state.bullet_time_active;
    const bulletTimeFinal = bulletTimeActive && state.bullet_time_phase === 'final_impact';
    const bulletTimeObstacle = bulletTimeActive && state.bullet_time_phase === 'obstacle_hit';

    // -- dynamic speed-based FOV (55° -> 70°); tightened during bullet-time finale
    const speedFovDeg = 55 + 15 * Math.min(1, Math.max(0, speed - 4) / 16);
    const fovTargetDeg = bulletTimeFinal
        ? 44
        : (aiming || ready) ? 52 : speedFovDeg;
    const fovTarget = fovTargetDeg * Math.PI / 180 * 0.85;
    camera.fov += (fovTarget - camera.fov) * Math.min(1, dt * 4.5);

    if (landed && !cameraState.wasLanded) {
        cameraState.landedAtMs = now;
        cameraState.vantage = null;
        cameraState.lastScanMs = 0; // force an immediate rescan
    }
    cameraState.wasLanded = landed;

    // -- aiming: freeze the camera entirely (the user is pulling the slingshot)
    if (aiming) {
        return cameraState.radius;
    }

    // -- Bullet-time slow-orbit: pull in close and sweep ~25 deg/sec around the
    // ragdoll while the crash unfolds in ultra-slow motion. The fade channel
    // guarantees no wall or crate occludes the close-up.
    if (bulletTimeFinal) {
        const r = C.smoothDamp1(cameraState.radius, 3.4, cameraState.radiusVelocity, 0.28, dt);
        cameraState.radius = r[0]; cameraState.radiusVelocity = r[1];
        camera.radius = cameraState.radius;
        // Restart the sweep from the current alpha so there is no snap.
        camera.alpha = (cameraState.orbitAlpha == null) ? camera.alpha : cameraState.orbitAlpha + dt * 0.4363; // ~25 deg/sec
        cameraState.orbitAlpha = camera.alpha;
        const b = C.smoothDamp1(camera.beta, 1.22, cameraState.betaVelocity, 0.45, dt);
        cameraState.betaVelocity = b[1];
        camera.beta = b[0];
        cameraState.targetPos.set(mid[0], mid[1], mid[2]);
        camera.target.set(mid[0], mid[1], mid[2]);
        // Always fade sightline blockers to ~0.15 alpha.
        fadeVisibleObstacles(state, [camera.position.x, camera.position.y, camera.position.z], dt);
        return cameraState.radius;
    }
    cameraState.orbitAlpha = null;

    if (ready) {
        // Pre-launch framing: slightly offset rear three-quarter view.
        const desiredRadius = C.PRE_LAUNCH_RADIUS;
        const desiredAlpha = (C.PRE_LAUNCH_ALPHA_DEG * Math.PI / 180);
        const desiredBeta = (90 - C.PRE_LAUNCH_ELEVATION_DEG) * Math.PI / 180;
        const userHoldMs = now - lastUserRotateMs;
        const targetDesired = [mid[0], mid[1], mid[2]];
        const smoothed = C.smoothDamp3(
            [cameraState.targetPos.x, cameraState.targetPos.y, cameraState.targetPos.z],
            targetDesired,
            [cameraState.targetVel.x, cameraState.targetVel.y, cameraState.targetVel.z],
            0.085, dt);
        cameraState.targetPos.set(smoothed.position[0], smoothed.position[1], smoothed.position[2]);
        cameraState.targetVel.set(smoothed.velocity[0], smoothed.velocity[1], smoothed.velocity[2]);
        camera.target.set(cameraState.targetPos.x, cameraState.targetPos.y, cameraState.targetPos.z);
        // Radius grace: user pinching/orbiting keeps their view.
        if (userHoldMs > 450) {
            const r = C.smoothDamp1(cameraState.radius, desiredRadius, cameraState.radiusVelocity, 0.18, dt);
            cameraState.radius = r[0];
            cameraState.radiusVelocity = r[1];
            camera.radius = cameraState.radius;
            const b = C.smoothDamp1(camera.beta, desiredBeta, cameraState.betaVelocity, 0.40, dt);
            cameraState.betaVelocity = b[1];
            camera.beta = b[0];
            let delta = desiredAlpha - camera.alpha;
            delta = Math.atan2(Math.sin(delta), Math.cos(delta));
            const a = C.smoothDamp1(camera.alpha, camera.alpha + delta, cameraState.alphaVelocity, 0.40, dt);
            cameraState.alphaVelocity = a[1];
            camera.alpha = a[0];
        } else {
            cameraState.radius = camera.radius;
            cameraState.radiusVelocity = 0;
        }
        return cameraState.radius;
    }

    const maxHeight = (state.telemetry && state.telemetry.max_height) || pelvis.y;
    const desiredRadius = landed
        ? Math.min(C.followDistance(speed, maxHeight), C.LANDING_MAX_RADIUS)
        : C.followDistance(speed, maxHeight);

    // -- smoothed look-ahead target
    const ahead = state.settled ? null
        : C.lookAheadTarget([pelvis.x, pelvis.y, pelvis.z], [vel.x, vel.y, vel.z], 0.28);
    const targetDesired = ahead || [mid[0], mid[1], mid[2]];

    const smoothed = C.smoothDamp3(
        [cameraState.targetPos.x, cameraState.targetPos.y, cameraState.targetPos.z],
        targetDesired,
        [cameraState.targetVel.x, cameraState.targetVel.y, cameraState.targetVel.z],
        0.085, dt);
    cameraState.targetPos.set(smoothed.position[0], smoothed.position[1], smoothed.position[2]);
    cameraState.targetVel.set(smoothed.velocity[0], smoothed.velocity[1], smoothed.velocity[2]);

    // -- radius: SmoothDamp toward desired unless user is zooming/orbiting
    const userHoldMs = now - lastUserRotateMs;
    if (userHoldMs > 450) {
        const r = C.smoothDamp1(cameraState.radius, desiredRadius, cameraState.radiusVelocity, 0.18, dt);
        cameraState.radius = r[0];
        cameraState.radiusVelocity = r[1];
        camera.radius = cameraState.radius;
    } else {
        cameraState.radius = camera.radius;
        cameraState.radiusVelocity = 0;
    }

    // -- LOS rescan (throttled) — orbit around the ragdoll when sightline blocked
    const rescanDue = now - cameraState.lastScanMs > 120;
    if (rescanDue && userHoldMs > 400) {
        cameraState.lastScanMs = now;
        const obstacles = getObstacleList();
        const currentPos = camera.position.clone();
        const vantage = C.findClearVantage(mid, [currentPos.x, currentPos.y, currentPos.z], obstacles, { radius: cameraState.radius });
        cameraState.vantage = vantage; // {position, azimuth, elevation, clear}
    }

    // -- decide desired azimuth/beta overrides
    let desiredAlpha = null;
    let desiredBeta = null;

    if (landed && userHoldMs > 400) {
        // Persistent landing inspection angle (~42° elevation) while the
        // ragdoll is settled; user input wins for a short grace window.
        desiredBeta = (90 - C.LANDING_ELEVATION_DEG) * Math.PI / 180;
        // Stable diagonal front vantage so the camera sits in launcher air
        // looking down the trench — clear of the pad stack behind the body.
        desiredAlpha = -Math.PI / 4;
    }

    // Sightline solver → orbit to a clear vantage only when the solver finds
    // one. When no candidate is fully clear, the fade channel covers the
    // remaining blockers and the stable landing vantage holds. During flight
    // the same clear-orbit applies, but the chase line stays untouched when
    // nothing is blocked.
    if (cameraState.vantage && userHoldMs > 400 && cameraState.vantage.clear) {
        const vantage = cameraState.vantage;
        const currentBlocked = C.blockingObstacle(mid, [camera.position.x, camera.position.y, camera.position.z], getObstacleList()) !== null;
        if (currentBlocked) {
            desiredAlpha = vantage.azimuth;
            desiredBeta = (90 - (vantage.elevation * 180 / Math.PI)) * Math.PI / 180;
        }
    }

    // -- apply SmoothDamp easing for alpha/beta (only when they changed)
    if (desiredBeta !== null) {
        const b = C.smoothDamp1(camera.beta, desiredBeta, cameraState.betaVelocity, 0.40, dt);
        cameraState.betaVelocity = b[1];
        camera.beta = b[0];
    }
    if (desiredAlpha !== null) {
        // wrap the angular delta short-way so the camera doesn't swing 300 deg around
        let delta = desiredAlpha - camera.alpha;
        delta = Math.atan2(Math.sin(delta), Math.cos(delta));
        const a = C.smoothDamp1(camera.alpha, camera.alpha + delta, cameraState.alphaVelocity, 0.40, dt);
        cameraState.alphaVelocity = a[1];
        camera.alpha = a[0];
    }

    // -- target tracks (SmoothDamped) so camera chases the ragdoll
    camera.target.set(cameraState.targetPos.x, cameraState.targetPos.y, cameraState.targetPos.z);

    // -- fade occluders that sit in the sightline (always-on visibility guarantee)
    fadeVisibleObstacles(state, [camera.position.x, camera.position.y, camera.position.z], dt);

    // ... camera.position derives from target/radius/alpha/beta automatically.
    return cameraState.radius;
}

// ------------------------- debug handle for headless verification -------------------
window.__camera = {
    get position() { return camera.position.clone(); },
    get radius() { return camera.radius; },
    get betaDeg() { return clampBeta(camera.beta) * 180 / Math.PI; },
    get target() { return camera.target ? [camera.target.x, camera.target.y, camera.target.z] : null; },
    get vantage() { return cameraState.vantage; },
    get fadedCount() { return fadedObstacles.size; },
    get alpha() { return camera.alpha; },
};

function clampBeta(beta) {
    return Math.max(0.08, Math.min(Math.PI * 0.52, beta));
}
// ---------------------------------------------------------------------------
// Telemetry / HUD
// ---------------------------------------------------------------------------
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
    if (tlPing) tlPing.textContent = network.pingMs > 0 ? `${Math.round(network.pingMs)} ms` : '—';
    if (tlJitter) tlJitter.textContent = network.jitterMs > 0.5 ? `${Math.round(network.jitterMs)} ms` : '—';
    if (tlBuffer) tlBuffer.textContent = network.bufferDelayMs > 0 ? `${Math.round(network.bufferDelayMs)} ms` : '—';
    updateSignalDot();

    if (aiming) {
        statusPill.className = 'pill pre'; statusPill.textContent = 'Aim';
        statusText.textContent = 'Pull the ragdoll back — release to launch';
    } else if (!state.launched) {
        statusPill.className = 'pill pre'; statusPill.textContent = 'Ready';
        statusText.textContent = 'Drag the ragdoll in the slingshot to aim';
    } else if (state.paused) {
        statusPill.className = 'pill paused'; statusPill.textContent = 'Paused';
        statusText.textContent = 'Paused by user';
    } else if (state.settled) {
        statusPill.className = 'pill settled'; statusPill.textContent = 'Settled';
        statusText.textContent = 'Ragdoll landed — press R to reload the slingshot';
    } else {
        statusPill.className = 'pill flight'; statusPill.textContent = 'In flight';
        statusText.textContent = 'Flying';
    }
}

// -------- damage report card (SVG body diagram + per-bone detail) ------------
function boneLateral(name) {
    if (name.endsWith('_l')) return -1;
    if (name.endsWith('_r')) return 1;
    return 0;
}
function schematicBonePos(name, lat) {
    const H = {  // head block (y 8-40)
        frontal_bone: [88, 12], parietal_temporal: [112, 12],
        occipital_base: [88, 23], mandible: [112, 23],
        zygomatic_maxilla: [88, 34], intracranial_zone: [112, 34],
    };
    if (H[name]) return H[name];
    if (name === 'atlas_axis') return [100, 45];
    if (name.startsWith('cervical_')) return [100, 50 + (parseInt(name.split('_')[1], 10) - 3) * 4.5];
    if (name.startsWith('thoracic_')) {
        const n = parseInt(name.split('_')[1], 10);
        if (n <= 6) return [100, 66 + (n - 1) * 8];
        return [100, 112 + (n - 7) * 6.5];
    }
    if (name.startsWith('lumbar_')) return [100, 154 + (parseInt(name.split('_')[1], 10) - 1) * 6.5];
    if (name === 'sacrum_coccyx') return [100, 190];
    if (name === 'manubrium') return [100, 92];
    if (name === 'sternum_body') return [100, 108];
    if (name === 'upper_ribs_l') return [56, 84];
    if (name === 'upper_ribs_r') return [144, 84];
    if (name === 'mid_ribs_l') return [56, 106];
    if (name === 'mid_ribs_r') return [144, 106];
    if (name === 'floating_ribs_l') return [56, 126];
    if (name === 'floating_ribs_r') return [144, 126];
    if (name === 'clavicle_l') return [76, 62];
    if (name === 'clavicle_r') return [124, 62];
    if (name === 'scapula_l') return [66, 88];
    if (name === 'scapula_r') return [134, 88];
    if (name === 'ac_joint_l') return [62, 70];
    if (name === 'ac_joint_r') return [138, 70];
    const side = name.endsWith('_l') ? -1 : (name.endsWith('_r') ? 1 : 0);
    const XL = 52, XR = 148;   // left/right arm column
    if (name === 'humerus_l') return [XL - 6, 96];
    if (name === 'humerus_r') return [XR + 6, 96];
    if (name === 'elbow_olecranon_l') return [XL - 8, 132];
    if (name === 'elbow_olecranon_r') return [XR + 8, 132];
    if (name === 'radius_l') return [XL - 8, 150];
    if (name === 'radius_r') return [XR + 8, 150];
    if (name === 'ulna_l') return [XL - 2, 154];
    if (name === 'ulna_r') return [XR + 2, 154];
    if (name === 'carpal_wrist_l') return [XL - 6, 170];
    if (name === 'carpal_wrist_r') return [XR + 6, 170];
    if (name === 'metacarpal_hand_l') return [XL - 6, 188];
    if (name === 'metacarpal_hand_r') return [XR + 6, 188];
    if (name === 'iliac_crest_l') return [86, 228];
    if (name === 'iliac_crest_r') return [114, 228];
    if (name === 'pubic_rami') return [100, 226];
    if (name === 'hip_joint_l') return [80, 236];
    if (name === 'hip_joint_r') return [120, 236];
    if (name === 'femur_neck_l') return [82, 254];
    if (name === 'femur_neck_r') return [118, 254];
    if (name === 'femur_shaft_l') return [82, 272];
    if (name === 'femur_shaft_r') return [118, 272];
    if (name === 'patella_l') return [82, 294];
    if (name === 'patella_r') return [118, 294];
    if (name === 'knee_lig_l') return [82, 306];
    if (name === 'knee_lig_r') return [118, 306];
    if (name === 'tibia_l') return [84, 322];
    if (name === 'tibia_r') return [116, 322];
    if (name === 'fibula_l') return [88, 326];
    if (name === 'fibula_r') return [112, 326];
    if (name === 'ankle_l') return [80, 348];
    if (name === 'ankle_r') return [120, 348];
    if (name === 'foot_l') return [78, 366];
    if (name === 'foot_r') return [122, 366];
    return [100, 200];
}

let schemaBuilt = false;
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

let selectedBoneName = null;
let hoveredBoneName = null;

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

function fmtMoney(n) {
    return '$' + Math.round(n || 0).toLocaleString('en-US');
}

let sheetAnimRAF = null;
let lastSheetTotalTarget = null;
function animateSheetTotal(target) {
    // Only animate on a meaningful target change; the sheet re-renders every
    // frame during settle, and re-animating from the current text would make
    // the total flicker mid-animation.
    if (lastSheetTotalTarget === target) return;
    if (sheetAnimRAF) cancelAnimationFrame(sheetAnimRAF);
    lastSheetTotalTarget = target;
    const from = parseInt((sheetTotal.textContent || '$0').replace(/[^0-9]/g, ''), 10) || 0;
    const delta = target - from;
    if (delta <= 0) { sheetTotal.textContent = fmtMoney(target); return; }
    const start = performance.now();
    const duration = 900;
    const tick = (now) => {
        const t = Math.min(1, (now - start) / duration);
        const e = 1 - Math.pow(1 - t, 3);
        sheetTotal.textContent = fmtMoney(Math.round(from + delta * e));
        if (t < 1) sheetAnimRAF = requestAnimationFrame(tick);
        else sheetAnimRAF = null;
    };
    sheetAnimRAF = requestAnimationFrame(tick);
}

function comboBadge(combo, air) {
    const mult = (combo && (combo.best_multiplier || combo.current_multiplier)) || 1.0;
    const chain = (combo && combo.chain_hits) || 0;
    const obstacles = (air && air.obstacles_smashed) || 0;
    if (mult <= 1.05 && chain < 2) return `<span class="chip good">×1.0</span>`;
    return `<span class="chip warn">Combo <b>×${mult.toFixed(1)}</b> · ${chain}x chain · ${obstacles} smashed</span>`;
}

const CAT_LABEL_FALLBACK = {
    diagnostics: 'Emergency Trauma & CT/MRI Diagnostics',
    orthopedic: 'Orthopedic & Surgical Procedures',
    soft_tissue: 'Soft Tissue Reconstruction',
    wound_care: 'Wound Care & ICU',
    therapy: 'Physical Therapy & Rehabilitation',
};

function badgeClass(item) {
    const g = item.grade || '';
    if (item.subtype === 'bone') {
        if (g === 'dislocated' || g === 'displaced' || g === 'comminuted') return 'critical';
        if (g === 'hairline' || g === 'dislocated') return 'severe';
        if (g === 'contusion') return 'moderate';
        return 'mild';
    }
    if (item.subtype === 'organ') return 'critical';
    if (item.subtype === 'road_rash' || item.subtype === 'laceration') return 'severe';
    return 'mild';
}

function renderCategoryLine(item) {
    const t = item.timestamp != null ? `${item.timestamp.toFixed(2)}s` : '—';
    const cause = item.cause || '—';
    const badgeCls = badgeClass(item);
    const badge = (item.subtype === 'bone' || item.subtype === 'organ')
        ? `<span class="grade-badge grade-${badgeCls}">${item.grade_label || item.grade || 'Injury'}</span>`
        : '';
    return `<div class="cat-item"><div class="item-label">${badge}${item.label || item.procedure}<div class="item-meta">${t} · ${cause}</div></div><div class="item-cost">${fmtMoney(item.cost || 0)}</div></div>`;
}

function flattenBillItems(bill) {
    const out = [];
    for (const cat of (bill.categories || [])) {
        for (const item of (cat.items || [])) {
            out.push({ ...item, _category: cat.id, _categoryLabel: cat.name });
        }
    }
    return out;
}

function hospitalLinesForFilter() {
    const bill = (latestState && latestState.damage_report || {}).hospital_bill;
    if (!bill || !bill.injured_count) return { empty: true, bill };
    if (sheetFilter === 'skeletal') {
        return { empty: false, bill, items: (bill.categories || []).filter(c => c.id === 'orthopedic') };
    }
    if (sheetFilter === 'soft_tissue') {
        const cats = (bill.categories || []).filter(c => c.id === 'soft_tissue' || c.id === 'wound_care');
        return { empty: false, bill, items: cats };
    }
    if (sheetFilter === 'cost') {
        return { empty: false, bill, flatItems: flattenBillItems(bill).sort((a, b) => (b.cost || 0) - (a.cost || 0)) };
    }
    return { empty: false, bill, items: bill.categories || [] };
}

function updateHospitalSheet() {
    if (!sheetTotal) return;
    const state = latestState || {};
    const bill = (state.damage_report || {}).hospital_bill || null;
    if (!bill || !bill.injured_count) {
        sheetTotal.textContent = '$0';
        lastSheetTotalTarget = null;
        sheetTotalSub.textContent = 'Estimated hospital bill';
        sheetChips.innerHTML = '<span class="chip">No injuries recorded yet</span>';
        sheetCategories.innerHTML = '<div class="empty" style="color:#8d98ad;padding:14px 6px;text-align:center;font-size:12px;">Run a launch and the itemized invoice will stream here.</div>';
        if (pillBillBadge) { pillBillBadge.textContent = '0'; }
        return;
    }
    animateSheetTotal(bill.total_hospital_cost || 0);
    sheetTotalSub.textContent = bill.severity_rating ? `Severity — ${bill.severity_rating}` : 'Estimated hospital bill';

    const air = state.air_stats || {};
    const combo = state.combo || {};
    const chips = [
        `<span class="chip good">Insured OOP <b>${fmtMoney(bill.insured_oop)}</b></span>`,
        `<span class="chip">Uninsured <b>${fmtMoney(bill.uninsured_oop)}</b></span>`,
        `<span class="chip warn">Severity <b>${(bill.severity_score || 0).toFixed(1)}</b></span>`,
        comboBadge(combo, air),
        `<span class="chip">Recovery <b>${bill.estimated_recovery_days || 0} d</b></span>`,
        `<span class="chip">Air time <b>${(air.air_time || 0).toFixed(2)} s</b></span>`,
        `<span class="chip">Max alt <b>${(air.max_height || 0).toFixed(1)} m</b></span>`,
        `<span class="chip">Top speed <b>${(air.top_speed_kmh || 0).toFixed(0)} km/h</b></span>`,
        `<span class="chip">Distance <b>${(air.distance_from_start || 0).toFixed(1)} m</b></span>`,
        `<span class="chip">Max G <b>${(bill.peak_g_max || 0).toFixed(1)} g</b></span>`,
        `<span class="chip">Smashed <b>${air.obstacles_smashed || 0}</b></span>`,
        `<span class="chip critical">Lacerations <b>${bill.laceration_count || 0}</b></span>`,
    ];
    sheetChips.innerHTML = chips.join('');

    if (pillBillBadge) {
        pillBillBadge.textContent = String(bill.injured_count || 0);
        pillBillBadge.parentElement.classList.toggle('has-badge', (bill.injured_count || 0) > 0);
    }

    const { empty, flatItems, items } = hospitalLinesForFilter();
    if (empty) { sheetCategories.innerHTML = '<div class="empty" style="color:#8d98ad;padding:14px 6px;text-align:center;font-size:12px;">No injuries recorded yet.</div>'; return; }

    if (flatItems) {
        sheetCategories.innerHTML = `<div class="category-block" style="border:1px solid rgba(255,255,255,0.12);border-radius:12px;padding:10px;"><div class="category-head"><span class="cat-name">Highest Cost</span><span class="cat-total">${fmtMoney(bill.total_hospital_cost)}</span></div>` +
            flatItems.map(renderCategoryLine).join('') +
            `</div>`;
        return;
    }

    let html = '';
    for (const cat of items) {
        html += `<div class="category-block"><div class="category-head"><span class="cat-name">${cat.name || CAT_LABEL_FALLBACK[cat.id] || cat.id}</span><span class="cat-total">${fmtMoney(cat.subtotal || 0)}</span></div>` +
            (cat.items || []).map(renderCategoryLine).join('') +
            `</div>`;
    }
    if (!html) {
        html = '<div class="empty" style="color:#8d98ad;text-align:center;padding:16px 6px;">No injuries in this filter yet.</div>';
    }
    sheetCategories.innerHTML = html;
}

function updateInvoiceCard() { updateHospitalSheet(); }

function timelineItem(entry) {
    const bones = (entry.bones || []);
    const bonesLabel = bones.length
        ? bones.slice(0, 4).join(', ') + (bones.length > 4 ? ` +${bones.length - 4} more` : '')
        : '—';
    return `<div class="timeline-entry"><span class="t">${entry.t.toFixed(2)}s</span> · ${entry.cause || entry.kind}<br><span class="bone">${bonesLabel}</span><br>peak ${(entry.peak_g || 0).toFixed(1)} g</div>`;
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
    const bill = report.hospital_bill || null;
    let itemsHtml = '';
    if (bone) {
        const rec = (report.bones || {})[wantName];
        const grade = bone.grade || 'intact';
        const col = '#' + (GRADE_COLORS[grade] || GRADE_COLORS.intact).toString(16).padStart(6, '0');
        const cause = rec && rec.impact_cause ? rec.impact_cause : '—';
        const peakG = rec && rec.peak_g !== undefined ? rec.peak_g : 0.0;
        const impulse = rec && rec.impulse_ns !== undefined ? rec.impulse_ns : 0.0;
        const ts = rec && rec.timestamp !== undefined && rec.timestamp !== null ? rec.timestamp.toFixed(2) : '—';
        const billLine = bill && (bill.line_items || []).find(li => li.bone === wantName);
        let billRows = '';
        if (billLine) {
            billRows = `
            <div class="row"><span class="k">Treatment</span><span>${billLine.procedure}</span></div>
            <div class="row"><span class="k">Cost</span><span class="cost">${fmtMoney(billLine.cost)}</span></div>
            <div class="row"><span class="k">Recovery</span><span>${billLine.recovery_days} d</span></div>`;
        } else if (grade !== 'intact') {
            billRows = '<div class="row"><span class="k">Treatment</span><span>— (no cost line)</span></div>';
        }
        itemsHtml = `
        <h4>${bone.label || bone.name}</h4>
        <span class="grade-badge" style="background:${col}22; color:${col}; border:1px solid ${col}88;">${GRADE_LABELS_UI[grade] || grade}</span>
        <div class="row"><span class="k">Region</span><span>${(rec && rec.region) || bone.region || bone.group}</span></div>
        <div class="row"><span class="k">Peak G</span><span>${peakG.toFixed(1)} g</span></div>
        <div class="row"><span class="k">Impulse</span><span>${impulse.toFixed(1)} N·s</span></div>
        <div class="row"><span class="k">Cause</span><span>${cause}</span></div>
        <div class="row"><span class="k">Time</span><span>${ts} s</span></div>
        <div class="row"><span class="k">Group</span><span>${bone.group}</span></div>
        <div class="row"><span class="k">Lateral</span><span>${bone.lateral > 0 ? 'Right' : (bone.lateral < 0 ? 'Left' : 'Center')}</span></div>
        ${rec && rec.dislocated ? '<div class="row"><span class="k">Joint</span><span>Dislocated</span></div>' : ''}
        ${billRows}`;
    } else {
        const injured = bones.filter(b => b.grade !== 'intact');
        const severe = bones.filter(b => SEVERE_GRADES.has(b.grade));
        itemsHtml = `<div class="empty">${injured.length ? `${injured.length} bone${injured.length === 1 ? '' : 's'} injured${severe.length ? ` — ${severe.length} severe` : ''}` : 'No bone injuries this run'}<br><br>Hover or click a bone to inspect it.</div>`;
    }
    const timeline = (report.timeline || []);
    const timelineHtml = timeline.length
        ? `<div class="timeline-title">Chronological Impact Timeline</div>${timeline.map(timelineItem).join('')}`
        : '<div class="timeline-title">Impact Timeline</div><div class="empty">No impacts recorded yet.</div>';
    reportDetail.innerHTML = itemsHtml + timelineHtml;
}

function setHospitalSheet(open) {
    sheetOpen = !!open;
    if (hospitalSheet) {
        hospitalSheet.classList.toggle('hidden', !sheetOpen);
        hospitalSheet.classList.toggle('open', sheetOpen);
    }
    if (pillBill) {
        pillBill.classList.toggle('active', sheetOpen);
        pillBill.setAttribute('aria-expanded', String(sheetOpen));
    }
    if (!sheetOpen) closeReportBody();
}
// Back-compat alias for remaining call sites (setReportOpen(false)).
function setReportOpen(open) { setHospitalSheet(open); }

function setArenaDrawer(open) {
    arenaDrawerOpen = !!open;
    if (drawerArena) drawerArena.classList.toggle('hidden', !arenaDrawerOpen);
    if (pillArena) {
        pillArena.classList.toggle('active', arenaDrawerOpen);
        pillArena.setAttribute('aria-expanded', String(arenaDrawerOpen));
    }
}

function setCharacterDrawer(open) {
    characterDrawerOpen = !!open;
    if (drawerCharacter) drawerCharacter.classList.toggle('hidden', !characterDrawerOpen);
    if (pillCharacter) {
        pillCharacter.classList.toggle('active', characterDrawerOpen);
        pillCharacter.setAttribute('aria-expanded', String(characterDrawerOpen));
    }
}

function setTelemetryDrawer(open) {
    telemetryDrawerOpen = !!open;
    if (drawerTelemetry) drawerTelemetry.classList.toggle('hidden', !telemetryDrawerOpen);
    if (pillTelemetry) {
        pillTelemetry.classList.toggle('active', telemetryDrawerOpen);
        pillTelemetry.setAttribute('aria-expanded', String(telemetryDrawerOpen));
    }
}

function collapseDrawers() {
    setArenaDrawer(false);
    setCharacterDrawer(false);
    setTelemetryDrawer(false);
    setHospitalSheet(false);
}

function closeReportBody() {
    // Keep the body-map details closed when the sheet hides so it does not
    // re-open with stale selection on the next show.
    const details = document.getElementById('sheet-bodymap');
    if (details) details.open = false;
    selectedBoneName = null;
    hoveredBoneName = null;
    syncDiagramSelection();
}

function setXrayMode(on) {
    xrayMode = on;
    for (const btn of [xrayBtn, btnXraySheet]) {
        if (!btn) continue;
        btn.classList.toggle('active', on);
        btn.setAttribute('aria-pressed', String(on));
    }
    applySkinMode();
}

function toggleXray() { setXrayMode(!xrayMode); }

// -------- controls ---------------------------------------------------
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

// Clear all transient visual/impact/label state so the next run starts clean.
function resetImpactScene() {
    seenImpactKeys.clear();
    for (const label of activeLabels) { try { label.el.remove(); } catch (e) {} }
    activeLabels.length = 0;
    for (const sw of activeShockwaves) { try { sw.ring.dispose(); } catch (e) {} }
    activeShockwaves = [];
    teardownSpeedTrail();
    if (sheetSettleTimer) { clearTimeout(sheetSettleTimer); sheetSettleTimer = null; }
    if (aim.trajectoryTimer) { clearTimeout(aim.trajectoryTimer); aim.trajectoryTimer = null; }
    aim.trajectory = null;
}

async function hotReloadWorld(worldId) {
    resetImpactScene();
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
    if (aiming) endAim(true);
    setReportOpen(false);
    selectedBoneName = null; hoveredBoneName = null;
    return result;
}
worldSelect.addEventListener('change', async () => { await hotReloadWorld(worldSelect.value); });

async function hotReloadCharacter(characterId) {
    resetImpactScene();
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
    if (aiming) endAim(true);
    setReportOpen(false);
    selectedBoneName = null; hoveredBoneName = null;
    refreshCharacterPills();
    return result;
}

async function fetchArenaPresetRegistry() {
    // Populate the Arena Preset selector from the server registry so newly
    // ingested arenas (e.g. TRELLIS) appear without frontend changes.
    try {
        const resp = await fetch('/ragdoll/worlds');
        if (!resp.ok) return;
        const data = await resp.json();
        if (!worldSelect || !Array.isArray(data.worlds)) return;
        worldSelect.innerHTML = '';
        for (const w of data.worlds) {
            const opt = document.createElement('option');
            opt.value = w.id;
            opt.textContent = w.name;
            worldSelect.appendChild(opt);
        }
        if (currentWorldId) worldSelect.value = currentWorldId;
    } catch (e) { /* offline; leave select empty */ }
}

let characterRegistry = [];
async function fetchCharacterRegistry() {
    try {
        const resp = await fetch('/ragdoll/characters');
        if (!resp.ok) return;
        const data = await resp.json();
        if (!Array.isArray(data.characters)) return;
        characterRegistry = data.characters;
        renderCharacterPills();
    } catch (e) { /* offline; leave pills empty */ }
}

function renderCharacterPills() {
    if (!characterSelect) return;
    characterSelect.innerHTML = '';
    for (const ch of characterRegistry) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = ch.name;
        btn.dataset.characterId = ch.id;
        btn.classList.toggle('active', ch.id === currentRagdollId);
        if (!ch.available) {
            btn.disabled = true;
            btn.title = 'Not ingested yet — run the character ingestion pipeline first';
        } else {
            btn.addEventListener('click', async () => {
                if (ch.id === currentRagdollId) return;
                await hotReloadCharacter(ch.id);
            });
        }
        characterSelect.appendChild(btn);
    }
}

function refreshCharacterPills() {
    for (const btn of Array.from(characterSelect ? characterSelect.querySelectorAll('button') : [])) {
        btn.classList.toggle('active', btn.dataset.characterId === currentRagdollId);
    }
}

async function resetFlightSilently() {
    resetImpactScene();
    if (aiming) endAim(true);
    const body = await postControl({ action: 'reset' });
    setReportOpen(false);
    selectedBoneName = null; hoveredBoneName = null;
    return body;
}

async function resetSlingshot() {
    await resetFlightSilently();
}

resetSlingshotBtn.addEventListener('click', async () => { await resetSlingshot(); });
xrayBtn.addEventListener('click', () => toggleXray());

// Pill dock toggles.
pillArena.addEventListener('click', () => setArenaDrawer(!arenaDrawerOpen));
pillCharacter.addEventListener('click', () => setCharacterDrawer(!characterDrawerOpen));
pillTelemetry.addEventListener('click', () => setTelemetryDrawer(!telemetryDrawerOpen));
pillBill.addEventListener('click', () => setHospitalSheet(!sheetOpen));

// Hospital sheet footer + close.
if (sheetClose) sheetClose.addEventListener('click', () => setHospitalSheet(false));
btnReloadSheet.addEventListener('click', async () => { await resetSlingshot(); });
btnXraySheet.addEventListener('click', () => toggleXray());

// Sheet filter pills.
if (sheetFilters) {
    sheetFilters.addEventListener('click', (event) => {
        const btn = event.target.closest('.filter-pill');
        if (!btn) return;
        sheetFilter = btn.dataset.filter || 'all';
        for (const b of sheetFilters.querySelectorAll('.filter-pill')) {
            b.classList.toggle('active', b === btn);
            b.setAttribute('aria-pressed', String(b === btn));
        }
        updateHospitalSheet();
    });
}

function syncSpeedButtons() {
    for (const btn of speedButtons) {
        btn.classList.toggle('active', parseFloat(btn.dataset.speed) === simSpeed);
    }
}
for (const btn of speedButtons) {
    btn.addEventListener('click', async () => {
        await postControl({ action: 'speed', speed: parseFloat(btn.dataset.speed) });
        syncSpeedButtons();
    });
}

window.addEventListener('keydown', (event) => {
    if (event.code === 'KeyR') {
        resetSlingshot();
    } else if (event.code === 'KeyX') {
        setXrayMode(!xrayMode);
    }
});

// -------- render loop -----------------------------------------------
let loopLastMs = performance.now();
scene.onBeforeRenderObservable.add(() => {
    const now = performance.now();
    const dt = Math.min(0.05, (now - loopLastMs) / 1000);
    loopLastMs = now;

    // Optimistic release feedback wins over the buffered stream for the
    // first ~80ms after release; the authoritative server frame replaces it.
    const sampled = optimisticPose() || readSampled();
    if (!sampled) return;

    // Slingshot pull offset: lag the pouch/bands/ragdoll toward the raw pull
    tickSlingshot(dt);
    const pullX = aim.pull.x, pullY = aim.pull.y, pullZ = aim.pull.z;
    const pulled = (pullX !== 0 || pullY !== 0 || pullZ !== 0);

    // Physics nodes are segment endpoints (child joint). The lathe .glb
    // meshes are origin-at-mid-length, so place each mesh at the midpoint of
    // its parent->child bond — otherwise every limb floats ~L/2 off its parent
    // and visibly detaches at the joint spheres.
    const nodeByName = new Map();
    for (const n of (sampled.nodes || [])) nodeByName.set(n.name, n);
    for (const node of (sampled.nodes || [])) {
        const mesh = limbMeshes.get(node.name);
        if (!mesh) continue;
        const parentName = LIMB_PARENT[node.name];
        const parent = parentName ? nodeByName.get(parentName) : null;
        // Pivot-anchored (TRELLIS) meshes carry their local origin on the
        // anatomical parent joint, so place them at the anchor joint position
        // instead of the midpoint of the parent→child bond.
        const anchorName = meshAnchors.get(node.name);
        const anchorNode = anchorName ? nodeByName.get(anchorName) : null;
        let mx = node.x, my = node.y, mz = node.z;
        if (anchorNode) {
            mx = anchorNode.x;
            my = anchorNode.y;
            mz = anchorNode.z;
        } else if (parent) {
            mx = (node.x + parent.x) * 0.5;
            my = (node.y + parent.y) * 0.5;
            mz = (node.z + parent.z) * 0.5;
        }
        if (pulled) {
            mx += pullX; my += pullY; mz += pullZ;
        }
        mesh.position.set(mx, my, mz);
        mesh.rotationQuaternion = BABYLON.Quaternion.FromArray([node.qx, node.qy, node.qz, node.qw]);
    }

    updateBones(sampled, now / 1000);
    updateProps(sampled);
    updateDebris(sampled);
    updateSpinners(sampled);
    updateSweepers(sampled);
    applySkinTints(sampled, now / 1000);

    // Impact events: floating $ popups, shockwave rings, material-tuned bursts.
    spawnImpactLabels(sampled);
    updateFloatingLabels();
    updateShockwaves();

    // Cinematic overlays: vignette on any bullet-time, desaturation on the finale.
    const btActive = !!sampled.bullet_time_active;
    const btFinal = btActive && sampled.bullet_time_phase === 'final_impact';
    if (vignetteEl) vignetteEl.classList.toggle('active', btActive);
    if (desaturateEl) desaturateEl.classList.toggle('active', btFinal);

    const pelvis = pelvisNode(sampled);
    if (pelvis) {
        const vel = pelvisVelocity(sampled);
        syncSpeedTrails(vel.length());
    }

    cameraRig(sampled, dt);

    frames++;
    if (now - lastFpsAt >= 500) {
        fpsBox.textContent = `${Math.round(frames / ((now - lastFpsAt) / 1000))} FPS`;
        frames = 0; lastFpsAt = now;
    }
});

// -------- resize -------------------------------------------------
window.addEventListener('resize', () => { engine.resize(); });

// -------- boot ------------------------------------------------------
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
    ensureSlingshotLazy();
    await fetchArenaPresetRegistry();
    await fetchCharacterRegistry();
    attachSlingshotInput();
    connectStream();
    startPingLoop();
    engine.runRenderLoop(() => { scene.render(); });
    // poll fallback in case SSE never fires (e.g. non-EventSource environment)
    setTimeout(() => { if (!sseConnected && !latestState) connectPolling(); }, 1500);

    // debug/test handle for headless browser verification
    window.__sceneForProbe = scene;
    // Test-only hooks: synthetic frame injection + buffer introspection for
    // the simulated-latency harness. Never used by production code paths.
    window.__testHooks = {
        pushFrame: (state, arrivalMs) => {
            if (typeof arrivalMs === 'number') {
                syntheticArrivalOverride = arrivalMs;
                try { pushSnapshot(state); } finally { syntheticArrivalOverride = null; }
            } else {
                pushSnapshot(state);
            }
        },
        resetBuffer: () => {
            snapshotBuffer = [];
            lastBufferedSimTime = null;
            lastSeq = 0;
            lastArrivalMs = 0;
            staleRenderMode = false;
            errorBlend = null;
            lastRenderedPose = null;
            network.smoothedFrameIntervalMs = 1000 / 45;
        },
        bufferState: () => ({
            length: snapshotBuffer.length,
            seqs: snapshotBuffer.map(f => f.seq),
            simTimes: snapshotBuffer.map(f => f.state.sim_time),
            arrivals: snapshotBuffer.map(f => f.arrivalMs),
        }),
        readSampled: () => readSampled(),
        network: () => Object.assign({}, network),
        // Viewport CSS-px position of the slingshot rest point (for pointer gates).
        slingshotScreenPos: () => {
            const rest = restPointWorld();
            const p = projectToScreen(rest);
            if (!p) return null;
            const rect = canvas.getBoundingClientRect();
            return { x: rect.left + p.x, y: rect.top + p.y };
        },
        settleState: () => {
            const ls = latestState;
            return { launched: ls ? ls.launched : false, settled: ls ? ls.settled : false, sim_time: ls ? ls.sim_time : 0 };
        },
    };
    window.__ragdoll = {
        get latest() { return latestState; },
        get sampled() { return readSampled(); },
        get buffer() { return snapshotBuffer.length; },
        get sse() { return sseConnected; },
        get currentWorldId() { return currentWorldId; },
        get currentRagdollId() { return currentRagdollId; },
        get hotReloadInFlight() { return !!hotReloadInFlight; },
        get loading() { return Object.assign({}, loading); },
        get fps() { return fpsBox.textContent; },
        get network() { return Object.assign({}, network); },
        get optimistic() { return !!optimistic; },
        get staleRender() { return staleRenderMode; },
    };
}

function showLoadingError(message) {
    loadingText.textContent = 'Failed to load';
    loadingError.hidden = false;
    loadingError.textContent = message;
}

boot();
