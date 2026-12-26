/**
 * BioDefense — main coordinator.
 *
 * Orchestrates: config bootstrap → engine boot → ~20 Hz state polling →
 * tap/drag picking → placement ghost previews → building selection →
 * save/load modals → sound triggers → phase modals.
 *
 * The browser never owns state — every mutation is a POST to /biodefense/action.
 *
 * Query param `?test=1` additionally exposes `window.__biodefense` (test hook)
 * so the headless end-to-end suite can inspect the camera rig and renderer.
 */

import CoreEngine, {
  GRID_SIZE, worldToTileX, worldToTileZ,
} from './engine/CoreEngine.js';
import CameraRig from './engine/CameraRig.js';
import PostFXPipeline from './engine/PostFXPipeline.js';
import ShaderManager from './engine/ShaderManager.js';
import AssetLoader from './engine/AssetLoader.js';
import EntityRenderer from './engine/EntityRenderer.js';
import SoundSynth from './engine/SoundSynth.js';
import ApiClient from './apiClient.js';

const $ = (id) => document.getElementById(id);
const canvas = $('canvas');

const POLL_MS = 50;           // ~20 Hz state poll
const TAP_MAX_MS = 200;       // tap threshold
const TAP_MAX_PX = 10;
const SPEEDS = [0.5, 1.0, 2.0];
const AUTO_SAVE_SLOT = 'mobile-auto';
const AUTO_SAVE_LS_KEY = 'biodefense.mobileAutoSaveAt';
const QUICK_SAVE_SLOT = 'quick-save';
const TEST_MODE = /[?&]test(=|&|$)/.test(window.location.search);

/* ------------------------------------------------------------- state */

const api = new ApiClient();
let config = null;
let mapData = null;
let latestState = null;
let placementType = null;
let selectedBuildingId = null;
let muted = false;
let eventsSeen = new Set();
let lastWaveStatus = null;
let lastPhase = null;
let lastCoreHp = null;
let lastSpeed = 1.0;
let lastSavesSignature = '';

/* ------------------------------------------------------------- engine */

const engine = new CoreEngine(canvas);
const cameraRig = new CameraRig(engine.scene, canvas);
const postFX = new PostFXPipeline(engine.scene, cameraRig.camera);
const shaderManager = new ShaderManager(engine.scene, engine.ground);
const assetLoader = new AssetLoader(engine.scene);
const renderer = new EntityRenderer(engine.scene);
// Neon reactor core, laser rays and sparks bloom through this layer.
renderer.setGlowLayer(postFX.glow);
const synth = new SoundSynth();
synth.attachUnlock(canvas);

if (TEST_MODE) {
  window.__biodefense = { engine, cameraRig, postFX, renderer, synth, api, scene: engine.scene };
}

engine.scene.onBeforeRenderObservable.add(() => {
  const dt = Math.min(engine.scene.getEngine().getDeltaTime() / 1000, 0.05);
  renderer.update(dt);
});

