"""HTTP integration tests: boot the shared server in light mode on an ephemeral port."""

import os
import socket
import subprocess
import sys
import time

import pytest
import http_client
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ephemeral_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class _Server:
    def __init__(self, tmp_path):
        self.port = _ephemeral_port()
        self.base_url = f'http://127.0.0.1:{self.port}'
        env = dict(os.environ)
        env['SOLAR_LIGHT_TEST'] = '1'
        env['SOLAR_LIGHT_CACHE_DIR'] = str(tmp_path)
        self._env = env
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'server.app', '--host', '127.0.0.1', '--port', str(self.port)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def wait_ready(self, timeout=90.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                resp = http_client.get(f'{self.base_url}/solar-system/state', timeout=2.0)
                if resp.status_code == 200:
                    return True
            except http_client.RequestException:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError('Server process exited before readiness')
            time.sleep(0.25)
        raise TimeoutError('Server did not become ready')

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5.0)
        returncode = self.proc.poll()
        try:
            output = self.proc.stdout.read() if self.proc.stdout else ''
        except Exception:
            output = ''
        assert returncode is not None
        assert returncode in (0, -15, -9), f'Unexpected server exit code {returncode}: {output}'
        return output


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('api_server_cache')
    srv = _Server(tmp)
    srv.wait_ready()
    yield srv
    output = srv.stop()
    if not output.strip():
        pytest.skip('server produced no output')


@pytest.fixture(autouse=True)
def reset_state(server):
    """Discard state mutations from prior tests."""
    server.proc  # keep fixture alive
    http_client.post(f'{server.base_url}/solar-system/reset', timeout=10.0)
    yield


def _get(server, path, **kwargs):
    return http_client.get(f'{server.base_url}/solar-system{path}', timeout=10.0, **kwargs)


def _post(server, path, payload, **kwargs):
    return http_client.post(f'{server.base_url}/solar-system{path}', json=payload, timeout=10.0, **kwargs)


class TestIndexAndFrontend:
    def test_root_redirects_to_solar_system(self, server):
        resp = http_client.get(f'{server.base_url}/', allow_redirects=False, timeout=10.0)
        assert resp.status_code in (301, 302, 303, 307, 308)
        assert resp.headers.get('Location', '').endswith('/solar-system/')

    def test_index_page_served(self, server):
        resp = _get(server, '/')
        assert resp.status_code == 200
        assert 'text/html' in resp.headers.get('Content-Type', '')
        assert '<div id="hud"' in resp.text or '<div id="hud"' in resp.text.lower()

    def test_frontend_index_js_served(self, server):
        resp = _get(server, '/frontend/src/index.js')
        assert resp.status_code == 200
        assert 'InstancedMesh' in resp.text


class TestStateAndAssets:
    def test_state_schema(self, server):
        resp = _get(server, '/state')
        assert resp.status_code == 200
        data = resp.json()
        assert data['paused'] is False
        assert data['speed'] == 1.0
        assert data['sim_time'] >= 0.0
        earth = data['planets']['earth']
        assert len(earth['position']) == 3
        assert all(isinstance(v, float) for v in earth['position'])
        assert data['moons']['earth']['moon']['position'] is not None
        belt = data['asteroids']
        assert belt['count'] == 25
        assert len(belt['positions']) == 3 * belt['count']
        assert len(belt['sizes']) == belt['count']

    def test_state_advances_over_time(self, server):
        sim_time_1 = _get(server, '/state').json()['sim_time']
        time.sleep(1.25)
        sim_time_2 = _get(server, '/state').json()['sim_time']
        assert sim_time_2 > sim_time_1

    def test_assets_serve_png(self, server):
        resp = _get(server, '/assets/planet_earth.png')
        assert resp.status_code == 200
        assert 'image/png' in resp.headers.get('Content-Type', '')
        assert len(resp.content) > 100

    def test_unknown_asset_not_found(self, server):
        resp = _get(server, '/assets/fake_planet.png')
        assert resp.status_code == 404


class TestControls:
    def test_pause_resume_round_trip(self, server):
        resp = _post(server, '/pause', {})
        assert resp.status_code == 200
        assert resp.json() == {'paused': True}
        resp = _post(server, '/resume', {})
        assert resp.status_code == 200
        assert resp.json() == {'paused': False}

    def test_reset_restores_defaults(self, server):
        _post(server, '/speed', {'speed': 5.0})
        resp = _post(server, '/reset', {})
        assert resp.status_code == 200
        assert resp.json() == {'sim_time': 0.0, 'speed': 1.0, 'paused': False}

    def test_speed_update_and_clamp(self, server):
        resp = _post(server, '/speed', {'speed': 2.5})
        assert resp.status_code == 200
        assert resp.json()['speed'] == 2.5
        resp = _post(server, '/speed', {'speed': 99.0})
        assert resp.status_code == 200
        assert resp.json()['speed'] == 10.0

    def test_speed_invalid_string_rejected(self, server):
        resp = _post(server, '/speed', {'speed': 'fast'})
        assert resp.status_code == 400

    def test_speed_negative_rejected(self, server):
        resp = _post(server, '/speed', {'speed': -1.0})
        assert resp.status_code == 400

    def test_speed_nan_rejected(self, server):
        resp = http_client.post(
            f'{server.base_url}/solar-system/speed',
            data='{"speed": NaN}',
            headers={'Content-Type': 'application/json'},
            timeout=10.0,
        )
        assert resp.status_code == 400
