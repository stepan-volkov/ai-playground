/**
 * CoreEngine: owns the Babylon Engine, Scene, lighting, shadows and the
 * ground raycast tile picker. Rendering context only — simulation state
 * lives server-side; the browser only displays what the engine reports.
 */

import {
  Engine, Scene, Color3, Color4, HemisphericLight, DirectionalLight,
  ShadowGenerator, MeshBuilder, Vector3, CubeTexture,
} from '@babylonjs/core';

export const GRID_SIZE = 64;
export const WORLD_HALF = GRID_SIZE / 2;

export const tileToWorldX = (tile) => tile + 0.5 - WORLD_HALF;
export const tileToWorldZ = (tile) => tile + 0.5 - WORLD_HALF;
export const worldToTileX = (worldX) => Math.floor(worldX + WORLD_HALF);
export const worldToTileZ = (worldZ) => Math.floor(worldZ + WORLD_HALF);

// The canonical pre-filtered environment (the same one Babylon ships for its
// default environment) so metallic/rough PBR materials pick up a plausible
// sky instead of looking flat. If the fetch fails the scene still renders
// with the authored lights — the PBR boost is best-effort, never blocking.
const ENVIRONMENT_URL = 'https://assets.babylonjs.com/core/environments/environmentSpecular.env';

export default class CoreEngine {
  /**
   * @param {HTMLCanvasElement} canvas
   */
  constructor(canvas) {
    this.canvas = canvas;
    // preserveDrawingBuffer + stencil + antialias + adaptToDeviceRatio make
    // Retina/iPhone displays render at their native resolution instead of a
    // blurred upscaled frame.
    this.engine = new Engine(
      canvas,
      true,
      { preserveDrawingBuffer: true, stencil: true, antialias: true },
      true,
    );
    // Native Hi-DPI: render at 1x/devicePixelRatio (clamped to 2x) so pixels
    // stay crisp on Retina and phones. Combined with MSAA in the post pipeline.
    this.engine.setHardwareScalingLevel(1 / Math.min(window.devicePixelRatio || 1, 2));

    this.scene = new Scene(this.engine);
    // Deep charcoal / emerald backdrop
    this.scene.clearColor = Color4.FromHexString('#050807');

    this._setupEnvironment();

    this._setupLighting();
    this._setupShadows();
    this._setupGround();

    this._boundResize = () => this.resize();
    window.addEventListener('resize', this._boundResize);

    this.engine.runRenderLoop(() => {
      if (!this.scene.isReady()) return;
      this.scene.render();
    });
  }

  _setupEnvironment() {
    // PBR Image-Based Lighting: metallic/rough surfaces on TRELLIS.2-loaded
    // .glb models pick up realistic specular highlights. Best-effort: if the
    // environment file cannot be fetched the scene still renders with the
    // authored lights below.
    try {
      this.scene.environmentTexture = CubeTexture.CreateFromPrefilteredData(
        ENVIRONMENT_URL, this.scene,
      );
      if (typeof this.scene.environmentIntensity !== 'undefined') {
        this.scene.environmentIntensity = 1.15;
      }
    } catch (_) { /* keep the scene playable without IBL */ }
  }

  _setupLighting() {
    const hemi = new HemisphericLight('hemi', new Vector3(0, 1, 0), this.scene);
    hemi.intensity = 0.65;
    hemi.diffuse = new Color3(0.38, 0.62, 0.42);     // muted emerald sky
    hemi.groundColor = new Color3(0.02, 0.05, 0.03);
    hemi.specular = new Color3(0.1, 0.2, 0.12);

    // Cool-emerald hemispheric fill from a lower angle so dark silhouettes
    // pick up a subtle emerald tint instead of going fully black.
    const fill = new HemisphericLight('emeraldFill', new Vector3(0.4, 1, 0.5), this.scene);
    fill.intensity = 0.35;
    fill.diffuse = new Color3(0.16, 0.45, 0.30);
    fill.groundColor = new Color3(0.02, 0.05, 0.04);
    fill.specular = new Color3(0.06, 0.18, 0.12);

    const sun = new DirectionalLight('sun', new Vector3(-0.35, -1, -0.22), this.scene);
    sun.intensity = 1.35;
    sun.diffuse = new Color3(0.94, 0.99, 0.92);
    sun.specular = new Color3(0.28, 0.32, 0.26);
    sun.position = new Vector3(-14, 22, -10);
    this.sun = sun;

    // Subtle rim light from behind the battlefield so dark silhouettes pop
    // against the #050807 terrain (cool emerald).
    const rim = new DirectionalLight('rim', new Vector3(0.35, -0.9, 0.55), this.scene);
    rim.intensity = 0.55;
    rim.diffuse = new Color3(0.35, 0.95, 0.6);
    rim.specular = new Color3(0.35, 0.9, 0.55);
    rim.position = new Vector3(10, 16, 14);
  }

  _setupShadows() {
    const shadow = new ShadowGenerator(1024, this.sun);
    shadow.useBlurExponentialShadowMap = true;
    shadow.blurKernel = 15;
    shadow.bias = 0.0008;
    shadow.darkness = 0.7;
    this.shadowGenerator = shadow;
  }

  _setupGround() {
    // Terrain is created here; ShaderManager swaps in the tactical material.
    this.ground = MeshBuilder.CreateGround('ground', {
      width: GRID_SIZE,
      height: GRID_SIZE,
      subdivisions: 1,
    }, this.scene);
    this.ground.receiveShadows = true;
    this.ground.isPickable = true;
    // Kill the default gray ground material — ShaderManager attaches the
    // tactical terrain shader. Until then the ground is invisible.
    this.ground.material = null;
  }

  /**
   * Attach the ground tile picker: `onPick(worldPoint, {tileX, tileZ}, event)`.
   * Calls `onPick(null, null, event)` when nothing terrain-like is picked.
   */
  attachPicking(onPick) {
    this._handlePick = (event) => {
      const rect = this.canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const pick = this.scene.pick(
        x, y, (m) => m === this.ground,
      );
      if (!pick || !pick.hit || !pick.pickedPoint) {
        onPick(null, null, event);
        return;
      }
      const pt = pick.pickedPoint;
      onPick({ x: pt.x, y: pt.y, z: pt.z }, {
        tileX: worldToTileX(pt.x),
        tileZ: worldToTileZ(pt.z),
      }, event);
    };
    this.canvas.addEventListener('pointerdown', this._handlePick);
    this.canvas.addEventListener('pointermove', this._handlePick);
  }

  removePickingListeners() {
    if (this._handlePick) {
      this.canvas.removeEventListener('pointerdown', this._handlePick);
      this.canvas.removeEventListener('pointermove', this._handlePick);
      this._handlePick = null;
    }
  }

  resize() {
    if (this.engine) this.engine.resize();
  }

  dispose() {
    this.removePickingListeners();
    window.removeEventListener('resize', this._boundResize);
    if (this.engine) this.engine.dispose();
    this.engine = null;
  }
}
