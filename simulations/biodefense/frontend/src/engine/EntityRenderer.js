/**
 * EntityRenderer: persistent 3D rendering of game entities.
 *
 * Handles obstacle blocks, revealed gold deposits, the Command Core,
 * standalone buildings (rotatable turret heads + persistent range rings),
 * per-archetype InstancedMesh zombie batching with hit-flash feedback,
 * pulsing crimson fog-edge wave threat markers, laser/pulse beams,
 * floating +Gold popups, death bursts, and transient hit/fade effects.
 *
 * Geometry convention (shared with CoreEngine):
 *   worldX = tileX + 0.5 - 32,  worldZ = tileY + 0.5 - 32
 * InstancedMesh batches: one source mesh per zombie archetype, one
 * instance per live zombie. GLB zombie assets are intentionally not
 * used at runtime (see README) so the batching contract is uniform.
 */

import {
  Mesh, MeshBuilder, TransformNode, Vector3, Color3, Color4,
  StandardMaterial, DynamicTexture, InstancedMesh, Quaternion, PointLight,
} from '@babylonjs/core';
import { GRID_SIZE, tileToWorldX, tileToWorldZ } from './CoreEngine.js';

const WORLD_HALF = GRID_SIZE / 2;

const POLL_INTERVAL_SEC = 0.5;

/** Wrap an angle to [-PI, PI). */
function wrapAngle(a) {
  while (a > Math.PI) a -= Math.PI * 2;
  while (a < -Math.PI) a += Math.PI * 2;
  return a;
}

const ZOMBIE_SHAPES = {
  shambler: { diameter: 0.34, height: 0.78, radius: 0.17, tint: new Color3(0.20, 0.62, 0.20) },
  runner:   { diameter: 0.26, height: 0.58, radius: 0.13, tint: new Color3(0.42, 0.78, 0.20) },
  brute:    { diameter: 0.56, height: 0.95, radius: 0.28, tint: new Color3(0.12, 0.36, 0.16) },
  spitter:  { diameter: 0.32, height: 0.70, radius: 0.16, tint: new Color3(0.28, 0.50, 0.10) },
};

const ZOMBIE_SCALE = {
  shambler: 1.0,
  runner: 0.78,
  brute: 1.45,
  spitter: 0.9,
};

export default class EntityRenderer {
  constructor(scene) {
    this.scene = scene;
    this.assets = new Map();          // glb_key -> asset record
    this.config = null;                // GameConfigResponse (for building defs)

    this.obstacles = [];
    this.deposits = [];                // { mesh(root), x, y, amount }
    this.props = [];                   // { instance, x, y, glbKey, propType, blocking }
    this.coreEntity = null;            // { root, asset, ring, ringMat, disc, discMat }
    this.buildings = new Map();        // id -> entity
    this.zombieBatches = new Map();    // archetype -> { source, material, instances: Map(id -> entity) }
    this.threatMarkers = [];
    this.effects = [];                 // transient effects
    this.selectedId = null;
    this.currentMapId = null;
    this._now = 0;
    this._polledAt = 0;
    this._initMaterials();
  }

  /* ------------------------------------------------------ shared mats */

  _initMaterials() {
    const mk = (name, diffuse, emissive, alpha = 1.0, doubleSided = false) => {
      const m = new StandardMaterial(name, this.scene);
      m.diffuseColor = diffuse;
      m.specularColor = new Color3(0.04, 0.04, 0.04);
      m.emissiveColor = emissive;
      m.backFaceCulling = !doubleSided;
      m.alpha = alpha;
      m.disableLighting = false;
      // Core reactor + turret muzzle point lights push the scene past the
      // four-light default; raise the cap so none are silently dropped.
      m.maxSimultaneousLights = 12;
      return m;
    };
    this.materials = {
      obstacle: mk('obstacle-mat', new Color3(0.07, 0.09, 0.08), new Color3(0.02, 0.06, 0.04)),
      depositAmber: mk('deposit-mat', new Color3(0.95, 0.72, 0.18), new Color3(0.75, 0.45, 0.05)),
      rangeGreen: mk('range-ring-mat', new Color3(0.0, 0.9, 0.3), new Color3(0.0, 0.55, 0.18), 0.30, true),
      // Overlapping turret range discs must stay translucent or three
      // stacked 0.30-alpha discs compound into an opaque green puddle that
      // hides the terrain shader; the thin ring carries the read instead.
      rangeDiscMat: mk('range-disc-mat', new Color3(0.0, 0.55, 0.2), new Color3(0.0, 0.28, 0.10), 0.10, true),
      vision: mk('vision-ring-mat', new Color3(0.0, 0.85, 0.45), new Color3(0.0, 0.55, 0.35), 0.18, true),
      selected: mk('selected-ring-mat', new Color3(0.05, 1.0, 0.42), new Color3(0.05, 0.95, 0.35), 0.55, true),
      crimson: mk('marker-mat', new Color3(0.95, 0.15, 0.18), new Color3(0.7, 0.1, 0.1), 1.0, false),
      flash: mk('flash-mat', new Color3(1.0, 0.95, 0.75), new Color3(1.0, 0.9, 0.55), 0.95),
      splat: mk('splat-mat', new Color3(0.35, 0.85, 0.25), new Color3(0.25, 0.75, 0.15), 0.9),
      coreAmber: mk('core-amber-mat', new Color3(1.0, 0.62, 0.1), new Color3(0.85, 0.5, 0.08), 0.22, true),
      corePulse: mk('core-pulse-mat', new Color3(0.5, 0.32, 0.05), new Color3(0.55, 0.33, 0.05), 0.09, true),
    };
  }

  _newMat(name, diffuse, emissive, alpha = 1.0) {
    const m = new StandardMaterial(name, this.scene);
    m.diffuseColor = diffuse;
    m.specularColor = new Color3(0.05, 0.05, 0.05);
    m.emissiveColor = emissive;
    m.alpha = alpha;
    m.maxSimultaneousLights = 12;
    return m;
  }

  /* ---------------------------------------------------------- lifecycle */

  setConfig(config) {
    this.config = config;
  }

  setAssets(assets) {
    this.assets = assets instanceof Map ? assets : new Map(Object.entries(assets ?? {}));
  }

  /** Register the GlowLayer — the neon core, lasers and sparks bloom through it. */
  setGlowLayer(glow) {
    this._glowLayer = glow ?? null;
  }

  /** Glow every mesh under a root; returns the registered meshes. */
  _glowRoot(root) {
    if (!this._glowLayer || !root) return [];
    const registered = new Set();
    const meshes = root.getChildMeshes ? root.getChildMeshes(true) : [root];
    for (const mesh of meshes) {
      try {
        this._glowLayer.addIncludedOnlyMesh(mesh);
        registered.add(mesh);
      } catch (_) { /* noop */ }
    }
    return [...registered];
  }

  _glowMesh(mesh) {
    if (!this._glowLayer || !mesh) return [];
    try {
      this._glowLayer.addIncludedOnlyMesh(mesh);
      return [mesh];
    } catch (_) { return []; }
  }

  _removeGlowMeshes(meshes) {
    if (!this._glowLayer || !meshes) return;
    for (const mesh of meshes) {
      try { this._glowLayer.removeIncludedOnlyMesh(mesh); } catch (_) { /* noop */ }
    }
  }

  dispose() {
    this._disposeMapGeometry();
    this._disposeCore();
    for (const entity of [...this.buildings.values()]) this._disposeBuilding(entity);
    this.buildings = new Map();
    for (const [, batch] of this.zombieBatches) {
      for (const [, entity] of batch.instances) {
        try { entity.instance.dispose(); } catch (_) { /* noop */ }
        if (entity.flashMesh) { try { entity.flashMesh.dispose(); } catch (_) { /* noop */ } }
      }
      // glb-backed batches share the record's source mesh/materials — only
      // dispose what the batch owns.
      if (batch.ownedSource) {
        try { batch.source.dispose(); } catch (_) { /* noop */ }
        try { batch.material.dispose(); } catch (_) { /* noop */ }
      }
    }
    this.zombieBatches = new Map();
    for (const marker of this.threatMarkers) {
      try {
        const cone = marker.mesh.getChildMeshes(false)[0];
        if (cone && cone.material) cone.material.dispose();
        marker.mesh.dispose();
      } catch (_) { /* noop */ }
    }
    this.threatMarkers = [];
    for (const eff of this.effects) {
      try { eff.onDone?.(); } catch (_) { /* noop */ }
    }
    this.effects = [];
    for (const m of Object.values(this.materials)) { try { m.dispose(); } catch (_) { /* noop */ } }
    this.materials = {};
    if (this._ghostGroup) {
      try { this._ghostGroup.dispose(); } catch (_) { /* noop */ }
      this._ghostGroup = null;
    }
    if (this._ghostMats) {
      for (const m of Object.values(this._ghostMats)) { try { m.dispose(); } catch (_) { /* noop */ } }
      this._ghostMats = null;
    }
    this._ghostVisible = false;
    this.currentMapId = null;
    this.selectedId = null;
  }

  /* ---------------------------------------------------------- map (static) */

