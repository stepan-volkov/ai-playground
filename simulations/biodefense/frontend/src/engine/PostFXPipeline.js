/**
 * PostFXPipeline: DefaultRenderingPipeline (ACES tone mapping, MSAA, subtle
 * vignette, bloom) + guarded SSAO2 contact occlusion + a GlowLayer tuned
 * for the neon toxic-green and warm amber-gold palette of the battlefield.
 */

import {
  DefaultRenderingPipeline, GlowLayer, ImageProcessingConfiguration,
  SSAO2RenderingPipeline,
} from '@babylonjs/core';

export const EMISSIVE_GREEN = '#00ff66';
export const EMISSIVE_AMBER = '#ffaa00';

export default class PostFXPipeline {
  /**
   * @param {import('@babylonjs/core').Scene} scene
   * @param {import('@babylonjs/core').Camera} camera
   */
  constructor(scene, camera) {
    this.scene = scene;

    this.pipeline = new DefaultRenderingPipeline('renderingPipeline', true, scene, [camera]);
    const p = this.pipeline;

    // MSAA + FXAA for smooth edges on both desktop and mobile
    p.samples = 4;
    p.fxaaEnabled = true;

    // Subtle sharpen pass on top of upscaling/AA so 3D edges, grid lines and
    // TRELLIS.2 textures read as ultra-sharp on Retina displays
    p.sharpenEnabled = true;
    if (p.sharpen) p.sharpen.edgeAmount = 0.25;

    // ACES tone mapping + gentle exposure — keeps bloom from clipping and
    // gives the PBR metals a filmic rolloff instead of a clipped highlight.
    p.imageProcessing.toneMappingEnabled = true;
    p.imageProcessing.toneMappingType = ImageProcessingConfiguration.TONEMAPPING_ACES;
    p.imageProcessing.exposure = 1.0;
    p.imageProcessing.contrast = 1.12;

    // Subtle vignette (focus pulse on a tactical scope look)
    p.imageProcessing.vignetteEnabled = true;
    p.imageProcessing.vignetteWeight = 1.6;
    p.imageProcessing.vignetteStretch = 2.5;

    // Gentle bloom for the green/amber emissive accents
    p.bloomEnabled = true;
    p.bloomThreshold = 0.8;
    p.bloomWeight = 0.16;
    p.bloomKernel = 64;
    p.bloomScale = 0.3;

    // Screen-space AO: realistic dark contact crevices where turrets,
    // zombies and core vents meet the ground. WebGL2-only pipeline; any
    // capability gap (or construction failure) degrades to no-SSAO rather
    // than breaking the render.
    this.ssao = null;
    try {
      const engine = scene.getEngine();
      if (engine.webGLVersion >= 2) {
        const ssao = new SSAO2RenderingPipeline(
          'ssao', scene, { ssaoRatio: 0.5, blurRatio: 1.0 }, [camera],
        );
        ssao.radius = 0.6;
        ssao.totalStrength = 1.05;
        ssao.base = 0.08;
        ssao.samples = 8;
        ssao.maxZ = 90;
        ssao.expensiveBlur = false;
        this.ssao = ssao;
      }
    } catch (_) { /* SSAO is best-effort — the scene renders without it */ }

    // Restrained glow: only true emissives (reactor slits, turret optics,
    // beams, gold veins) bloom — adjacent PBR armor stays unblown.
    this.glow = new GlowLayer('glow', scene);
    this.glow.intensity = 0.45;
    this.glow.blurKernelSize = 32;

    this.camera = camera;
  }

  /** Include a mesh in the GlowLayer (emissive colour drives the glow). */
  addGlow(mesh) {
    if (!mesh) return;
    try {
      this.glow.addIncludedOnlyMesh(mesh);
    } catch (_) { /* already included */ }
  }

  removeGlow(mesh) {
    if (!mesh) return;
    try {
      this.glow.removeIncludedOnlyMesh(mesh);
    } catch (_) { /* not included */ }
  }

  dispose() {
    try { this.ssao?.dispose(); } catch (_) { /* noop */ }
    this.ssao = null;
    try { this.glow.dispose(); } catch (_) { /* noop */ }
    try { this.pipeline.dispose(); } catch (_) { /* noop */ }
    this.pipeline = null;
    this.glow = null;
  }
}