/* ------------------------------------------------------------- helpers */

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function formatTime(sec) {
  const s = Math.floor(sec);
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function formatCountdown(sec) {
  const s = Math.ceil(sec);
  if (s >= 60) return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  return `${s}s`;
}

function buildingLabel(type) {
  const def = config?.building_defs?.[type];
  return def?.display_name ?? type;
}

function tierFor(type, level) {
  return config?.building_defs?.[type]?.tiers?.[String(level)] ?? null;
}

function coreNextTier() {
  const core = latestState?.core;
  if (!core) return null;
  return config?.core_upgrades?.find((t) => t.level === core.level + 1) ?? null;
}

function coreIncomePerSec() {
  let sum = latestState?.core?.gold_per_sec ?? 0;
  for (const b of latestState?.buildings ?? []) {
    const tier = tierFor(b.type, b.level);
    if (tier?.gold_per_sec) sum += tier.gold_per_sec;
  }
  return sum;
}

function showBanner(message, isError = false, duration = 4200) {
  const banner = $('banner');
  banner.textContent = message;
  banner.classList.toggle('error', isError);
  banner.classList.remove('hidden');
  clearTimeout(showBanner._t);
  showBanner._t = setTimeout(() => banner.classList.add('hidden'), duration);
}

function pushFeed(icon, text, kind = 'info') {
  const feed = $('events');
  if (!feed) return;
  if (feed.firstElementChild?.classList?.contains('info') && feed.firstElementChild.textContent === '—') {
    feed.innerHTML = '';
  }
  const div = document.createElement('div');
  div.className = `ev ${kind}`;
  div.textContent = `${icon} ${text}`;
  feed.prepend(div);
  while (feed.children.length > 40) feed.removeChild(feed.lastElementChild);
}

function clearEventsFeed() {
  const feed = $('events');
  if (feed) feed.innerHTML = '<div class="ev info">—</div>';
}

/* ------------------------------------------------------------- modals */

function openModal(id) {
  $(id)?.classList.add('open');
}

function closeModal(id) {
  $(id)?.classList.remove('open');
}

function openSavesModal() {
  renderSavesList();
  openModal('modal-saves');
}

function closeSavesModal() {
  closeModal('modal-saves');
}

function closePhaseModal() {
  closeModal('modal-phase');
}

function showPhaseModal(phase, state) {
  if (phase !== 'victory' && phase !== 'defeat') return;
  const title = phase === 'victory' ? '✓ Outbreak Contained' : '✗ Core Overrun';
  const subtitle = phase === 'victory'
    ? 'Every wave has been repelled. The perimeter holds.'
    : 'The Command Core was overrun by the horde.';
  $('phase-title-text').textContent = title;
  $('phase-sub').textContent = subtitle;

  const core = state.core;
  const waves = phase === 'victory'
    ? (config?.total_waves ?? state.wave?.current_wave ?? 0)
    : (state.wave?.current_wave ?? 0);
  const stats = [
    { label: 'Time survived', value: formatTime(state.sim_time ?? 0) },
    { label: phase === 'victory' ? 'Waves cleared' : 'Waves reached', value: `${waves} / ${config?.total_waves ?? '—'}` },
    { label: 'Gold remaining', value: `${Math.floor(state.gold ?? 0)}` },
    { label: 'Core HP', value: `${Math.max(0, Math.ceil(core?.hp ?? 0))} / ${core?.max_hp ?? '—'}` },
  ];
  $('phase-stats').innerHTML = stats.map((s) => `
    <div class="phase-stat">
      <div class="v">${s.value}</div>
      <div class="k">${s.label}</div>
    </div>`).join('');
  openModal('modal-phase');
}

/* ------------------------------------------------------------- picking */

function pickTileFromEvent(e) {
  const rect = canvas.getBoundingClientRect();
  if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) return null;
  try {
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    const hit = engine.scene.pick(x, y, (m) => m === engine.ground);
    if (!hit || !hit.hit || !hit.pickedPoint) return null;
    return { tileX: worldToTileX(hit.pickedPoint.x), tileY: worldToTileZ(hit.pickedPoint.z) };
  } catch (_) {
    return null;
  }
}

function handleSceneClick(e) {
  const pick = pickTileFromEvent(e);
  if (!pick) return;
  const { tileX, tileY } = pick;

  if (placementType) {
    placeBuilding(placementType, tileX, tileY);
    return;
  }

  const building = latestState?.buildings?.find((b) => b.x === tileX && b.y === tileY);
  if (building) {
    selectBuilding(building.id);
  } else {
    deselect();
  }
}

let pressStart = null;
let lastGhostTile = null;

canvas.addEventListener('pointerdown', (e) => {
  synth.unlock();
  pressStart = { t: performance.now(), x: e.clientX, y: e.clientY, dragged: false };
}, { passive: true });

canvas.addEventListener('pointermove', (e) => {
  if (pressStart) {
    const dx = e.clientX - pressStart.x;
    const dy = e.clientY - pressStart.y;
    if (dx * dx + dy * dy > 100) pressStart.dragged = true;
  }
  const pick = pickTileFromEvent(e);
  if (!pick) {
    lastGhostTile = null;
    if (placementType) renderer.clearGhost();
    shaderManager.setHover(0, 0, false);
    return;
  }
  if (placementType) {
    lastGhostTile = { tileX: pick.tileX, tileY: pick.tileY };
    updateGhost(pick.tileX, pick.tileY);
  } else {
    shaderManager.setHover(pick.tileX, pick.tileY, true);
  }
}, { passive: true });

canvas.addEventListener('pointerup', (e) => {
  const wasDown = pressStart;
  pressStart = null;
  if (!wasDown) return;
  const elapsed = performance.now() - wasDown.t;
  const dx = e.clientX - wasDown.x;
  const dy = e.clientY - wasDown.y;
  const moved = Math.hypot(dx, dy);
  const isTap = elapsed < TAP_MAX_MS && moved < TAP_MAX_PX && !wasDown.dragged;
  if (isTap) handleSceneClick(e);
});

canvas.addEventListener('pointerleave', () => {
  pressStart = null;
  lastGhostTile = null;
  if (placementType) renderer.clearGhost();
  shaderManager.setHover(0, 0, false);
});

canvas.addEventListener('contextmenu', (e) => {
  e.preventDefault();
  if (placementType) {
    cancelPlacement();
  } else {
    deselect();
  }
});

window.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (placementType) { cancelPlacement(); return; }
  if ($('modal-saves').classList.contains('open')) { closeSavesModal(); return; }
  if ($('modal-phase').classList.contains('open')) { closePhaseModal(); return; }
  deselect();
});

