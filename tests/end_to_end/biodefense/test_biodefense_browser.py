"""Browser end-to-end tests: the biodefense game boots in headless Chromium,
responds to camera controls, and renders the HUD.

The CDN importmap loads @babylonjs/core from esm.sh — headless Chromium must
have network access. If it does not, the suite is skipped with a clear reason.
"""

import json
import time
import urllib.request

import pytest

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not PLAYWRIGHT_AVAILABLE, reason="playwright is not installed"
)


def get_state(base_url):
    with urllib.request.urlopen(
        f"{base_url}/biodefense/state", timeout=5
    ) as resp:
        return json.loads(resp.read().decode())


@pytest.fixture(scope="function")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture(autouse=True)
def reset_game(server_url):
    resp = urllib.request.urlopen(f"{server_url}/biodefense/state", timeout=5)
    assert resp.status == 200
    data = {"action": "reset"}
    req = urllib.request.Request(
        f"{server_url}/biodefense/action",
        data=json.dumps(data).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp2:
            assert resp2.status == 200
    except Exception as e:
        raise RuntimeError(f"Failed to reset biodefense game: {e}")


def test_biodefense_boots_renders_and_receives_state(server_url, browser):
    page = browser.new_page()
    console_errors = []
    page.on(
        "console",
        lambda msg: (
            console_errors.append(msg.text) if msg.type == "error" else None
        ),
    )
    page.on("pageerror", lambda err: console_errors.append(str(err)))

    page.goto(
        f"{server_url}/biodefense/?test=1", wait_until="domcontentloaded"
    )
    page.wait_for_selector("canvas#canvas", timeout=60_000)

    # The server reports a valid state (phase = playing, fog present)
    state = get_state(server_url)
    assert state["phase"] == "playing"
    assert "fog_mask_base64" in state

    # HUD is visible
    page.wait_for_selector("#hud-top", timeout=30_000)

    # Bottom dock is populated with build buttons
    page.wait_for_selector("#build-buttons button", timeout=30_000)

    page.close()


def test_biodefense_mobile_viewport_layout(server_url, browser):
    page = browser.new_page(viewport={"width": 375, "height": 667})
    page.goto(
        f"{server_url}/biodefense/?test=1", wait_until="domcontentloaded"
    )
    page.wait_for_selector("canvas#canvas", timeout=60_000)

    # Top HUD is present and compact
    hud = page.locator("#hud-top")
    hud.wait_for(state="visible", timeout=30_000)

    # Bottom dock is present
    dock = page.locator("#dock")
    dock.wait_for(state="visible", timeout=30_000)

    # Map selector exists
    page.wait_for_selector("#map-select", state="visible", timeout=30_000)

    # Canvas fills the viewport
    canvas = page.locator("canvas#canvas")
    box = canvas.bounding_box()
    assert box is not None
    assert box["width"] >= 360
    assert box["height"] >= 600

    page.close()


def test_biodefense_camera_orbit_and_reset(server_url, browser):
    page = browser.new_page(viewport={"width": 900, "height": 700})
    page.goto(
        f"{server_url}/biodefense/?test=1", wait_until="domcontentloaded"
    )
    page.wait_for_selector("canvas#canvas", timeout=60_000)

    # Wait until the test hook is exposed
    page.wait_for_function(
        "window.__biodefense !== undefined && \
        window.__biodefense.cameraRig !== undefined",
        timeout=30_000,
    )

    # Capture initial camera angles
    initial = page.evaluate(
        "() => {"
        "  const rig = window.__biodefense.cameraRig;"
        "  const cam = rig.camera;"
        "  return { alpha: cam.alpha, beta: cam.beta, radius: cam.radius };"
        "}"
    )

    # Orbit the camera away from the default framing
    page.evaluate(
        "() => {"
        "  const rig = window.__biodefense.cameraRig;"
        "  const cam = rig.camera;"
        "  cam.alpha += 0.6;"
        "  cam.beta = Math.min(1.38, cam.beta + 0.2);"
        "}",
    )

    # The camera angle changed
    after = page.evaluate(
        "() => {"
        "  const rig = window.__biodefense.cameraRig;"
        "  return { alpha: rig.camera.alpha, beta: rig.camera.beta };"
        "}"
    )

    assert abs(after["alpha"] - initial["alpha"]) > 0.1
    assert abs(after["beta"] - initial["beta"]) > 0.05

    # Reset restores the default framing
    page.evaluate(
        "() => window.__biodefense.cameraRig.resetCamera()",
    )
    time.sleep(2.0)
    reset = page.evaluate(
        "() => {"
        "  const rig = window.__biodefense.cameraRig;"
        "  return { alpha: rig.camera.alpha, beta: rig.camera.beta,\
        radius: rig.camera.radius };"
        "}"
    )
    # After reset the radius is close to the default starting radius.
    assert abs(reset["radius"] - initial["radius"]) < 0.5

    page.close()


def test_biodefense_hud_controls(server_url, browser):
    page = browser.new_page(viewport={"width": 900, "height": 700})
    page.goto(
        f"{server_url}/biodefense/?test=1", wait_until="domcontentloaded"
    )
    page.wait_for_selector("canvas#canvas", timeout=60_000)

    # Dock buttons render
    page.wait_for_selector("#build-buttons button", timeout=30_000)

    # Pause button toggles the simulation state via the server
    page.locator("#btn-pause").click()
    time.sleep(1.5)
    state = get_state(server_url)
    assert state["paused"] is True
    page.locator("#btn-pause").click()
    time.sleep(1.5)
    state = get_state(server_url)
    assert state["paused"] is False

    # Reset button resets the authoritative state
    page.locator("#btn-reset").click()
    reset_state = None
    deadline = time.time() + 10
    while time.time() < deadline:
        reset_state = get_state(server_url)
        if reset_state["sim_time"] < 2.0 and not reset_state["paused"]:
            break
        time.sleep(0.2)
    assert reset_state is not None
    # The clock restarted from zero (live loop advances it a little)
    assert reset_state["sim_time"] < 2.0
    assert reset_state["wave"]["current_wave"] == 0

    # Speed button toggles speed
    before_speed = get_state(server_url)["speed"]
    page.locator("#btn-speed").click()
    time.sleep(1.5)
    after_speed = get_state(server_url)["speed"]
    assert after_speed != before_speed

    # Reset speed back to 1.0
    page.locator("#btn-speed").click()
    time.sleep(1.5)

    page.close()


def test_biodefense_saves_modal_opens_and_closes(server_url, browser):
    page = browser.new_page(viewport={"width": 900, "height": 700})
    page.goto(
        f"{server_url}/biodefense/?test=1", wait_until="domcontentloaded"
    )
    page.wait_for_selector("canvas#canvas", timeout=60_000)

    # Saves button opens the modal
    page.locator("#btn-save").click()
    modal = page.locator("#modal-saves")
    modal.wait_for(state="visible", timeout=10_000)

    # Close via the close button
    page.locator("#btn-saves-close").click()
    page.wait_for_selector("#modal-saves", state="hidden", timeout=10_000)

    page.close()
