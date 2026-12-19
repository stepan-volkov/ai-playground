// Simple Three.js viewer using the stubbed library
const canvas = document.getElementById('scene');
const renderer = new THREE.WebGLRenderer({canvas: canvas});
renderer.setSize(canvas.width, canvas.height);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(75, canvas.width / canvas.height, 0.1, 1000);
camera.position.set(0, 0, 200);

// Add light
const light = new THREE.PointLight(0xffffff, 1);
light.position.set(0, 0, 0);
scene.add(light);

// Simple cube to represent Sun
const geometry = new THREE.BoxGeometry(10, 10, 10);
const material = new THREE.MeshBasicMaterial({color: 0xffff00});
const sun = new THREE.Mesh(geometry, material);
sun.position.set(0, 0, 0);
scene.add(sun);

const controls = new OrbitControls(camera, canvas);

function animate() {
    requestAnimationFrame(animate);
    renderer.render(scene, camera);
    controls.update();
}
animate();
