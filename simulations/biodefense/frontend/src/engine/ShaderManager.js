/**
 * ShaderManager: the tactical terrain + fog-of-war.
 *
 * One custom GLSL ShaderMaterial drives:
 *   - dark metallic base with subtle procedural noise
 *   - crisp glowing emerald grid lines (one per tile)
 *   - an animated radar sweep pulse radially from the Command Core
 *   - tile hover highlight
 *   - animated multi-octave FBM smoke/mist fog-of-war (RawTexture rebuilt
 *     only when fog_version changes)
 */

import { RawTexture, ShaderMaterial, Vector2, Vector3 } from '@babylonjs/core';

// Babylon's internal numeric format for 2D RGBA8 (see the RawTexture/engine
// bridge) — the public docs don't publish this constant, so pin the value
// with a comment rather than an anonymous 5.
const TEXTURE_FORMAT_RGBA8 = 5;
const GRID_SIZE = 64;
const TEXTURE_SIZE = GRID_SIZE * 2; // 128x128 for a bit of crispness

const VERTEX_SHADER = `
attribute vec3 position;
uniform mat4 worldViewProjection;
uniform mat4 world;

varying vec3 vWorldPosition;

void main(void) {
    vec4 worldPosition = world * vec4(position, 1.0);
    vWorldPosition = worldPosition.xyz;
    gl_Position = worldViewProjection * vec4(position, 1.0);
}
`;