/* ------------------------------------------------------------- ghost */

function ghostValidity(tileX, tileY, type) {
  // Advisory-only client-side check; the server enforces the authoritative
  // rules. Returns 'valid' | 'deposit' | 'invalid'.
  if (!mapData || !latestState) return 'invalid';
  if (tileX < 0 || tileY < 0 || tileX >= GRID_SIZE || tileY >= GRID_SIZE) return 'invalid';
  if (!isRevealedTile(tileX, tileY)) return 'invalid';
  if (isObstacleTile(tileX, tileY)) return 'invalid';
  if (tileX === latestState.core.x && tileY === latestState.core.y) return 'invalid';
  if (latestState.buildings?.some((b) => b.x === tileX && b.y === tileY)) return 'invalid';
  if (latestState.zombies?.some((z) => Math.floor(z.x) === tileX && Math.floor(z.y) === tileY)) return 'invalid';

  const deposit = mapData.deposits?.find((d) => d.x === tileX && d.y === tileY) ?? null;
  if (type === 'GoldExtractor') {
    if (!deposit) return 'invalid';
    return 'deposit';
  }
  return 'valid';
}

function updateGhost(tileX, tileY) {
  if (!placementType) return;
  const def = config?.building_defs?.[placementType];
  const tier = def?.tiers?.['1'];
  if (!tier) return;
  const state = ghostValidity(tileX, tileY, placementType);
  renderer.setGhost({
    x: tileX,
    y: tileY,
    visionRadius: tier.vision_radius ?? 0,
    attackRange: tier.attack_range ?? 0,
    state,
  });
}

/* obstacle + revealed helpers (advisory only) */
let blockedTilesCache = null;
let blockedKey = null;
function blockedTiles() {
  const key = `${mapData?.id ?? ''}:${mapData?.obstacles?.length ?? 0}`;
  if (blockedKey === key && blockedTilesCache) return blockedTilesCache;
  blockedTilesCache = new Set();
  for (const rect of mapData?.obstacles ?? []) {
    for (let dy = 0; dy < (rect.h ?? 0); dy++) {
      for (let dx = 0; dx < (rect.w ?? 0); dx++) {
        blockedTilesCache.add(`${(rect.x ?? 0) + dx},${(rect.y ?? 0) + dy}`);
      }
    }
  }
  blockedKey = key;
  return blockedTilesCache;
}

function isObstacleTile(x, y) {
  return blockedTiles().has(`${x},${y}`);
}

let revealedCache = null;
let revealedVersion = null;
function revealedSet() {
  if (revealedCache && revealedVersion === latestState?.fog_version) return revealedCache;
  revealedCache = decodeMask(latestState?.fog_mask_base64);
  revealedVersion = latestState?.fog_version ?? null;
  return revealedCache;
}

function isRevealedTile(x, y) {
  return revealedSet().has(`${x},${y}`);
}

function decodeMask(base64) {
  const set = new Set();
  if (!base64) return set;
  try {
    const raw = atob(base64);
    for (let y = 0; y < GRID_SIZE; y++) {
      for (let x = 0; x < GRID_SIZE; x++) {
        if (raw.charCodeAt(y * GRID_SIZE + x) > 0) set.add(`${x},${y}`);
      }
    }
  } catch (_) { /* ignore malformed masks */ }
  return set;
}

/* ------------------------------------------------------------- actions */

async function postAction(body) {
  try {
    // sendAction returns the action result object or null
    const result = await api.sendAction(body);
    return result;
  } catch (err) {
    showBanner(`Action failed: ${err.message ?? err}`, true);
    return null;
  }
}

async function placeBuilding(type, tileX, tileY) {
  if (!latestState) return;
  const def = config?.building_defs?.[type];
  const tier = def?.tiers?.['1'];
  if (tier && latestState.gold < tier.cost) {
    showBanner(`Not enough gold: ${tier.cost}g required`, true);
    return;
  }
  const result = await postAction({
    action: 'place_building',
    tile_x: tileX,
    tile_y: tileY,
    building_type: type,
  });
  if (result) {
    synth.placementTick();
    if (type === 'RadarBeacon') synth.radarPing();
    const refreshed = await refreshState();
    if (refreshed && refreshed.gold < tier?.cost) cancelPlacement(false);
  }
}

function selectBuildingType(type) {
  placementType = type;
  selectedBuildingId = null;
  updateSelectionPanel();
  canvas.style.cursor = 'crosshair';
  for (const btn of document.querySelectorAll('#build-buttons .build-btn')) {
    const active = btn.dataset.type === type;
    btn.dataset.active = String(active);
    btn.setAttribute('aria-pressed', String(active));
  }
  showBanner(`Placing ${buildingLabel(type)} — tap a revealed tile (Esc to cancel)`, false, 2600);
}

