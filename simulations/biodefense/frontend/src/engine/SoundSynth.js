/**
 * SoundSynth: procedural Web Audio sound synthesizer.
 *
 * Design: keep the node graph bounded (MAX_ACTIVE_NODES), use short
 * envelopes, and unlock the AudioContext on the first user gesture.
 */
export default class SoundSynth {
  constructor() {
    this.ctx = null;
    this.masterGain = null;
    this.muted = false;
    this._unlocked = false;
  }

  _ensureContext() {
    if (this.ctx) return this.ctx;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    this.ctx = new AC();
    this.masterGain = this.ctx.createGain();
    this.masterGain.gain.value = this.muted ? 0.0 : 0.55;
    this.masterGain.connect(this.ctx.destination);
    return this.ctx;
  }

  /** Call from a user gesture. Safe to call repeatedly. */
  unlock() {
    if (this._unlocked) return;
    const ctx = this._ensureContext();
    if (!ctx) return;
    this._unlocked = true;
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => {});
    }
  }

  /** Any pointer/tap that counts as a user gesture unlocks audio. */
  attachUnlock(target) {
    if (!target) return () => {};
    const handler = () => this.unlock();
    target.addEventListener('pointerdown', handler, { once: false, passive: true });
    window.addEventListener('keydown', handler, { passive: true });
    return () => {
      target.removeEventListener('pointerdown', handler);
      window.removeEventListener('keydown', handler);
    };
  }

  toggleMute() {
    this.muted = !this.muted;
    if (this.masterGain) this.masterGain.gain.value = this.muted ? 0.0 : 0.55;
    return this.muted;
  }

  setMuted(value) {
    this.muted = !!value;
    if (this.masterGain) this.masterGain.gain.value = this.muted ? 0.0 : 0.55;
  }

  isMuted() {
    return this.muted;
  }

  _tone({
    type = 'sine', start = 440, end = null, duration = 0.12,
    gainStart = 0.32, gainEnd = 0.001, attack = 0.005,
  }) {
    if (!this.ctx || !this._unlocked || this.muted) return;
    const ctx = this.ctx;

    try {
      const t0 = ctx.currentTime;
      const osc = ctx.createOscillator();
      osc.type = type;
      osc.frequency.setValueAtTime(start, t0);
      if (end !== null && end !== start) {
        osc.frequency.exponentialRampToValueAtTime(Math.max(end, 1), t0 + duration);
      }
      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0, t0);
      gain.gain.linearRampToValueAtTime(gainStart, t0 + attack);
      gain.gain.exponentialRampToValueAtTime(gainEnd, t0 + duration);
      osc.connect(gain);
      gain.connect(this.masterGain);
      osc.start(t0);
      osc.stop(t0 + duration + 0.05);
      const release = () => {
        try { osc.disconnect(); gain.disconnect(); } catch (_) { /* noop */ }
      };
      osc.onended = release;
    } catch (_) {
      /* noop */
    }
  }

  /** Laser zap: pitch drop from high to low 22→2 ms sweep. */
  laserZap() {
    this._tone({ type: 'sawtooth', start: 1180, end: 110, duration: 0.16, gainStart: 0.18 });
    this._tone({ type: 'square', start: 920, end: 120, duration: 0.1, gainStart: 0.1, attack: 0.004 });
  }

  /** Pulse cannon: deep thump + click. */
  pulseThump() {
    this._tone({ type: 'sine', start: 150, end: 42, duration: 0.22, gainStart: 0.4, attack: 0.008 });
    this._tone({ type: 'square', start: 880, end: 540, duration: 0.03, gainStart: 0.08, attack: 0.002 });
  }

  /** Gold deposit mined / extracted: quick two-note chime. */
  goldChime() {
    this._tone({ type: 'sine', start: 784, end: 784, duration: 0.09, gainStart: 0.2, attack: 0.005 });
    setTimeout(() => this._tone({ type: 'triangle', start: 1175, end: 1175, duration: 0.12, gainStart: 0.18, attack: 0.005 }), 65);
  }

  /** Radar ping: soft high ping with short decay. */
  radarPing() {
    this._tone({ type: 'sine', start: 1900, end: 1500, duration: 0.35, gainStart: 0.09, attack: 0.01 });
  }

  /** Core took damage: two low warning pulses. */
  coreDamageAlert() {
    this._tone({ type: 'square', start: 210, end: 120, duration: 0.18, gainStart: 0.28, attack: 0.01 });
    setTimeout(() => this._tone({ type: 'square', start: 180, end: 90, duration: 0.22, gainStart: 0.24, attack: 0.01 }), 150);
  }

  /** Building placed/reinforced: small confirmation tick. */
  placementTick() {
    this._tone({ type: 'triangle', start: 520, end: 520, duration: 0.07, gainStart: 0.16, attack: 0.004 });
  }

  /** Zombie death burst: short squelch + thud. */
  deathBurst() {
    this._tone({ type: 'sawtooth', start: 320, end: 60, duration: 0.2, gainStart: 0.16, attack: 0.006 });
    this._tone({ type: 'sine', start: 90, end: 40, duration: 0.16, gainStart: 0.22, attack: 0.004 });
  }

  /** Wave start: rising alarm blip. */
  waveAlarm() {
    this._tone({ type: 'triangle', start: 620, end: 900, duration: 0.14, gainStart: 0.17, attack: 0.005 });
    setTimeout(() => this._tone({ type: 'triangle', start: 880, end: 1240, duration: 0.18, gainStart: 0.16, attack: 0.005 }), 110);
  }

  destroy() {
    try {
      if (this.ctx) this.ctx.close();
    } catch (_) { /* noop */ }
    this.ctx = null;
    this.masterGain = null;
    this._unlocked = false;
  }
}
