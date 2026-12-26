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
  StandardMaterial, DynamicTexture, InstancedMesh,
} from '@babylonjs/core';
import { GRID_SIZE, tileToWorldX, tileToWorldZ } from './CoreEngine.js';

const WORLD_HALF = GRID_SIZE / 2;

const POLL_INTERVAL_SEC = 0.5;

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
      return m;
    };
    this.materials = {
      obstacle: mk('obstacle-mat', new Color3(0.07, 0.09, 0.08), new Color3(0.02, 0.06, 0.04)),
      depositAmber: mk('deposit-mat', new Color3(0.95, 0.72, 0.18), new Color3(0.75, 0.45, 0.05)),
      rangeGreen: mk('range-ring-mat', new Color3(0.0, 0.9, 0.3), new Color3(0.0, 0.55, 0.18), 0.30, true),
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
    return m;
  }

  /* ---------------------------------------------------------- lifecycle */

  setConfig(config) {
    this.config = config;
  }

  setAssets(assets) {
    this.assets = assets instanceof Map ? assets : new Map(Object.entries(assets ?? {}));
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
      try { batch.source.dispose(); } catch (_) { /* noop */ }
      try { batch.material.dispose(); } catch (_) { /* noop */ }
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
  }

  _disposeMapGeometry() {
    for (const o of this.obstacles) { try { o.mesh.dispose(); } catch (_) { /* noop */ } }
    for (const d of this.deposits) { try { d.mesh.dispose(); } catch (_) { /* noop */ } }
    this.obstacles = [];
    this.deposits = [];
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
    try { this.coreEntity.root.dispose(); } catch (_) { /* noop */ }
    this.coreEntity = null;
  }

  syncCore(core, asset) {
    if (this.coreEntity && this.coreEntity.asset === asset) {
      this.coreEntity.root.position.set(tileToWorldX(core.x), 0, tileToWorldZ(core.y));
      this.coreEntity.hpRatio = core.hp / Math.max(1, core.max_hp);
      return;
    }

    this._disposeCore();
    const root = new TransformNode('core', this.scene);
    root.position.set(tileToWorldX(core.x), 0, tileToWorldZ(core.y));

    const cloned = asset ? this._cloneAssetRoot(asset, 'core-body') : null;
    if (cloned) {
      cloned.parent = root;
      cloned.position.set(0, 0, 0);
      // remember the animated child so we can stop it before disposal
      this.coreEntityClone = cloned;
    } else {
      // procedural fallback
      const mat = this._newMat('core-fallback-mat', new Color3(0.05, 0.08, 0.07), new Color3(1.0, 0.62, 0.1), 1.0);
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

    this.coreEntity = {
      root,
      asset,
      ring,
      ringMat,
      disc,
      hpRatio: core.hp / Math.max(1, core.max_hp),
      clone: this.coreEntityClone ?? null,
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
        entity.targetYaw = this._aimToWorldYaw(b.aim_angle);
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

  _aimToWorldYaw(aimAngle) {
    // backend: aim_angle = atan2(dy, dx) in tile space
    return Math.PI / 2 - aimAngle;
  }

  _createBuilding(b, tier, asset) {
    const root = new TransformNode(`building-${b.id}`, this.scene);
    root.position.set(tileToWorldX(b.x), 0, tileToWorldZ(b.y));

    let head = null;

    if (asset) {
      const cloned = this._cloneAssetRoot(asset, `building-${b.id}-body`);
      cloned.position.set(0, 0, 0);
      cloned.parent = root;
      root._cloneRef = cloned;
      // Resolve the turret head in the cloned hierarchy. Clone children keep
      // the originals' names prefixed with '<clone root>.', so match the
      // basename rather than the full node name.
      const headName = asset.head?.name ?? null;
      if (headName) {
        head = cloned.getChildTransformNodes(true).find(
          (n) => n.name === headName || n.name.endsWith(`.${headName}`),
        ) ?? null;
      }
      if (!head) {
        head = cloned.getChildTransformNodes(true).find(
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
      targetYaw: 0,
      lastYaw: 0,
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
    disc.material = this.materials.rangeGreen;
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
    const batch = { source, material, instances: new Map() };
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

      if (!entity) {
        const instance = new InstancedMesh(`zombie-${z.id}`, batch.source);
        instance.isPickable = false;
        instance.castShadows = true;
        const scale = ZOMBIE_SCALE[z.type] ?? 1.0;
        instance.scaling.setAll(scale);
        instance.position.set(tileToWorldX(z.x), 0, tileToWorldZ(z.y));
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
    for (const [, batch] of this.zombieBatches) {
      for (const [, entity] of batch.instances) {
        const elapsed = Math.min(1, (this._now - entity.pollT) / POLL_INTERVAL_SEC);
        const ix = entity.prev.x + (entity.cur.x - entity.prev.x) * elapsed;
        const iy = entity.prev.y + (entity.cur.y - entity.prev.y) * elapsed;
        entity._renderedX = ix;
        entity._renderedY = iy;

        // shortest-arc yaw smoothing
        let dy = entity.targetYaw - entity.yaw;
        while (dy > Math.PI) dy -= Math.PI * 2;
        while (dy < -Math.PI) dy += Math.PI * 2;
        entity.yaw += dy * Math.min(1, dt * 10);
        entity.instance.rotation.y = entity.yaw;

        const bob = Math.sin(this._now * 6.4 + entity.bobPhase) * 0.025;
        entity.instance.position.set(tileToWorldX(ix), bob, tileToWorldZ(iy));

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
  }

  _updateBuildingHeads(dt) {
    for (const [, entity] of this.buildings) {
      if (entity.head && entity.targetYaw !== undefined) {
        let dy = entity.targetYaw - entity.head.rotation.y;
        while (dy > Math.PI) dy -= Math.PI * 2;
        while (dy < -Math.PI) dy += Math.PI * 2;
        entity.head.rotation.y += dy * Math.min(1, dt * 14);
      }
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

  _spawnHitEffect(ev, state) {
    const b = this._findBuilding(ev.source_id, state);
    if (!b) return;
    this._tryFireAnimation(b.id);
    const zombie = this._findZombie(ev.target_id, state);
    // zombie may be gone (killed) — fall back to last event location via target zombie or nothing
    // we simply skip the beam if the zombie is already dead (it was caught in flight)
    if (!zombie) return;

    const isPulse = b.type === 'PulseCannon';
    const startX = tileToWorldX(b.x);
    const startZ = tileToWorldZ(b.y);
    const endX = tileToWorldX(zombie.x);
    const endZ = tileToWorldZ(zombie.y);

    const beam = MeshBuilder.CreateLines('beam', [
      new Vector3(startX, 0.62, startZ),
      new Vector3(endX, 0.5, endZ),
    ], this.scene);
    beam.color = isPulse ? new Color3(1.0, 0.68, 0.15) : new Color3(0.35, 1.0, 0.55);
    beam.alpha = 0.95;
    const impact = MeshBuilder.CreateSphere('beam-impact', { diameter: 0.22, segments: 6 }, this.scene);
    impact.material = this._newMat('beam-impact-mat', new Color3(1.0, 0.9, 0.6), new Color3(0.95, 0.8, 0.4), 0.95);
    impact.position.set(endX, 0.5, endZ);
    impact.isPickable = false;

    const life = 0.22;
    const entry = {
      createdAt: this._now,
      duration: life,
      meshes: [beam, impact],
      update: () => {
        const elapsed = this._now - entry.createdAt;
        const k = Math.min(1, elapsed / life);
        try { beam.alpha = 0.95 * (1 - k); } catch (_) { /* noop */ }
        try { impact.scaling.setAll(0.6 + 0.9 * k); } catch (_) { /* noop */ }
        if (elapsed >= life) entry.done = true;
      },
      onDone: () => {
        try { beam.dispose(); } catch (_) { /* noop */ }
        try { impact.dispose(); } catch (_) { /* noop */ }
      },
    };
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
