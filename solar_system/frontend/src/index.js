import * as THREE from 'three';

// Server state endpoint
const STATE_URL = '/solar-system/state';
const ASSETS_URL = '/assets';

// FPS counter
let frameCount = 0;
let lastFpsTime = performance.now();
let fps = 0;

// Update FPS
function updateFPS() {
    frameCount++;
    const currentTime = performance.now();
    if (currentTime - lastFpsTime >= 1000) {
        fps = Math.round(frameCount * 1000 / (currentTime - lastFpsTime));
        document.getElementById('fps').textContent = fps;
        document.getElementById('fps-counter').textContent = `FPS: ${fps}`;
        frameCount = 0;
        lastFpsTime = currentTime;
    }
}

// Load textures from server
async function loadTextures() {
    const textureNames = [
        'sun.png',
        'planet_mercury.png',
        'planet_venus.png',
        'planet_earth.png',
        'planet_mars.png',
        'planet_jupiter.png',
        'planet_saturn.png',
        'planet_uranus.png',
        'planet_neptune.png',
        'moon_mercury.png',
        'moon_venus.png',
        'moon_earth_moon.png',
        'moon_mars_phobos.png',
        'moon_mars_deimos.png',
        'moon_jupiter_io.png',
        'moon_jupiter_europa.png',
        'moon_jupiter_ganymede.png',
        'moon_jupiter_callisto.png',
        'moon_saturn_titan.png',
        'moon_uranus_miranda.png',
        'moon_uranus_ariel.png',
        'moon_uranus_umbriel.png',
        'moon_uranus_titania.png',
        'moon_uranus_obelia.png',
        'moon_neptune_trisaga.png',
        'moon_neptune_proteus.png',
        'moon_neptune_nereid.png',
        'saturn_ring.png'
    ];
    
    const promises = textureNames.map(async (name) => {
        try {
            const response = await fetch(`${ASSETS_URL}/${name}`);
            if (response.ok) {
                const blob = await response.blob();
                return { name, blob };
            }
            console.error(`Failed to load texture: ${name}`);
            return null;
        } catch (error) {
            console.error(`Error loading texture ${name}:`, error);
            return null;
        }
    });
    
    return await Promise.all(promises);
}

// Create texture loader
function createTextureLoader(textures) {
    const loader = new THREE.TextureLoader();
    const result = {};
    
    textures.forEach(({ name, blob }) => {
        if (blob) {
            const texture = loader.load();
            texture.image = new Image();
            texture.image.src = URL.createObjectURL(blob);
            texture.needsUpdate = true;
            result[name] = texture;
        }
    });
    
    return result;
}

// Create celestial body
function createCelestialBody(
    name,
    radius,
    texture,
    x = 0, y = 0, z = 0,
    hasRings = false
) {
    const geometry = new THREE.SphereGeometry(radius, 64, 64);
    const material = new THREE.MeshStandardMaterial({
        map: texture,
        roughness: 0.8,
        metalness: 0.2
    });
    
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(x, y, z);
    
    // Add rings if needed
    if (hasRings) {
        const ringGeometry = new THREE.RingGeometry(70000, 140000, 128);
        const ringMaterial = new THREE.MeshStandardMaterial({
            map: texture,
            transparent: true,
            opacity: 0.8,
            side: THREE.DoubleSide
        });
        const ring = new THREE.Mesh(ringGeometry, ringMaterial);
        ring.rotation.x = Math.PI / 2;
        ring.position.set(x, y, z);
        mesh.add(ring);
    }
    
    return mesh;
}

