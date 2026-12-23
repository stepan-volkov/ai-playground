"""Slingshot tests for the V3c viewer + backend launch contract.

Split in two:
  1. Pure JS tests (slingshot-math.js) loaded headlessly into a Playwright
     page — no server, no WebGL, no Babylon.js.
  2. In-memory physics tests for the velocity validation and launch/preview/
     reset transitions.
"""

import math
import os

import pytest

from simulations.ragdoll.backend.physics import Physics

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

PLAYWRIGHT_MARK = pytest.mark.skipif(
    not PLAYWRIGHT_AVAILABLE, reason='playwright is not installed'
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
SLINGSHOT_MATH_PATH = os.path.join(
    REPO_ROOT, 'simulations', 'ragdoll', 'frontend', 'src', 'slingshot-math.js'
)


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        yield browser
        browser.close()


@pytest.fixture(scope='module')
def page(browser):
    page = browser.new_page()
    page.goto('about:blank')
    page.add_script_tag(path=SLINGSHOT_MATH_PATH)
    return page


# -- Pure slingshot math (JS) --------------------------------------------

@PLAYWRIGHT_MARK
class TestClampPull:
    def test_small_pull_unchanged(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.clampPull([0.5, 0.3, 0.2]);
        }''')
        assert result[0] == pytest.approx(0.5)
        assert result[1] == pytest.approx(0.3)
        assert result[2] == pytest.approx(0.2)

    def test_oversized_pull_clamped_to_max(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.clampPull([10.0, 0.0, 0.0]);
        }''')
        mag = math.hypot(result[0], result[1], result[2])
        assert mag == pytest.approx(1.3, abs=1e-9)
        # Direction preserved.
        assert result[0] > 0
        assert result[1] == pytest.approx(0.0, abs=1e-9)

    def test_null_or_garbage_pull_returns_zero_vector(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.clampPull(null);
        }''')
        assert result == [0, 0, 0]


@PLAYWRIGHT_MARK
class TestLaunchVelocity:
    def test_velocity_is_opposite_of_pull_and_scaled(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.launchVelocity([0.5, -0.2, 0.1]);
        }''')
        # -pull * 22.4
        assert result[0] == pytest.approx(-0.5 * 22.4, abs=1e-6)
        assert result[1] == pytest.approx(0.2 * 22.4, abs=1e-6)
        assert result[2] == pytest.approx(-0.1 * 22.4, abs=1e-6)

    def test_velocity_capped_near_maximum_pull(self, page):
        # Max stretch (1.3 m) * LAUNCH_K (22.4 m/s/m) = 29.12 m/s — under the
        # server-side 45 m/s cap, so a full pull is fully launchable.
        result = page.evaluate('''() => {
            const v = RagdollSlingshotMath.launchVelocity([1.3, 1.3, 1.3]);
            return [Math.hypot(v[0], v[1], v[2]), RagdollSlingshotMath.isLaunchable(v)];
        }''')
        mag, launchable = result
        assert mag == pytest.approx(1.3 * 22.4, abs=1e-6)
        assert launchable is True

    def test_direct_velocity_above_cap_fails_launchable(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.isLaunchable([0.0, 30.0, 40.0]);
        }''')
        assert result is False

    def test_tiny_pull_yields_sub_floor_velocity(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.isLaunchable(RagdollSlingshotMath.launchVelocity([0.005, 0.0, 0.0]));
        }''')
        assert result is False

    def test_launchable_velocity_accepted(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.isLaunchable(RagdollSlingshotMath.launchVelocity([0.5, 0.5, 0.5]));
        }''')
        assert result is True


@PLAYWRIGHT_MARK
class TestSpinRads:
    def test_asymmetry_driven_spin_and_clamp(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.spinRads([1.2, 0.0, 0.0], 0.0);
        }''')
        # -px * 3.2 = -3.84 → within [-12, 12]
        assert result == pytest.approx(-1.2 * 3.2, abs=1e-9)

    def test_spin_clamped_to_twelve(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.spinRads([1.3, 0.0, 0.0], 1000.0);
        }''')
        assert abs(result) <= 12.0 + 1e-9

    def test_zero_pull_zero_spin(self, page):
        result = page.evaluate('''() => {
            return RagdollSlingshotMath.spinRads([0.0, 0.0, 0.0], 0.0);
        }''')
        assert result == pytest.approx(0.0, abs=1e-9)


# -- In-memory physics slingshot validation -----------------------------

def _fresh():
    return Physics(world_id='mega_staircase')


class TestSlingshotPhysics:
    def test_launch_with_explicit_velocity_sets_velocities(self):
        physics = _fresh()
        ok = physics.launch(velocity=[0.0, 12.0, 18.0], spin_rads=0.0)
        assert ok is True
        for node in physics.nodes.values():
            v = node.velocity(1.0 / 90.0)
            # All nodes share the same translation component (+ spin-driven
            # rotation about the CM). Velocity must be finite.
            assert all(math.isfinite(c) for c in v)

    def test_launch_rejects_out_of_range_velocity(self):
        physics = _fresh()
        assert physics.launch(velocity=[0.0, 0.5, 0.5]) is False  # below floor
        physics = _fresh()
        assert physics.launch(velocity=[0.0, 40.0, 40.0]) is False  # above cap
        physics = _fresh()
        assert physics.launch(velocity=[float('nan'), 12.0, 18.0]) is False
        physics = _fresh()
        assert physics.launch(velocity="nonsense") is False
        physics = _fresh()
        assert physics.launch(velocity=[1.0, 2.0]) is False

    def test_launch_clamps_spin(self):
        physics = _fresh()
        # Out-of-range spin is clamped (never raises); launch proceeds.
        assert physics.launch(velocity=[0.0, 12.0, 18.0], spin_rads=100.0) is True

    def test_launch_once_blocks_second_launch(self):
        physics = _fresh()
        assert physics.launch(velocity=[0.0, 12.0, 18.0]) is True
        assert physics.launch(velocity=[0.0, 12.0, 18.0]) is False

    def test_preview_arc_follows_given_velocity(self):
        physics = _fresh()
        cm0 = physics.center_of_mass()
        velocity = (2.0, 14.0, 16.0)
        arc = physics.preview_arc(velocity=velocity)
        assert len(arc) >= 20
        for point in arc:
            t = point['t']
            assert point['x'] == pytest.approx(cm0[0] + velocity[0] * t, abs=1e-9)
            assert point['z'] == pytest.approx(cm0[2] + velocity[2] * t, abs=1e-9)
            ballistic_y = cm0[1] + velocity[1] * t - 0.5 * 9.81 * t * t
            if point['y'] <= 0.02 + 1e-6 and ballistic_y <= 0.0:
                # Appended marker lands the arc exactly on the ground plane.
                assert point['y'] == pytest.approx(0.02, abs=1e-9)
            else:
                assert point['y'] == pytest.approx(ballistic_y, abs=1e-9)

    def test_preview_arc_differs_from_default_preset_arc(self):
        physics = _fresh()
        preset_arc = physics.preview_arc()
        explicit_arc = physics.preview_arc(velocity=[0.0, 20.0, 8.0])
        assert len(preset_arc) > 0
        assert len(explicit_arc) > 0
        # Higher launch speed ⇒ higher end-of-flight height (different path).
        max_preset_y = max(p['y'] for p in preset_arc)
        max_explicit_y = max(p['y'] for p in explicit_arc)
        assert max_explicit_y != pytest.approx(max_preset_y, abs=1e-6)

    def test_reset_restores_not_launched_state(self):
        physics = _fresh()
        assert physics.launch(velocity=[0.0, 12.0, 18.0]) is True
        physics.reset()
        assert physics.launched is False
        assert physics.settled is False
        assert physics._timeline == []
        assert physics._trauma  # registry intact, fresh records
        assert all(rec['peak_g'] == 0.0 for rec in physics._trauma.values())