  setMap(mapData, mapId) {
    if (this.currentMapId === mapId) return;
    this._disposeMapGeometry();
    this._disposeCore();

    this.currentMapId = mapId;
    this.baseMapData = mapData;

    for (const ob of mapData.obstacles ?? []) {
      const mesh = MeshBuilder.CreateBox(`obstacle-${ob.x}-${ob.y}`, {
        width: ob.w, height: 0.8, depth: ob.h,
      }, this.scene);
      mesh.position.set(
        tileToWorldX(ob.x + ob.w / 2),
        0.4,
        tileToWorldZ(ob.y + ob.h / 2),
      );
      mesh.material = this.materials.obstacle;
      mesh.receiveShadows = true;
      mesh.castShadows = true;
      mesh.isPickable = false;
      this.obstacles.push({ mesh, x: ob.x, y: ob.y, w: ob.w, h: ob.h });
    }

    for (const d of mapData.deposits ?? []) {
      const root = this._makeDepositMesh(d.amount);
      root.position.set(tileToWorldX(d.x), 0, tileToWorldZ(d.y));
      root.isVisible = false;
      this.deposits.push({ mesh: root, x: d.x, y: d.y, amount: d.amount });
    }

    // Stationary props: instanced per glb_key so identical prop types share
    // a single InstancedMesh source (shared geometry + material, one draw).
    for (const p of mapData.props ?? []) {
      this._placeProp(p);
    }
  }

  _disposeMapGeometry() {
    for (const o of this.obstacles) { try { o.mesh.dispose(); } catch (_) { /* noop */ } }
    for (const d of this.deposits) { try { d.mesh.dispose(); } catch (_) { /* noop */ } }
    for (const p of this.props) { try { p.instance.dispose(); } catch (_) { /* noop */ } }
    this.obstacles = [];
    this.deposits = [];
    this.props = [];
  }

  /** Deterministic per-tile yaw for organic props (no authored rotation). */
  _organicRotation(x, y) {
    const s = Math.sin(x * 127.1 + y * 311.7) * 43758.5453;
    return (s - Math.floor(s)) * Math.PI * 2;
  }

  _placeProp(p) {
    const record = this.assets.get(p.glb_key);
    if (!record || !record.meshes?.length) return;
    const source = record.meshes[0];
    const instance = new InstancedMesh(`prop-${p.x}-${p.y}`, source);
    instance.isPickable = false;
    instance.isVisible = false;

    const isOrganic = ['tree', 'debris', 'rock'].includes(p.prop_type);
    let rotationY = p.rotation_y ?? 0.0;
    if (!rotationY && isOrganic) rotationY = this._organicRotation(p.x, p.y);
    // wall / car / house take their authored rotation verbatim

    const scale = record.scale ?? 1.0;
    instance.scaling.set(
      scale * source.scaling.x,
      scale * source.scaling.y,
      scale * source.scaling.z,
    );
    // pivot_y already includes the manifest y_offset (the loader re-pivots
    // the wrapper so the model bottom sits at y_offset in world space).
    instance.position.set(
      tileToWorldX(p.x) + (record.pivot_x ?? 0),
      (record.pivot_y ?? 0),
      tileToWorldZ(p.y) + (record.pivot_z ?? 0),
    );
    instance.rotation.y = rotationY;

    this.props.push({
      instance, x: p.x, y: p.y, glbKey: p.glb_key, propType: p.prop_type,
      blocking: p.blocking !== false,
    });
  }

  syncProps(revealedSet) {
    for (const p of this.props) {
      p.instance.isVisible = revealedSet.has(`${p.x},${p.y}`);
    }
  }

  _makeDepositMesh(amount) {
    const root = new TransformNode(`deposit`, this.scene);
    root.isPickable = false;
    const mat = this.materials.depositAmber;
    const crystalA = MeshBuilder.CreateBox('deposit-crystal-a', { width: 0.34, height: 0.52, depth: 0.34 }, this.scene);
    crystalA.position.set(-0.08, 0.26, 0);
    crystalA.material = mat;
    crystalA.parent = root;
    crystalA.castShadows = true;
    crystalA.isPickable = false;
    const crystalB = MeshBuilder.CreateBox('deposit-crystal-b', { width: 0.2, height: 0.38, depth: 0.2 }, this.scene);
    crystalB.position.set(0.18, 0.19, 0.08);
    crystalB.material = mat;
    crystalB.parent = root;
    crystalB.castShadows = true;
    crystalB.isPickable = false;
    const base = MeshBuilder.CreateCylinder('deposit-base', { diameter: 0.58, height: 0.1, tessellation: 12 }, this.scene);
    base.position.y = 0.05;
    base.material = mat;
    base.parent = root;
    base.isPickable = false;
    root._ownMeshes = [crystalA, crystalB, base];
    root.name = `deposit-${amount}`;
    return root;
  }

  syncDeposits(revealedSet) {
    for (const d of this.deposits) {
      d.mesh.isVisible = revealedSet.has(`${d.x},${d.y}`);
    }
  }

  syncObstacles(revealedSet) {
    for (const o of this.obstacles) {
      let visible = false;
      for (let dy = 0; dy < o.h && !visible; dy++) {
        for (let dx = 0; dx < o.w && !visible; dx++) {
          if (revealedSet.has(`${o.x + dx},${o.y + dy}`)) visible = true;
        }
      }
      o.mesh.isVisible = visible;
    }
  }

  /* ---------------------------------------------------------- core */

  _disposeCore() {
    if (!this.coreEntity) return;
    try {
      if (this.coreEntity.clone) this.scene.stopAnimation(this.coreEntity.clone);
      this.scene.stopAnimation(this.coreEntity.root);
    } catch (_) { /* noop */ }
    this._removeGlowMeshes(this.coreEntity.glowMeshes);
    this.coreEntity.glowMeshes = null;
    if (this.coreEntity.light) {
      try { this.coreEntity.light.dispose(); } catch (_) { /* noop */ }
      this.coreEntity.light = null;
    }
    try { this.coreEntity.root.dispose(); } catch (_) { /* noop */ }
    this.coreEntity = null;
  }

  syncCore(core, asset) {
    if (this.coreEntity && this.coreEntity.asset === asset) {
      this.coreEntity.root.position.set(tileToWorldX(core.x), 0, tileToWorldZ(core.y));
      this.coreEntity.hpRatio = core.hp / Math.max(1, core.max_hp);
      if (this.coreEntity.light) this.coreEntity.light.position.set(0, 1.05, 0);
      return;
    }

    this._disposeCore();
    const root = new TransformNode('core', this.scene);
    root.position.set(tileToWorldX(core.x), 0, tileToWorldZ(core.y));

    const cloned = asset ? this._cloneAssetRoot(asset, 'core-body') : null;
    if (cloned) {
      cloned.parent = root;
      // The clone keeps the wrapper's bottom-pivot position baked in by the
      // asset loader — do NOT re-zero it — so the model sits flush on the ground.
      this.coreEntityClone = cloned;
    } else {
      // procedural fallback
      const mat = this._newMat('core-fallback-mat', new Color3(0.05, 0.10, 0.06), new Color3(0.08, 0.9, 0.38), 1.0);
      const base = MeshBuilder.CreateCylinder('core-base', { diameter: 0.68, height: 0.4, tessellation: 16 }, this.scene);
      base.position.y = 0.2;
      base.material = mat;
      base.parent = root;
      base.castShadows = true;
      base.isPickable = false;
      const shaft = MeshBuilder.CreateCylinder('core-shaft', { diameter: 0.3, height: 0.58, tessellation: 12 }, this.scene);
      shaft.position.y = 0.69;
      shaft.material = mat;
      shaft.parent = root;
      shaft.castShadows = true;
      shaft.isPickable = false;
      const tip = MeshBuilder.CreateSphere('core-tip', { diameter: 0.2, segments: 8 }, this.scene);
      tip.position.y = 1.06;
      tip.material = mat;
      tip.parent = root;
      tip.isPickable = false;
    }

    // Neon-green reactor core light — the core vents and nearby towers catch it.
    const light = new PointLight('core-reactor-light', new Vector3(0, 1.05, 0), this.scene);
    light.parent = root;
    light.diffuse = new Color3(0.0, 1.0, 0.4);
    light.specular = new Color3(0.0, 0.75, 0.3);
    light.intensity = 1.9;
    light.range = 9;
    light.position = new Vector3(0, 1.05, 0);

    const ringMat = this._newMat('core-ring-mat', new Color3(1.0, 0.62, 0.1), new Color3(0.85, 0.5, 0.08), 0.2);
    const ring = MeshBuilder.CreateTorus('core-ring', { diameter: 1.4, thickness: 0.04, tessellation: 48 }, this.scene);
    ring.material = ringMat;
    ring.position.y = 0.05;
    ring.parent = root;
    ring.isPickable = false;

    const disc = MeshBuilder.CreateDisc('core-disc', { radius: 1.25, tessellation: 32, sideOrientation: 2 }, this.scene);
    disc.material = this._newMat('core-disc-mat', new Color3(0.55, 0.33, 0.05), new Color3(0.55, 0.33, 0.05), 0.08);
    disc.rotation.x = -Math.PI / 2;
    disc.position.y = 0.03;
    disc.parent = root;
    disc.isPickable = false;

    const glowMeshes = this._glowRoot(root);
    // the fallback-mesh path glows the same way (Meshes are children of root)
    this.coreEntity = {
      root,
      asset,
      ring,
      ringMat,
      disc,
      hpRatio: core.hp / Math.max(1, core.max_hp),
      clone: this.coreEntityClone ?? null,
      light,
      glowMeshes,
    };
    this.coreEntityClone = null;
  }

