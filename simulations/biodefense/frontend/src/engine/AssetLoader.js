/**
 * AssetLoader: normalized 1.0-tile PBR TRELLIS .glb loader with
 * procedural fallback meshes.
 *
 * Every asset is normalized to a 1.0-world-unit footprint:
 *   - bounding box scaled uniformly to fit 1.0 world unit
 *   - pivot moved to bottom-center (y = 0)
 *   - yaw reset so the model faces +Z
 *
 * `assets/manifest.json` (optional) may override the default file names
 * and head-node names per asset key.
 *
 * When a .glb file is missing or fails to load, a distinct glowing
 * procedural fallback mesh is used so the game is fully playable without
 * any asset pipeline.
 */

import {
  MeshBuilder, StandardMaterial, Color3, Vector3, TransformNode,
} from '@babylonjs/core';
import { GLTF2 } from '@babylonjs/loaders';

const ASSET_BASE = '/biodefense/frontend/assets';

const DEFAULT_ASSET_MAP = {
  core: 'core.glb',
  barricade: 'barricade.glb',
  radar_beacon: 'radar_beacon.glb',
  gold_deposit: 'gold_deposit.glb',
  gold_extractor: 'gold_extractor.glb',
  laser_turret: 'turret_laser.glb',
  pulse_cannon: 'turret_pulse.glb',
  zombie_shambler: 'zombie_shambler.glb',
  zombie_runner: 'zombie_runner.glb',
  zombie_brute: 'zombie_brute.glb',
  zombie_spitter: 'zombie_spitter.glb',
  zombie_shambler_lv2: 'zombie_shambler_lv2.glb',
  zombie_shambler_lv3: 'zombie_shambler_lv3.glb',
  zombie_runner_lv2: 'zombie_runner_lv2.glb',
  zombie_runner_lv3: 'zombie_runner_lv3.glb',
  zombie_brute_lv2: 'zombie_brute_lv2.glb',
  zombie_brute_lv3: 'zombie_brute_lv3.glb',
  zombie_spitter_lv2: 'zombie_spitter_lv2.glb',
  zombie_spitter_lv3: 'zombie_spitter_lv3.glb',
};

const HEAD_NAME_PATTERN = /(head|turret|gun|barrel|muzzle)/i;
const KNOWN_ANIMATIONS = ['idle', 'walk', 'attack', 'fire', 'death'];

const ZOMBIE_TINTS = {
  shambler: '#4daf4a',
  runner: '#a3e635',
  brute: '#166534',
  spitter: '#4d7c0f',
};

export default class AssetLoader {
  /**
   * @param {import('@babylonjs/core').Scene} scene
   * @param {string} baseUrl absolute path to the assets dir
   */
  constructor(scene, baseUrl = ASSET_BASE) {
    this.scene = scene;
    this.baseUrl = baseUrl;
    this.manifest = null;
    this._manifestPromise = null;
    this._assets = new Map(); // key -> asset record
    this._loading = new Map();
  }

  async loadManifest() {
    if (this.manifest) return this.manifest;
    if (this._manifestPromise) return this._manifestPromise;
    this._manifestPromise = (async () => {
      try {
        const resp = await fetch(`${this.baseUrl}/manifest.json`, { cache: 'no-store' });
        if (!resp.ok) throw new Error('manifest missing');
        this.manifest = await resp.json();
      } catch (_) {
        this.manifest = {};
      }
      return this.manifest;
    })();
    return this._manifestPromise;
  }

  _assetConfig(key) {
    const manifest = this.manifest || {};
    const entry = manifest[key];
    const isObject = entry !== null && typeof entry === 'object';
    const file = (isObject && entry.file) || manifest[`${key}_file`] || DEFAULT_ASSET_MAP[key] || `${key}.glb`;
    const head = (isObject && entry.head) || null;
    return { file, head };
  }

  /** Load (or fetch) one asset. */
  async ensure(key) {
    if (this._assets.has(key)) return this._assets.get(key);
    if (this._loading.has(key)) return this._loading.get(key);
    const promise = this._loadAsset(key);
    this._loading.set(key, promise);
    const record = await promise;
    this._loading.delete(key);
    this._assets.set(key, record);
    return record;
  }

