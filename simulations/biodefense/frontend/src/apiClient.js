/**
 * apiClient.js — Promise-based transport adapter for the biodefense backend.
 *
 * Deliberately decoupled from the DOM and from Babylon: vanilla fetch + JSON,
 * no framework imports, so the adapter can be reused (or swapped) by a future
 * iOS offline port without dragging the 3D stack along. Errors reject as
 * normal Error objects; callers decide how to present them.
 *
 * - `getConfig()` / `getState()` are poll-oriented: concurrent callers share
 *   the same in-flight request (request coalescing) so a slow backend never
 *   piles up duplicate polls.
 * - `sendAction()` validates nothing but the transport: the server owns the
 *   rules and returns useful error messages via the `error` field.
 */

const BASE = '/biodefense';
const DEFAULT_TIMEOUT_MS = 15000;

function errorMessage(err, fallback) {
  if (err instanceof Error) return err.message;
  return fallback;
}

/** Single JSON request helper with a timeout and uniform error shape. */
async function request(url, { method = 'GET', body = null, timeout = DEFAULT_TIMEOUT_MS, keepalive = false } = {}) {
  if (keepalive) {
    const resp = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      keepalive: true,
    });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return resp.json().catch(() => ({}));
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const resp = await fetch(url, {
      method,
      headers: body !== null ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== null ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      signal: controller.signal,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = data?.error || `HTTP ${resp.status}`;
      throw new Error(detail);
    }
    return data;
  } catch (err) {
    if (err?.name === 'AbortError') throw new Error('Request timed out');
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

export default class ApiClient {
  /**
   * @param {string} base base path of the biodefense blueprint ('/biodefense')
   */
  constructor(base = BASE) {
    this.base = base.replace(/\/$/, '');
    this._statePromise = null; // in-flight getState() coalescer
  }

  /** Static config: building defs, core upgrades, maps. */
  async getConfig() {
    return request(`${this.base}/config`);
  }

  /**
   * Live simulation snapshot. In-flight requests are shared so a ~20 Hz poll
   * loop never stacks up overlapping GET /state calls.
   */
  async getState() {
    if (this._statePromise) return this._statePromise;
    this._statePromise = request(`${this.base}/state`)
      .finally(() => { this._statePromise = null; });
    return this._statePromise;
  }

  /** Map layout (obstacles, deposits, spawn zones, waves). */
  async getMap() {
    return request(`${this.base}/map`);
  }

  /**
   * Send one validated action. Returns the action result object from the
   * server (e.g. { placed: true, building_id, gold }). Throws on rejection.
   */
  async sendAction(body) {
    const data = await request(`${this.base}/action`, { method: 'POST', body });
    return data?.result ?? null;
  }

  /** List saved slots (newest first). Returns an array of slot metas. */
  async listSaves() {
    const data = await request(`${this.base}/saves`);
    return data?.saves ?? [];
  }

  /** Quick-save the current sim state into a slot. Returns the slot meta. */
  async saveSlot(slotId, { keepalive = false } = {}) {
    const data = await request(`${this.base}/saves`, {
      method: 'POST',
      body: { op: 'save', slot_id: slotId },
      keepalive,
    });
    return data?.slot ?? null;
  }

  /** Load a slot back into the simulation. Returns the slot meta or null. */
  async loadSlot(slotId) {
    const data = await request(`${this.base}/saves`, {
      method: 'POST',
      body: { op: 'load', slot_id: slotId },
    });
    return data?.slot ?? null;
  }

  /** Delete one slot. Returns { slot_id } or throws on missing slot. */
  async deleteSlot(slotId) {
    const data = await request(`${this.base}/saves`, {
      method: 'DELETE',
      body: { slot_id: slotId },
    });
    return data ?? null;
  }

  /**
   * Import a full snapshot (e.g. from an exported save payload).
   * Returns the validated map id.
   */
  async importSnapshot(snapshot, slotId) {
    const data = await request(`${this.base}/saves`, {
      method: 'POST',
      body: { op: 'import', slot_id: slotId ?? 'import', snapshot },
    });
    return data ?? null;
  }
}
