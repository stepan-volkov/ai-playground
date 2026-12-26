#!/usr/bin/env python3
"""Visual-inspection harness for the biodefense frontend.

Boots a dedicated Flask server with the biodefense simulation enabled on a
free local port, drives a headless Chromium (WebGL via SwiftShader) through
the Sandbox Test Arena, and saves high-resolution screenshots for visual
review of the PBR lighting, terrain shader, fog-of-war and turret combat
FX:

  01_overview.png           tactical overview (core, terrain, fog drift)
  02_idle_turret_closeup.png  low-angle idle turret / core lighting shot
  03_firing_combat.png      low-angle combat shot captured the instant a
                            laser beam is on screen (white-hot core + green
                            sheath + muzzle flash + recoil kick)

The combat frame is grabbed in-page via canvas.toDataURL the moment the
beam mesh appears (the renderer runs with preserveDrawingBuffer), so the
~0.15s beam lifetime is never missed by screenshot latency.

Usage:
  python3 scripts/visual_inspect_biodefense.py [--out DIR]
      [--channel chrome|chromium] [--keep-hud]

Exit code is 0 on success, 1 when the run fails or the page reported
JavaScript errors.
"""

import argparse
import base64
import json
import math
import os
import sys
import threading
import time
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DEFAULT_OUT = "/tmp/biodefense_inspect"
SANDBOX_MAP_ID = "test_arena"
# Turret tiles inside the core's initial vision radius (32.5, 32.5), r=8:
# they cover the northern zombie approach to the Command Core.
TURRET_TILES = [(31, 27), (33, 27), (32, 29)]
IDLE_SHOT_TILE = (31, 27)
COMBAT_SHOT_TILE = (31, 27)

# In-page watcher: the instant a laser beam effect exists, grab the current
# drawing buffer two animation frames later (so the beam has been rendered
# at least once) and expose it as a data URL.
COMBAT_WATCHER_JS = """() => {
    window.__inspectCombat = { done: false, armed: false, data: null };
    const canvas = document.getElementById('canvas');
    const iv = setInterval(() => {
        try {
            const r = window.__biodefense.renderer;
            let armed = false;
            for (const e of r.effects) {
                for (const m of e.meshes ?? []) {
                    if (m.name === 'laser-ray-core') { armed = true; break; }
                }
                if (armed) break;
            }
            if (armed && !window.__inspectCombat.armed) {
                window.__inspectCombat.armed = true;
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    try {
                        window.__inspectCombat.data =
                            canvas.toDataURL('image/png');
                        window.__inspectCombat.done = true;
                    } catch (_) { /* buffer not ready */ }
                    clearInterval(iv);
                }));
            }
        } catch (_) { /* renderer not up yet */ }
    }, 16);
    return true;
}"""


def _get_json(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _post_action(base_url, payload, timeout=10):
    req = urllib.request.Request(
        f"{base_url}/biodefense/action",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def start_server():
    """Boot the dedicated biodefense Flask app on a free port.

    Mirrors tests/end_to_end/biodefense/conftest.py: a dedicated app (not
    the shared solar-system singleton) plus the 60 Hz simulation thread.
    """
    from flask import Flask
    from werkzeug.serving import make_server

    from server.routes.biodefense import biodefense_bp, init_simulation

    app = Flask(__name__)
    app.register_blueprint(biodefense_bp)
    init_simulation()

    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                f"{base_url}/biodefense/state", timeout=1
            ) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.1)
    else:
        raise RuntimeError("biodefense server did not become ready")
    return server, thread, base_url