const FRAGMENT_SHADER = `
precision highp float;

uniform float uTime;
uniform vec2 uCorePos;
uniform float uSweepSpeed;
uniform vec2 uHoverTile;
uniform float uHoverActive;
uniform sampler2D uFogTexture;
uniform vec2 uGridOrigin;
uniform float uGridSize;
uniform vec3 uCameraPos;

varying vec3 vWorldPosition;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float valueNoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 5; i++) {
        v += a * valueNoise(p);
        p = p * 2.03 + vec2(7.31, -3.17);
        a *= 0.5;
    }
    return v;
}

// Ridged noise: thin dark networks (asphalt cracking) when sharpened.
float ridgeNoise(vec2 p) {
    float n = valueNoise(p);
    return 1.0 - abs(2.0 * n - 1.0);
}

float gridLineMask(float x, float y) {
    float lw = 0.045;
    float ax = abs(x - 0.5);
    float ay = abs(y - 0.5);
    float margin = 0.5 - 0.075;
    float lineX = 1.0 - smoothstep(0.0, lw, margin - ax);
    float lineY = 1.0 - smoothstep(0.0, lw, margin - ay);
    return max(lineX, lineY);
}

// Surface height field used for the pseudo-normal relief term.
float surfaceHeight(vec2 p) {
    return valueNoise(p * 11.0) * 0.35
         + fbm(p * 22.0 + 17.0) * 0.22
         - pow(ridgeNoise(p * 1.35 + 5.0), 6.0) * 0.9;
}

void main(void) {
    vec2 worldXZ = vWorldPosition.xz;

    vec2 tile = worldXZ - uGridOrigin;

    float insideGrid = step(0.0, tile.x) * step(0.0, tile.y)
        * step(tile.x, uGridSize) * step(tile.y, uGridSize);

    vec3 emerald = vec3(0.0, 1.0, 0.4);

    // ---- tactical terrain: weathered asphalt / concrete / soil ----
    // NOTE: 'patch' is a GLSL reserved word — the material-zone mix is
    // called zoneMix instead.
    float zoneMix = fbm(worldXZ * 0.055 + 3.1);            // material zones
    float soilZone = fbm(worldXZ * 0.11 + 47.0);           // dirt patches
    float wear = fbm(worldXZ * 0.32 + 91.3);               // weathering
    float grain = valueNoise(worldXZ * 11.0);              // fine speckle
    float gravel = fbm(worldXZ * 22.0 + 17.0);             // micro gravel
    float crackNet = pow(ridgeNoise(worldXZ * 1.35 + 5.0), 6.0);

    vec3 asphalt = vec3(0.036, 0.041, 0.040);
    vec3 concrete = vec3(0.068, 0.070, 0.064);
    vec3 soil = vec3(0.050, 0.042, 0.030);
    vec3 base = mix(asphalt, concrete, smoothstep(0.38, 0.62, zoneMix));
    base = mix(base, soil, smoothstep(0.52, 0.78, soilZone) * 0.65);

    // Gritty grain + gravel modulation, cracks read as darker recesses.
    base *= 0.90 + 0.20 * grain * gravel;
    base = mix(base, base * 0.5, crackNet * 0.7);

    // Weathered roughness variation: rough/wet zones darken and lose sheen,
    // polished patches catch a broader moonlight specular.
    float roughness = clamp(0.42 + 0.55 * wear, 0.0, 1.0);
    base *= 1.0 - roughness * 0.10;

    // Pseudo-normal relief from the surface height field, lit by the same
    // low moonlight key the scene uses — gives the ground real micro-relief.
    float e = 0.06;
    float hX = surfaceHeight(worldXZ + vec2(e, 0.0)) - surfaceHeight(worldXZ - vec2(e, 0.0));
    float hZ = surfaceHeight(worldXZ + vec2(0.0, e)) - surfaceHeight(worldXZ - vec2(0.0, e));
    vec3 N = normalize(vec3(-hX * 2.4, 1.0, -hZ * 2.4));
    vec3 L = normalize(vec3(0.695, 0.575, 0.431));  // toward the moon key
    float lambert = max(dot(N, L), 0.0);
    base *= 1.0 + (lambert - 0.86) * 1.4;

    vec3 V = normalize(uCameraPos - vWorldPosition);
    vec3 H = normalize(L + V);
    float spec = pow(max(dot(N, H), 0.0), mix(90.0, 10.0, roughness))
        * (1.0 - roughness * 0.55);
    base += vec3(0.30, 0.36, 0.33) * spec * 0.09;

    // ---- tactical grid: worn painted lines, weathered into the surface ----
    vec2 localTile = fract(tile);
    float grid = gridLineMask(localTile.x, localTile.y);
    float gridWear = 1.0 - crackNet * 0.55 - wear * 0.20;
    base += emerald * grid * clamp(gridWear, 0.25, 1.0) * 0.15;

    // ---- radar sweep + expanding ring from the Command Core ----
    float dCore = distance(worldXZ, uCorePos);
    float sweepAngle = uTime * uSweepSpeed;
    float angleDiff = mod(atan(worldXZ.y - uCorePos.y, worldXZ.x - uCorePos.x) - sweepAngle, 6.28318530718);
    angleDiff = min(angleDiff, 6.28318530718 - angleDiff);
    float sweep = exp(-angleDiff * angleDiff / (2.0 * 0.28 * 0.28));
    sweep *= exp(-dCore * 0.085);

    float ring = exp(-abs(dCore - mod(uTime * 6.0, 32.0)) * 0.42);
    base += emerald * (sweep * 0.22 + ring * 0.05);

    if (uHoverActive > 0.5) {
        vec2 hoverIndex = vec2(floor(tile.x), floor(tile.y));
        float hover = step(abs(hoverIndex.x - uHoverTile.x), 0.5)
            * step(abs(hoverIndex.y - uHoverTile.y), 0.5);
        base += emerald * hover * (0.14 + 0.07 * sin(uTime * 5.0));
    }

    // ---- fog of war: deep layered drifting smoke over the unexplored ----
    vec2 fogUv = tile / uGridSize;
    float revealed = texture2D(uFogTexture, fogUv).r;

    float edgeNoise = valueNoise(worldXZ * 3.1 + 37.0) * 0.55 + 0.45;
    float visibility = smoothstep(0.42, 0.58, revealed * edgeNoise + 0.18);

    // Multi-octave layered FBM with independent wind drift per layer: the
    // slow base layer gives bulk, the mid layer churn, the fast fine layer
    // reads as turbulent wisps — living volumetric mist, not a flat cutout.
    vec2 windSlow = vec2(uTime * 0.030, uTime * 0.018);
    vec2 windMid = vec2(-uTime * 0.052, uTime * 0.034);
    vec2 windFast = vec2(uTime * 0.085, -uTime * 0.060);
    float d1 = fbm(worldXZ * 0.30 + windSlow * 1.6 + vec2(3.7, 11.9));
    float d2 = fbm(worldXZ * 0.58 + windMid * 1.9 + vec2(41.7, 13.2));
    float d3 = fbm(worldXZ * 1.25 + windFast * 2.2 + vec2(87.3, 55.1));
    float density = clamp(d1 * 0.60 + d2 * 0.30 + d3 * 0.16, 0.0, 1.0);

    // Soft volumetric depth: grazing view angles and distance look through
    // more fog, so the mist thickens toward the horizon and the camera.
    vec3 toCam = uCameraPos - vWorldPosition;
    float camDist = length(toCam);
    vec3 viewDir = toCam / max(camDist, 0.001);
    float grazing = 1.0 - clamp(viewDir.y, 0.0, 1.0);
    density = clamp(
        pow(density, mix(1.9, 1.05, grazing))
        * mix(0.85, 1.30, smoothstep(18.0, 55.0, camDist)),
        0.0, 1.0);

    // Layered fog colour: near-black depths, bio-emerald mid-tones, and a
    // faintly lit top where the moonlight grazes the mist.
    vec3 fogDeep = vec3(0.007, 0.014, 0.012);
    vec3 fogMid = vec3(0.028, 0.070, 0.047);
    vec3 fogTop = vec3(0.060, 0.135, 0.090);
    vec3 fogColor = mix(fogDeep, fogMid, smoothstep(0.12, 0.62, density));
    fogColor = mix(fogColor, fogTop, smoothstep(0.60, 0.95, density) * 0.45);

    // Along the visibility boundary: turbulent wispy tendrils + soft emerald
    // light scattering where radar/tower light penetrates the mist.
    float band = smoothstep(0.15, 0.32, visibility) * (1.0 - smoothstep(0.48, 0.65, visibility));
    float tendrils = fbm(worldXZ * 1.15 + windFast * 2.6 + vec2(91.7, 5.3));
    float wisp = band * smoothstep(0.30, 0.68, tendrils);
    fogColor += emerald * wisp * 0.15;

    float rimScatter = band * (1.0 - visibility) * smoothstep(0.35, 0.85, density);
    fogColor += emerald * rimScatter * 0.30;

    // Volumetric blend: fog thickness follows density, so the boundary is a
    // soft graded volume instead of a hard visibility cutout.
    float fogAmount = clamp((1.0 - visibility) * (0.55 + 0.65 * density), 0.0, 1.0);
    vec3 color = mix(base, fogColor, fogAmount);

    color = mix(fogColor, color, insideGrid);

    gl_FragColor = vec4(color, 1.0);
}
`;