function cancelPlacement(resetHud = true) {
  placementType = null;
  lastGhostTile = null;
  renderer.clearGhost();
  canvas.style.cursor = '';
  for (const btn of document.querySelectorAll('#build-buttons .build-btn')) {
    btn.dataset.active = 'false';
    btn.setAttribute('aria-pressed', 'false');
  }
  if (resetHud) shaderManager.setHover(0, 0, false);
}

function deselect() {
  if (selectedBuildingId == null) return;
  selectedBuildingId = null;
  updateSelectionPanel();
  if (latestState) renderer.syncBuildings(latestState.buildings, null);
}

function selectBuilding(id) {
  selectedBuildingId = id;
  if (placementType) cancelPlacement(false);
  updateSelectionPanel();
  if (latestState) renderer.syncBuildings(latestState.buildings, selectedBuildingId);
}

/* ------------------------------------------------------------- HUD */

function updateHud(state) {
  // gold + income
  const income = coreIncomePerSec();
  $('stat-gold').textContent = `${Math.floor(state.gold ?? 0)}`;
  $('stat-income').textContent = `+${income.toFixed(1)}/s`;

  // wave
  let waveText = '—';
  if (state.phase === 'victory') waveText = 'Cleared';
  else if (state.phase === 'defeat') waveText = 'Overrun';
  else if (state.wave?.status === 'active') waveText = `Wave ${state.wave.current_wave}`;
  else if (state.wave?.status === 'countdown') {
    const next = state.wave.current_wave >= 1 ? state.wave.current_wave + 1 : 1;
    waveText = `Wave ${next} in ${formatCountdown(state.wave.countdown ?? 0)}`;
  }
  $('stat-wave').textContent = waveText;

  // phase
  const phase = state.phase ?? 'playing';
  $('stat-phase').textContent = phase[0].toUpperCase() + phase.slice(1);
  $('stat-phase-wrap').dataset.phase = phase;

  // core HP
  const core = state.core;
  const hpRatio = clamp(core.hp / Math.max(1, core.max_hp), 0, 1);
  $('stat-hp').textContent = `${Math.max(0, Math.ceil(core.hp))}/${core.max_hp}`;
  $('stat-hp-bar').style.width = `${hpRatio * 100}%`;
  $('core-hp-panel').classList.toggle('low', hpRatio < 0.3);

  // core HP pulse on damage
  if (lastCoreHp !== null && core.hp < lastCoreHp - 0.5) {
    const panel = $('core-hp-panel');
    panel.classList.remove('hit');
    // force reflow so the animation restarts
    void panel.offsetWidth;
    panel.classList.add('hit');
    synth.coreDamageAlert();
  }
  lastCoreHp = core.hp;

  // pause / speed
  const pauseBtn = $('btn-pause');
  const isPaused = !!state.paused;
  pauseBtn.textContent = isPaused ? '▶ Resume' : '⏸ Pause';
  pauseBtn.setAttribute('aria-pressed', String(isPaused));
  $('btn-speed').textContent = `${(state.speed ?? 1.0).toFixed(1)}×`;

  // dock affordability + core upgrade
  updateDock(state);

  // inspector
  if (selectedBuildingId != null) {
    const still = state.buildings?.find((b) => b.id === selectedBuildingId);
    if (!still) {
      deselect();
    } else {
      updateSelectionPanel(state);
    }
  }
}

function updateDock(state) {
  const playing = state.phase === 'playing';
  const gold = state.gold ?? 0;

  for (const btn of document.querySelectorAll('#build-buttons .build-btn')) {
    const type = btn.dataset.type;
    const tier = tierFor(type, 1);
    const affordable = tier && gold >= tier.cost;
    btn.disabled = !affordable || !playing;
  }

  // core upgrade button (separate)
  const coreBtn = $('btn-core-upgrade');
  if (coreBtn) {
    const next = coreNextTier();
    if (!next) {
      coreBtn.disabled = true;
      coreBtn.querySelector('.cost').textContent = 'Max tier';
    } else {
      coreBtn.disabled = !playing || gold < next.cost;
      coreBtn.querySelector('.cost').textContent = `${next.cost}g`;
    }
  }
}

/* ------------------------------------------------------------- selection */

