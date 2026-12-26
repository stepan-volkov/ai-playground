/**
 * PostFXPipeline: DefaultRenderingPipeline (ACES tone mapping, subtle
 * vignette, bloom) + a GlowLayer tuned for the neon toxic-green and
 * warm amber-gold palette of the battlefield.
 */

import {
  DefaultRenderingPipeline, GlowLayer, ImageProcessingConfiguration,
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

    // ACES tone mapping + gentle exposure — keeps bloom from clipping
    p.imageProcessing.toneMappingEnabled = true;
    p.imageProcessing.toneMappingType = ImageProcessingConfiguration.TONEMAPPING_ACES;
    p.imageProcessing.exposure = 1.05;
    p.imageProcessing.contrast = 1.05;

    // Subtle vignette (focus pulse on a tactical scope look)
    p.imageProcessing.vignetteEnabled = true;
    p.imageProcessing.vignetteWeight = 2.0;
    p.imageProcessing.vignetteStretch = 3;

    // Gentle bloom for the green/amber emissive accents
    p.bloomEnabled = true;
    p.bloomThreshold = 0.78;
    p.bloomWeight = 0.18;
    p.bloomKernel = 64;
    p.bloomScale = 0.3;

    // Screen-space AO skipped: static scene, cheap everywhere
    p.ssaoEnabled = false;

    this.glow = new GlowLayer('glow', scene);
    this.glow.intensity = 0.75;
    this.glow.blurKernelSize = 24;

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
    try { this.glow.dispose(); } catch (_) { /* noop */ }
    try { this.pipeline.dispose(); } catch (_) { /* noop */ }
    this.pipeline = null;
    this.glow = null;
  }
}
