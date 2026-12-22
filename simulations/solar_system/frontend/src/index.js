import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

// Server state endpoint — the server is authoritative for simulation state.
const STATE_URL = '/solar-system/state';
const ASSETS_URL = '/solar-system/assets';

// Default angled overview framing (the target of "Reset View" / R).
const DEFAULT_CAMERA = {
    distance: 5.2e9,
    polar: THREE.MathUtils.degToRad(58),
    azimuth: THREE.MathUtils.degToRad(-42),
    target: new THREE.Vector3(0, 0, 0),
};
const DEFAULT_FOCUS_RADIUS = 696000; // sun radius: the fallback focus
// The zoom target may never wander farther than the outermost orbit; this
// keeps horizon-ray ecliptic intersections from flying into empty space.
const MAX_ZOOM_TARGET_RADIUS = 5.5e9;
const STATE_POLL_INTERVAL_MS = 100;
const HOVER_THROTTLE_MS = 120;
const CLICK_TOLERANCE_PX = 5;
const ZOOM_TARGET_LERP_RATE = 6;
// After the last wheel tick, keep tracking the cursor point for this long so
// the target settles before the view stops following the pointer.
const CURSOR_TRACK_ACTIVE_MS = 800;
const RESET_TWEEN_DURATION = 1.1;
const FOLLOW_TWEEN_DURATION = 0.55;
const ASTEROID_VISUAL_SCALE = 4;

// ---------------------------------------------------------------------------
// Module state
// ---------------------------------------------------------------------------
const state = {
    latest: null,
    planets: new Map(), // name -> { mesh, radius, distance, hasRings }
    moons: new Map(),   // "parent/name" -> { mesh, radius, parent }
    sun: null,
    asteroidMesh: null,
    asteroidCount: 0,
    tumble: [], // [{ tilt, tilt2, speed, angle }]
    builtOnce: false,
    tween: null, // { start, duration, fromPos, toPos, fromTarget, toTarget }
    follow: null,
    lastFollowPos: new THREE.Vector3(),
    hovered: null,
    desiredTarget: null,
    desiredZoomRadius: null,
    // Last pointer position (clientX/clientY) and the time of the last wheel tick.
    pointerPos: null,
    lastWheelEventAt: 0,
};

let renderer, scene, camera, controls, raycaster, clock;
const textureLoader = new THREE.TextureLoader();
const dummy = new THREE.Object3D();

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------
function getElement(id) {
    return document.getElementById(id);
}

let softSprite = null;
function getSoftSprite() {
    if (softSprite) return softSprite;
    const size = 64;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d');
    const gradient = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    gradient.addColorStop(0, 'rgba(255,255,255,1)');
    gradient.addColorStop(0.25, 'rgba(255,255,255,0.75)');
    gradient.addColorStop(0.6, 'rgba(255,255,255,0.18)');
    gradient.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, size, size);
    softSprite = new THREE.CanvasTexture(canvas);
    return softSprite;
}

// A glow dot that renders at a constant pixel size regardless of distance.
function makeGlowDot(colorHex, sizePx, opacity = 0.9) {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, 0], 3));
    const material = new THREE.PointsMaterial({
        size: sizePx,
        sizeAttenuation: false,
        map: getSoftSprite(),
        color: colorHex,
        transparent: true,
        opacity,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
    });
    const points = new THREE.Points(geometry, material);
    points.renderOrder = 10; // draw after the sphere itself
    return points;
}

