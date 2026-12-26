/**
 * CoreEngine: owns the Babylon Engine, Scene, lighting, shadows and the
 * ground raycast tile picker. Rendering context only — simulation state
 * lives server-side; the browser only displays what the engine reports.
 */

import {
  Engine, Scene, Color3, Color4, HemisphericLight, DirectionalLight,
  ShadowGenerator, MeshBuilder, Vector3,
} from '@babylonjs/core';

export const GRID_SIZE = 64;
export const WORLD_HALF = GRID_SIZE / 2;

export const tileToWorldX = (tile) => tile + 0.5 - WORLD_HALF;
export const tileToWorldZ = (tile) => tile + 0.5 - WORLD_HALF;
export const worldToTileX = (worldX) => Math.floor(worldX + WORLD_HALF);
export const worldToTileZ = (worldZ) => Math.floor(worldZ + WORLD_HALF);

/** Mobile-friendly hardware scaling cap (cheaper on phones/tablets). */
function pickHardwareScaling() {
  const coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
  const narrow = window.innerWidth < 900;
  if (coarse || narrow) return 2.0;
  return Math.min(1.5, Math.max(1, window.devicePixelRatio || 1));
}

export default class CoreEngine {
  /**
   * @param {HTMLCanvasElement} canvas
   */
  constructor(canvas) {
    this.canvas = canvas;
    this.engine = new Engine(canvas, true, { antialias: true, stencil: true });
    this.engine.setHardwareScalingLevel(pickHardwareScaling());

    this.scene = new Scene(this.engine);
    // Deep charcoal / emerald backdrop
    this.scene.clearColor = Color4.FromHexString('#050807');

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

  _setupLighting() {
    const hemi = new HemisphericLight('hemi', new Vector3(0, 1, 0), this.scene);
    hemi.intensity = 0.6;
    hemi.diffuse = new Color3(0.36, 0.6, 0.4);      // muted emerald sky
    hemi.groundColor = new Color3(0.02, 0.05, 0.03);
    hemi.specular = new Color3(0.1, 0.2, 0.12);

    const sun = new DirectionalLight('sun', new Vector3(-0.35, -1, -0.22), this.scene);
    sun.intensity = 1.05;
    sun.diffuse = new Color3(0.92, 0.98, 0.9);
    sun.specular = new Color3(0.2, 0.25, 0.22);
    sun.position = new Vector3(-14, 22, -10);
    this.sun = sun;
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