  /* ---------------------------------------------------------- buildings */

  syncBuildings(buildings, selectedId) {
    const keepIds = new Set();

    for (const b of buildings) {
      keepIds.add(b.id);
      const tier = this.config?.building_defs?.[b.type]?.tiers?.[String(b.level)] ?? null;
      const def = this.config?.building_defs?.[b.type] ?? null;
      const glbKey = tier?.glb_key ?? null;
      const asset = glbKey ? this.assets.get(glbKey) : null;

      let entity = this.buildings.get(b.id);
      if (entity && entity.asset !== asset) {
        // asset arrived (or was re-loaded) — rebuild with the new root
        this._disposeBuilding(entity);
        this.buildings.delete(b.id);
        entity = null;
      }
      if (!entity) {
        entity = this._createBuilding(b, tier, asset);
        this.buildings.set(b.id, entity);
      }

      entity.hpRatio = b.hp / Math.max(1, b.max_hp);
      entity.attackRange = tier ? tier.attack_range : 0.0;
      entity.visionRadius = tier ? tier.vision_radius : 0.0;

      if (entity.head) {
        // The server's authoritative aim is kept separately: turret FX
        // override targetWorldYaw with the idle scan sweep when no zombie is
        // in range, and snap onto the server aim the instant one is.
        entity.serverAimYaw = this._aimToWorldYaw(b.aim_angle ?? 0.0);
        if (!entity.turretFx) entity.targetWorldYaw = entity.serverAimYaw;
      }

      // Combat turrets get the idle-glow / scan / recoil rig once their
      // attack range is known (tier data arrives with the first sync).
      if (!entity.turretFx && entity.attackRange > 0 && entity.head) {
        this._ensureTurretFx(entity);
      }

      if (entity.attackRange > 0 && !entity.rangeDisc) {
        this._createRangeRings(entity, entity.attackRange);
      } else if (entity.attackRange <= 0 && entity.rangeDisc) {
        this._disposeRangeRings(entity);
      }

      const isSelected = selectedId === b.id;
      if (isSelected && !entity.selectedGroup) this._createSelectionRings(entity);
      if (!isSelected && entity.selectedGroup) this._disposeSelectionRings(entity);
    }

    for (const [id, entity] of [...this.buildings.entries()]) {
      if (!keepIds.has(id)) {
        this._disposeBuilding(entity);
        this.buildings.delete(id);
      }
    }

    this.selectedId = selectedId;
  }

  /**
   * Exact world-space yaw for a building.
   *
   * Backend convention (simulation.py): aim_angle = atan2(dz, dx) in tile space,
   * where dx = zombie.x − (b.x + 0.5) and dz = zombie.y − (b.y + 0.5). Tile space
   * maps to world space 1:1 (constant offset cancels), so the world direction is
   * (cos a, 0, sin a). Babylon's yaw (rotation.y) is the yaw of the forward (+Z)
   * axis — forward = (sin yaw, 0, cos yaw) — so the world yaw that points +Z
   * along that direction is atan2(cos a, sin a) = π/2 − a.
   *
   * The manifest rotation_y offset is NOT added here: it is baked into the
   * cloned .glb root's rotationQuaternion, and the head's local yaw is derived
   * from the measured parent world yaw (see _measureNodeYaw / _createBuilding).
   */
  _aimToWorldYaw(aimAngle) {
    return Math.PI / 2 - aimAngle;
  }

  /**
   * Exact world-space yaw of a node's forward (+Z) axis, measured from its
   * (forced) world matrix — never trusts an assumed hierarchy or AUTO bake.
   */
  _measureNodeYaw(node) {
    node.computeWorldMatrix(true);
    const m = node.getWorldMatrix();
    if (m && Vector3.TransformCoordinates) {
      const fwd = Vector3.TransformCoordinates(new Vector3(0, 0, 1), m);
      return Math.atan2(fwd.x, fwd.z);
    }
    const q = node.rotationQuaternion ?? null;
    if (q) return q.toEulerAngles().y;
    return node.rotation?.y ?? 0;
  }

  _createBuilding(b, tier, asset) {
    const root = new TransformNode(`building-${b.id}`, this.scene);
    root.position.set(tileToWorldX(b.x), 0, tileToWorldZ(b.y));

    let head = null;

    if (asset) {
      const cloned = this._cloneAssetRoot(asset, `building-${b.id}-body`);
      cloned.parent = root;
      root._cloneRef = cloned;
      // Resolve the turret head in the cloned hierarchy. Clone children keep
      // the originals' names prefixed with '<clone root>.', so match the
      // basename, and prefer the explicit "head" match so a wrapper node or
      // a similarly-named mesh can never land in the rotating slot.
      const headName = asset.head?.name ?? null;
      const cloneNodes = cloned.getChildTransformNodes(true);
      const want = (headName ?? 'head').toLowerCase();
      if (headName) {
        head = cloneNodes.find(
          (n) => n.name === headName || n.name.endsWith(`.${headName}`) || n.name.toLowerCase().includes(want),
        ) ?? null;
      }
      if (!head) {
        head = cloneNodes.find((n) => (n.name ?? '').toLowerCase().includes('head')) ?? null;
      }
      if (!head) {
        head = cloneNodes.find(
          (n) => /(head|turret|gun|barrel|muzzle)/i.test(n.name ?? ''),
        ) ?? null;
      }
      root._headSource = head;
    } else {
      // procedural fallback (mirrors _buildFallback shape, but standalone)
      const mat = this._newMat(`building-fallback-${b.id}`, new Color3(0.08, 0.11, 0.09), new Color3(0.1, 0.75, 0.35), 1.0);
      const body = MeshBuilder.CreateBox(`building-${b.id}-body`, { width: 0.6, height: 0.55, depth: 0.6 }, this.scene);
      body.position.y = 0.28;
      body.material = mat;
      body.parent = root;
      body.castShadows = true;
      body.isPickable = false;
      const barrel = MeshBuilder.CreateCylinder(`building-${b.id}-head`, { diameter: 0.3, height: 0.45, tessellation: 10 }, this.scene);
      barrel.position.y = 0.72;
      barrel.material = mat;
      barrel.parent = root;
      barrel.castShadows = true;
      barrel.isPickable = false;
      head = barrel;
    }

    // persistent range ring (created later in syncBuildings)
    const entity = {
      root,
      head,
      clone: root._cloneRef ?? null,
      asset,
      hpRatio: 1,
      attackRange: tier ? tier.attack_range : 0.0,
      visionRadius: tier ? tier.vision_radius : 0.0,
      targetWorldYaw: this._aimToWorldYaw(b.aim_angle ?? 0.0),
      rangeDisc: null,
      rangeRing: null,
      selectedGroup: null,
      visionDisc: null,
      visionRing: null,
    };

    // highlight selected halo
    entity.halo = this.materials.selected;
    return entity;
  }

  _createRangeRings(entity, range) {
    if (entity.rangeDisc) this._disposeRangeRings(entity);
    const disc = MeshBuilder.CreateDisc('range-disc', { radius: range, tessellation: 48, sideOrientation: 2 }, this.scene);
    disc.material = this.materials.rangeDiscMat;
    disc.rotation.x = -Math.PI / 2;
    disc.parent = entity.root;
    disc.position.y = 0.06;
    disc.isPickable = false;
    const ring = MeshBuilder.CreateTorus('range-ring', { diameter: range * 2, thickness: 0.05, tessellation: 64 }, this.scene);
    ring.material = this.materials.rangeGreen;
    ring.parent = entity.root;
    ring.position.y = 0.06;
    ring.isPickable = false;
    entity.rangeDisc = disc;
    entity.rangeRing = ring;
  }

  _disposeRangeRings(entity) {
    if (entity.rangeDisc) { try { entity.rangeDisc.dispose(); } catch (_) { /* noop */ } }
    if (entity.rangeRing) { try { entity.rangeRing.dispose(); } catch (_) { /* noop */ } }
    entity.rangeDisc = null;
    entity.rangeRing = null;
  }

