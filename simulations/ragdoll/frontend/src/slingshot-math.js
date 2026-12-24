/*
 * Pure slingshot math for the V3c ragdoll viewer.
 *
 * No DOM or Babylon dependencies — everything is plain arrays/objects so it
 * can be unit-tested headlessly (Playwright) without WebGL.
 *
 * Conventions:
 *   - `pull` is the world-space vector from the pouch rest point to the
 *     pulled pouch position (elastic stretch, in meters). Pulling toward the
 *     camera / away from the arena means `pull.z < 0` (arena extends +Z).
 *   - Launch velocity is the elastic snap-back: the OPPOSITE of the pull
 *     vector, scaled by LAUNCH_K, clamped to a valid flight magnitude.
 *   - Spin impulse comes from the lateral asymmetry of the pull plus the
 *     pointer release speed.
 *
 * Exposed as window.RagdollSlingshotMath.
 */
(function (root) {
    'use strict';

    const MAX_PULL = 1.3;        // max elastic stretch distance (m)
    const LAUNCH_K = 22.4;       // m/s of launch velocity per meter of pull
    const MAX_SPEED = 45.0;      // absolute server cap (m/s)
    const MIN_SPEED = 1.0;       // below this a pull does not count as a launch
    const MAX_SPIN = 12.0;       // |spin| clamp, rad/s

    function clampPull(pull) {
        const x = (pull && pull[0]) || 0;
        const y = (pull && pull[1]) || 0;
        const z = (pull && pull[2]) || 0;
        const mag = Math.hypot(x, y, z);
        if (mag <= MAX_PULL) return [x, y, z];
        const k = MAX_PULL / mag;
        return [x * k, y * k, z * k];
    }

    // Velocity that the elastic returns the pouch with — the OPPOSITE of the
    // pull, scaled by LAUNCH_K, clamped to MAX_SPEED. Tiny pulls stay below
    // MIN_SPEED so the caller can cancel the launch instead of firing.
    function launchVelocity(pull) {
        const [px, py, pz] = clampPull(pull);
        let vx = -px * LAUNCH_K;
        let vy = -py * LAUNCH_K;
        let vz = -pz * LAUNCH_K;
        const mag = Math.hypot(vx, vy, vz);
        if (mag > MAX_SPEED) {
            const k = MAX_SPEED / mag;
            vx *= k; vy *= k; vz *= k;
        }
        return [vx, vy, vz];
    }

    // Spin impulse (rad/s about the pitch axis, +X): lateral pull asymmetry
    // plus a fraction of the release pointer speed, clamped to +/-MAX_SPIN.
    function spinRads(pull, releaseSpeed) {
        const [px] = clampPull(pull);
        const asym = -px * 3.2;
        const boost = Math.abs(releaseSpeed || 0) * 0.12;
        const signed = asym + Math.sign(releaseSpeed || 0) * boost * 0.5;
        return Math.max(-MAX_SPIN, Math.min(MAX_SPIN, signed));
    }

    // Validity check used by the caller before firing.
    function isLaunchable(velocity, minSpeed) {
        const mag = Math.hypot(velocity[0] || 0, velocity[1] || 0, velocity[2] || 0);
        return mag >= (minSpeed == null ? MIN_SPEED : minSpeed) && mag <= MAX_SPEED;
    }

    // --- V3d: calibrated pull mapping ---
    // Deadzone: a small screen-space drag before any pull registers, so tiny
    // pointer jitter does not move the pouch.
    const PULL_DEADZONE_PX = 8.0;
    // Max pull distance relative to the viewport: 35% of the smaller screen
    // dimension — identical on a phone and a desktop window.
    const PULL_VIEWPORT_FRACTION = 0.35;
    // Non-linear response curve: gentle at small pulls (fine control), steeper
    // near full stretch.  1.35 = quadratic-plus shaping.
    const PULL_CURVE_EXPONENT = 1.35;

    function pullMaxScreenPx(viewportWidth, viewportHeight) {
        const w = Math.max(1, viewportWidth || 800);
        const h = Math.max(1, viewportHeight || 600);
        return PULL_VIEWPORT_FRACTION * Math.min(w, h);
    }

    // Map a raw world-space pull (pre-clamp) + its screen-space displacement to
    // the final pull used for aiming.  Screen offset is in px [dx, dy].
    // Returns a world-space [x, y, z] vector.
    function normalizedPull(rawPull, screenOffsetPx, viewportWidth, viewportHeight) {
        const px = (screenOffsetPx && screenOffsetPx[0]) || 0;
        const py = (screenOffsetPx && screenOffsetPx[1]) || 0;
        const screenMag = Math.hypot(px, py);
        if (screenMag < PULL_DEADZONE_PX) return [0, 0, 0];

        const rp = Array.isArray(rawPull) ? rawPull : [0, 0, 0];
        const rpMag = Math.hypot(rp[0] || 0, rp[1] || 0, rp[2] || 0);
        if (rpMag < 1e-6) return [0, 0, 0];

        const maxPx = pullMaxScreenPx(viewportWidth, viewportHeight);
        const d = Math.min(1, screenMag / maxPx);
        // Non-linear ease: quadratic-plus shaping for fine-grained control.
        const curved = Math.pow(d, PULL_CURVE_EXPONENT);
        const mag = curved * MAX_PULL;
        return [rp[0] / rpMag * mag, rp[1] / rpMag * mag, rp[2] / rpMag * mag];
    }

    root.RagdollSlingshotMath = {
        MAX_PULL,
        LAUNCH_K,
        MAX_SPEED,
        MIN_SPEED,
        MAX_SPIN,
        PULL_DEADZONE_PX,
        PULL_VIEWPORT_FRACTION,
        PULL_CURVE_EXPONENT,
        clampPull,
        launchVelocity,
        spinRads,
        isLaunchable,
        pullMaxScreenPx,
        normalizedPull,
    };
})(typeof window !== 'undefined' ? window : globalThis);