function createStarfield(count = 900, radius = 4e10) {
    const positions = new Float32Array(count * 3);
    let seed = 1973;
    const rand = () => {
        seed = (seed * 1103515245 + 12345) % 2147483648;
        return seed / 2147483648;
    };
    for (let i = 0; i < count; i++) {
        const theta = rand() * Math.PI * 2;
        const phi = Math.acos(2 * rand() - 1);
        const r = radius * (0.35 + rand() * 0.65);
        // Keep stars slightly below the orbit plane so they sit behind it.
        positions[i * 3] = Math.sin(phi) * Math.cos(theta) * r;
        positions[i * 3 + 1] = -Math.abs(Math.cos(phi)) * r * 0.4 - r * 0.1;
        positions[i * 3 + 2] = Math.sin(phi) * Math.sin(theta) * r;
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    const material = new THREE.PointsMaterial({
        size: 1.6,
        sizeAttenuation: false,
        color: 0xcdd6ff,
        transparent: true,
        opacity: 0.75,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
    });
    return new THREE.Points(geometry, material);
}

function makeOrbitRing(radius, color = 0x3d4a6b, opacity = 0.35) {
    const segments = 160;
    const points = [];
    for (let i = 0; i < segments; i++) {
        const angle = (i / segments) * Math.PI * 2;
        points.push(new THREE.Vector3(Math.cos(angle) * radius, 0, Math.sin(angle) * radius));
    }
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    const material = new THREE.LineBasicMaterial({ color, transparent: true, opacity });
    return new THREE.LineLoop(geometry, material);
}

// ---------------------------------------------------------------------------
// Renderer / scene setup
// ---------------------------------------------------------------------------
function defaultCameraPosition() {
    const sinP = Math.sin(DEFAULT_CAMERA.polar);
    return new THREE.Vector3(
        sinP * Math.sin(DEFAULT_CAMERA.azimuth) * DEFAULT_CAMERA.distance,
        Math.cos(DEFAULT_CAMERA.polar) * DEFAULT_CAMERA.distance,
        sinP * Math.cos(DEFAULT_CAMERA.azimuth) * DEFAULT_CAMERA.distance,
    );
}

function initRenderer(container) {
    renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(window.innerWidth, window.innerHeight);
    container.appendChild(renderer.domElement);

    scene = new THREE.Scene();
    scene.add(createStarfield());

    camera = new THREE.PerspectiveCamera(60, window.innerWidth / window.innerHeight, 100, 1.2e11);
    camera.position.copy(defaultCameraPosition());
    camera.lookAt(0, 0, 0);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = false;
    controls.enableZoom = true;
    controls.zoomSpeed = 1.2;
    controls.minPolarAngle = Math.PI * 0.02;
    controls.maxPolarAngle = Math.PI * 0.49;
    controls.maxDistance = 1.2e10;
    controls.target.set(0, 0, 0);
    raycaster = new THREE.Raycaster();
    clock = new THREE.Clock();

    scene.add(new THREE.AmbientLight(0x4c5262, 0.9));
    const sunLight = new THREE.PointLight(0xffffff, 2.2, 0, 0);
    sunLight.position.set(0, 0, 0);
    scene.add(sunLight);
}

function makeAsteroidGeometry(radius = 1) {
    // Unit icosahedron with deterministic per-vertex displacement.
    const geometry = new THREE.IcosahedronGeometry(radius, 1);
    const pos = geometry.attributes.position;
    let seed = 424242;
    const rand = () => {
        seed = (seed * 1103515245 + 12345) % 2147483648;
        return seed / 2147483648;
    };
    const displacement = new Map();
    for (let i = 0; i < pos.count; i++) {
        const key = `${pos.getX(i).toFixed(6)}|${pos.getY(i).toFixed(6)}|${pos.getZ(i).toFixed(6)}`;
        if (!displacement.has(key)) displacement.set(key, 0.78 + 0.45 * rand());
        const scale = displacement.get(key);
        pos.setXYZ(i, pos.getX(i) * scale, pos.getY(i) * scale, pos.getZ(i) * scale);
    }
    geometry.computeVertexNormals();
    return geometry;
}

// ---------------------------------------------------------------------------
// Texture loading (server-rendered; plain colors as fallback until maps arrive)
// Textures load in the background so the scene paints immediately.
async function loadTexture(fileName) {
    try {
        const response = await fetch(`${ASSETS_URL}/${fileName}`);
        if (!response.ok) throw new Error(`status ${response.status}`);
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        try {
            return await textureLoader.loadAsync(url);
        } finally {
            URL.revokeObjectURL(url);
        }
    } catch (error) {
        console.warn(`Could not load texture ${fileName}:`, error.message || error);
        return null;
    }
}

function gatherTextureFiles(data) {
    const files = ['sun.png'];
    for (const name of Object.keys(data.planets ?? {})) {
        files.push(`planet_${name}.png`, `planet_${name}_normal.png`, `planet_${name}_roughness.png`);
    }
    if (data.planets?.saturn) files.push('saturn_ring.png');
    for (const moons of Object.values(data.moons ?? {})) {
        for (const name of Object.keys(moons ?? {})) {
            files.push(`moon_${name}.png`, `moon_${name}_normal.png`, `moon_${name}_roughness.png`);
        }
    }
    return [...new Set(files)];
}

async function loadAllTextures(files) {
    const loaded = await Promise.all(
        files.map(async (name) => [name, await loadTexture(name)]),
    );
    const map = new Map();
    for (const [name, texture] of loaded) {
        if (texture) map.set(name, texture);
    }
    return map;
}

function applyBodyTextures(textures, body) {
    const albedo = textures.get(`${body.textureBase}.png`);
    const normal = textures.get(`${body.textureBase}_normal.png`);
    const rough = textures.get(`${body.textureBase}_roughness.png`);
    let changed = false;
    if (albedo && body.mesh.material.map !== albedo) {
        body.mesh.material.map = albedo;
        body.mesh.material.color.set('#ffffff');
        changed = true;
    }
    if (normal && body.mesh.material.normalMap !== normal) {
        body.mesh.material.normalMap = normal;
        body.mesh.material.normalScale = new THREE.Vector2(0.85, 0.85);
        changed = true;
    }
    if (rough && body.mesh.material.roughnessMap !== rough) {
        body.mesh.material.roughnessMap = rough;
        body.mesh.material.roughness = 1.0;
        changed = true;
    }
    if (changed) body.mesh.material.needsUpdate = true;
}

function applyLoadedTextures(textures) {
    if (state.sun && textures.has('sun.png')) {
        state.sun.material.map = textures.get('sun.png');
        state.sun.material.color.set('#fff4d6');
        state.sun.material.needsUpdate = true;
    }
    for (const body of state.planets.values()) {
        applyBodyTextures(textures, body);
        if (body.ringMaterial && textures.has('saturn_ring.png')) {
            body.ringMaterial.map = textures.get('saturn_ring.png');
            body.ringMaterial.color.set('#ffffff');
            body.ringMaterial.needsUpdate = true;
        }
    }
    for (const body of state.moons.values()) {
        applyBodyTextures(textures, body);
    }
}

async function loadTexturesInBackground(files) {
    try {
        const textures = await loadAllTextures(files);
        state.textures = textures;
        applyLoadedTextures(textures);
    } catch (error) {
        console.warn('Texture load failed:', error.message || error);
    }
}

// Body factories
// ---------------------------------------------------------------------------
function createBodyMaterial(fallbackColor, emissive) {
    const material = new THREE.MeshStandardMaterial({
        color: new THREE.Color(fallbackColor),
        roughness: 0.85,
        metalness: 0.08,
    });
    if (emissive) {
        material.emissive = new THREE.Color(emissive);
        material.emissiveIntensity = 1.05;
    }
    return material;
}

function splitName(name) {
    return name.charAt(0).toUpperCase() + name.slice(1);
}

function buildSun() {
    const sunRadius = 696000;
    const material = createBodyMaterial('#FCD34D', '#FDB931');
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(sunRadius, 48, 48), material);
    mesh.userData.body = { kind: 'sun', name: 'Sun', radius: sunRadius, getPosition: () => mesh.position.clone() };
    mesh.add(makeGlowDot(0xFFE9B3, 34, 0.9));
    scene.add(mesh);
    state.sun = mesh;
}

