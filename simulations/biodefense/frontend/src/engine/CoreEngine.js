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
    // Deep charcoal / emerald backdrop — lifted a touch off pure black so
    // the horizon reads as night sky instead of a void.
    this.scene.clearColor = Color4.FromHexString('#0a110e');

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
    // authored lights below. Intensity is balanced against the authored
    // lights so gunmetal/rusted PBR reflects a plausible sky without the
    // whole scene washing out.
    try {
      this.scene.environmentTexture = CubeTexture.CreateFromPrefilteredData(
        ENVIRONMENT_URL, this.scene,
      );
      if (typeof this.scene.environmentIntensity !== 'undefined') {
        this.scene.environmentIntensity = 0.9;
      }
    } catch (_) { /* keep the scene playable without IBL */ }
  }

  _setupLighting() {
    const hemi = new HemisphericLight('hemi', new Vector3(0, 1, 0), this.scene);
    hemi.intensity = 0.45;
    hemi.diffuse = new Color3(0.38, 0.62, 0.42);     // muted emerald sky
    hemi.groundColor = new Color3(0.02, 0.05, 0.03);
    hemi.specular = new Color3(0.1, 0.2, 0.12);

    // Cool-emerald hemispheric fill from a lower angle so dark silhouettes
    // pick up a subtle emerald tint instead of going fully black.
    const fill = new HemisphericLight('emeraldFill', new Vector3(0.4, 1, 0.5), this.scene);
    fill.intensity = 0.25;
    fill.diffuse = new Color3(0.16, 0.45, 0.30);
    fill.groundColor = new Color3(0.02, 0.05, 0.04);
    fill.specular = new Color3(0.06, 0.18, 0.12);

    // Low-angle moonlight key: ~30° elevation so turrets, zombies and props
    // cast long dramatic shadows across the arena. Cool silver-white keeps
    // the gunmetal armor reading as metal rather than warm clay.
    const sun = new DirectionalLight('sun', new Vector3(-0.58, -0.48, -0.36), this.scene);
    sun.intensity = 1.55;
    sun.diffuse = new Color3(0.86, 0.92, 0.95);
    sun.specular = new Color3(0.45, 0.5, 0.55);
    // Anchor the shadow frustum opposite the travel direction, far enough
    // back that every arena corner is in front of the near plane.
    sun.position = new Vector3(38.2, 31.6, 23.7);
    this.sun = sun;

    // Subtle rim light from behind the battlefield so dark silhouettes pop
    // against the #050807 terrain (cool emerald).
    const rim = new DirectionalLight('rim', new Vector3(0.35, -0.9, 0.55), this.scene);
    rim.intensity = 0.45;
    rim.diffuse = new Color3(0.35, 0.95, 0.6);
    rim.specular = new Color3(0.35, 0.9, 0.55);
    rim.position = new Vector3(10, 16, 14);
  }

  _setupShadows() {
    // 2048px PCF: crisp contact-hardened-look edges with stable texel
    // density. Bias/normalBias are calibrated so thin props (fences, barrels)
    // neither acne nor float above the ground.
    const shadow = new ShadowGenerator(2048, this.sun);
    shadow.usePercentageCloserFiltering = true;
    shadow.filteringQuality = ShadowGenerator.QUALITY_HIGH;
    shadow.bias = 0.00035;
    shadow.normalBias = 0.025;
    shadow.darkness = 0.55;
    // Fixed ortho frustum around the 64x64 arena instead of per-frame
    // auto-extends: no shimmering as the camera orbits, and the whole map
    // stays inside the depth range.
    this.sun.autoUpdateExtends = false;
    this.sun.orthoLeft = -46;
    this.sun.orthoRight = 46;
    this.sun.orthoTop = 46;
    this.sun.orthoBottom = -46;
    this.sun.shadowMinZ = 1;
    this.sun.shadowMaxZ = 120;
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