  _createSelectionRings(entity) {
    if (entity.selectedGroup) this._disposeSelectionRings(entity);
    const group = new TransformNode('selection-rings', this.scene);
    group.parent = entity.root;
    group.position.y = 0.075;

    if (entity.attackRange > 0) {
      const disc = MeshBuilder.CreateDisc('sel-range-disc', { radius: entity.attackRange, tessellation: 48, sideOrientation: 2 }, this.scene);
      disc.material = this.materials.selected;
      disc.rotation.x = -Math.PI / 2;
      disc.parent = group;
      disc.isPickable = false;
      const ring = MeshBuilder.CreateTorus('sel-range-ring', { diameter: entity.attackRange * 2, thickness: 0.075, tessellation: 64 }, this.scene);
      ring.material = this.materials.selected;
      ring.parent = group;
      ring.isPickable = false;
    }
    if (entity.visionRadius > 0) {
      const vDisc = MeshBuilder.CreateDisc('sel-vision-disc', { radius: entity.visionRadius, tessellation: 48, sideOrientation: 2 }, this.scene);
      vDisc.material = this.materials.vision;
      vDisc.rotation.x = -Math.PI / 2;
      vDisc.parent = group;
      vDisc.isPickable = false;
      const vRing = MeshBuilder.CreateTorus('sel-vision-ring', { diameter: entity.visionRadius * 2, thickness: 0.035, tessellation: 64 }, this.scene);
      vRing.material = this.materials.vision;
      vRing.parent = group;
      vRing.isPickable = false;
    }
    entity.selectedGroup = group;
  }

  _disposeSelectionRings(entity) {
    if (entity.selectedGroup) { try { entity.selectedGroup.dispose(); } catch (_) { /* noop */ } }
    entity.selectedGroup = null;
  }

  _disposeBuilding(entity) {
    this._disposeRangeRings(entity);
    this._disposeSelectionRings(entity);
    this._disposeTurretFx(entity);
    try {
      if (entity.clone) this.scene.stopAnimation(entity.clone);
      if (entity.head && entity.head !== entity.clone) this.scene.stopAnimation(entity.head);
      this.scene.stopAnimation(entity.root);
    } catch (_) { /* noop */ }
    try { entity.root.dispose(); } catch (_) { /* noop */ }
  }

  /** Play the fire animation on the turret head (if the .glb has one). */
  _tryFireAnimation(buildingId) {
    const entity = this.buildings.get(buildingId);
    if (!entity || !entity.head) return;
    const glbAsset = entity.asset?.animations?.fire;
    if (!glbAsset) return;
    try {
      this.scene.beginAnimation(
        entity.head,
        glbAsset.from,
        glbAsset.to,
        false,
        1,
        false,
        false,
      );
    } catch (_) { /* noop */ }
  }

  /* ---------------------------------------------------------- zombies */

  _ensureBatch(archetype) {
    if (this.zombieBatches.has(archetype)) return this.zombieBatches.get(archetype);
    // Prefer the glb asset when its configured tier maps to one — the source
    // mesh is then shared by every live zombie of this archetype.
    const glbKey = this.config?.zombie_types?.[archetype]?.glb_key ?? null;
    const asset = glbKey ? this.assets.get(glbKey) : null;
    // Loaded .glb assets only — procedural fallback records (multi-mesh shapes
    // we can't batch into a single InstancedMesh) fall through to capsules.
    if (asset && !asset.fallback && asset.meshes?.length) {
      const source = asset.meshes[0];
      const batch = {
        source,
        material: null,           // shared with the hidden asset root
        instances: new Map(),
        ownedSource: false,
        scale: asset.scale ?? 1.0,
        rotationY: asset.rotation_y ?? 0.0,
        pivotY: asset.pivot_y ?? 0.0,
        pivotX: asset.pivot_x ?? 0.0,
        pivotZ: asset.pivot_z ?? 0.0,
      };
      this.zombieBatches.set(archetype, batch);
      return batch;
    }
    const shape = ZOMBIE_SHAPES[archetype] ?? ZOMBIE_SHAPES.shambler;
    const material = this._newMat(`zombie-batch-mat-${archetype}`, shape.tint.clone().multiply(0.32), shape.tint.clone().multiply(0.62), 1.0);
    const source = MeshBuilder.CreateCapsule(`zombie-${archetype}-source`, {
      radius: shape.radius,
      height: shape.height,
      subdivisions: 2,
      tessellation: 12,
      orientation: new Vector3(0, 1, 0),
    }, this.scene);
    source.material = material;
    source.castShadows = true;
    source.isPickable = false;
    const batch = {
      source,
      material,
      instances: new Map(),
      ownedSource: true,
      scale: 1.0,
      rotationY: 0.0,
      pivotY: 0.0,
      pivotX: 0.0,
      pivotZ: 0.0,
    };
    this.zombieBatches.set(archetype, batch);
    return batch;
  }

  syncZombies(zombies, revealedSet = null) {
    const keepIds = new Set();
    const pollNow = this._now;

    for (const z of zombies) {
      const batch = this._ensureBatch(z.type);
      keepIds.add(z.id);
      let entity = batch.instances.get(z.id);

      const baseScale = ZOMBIE_SCALE[z.type] ?? 1.0;
      const scale = baseScale * (batch.scale ?? 1.0);
      if (!entity) {
        const instance = new InstancedMesh(`zombie-${z.id}`, batch.source);
        instance.isPickable = false;
        instance.castShadows = true;
        instance.scaling.setAll(scale);
        instance.rotation.y = (batch.rotationY ?? 0.0);
        instance.position.set(
          tileToWorldX(z.x) + (batch.pivotX ?? 0.0),
          (batch.pivotY ?? 0.0),
          tileToWorldZ(z.y) + (batch.pivotZ ?? 0.0),
        );
        const curPos = { x: z.x, y: z.y };
        entity = {
          instance,
          archetype: z.type,
          prev: { ...curPos },
          cur: { ...curPos },
          pollT: pollNow,
          scale,
          yaw: 0,
          targetYaw: 0,
          vx: z.vx,
          vy: z.vy,
          hitFlash: 0,
          flashMesh: null,
          bobPhase: Math.random() * Math.PI * 2,
        };
        batch.instances.set(z.id, entity);
      } else {
        // capture rendered position as the interpolation start
        entity.prev.x = entity._renderedX ?? entity.cur.x;
        entity.prev.y = entity._renderedY ?? entity.cur.y;
        entity.cur.x = z.x;
        entity.cur.y = z.y;
        entity.pollT = pollNow;
        entity.vx = z.vx;
        entity.vy = z.vy;
        entity.hitFlash = z.hit_flash ?? 0;
        if (Math.hypot(z.vx, z.vy) > 0.01) {
          entity.targetYaw = Math.atan2(z.vx, z.vy);
        }
      }
      if (revealedSet) {
        entity.instance.isVisible = revealedSet.has(`${Math.floor(z.x)},${Math.floor(z.y)}`);
        if (entity.flashMesh) entity.flashMesh.isVisible = entity.instance.isVisible;
      }
      entity.instance.scaling.setAll(entity.scale);
      entity.instance.rotation.y = entity.yaw + (batch.rotationY ?? 0.0);
    }

    for (const [archetype, batch] of this.zombieBatches) {
      for (const [id, entity] of [...batch.instances.entries()]) {
        if (!keepIds.has(id)) {
          try {
            if (entity.flashMesh) {
              if (entity.flashMesh.material) entity.flashMesh.material.dispose();
              entity.flashMesh.dispose();
            }
          } catch (_) { /* noop */ }
          try { entity.instance.dispose(); } catch (_) { /* noop */ }
          batch.instances.delete(id);
        }
      }
    }
  }

  _updateZombieInstances(dt) {
    // World-space positions of every live zombie — turret FX use this for
    // the in-range scan/idle-sweep decision each frame.
    const liveZombies = [];
    for (const [, batch] of this.zombieBatches) {
      for (const [, entity] of batch.instances) {
        const elapsed = Math.min(1, (this._now - entity.pollT) / POLL_INTERVAL_SEC);
        const ix = entity.prev.x + (entity.cur.x - entity.prev.x) * elapsed;
        const iy = entity.prev.y + (entity.cur.y - entity.prev.y) * elapsed;
        entity._renderedX = ix;
        entity._renderedY = iy;
        liveZombies.push({ x: tileToWorldX(ix), z: tileToWorldZ(iy) });

        // shortest-arc yaw smoothing
        let dy = entity.targetYaw - entity.yaw;
        while (dy > Math.PI) dy -= Math.PI * 2;
        while (dy < -Math.PI) dy += Math.PI * 2;
        entity.yaw += dy * Math.min(1, dt * 10);
        entity.instance.rotation.y = entity.yaw + (batch.rotationY ?? 0.0);

        const bob = Math.sin(this._now * 6.4 + entity.bobPhase) * 0.025;
        entity.instance.position.set(
          tileToWorldX(ix) + (batch.pivotX ?? 0.0),
          (batch.pivotY ?? 0.0) + bob,
          tileToWorldZ(iy) + (batch.pivotZ ?? 0.0),
        );

        // hit-flash overlay
        if (entity.hitFlash > 0 || entity.flashMesh) {
          if (!entity.flashMesh) {
            const flash = MeshBuilder.CreateSphere('zombie-flash', { diameter: 0.5, segments: 6 }, this.scene);
            flash.material = this._newMat(`flash-${entity.instance?.uniqueId ?? 'zombie'}`, new Color3(1.0, 0.95, 0.75), new Color3(1.0, 0.9, 0.55), 0.0);
            flash.isPickable = false;
            entity.flashMesh = flash;
          }
          if (entity.hitFlash > 0 && entity.instance.isVisible) {
            const s = 0.35 + entity.hitFlash * 0.55;
            entity.flashMesh.scaling.setAll(s);
            entity.flashMesh.position.set(tileToWorldX(ix), 0.42, tileToWorldZ(iy));
            entity.flashMesh.material.alpha = Math.min(1, entity.hitFlash * 0.95);
            entity.flashMesh.isVisible = true;
          } else {
            entity.flashMesh.isVisible = false;
          }
        }
      }
    }
    this._liveZombies = liveZombies;
  }