function updateSelectionPanel(state = latestState) {
  const inspector = $('inspector');
  const placeholder = state?.buildings?.find((b) => b.id === selectedBuildingId);
  if (!placeholder || selectedBuildingId == null) {
    inspector.classList.remove('open');
    return;
  }
  const building = placeholder;
  const def = config?.building_defs?.[building.type];
  const tier = def?.tiers?.[String(building.level)];
  const nextTier = def?.tiers?.[String(building.level + 1)] ?? null;
  const hpRatio = clamp(building.hp / Math.max(1, building.max_hp), 0, 1);

  $('sel-name').textContent = `${def?.display_name ?? building.type} — Lv.${building.level}`;
  const metaParts = [
    tier ? `HP ${Math.ceil(building.hp)}/${building.max_hp}` : null,
    tier && tier.attack_range > 0 ? `Range ${tier.attack_range} · DMG ${tier.damage}` : null,
    tier && tier.vision_radius > 0 ? `Vision ${tier.vision_radius}` : null,
    tier && tier.gold_per_sec > 0 ? `+${tier.gold_per_sec}g/s` : null,
    tier && tier.auto_repair_per_sec > 0 ? `+${tier.auto_repair_per_sec}/s` : null,
  ].filter(Boolean);
  $('sel-meta').textContent = metaParts.join(' · ');
  $('sel-hp-bar').style.width = `${hpRatio * 100}%`;
  $('sel-hp-bar-wrap').classList.toggle('low', hpRatio < 0.3);

  const upgradeBtn = $('btn-upgrade');
  if (nextTier) {
    upgradeBtn.disabled = !(latestState && latestState.gold >= nextTier.cost && latestState.phase === 'playing');
    upgradeBtn.textContent = `Upgrade — ${nextTier.cost}g`;
  } else {
    upgradeBtn.disabled = true;
    upgradeBtn.textContent = 'Max tier';
  }
  const refund = Math.floor(0.5 * (building.invested ?? 0));
  $('btn-sell').textContent = `Sell (+${refund}g)`;
  $('btn-sell').disabled = !(latestState && latestState.phase === 'playing');

  inspector.classList.add('open');
}

/* ------------------------------------------------------------- save slots */

async function refreshSavesList() {
  const slots = await api.listSaves().catch(() => []);
  return slots;
}

async function renderSavesList() {
  const msg = $('saves-msg');
  const list = $('slots-list');
  msg.textContent = 'Loading slots…';
  list.innerHTML = '<div class="modal-msg">Loading…</div>';
  try {
    const slots = await refreshSavesList();
    // resume button state
    const hasAuto = slots.some((s) => s.slot_id === AUTO_SAVE_SLOT);
    $('btn-resume-auto').classList.toggle('hidden', !hasAuto);
    if (!slots.length) {
      list.innerHTML = '<div class="modal-msg">No saved slots yet. Use Quick Save or the mobile auto-save.</div>';
      msg.textContent = '';
      return;
    }
    list.innerHTML = slots.map((slot) => {
      const meta = [
        `map: ${slot.map_id}`,
        `wave ${slot.wave ?? 0}`,
        `${Math.floor(slot.gold ?? 0)}g`,
        `${formatTime(slot.elapsed_sec ?? 0)} elapsed`,
        `tick ${slot.tick ?? 0}`,
      ].join(' · ');
      const when = slot.saved_at ? new Date(slot.saved_at * 1000).toLocaleString() : '—';
      return `
        <div class="slot-row" data-slot="${slot.slot_id}">
          <div class="slot-name"><span>${slot.slot_id}</span><span>${new Date(slot.saved_at * 1000).toLocaleTimeString()}</span></div>
          <div class="slot-meta">${meta} · saved ${when}</div>
          <div class="slot-actions">
            <button data-action="load">▸ Load</button>
            <button data-action="delete" class="danger">✕ Delete</button>
          </div>
        </div>`;
    }).join('');
    msg.textContent = `${slots.length} slot${slots.length === 1 ? '' : 's'} saved`;

    for (const btn of list.querySelectorAll('button')) {
      btn.addEventListener('click', async () => {
        const row = btn.closest('.slot-row');
        const slotId = row?.dataset.slot;
        if (!slotId) return;
        if (btn.dataset.action === 'load') {
          await doLoadSlot(slotId);
        } else {
          await doDeleteSlot(slotId);
        }
      });
    }
  } catch (err) {
    list.innerHTML = `<div class="modal-msg">Failed to load slots: ${err.message ?? err}</div>`;
  }
}

async function doQuickSave() {
  const msg = $('saves-msg');
  msg.textContent = 'Saving…';
  try {
    const slot = await api.saveSlot(QUICK_SAVE_SLOT);
    msg.textContent = slot ? `Saved to ${QUICK_SAVE_SLOT}.` : 'Saved.';
    showBanner(`Saved to ${QUICK_SAVE_SLOT}`);
    await renderSavesList();
  } catch (err) {
    msg.textContent = `Failed: ${err.message ?? err}`;
  }
}

async function doLoadSlot(slotId) {
  const msg = $('saves-msg');
  try {
    await api.loadSlot(slotId);
    msg.textContent = `Loaded ${slotId}.`;
    showBanner(`Loaded ${slotId}`, false, 3000);
    closeSavesModal();
    resetHudState();
    await refreshState(true);
  } catch (err) {
    msg.textContent = `Failed: ${err.message ?? err}`;
  }
}