function buildPlanet(name, spec) {
    const radius = spec.radius ?? 5000;
    const material = createBodyMaterial(spec.color || '#aabbcc');
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(radius, 48, 48), material);
    mesh.userData.body = { kind: 'planet', name: splitName(name), radius, getPosition: () => mesh.position.clone() };
    mesh.add(makeGlowDot(new THREE.Color(spec.color || '#ffffff'), 10, 0.85));

    let ringMaterial = null;
    if (spec.has_rings && spec.ring_inner && spec.ring_outer) {
        const ringGeometry = new THREE.RingGeometry(spec.ring_inner, spec.ring_outer, 180);
        ringMaterial = new THREE.MeshStandardMaterial({
            color: '#d8c8a0',
            transparent: true,
            opacity: 0.92,
            side: THREE.DoubleSide,
            depthWrite: false,
            roughness: 0.9,
            metalness: 0.05,
        });
        const ring = new THREE.Mesh(ringGeometry, ringMaterial);
        ring.rotation.x = Math.PI / 2;
        mesh.add(ring);
    }

    if (spec.distance && spec.distance > 0) scene.add(makeOrbitRing(spec.distance));
    scene.add(mesh);
    state.planets.set(name, {
        mesh, radius, distance: spec.distance ?? 0,
        hasRings: Boolean(spec.has_rings),
        ringMaterial,
        textureBase: `planet_${name}`,
    });
    return mesh;
}