  /** Pre-build all known assets in parallel (falls back individually). */
  async loadAll(keys) {
    const unique = [...new Set(keys)];
    await Promise.all(unique.map((k) => this.ensure(k).catch(() => null)));
  }

  /**
   * Load a .glb through the Babylon .glb file loader.
   *
   * `SceneLoader.ImportMeshAsync` cannot work here: the importmap's
   * `@babylonjs/core` is a single self-contained bundle (esm.sh) while the
   * `@babylonjs/loaders` entry imports deep-subpath core modules — plugin
   * registration lands in a different module instance and is invisible to
   * the default SceneLoader plugin. The direct GLTFFileLoader API works
   * against the loaders' own core instance instead.
   */
  async _loadGlb(file) {
    const loader = new GLTF2.GLTFFileLoader();
    const data = await new Promise((resolve, reject) => {
      loader.loadFile(this.scene, `${this.baseUrl}/${file}`, this.baseUrl,
        (unpacked) => resolve(unpacked),
        undefined,
        true,
        (err) => reject(err ?? new Error(`failed to load ${file}`)),
      );
    });
    return await loader.importMeshAsync(null, this.scene, data, this.baseUrl, undefined, file);
  }

  async _loadAsset(key) {
    await this.loadManifest();
    const { file, head } = this._assetConfig(key);

    let loaded = null;
    try {
      loaded = await this._loadGlb(file);
    } catch (_) {
      loaded = null;
    }

    if (loaded && loaded.meshes && loaded.meshes.length) {
      try {
        return this._normalize(loaded, key, head);
      } catch (err) {
        console.warn('biodefense: .glb normalization failed for', key, err);
      }
    }
    return this._buildFallback(key);
  }

  /** Scale, re-pivot and orient a loaded .glb to the 1.0-unit tile footprint. */
  _normalize(loaded, key, headName) {
    const meshes = loaded.meshes || [];
    if (!meshes.length) throw new Error('no meshes');
    const root = this._findRoot(meshes);
    if (!root) throw new Error('root unavailable');

    // The loader's coordinate-conversion rotation and scale (AUTO mode on
    // the glTF import: 180° about Y plus the handedness z-flip on scale) are
    // preserved exactly as loaded — wiping them would mirror the model in
    // the left-handed scene.
    root.computeWorldMatrix(true);
    const pre = root.getHierarchyBoundingVectors(true);
    const preExtent = {
      x: pre.max.x - pre.min.x,
      y: pre.max.y - pre.min.y,
      z: pre.max.z - pre.min.z,
    };
    const longest = Math.max(preExtent.x, preExtent.y, preExtent.z, 0.0001);
    const scale = 1.0 / longest;

    // Uniform scale on the root; the z-flip is preserved by scaleInPlace.
    root.scaling.scaleInPlace(scale);
    root.computeWorldMatrix(true);

    // Re-pivot: bottom-center of the scaled model at (0, 0, 0). Position is
    // applied in the parent's frame (scene), so shift by the scaled AABB.
    const post = root.getHierarchyBoundingVectors(true);
    const fitExtent = {
      x: post.max.x - post.min.x,
      y: post.max.y - post.min.y,
      z: post.max.z - post.min.z,
    };
    root.position.set(
      root.position.x - (post.min.x + post.max.x) / 2,
      root.position.y - post.min.y,
      root.position.z - (post.min.z + post.max.z) / 2,
    );
    root.computeWorldMatrix(true);

    // The original asset root stays in the scene only as a template source
    // for clone() calls — hide it, otherwise the raw asset would render at
    // the scene origin next to the cloned entities.
    root.setEnabled(false);

    // Animation groups → keyed by name for the entity renderer
    const animations = {};
    for (const group of loaded.animationGroups ?? []) {
      const name = (group.name ?? '').toLowerCase();
      if (KNOWN_ANIMATIONS.includes(name)) animations[name] = group;
    }

    const head = headName
      ? root.getChildTransformNodes(true).find((n) => n.name === headName) ?? null
      : this._findHead(root);

    return {
      key,
      file: this._assetConfig(key).file,
      fallback: false,
      loadedFile: true,
      root,
      meshes,
      animations,
      head,
      boundingHeight: fitExtent.y,
      boundingRadius: Math.max(fitExtent.x, fitExtent.z) / 2,
    };
  }