export default class ShaderManager {
  /**
   * @param {import('@babylonjs/core').Scene} scene
   * @param {import('@babylonjs/core').Mesh} groundMesh
   */
  constructor(scene, groundMesh) {
    this.scene = scene;
    this.groundMesh = groundMesh;
    this._time = 0;
    this._fogVersion = -1;
    this._fogData = null;

    this._material = new ShaderMaterial(
      'tacticalTerrain', scene,
      { vertexSource: VERTEX_SHADER, fragmentSource: FRAGMENT_SHADER },
      { uniforms: ['worldViewProjection', 'world'] },
    );
    this._material.setFloat('uTime', 0);
    this._material.setVector3('uCameraPos', Vector3.Zero());
    this._material.setVector2('uCorePos', new Vector2(0, 0));
    this._material.setFloat('uSweepSpeed', 1.15);
    this._material.setVector2('uHoverTile', new Vector2(0, 0)); // replaced on hover
    this._material.setFloat('uHoverActive', 0);
    this._material.setVector2('uGridOrigin', new Vector2(-GRID_SIZE / 2, -GRID_SIZE / 2));
    this._material.setFloat('uGridSize', GRID_SIZE);

    // 2x-resolution fog texture keeps the noise-edge crisp
    this._fogTexture = new RawTexture(
      new Uint8Array(TEXTURE_SIZE * TEXTURE_SIZE * 4),
      TEXTURE_SIZE, TEXTURE_SIZE, TEXTURE_FORMAT_RGBA8,
      scene, false,
    );
    this._material.setTexture('uFogTexture', this._fogTexture);

    groundMesh.material = this._material;
    groundMesh.receiveShadows = true;

    // animate the sweep; uTime advances from the scene clock only
    this._registerAnimator();
  }

