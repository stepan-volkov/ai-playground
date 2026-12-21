import * as THREE from 'https://unpkg.com/three@0.160.0/build/three.module.js';

// Server state endpoint (server is authoritative for simulation state)
const STATE_URL = '/solar-system/state';
const ASSETS_URL = '/assets';

// Camera: orbits a top-down view of the whole system. BASE is the
// distance at zoom = 1.
const BASE_CAMERA_DISTANCE = 5e9;
const MIN_ZOOM = 0.1;
const MAX_ZOOM = 5;
const STATE_POLL_INTERVAL_MS = 100;

// FPS counter
let frameCount = 0;
let lastFpsTime = performance.now();
let fps = 0;

function updateFPS() {
    frameCount++;
    const currentTime = performance.now();
    if (currentTime - lastFpsTime >= 1000) {
        fps = Math.round(frameCount * 1000 / (currentTime - lastFpsTime));
        const fpsEl = document.getElementById('fps');
        const fpsBadge = document.getElementById('fps-counter');
        if (fpsEl) fpsEl.textContent = fps;
        if (fpsBadge) fpsBadge.textContent = `FPS: ${fps}`;
        frameCount = 0;
        lastFpsTime = currentTime;
    }
}

function getElement(id) {
    return document.getElementById(id);
}

// Load textures from the shared server
async function loadTextures() {
    const textureNames = [
        'sun.png',
        'planet_mercury.png', 'planet_venus.png', 'planet_earth.png', 'planet_mars.png',
        'planet_jupiter.png', 'planet_saturn.png', 'planet_uranus.png', 'planet_neptune.png',
        'moon_moon.png', 'moon_phobos.png', 'moon_deimos.png', 'moon_io.png', 'moon_europa.png',
        'moon_ganymede.png', 'moon_callisto.png', 'moon_titan.png', 'moon_miranda.png',
        'moon_ariel.png', 'moon_umbriel.png', 'moon_titania.png', 'moon_obelia.png',
        'moon_trisaga.png', 'moon_proteus.png', 'moon_nereid.png',
        'saturn_ring.png'
    ];

    const results = await Promise.all(textureNames.map(async (name) => {
        try {
            const response = await fetch(`${ASSETS_URL}/${name}`);
            if (!response.ok) {
                console.error(`Failed to load texture: ${name} (status: ${response.status})`);
                return null;
            }
            const blob = await response.blob();
            return { name, blob };
        } catch (error) {
            console.error(`Error loading texture ${name}:`, error);
            return null;
        }
    }));

    const failed = textureNames.filter((name, i) => !results[i] || !results[i].blob);
    if (failed.length > 0) {
        console.error(`Failed to load ${failed.length} textures: ${failed.join(', ')}`);
    }
    return results.filter(r => r && r.blob);
}

// Create one THREE.Texture per loaded blob (missing blobs are skipped)
function createTextureLoader(textures) {
    const loader = new THREE.TextureLoader();
    const result = {};
    textures.forEach(({ name, blob }) => {
        if (!blob) return;
        result[name] = loader.load(URL.createObjectURL(blob));
    });
    return result;
}

// Create celestial body (a textured sphere; saturn additionally gets a ring)
function createCelestialBody(name, radius, texture, x = 0, y = 0, z = 0, hasRings = false, ringTexture = null) {
    const geometry = new THREE.SphereGeometry(radius, 64, 64);
    const material = new THREE.MeshStandardMaterial({
        map: texture || null,
        roughness: 0.8,
        metalness: 0.2
    });

    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(x, y, z);

    if (hasRings) {
        const ringGeometry = new THREE.RingGeometry(70000, 140000, 128);
        const ringMaterial = new THREE.MeshStandardMaterial({
            map: ringTexture || texture || null,
            transparent: true,
            opacity: 0.8,
            side: THREE.DoubleSide
        });
        const ring = new THREE.Mesh(ringGeometry, ringMaterial);
        ring.rotation.x = Math.PI / 2;
        mesh.add(ring);
    }

    return mesh;
}

// Soft radial-gradient sprite shared by all glow dots (tinted per-material)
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

// Visible dot for celestial bodies (renders at a constant pixel size)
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
        blending: THREE.AdditiveBlending
    });
    return new THREE.Points(geometry, material);
}