async function doDeleteSlot(slotId) {
  const msg = $('saves-msg');
  try {
    await api.deleteSlot(slotId);
    msg.textContent = `Deleted ${slotId}.`;
    showBanner(`Deleted ${slotId}`, false, 2400);
    await renderSavesList();
  } catch (err) {
    msg.textContent = `Failed: ${err.message ?? err}`;
  }
}

async function doResumeAutoSave() {
  const msg = $('saves-msg');
  try {
    await api.loadSlot(AUTO_SAVE_SLOT);
    clearAutoSaveMarker();
    msg.textContent = 'Resumed mobile auto-save.';
    showBanner('Resumed mobile auto-save', false, 3000);
    closeSavesModal();
    resetHudState();
    await refreshState(true);
  } catch (err) {
    msg.textContent = `Failed: ${err.message ?? err}`;
  }
}

/* ------------------------------------------------------------- auto-save */

function clearAutoSaveMarker() {
  try { localStorage.removeItem(AUTO_SAVE_LS_KEY); } catch (_) { /* noop */ }
}

function setAutoSaveMarker() {
  try { localStorage.setItem(AUTO_SAVE_LS_KEY, String(Date.now())); } catch (_) { /* noop */ }
}

function autoSaveMobile() {
  // Fire-and-forget save with keepalive so the request survives the page
  // being hidden/closed. Never throw.
  api.saveSlot(AUTO_SAVE_SLOT, { keepalive: true })
    .then(() => setAutoSaveMarker())
    .catch(() => {});
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    autoSaveMobile();
  }
});

/* ------------------------------------------------------------- boot */

async function loadMapData() {
  try {
    mapData = await api.getMap();
    blockedKey = null;
    return mapData;
  } catch (err) {
    showBanner(`Could not load map layout: ${err.message ?? err}`, true);
    return null;
  }
}

async function loadConfig() {
  config = await api.getConfig();
  return config;
}

function updateLoadingOverlay({ key, completed, total }) {
  const fill = $('loading-fill');
  const status = $('loading-status');
  const detail = $('loading-detail');
  const count = $('loading-count');
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;
  if (fill) fill.style.width = `${pct}%`;
  if (count) count.textContent = `${completed} / ${total}`;
  if (status) status.textContent = completed <= 0 ? 'Preparing…' : `Assets loaded ${pct}%`;
  if (detail) detail.textContent = key ? `Decrypting ${key}…` : (total > 0 ? `${total} assets in queue` : '');
}

function showLoadingOverlay() {
  const overlay = $('loading-overlay');
  if (!overlay) return;
  overlay.classList.remove('hidden');
}

function hideLoadingOverlay() {
  const overlay = $('loading-overlay');
  if (!overlay) return;
  overlay.classList.add('hidden');
}

async function loadAssets() {
  const keys = [
    'core', 'barricade', 'radar_beacon', 'gold_extractor', 'laser_turret', 'pulse_cannon',
    'turret_laser', 'zombie_shambler',
    'prop_debris', 'prop_tree', 'prop_house', 'prop_car', 'prop_wall', 'prop_rock',
  ];
  return await assetLoader.loadAssetsWithProgress(keys, (info) => updateLoadingOverlay(info));
}

function buildBuildButtons() {
  const container = $('build-buttons');
  container.innerHTML = '';
  for (const [type, def] of Object.entries(config?.building_defs ?? {})) {
    const tier = def?.tiers?.['1'];
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'build-btn';
    btn.dataset.type = type;
    btn.dataset.active = 'false';
    btn.setAttribute('aria-pressed', 'false');
    btn.setAttribute('aria-label', `Build ${def?.display_name ?? type} — ${tier?.cost ?? '?'} gold`);
    btn.innerHTML = `<span class="name">${def?.display_name ?? type}</span>` +
      `<span class="cost">${tier?.cost ?? '?'}g</span>` +
      `<span class="desc">${tier?.attack_range > 0 ? 'Turret' : tier?.gold_per_sec > 0 ? 'Builder' : 'Utility'}</span>`;
    btn.title = def?.description ?? '';
    btn.addEventListener('click', () => {
      if (placementType === type) {
        cancelPlacement();
        return;
      }
      selectBuildingType(type);
    });
    container.appendChild(btn);
  }
  // Upgrade Core button
  const next = config?.core_upgrades?.find((t) => t.level === 2);
  const coreBtn = document.createElement('button');
  coreBtn.type = 'button';
  coreBtn.className = 'dock-core';
  coreBtn.id = 'btn-core-upgrade';
  coreBtn.title = 'Upgrade the Command Core';
  coreBtn.innerHTML = `<span class="name">Upgrade Core</span><span class="cost">${next?.cost ?? '—'}g</span><span class="desc">Upgrades max HP + vision</span>`;
  coreBtn.addEventListener('click', doUpgradeCore);
  container.appendChild(coreBtn);
}

