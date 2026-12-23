"""Camera math tests for the V3c Babylon.js viewer.

The camera math is pure JavaScript (camera-math.js) — loaded directly into a
headless page so no server, WebGL, or Babylon engine is needed. These tests
cover the Line-of-Sight solver and the smoothing helpers the flight camera
relies on.
"""

import os

import pytest

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not PLAYWRIGHT_AVAILABLE, reason='playwright is not installed'
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
CAMERA_MATH_PATH = os.path.join(
    REPO_ROOT, 'simulations', 'ragdoll', 'frontend', 'src', 'camera-math.js'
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
    page.add_script_tag(path=CAMERA_MATH_PATH)
    return page


class TestSmoothDamp:
    def test_converges_toward_target(self, page):
        result = page.evaluate('''() => {
            let pos = 0, vel = 0;
            for (let i = 0; i < 300; i++) {
                const [p, v] = RagdollCameraMath.smoothDamp1(pos, 42, vel, 0.4, 1 / 60);
                pos = p; vel = v;
            }
            return { pos, vel };
        }''')
        assert result['pos'] == pytest.approx(42, abs=0.25)
        assert abs(result['vel']) < 0.5

    def test_smooth_damp_3d_returns_finite_position_and_velocity(self, page):
        result = page.evaluate('''() => {
            return RagdollCameraMath.smoothDamp3([0, 1, 2], [1, 1, 2], [0, 0, 0], 0.085, 1 / 60);
        }''')
        for v in result['position']:
            assert isinstance(v, (int, float))
            assert abs(v) < 10
        assert len(result['velocity']) == 3


class TestRayAABB:
    def test_hit_returns_finite_distance(self, page):
        t = page.evaluate('''() => {
            const box = { min: [1.0, 0.0, -1.0], max: [2.0, 2.0, 1.0] };
            const dir = [1.0, 0.0, 0.0]; // normalized
            return RagdollCameraMath.rayIntersectAABB([0.0, 1.0, 0.0], dir, box);
        }''')
        assert t == pytest.approx(1.0)

    def test_miss_returns_null(self, page):
        t = page.evaluate('''() => {
            const box = { min: [1.0, -1.0, -1.0], max: [2.0, 0.0, 1.0] };
            return RagdollCameraMath.rayIntersectAABB([0.0, 2.0, 0.0], [1.0, 0.0, 0.0], box);
        }''')
        assert t is None


class TestBlockingObstacle:
    def test_wall_between_origin_and_target_blocks(self, page):
        t = page.evaluate('''() => {
            const obstacles = [{ box: { min: [3.5, -2.0, -8.0], max: [4.5, 2.0, 8.0] } }];
            const hit = RagdollCameraMath.blockingObstacle([0, 0, 0], [10, 0, 0], obstacles);
            return hit ? hit.t : null;
        }''')
        assert t == pytest.approx(3.5)

    def test_clear_sightline_returns_null(self, page):
        hit = page.evaluate('''() => {
            const obstacles = [{ box: { min: [3.5, -2.0, 8.0], max: [4.5, 2.0, 12.0] } }];
            return RagdollCameraMath.blockingObstacle([0, 0, 0], [10, 0, 0], obstacles);
        }''')
        assert hit is None


class TestFindClearVantage:
    def test_picks_clear_vantage_when_wall_blocks_default(self, page):
        # Ragdoll at origin, default camera along +x with a wall directly in
        # between — the solver must find an unobstructed vantage.
        result = page.evaluate('''() => {
            const obstacles = [{ box: { min: [3.5, -2.0, -8.0], max: [4.5, 2.0, 8.0] } }];
            const current = [10, 6, 0];
            return RagdollCameraMath.findClearVantage([0, 1, 0], current, obstacles, { radius: 12.0 });
        }''')
        assert result['clear'] is True, f'expected a clear vantage, got {result}'
        assert result['radius'] == pytest.approx(12.0)

        cleared = page.evaluate('''([px, py, pz]) => {
            const obstacles = [{ box: { min: [3.5, -2.0, -8.0], max: [4.5, 2.0, 8.0] } }];
            return RagdollCameraMath.blockingObstacle([0, 1, 0], [px, py, pz], obstacles);
        }''', [result['position'][0], result['position'][1], result['position'][2]])
        assert cleared is None

    def test_fallback_when_ringed_by_walls(self, page):
        # Four walls fully enclosing the ragdoll — nothing is fully clear.
        result = page.evaluate('''() => {
            const obstacles = [
                { box: { min: [-6.0, -2.0, -1.5], max: [6.0, 6.0, -0.5] } },
                { box: { min: [-6.0, -2.0, 0.5], max: [6.0, 6.0, 1.5] } },
                { box: { min: [-1.5, -2.0, -6.0], max: [-0.5, 6.0, 6.0] } },
                { box: { min: [0.5, -2.0, -6.0], max: [1.5, 6.0, 6.0] } },
            ];
            const current = [10, 6, 0];
            return RagdollCameraMath.findClearVantage([0, 1, 0], current, obstacles, { radius: 12.0 });
        }''')
        assert result['clear'] is False
        assert isinstance(result['position'][0], float)
        assert isinstance(result['elevation'], float)

    def test_vantage_position_matches_azimuth_elevation_convention(self, page):
        # No obstacles: vantage must be clear and positioned at the returned
        # (radius, azimuth, elevation) around the center.
        result = page.evaluate('''() => {
            const current = [10, 6, 0];
            return RagdollCameraMath.findClearVantage([0, 1, 0], current, [], { radius: 10.0 });
        }''')
        assert result['clear'] is True
        pos = result['position']
        horizontal = (pos[0] ** 2 + pos[2] ** 2) ** 0.5
        assert abs(horizontal / 10.0 - abs(__import__('math').cos(result['elevation']))) < 1e-6
        assert pos[1] == pytest.approx(1 + 10.0 * __import__('math').sin(result['elevation']), abs=1e-6)


class TestConstants:
    def test_landing_constants_exist_and_are_sane(self, page):
        values = page.evaluate('''() => ({
            elevation: RagdollCameraMath.LANDING_ELEVATION_DEG,
            threshold: RagdollCameraMath.LANDING_SPEED_THRESHOLD,
        })''')
        assert 35 <= values['elevation'] <= 45
        assert values['threshold'] > 0

class TestFlightChaseDistance:
    """The close-range chase camera stays within the 5.5 m bounds."""

    def test_typical_flight_speed_stays_under_cap(self, page):
        # Typical flight speeds: 5-40 m/s, slight max height.
        for speed in (5.0, 12.0, 18.0, 25.0, 40.0):
            d = page.evaluate('''(s) => RagdollCameraMath.followDistance(s, 2.0)''', speed)
            assert d <= 5.5, f"followDistance({speed}, 2.0) = {d}"

    def test_slow_speed_stays_above_floor(self, page):
        # Very slow or nearly-still ragdoll is still close enough to read pose.
        d = page.evaluate('''() => RagdollCameraMath.followDistance(0.0, 0.0)''')
        assert d >= 3.5, f"followDistance(0, 0) = {d}"

    def test_very_high_and_fast_flight_stays_bounded(self, page):
        d = page.evaluate('''() => RagdollCameraMath.followDistance(45.0, 8.0)''')
        assert d <= 5.5
        assert d >= 3.5

    def test_follow_distance_grows_with_speed(self, page):
        slow = page.evaluate('''() => RagdollCameraMath.followDistance(1.0, 0.0)''')
        fast = page.evaluate('''() => RagdollCameraMath.followDistance(30.0, 0.0)''')
        assert fast > slow


class TestPreLaunchFraming:
    def test_pre_launch_framing_is_slightly_offset_rear_three_quarter(self, page):
        # Slight offset behind the ragdoll (negative azimuth = rear-quarter view).
        alpha_deg = page.evaluate('''() => RagdollCameraMath.PRE_LAUNCH_ALPHA_DEG''')
        elev_deg = page.evaluate('''() => RagdollCameraMath.PRE_LAUNCH_ELEVATION_DEG''')
        radius = page.evaluate('''() => RagdollCameraMath.PRE_LAUNCH_RADIUS''')
        assert alpha_deg < 0, "rear three-quarter view requires negative azimuth"
        assert 10 <= elev_deg <= 30
        assert 5.0 <= radius <= 8.0