  _registerAnimator() {
    this.scene.onBeforeRenderObservable.add(() => {
      this._time += this.scene.getEngine().getDeltaTime() / 1000;
      this._material.setFloat('uTime', this._time);
      const cam = this.scene.activeCamera;
      if (cam) this._material.setVector3('uCameraPos', cam.position ?? cam.globalPosition);
    });
  }

  setCorePosition(tileX, tileY) {
    // world coords of the core tile center
    this._material.setVector2('uCorePos', new Vector2(
      tileX + 0.5 - GRID_SIZE / 2, tileY + 0.5 - GRID_SIZE / 2,
    ));
  }

  setHover(tileX, tileY, active = true) {
    if (active) {
      this._material.setVector2('uHoverTile', new Vector2(tileX, tileY));
      this._material.setFloat('uHoverActive', 1);
    } else {
      this._material.setFloat('uHoverActive', 0);
    }
  }

  /** Refresh the fog texture only when fog_version increments.
   * @param {string} base64Mask - 64x64 base64 mask from /state (byte per tile)
   * @param {number} fogVersion
   */
  updateFog(base64Mask, fogVersion) {
    if (!base64Mask || fogVersion === this._fogVersion) return;
    try {
      const raw = atob(base64Mask);
      if (raw.length !== GRID_SIZE * GRID_SIZE) {
        // Mask length mismatch — keep previous texture rather than garbage
        return;
      }
      this._fogVersion = fogVersion;
      this._fogData = raw;
      this._buildFogTexture(raw);
    } catch (err) {
      // Undecodable payload — keep previous state, do not crash the renderer
      console.warn('biodefense: fog texture update skipped', err);
    }
  }

  _buildFogTexture(raw) {
    // Resolution scales the 64x64 mask up via nearest sampling; organic
    // edges come from the noise-edge in the shader, so simple nearest-fill
    // is enough and avoids sampling artifacts.
    const bytes = new Uint8Array(TEXTURE_SIZE * TEXTURE_SIZE * 4);
    const scale = TEXTURE_SIZE / GRID_SIZE;
    for (let ty = 0; ty < GRID_SIZE; ty++) {
      for (let tx = 0; tx < GRID_SIZE; tx++) {
        const byte = raw.charCodeAt(ty * GRID_SIZE + tx);
        const revealed = byte > 0 ? 255 : 0;
        // 2x: each tile becomes a 2x2 supercell
        const x0 = tx * scale;
        const y0 = ty * scale;
        for (let dy = 0; dy < scale; dy++) {
          for (let dx = 0; dx < scale; dx++) {
            const idx = ((y0 + dy) * TEXTURE_SIZE + (x0 + dx)) * 4;
            bytes[idx] = revealed;
            bytes[idx + 1] = revealed;
            bytes[idx + 2] = revealed;
            bytes[idx + 3] = 255;
          }
        }
      }
    }
    this._fogTexture.update(bytes);
  }

  dispose() {
    try { this._material.dispose(); } catch (_) { /* noop */ }
    try { this._fogTexture.dispose(); } catch (_) { /* noop */ }
    this._material = null;
    this._fogTexture = null;
  }
}