function buildMoon(parentName, moonName, spec) {
    const radius = spec.radius ?? 1000;
    const material = createBodyMaterial(spec.color || '#e8e8e8');
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(radius, 32, 32), material);
    const label = `${splitName(moonName)} (${parentName})`;
    mesh.userData.body = { kind: 'moon', name: label, radius, getPosition: () => mesh.position.clone() };
    mesh.add(makeGlowDot(new THREE.Color(spec.color || '#e8e8e8'), 7, 0.8));
    scene.add(mesh);
    state.moons.set(`${parentName}/${moonName}`, {
        mesh, radius, parent: parentName, textureBase: `moon_${moonName}`,
    });
    return mesh;
}

function buildAsteroidsMesh(count) {
    const geometry = makeAsteroidGeometry(1);
    const material = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        flatShading: true,
        roughness: 0.95,
        metalness: 0.05,
    });
    const mesh = new THREE.InstancedMesh(geometry, material, count);
    mesh.count = count;
    mesh.frustumCulled = false;

    // Deterministic per-instance tumble + stony/carbonaceous tints.
    state.tumble = [];
    let seed = 424242 + count;
    const rand = () => {
        seed = (seed * 1103515245 + 12345) % 2147483648;
        return seed / 2147483648;
    };
    const color = new THREE.Color();
    for (let i = 0; i < count; i++) {
        const hue = 0.06 + 0.09 * rand();
        const sat = 0.1 + 0.22 * rand();
        const light = 0.16 + 0.28 * rand();
        color.setHSL(hue, sat, light);
        mesh.setColorAt(i, color);
        state.tumble.push({
            tilt: rand() * Math.PI,
            tilt2: rand() * Math.PI,
            speed: (0.15 + 0.5 * rand()) * (rand() > 0.5 ? 1 : -1),
            angle: rand() * Math.PI * 2,
        });
        dummy.position.set(0, 0, 0);
        dummy.rotation.set(0, 0, 0);
        dummy.scale.setScalar(1);
        dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);
    }
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.instanceMatrix.needsUpdate = true;

    scene.add(mesh);
    state.asteroidMesh = mesh;
    state.asteroidCount = count;
}

// ---------------------------------------------------------------------------
// Scene assembly (server-driven: the state payload owns the body list)
// ---------------------------------------------------------------------------
function buildScene(data) {
    initRenderer(getElement('canvas-container'));

    buildSun();

    for (const [name, spec] of Object.entries(data.planets ?? {})) {
        buildPlanet(name, spec);
    }

    for (const [parentName, moons] of Object.entries(data.moons ?? {})) {
        if (!data.planets?.[parentName]) continue;
        for (const [moonName, spec] of Object.entries(moons ?? {})) {
            buildMoon(parentName, moonName, spec);
        }
    }

    const asteroids = data.asteroids;
    if (asteroids && asteroids.count > 0) {
        buildAsteroidsMesh(asteroids.count);
    }

    // Textures load in the background; the scene paints immediately.
    loadTexturesInBackground(gatherTextureFiles(data));
}