def _wait_map(base_url, map_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = _get_json(f"{base_url}/biodefense/state")
        if state.get("map_id") == map_id:
            return state
        time.sleep(0.2)
    raise RuntimeError(f"map {map_id!r} never became active")


def _wait_buildings(base_url, btype, count, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = _get_json(f"{base_url}/biodefense/state")
        if sum(1 for b in state["buildings"] if b["type"] == btype) >= count:
            return state
        time.sleep(0.2)
    raise RuntimeError(f"{btype} count below {count} after timeout")


def _ensure_wave_active(base_url):
    """Start the next wave if the server will accept one.

    Waves auto-advance on their own countdown timers, so by the time the
    combat shot is armed a wave may already be active — triggering again
    would 400, and that's fine: zombies are already marching. Errors are
    ignored because the pump below keeps retrying.
    """
    try:
        state = _get_json(f"{base_url}/biodefense/state")
        wave = state.get("wave") or {}
        if wave.get("status") == "active":
            return
        _post_action(base_url, {"action": "trigger_wave"})
    except Exception:
        pass


def _start_wave_pump(base_url, stop_event):
    """Background thread: trigger the next wave as soon as it's allowed."""
    while not stop_event.is_set():
        _ensure_wave_active(base_url)
        stop_event.wait(2.0)


def _find_tile_pixel(page, tile_x, tile_z):
    """Screen pixel whose ground pick lands on the given tile.

    Only pixels where the canvas is the topmost element are accepted: HUD
    panels (#hud-top stats, #events, #dock) sit above the canvas with
    pointer-events enabled, and a click landing on one of those never
    reaches the canvas pointer handlers.
    """
    return page.evaluate(
        """([tx, tz]) => {
            const { engine, scene } = window.__biodefense;
            const canvas = document.getElementById('canvas');
            const w = canvas.clientWidth;
            const h = canvas.clientHeight;
            for (let y = 8; y < h; y += 4) {
                for (let x = 8; x < w; x += 4) {
                    if (document.elementFromPoint(x, y) !== canvas) continue;
                    const p = scene.pick(x, y, (m) => m === engine.ground);
                    if (p && p.hit && p.pickedPoint) {
                        const wx = Math.floor(p.pickedPoint.x + 32);
                        const wz = Math.floor(p.pickedPoint.z + 32);
                        if (wx === tx && wz === tz) {
                            return { x: x, y: y };
                        }
                    }
                }
            }
            return null;
        }""",
        [tile_x, tile_z],
    )


def _place_turret(page, base_url, tile_x, tile_z, expected_count):
    # Arm the build button only when placement is not already active —
    # clicking the active button toggles placement mode off.
    active = page.evaluate("""() => document.querySelector(
            '#build-buttons button[data-type="LaserTurret"]')?.dataset.active
        """)
    if active != "true":
        page.click('#build-buttons button[data-type="LaserTurret"]')
    pixel = _find_tile_pixel(page, tile_x, tile_z)
    if pixel is None:
        raise RuntimeError(f"tile ({tile_x},{tile_z}) not pickable")
    page.mouse.click(pixel["x"], pixel["y"])
    # Confirm the server accepted this placement before arming the next one.
    count = 0
    deadline = time.time() + 10
    while time.time() < deadline:
        state = _get_json(f"{base_url}/biodefense/state")
        turret_types = [b["type"] for b in state["buildings"]]
        count = turret_types.count("LaserTurret")
        if count >= expected_count:
            time.sleep(0.4)  # let the fog/vision update
            return
        time.sleep(0.2)
    raise RuntimeError(
        f"LaserTurret placement at ({tile_x},{tile_z}) never landed "
        f"(server count {count} < {expected_count})"
    )


def _set_camera(page, tile_x, tile_z, radius, alpha, beta):
    page.evaluate(
        """([tx, tz, radius, alpha, beta]) => {
            const rig = window.__biodefense.cameraRig;
            const cam = rig.camera;
            rig._resetAnim = null;
            cam.target.set(tx + 0.5 - 32, 0, tz + 0.5 - 32);
            cam.radius = radius;
            cam.alpha = alpha;
            cam.beta = beta;
        }""",
        [tile_x, tile_z, radius, alpha, beta],
    )


def _hide_hud(page):
    page.evaluate("""() => {
        for (const id of ['hud-top', 'dock', 'events-panel', 'banner',
                          'inspector']) {
            const el = document.getElementById(id);
            if (el) el.style.display = 'none';
        }
    }""")


def _capture_combat_frame(page, out_path, timeout=90):
    """Wait for the in-page beam watcher to grab a firing frame."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = page.evaluate("() => window.__inspectCombat")
        if result.get("done") and result.get("data"):
            raw = result["data"].split(",", 1)[1]
            with open(out_path, "wb") as fh:
                fh.write(base64.b64decode(raw))
            return True
        time.sleep(0.1)
    return False


def _run_inspection(base_url, args):
    from playwright.sync_api import sync_playwright

    launch_kwargs = {"headless": True}
    if args.channel == "chrome":
        launch_kwargs["channel"] = "chrome"
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(
                **launch_kwargs,
                args=[
                    "--enable-unsafe-swiftshader",
                    "--use-angle=swiftshader",
                    "--ignore-gpu-blocklist",
                ],
            )
        except Exception:
            # Fall back to the Playwright-bundled chromium when the system
            # Chrome channel is unavailable.
            browser = p.chromium.launch(
                **launch_kwargs,
                args=[
                    "--enable-unsafe-swiftshader",
                    "--use-angle=swiftshader",
                    "--ignore-gpu-blocklist",
                ],
            )

        page_errors = []

        def _on_console(msg):
            # Network-level 404s for optional GLB assets are expected: the
            # repo ships without some .glbs and the loader falls back to
            # procedural meshes. They are not JavaScript errors.
            if msg.type == "error" and "Failed to load resource" not in msg.text:
                page_errors.append(msg.text)

        try:
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", _on_console)

            url = f"{base_url}/biodefense/?test=1"
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_selector("canvas#canvas", timeout=60_000)
            page.wait_for_function(
                "window.__biodefense !== undefined &&"
                " window.__biodefense.cameraRig !== undefined",
                timeout=30_000,
            )
            page.wait_for_selector("#build-buttons button", timeout=30_000)
            # The overlay gets .hidden (display:none) once assets finish.
            page.wait_for_function(
                "() => !!document.querySelector('#loading-overlay.hidden')",
                timeout=90_000,
            )

            # Fresh session on the Sandbox Test Arena.
            _post_action(base_url, {"action": "reset"})
            page.select_option("#map-select", SANDBOX_MAP_ID)
            _wait_map(base_url, SANDBOX_MAP_ID)
            time.sleep(1.0)

            # Laser turrets guarding the northern approach.
            placed = 0
            for expected, (tile_x, tile_z) in enumerate(TURRET_TILES, start=1):
                try:
                    _place_turret(page, base_url, tile_x, tile_z, expected)
                    placed += 1
                except Exception as exc:
                    print(f"placement ({tile_x},{tile_z}) failed: {exc}")
            if placed == 0:
                raise RuntimeError("no laser turrets could be placed")
            _wait_buildings(base_url, "LaserTurret", placed)
            print(f"placed {placed} laser turrets")

            if not args.keep_hud:
                _hide_hud(page)

            # 02 — idle close-up: low angle on a turret while no wave runs
            # (optic breathing, scan sweep, contact shadows, IBL).
            tx, tz = IDLE_SHOT_TILE
            _set_camera(page, tx, tz, 5.5, -math.pi / 2 + 0.55, 1.22)
            time.sleep(2.5)
            idle_path = os.path.join(args.out, "02_idle_turret_closeup.png")
            page.screenshot(path=idle_path)
            print(f"saved {idle_path}")

            # 01 — tactical overview: default framing, fog drifting.
            page.evaluate("() => window.__biodefense.cameraRig.resetCamera()")
            time.sleep(3.5)
            overview_path = os.path.join(args.out, "01_overview.png")
            page.screenshot(path=overview_path)
            print(f"saved {overview_path}")

            # 03 — combat: low angle on the turret, wave triggered, frame
            # grabbed the instant a beam is on screen.
            cx, cz = COMBAT_SHOT_TILE
            _set_camera(page, cx, cz, 6.5, -math.pi / 2 + 1.0, 1.24)
            page.evaluate(COMBAT_WATCHER_JS)
            _ensure_wave_active(base_url)
            # Keep waves flowing for the whole capture window: each cleared
            # wave starts a countdown, and the pump fires the next one the
            # moment the server accepts it, so beams keep coming.
            wave_stop = threading.Event()
            pumper = threading.Thread(
                target=_start_wave_pump,
                args=(base_url, wave_stop),
                daemon=True,
            )
            pumper.start()
            combat_path = os.path.join(args.out, "03_firing_combat.png")
            try:
                captured = _capture_combat_frame(page, combat_path)
            finally:
                wave_stop.set()
                pumper.join(timeout=5)
            if captured:
                print(f"saved {combat_path} (beam captured)")
            else:
                print("beam capture timed out — saving fallback frame")
                page.screenshot(path=combat_path)
                page.close()
                return False

            page.close()
        except Exception:
            if page_errors:
                print("page errors reported before failure:")
                for err in page_errors[:10]:
                    print(f"  - {err}")
            raise
        finally:
            browser.close()

    if page_errors:
        print("page errors reported:")
        for err in page_errors[:10]:
            print(f"  - {err}")
        return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Capture biodefense screenshots for visual inspection"
    )
    parser.add_argument(
        "--out", default=DEFAULT_OUT, help="output directory for screenshots"
    )
    parser.add_argument(
        "--channel",
        default="chrome",
        choices=["chrome", "chromium"],
        help="Playwright browser channel",
    )
    parser.add_argument(
        "--keep-hud",
        action="store_true",
        help="keep the HUD visible in screenshots",
    )
    args = parser.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    server, thread, base_url = start_server()
    print(f"biodefense server: {base_url}")
    try:
        ok = _run_inspection(base_url, args)
    finally:
        server.shutdown()
        thread.join(timeout=5)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