// Main initialization
async function init() {
    const container = document.getElementById('canvas-container');
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(window.innerWidth, window.innerHeight);
    container.appendChild(renderer.domElement);
    
    // Load textures
    const textures = await loadTextures();
    const textureObjects = createTextureLoader(textures);
    
    // Create scene
    const scene = new THREE.Scene();
    
    // Add camera
    const camera = new THREE.PerspectiveCamera(
        60,
        window.innerWidth / window.innerHeight,
        1,
        100000000
    );
    camera.position.set(0, 0, 50000000);
    
    // Add lights
    const ambientLight = new THREE.AmbientLight(0x333333);
    scene.add(ambientLight);
    
    const sunLight = new THREE.PointLight(0xffffff, 2, 50000000);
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
        'moon': textureObjects['moon_earth_moon.png'],
        'phobos': textureObjects['moon_mars_phobos.png'],
        'deimos': textureObjects['moon_mars_deimos.png'],
        'io': textureObjects['moon_jupiter_io.png'],
        'europa': textureObjects['moon_jupiter_europa.png'],
        'ganymede': textureObjects['moon_jupiter_ganymede.png'],
        'callisto': textureObjects['moon_jupiter_callisto.png'],
        'titan': textureObjects['moon_saturn_titan.png'],
        'miranda': textureObjects['moon_uranus_miranda.png'],
        'ariel': textureObjects['moon_uranus_ariel.png'],
        'umbriel': textureObjects['moon_uranus_umbriel.png'],
        'titania': textureObjects['moon_uranus_titania.png'],
        'obelia': textureObjects['moon_uranus_obelia.png'],
        'trisaga': textureObjects['moon_neptune_trisaga.png'],
        'proteus': textureObjects['moon_neptune_proteus.png'],
        'nereid': textureObjects['moon_neptune_nereid.png']
    };
    
    // Create Sun
    const sunRadius = 696000;
    const sun = createCelestialBody('sun', sunRadius, planetTextures['sun']);
    scene.add(sun);
    bodies.sun = { mesh: sun, radius: sunRadius };
    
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
    
    for (const [name, data] of Object.entries(planetData)) {
        const texture = planetTextures[name];
        const mesh = createCelestialBody(name, data.radius, texture);
        scene.add(mesh);
        bodies[name] = { mesh, radius: data.radius, distance: data.distance, velocity: data.velocity };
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
        if (!bodies[planetName]) continue;
        
        for (const [moonName, moonData] of Object.entries(moons)) {
            const texture = moonTextures[`${planetName}_${moonName}`];
            const mesh = createCelestialBody(
                `${planetName}_${moonName}`,
                moonData.radius,
                texture,
                0, 0, 0
            );
            bodies[planetName].moonMesh = mesh;
            bodies[planetName].moons[moonName] = {
                mesh,
                radius: moonData.radius,
                distance: moonData.distance,
                velocity: moonData.velocity
            };
            scene.add(mesh);
        }
    }
    
    // Animation loop
    let lastTime = performance.now();
    let simTime = 0;
    let paused = false;
    let speed = 1;
    
    function animate() {
        requestAnimationFrame(animate);
        
        const currentTime = performance.now();
        const deltaTime = (currentTime - lastTime) / 1000;
        lastTime = currentTime;
        
        // Update FPS
        updateFPS();
        
        // Poll server state
        fetch(STATE_URL)
            .then(response => response.json())
            .then(data => {
                simTime = data.sim_time;
                document.getElementById('sim-time').textContent = simTime.toFixed(2);
                
                // Update planet positions
                for (const [name, body] of Object.entries(bodies)) {
                    if (body.mesh) {
                        const pos = data.planets[name]?.position || [0, 0, 0];
                        body.mesh.position.set(pos[0], pos[1], pos[2]);
                    }
                    
                    // Update moon positions
                    if (body.moonMesh) {
                        for (const [moonName, moon] of Object.entries(body.moons || {})) {
                            if (moon.mesh) {
                                const pos = data.moons[name]?.[moonName]?.position || [0, 0, 0];
                                moon.mesh.position.set(pos[0], pos[1], pos[2]);
                            }
                        }
                    }
                }
            })
            .catch(err => console.error('Failed to fetch state:', err));
        
        // Update camera zoom
        const zoom = parseFloat(document.getElementById('zoom-slider').value);
        camera.position.set(0, 0, 50000000 * zoom);
        
        // Render
        renderer.render(scene, camera);
    }
    
    animate();
    
    // Event listeners
    document.getElementById('play-pause').addEventListener('click', () => {
        paused = !paused;
        document.getElementById('play-pause').textContent = paused ? 'Play' : 'Pause';
    });
    
    document.getElementById('reset').addEventListener('click', () => {
        simTime = 0;
        document.getElementById('sim-time').textContent = '0.00';
    });
    
    document.getElementById('speed-slider').addEventListener('input', (e) => {
        speed = parseFloat(e.target.value);
    });
    
    document.getElementById('zoom-slider').addEventListener('input', (e) => {
        const zoom = parseFloat(e.target.value);
        camera.position.set(0, 0, 50000000 * zoom);
    });
    
    // Handle window resize
    window.addEventListener('resize', () => {
        camera.aspect = window.innerWidth / window.innerHeight;
        camera.updateProjectionMatrix();
        renderer.setSize(window.innerWidth, window.innerHeight);
    });
    
    document.getElementById('loading').style.display = 'none';
}

// Initialize on load
window.addEventListener('load', init);