// ---------------------------------------------------------------------------
// State application
// ---------------------------------------------------------------------------
function applyState(data) {
    state.latest = data;

    const simTimeEl = getElement('sim-time');
    if (simTimeEl && typeof data.sim_time === 'number') {
        simTimeEl.textContent = data.sim_time.toFixed(2);
    }

    const pausedBtn = getElement('play-pause');
    if (pausedBtn && typeof data.paused === 'boolean') {
        pausedBtn.textContent = data.paused ? 'Resume' : 'Pause';
    }

    const speedSlider = getElement('speed-slider');
    if (speedSlider && typeof data.speed === 'number' && document.activeElement !== speedSlider) {
        speedSlider.value = String(data.speed);
    }

    for (const [name, body] of state.planets) {
        const planetState = data.planets?.[name];
        if (!planetState) continue;
        const pos = planetState.position;
        if (Array.isArray(pos) && pos.length >= 3) body.mesh.position.set(pos[0], pos[1] ?? 0, pos[2]);
        if (typeof planetState.angle === 'number') body.mesh.rotation.y = planetState.angle;
    }

    for (const [key, body] of state.moons) {
        const [parentName, moonName] = key.split('/');
        const moonState = data.moons?.[parentName]?.[moonName];
        if (!moonState) continue;
        const pos = moonState.position;
        if (Array.isArray(pos) && pos.length >= 3) body.mesh.position.set(pos[0], pos[1] ?? 0, pos[2]);
    }
}

function setStatus(message) {
    const statusEl = getElement('status');
    if (!statusEl) return;
    if (message) {
        statusEl.textContent = message;
        statusEl.style.display = 'block';
    } else {
        statusEl.style.display = 'none';
    }
}

function showLoading(message) {
    const loadingEl = getElement('loading');
    if (loadingEl) {
        loadingEl.textContent = message;
        loadingEl.style.display = 'block';
    }
}

function hideLoading() {
    const loadingEl = getElement('loading');
    if (loadingEl) loadingEl.style.display = 'none';
}

function updateTrackingLabel() {
    const trackingEl = getElement('tracking');
    if (trackingEl && state.follow) {
        trackingEl.textContent = state.follow.name;
    } else if (trackingEl) {
        trackingEl.textContent = 'none';
    }
}

async function pollOnce() {
    try {
        const response = await fetch(STATE_URL);
        if (!response.ok) throw new Error(`state request failed (${response.status})`);
        const data = await response.json();

        if (!state.builtOnce) {
            buildScene(data);
            wireControls();
            wireCameraControls();
            state.builtOnce = true;
            hideLoading();
        }

        applyState(data);
        setStatus(null);
    } catch (error) {
        console.warn('State poll failed:', error.message || error);
        setStatus('Server offline — retrying…');
    }
}

// ---------------------------------------------------------------------------
// Camera behaviour
// ---------------------------------------------------------------------------
function pointerNDC(pos) {
    const rect = renderer.domElement.getBoundingClientRect();
    return {
        x: ((pos.clientX - rect.left) / rect.width) * 2 - 1,
        y: -((pos.clientY - rect.top) / rect.height) * 2 + 1,
    };
}

function allPickMeshes() {
    const meshes = [];
    if (state.sun) meshes.push(state.sun);
    for (const planet of state.planets.values()) meshes.push(planet.mesh);
    for (const moon of state.moons.values()) meshes.push(moon.mesh);
    return meshes;
}

function pickBody(event) {
    const ndc = pointerNDC(event);
    raycaster.setFromCamera(new THREE.Vector2(ndc.x, ndc.y), camera);
    const hits = raycaster.intersectObjects(allPickMeshes(), false);
    if (!hits.length) return null;
    return hits[0].object.userData.body ?? null;
}

