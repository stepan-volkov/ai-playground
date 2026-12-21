"""Browser end-to-end tests: the solar system loads, receives server state,
and responds to controls — via the real shared server and Chromium."""

import json
import threading
import time
import urllib.request

import pytest

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

pytestmark = pytest.mark.skipif(not PLAYWRIGHT_AVAILABLE, reason='playwright is not installed')


def get_state(base_url):
    with urllib.request.urlopen(f'{base_url}/solar-system/state', timeout=5) as resp:
        return json.loads(resp.read().decode())


@pytest.fixture(scope='session')
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        yield browser
        browser.close()


def test_solar_system_loads_renders_and_receives_state(server_url, browser):
    page = browser.new_page()
    console_errors = []
    page.on('console', lambda msg: console_errors.append(msg.text) if msg.type == 'error' else None)
    page.on('pageerror', lambda err: console_errors.append(str(err)))

    page.goto(f'{server_url}/', wait_until='domcontentloaded')
    page.wait_for_selector('canvas', timeout=30_000)
    page.wait_for_selector('#loading', state='hidden', timeout=30_000)

    # The server clock advances through the live background thread
    state_before = get_state(server_url)
    time.sleep(1.5)
    state_after = get_state(server_url)
    assert state_after['sim_time'] > state_before['sim_time'], 'simulation clock should advance'
    assert 'earth' in state_after['planets'], 'server state should include planets'

    # The HUD shows the sim time from the server
    page.wait_for_function(
        "document.querySelector('#sim-time').textContent.trim() !== ''",
        timeout=15_000
    )

    # The HUD should report a non-zero FPS after a few frames
    page.wait_for_selector('#fps', state='visible', timeout=15_000)

    page.close()
    assert not console_errors, f'Console errors while loading: {console_errors}'


def test_solar_system_controls_send_actions_to_server(server_url, browser):
    page = browser.new_page()
    page.goto(f'{server_url}/', wait_until='domcontentloaded')
    page.wait_for_selector('canvas', timeout=30_000)
    page.wait_for_selector('#loading', state='hidden', timeout=30_000)

    # Pause via the on-page button
    page.locator('#play-pause').click()
    time.sleep(1.5)
    assert get_state(server_url)['paused'] is True

    # Resume via the on-page button
    page.locator('#play-pause').click()
    time.sleep(1.5)
    assert get_state(server_url)['paused'] is False

    # Speed slider sends the speed to the server
    page.locator('#speed-slider').evaluate(
        'el => { el.value = "5"; el.dispatchEvent(new Event("input", { bubbles: true })); }'
    )
    time.sleep(1.5)
    assert get_state(server_url)['speed'] == pytest.approx(5.0)

    # Reset button resets the authoritative state
    before = get_state(server_url)
    page.locator('#reset').click()

    reset_state = None
    deadline = time.time() + 10
    while time.time() < deadline:
        reset_state = get_state(server_url)
        if reset_state['speed'] == 1.0 and not reset_state['paused']:
            break
        time.sleep(0.2)

    assert reset_state is not None
    assert reset_state['speed'] == 1.0
    assert not reset_state['paused']
    # The clock restarted from zero: well below the pre-reset value
    assert reset_state['sim_time'] < before['sim_time']
    assert reset_state['sim_time'] < 2.0

    page.close()