function buildMapSelect() {
  const select = $('map-select');
  select.innerHTML = '';
  for (const id of config?.available_maps ?? []) {
    const opt = document.createElement('option');
    opt.value = id;
    opt.textContent = id;
    select.appendChild(opt);
  }
  updateMapSelectValue();
  select.addEventListener('change', () => {
    doSelectMap(select.value);
  });
}

function updateMapSelectValue() {
  const select = $('map-select');
  const current = latestState?.map_id ?? config?.map_id;
  if (current) select.value = current;
}

async function doSelectMap(mapId) {
  const result = await postAction({ action: 'select_map', map_id: mapId });
  if (!result) return;
  resetHudState();
  await loadMapData();
  updateMapSelectValue();
  await refreshState(true);
}

async function doUpgradeBuilding() {
  if (selectedBuildingId == null) return;
  const result = await postAction({ action: 'upgrade_building', building_id: selectedBuildingId });
  if (result) {
    synth.placementTick();
    await refreshState();
    updateSelectionPanel();
  }
}

async function doSellBuilding() {
  if (selectedBuildingId == null) return;
  const result = await postAction({ action: 'sell_building', building_id: selectedBuildingId });
  if (result) {
    const refund = result.refund ?? 0;
    showBanner(`Sold for ${refund}g`, false, 2400);
    selectedBuildingId = null;
    updateSelectionPanel();
    await refreshState();
  }
}

async function doUpgradeCore() {
  const result = await postAction({ action: 'upgrade_core' });
  if (result) {
    synth.placementTick();
    showBanner(`Core upgraded to Lv.${result.level ?? '?'}`, false, 3000);
    await refreshState();
  }
}

async function doSetSpeed() {
  const current = latestState?.speed ?? 1.0;
  const idx = SPEEDS.findIndex((s) => Math.abs(s - current) < 0.01);
  const next = SPEEDS[(idx + 1) % SPEEDS.length];
  await postAction({ action: 'set_speed', speed: next });
  await refreshState();
}

async function doTogglePause() {
  const paused = !!latestState?.paused;
  await postAction({ action: paused ? 'resume' : 'pause' });
  await refreshState();
}

async function doReset() {
  const result = await postAction({ action: 'reset' });
  if (!result) return;
  resetHudState();
  await refreshState(true);
}

function resetHudState() {
  eventsSeen = new Set();
  clearEventsFeed();
  selectedBuildingId = null;
  placementType = null;
  renderer.clearGhost();
  shaderManager._fogVersion = -1; // force fog refresh
  lastCoreHp = null;
  lastWaveStatus = null;
  lastPhase = null;
  updateSelectionPanel();
  closePhaseModal();
  closeSavesModal();
  for (const btn of document.querySelectorAll('#build-buttons .build-btn')) {
    btn.dataset.active = 'false';
    btn.setAttribute('aria-pressed', 'false');
  }
  canvas.style.cursor = '';
  updateMapSelectValue();
}

/* ------------------------------------------------------------- state */

async function refreshState(force = false) {
  try {
    const state = await api.getState();
    latestState = state;
    applyState(state);
    return state;
  } catch (err) {
    if (!err.message?.includes('Failed to fetch')) {
      console.warn('biodefense: state fetch failed', err);
    }
    return latestState;
  }
}

async function poll() {
  await refreshState();
}

function applyState(state) {
  if (!state || !state.core) return;

  // static layout — re-fetch when the map changed (fire and forget)
  if (!mapData || mapData.id !== state.map_id) {
    loadMapData().then((d) => {
      if (d) renderer.setMap(d, d.id);
    });
  } else {
    renderer.setMap(mapData, state.map_id);
  }

  renderer.syncCore(state.core, renderer.assets?.get('core') ?? null);
  renderer.syncBuildings(state.buildings ?? [], selectedBuildingId);

  const revealed = revealedSet();
  renderer.syncZombies(state.zombies ?? [], revealed);
  renderer.syncDeposits(revealed);
  renderer.syncObstacles(revealed);
  renderer.syncProps(revealed);
  renderer.syncThreatMarkers(state.threat_markers ?? []);

  shaderManager.updateFog(state.fog_mask_base64, state.fog_version);
  shaderManager.setCorePosition(state.core.x, state.core.y);

  processEvents(state);

  // HUD
  updateHud(state);

  // phase transitions — victory/defeat modal
  if (lastPhase !== state.phase) {
    if (state.phase === 'victory') showBanner('✓ Victory — the outbreak is contained.', false, 5000);
    if (state.phase === 'defeat') showBanner('✗ Defeat — the Command Core was overrun.', true, 5000);
    if (state.phase === 'victory' || state.phase === 'defeat') {
      showPhaseModal(state.phase, state);
    }
    lastPhase = state.phase;
  }

  // wave alarm
  if (lastWaveStatus !== 'active' && state.wave?.status === 'active') {
    synth.waveAlarm();
    pushFeed('📣', `Wave ${state.wave.current_wave} inbound`, 'info');
  }
  lastWaveStatus = state.wave?.status ?? null;

  // speed label
  if (state.speed !== lastSpeed) {
    lastSpeed = state.speed;
  }

  // re-evaluate ghost validity against the freshest state
  if (placementType && lastGhostTile) {
    updateGhost(lastGhostTile.tileX, lastGhostTile.tileY);
  }
}