  /* ------------------------------------------------- turret combat FX */

  /**
   * Attach the idle-glow / scan / recoil rig to a combat turret:
   *   - an emissive neon-green optic sphere at the barrel tip (breathes with
   *     sin(t * 2.5) even while idle, registered with the GlowLayer at the
   *     layer's restrained intensity)
   *   - a short-range PointLight that pulses only on shots
   *   - spring state for the mechanical recoil kick + barrel pitch
   */
  _ensureTurretFx(entity) {
    if (entity.turretFx || !entity.head) return;
    const muzzleLocal = entity.asset?.muzzle_local ?? new Vector3(0, 0.06, 0.32);

    const mat = new StandardMaterial(
      `turret-optic-mat-${entity.root.uniqueId}`, this.scene);
    mat.diffuseColor = new Color3(0.02, 0.12, 0.06);
    mat.emissiveColor = Color3.FromHexString('#00ff66');
    mat.emissiveIntensity = 0.6;
    mat.specularColor = new Color3(0.1, 0.1, 0.1);
    mat.maxSimultaneousLights = 12;

    const optic = MeshBuilder.CreateSphere(
      `turret-optic-${entity.root.uniqueId}`, { diameter: 0.11, segments: 8 }, this.scene);
    optic.material = mat;
    optic.parent = entity.head;
    optic.position.copyFrom(muzzleLocal);
    optic.isPickable = false;

    const light = new PointLight(
      `turret-optic-light-${entity.root.uniqueId}`, Vector3.Zero(), this.scene);
    light.parent = entity.head;
    light.position.copyFrom(muzzleLocal);
    light.diffuse = Color3.FromHexString('#00ff66');
    light.specular = new Color3(0.15, 0.8, 0.4);
    light.intensity = 0.12;
    light.range = 2.6;

    entity.turretFx = {
      optic,
      mat,
      light,
      glowMeshes: this._glowMesh(optic),
      phase: Math.random() * Math.PI * 2,
      kick: 0,
      kickVel: 0,
      pitch: 0,
      pitchVel: 0,
      prevPitch: 0,
      flashT: -1,
      headRest: entity.head.position.clone(),
      idleBaseYaw: entity.targetWorldYaw ?? 0,
      hadTarget: false,
    };
  }

  _disposeTurretFx(entity) {
    const fx = entity?.turretFx;
    if (!fx) return;
    this._removeGlowMeshes(fx.glowMeshes);
    try { fx.light.dispose(); } catch (_) { /* noop */ }
    try { fx.optic.dispose(); } catch (_) { /* noop */ }
    try { fx.mat.dispose(); } catch (_) { /* noop */ }
    entity.turretFx = null;
  }

  /** True when any live zombie sits inside the turret's attack range. */
  _hasTargetInRange(entity) {
    if (!entity.attackRange || entity.attackRange <= 0) return false;
    const rx = entity.root.position.x;
    const rz = entity.root.position.z;
    const limit = entity.attackRange + 0.4;
    const limitSq = limit * limit;
    for (const z of this._liveZombies ?? []) {
      const dx = z.x - rx;
      const dz = z.z - rz;
      if (dx * dx + dz * dz <= limitSq) return true;
    }
    return false;
  }

  /**
   * One shot fired: impulse the recoil spring (kick back along the firing
   * axis, pitch the nose up), spike the muzzle flash and eject micro-sparks
   * from the barrel vents.
   */
  _triggerTurretShot(buildingId) {
    const entity = this.buildings.get(buildingId);
    const fx = entity?.turretFx;
    if (!fx) return;
    // Spring: omega = sqrt(560) ≈ 23.7 rad/s, ~9% underdamped. Impulses
    // v0/omega peak at ≈0.14u kick and ≈0.08rad pitch, settling in ~0.18s.
    fx.kickVel = -3.4;
    fx.pitchVel = 1.9;
    fx.flashT = 0;
    this._spawnMuzzleSparks(fx);
  }