// Background starfield (pure presentation; no simulation data)
function createStarfield(count = 900, radius = 4e10) {
    const positions = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
        const theta = Math.random() * Math.PI * 2;
        const phi = Math.acos(2 * Math.random() - 1);
        const r = radius * (0.35 + Math.random() * 0.65);
        // Keep stars below the orbit plane so they sit behind the scene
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
        blending: THREE.AdditiveBlending
    });
    return new THREE.Points(geometry, material);
}

// Faint orbit ring laid in the x-z plane (pure presentation)
function makeOrbitRing(radius, color = 0x3d4a6b, opacity = 0.35) {
    const segments = 128;
    const points = [];
    for (let i = 0; i < segments; i++) {
        const angle = (i / segments) * Math.PI * 2;
        points.push(new THREE.Vector3(Math.cos(angle) * radius, 0, Math.sin(angle) * radius));
    }
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    const material = new THREE.LineBasicMaterial({ color, transparent: true, opacity });
    return new THREE.LineLoop(geometry, material);
}

// Main initialization
async function init() {
    const container = getElement('canvas-container');
    const loadingEl = getElement('loading');

    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(window.innerWidth, window.innerHeight);
    container.appendChild(renderer.domElement);

    // Load textures
    const textures = await loadTextures();
    const textureObjects = createTextureLoader(textures);

    // Create scene
    const scene = new THREE.Scene();
    scene.add(createStarfield());

    // Add camera (top-down view of the x-z orbit plane)
    let zoom = parseFloat(getElement('zoom-slider')?.value ?? '1') || 1;
    zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));

    const camera = new THREE.PerspectiveCamera(
        60,
        window.innerWidth / window.innerHeight,
        100,
        5e11
    );
    camera.up.set(0, 0, -1);
    camera.position.set(0, BASE_CAMERA_DISTANCE * zoom, 0);
    camera.lookAt(0, 0, 0);

    // Add lights
    const ambientLight = new THREE.AmbientLight(0x333333);
    scene.add(ambientLight);

    const sunLight = new THREE.PointLight(0xffffff, 2, 0, 0);
    sunLight.position.set(0, 0, 0);
    scene.add(sunLight);

    // Create celestial bodies
    const bodies = {};
    const planetTextures = {
        'sun': textureObjects['sun.png'],
        'mercury': textureObjects['planet_mercury.png'],
        'venus': textureObjects['planet_venus.png'],
        'earth': textureObjects['planet_earth.png'],
        'mars': textureObjects['planet_mars.png'],
        'jupiter': textureObjects['planet_jupiter.png'],
        'saturn': textureObjects['planet_saturn.png'],
        'uranus': textureObjects['planet_uranus.png'],
        'neptune': textureObjects['planet_neptune.png']
    };

    const moonTextures = {
        'moon': textureObjects['moon_moon.png'],
        'phobos': textureObjects['moon_phobos.png'],
        'deimos': textureObjects['moon_deimos.png'],
        'io': textureObjects['moon_io.png'],
        'europa': textureObjects['moon_europa.png'],
        'ganymede': textureObjects['moon_ganymede.png'],
        'callisto': textureObjects['moon_callisto.png'],
        'titan': textureObjects['moon_titan.png'],
        'miranda': textureObjects['moon_miranda.png'],
        'ariel': textureObjects['moon_ariel.png'],
        'umbriel': textureObjects['moon_umbriel.png'],
        'titania': textureObjects['moon_titania.png'],
        'obelia': textureObjects['moon_obelia.png'],
        'trisaga': textureObjects['moon_trisaga.png'],
        'proteus': textureObjects['moon_proteus.png'],
        'nereid': textureObjects['moon_nereid.png']
    };

    const ringTexture = textureObjects['saturn_ring.png'];

    // Create Sun
    const sunRadius = 696000;
    const sun = createCelestialBody('sun', sunRadius, planetTextures['sun']);
    sun.material.emissive = new THREE.Color('#FCD34D');
    sun.material.emissiveIntensity = 0.9;
    const sunGlow = makeGlowDot(0xFFE9B3, 32, 0.9);
    sun.userData.glow = sunGlow;
    sun.add(sunGlow);
    scene.add(sun);
    bodies.sun = { mesh: sun, radius: sunRadius, distance: 0, velocity: 0, moons: {} };

    // Create planets
    const planetData = {
        'mercury': { radius: 2440, distance: 57.9e6, velocity: 47.4 },
        'venus': { radius: 6052, distance: 108.2e6, velocity: 35.0 },
        'earth': { radius: 6371, distance: 149.6e6, velocity: 29.8 },
        'mars': { radius: 3390, distance: 227.9e6, velocity: 24.1 },
        'jupiter': { radius: 69911, distance: 778.6e6, velocity: 13.1 },
        'saturn': { radius: 58232, distance: 1433.5e6, velocity: 9.7, hasRings: true },
        'uranus': { radius: 25362, distance: 2872.5e6, velocity: 6.8 },
        'neptune': { radius: 24622, distance: 4495.1e6, velocity: 5.4 }
    };

    const planetSizePx = {
        'mercury': 8, 'venus': 9, 'earth': 9, 'mars': 7,
        'jupiter': 13, 'saturn': 12, 'uranus': 10, 'neptune': 10
    };
    const planetColors = {
        'mercury': '#A5A5A5', 'venus': '#E3BB76', 'earth': '#6B93D6', 'mars': '#C1440E',
        'jupiter': '#D8CA9D', 'saturn': '#F4D03F', 'uranus': '#7FFFD4', 'neptune': '#4169E1'
    };

    for (const [name, data] of Object.entries(planetData)) {
        const texture = planetTextures[name];
        const mesh = createCelestialBody(
            name, data.radius, texture, 0, 0, 0,
            Boolean(data.hasRings), ringTexture
        );
        const glow = makeGlowDot(new THREE.Color(planetColors[name]), planetSizePx[name]);
        mesh.userData.glow = glow;
        mesh.add(glow);
        scene.add(makeOrbitRing(data.distance));
        scene.add(mesh);
        bodies[name] = {
            mesh, radius: data.radius, distance: data.distance,
            velocity: data.velocity, moons: {}
        };
    }

    // Create moons
    const moonData = {
        'earth': { moon: { radius: 1737, distance: 384400, velocity: 1.02 } },
        'mars': {
            phobos: { radius: 11, distance: 9376, velocity: 2.14 },
            deimos: { radius: 6, distance: 23463, velocity: 1.77 }
        },
        'jupiter': {
            io: { radius: 1821, distance: 421700, velocity: 10.5 },
            europa: { radius: 1560, distance: 671034, velocity: 8.3 },
            ganymede: { radius: 2634, distance: 1070412, velocity: 7.1 },
            callisto: { radius: 2410, distance: 1882709, velocity: 6.2 }
        },
        'saturn': { titan: { radius: 2575, distance: 1221870, velocity: 5.6 } },
        'uranus': {
            miranda: { radius: 235, distance: 129120, velocity: 10.5 },
            ariel: { radius: 578, distance: 191032, velocity: 9.1 },
            umbriel: { radius: 584, distance: 266300, velocity: 8.5 },
            titania: { radius: 788, distance: 436000, velocity: 7.6 },
            obelia: { radius: 584, distance: 583520, velocity: 6.8 }
        },
        'neptune': {
            trisaga: { radius: 320, distance: 354990, velocity: 8.7 },
            proteus: { radius: 420, distance: 500090, velocity: 7.5 },
            nereid: { radius: 170, distance: 5010000, velocity: 4.5 }
        }
    };

    for (const [planetName, moons] of Object.entries(moonData)) {
        const planetBody = bodies[planetName];
        if (!planetBody) {
            console.warn(`Planet ${planetName} not found in bodies. Available:`, Object.keys(bodies));
            continue;
        }

        for (const [moonName, moonSpec] of Object.entries(moons)) {
            const texture = moonTextures[moonName];
            if (!texture) {
                console.error(`Texture not found for ${planetName}_${moonName}`);
            }
            try {
                const mesh = createCelestialBody(
                    moonName, moonSpec.radius, texture || null, 0, 0, 0
                );
                const glow = makeGlowDot(0xE8E8E8, 6, 0.8);
                mesh.userData.glow = glow;
                mesh.add(glow);
                planetBody.moons[moonName] = {
                    mesh,
                    radius: moonSpec.radius,
                    distance: moonSpec.distance,
                    velocity: moonSpec.velocity
                };
                scene.add(mesh);
            } catch (error) {
                console.error(`Error creating moon ${planetName}_${moonName}:`, error);
            }
        }
    }

    // Apply server-reported state to the scene
    function applyState(data) {
        if (!data) return;
        if (typeof data.sim_time === 'number') {
            const el = getElement('sim-time');
            if (el) el.textContent = data.sim_time.toFixed(2);
        }
        if (typeof data.paused === 'boolean') {
            const btn = getElement('play-pause');
            if (btn) btn.textContent = data.paused ? 'Resume' : 'Pause';
        }
        if (typeof data.speed === 'number') {
            const speedSlider = getElement('speed-slider');
            if (speedSlider && document.activeElement !== speedSlider) {
                speedSlider.value = String(data.speed);
            }
        }

        // Position planets from the server (single fetch per poll)
        for (const [name, body] of Object.entries(bodies)) {
            if (!body.mesh || name === 'sun') continue;
            const planetState = data.planets?.[name];
            if (!planetState) continue;
            const pos = planetState.position;
            if (Array.isArray(pos) && pos.length >= 3) {
                body.mesh.position.set(pos[0], pos[1] ?? 0, pos[2]);
            }
            if (typeof planetState.angle === 'number') {
                body.mesh.rotation.y = planetState.angle;
            }
        }

        // Position moons (server reports absolute positions relative to the barycenter)
        for (const [planetName, body] of Object.entries(bodies)) {
            const planetMoons = data.moons?.[planetName];
            if (!planetMoons) continue;
            for (const [moonName, moon] of Object.entries(body.moons)) {
                const moonState = planetMoons[moonName];
                if (!moonState) continue;
                const pos = moonState.position;
                if (Array.isArray(pos) && pos.length >= 3) {
                    moon.mesh.position.set(pos[0], pos[1] ?? 0, pos[2]);
                }
            }
        }
    }

    // Server control actions (fire and forget with error logging)
    async function postControl(url, body) {
        try {
            const response = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: body === undefined ? undefined : JSON.stringify(body)
            });
            if (!response.ok) {
                console.error(`Control request failed: ${url} (status: ${response.status})`);
            }
        } catch (error) {
            console.error(`Control request failed: ${url}`, error);
        }
    }

    // Event listeners (controls)
    getElement('play-pause')?.addEventListener('click', () => {
        const btn = getElement('play-pause');
        if (btn?.textContent === 'Pause') {
            btn.textContent = 'Resume';
            postControl('/solar-system/pause');
        } else {
            btn.textContent = 'Pause';
            postControl('/solar-system/resume');
        }
    });

    getElement('reset')?.addEventListener('click', () => {
        postControl('/solar-system/reset');
    });

    getElement('speed-slider')?.addEventListener('input', (e) => {
        postControl('/solar-system/speed', { speed: parseFloat(e.target.value) });
    });

    getElement('zoom-slider')?.addEventListener('input', (e) => {
        const zoom = parseFloat(e.target.value);
        if (Number.isFinite(zoom)) {
            camera.position.set(0, BASE_CAMERA_DISTANCE * zoom, 0);
        }
    });

    window.addEventListener('resize', () => {
        camera.aspect = window.innerWidth / window.innerHeight;
        camera.updateProjectionMatrix();
        renderer.setSize(window.innerWidth, window.innerHeight);
    });

    // Animation loop
    let lastStatePoll = 0;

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

    async function animate() {
        requestAnimationFrame(() => animate().catch(err => console.error('Animation loop error:', err)));
        updateFPS();

        const now = performance.now();
        if (now - lastStatePoll >= STATE_POLL_INTERVAL_MS) {
            lastStatePoll = now;
            try {
                const response = await fetch(STATE_URL);
                if (response.ok) {
                    const data = await response.json();
                    applyState(data);
                    setStatus(null);
                } else {
                    console.error(`Failed to fetch state: ${response.status}`);
                    setStatus('Server offline — retrying…');
                }
            } catch (error) {
                console.error('Error fetching state:', error);
                setStatus('Server offline — retrying…');
            }
        }

        renderer.render(scene, camera);
    }

    animate().catch(error => console.error('Animation loop failed:', error));

    // Hide the loading overlay once the scene is running; the sim-time shows
    // plain "…" until the first state poll arrives.
    if (loadingEl) loadingEl.style.display = 'none';
}

// Start the simulation
init().catch(error => {
    console.error('Failed to initialize:', error);
    const loadingEl = document.getElementById('loading');
    if (loadingEl) {
        loadingEl.textContent = 'Failed to load the simulation. See console for details.';
        loadingEl.style.display = 'flex';
        loadingEl.style.color = '#f66';
    }
});
