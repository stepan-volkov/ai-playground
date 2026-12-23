/*
 * Pure camera math for the V3c ragdoll frontend.
 *
 * No DOM or Babylon dependencies — everything is plain arrays/objects so it
 * can be unit-tested headlessly (Node or Playwright) without WebGL.
 *
 * Exports window.RagdollCameraMath.
 */
(function (root) {
    'use strict';

    const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
    const lerp = (a, b, t) => a + (b - a) * t;

    // Critically damped spring smoothing (exact analytic solution).
    // Returns [newX, newVelocity] along one axis.
    function smoothDamp1(current, target, currentVelocity, smoothTime, deltaTime) {
        if (deltaTime <= 0) return [current, currentVelocity];
        const omega = 2.0 / Math.max(0.0001, smoothTime);
        const dt = Math.min(deltaTime, 0.25);
        const x0 = current - target;
        const exp = Math.exp(-omega * dt);
        const B = currentVelocity + omega * x0;
        const newPos = target + (x0 + B * dt) * exp;
        const newVel = (B - omega * x0 - omega * B * dt) * exp;
        return [newPos, newVel];
    }

    // 3D SmoothDamp. `target` is [x, y, z]; current and velocity are [x, y, z].
    function smoothDamp3(current, target, velocity, smoothTime, deltaTime) {
        if (deltaTime <= 0) return { position: [current[0], current[1], current[2]], velocity: [velocity[0], velocity[1], velocity[2]] };
        const out = [], outVel = [];
        for (let i = 0; i < 3; i++) {
            const [nx, nv] = smoothDamp1(current[i], target[i], velocity[i], smoothTime, deltaTime);
            out.push(nx);
            outVel.push(nv);
        }
        return { position: out, velocity: outVel };
    }

    // Look-ahead target that leads the ragdoll along its velocity vector so
    // upcoming obstacles stay in frame.
    function lookAheadTarget(pos, vel, leadSeconds) {
        const lead = (typeof leadSeconds === 'number' && isFinite(leadSeconds)) ? leadSeconds : 0.30;
        const v = vel || [0, 0, 0];
        return [pos[0] + (v[0] || 0) * lead, pos[1] + (v[1] || 0) * lead, pos[2] + (v[2] || 0) * lead];
    }

    // Follow-distance scaling (flight chase): tight close-up at racing speed,
    // never wider than 5.5 m so the body stays legible up close.
    function followDistance(speed, height) {
        const s = Math.max(0, speed || 0);
        const h = Math.max(0, height || 0);
        return clamp(3.6 + s * 0.06 + h * 0.05, 3.5, 5.5);
    }

    // Pre-launch aim framing: slightly offset rear three-quarter view.
    // position = center + (r*cos(elev)*cos(alpha), r*sin(elev), r*cos(elev)*sin(alpha))
    const PRE_LAUNCH_RADIUS = 6.8;
    const PRE_LAUNCH_ELEVATION_DEG = 22;
    const PRE_LAUNCH_ALPHA_DEG = -40;

    // Landing inspection framing (post-settle): elevated, unobstructed.
    const LANDING_MAX_RADIUS = 10.5;

    // Ray-AABB (slab) intersection. Returns the distance t to the entry point,
    // or null when the ray misses.
    function rayIntersectAABB(origin, dir, box) {
        const [ox, oy, oz] = origin;
        const [dx, dy, dz] = dir;
        let tmin = -Infinity, tmax = Infinity;
        const mins = [box.min[0], box.min[1], box.min[2]];
        const maxs = [box.max[0], box.max[1], box.max[2]];
        const originArr = [ox, oy, oz];
        const dirArr = [dx, dy, dz];
        for (let i = 0; i < 3; i++) {
            const d = dirArr[i];
            if (Math.abs(d) < 1e-12) {
                if (originArr[i] < mins[i] || originArr[i] > maxs[i]) return null;
                continue;
            }
            let t0 = (mins[i] - originArr[i]) / d;
            let t1 = (maxs[i] - originArr[i]) / d;
            if (t0 > t1) { const tmp = t0; t0 = t1; t1 = tmp; }
            tmin = Math.max(tmin, t0);
            tmax = Math.min(tmax, t1);
            if (tmin > tmax) return null;
        }
        if (tmax < 0) return null;
        return tmin >= 0 ? tmin : 0.0;
    }

    // Find the closest occluder AABB between `origin` (ragdoll) and `target`
    // (camera position). Returns {box, t, entry} or null.
    function blockingObstacle(origin, target, obstacles) {
        const dx = target[0] - origin[0];
        const dy = target[1] - origin[1];
        const dz = target[2] - origin[2];
        const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
        if (dist < 1e-6) return null;
        const dir = [dx / dist, dy / dist, dz / dist];
        let best = null;
        for (const entry of obstacles) {
            const box = entry.box || entry;
            const t = rayIntersectAABB(origin, dir, box);
            if (t !== null && t < dist - 0.35 && (best === null || t < best.t)) {
                best = { box, t, entry: entry };
            }
        }
        return best;
    }

    // Scan candidate camera positions around the ragdoll (same radius) for a
    // clear line of sight. Returns the candidate closest to the current
    // position that is unobstructed, or the current position (clear: false).
    //
    // Positions use the same convention as BABYLON.ArcRotateCamera:
    //   position = center + (r*cos(elevation)*cos(alpha), r*sin(elevation), r*cos(elevation)*sin(alpha))
    // which makes the returned `azimuth` directly assignable to camera.alpha
    // and `elevation` maps to camera.beta = 90deg - elevation.
    function findClearVantage(center, currentPos, obstacles, options) {
        const opts = options || {};
        const rel0 = [currentPos[0] - center[0], currentPos[1] - center[1], currentPos[2] - center[2]];
        const currentR = Math.hypot(rel0[0], rel0[1], rel0[2]);
        const radius = opts.radius || currentR;
        const azDeltaSteps = opts.azimuthDeltas || [0, -22, 22, -45, 45, -67, 67, -90, 90, -135, 135];
        const elevDeltas = opts.elevationDeltas || [0, 12, 24];

        const currentAz = Math.atan2(rel0[2], rel0[0]); // Babylon alpha
        const currentElev = Math.asin(clamp(rel0[1] / (currentR || 1), -1, 1));

        const positionFor = (az, elev) => [
            center[0] + radius * Math.cos(elev) * Math.cos(az),
            center[1] + radius * Math.sin(elev),
            center[2] + radius * Math.cos(elev) * Math.sin(az),
        ];

        const candidates = [];
        for (const da of azDeltaSteps) {
            for (const de of elevDeltas) {
                const az = currentAz + da * Math.PI / 180;
                const elev = clamp(currentElev + de * Math.PI / 180, 0.15, 1.25);
                candidates.push({ az, elev, score: Math.abs(da) + Math.abs(de) * 0.6 });
            }
        }
        candidates.sort((a, b) => a.score - b.score);

        // Evaluate every candidate: prefer the fully-clear one, then the one
        // whose nearest blocker is farthest from the ragdoll (least occlusion).
        let best = null;
        for (const c of candidates) {
            const target = positionFor(c.az, c.elev);
            const blocked = blockingObstacle(center, target, obstacles);
            let score;
            if (!blocked) {
                score = Infinity - c.score * 0.001;
            } else {
                // Greater nearest-blocker distance = less occlusion. Small
                // tie-break toward the candidate closest to the current angle.
                score = blocked.t + c.score * 0.001;
            }
            if (!best || score > best.score) best = { az: c.az, elev: c.elev, score, blocked: !!blocked, target };
        }
        const chosen = best || candidates[0];
        const target = chosen.target || positionFor(chosen.az, chosen.elev);
        return { position: target, radius, azimuth: chosen.az, elevation: chosen.elev, clear: !(chosen.blocked) };
    }

    root.RagdollCameraMath = {
        clamp,
        lerp,
        smoothDamp1,
        smoothDamp3,
        lookAheadTarget,
        followDistance,
        rayIntersectAABB,
        blockingObstacle,
        findClearVantage,
        PRE_LAUNCH_RADIUS,
        PRE_LAUNCH_ELEVATION_DEG,
        PRE_LAUNCH_ALPHA_DEG,
        LANDING_MAX_RADIUS,
        LANDING_ELEVATION_DEG: 42,
        LANDING_SPEED_THRESHOLD: 0.5,
    };
})(typeof window !== 'undefined' ? window : globalThis);