  /** Brief emissive sparks ejecting from the barrel vents on each shot. */
  _spawnMuzzleSparks(fx) {
    const origin = fx.optic.getAbsolutePosition().clone();
    const sparks = [];
    for (let i = 0; i < 5; i++) {
      const spark = MeshBuilder.CreateSphere(
        `turret-vent-spark-${this._now}-${i}`, { diameter: 0.028, segments: 4 }, this.scene);
      const mat = new StandardMaterial(`turret-vent-spark-mat-${this._now}-${i}`, this.scene);
      mat.emissiveColor = new Color3(1.0, 0.86, 0.42);
      mat.disableLighting = true;
      spark.material = mat;
      spark.position.copyFrom(origin);
      spark.isPickable = false;
      const ang = Math.random() * Math.PI * 2;
      const speed = 0.5 + Math.random() * 0.9;
      sparks.push({
        mesh: spark,
        mat,
        vel: new Vector3(
          Math.cos(ang) * speed,
          0.9 + Math.random() * 1.1,
          Math.sin(ang) * speed,
        ),
      });
    }
    const life = 0.28;
    let lastT = this._now;
    const entry = {
      createdAt: this._now,
      duration: life,
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const dt = Math.min(0.05, Math.max(0, this._now - lastT));
        lastT = this._now;
        const k = Math.min(1, elapsed / life);
        try {
          for (const s of sparks) {
            s.vel.y -= 6.5 * dt;
            s.mesh.position.addInPlace(s.vel.scale(dt));
            s.mesh.scaling.setAll(Math.max(0.05, 1 - k));
            s.mat.alpha = Math.max(0, 1 - k * 1.15);
          }
        } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        for (const s of sparks) {
          try { s.mesh.dispose(); } catch (_) { /* noop */ }
          try { s.mat.dispose(); } catch (_) { /* noop */ }
        }
      },
    };
    entry.glowRegistered = [];
    for (const s of sparks) entry.glowRegistered.push(...this._glowMesh(s.mesh));
    this.effects.push(entry);
  }

  /**
   * Per-frame turret FX: recoil spring integration, positional kick along
   * the firing axis, barrel pitch, breathing idle glow and muzzle-flash
   * spike (~0.12s) with its PointLight pulse.
   */
  _updateTurretFx(entity, fx, dt) {
    const head = entity.head;
    if (!head) return;

    // Critically-ish damped spring (slightly underdamped → mechanical settle).
    const k = 560;
    const c = 2 * Math.sqrt(k) * 0.9;
    fx.kickVel += (-k * fx.kick - c * fx.kickVel) * dt;
    fx.kick += fx.kickVel * dt;
    fx.pitchVel += (-k * fx.pitch - c * fx.pitchVel) * dt;
    fx.pitch += fx.pitchVel * dt;
    fx.kick = Math.max(-0.22, Math.min(0.06, fx.kick));
    fx.pitch = Math.max(-0.12, Math.min(0.14, fx.pitch));

    // Positional kick: back along the head's world firing axis, expressed in
    // the head's parent frame (robust to any wrapper/clone transform).
    const yaw = this._measureNodeYaw(head);
    const offsetWorld = new Vector3(Math.sin(yaw), 0, Math.cos(yaw)).scale(-fx.kick);
    const parent = head.parent;
    if (parent && parent.getWorldMatrix) {
      const inv = parent.getWorldMatrix().clone();
      inv.invert();
      head.position.copyFrom(fx.headRest)
        .addInPlace(Vector3.TransformCoordinates(offsetWorld, inv));
    } else {
      head.position.copyFrom(fx.headRest).addInPlace(offsetWorld);
    }

    // Barrel pitch: strip the previous pitch, apply the current one in the
    // head-local frame (after yaw) so it never accumulates across frames.
    let q = head.rotationQuaternion ?? Quaternion.Identity();
    if (fx.prevPitch !== 0) {
      q = q.multiply(Quaternion.RotationAxis(new Vector3(1, 0, 0), -fx.prevPitch));
    }
    if (fx.pitch !== 0) {
      q = q.multiply(Quaternion.RotationAxis(new Vector3(1, 0, 0), fx.pitch));
    }
    fx.prevPitch = fx.pitch;
    head.rotationQuaternion = q.normalize();

    // Breathing idle glow: soft neon-green readiness pulse even while idle.
    const breathe = 0.75 + 0.45 * Math.sin(this._now * 2.5 + fx.phase);
    if (fx.flashT >= 0) {
      // Muzzle flash spike for ~0.12s on each shot.
      fx.flashT += dt;
      const flashLife = 0.12;
      if (fx.flashT < flashLife) {
        const s = 1 - fx.flashT / flashLife;
        fx.mat.emissiveIntensity = 0.6 + 5.5 * s;
        fx.optic.scaling.setAll(1 + 2.6 * s);
        fx.light.intensity = 0.12 + 2.4 * s;
      } else {
        fx.flashT = -1;
        fx.mat.emissiveIntensity = breathe;
        fx.optic.scaling.setAll(1);
        fx.light.intensity = 0.12;
      }
    } else {
      fx.mat.emissiveIntensity = breathe;
      fx.optic.scaling.setAll(0.9 + 0.18 * breathe);
      fx.light.intensity = 0.09 + 0.07 * breathe;
    }
  }

  _updateBuildingHeads(dt) {
    for (const [, entity] of this.buildings) {
      if (!entity.head) continue;
      const fx = entity.turretFx;

      if (fx) {
        // Tactical radar scan when idle: ±20° gentle oscillation around the
        // last authoritative aim; snap onto the server aim the instant a
        // zombie enters attack range.
        const hasTarget = this._hasTargetInRange(entity);
        if (hasTarget) {
          fx.hadTarget = true;
          if (entity.serverAimYaw !== undefined) {
            entity.targetWorldYaw = entity.serverAimYaw;
          }
        } else {
          fx.hadTarget = false;
          if (entity.serverAimYaw !== undefined) fx.idleBaseYaw = entity.serverAimYaw;
          entity.targetWorldYaw = fx.idleBaseYaw
            + 0.349 * Math.sin(this._now * 0.55 + fx.phase);
        }
      }

      if (entity.targetWorldYaw !== undefined) {
        // Apply the delta in the head's LOCAL frame: a world yaw of the head
        // is the sum of every yaw-only ancestor, so rotating about the head's
        // own Y axis by the shortest arc toward the target rotates the beam
        // along the exact world direction — regardless of the AUTO handedness
        // conversion, manifest rotation_y, or any wrapper hierarchy.
        const currentYaw = this._measureNodeYaw(entity.head);
        let dy = wrapAngle(entity.targetWorldYaw - currentYaw);
        if (Math.abs(dy) > 0.000001) {
          // Faster turn-rate while locked on target so the snap reads crisp.
          const rate = fx && fx.hadTarget ? 26 : 14;
          const delta = dy * Math.min(1, dt * rate);
          const local = entity.head.rotationQuaternion ?? Quaternion.Identity();
          entity.head.rotationQuaternion = Quaternion.RotationYawPitchRoll(delta, 0, 0).multiply(local);
          entity.head.rotationQuaternion.normalize();
        }
      }

      if (fx) this._updateTurretFx(entity, fx, dt);

      // attack-range ring pulse
      if (entity.rangeDisc && entity.attackRange > 0) {
        const pulse = 1.0 + 0.025 * Math.sin(this._now * 2.2 + entity.root.uniqueId);
        entity.rangeDisc.scaling.setAll(pulse);
        entity.rangeRing.scaling.setAll(pulse);
      }
      // selection rings pulse
      if (entity.selectedGroup) {
        entity.selectedGroup.scaling.setAll(1.0 + 0.02 * Math.sin(this._now * 3.1 + entity.root.uniqueId));
      }
    }
  }

  _updateCore(dt) {
    if (!this.coreEntity) return;
    const pulse = 1.0 + 0.06 * Math.sin(this._now * 2.6);
    if (this.coreEntity.light) {
      this.coreEntity.light.intensity = 1.85 + 0.75 * Math.sin(this._now * 2.4);
    }
    if (this.coreEntity.ring) {
      this.coreEntity.ring.scaling.setAll(pulse);
      this.coreEntity.ringMat.alpha = 0.16 + 0.10 * Math.sin(this._now * 2.6);
    }
    if (this.coreEntity.disc) {
      this.coreEntity.disc.scaling.setAll(pulse);
      const discMat = this.coreEntity.disc.material;
      if (discMat) discMat.alpha = 0.06 + 0.035 * Math.sin(this._now * 2.6);
    }
  }

  _updateThreatMarkers() {
    for (const marker of this.threatMarkers) {
      const root = marker.mesh;
      const pulse = 1.0 + 0.18 * Math.sin(this._now * 3.4 + marker.phase);
      root.rotation.y = this._now * 0.9 + marker.phase;
      const child = root.getChildMeshes(false)[0];
      if (child) {
        child.scaling.set(pulse, 1.05 + 0.25 * Math.sin(this._now * 3.4 + marker.phase), pulse);
        if (child.material) child.material.alpha = 0.55 + 0.35 * Math.sin(this._now * 3.4 + marker.phase);
      }
    }
  }

  /* ---------------------------------------------------------- events */

  syncEvents(events, state) {
    for (const ev of events ?? []) {
      if (ev.event === 'hit') this._spawnHitEffect(ev, state);
      else if (ev.event === 'kill') this._spawnKillEffect(ev, state);
      else if (ev.event === 'structure_damaged') this._spawnStructuralEffect(ev, state);
      else if (ev.event === 'core_damaged') this._spawnCoreEffect(ev);
    }
  }

  _findBuilding(id, state) {
    return (state?.buildings ?? []).find((b) => b.id === id) ?? null;
  }

  _findZombie(id, state) {
    return (state?.zombies ?? []).find((z) => z.id === id) ?? null;
  }

  /** Orient a Y-axis-aligned mesh (e.g. a cylinder beam) along a direction. */
  _alignAlongDirection(mesh, dir) {
    const up = new Vector3(0, 1, 0);
    const dot = up.dot(dir);
    if (dot > 0.99999) return; // already aligned with +Y
    if (dot < -0.99999) {
      // straight down — flip local +Y to world -Y about the X axis
      mesh.rotationQuaternion = Quaternion.RotationAxis(new Vector3(1, 0, 0), Math.PI);
      return;
    }
    const axis = up.cross(dir).normalize();
    mesh.rotationQuaternion = Quaternion.RotationAxis(axis, Math.acos(dot));
  }

  _spawnHitEffect(ev, state) {
    const b = this._findBuilding(ev.source_id, state);
    if (!b) return;
    this._tryFireAnimation(b.id);
    // Mechanical recoil kick + muzzle flash spike + vent sparks.
    this._triggerTurretShot(ev.source_id);
    const zombie = this._findZombie(ev.target_id, state);
    // zombie may be gone (killed) — fall back to last event location via target zombie or nothing
    // we simply skip the beam if the zombie is already dead (it was caught in flight)
    if (!zombie) return;

    const isPulse = b.type === 'PulseCannon';
    const startX = tileToWorldX(b.x);
    const startZ = tileToWorldZ(b.y);
    const endX = tileToWorldX(zombie.x);
    const endZ = tileToWorldZ(zombie.y);

    // Horizontal direction (world space) from the turret to the zombie.
    const dirX = endX - startX;
    const dirZ = endZ - startZ;
    const horiz = Math.hypot(dirX, dirZ) || 1e-6;

    // Beam origin: the turret rig's actual muzzle tip when available, else a
    // fixed barrel-tip offset so fallback meshes still fire coherently.
    const turretFx = this.buildings.get(ev.source_id)?.turretFx ?? null;
    let muzzleWorld = null;
    if (turretFx) {
      try { muzzleWorld = turretFx.optic.getAbsolutePosition(); } catch (_) { muzzleWorld = null; }
    }
    const start = muzzleWorld
      ? { x: muzzleWorld.x, y: muzzleWorld.y, z: muzzleWorld.z }
      : {
          x: startX + (dirX / horiz) * 0.38,
          y: 0.65,
          z: startZ + (dirZ / horiz) * 0.38,
        };
    // Impact — the zombie's center mass (y ~ 0.45)
    const impact = { x: endX, y: 0.45, z: endZ };

    const dx = impact.x - start.x;
    const dy = impact.y - start.y;
    const dz = impact.z - start.z;
    const length = Math.hypot(dx, dy, dz) || 1e-6;
    const dir = new Vector3(dx, dy, dz).normalize();
    const midX = (start.x + impact.x) / 2;
    const midY = (start.y + impact.y) / 2;
    const midZ = (start.z + impact.z) / 2;

    // Laser beam: bright white-hot core wrapped in a translucent neon-green
    // outer sheath, fired from the barrel tip into the target's center mass.
    const core = MeshBuilder.CreateCylinder('laser-ray-core', {
      diameter: isPulse ? 0.07 : 0.05,
      height: length,
      tessellation: 8,
    }, this.scene);
    const coreMat = new StandardMaterial('laser-ray-core-mat', this.scene);
    coreMat.diffuseColor = new Color3(1.0, 1.0, 0.96);
    coreMat.emissiveColor = new Color3(1.0, 0.99, 0.92);
    coreMat.disableLighting = true;
    core.material = coreMat;
    core.position.set(midX, midY, midZ);
    this._alignAlongDirection(core, dir);
    core.isPickable = false;

    const sheath = MeshBuilder.CreateCylinder('laser-ray-sheath', {
      diameter: isPulse ? 0.2 : 0.13,
      height: length,
      tessellation: 10,
    }, this.scene);
    const sheathMat = new StandardMaterial('laser-ray-sheath-mat', this.scene);
    sheathMat.diffuseColor = new Color3(0.0, 0.9, 0.36);
    sheathMat.emissiveColor = new Color3(0.0, 0.85, 0.34);
    sheathMat.disableLighting = true;
    sheathMat.alpha = 0.5;
    sheathMat.backFaceCulling = false;
    sheath.material = sheathMat;
    sheath.position.set(midX, midY, midZ);
    this._alignAlongDirection(sheath, dir);
    sheath.isPickable = false;

    // Bright muzzle flash sphere at the barrel tip
    const muzzle = MeshBuilder.CreateSphere('muzzle-flash', { diameter: 0.22, segments: 8 }, this.scene);
    const muzzleMat = new StandardMaterial('muzzle-mat', this.scene);
    muzzleMat.diffuseColor = new Color3(0.75, 1.0, 0.85);
    muzzleMat.emissiveColor = new Color3(0.55, 1.0, 0.7);
    muzzleMat.disableLighting = true;
    muzzle.material = muzzleMat;
    muzzle.position.set(start.x, start.y, start.z);
    muzzle.isPickable = false;

    // Spark burst at the impact point — glowing streaks radiating outward
    const sparkMat = new StandardMaterial('spark-mat', this.scene);
    sparkMat.diffuseColor = new Color3(1.0, 0.92, 0.55);
    sparkMat.emissiveColor = new Color3(0.95, 0.8, 0.35);
    sparkMat.disableLighting = true;
    const sparkMeshes = [];
    for (let i = 0; i < 6; i++) {
      const ang = (i / 6) * Math.PI * 2 + 0.35;
      const spark = MeshBuilder.CreateCylinder('spark', { diameter: 0.04, height: 0.36, tessellation: 5 }, this.scene);
      spark.material = sparkMat;
      spark.position.set(
        impact.x + Math.cos(ang) * 0.08,
        impact.y,
        impact.z + Math.sin(ang) * 0.08,
      );
      spark.rotation.z = Math.PI / 2.2;
      spark.rotation.y = -ang;
      spark.isPickable = false;
      sparkMeshes.push(spark);
    }
    const sparkCore = MeshBuilder.CreateSphere('spark-core', { diameter: 0.2, segments: 6 }, this.scene);
    const sparkCoreMat = new StandardMaterial('spark-core-mat', this.scene);
    sparkCoreMat.diffuseColor = new Color3(1.0, 0.95, 0.6);
    sparkCoreMat.emissiveColor = new Color3(1.0, 0.9, 0.5);
    sparkCoreMat.disableLighting = true;
    sparkCore.material = sparkCoreMat;
    sparkCore.position.set(impact.x, impact.y, impact.z);
    sparkCore.isPickable = false;

    const life = 0.15; // beam fades cleanly over ~0.15s
    const materials = [coreMat, sheathMat, muzzleMat, sparkMat, sparkCoreMat];
    const meshes = [core, sheath, muzzle, sparkCore, ...sparkMeshes];
    const entry = {
      createdAt: this._now,
      duration: life,
      meshes,
      materials,
      glowRegistered: [],
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const k = Math.min(1, elapsed / life);
        try {
          coreMat.alpha = Math.max(0, 1 - k * 1.1);
          sheathMat.alpha = Math.max(0, 0.5 * (1 - k));
          muzzleMat.alpha = Math.max(0, 1 - k * 1.35);
          muzzle.scaling.setAll(1 + k * 0.9);
          sparkCoreMat.alpha = Math.max(0, 1 - k * 1.2);
          sparkCore.scaling.setAll(0.75 + k * 2.0);
          sparkMat.alpha = Math.max(0, 1 - k * 1.25);
          for (const spark of sparkMeshes) spark.scaling.setAll(0.9 + k * 1.5);
        } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        this._removeGlowMeshes(entry.glowRegistered);
        for (const mesh of meshes) { try { mesh.dispose(); } catch (_) { /* noop */ } }
        for (const mat of materials) { try { mat.dispose(); } catch (_) { /* noop */ } }
      },
    };
    // Neon register: beam / muzzle / sparks must bloom via the GlowLayer
    entry.glowRegistered = [];
    for (const mesh of meshes) entry.glowRegistered.push(...this._glowMesh(mesh));
    this.effects.push(entry);
  }

  _spawnKillEffect(ev, state) {
    const z = this._findZombie(ev.target_id, state);
    if (!z) return;

    const root = new TransformNode(`burst-${ev.target_id}`, this.scene);
    root.position.set(tileToWorldX(z.x), 0.35, tileToWorldZ(z.y));

    const mat = this._newMat('burst-mat', new Color3(1.0, 0.95, 0.75), new Color3(1.0, 0.9, 0.55), 0.95);
    const core = MeshBuilder.CreateSphere('burst-core', { diameter: 0.4, segments: 6 }, this.scene);
    core.material = mat;
    core.parent = root;
    core.isPickable = false;

    const rays = [];
    for (let i = 0; i < 8; i++) {
      const ang = (i / 8) * Math.PI * 2;
      const ray = MeshBuilder.CreateCylinder('burst-ray', { diameter: 0.05, height: 0.55, tessellation: 5 }, this.scene);
      ray.material = mat;
      ray.rotation.z = Math.PI / 2;
      ray.rotation.y = -ang;
      ray.position.set(Math.cos(ang) * 0.4, 0, Math.sin(ang) * 0.4);
      ray.parent = root;
      ray.isPickable = false;
      rays.push(ray);
    }

    const life = 0.45;
    const entry = {
      createdAt: this._now,
      duration: life,
      meshes: [root],
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const k = Math.min(1, elapsed / life);
        const r = 0.18 + k * 0.85;
        try {
          core.scaling.setAll(1 + k * 1.6);
          core.material.alpha = (1 - k) * 0.95;
          for (let i = 0; i < rays.length; i++) {
            const ang = (i / 8) * Math.PI * 2;
            rays[i].position.set(Math.cos(ang) * r, 0, Math.sin(ang) * r);
            rays[i].material.alpha = (1 - k) * 0.85;
          }
        } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        try { root.dispose(); } catch (_) { /* noop */ }
        try { mat.dispose(); } catch (_) { /* noop */ }
      },
    };
    this.effects.push(entry);

    if (ev.gold_gained > 0) {
      const popup = this._createTextPopup(`+${ev.gold_gained % 1 === 0 ? ev.gold_gained.toFixed(0) : ev.gold_gained.toFixed(1)}`);
      popup.position.set(tileToWorldX(z.x), 0.9, tileToWorldZ(z.y));
      const life2 = 1.05;
      const entry2 = {
        createdAt: this._now,
        duration: life2,
        meshes: [popup],
        update: () => {
          const elapsed = this._now - entry2.createdAt;
          const k = Math.min(1, elapsed / life2);
          try {
            popup.position.y = 0.9 + k * 0.85;
            popup._material.alpha = 1 - k;
          } catch (_) { /* noop */ }
          if (elapsed >= life2) entry2.done = true;
        },
        onDone: () => {
          try { popup.dispose(); } catch (_) { /* noop */ }
        },
      };
      this.effects.push(entry2);
    }
  }

  _createTextPopup(text) {
    const texture = new DynamicTexture(`popup-text-${Math.random().toString(36).slice(2)}`, 256, this.scene, true);
    texture.hasAlpha = true;
    const ctx = texture.getContext();
    ctx.clearRect(0, 0, 256, 64);
    ctx.font = 'bold 34px monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.strokeStyle = 'rgba(0,0,0,0.85)';
    ctx.lineWidth = 6;
    ctx.strokeText(text, 128, 32);
    ctx.fillStyle = '#ffd54f';
    ctx.fillText(text, 128, 32);
    texture.update();

    const mat = new StandardMaterial('popup-plane-mat', this.scene);
    mat.diffuseTexture = texture;
    mat.emissiveColor = new Color3(1.0, 0.85, 0.3);
    mat.disableLighting = true;
    mat.opacityTexture = texture; // use alpha from texture

    const plane = MeshBuilder.CreatePlane('popup-plane', { width: 1.5, height: 0.375 }, this.scene);
    plane.material = mat;
    plane.billboardMode = Mesh.BILLBOARDMODE_ALL;
    plane.isPickable = false;
    plane._material = mat; // attachment for fade
    return plane;
  }

  _spawnStructuralEffect(ev, state) {
    const b = this._findBuilding(ev.target_id, state);
    if (!b) return;
    const splatMat = this._newMat('splat-mat', new Color3(0.35, 0.85, 0.25), new Color3(0.25, 0.75, 0.15), 0.9);
    const splat = MeshBuilder.CreateSphere('splat', { diameter: 0.5, segments: 8 }, this.scene);
    splat.material = splatMat;
    splat.position.set(tileToWorldX(b.x), 0.45, tileToWorldZ(b.y));
    const life = 0.3;
    const entry = {
      createdAt: this._now,
      duration: life,
      meshes: [splat],
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const k = Math.min(1, elapsed / life);
        try { splat.scaling.setAll(0.5 + k * 1.3); splatMat.alpha = (1 - k) * 0.9; } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        try { splat.dispose(); } catch (_) { /* noop */ }
        try { splatMat.dispose(); } catch (_) { /* noop */ }
      },
    };
    this.effects.push(entry);
  }

  _spawnCoreEffect(ev) {
    if (!this.coreEntity) return;
    const flashMat = this._newMat('core-flash-mat', new Color3(0.95, 0.15, 0.18), new Color3(0.7, 0.1, 0.1), 0.9);
    const flash = MeshBuilder.CreateSphere('core-flash', { diameter: 0.9, segments: 8 }, this.scene);
    flash.material = flashMat;
    flash.parent = this.coreEntity.root;
    flash.position.set(0, 0.5, 0);
    const life = 0.5;
    const entry = {
      createdAt: this._now,
      duration: life,
      meshes: [flash],
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const k = Math.min(1, elapsed / life);
        try { flash.scaling.setAll(1 + k * 1.8); flashMat.alpha = (1 - k) * 0.9; } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        try { flash.dispose(); } catch (_) { /* noop */ }
        try { flashMat.dispose(); } catch (_) { /* noop */ }
      },
    };
    this.effects.push(entry);
  }

  /* ---------------------------------------------------------- threat markers */

  syncThreatMarkers(markers) {
    for (const marker of this.threatMarkers) {
      try {
        const cone = marker.mesh.getChildMeshes(false)[0];
        if (cone && cone.material) cone.material.dispose();
        marker.mesh.dispose();
      } catch (_) { /* noop */ }
    }
    this.threatMarkers = [];
    for (const marker of markers ?? []) {
      const mesh = this._createThreatMarker(marker);
      this.threatMarkers.push({ mesh, x: marker.x, y: marker.y, phase: Math.random() * Math.PI * 2 });
    }
  }

  _createThreatMarker(marker) {
    const root = new TransformNode(`threat-${marker.x}-${marker.y}`, this.scene);
    root.position.set(tileToWorldX(marker.x), 0, tileToWorldZ(marker.y));
    root.isPickable = false;
    const markerMat = this._newMat(`threat-mat-${marker.x}-${marker.y}`, new Color3(0.95, 0.15, 0.18), new Color3(0.7, 0.1, 0.1), 0.85);
    const cone = MeshBuilder.CreateCylinder('threat-cone', {
      diameter: 0.6, height: 1.05, tessellation: 10, diameterTop: 0.04,
    }, this.scene);
    cone.material = markerMat;
    cone.position.y = 0.55;
    cone.parent = root;
    cone.isPickable = false;
    cone.castShadows = false;
    return root;
  }

  /* --------------------------------------------------- ghost preview */

  _ensureGhost() {
    if (this._ghostGroup) return this._ghostGroup;
    const group = new TransformNode('ghost-preview', this.scene);
    group.isPickable = false;

    const mkMat = (name, hex, alpha) => {
      const m = new StandardMaterial(name, this.scene);
      m.diffuseColor = Color3.FromHexString(hex);
      m.emissiveColor = Color3.FromHexString(hex);
      m.alpha = alpha;
      m.unlit = true;
      m.disableLighting = true;
      return m;
    };
    this._ghostMats = {
      valid: mkMat('ghost-mat-valid', '#39ff6a', 0.34),
      deposit: mkMat('ghost-mat-deposit', '#ffb347', 0.38),
      invalid: mkMat('ghost-mat-invalid', '#ff5555', 0.4),
      vision: mkMat('ghost-mat-vision', '#39ff6a', 0.10),
      attack: mkMat('ghost-mat-attack', '#fff3b0', 0.22),
    };

    const tileDisc = MeshBuilder.CreateDisc('ghost-tile', { radius: 1, tessellation: 28, sideOrientation: 2 }, this.scene);
    tileDisc.rotation.x = -Math.PI / 2;
    tileDisc.position.y = 0.05;
    tileDisc.material = this._ghostMats.valid;
    tileDisc.isPickable = false;
    tileDisc.parent = group;
    group._tileDisc = tileDisc;

    const visionDisc = MeshBuilder.CreateDisc('ghost-vision', { radius: 1, tessellation: 48, sideOrientation: 2 }, this.scene);
    visionDisc.rotation.x = -Math.PI / 2;
    visionDisc.position.y = 0.045;
    visionDisc.material = this._ghostMats.vision;
    visionDisc.isPickable = false;
    visionDisc.parent = group;
    group._visionDisc = visionDisc;

    const visionRing = MeshBuilder.CreateTorus('ghost-vision-ring', { diameter: 2, thickness: 0.05, tessellation: 64 }, this.scene);
    visionRing.position.y = 0.05;
    visionRing.material = this._ghostMats.vision;
    visionRing.isPickable = false;
    visionRing.parent = group;
    group._visionRing = visionRing;

    const attackDisc = MeshBuilder.CreateDisc('ghost-attack', { radius: 1, tessellation: 48, sideOrientation: 2 }, this.scene);
    attackDisc.rotation.x = -Math.PI / 2;
    attackDisc.position.y = 0.05;
    attackDisc.material = this._ghostMats.attack;
    attackDisc.isPickable = false;
    attackDisc.parent = group;
    group._attackDisc = attackDisc;

    const attackRing = MeshBuilder.CreateTorus('ghost-attack-ring', { diameter: 2, thickness: 0.06, tessellation: 64 }, this.scene);
    attackRing.position.y = 0.06;
    attackRing.material = this._ghostMats.attack;
    attackRing.isPickable = false;
    attackRing.parent = group;
    group._attackRing = attackRing;

    this._ghostGroup = group;
    this._ghostVisible = false;
    return group;
  }

  /**
   * @param {{ x, y, visionRadius, attackRange, state: 'valid'|'deposit'|'invalid' }} params
   *   state: 'valid' (revealed tile) | 'deposit' (GoldExtractor snapped to a
   *   revealed deposit, amber) | 'invalid' (darkness/occupied, red)
   */
  setGhost(params) {
    const group = this._ensureGhost();
    if (!params || params.x == null || params.y == null) {
      if (this._ghostVisible) { group.setEnabled(false); this._ghostVisible = false; }
      return;
    }
    group.setEnabled(true);
    this._ghostVisible = true;
    group.position.set(tileToWorldX(params.x), 0, tileToWorldZ(params.y));

    const color = params.state === 'deposit' ? 'deposit' : params.state === 'invalid' ? 'invalid' : 'valid';
    const mat = this._ghostMats[color];

    const tile = group._tileDisc;
    tile.material = mat;
    tile.scaling.setAll(0.42);
    tile.setEnabled(true);

    const visionRadius = params.visionRadius ?? 0;
    if (visionRadius > 0) {
      group._visionDisc.setEnabled(true);
      group._visionDisc.scaling.setAll(visionRadius);
      group._visionRing.setEnabled(true);
      group._visionRing.scaling.setAll(visionRadius);
      group._visionRing.material = this._ghostMats.vision;
    } else {
      group._visionDisc.setEnabled(false);
      group._visionRing.setEnabled(false);
    }

    const attackRange = params.attackRange ?? 0;
    if (attackRange > 0) {
      group._attackDisc.setEnabled(true);
      group._attackDisc.scaling.setAll(attackRange);
      group._attackRing.setEnabled(true);
      group._attackRing.scaling.setAll(attackRange);
      group._attackRing.material = this._ghostMats.attack;
    } else {
      group._attackDisc.setEnabled(false);
      group._attackRing.setEnabled(false);
    }
  }

  clearGhost() {
    if (this._ghostGroup && this._ghostVisible) {
      this._ghostGroup.setEnabled(false);
      this._ghostVisible = false;
    }
  }

  /* ---------------------------------------------------------- clones */

  _cloneAssetRoot(asset, name) {
    if (asset.root) {
      const cloned = asset.root.clone(name);
      // The original asset root is hidden (see AssetLoader._normalize); the
      // clone inherits that state, so force the clone back to visible.
      cloned?.setEnabled(true);
      if (cloned && asset.animations?.idle) {
        try {
          this.scene.beginAnimation(cloned, asset.animations.idle.from, asset.animations.idle.to, true, 1);
        } catch (_) { /* noop */ }
      }
      if (cloned) return cloned;
    }
    // no root: wrap asset meshes in a fresh TransformNode
    const fresh = new TransformNode(name, this.scene);
    for (const mesh of asset.meshes ?? []) {
      const clone = mesh.clone(`${name}-mesh`, fresh);
      if (clone) clone.parent = fresh;
    }
    return fresh;
  }

  /* --------------------------------------------------- ghost pulse */

  _pulsateGhost() {
    if (!this._ghostGroup || !this._ghostVisible) return;
    const tile = this._ghostGroup._tileDisc;
    if (tile) {
      const s = 0.42 * (1.0 + 0.07 * Math.sin(this._now * 4.0));
      tile.scaling.setAll(s);
    }
  }

  /* ---------------------------------------------------------- per-frame update */

  update(dt) {
    this._now += dt;

    // transient effects
    for (let i = this.effects.length - 1; i >= 0; i--) {
      const entry = this.effects[i];
      try { entry.update(); } catch (_) { /* noop */ }
      if (entry.done) {
        try { entry.onDone?.(); } catch (_) { /* noop */ }
        this.effects.splice(i, 1);
      }
    }

    this._updateZombieInstances(dt);
    this._updateBuildingHeads(dt);
    this._updateCore(dt);
    this._updateThreatMarkers();
    this._pulsateGhost();
  }
}