function pickWorldPoint(pos) {
    const ndc = pointerNDC(pos);
    raycaster.setFromCamera(new THREE.Vector2(ndc.x, ndc.y), camera);
    const meshes = [...allPickMeshes()];
    if (state.asteroidMesh) meshes.push(state.asteroidMesh);
    const hits = raycaster.intersectObjects(meshes, false);
    if (hits.length) {
        // Zoom toward the hit surface point; keeps the view centered on the
        // body under the cursor as it moves.
        const hit = hits[0];
        let radius = null;
        if (hit.object === state.asteroidMesh && hit.instanceId !== undefined) {
            const m = new THREE.Matrix4();
            state.asteroidMesh.getMatrixAt(hit.instanceId, m);
            const p = new THREE.Vector3();
            const q = new THREE.Quaternion();
            const sc = new THREE.Vector3();
            m.decompose(p, q, sc);
            radius = sc.x;
        } else {
            const body = hit.object.userData.body;
            radius = body?.radius ?? null;
        }
        return { point: hit.point.clone(), radius };
    }
    // Empty sky: fall back to the ecliptic plane under the cursor. Not every
    // ray intersects the plane (e.g. skyward rays) — in that case no target.
    const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    const point = new THREE.Vector3();
    if (!raycaster.ray.intersectPlane(plane, point)) return null;
    // Bound the fallback to the outermost orbit so horizon-ray intersections
    // stay a finite, sane distance from the system.
    const radius = point.length();
    if (radius > MAX_ZOOM_TARGET_RADIUS) point.setLength(MAX_ZOOM_TARGET_RADIUS);
    return { point, radius: null };
}

function focusRadiusFor(body) {
    return body ? body.radius : DEFAULT_FOCUS_RADIUS;
}

function updateZoomTarget(dt, now) {
    if (state.follow || state.tween || !state.pointerPos) return;
    if (now - state.lastWheelEventAt > CURSOR_TRACK_ACTIVE_MS) {
        state.desiredTarget = null;
        state.desiredZoomRadius = null;
        return;
    }
    const result = pickWorldPoint(state.pointerPos);
    state.desiredTarget = result?.point ?? null;
    state.desiredZoomRadius = result?.radius ?? null;
    if (!result) return;
    const t = 1 - Math.exp(-ZOOM_TARGET_LERP_RATE * dt);
    controls.target.lerp(state.desiredTarget, t);
}

function updateFocusCamera() {
    const body = state.follow || state.hovered;
    if (body) {
        const radius = focusRadiusFor(body);
        controls.minDistance = Math.max(radius * 1.35, 200);
        camera.near = Math.max(radius * 0.05, 0.5);
    } else if (state.desiredTarget) {
        // Cursor-tracking a world point (e.g. the asteroid belt): allow a tight close-up.
        if (state.desiredZoomRadius) {
            controls.minDistance = Math.max(state.desiredZoomRadius * 1.35, 200);
            camera.near = Math.max(state.desiredZoomRadius * 0.05, 0.5);
        } else {
            controls.minDistance = 200;
            camera.near = 10;
        }
    } else {
        const radius = DEFAULT_FOCUS_RADIUS;
        controls.minDistance = Math.max(radius * 1.35, 200);
        camera.near = Math.max(radius * 0.05, 0.5);
    }
    camera.updateProjectionMatrix();
}

function clearFollowTracking() {
    state.follow = null;
    state.desiredTarget = null;
    state.desiredZoomRadius = null;
    state.lastWheelEventAt = 0;
    updateTrackingLabel();
}

function setFollow(body) {
    state.follow = body;
    state.desiredTarget = null;
    state.desiredZoomRadius = null;
    state.lastWheelEventAt = 0;
    if (!body) {
        updateTrackingLabel();
        return;
    }
    // Ease the camera toward the body, preserving the view direction.
    const targetPos = body.getPosition();
    const offset = camera.position.clone().sub(controls.target);
    state.tween = {
        start: performance.now(),
        duration: FOLLOW_TWEEN_DURATION,
        fromPos: camera.position.clone(),
        toPos: targetPos.clone().add(offset),
        fromTarget: controls.target.clone(),
        toTarget: targetPos.clone(),
    };
    state.lastFollowPos.copy(targetPos);
    controls.enabled = false;
    updateTrackingLabel();
}