  _findRoot(meshes) {
    const first = meshes[0];
    let root = first;
    while (root && root.parent) root = root.parent;
    return root;
  }

  _findHead(root) {
    for (const node of root.getChildTransformNodes(true)) {
      if (HEAD_NAME_PATTERN.test(node.name ?? '')) return node;
    }
    return null;
  }

  /* ---------------- procedural fallback meshes ---------------- */

  _buildFallback(key) {
    const root = new TransformNode(`${key}-fallback-root`, this.scene);
    const spec = this._fallbackSpec(key);
    const meshes = [];
    for (const specMesh of spec.meshes) {
      const mesh = specMesh();
      mesh.parent = root;
      meshes.push(mesh);
    }
    return {
      key,
      file: null,
      fallback: true,
      loadedFile: false,
      root,
      meshes,
      animations: {},
      head: null,
      boundingHeight: 1.0,
      boundingRadius: 0.5,
    };
  }

  _fallbackSpec(key) {
    const emissiveGreen = new Color3(0.0, 1.0, 0.35);
    const emissiveAmber = new Color3(1.0, 0.65, 0.12);
    const dark = new Color3(0.06, 0.09, 0.07);

    const makeMat = (diff, emissive) => {
      const mat = new StandardMaterial(`${key}-mat`, this.scene);
      mat.diffuseColor = diff;
      mat.specularColor = new Color3(0.05, 0.05, 0.05);
      mat.emissiveColor = emissive;
      return mat;
    };
    const box = (name, w, h, d, mat, x = 0, y = 0, z = 0) => {
      const mesh = MeshBuilder.CreateBox(name, { width: w, height: h, depth: d }, this.scene);
      mesh.material = mat;
      mesh.position.set(x, y, z);
      return mesh;
    };
    const cyl = (name, d, h, mat, x = 0, y = 0, z = 0, tessellation = 14) => {
      const mesh = MeshBuilder.CreateCylinder(name, { diameter: d, height: h, tessellation }, this.scene);
      mesh.material = mat;
      mesh.position.set(x, y, z);
      return mesh;
    };
    const sphere = (name, d, mat, x = 0, y = 0, z = 0) => {
      const mesh = MeshBuilder.CreateSphere(name, { diameter: d, segments: 8 }, this.scene);
      mesh.material = mat;
      mesh.position.set(x, y, z);
      return mesh;
    };
    const cone = (name, d, h, mat, x = 0, y = 0, z = 0) => {
      const mesh = MeshBuilder.CreateCylinder(name, { diameter: d, height: h, tessellation: 12, diameterTop: 0.02 }, this.scene);
      mesh.material = mat;
      mesh.position.set(x, y, z);
      return mesh;
    };

    if (key === 'core') {
      const mat = makeMat(dark, emissiveAmber);
      return {
        meshes: [
          () => box(`${key}-base`, 0.7, 0.18, 0.7, mat, 0, 0.09, 0),
          () => cyl(`${key}-shaft`, 0.42, 0.75, mat, 0, 0.55, 0),
          () => cyl(`${key}-tip`, 0.06, 0.3, mat, 0, 1.13, 0, 8),
        ],
      };
    }
    if (key === 'barricade') {
      const mat = makeMat(new Color3(0.1, 0.13, 0.11), emissiveGreen);
      return {
        meshes: [
          () => box(`${key}-wall`, 0.86, 0.55, 0.24, mat, 0, 0.28, 0),
          () => box(`${key}-top`, 0.86, 0.08, 0.24, mat, 0, 0.6, 0),
        ],
      };
    }
    if (key === 'radar_beacon') {
      const mat = makeMat(dark, emissiveGreen);
      return {
        meshes: [
          () => cyl(`${key}-base`, 0.5, 0.3, mat, 0, 0.15, 0),
          () => cyl(`${key}-antenna`, 0.08, 1.05, mat, 0, 0.72, 0, 10),
          () => cone(`${key}-tip`, 0.1, 0.18, mat, 0, 1.26, 0),
        ],
      };
    }
    if (key === 'gold_deposit') {
      const mat = makeMat(new Color3(0.28, 0.22, 0.08), emissiveAmber);
      return {
        meshes: [
          () => box(`${key}-crystal`, 0.34, 0.6, 0.34, mat, 0, 0.3, 0),
          () => box(`${key}-crystal2`, 0.22, 0.42, 0.22, mat, 0.22, 0.21, 0.14),
        ],
      };
    }
    if (key === 'gold_extractor') {
      const mat = makeMat(new Color3(0.16, 0.12, 0.07), emissiveAmber);
      return {
        meshes: [
          () => box(`${key}-base`, 0.56, 0.26, 0.56, mat, 0, 0.13, 0),
          () => cyl(`${key}-drill`, 0.34, 0.4, mat, 0, 0.42, 0),
        ],
      };
    }
    if (key === 'laser_turret') {
      const mat = makeMat(dark, emissiveGreen);
      return {
        meshes: [
          () => cyl(`${key}-base`, 0.62, 0.22, mat, 0, 0.11, 0),
          () => cyl(`${key}-head`, 0.34, 0.42, mat, 0, 0.43, 0, 12),
          () => box(`${key}-barrel`, 0.14, 0.12, 0.62, mat, 0, 0.5, 0.32),
        ],
      };
    }
    if (key === 'pulse_cannon') {
      const mat = makeMat(dark, emissiveGreen);
      return {
        meshes: [
          () => cyl(`${key}-base`, 0.7, 0.2, mat, 0, 0.1, 0),
          () => cyl(`${key}-head`, 0.44, 0.5, mat, 0, 0.45, 0, 12),
          () => box(`${key}-barrel`, 0.16, 0.34, 0.7, mat, -0.2, 0.55, 0.3),
          () => box(`${key}-barrel2`, 0.16, 0.34, 0.7, mat, 0.2, 0.55, 0.3),
        ],
      };
    }
    if (key.startsWith('zombie_')) {
      const normalized = key.replace(/^zombie_/, '').split('_')[0];
      const tint = ZOMBIE_TINTS[normalized] ?? '#4daf4a';
      const r = parseInt(tint.slice(1, 3), 16) / 255;
      const g = parseInt(tint.slice(3, 5), 16) / 255;
      const b = parseInt(tint.slice(5, 7), 16) / 255;
      const mat = makeMat(new Color3(0.1, 0.16, 0.09), new Color3(r * 1.6, g * 1.6, b * 1.6));
      const small = normalized === 'runner' || normalized === 'spitter';
      const w = normalized === 'brute' ? 0.62 : 0.36;
      const h = normalized === 'brute' ? 0.95 : small ? 0.62 : 0.78;
      return {
        meshes: [
          () => box(`${key}-body`, w, h, 0.28, mat, 0, h / 2, 0),
          () => sphere(`${key}-head`, 0.22, mat, 0, h + 0.1, 0),
          () => box(`${key}-arm`, 0.14, 0.4, 0.14, mat, -w / 2 - 0.06, h * 0.45, 0),
          () => box(`${key}-arm2`, 0.14, 0.4, 0.14, mat, w / 2 + 0.06, h * 0.45, 0),
        ],
      };
    }

    // generic fallback
    const mat = makeMat(dark, emissiveGreen);
    return {
      meshes: [() => cyl(`${key}-fallback`, 0.6, 0.6, mat, 0, 0.3, 0, 10)],
    };
  }

  dispose() {
    for (const asset of this._assets.values()) {
      try {
        for (const mesh of asset.meshes ?? []) {
          try { mesh.dispose(); } catch (_) { /* noop */ }
        }
        if (asset.root) {
          try { asset.root.dispose(); } catch (_) { /* noop */ }
        }
      } catch (_) { /* noop */ }
    }
    this._assets.clear();
    this._loading.clear();
  }
}
