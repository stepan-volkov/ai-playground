"""HTTP integration tests for the ragdoll simulation endpoints.

Boots the shared server in light mode on an ephemeral port (SOLAR_LIGHT_TEST=1)
and verifies /ragdoll and /solar-system work side by side.
"""

import os
import socket
import subprocess
import sys
import time

import pytest
import http_client
from simulations.ragdoll.backend.models import (
    BONES,
    NODE_RADII,
    spawn_positions,
)

REPO_ROOT = os.path.dirname(
    os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))
    )
)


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
        self.proc = subprocess.Popen(
            [
                sys.executable, '-m', 'server.app', '--host', '127.0.0.1',
                '--port', str(self.port),
            ],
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
                resp = http_client.get(
                    f'{self.base_url}/ragdoll/state', timeout=2.0
                )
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
        assert returncode in (0, -15, -9), (
            f'Unexpected server exit code {returncode}: {output}'
        )
        return output


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('ragdoll_api_cache')
    srv = _Server(tmp)
    srv.wait_ready()
    yield srv
    srv.stop()


@pytest.fixture(autouse=True)
def reset_state(server):
    """Discard any state mutated by prior tests."""
    http_client.post(
        f'{server.base_url}/ragdoll/control',
        json={'action': 'reset'},
        timeout=10.0,
    )
    yield


def _get(server, path, **kwargs):
    return http_client.get(
        f'{server.base_url}/ragdoll{path}', timeout=10.0, **kwargs
    )


def _post(server, payload, **kwargs):
    return http_client.post(
        f'{server.base_url}/ragdoll/control',
        json=payload,
        timeout=10.0,
        **kwargs,
    )


def _state(server):
    return _get(server, '/state').json()


class TestIndexAndFrontend:
    def test_index_page_served(self, server):
        resp = _get(server, '/')
        assert resp.status_code == 200
        assert 'text/html' in resp.headers.get('Content-Type', '')
        assert '<canvas id="view"' in resp.text
        assert 'id="hud"' in resp.text

    def test_frontend_js_served(self, server):
        resp = _get(server, '/frontend/src/index.js')
        assert resp.status_code == 200
        assert '/ragdoll/state' in resp.text


class TestState:
    def test_state_schema(self, server):
        data = _state(server)
        for key in (
            'sim_time', 'paused', 'speed', 'launched', 'settled', 'preset',
            'preview', 'ground_y', 'launcher', 'nodes', 'bonds', 'segments',
            'telemetry',
        ):
            assert key in data
        assert data['paused'] is False
        assert data['speed'] == 1.0
        assert data['launched'] is False
        assert data['ground_y'] == 0.0
        assert set(data['preset']) == {'angle_deg', 'power_mps', 'spin_rads'}
        assert len(data['nodes']) == 12
        assert len(data['bonds']) == len(BONES)
        assert len(data['segments']) == len(BONES)
        node_names = {n['name'] for n in data['nodes']}
        assert node_names == set(NODE_RADII)
        for node in data['nodes']:
            assert isinstance(node['x'], float)
            assert isinstance(node['y'], float)
            assert node['y'] >= node['r']
        assert data['preview']  # not launched yet: preview arc present
        assert data['telemetry']['height'] >= 0.0

    def test_state_advances_over_time(self, server):
        _post(server, {'action': 'launch'})
        t1 = _state(server)['sim_time']
        time.sleep(1.25)
        t2 = _state(server)['sim_time']
        assert t2 > t1

    def test_solar_system_unaffected(self, server):
        resp = http_client.get(
            f'{server.base_url}/solar-system/state', timeout=10.0
        )
        assert resp.status_code == 200
        data = resp.json()
        assert 'planets' in data
        assert 'earth' in data['planets']


class TestControl:
    def test_set_preset_accepted(self, server):
        resp = _post(server, {
            'action': 'set_preset',
            'angle_deg': 55.0,
            'power_mps': 22.0,
            'spin_rads': 2.5,
        })
        assert resp.status_code == 200
        assert resp.json()['preset'] == {
            'angle_deg': 55.0,
            'power_mps': 22.0,
            'spin_rads': 2.5,
        }

    def test_set_preset_out_of_range_rejected(self, server):
        resp = _post(server, {
            'action': 'set_preset',
            'angle_deg': 85.0,
            'power_mps': 22.0,
            'spin_rads': 0.0,
        })
        assert resp.status_code == 400
        resp = _post(server, {
            'action': 'set_preset',
            'angle_deg': 45.0,
            'power_mps': 4.0,
            'spin_rads': 0.0,
        })
        assert resp.status_code == 400

    def test_launch_then_state_records_it(self, server):
        resp = _post(server, {'action': 'launch'})
        assert resp.status_code == 200
        assert resp.json()['launched'] is True
        time.sleep(0.4)
        data = _state(server)
        assert data['launched'] is True
        assert data['preview'] == []
        assert data['telemetry']['max_height'] > 0.0

    def test_pause_resume_round_trip(self, server):
        _post(server, {'action': 'launch'})
        resp = _post(server, {'action': 'pause'})
        assert resp.status_code == 200
        assert resp.json() == {'paused': True}
        resp = _post(server, {'action': 'resume'})
        assert resp.status_code == 200
        assert resp.json() == {'paused': False}

    def test_paused_freezes_positions(self, server):
        _post(server, {'action': 'launch'})
        time.sleep(0.3)
        _post(server, {'action': 'pause'})
        first = _state(server)
        time.sleep(0.4)
        second = _state(server)
        assert first['nodes'] == second['nodes']
        assert first['telemetry']['cm_x'] == second['telemetry']['cm_x']
        assert first['telemetry']['cm_y'] == second['telemetry']['cm_y']
        _post(server, {'action': 'resume'})
        time.sleep(0.3)
        third = _state(server)
        assert third['nodes'] != first['nodes']

    def test_speed_update_and_bounds(self, server):
        resp = _post(server, {'action': 'speed', 'speed': 1.5})
        assert resp.status_code == 200
        assert resp.json()['speed'] == 1.5
        resp = _post(server, {'action': 'speed', 'speed': 2.5})
        assert resp.status_code == 400
        resp = _post(server, {'action': 'speed', 'speed': 0.1})
        assert resp.status_code == 400

    def test_speed_invalid_string_rejected(self, server):
        resp = _post(server, {'action': 'speed', 'speed': 'fast'})
        assert resp.status_code == 400

    def test_speed_nan_rejected(self, server):
        resp = http_client.post(
            f'{server.base_url}/ragdoll/control',
            data='{"action": "speed", "speed": NaN}',
            headers={'Content-Type': 'application/json'},
            timeout=10.0,
        )
        assert resp.status_code == 400

    def test_reset_restores_initial_state(self, server):
        _post(server, {'action': 'launch'})
        time.sleep(1.0)
        resp = _post(server, {'action': 'reset'})
        assert resp.status_code == 200
        assert resp.json() == {'sim_time': 0.0, 'speed': 1.0, 'paused': False}
        data = _state(server)
        assert data['launched'] is False
        assert data['sim_time'] == 0.0
        assert data['speed'] == 1.0
        assert data['paused'] is False
        assert data['preview']
        spawn = spawn_positions()
        for node in data['nodes']:
            assert node['x'] == pytest.approx(spawn[node['name']][0], abs=1e-6)
            assert node['y'] == pytest.approx(spawn[node['name']][1], abs=1e-6)

    def test_unknown_action_rejected(self, server):
        resp = _post(server, {'action': 'explode'})
        assert resp.status_code == 400