function cancelTween() {
    if (state.tween) {
        state.tween = null;
        if (controls.enabled === false) controls.enabled = true;
    }
}

function startResetViewTween() {
    const fromPos = camera.position.clone();
    const fromTarget = controls.target.clone();
    state.tween = {
        start: performance.now(),
        duration: RESET_TWEEN_DURATION,
        fromPos,
        toPos: defaultCameraPosition(),
        fromTarget,
        toTarget: DEFAULT_CAMERA.target.clone(),
    };
    controls.enabled = false;
    state.follow = null;
    state.hovered = null;
    state.desiredTarget = null;
    state.desiredZoomRadius = null;
    state.lastWheelEventAt = 0;
    updateTrackingLabel();
}

function updateTween(now) {
    if (!state.tween) return;
    const t = (now - state.tween.start) / (state.tween.duration * 1000);
    if (t >= 1) {
        camera.position.copy(state.tween.toPos);
        controls.target.copy(state.tween.toTarget);
        state.tween = null;
        controls.enabled = true;
        if (state.follow) state.lastFollowPos.copy(state.follow.getPosition());
        return;
    }
    const ease = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    camera.position.lerpVectors(state.tween.fromPos, state.tween.toPos, ease);
    controls.target.lerpVectors(state.tween.fromTarget, state.tween.toTarget, ease);
    controls.update();
}

function updateFollow() {
    if (!state.follow) return;
    const pos = state.follow.getPosition();
    const delta = pos.clone().sub(state.lastFollowPos);
    if (delta.lengthSq() > 0) {
        camera.position.add(delta);
        controls.target.add(delta);
    }
    state.lastFollowPos.copy(pos);
}

function wireCameraControls() {
    const dom = renderer.domElement;

    // Scrolling cancels any in-flight camera tween; OrbitControls zooms the
    // camera toward the point under the cursor (handled in updateZoomTarget).
    dom.addEventListener('wheel', (event) => {
        cancelTween();
        state.pointerPos = { clientX: event.clientX, clientY: event.clientY };
        state.lastWheelEventAt = performance.now();
    }, { passive: true });

    let pointerStart = null;
    dom.addEventListener('pointerdown', (event) => {
        pointerStart = { x: event.clientX, y: event.clientY };
        cancelTween();
        clearFollowTracking();
    });
    dom.addEventListener('pointerup', (event) => {
        if (!pointerStart) return;
        const dx = event.clientX - pointerStart.x;
        const dy = event.clientY - pointerStart.y;
        pointerStart = null;
        if (Math.hypot(dx, dy) > CLICK_TOLERANCE_PX) return;
        const body = pickBody(event);
        setFollow(body || null);
    });

    let lastHover = 0;
    dom.addEventListener('pointermove', (event) => {
        state.pointerPos = { clientX: event.clientX, clientY: event.clientY };
        const now = performance.now();
        if (now - lastHover < HOVER_THROTTLE_MS) return;
        lastHover = now;
        state.hovered = pickBody(event);
        dom.style.cursor = state.hovered ? 'pointer' : 'grab';
    });

    window.addEventListener('keydown', (event) => {
        if (event.key === 'r' || event.key === 'R') startResetViewTween();
    });
}

// ---------------------------------------------------------------------------
// Asteroid instances
// ---------------------------------------------------------------------------
function updateAsteroids(dt) {
    const mesh = state.asteroidMesh;
    const latest = state.latest;
    if (!mesh || !latest?.asteroids) return;
    const positions = latest.asteroids.positions;
    const sizes = latest.asteroids.sizes;
    if (!positions || positions.length < 3 * mesh.count) return;

    for (let i = 0; i < mesh.count; i++) {
        const idx = 3 * i;
        const scale = Math.max(1, (sizes[i] ?? 100) * ASTEROID_VISUAL_SCALE);
        const tumble = state.tumble[i];
        if (!tumble) continue;
        tumble.angle += tumble.speed * dt;

        dummy.position.set(positions[idx], positions[idx + 1] ?? 0, positions[idx + 2]);
        dummy.rotation.set(tumble.tilt + tumble.angle, tumble.tilt2, 0);
        dummy.scale.setScalar(scale);
        dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);
    }
    mesh.instanceMatrix.needsUpdate = true;
}

