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

import { RawTexture, ShaderMaterial, Vector2 } from '@babylonjs/core';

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

float gridLineMask(float x, float y) {
    float lw = 0.045;  
    float ax = abs(x - 0.5);
    float ay = abs(y - 0.5);
    float margin = 0.5 - 0.075;   
    float lineX = 1.0 - smoothstep(0.0, lw, margin - ax);
    float lineY = 1.0 - smoothstep(0.0, lw, margin - ay);
    return max(lineX, lineY);
}

void main(void) {
    vec2 worldXZ = vWorldPosition.xz;
    
    vec2 tile = worldXZ - uGridOrigin;

    
    float insideGrid = step(0.0, tile.x) * step(0.0, tile.y)
        * step(tile.x, uGridSize) * step(tile.y, uGridSize);

    
    float baseNoise = valueNoise(worldXZ * 1.6) * 0.55
        + valueNoise(worldXZ * 5.2) * 0.25;
    vec3 base = vec3(0.043, 0.055, 0.048) + baseNoise * 0.035;

    
    vec2 localTile = fract(tile);
    float grid = gridLineMask(localTile.x, localTile.y);
    vec3 emerald = vec3(0.0, 1.0, 0.4);
    base += emerald * grid * 0.24;

    
    float dCore = distance(worldXZ, uCorePos);
    float sweepAngle = uTime * uSweepSpeed;
    float angleDiff = mod(atan(worldXZ.y - uCorePos.y, worldXZ.x - uCorePos.x) - sweepAngle, 6.28318530718);
    angleDiff = min(angleDiff, 6.28318530718 - angleDiff);
    float sweep = exp(-angleDiff * angleDiff / (2.0 * 0.28 * 0.28));
    sweep *= exp(-dCore * 0.085);
    
    float ring = exp(-abs(dCore - mod(uTime * 6.0, 32.0)) * 0.42);
    base += emerald * (sweep * 0.34 + ring * 0.07);

    
    if (uHoverActive > 0.5) {
        vec2 hoverIndex = vec2(floor(tile.x), floor(tile.y));
        float hover = step(abs(hoverIndex.x - uHoverTile.x), 0.5)
            * step(abs(hoverIndex.y - uHoverTile.y), 0.5);
        base += emerald * hover * (0.16 + 0.08 * sin(uTime * 5.0));
    }

    
    // ---- fog of war: animated FBM smoke over the unexplored region ----
    vec2 fogUv = tile / uGridSize;
    float revealed = texture2D(uFogTexture, fogUv).r;

    float edgeNoise = valueNoise(worldXZ * 3.1 + 37.0) * 0.55 + 0.45;
    float visibility = smoothstep(0.42, 0.58, revealed * edgeNoise + 0.18);

    // Deep charcoal-black / bio-emerald smoke plumes in the unexplored zone.
    // Two counter-scrolling FBM layers (different scale + drift) so the haze
    // reads as living toxic fog rather than a flat cutout.
    float plumeA = fbm(worldXZ * 0.34 + vec2(uTime * 0.055, uTime * 0.035));
    float plumeB = fbm(worldXZ * 0.22 - vec2(uTime * 0.075, -uTime * 0.045) + vec2(41.7, 13.2));
    float smoke = clamp(plumeA * 0.62 + plumeB * 0.55, 0.0, 1.0);

    vec3 fogDeep = vec3(0.012, 0.024, 0.020);    // #030605
    vec3 fogEmerald = vec3(0.043, 0.102, 0.070);  // #0b1a12
    vec3 fogColor = mix(fogDeep, fogEmerald, smoke);
    fogColor *= 0.82 + 0.36 * plumeA;  // denser cores in the deep interior

    // Along the visibility boundary: turbulent wispy tendrils + a soft, faint
    // emerald rim scatter where radar/tower light penetrates the mist.
    float band = smoothstep(0.15, 0.32, visibility) * (1.0 - smoothstep(0.48, 0.65, visibility));
    float tendrils = fbm(worldXZ * 1.15 + vec2(uTime * 0.115, -uTime * 0.07) + vec2(91.7, 5.3));
    float wisp = band * smoothstep(0.30, 0.68, tendrils);
    fogColor += emerald * wisp * 0.18;

    float rimScatter = band * (1.0 - visibility) * smoothstep(0.35, 0.75, plumeB);
    fogColor += emerald * rimScatter * 0.42;

    // Subtle drifting mist wisps over the dark boundary
    float mist = band * fbm(worldXZ * 0.60 + vec2(uTime * 0.09, uTime * 0.06) + vec2(17.9, 88.1));
    fogColor += emerald * mist * 0.12;

    vec3 color = mix(fogColor, base, visibility);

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
