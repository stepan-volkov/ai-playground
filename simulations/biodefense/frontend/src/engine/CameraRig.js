/**
 * CameraRig: ArcRotateCamera + the native ArcRotateCameraPointersInput.
 *
 * - 360° low-angle orbit (beta limited just above the ground plane)
 * - wheel / pinch zoom, inertia-damped rotation
 * - left-drag orbits, right-drag (or Ctrl+drag) pans; WASD/Arrows pan the
 *   ground target; the target is clamped to the playable grid every frame
 * - resetCamera() eases back to the default tactical framing
 *
 * World convention: ground is the XZ plane, grid centered on the origin.
 */

import { ArcRotateCamera, Vector3 } from '@babylonjs/core';

const DEFAULT_TARGET = { x: 0, y: 0, z: 0 };
const DEFAULT_RADIUS = 38;
const DEFAULT_BETA = 0.72;   // low-angle tilt, slightly above the ground
const DEFAULT_ALPHA = 0.0;
const MIN_RADIUS = 10;
const MAX_RADIUS = 90;
const MIN_BETA = 0.15;       // near-top-down
const MAX_BETA = 1.38;       // near-ground, low-angle
const GROUND_CLAMP = 34;     // camera target stays inside the playable area
const PAN_SPEED = 16;        // world units per second with WASD/arrow keys
const SMOOTH_TIME = 0.55;    // seconds for resetCamera() to ease

export default class CameraRig {
  /**
   * @param {import('@babylonjs/core').Scene} scene
   * @param {HTMLCanvasElement} canvas
   */
  constructor(scene, canvas) {
    this.scene = scene;
    this.canvas = canvas;

    this.camera = new ArcRotateCamera(
      'camera', DEFAULT_ALPHA, DEFAULT_BETA, DEFAULT_RADIUS,
      new Vector3(DEFAULT_TARGET.x, DEFAULT_TARGET.y, DEFAULT_TARGET.z), scene,
    );
    const cam = this.camera;
    cam.lowerBetaLimit = MIN_BETA;
    cam.upperBetaLimit = MAX_BETA;
    cam.lowerRadiusLimit = MIN_RADIUS;
    cam.upperRadiusLimit = MAX_RADIUS;
    cam.wheelPrecision = 30;
    cam.inertia = 0.84;
    cam.checkCollisions = false;
    cam.useAutoRotationBehavior = false;

    cam.attachControl(canvas, true);
    const pointers = cam.inputs.attached.pointers;
    // Rotation/zoom/pan sensitivity on the native pointers input.
    pointers.angularSensibilityX = 1150;
    pointers.angularSensibilityY = 1400;
    pointers.pinchPrecision = 50;
    pointers.pinchDeltaPercentage = 0;
    pointers.useNaturalPinchZoom = false;
    pointers.multiTouchPanAndZoom = true;
    pointers.multiTouchPanning = true;
    pointers.panningSensibility = 900;
    // Buttons the native input reacts to: left + right (right pans), middle.
    pointers.buttons = [0, 1, 2];
    cam.panningSensibility = 900;   // proxy to the same field
    cam.pinchPrecision = 50;

    this._initKeyboard();
    this._initClamp();

    scene.onBeforeRenderObservable.add(() => this._update(scene));
  }

  _initKeyboard() {
    this._keys = new Set();
    window.addEventListener('keydown', this._onKeyDown, { passive: true });
    window.addEventListener('keyup', this._onKeyUp, { passive: true });
    window.addEventListener('blur', this._onBlur, { passive: true });
  }

  _initClamp() {
    const clampTarget = () => {
      const t = this.camera.target;
      t.x = Math.max(-GROUND_CLAMP, Math.min(GROUND_CLAMP, t.x));
      t.z = Math.max(-GROUND_CLAMP, Math.min(GROUND_CLAMP, t.z));
      t.y = Math.max(-2, Math.min(4, t.y));
    };
    this._clampTarget = clampTarget;
  }

  _onKeyDown = (event) => {
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    if (['w', 'a', 's', 'd', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(key)) {
      this._keys.add(key);
      event.preventDefault();
    }
  };

  _onKeyUp = (event) => {
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    this._keys.delete(key);
  };

  _onBlur = () => this._keys.clear();

  _update(scene) {
    const dt = Math.min(scene.getEngine().getDeltaTime() / 1000, 0.1);
    this._resetAnim && this._animateReset(dt);
    if (!this._resetAnim) this._panCamera(dt);
    if (this._clampTarget) this._clampTarget();
  }

  _panCamera(dt) {
    if (this._keys.size === 0) return;
    const cam = this.camera;
    const forward = {
      x: cam.target.x - cam.position.x,
      z: cam.target.z - cam.position.z,
    };
    const len = Math.hypot(forward.x, forward.z) || 1;
    forward.x /= len;
    forward.z /= len;
    const right = { x: -forward.z, z: forward.x };

    let vx = 0;
    let vz = 0;
    if (this._keys.has('w') || this._keys.has('ArrowUp')) { vx += forward.x; vz += forward.z; }
    if (this._keys.has('s') || this._keys.has('ArrowDown')) { vx -= forward.x; vz -= forward.z; }
    if (this._keys.has('a') || this._keys.has('ArrowLeft')) { vx -= right.x; vz -= right.z; }
    if (this._keys.has('d') || this._keys.has('ArrowRight')) { vx += right.x; vz += right.z; }
    if (vx === 0 && vz === 0) return;

    const n = Math.hypot(vx, vz);
    const step = PAN_SPEED * dt;
    cam.target.x += (vx / n) * step;
    cam.target.z += (vz / n) * step;
    cam.target.y = 0;
  }

  _animateReset(dt) {
    const anim = this._resetAnim;
    anim.elapsed += dt;
    const t = Math.min(anim.elapsed / SMOOTH_TIME, 1);
    const eased = 1 - Math.pow(1 - t, 3); // easeOutCubic
    const cam = this.camera;
    const from = anim.from;
    cam.target.x = from.tx + (DEFAULT_TARGET.x - from.tx) * eased;
    cam.target.y = from.ty + (DEFAULT_TARGET.y - from.ty) * eased;
    cam.target.z = from.tz + (DEFAULT_TARGET.z - from.tz) * eased;
    cam.radius = from.radius + (DEFAULT_RADIUS - from.radius) * eased;
    cam.beta = from.beta + (DEFAULT_BETA - from.beta) * eased;
    cam.alpha = from.alpha + (DEFAULT_ALPHA - from.alpha) * eased;
    if (t >= 1) this._resetAnim = null;
  }

  /** Smooth reset to the default tactical framing. */
  resetCamera() {
    const cam = this.camera;
    this._resetAnim = {
      from: {
        tx: cam.target.x, ty: cam.target.y, tz: cam.target.z,
        radius: cam.radius, beta: cam.beta, alpha: cam.alpha,
      },
      elapsed: 0,
    };
  }

  getCamera() {
    return this.camera;
  }

  dispose() {
    window.removeEventListener('keydown', this._onKeyDown);
    window.removeEventListener('keyup', this._onKeyUp);
    window.removeEventListener('blur', this._onBlur);
    try { this.camera?.detachControl?.(); } catch (_) { /* noop */ }
    try { this.camera?.dispose?.(); } catch (_) { /* noop */ }
    this.camera = null;
  }
}