// ---------------------------------------------------------------------------
// FPS + animation loop
// ---------------------------------------------------------------------------
let frameCount = 0;
let lastFpsTime = performance.now();

function updateFPS(now) {
    frameCount++;
    if (now - lastFpsTime >= 1000) {
        const fps = Math.round((frameCount * 1000) / (now - lastFpsTime));
        const fpsEl = getElement('fps');
        const badge = getElement('fps-counter');
        if (fpsEl) fpsEl.textContent = fps;
        if (badge) badge.textContent = `FPS: ${fps}`;
        frameCount = 0;
        lastFpsTime = now;
    }
}

let lastStatePoll = 0;

function animate() {
    requestAnimationFrame(animate);

    if (!state.builtOnce) {
        // Boot phase: keep polling until the server answers.
        const now = performance.now();
        if (now - lastStatePoll >= STATE_POLL_INTERVAL_MS) {
            lastStatePoll = now;
            pollOnce();
        }
        return;
    }

    const dt = Math.min(clock.getDelta(), 0.1);
    const now = performance.now();

    if (now - lastStatePoll >= STATE_POLL_INTERVAL_MS) {
        lastStatePoll = now;
        pollOnce();
    }

    updateFollow();
    updateTween(now);
    updateZoomTarget(dt, now);
    updateAsteroids(dt);
    updateFocusCamera();

    controls.update();
    renderer.render(scene, camera);
    updateFPS(now);
}

// ---------------------------------------------------------------------------
// Control wiring (buttons + server actions)
// ---------------------------------------------------------------------------
function wireControls() {
    getElement('play-pause')?.addEventListener('click', async () => {
        const btn = getElement('play-pause');
        const paused = btn?.textContent === 'Pause';
        if (btn) btn.textContent = paused ? 'Resume' : 'Pause';
        await postControl(paused ? '/solar-system/pause' : '/solar-system/resume');
    });

    getElement('reset')?.addEventListener('click', () => {
        postControl('/solar-system/reset');
    });

    getElement('reset-view')?.addEventListener('click', () => {
        startResetViewTween();
    });

    getElement('speed-slider')?.addEventListener('input', (event) => {
        const speed = parseFloat(event.target.value);
        if (Number.isFinite(speed)) postControl('/solar-system/speed', { speed });
    });

    window.addEventListener('resize', () => {
        if (!camera || !renderer) return;
        camera.aspect = window.innerWidth / window.innerHeight;
        camera.updateProjectionMatrix();
        renderer.setSize(window.innerWidth, window.innerHeight);
    });
}

async function postControl(url, body) {
    try {
        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        if (!response.ok) console.warn(`Control request failed: ${url} (${response.status})`);
    } catch (error) {
        console.warn(`Control request failed: ${url}`, error.message || error);
    }
}

// Read-only observability handle for debugging and E2E assertions.
window.__solar = {
    get camera() { return camera; },
    get controls() { return controls; },
    get follow() { return state.follow?.name ?? null; },
    get hovered() { return state.hovered?.name ?? null; },
    get builtOnce() { return state.builtOnce; },
    get asteroidMesh() { return state.asteroidMesh; },
    get desiredTarget() { return state.desiredTarget ? { x: state.desiredTarget.x, y: state.desiredTarget.y, z: state.desiredTarget.z } : null; },
    get desiredZoomRadius() { return state.desiredZoomRadius; },
    get pointerPos() { return state.pointerPos; },
    get lastWheelEventAt() { return state.lastWheelEventAt; },
    get project() { return (x, y, z) => {
        const v = new THREE.Vector3(x, y, z);
        v.project(camera);
        const rect = renderer.domElement.getBoundingClientRect();
        return { x: (v.x + 1) / 2 * rect.width, y: (1 - v.y) / 2 * rect.height };
    }; },
};

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
showLoading('Loading scene…');
animate();