function processEvents(state) {
  const events = state?.events ?? [];
  // Dedup by the monotonic server event id; fall back to content key for pre-id payloads.
  const fresh = [];
  for (const ev of events) {
    const key = ev.id ? `id:${ev.id}` : `${ev.tick}|${ev.event}|${ev.source_id}|${ev.target_id}|${ev.damage}|${ev.gold_gained}`;
    if (eventsSeen.has(key)) continue;
    eventsSeen.add(key);
    fresh.push(ev);
  }
  if (eventsSeen.size > 400) eventsSeen = new Set([...eventsSeen].slice(-200));
  if (!fresh.length) return;
  // Render fresh shots/kills/effects — the server retention window means each
  // event can arrive in up to 5 fresh polls, so do not announce effects twice.
  renderer.syncEvents(fresh, state);
  for (const ev of fresh) handleCombatEvent(ev, state);
}

function handleCombatEvent(ev, state) {
  if (ev.event === 'hit') {
    const building = state?.buildings?.find((b) => b.id === ev.source_id);
    const isPulse = building?.type === 'PulseCannon';
    if (isPulse) synth.pulseThump();
    else synth.laserZap();
    pushFeed('💥', `${buildingLabel(building?.type) ?? 'Tower'} hits zombie #${ev.target_id}`, 'info');
  } else if (ev.event === 'kill') {
    synth.deathBurst();
    if (ev.gold_gained > 0) synth.goldChime();
    pushFeed('+', `Zombie destroyed (+${(ev.gold_gained ?? 0).toFixed(0)}g)`, 'gold');
  } else if (ev.event === 'structure_damaged') {
    const building = state?.buildings?.find((b) => b.id === ev.target_id);
    pushFeed('🧱', `${buildingLabel(building?.type) ?? 'Building'} hit for ${(ev.damage ?? 0).toFixed(1)}`, 'danger');
  } else if (ev.event === 'core_damaged') {
    pushFeed('⚠', `Core hit for ${(ev.damage ?? 0).toFixed(1)}!`, 'danger');
  }
}

/* ------------------------------------------------------------- events + keys */

$('btn-upgrade').addEventListener('click', doUpgradeBuilding);
$('btn-sell').addEventListener('click', doSellBuilding);
$('btn-insp-close').addEventListener('click', deselect);
$('btn-camera').addEventListener('click', () => cameraRig.resetCamera());
$('btn-mute').addEventListener('click', () => {
  synth.unlock();
  muted = synth.toggleMute();
  $('btn-mute').textContent = muted ? '🔇 Muted' : '🔊 Sound';
  $('btn-mute').setAttribute('aria-pressed', String(muted));
});
$('btn-pause').addEventListener('click', doTogglePause);
$('btn-speed').addEventListener('click', doSetSpeed);
$('btn-reset').addEventListener('click', doReset);
$('btn-save').addEventListener('click', openSavesModal);
$('btn-saves-close').addEventListener('click', closeSavesModal);
$('btn-quick-save').addEventListener('click', doQuickSave);
$('btn-resume-auto').addEventListener('click', doResumeAutoSave);
$('btn-phase-reset').addEventListener('click', async () => { closePhaseModal(); await doReset(); });
$('btn-phase-close').addEventListener('click', closePhaseModal);
$('btn-phase-close2').addEventListener('click', closePhaseModal);

window.addEventListener('beforeunload', () => {
  synth.destroy();
  renderer.dispose();
  engine.dispose();
});

/* ------------------------------------------------------------- init */

async function boot() {
  showLoadingOverlay();
  try {
    await Promise.all([loadConfig(), loadMapData()]);
  } catch (err) {
    hideLoadingOverlay();
    showBanner(`Backend unreachable: ${err.message ?? err}`, true, 6000);
    return;
  }

  buildBuildButtons();
  buildMapSelect();

  let assets = new Map();
  try {
    assets = await loadAssets();
  } catch (_) { assets = new Map(); }
  hideLoadingOverlay();
  renderer.setAssets(assets);
  renderer.setConfig(config);
  if (mapData) renderer.setMap(mapData, config?.map_id ?? mapData.id);

  showBanner('Bio defense ready', false, 2600);

  setInterval(poll, POLL_MS);
  poll();
}

boot();
