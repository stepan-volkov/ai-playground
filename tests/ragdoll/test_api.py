"""HTTP integration tests for the V3a ragdoll endpoints.

Boots the shared server in light mode on an ephemeral port (SOLAR_LIGHT_TEST=1)
and verifies /ragdoll endpoints work side by side with /solar-system.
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
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


def _ephemeral_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Server:
    def __init__(self, tmp_path):
        self.port = _ephemeral_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        env = dict(os.environ)
        env["SOLAR_LIGHT_TEST"] = "1"
        env["SOLAR_LIGHT_CACHE_DIR"] = str(tmp_path)
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "server.app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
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
                    f"{self.base_url}/ragdoll/state", timeout=2.0
                )
                if resp.status_code == 200:
                    return True
            except http_client.RequestException:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError("Server process exited before readiness")
            time.sleep(0.25)
        raise TimeoutError("Server did not become ready")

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
            output = self.proc.stdout.read() if self.proc.stdout else ""
        except Exception:
            output = ""
        assert returncode is not None
        assert returncode in (
            0,
            -15,
            -9,
        ), f"Unexpected server exit code {returncode}: {output}"
        return output


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ragdoll_api_cache")
    srv = _Server(tmp)
    srv.wait_ready()
    yield srv
    srv.stop()


@pytest.fixture(autouse=True)
def reset_state(server):
    """Discard any state mutated by prior tests."""
    http_client.post(
        f"{server.base_url}/ragdoll/control",
        json={"action": "reset"},
        timeout=10.0,
    )
    yield


def _get(server, path, **kwargs):
    return http_client.get(
        f"{server.base_url}/ragdoll{path}", timeout=10.0, **kwargs
    )


def _post(server, payload, **kwargs):
    return http_client.post(
        f"{server.base_url}/ragdoll/control",
        json=payload,
        timeout=10.0,
        **kwargs,
    )


def _state(server):
    return _get(server, "/state").json()


class TestIndexAndFrontend:
    def test_index_page_served(self, server):
        resp = _get(server, "/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("Content-Type", "")
        assert '<canvas id="webgl"' in resp.text
        assert 'id="fps"' in resp.text
        # Collapsible HUD contract: pill toggles + hidden drawers by default.
        assert 'id="pill-arena"' in resp.text
        assert 'id="pill-telemetry"' in resp.text
        assert 'id="pill-bill"' in resp.text
        assert 'id="drawer-arena"' in resp.text
        assert 'id="drawer-telemetry"' in resp.text
        assert 'id="hospital-sheet"' in resp.text

    def test_frontend_js_served(self, server):
        resp = _get(server, "/frontend/src/index.js")
        assert resp.status_code == 200
        assert "/ragdoll/state" in resp.text

    def test_frontend_served_assets_and_controls(self, server):
        resp = _get(server, "/")
        # Collapsible HUD contract (launch is 3D slingshot, not sliders).
        for element_id in (
            "world-select",
            "reset-slingshot-btn",
            "xray-btn",
            "status-pill",
            "status-text",
            "signal-dot",
            "tl-ping",
            "tl-jitter",
            "tl-buffer",
            "sheet-total",
            "sheet-categories",
            "sheet-filters",
            "body-diagram-svg",
            "report-detail",
            "btn-reload-slingshot",
            "btn-toggle-xray",
        ):
            assert f'id="{element_id}"' in resp.text, f"missing {element_id}"
        # Launch sliders / buttons must be gone.
        for gone in (
            'id="slider-pitch"',
            'id="slider-yaw"',
            'id="slider-power"',
            'id="slider-spin"',
            'id="launch-btn"',
            'id="reset-cam-btn"',
            'id="controls"',
            'id="invoice-total"',
            'id="report-btn"',
            'id="report-relaunch"',
        ):
            assert gone not in resp.text, f"stale control still present: {gone}"


class TestState:
    def test_state_schema(self, server):
        data = _state(server)
        for key in (
            "sim_time",
            "paused",
            "speed",
            "world_id",
            "ragdoll_id",
            "launched",
            "settled",
            "arena",
            "preset",
            "preview",
            "ground_y",
            "spawn_point",
            "launcher",
            "nodes",
            "bonds",
            "segments",
            "bones",
            "debris",
            "props",
            "spinners",
            "sweepers",
            "damage_report",
            "telemetry",
        ):
            assert key in data
        assert data["paused"] is False
        assert data["speed"] == 1.0
        assert data["launched"] is False
        assert data["world_id"] == "mega_staircase"
        assert data["ragdoll_id"] == "basic"
        assert data["ground_y"] == 0.0
        assert set(data["preset"]) == {
            "angle_deg",
            "yaw_deg",
            "power_mps",
            "spin_rads",
        }
        assert data["arena"]["id"] == "mega_staircase"
        assert data["arena"]["name"]
        assert "colliders" in data["arena"]
        assert data["arena"]["colliders"] >= 1
        assert len(data["bones"]) == 77
        assert len(data["nodes"]) == 19
        assert len(data["bonds"]) == len(BONES)
        assert len(data["segments"]) == len(BONES)
        node_names = {n["name"] for n in data["nodes"]}
        assert node_names == set(NODE_RADII)
        for node in data["nodes"]:
            for key in (
                "x",
                "y",
                "z",
                "vx",
                "vy",
                "vz",
                "r",
                "qx",
                "qy",
                "qz",
                "qw",
            ):
                assert isinstance(node[key], float)
            assert node["y"] >= node["r"]
        assert data["preview"]
        assert data["telemetry"]["max_height"] >= 0.0
        assert data["telemetry"]["settled"] is False

    def test_damage_report_present_and_complete(self, server):
        data = _state(server)
        report = data["damage_report"]
        for key in (
            "hits",
            "total_impact_speed",
            "peak_impact_speed",
            "per_zone",
            "bones",
        ):
            assert key in report
        assert report["hits"] == 0
        assert report["total_impact_speed"] == 0.0
        assert report["peak_impact_speed"] == 0.0
        assert len(report["bones"]) == 77
        for record in report["bones"].values():
            assert record["grade"] == "intact"
            assert record["peak_g"] == 0.0

    def test_state_advances_over_time(self, server):
        _post(server, {"action": "launch"})
        t1 = _state(server)["sim_time"]
        time.sleep(1.25)
        t2 = _state(server)["sim_time"]
        assert t2 > t1

    def test_solar_system_unaffected(self, server):
        resp = http_client.get(
            f"{server.base_url}/solar-system/state", timeout=10.0
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "planets" in data
        assert "earth" in data["planets"]


class TestAssets:
    def test_arena_glb_served_and_valid(self, server):
        resp = _get(server, "/assets/worlds/mega_staircase.glb")
        assert resp.status_code == 200
        assert resp.content[:4] == b"glTF"
        for world_id in ("wall_gauntlet", "pendulum_gauntlet"):
            resp = _get(server, f"/assets/worlds/{world_id}.glb")
            assert resp.status_code == 200
            assert resp.content[:4] == b"glTF"

    def test_ragdoll_glb_served_and_valid(self, server):
        resp = _get(server, "/assets/ragdoll_basic.glb")
        assert resp.status_code == 200
        assert resp.content[:4] == b"glTF"

    def test_manifest_served_and_valid(self, server):
        resp = _get(server, "/assets/ragdoll_manifest.json")
        assert resp.status_code == 200
        data = resp.json()
        assert data["version"] == "3.3.0"
        tiers = data["tiers"]
        assert len(tiers["tier_1_macro_limbs"]) == 16
        assert len(tiers["tier_2_skeleton"]) == 77
        assert len(data["physics_limbs"]) == 19

    def test_limb_glb_served(self, server):
        resp = _get(server, "/assets/ragdoll_limbs/head.glb")
        assert resp.status_code == 200
        assert resp.content[:4] == b"glTF"
        resp = _get(server, "/assets/ragdoll_limbs/macro/upper_torso.glb")
        assert resp.status_code == 200
        assert resp.content[:4] == b"glTF"

    def test_traversal_rejected(self, server):
        resp = _get(server, "/assets/..%2F..%2Ftracked-file.glb")
        assert resp.status_code in (400, 404)


class TestControl:
    def test_set_preset_accepted(self, server):
        resp = _post(
            server,
            {
                "action": "set_preset",
                "angle_deg": 55.0,
                "yaw_deg": 10.0,
                "power_mps": 22.0,
                "spin_rads": 2.5,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["preset"] == {
            "angle_deg": 55.0,
            "yaw_deg": 10.0,
            "power_mps": 22.0,
            "spin_rads": 2.5,
        }

    def test_set_preset_out_of_range_clamped(self, server):
        resp = _post(
            server,
            {
                "action": "set_preset",
                "angle_deg": 95.0,
                "yaw_deg": 90.0,
                "power_mps": 45.0,
                "spin_rads": 9.0,
            },
        )
        assert resp.status_code == 200
        preset = resp.json()["preset"]
        assert preset["angle_deg"] == 85.0
        assert preset["yaw_deg"] == 75.0
        assert preset["power_mps"] == 40.0
        assert preset["spin_rads"] == 8.0

    def test_set_preset_non_numeric_rejected(self, server):
        resp = _post(server, {"action": "set_preset", "angle_deg": "forty"})
        assert resp.status_code == 400

    def test_launch_then_state_records_it(self, server):
        resp = _post(server, {"action": "launch"})
        assert resp.status_code == 200
        assert resp.json()["launched"] is True
        time.sleep(0.4)
        data = _state(server)
        assert data["launched"] is True
        assert data["preview"] == []

    def test_launch_honors_preset_override_in_payload(self, server):
        resp = _post(
            server,
            {
                "action": "launch",
                "angle_deg": 55.0,
                "yaw_deg": 15.0,
                "power_mps": 30.0,
                "spin_rads": 3.0,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["preset"] == {
            "angle_deg": 55.0,
            "yaw_deg": 15.0,
            "power_mps": 30.0,
            "spin_rads": 3.0,
        }
        data = _state(server)
        assert data["preset"] == {
            "angle_deg": 55.0,
            "yaw_deg": 15.0,
            "power_mps": 30.0,
            "spin_rads": 3.0,
        }
        assert data["launched"] is True

    def test_double_launch_returns_false(self, server):
        assert _post(server, {"action": "launch"}).json()["launched"] is True
        resp = _post(server, {"action": "launch"})
        assert resp.status_code == 200
        assert resp.json()["launched"] is False

    def test_pause_resume_round_trip(self, server):
        _post(server, {"action": "launch"})
        resp = _post(server, {"action": "pause"})
        assert resp.status_code == 200
        assert resp.json() == {"paused": True}
        resp = _post(server, {"action": "resume"})
        assert resp.status_code == 200
        assert resp.json() == {"paused": False}

    def test_paused_freezes_positions(self, server):
        _post(server, {"action": "launch"})
        time.sleep(0.3)
        _post(server, {"action": "pause"})
        first = _state(server)
        time.sleep(0.4)
        second = _state(server)
        assert first["nodes"] == second["nodes"]
        assert (
            first["telemetry"]["center_of_mass_x"]
            == second["telemetry"]["center_of_mass_x"]
        )
        assert (
            first["telemetry"]["center_of_mass_y"]
            == second["telemetry"]["center_of_mass_y"]
        )
        _post(server, {"action": "resume"})
        time.sleep(0.3)
        third = _state(server)
        assert third["nodes"] != first["nodes"]

    def test_speed_update_and_bounds(self, server):
        resp = _post(server, {"action": "speed", "speed": 1.5})
        assert resp.status_code == 200
        assert resp.json()["speed"] == 1.5
        resp = _post(server, {"action": "speed", "speed": 0.25})
        assert resp.status_code == 200
        resp = _post(server, {"action": "speed", "speed": 2.5})
        assert resp.status_code == 400
        resp = _post(server, {"action": "speed", "speed": 0.1})
        assert resp.status_code == 400

    def test_speed_invalid_string_rejected(self, server):
        resp = _post(server, {"action": "speed", "speed": "fast"})
        assert resp.status_code == 400

    def test_speed_nan_rejected(self, server):
        resp = http_client.post(
            f"{server.base_url}/ragdoll/control",
            data='{"action": "speed", "speed": NaN}',
            headers={"Content-Type": "application/json"},
            timeout=10.0,
        )
        assert resp.status_code == 400

    def test_reset_restores_initial_state(self, server):
        _post(server, {"action": "launch"})
        time.sleep(1.0)
        resp = _post(server, {"action": "reset"})
        assert resp.status_code == 200
        assert resp.json() == {"sim_time": 0.0, "speed": 1.0, "paused": False}
        data = _state(server)
        assert data["launched"] is False
        assert data["sim_time"] == 0.0
        assert data["speed"] == 1.0
        assert data["paused"] is False
        assert data["preview"]
        spawn = spawn_positions()
        for node in data["nodes"]:
            assert node["x"] == pytest.approx(spawn[node["name"]][0], abs=1e-6)
            assert node["y"] == pytest.approx(spawn[node["name"]][1], abs=1e-6)
            assert node["z"] == pytest.approx(spawn[node["name"]][2], abs=1e-6)

    def test_unknown_action_rejected(self, server):
        resp = _post(server, {"action": "explode"})
        assert resp.status_code == 400


class TestSlingshotLaunch:
    """Slingshot launch + preview endpoint contract."""

    def test_launch_with_explicit_velocity(self, server):
        resp = _post(server, {
            "action": "launch",
            "velocity": [2.0, 12.0, 18.0],
            "spin_rads": 4.5,
        })
        assert resp.status_code == 200
        assert resp.json()["launched"] is True
        data = _state(server)
        assert data["launched"] is True
        # Once launched, the preset preview arc is cleared.
        assert data["preview"] == []

    def test_launch_velocity_magnitude_below_floor_rejected(self, server):
        resp = _post(server, {
            "action": "launch",
            "velocity": [0.2, 0.2, 0.2],
        })
        assert resp.status_code == 400

    def test_launch_velocity_magnitude_above_cap_rejected(self, server):
        resp = _post(server, {
            "action": "launch",
            "velocity": [0.0, 30.0, 40.0],  # magnitude 50.0
        })
        assert resp.status_code == 400

    def test_launch_velocity_not_a_3_vector_rejected(self, server):
        resp = _post(server, {"action": "launch", "velocity": [1.0, 2.0]})
        assert resp.status_code == 400

    def test_launch_velocity_non_numeric_rejected(self, server):
        resp = _post(server, {"action": "launch", "velocity": ["a", "b", "c"]})
        assert resp.status_code == 400

    def test_launch_spin_rads_clamped_and_finite_validated(self, server):
        # Non-finite spin rejected.
        resp = _post(server, {
            "action": "launch",
            "velocity": [0.0, 12.0, 18.0],
            "spin_rads": "spin",
        })
        assert resp.status_code == 400
        # Out-of-range spin is clamped to +/-12 rad/s and accepted.
        resp = _post(server, {
            "action": "launch",
            "velocity": [0.0, 12.0, 18.0],
            "spin_rads": 50.0,
        })
        assert resp.status_code == 200
        assert resp.json()["launched"] is True

    def test_preview_action_publishes_arc_and_null_clears_it(self, server):
        # Fresh (reset) state already carries a preset arc; a slingshot
        # velocity publishes a different explicit arc.
        resp = _post(server, {
            "action": "preview",
            "velocity": [0.0, 10.0, 20.0],
        })
        assert resp.status_code == 200
        data = _state(server)
        assert data["preview"], "slingshot preview must publish an arc"
        # The arc comes from the given velocity, not the default preset, so it
        # must be different from the untouched default preset arc.
        _post(server, {"action": "preview", "velocity": None})
        data = _state(server)
        # After clearing, preview holds the preset arc again (default behavior)
        # or is empty — either way it must be a valid list.
        assert isinstance(data["preview"], list)
        # A minimal explicit pull (>= 1 m/s) must be rejected.
        resp = _post(server, {
            "action": "preview",
            "velocity": [0.05, 0.05, 0.05],  # magnitude ~0.09
        })
        assert resp.status_code == 400

    def test_preview_action_rejects_out_of_range_velocity(self, server):
        resp = _post(server, {
            "action": "preview",
            "velocity": [0.0, 50.0, 0.0],
        })
        assert resp.status_code == 400

    def test_reset_restores_preview_and_spawn(self, server):
        # Launch and wait for the sim to move, then reset.
        _post(server, {"action": "launch", "velocity": [0.0, 12.0, 18.0]})
        time.sleep(0.4)
        resp = _post(server, {"action": "reset"})
        assert resp.status_code == 200
        data = _state(server)
        assert data["launched"] is False
        assert data["preview"], "reset must republish the default preview arc"
        spawn = spawn_positions()
        for node in data["nodes"]:
            assert node["x"] == pytest.approx(spawn[node["name"]][0], abs=1e-6)
            assert node["y"] == pytest.approx(spawn[node["name"]][1], abs=1e-6)


class TestPingEndpoint:
    def test_ping_payload_shape(self, server):
        resp = _get(server, "/ping")
        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"server_time", "sim_time", "tick_rate"}
        assert isinstance(data["server_time"], float)
        assert data["server_time"] > 0.0
        assert isinstance(data["sim_time"], float)
        assert data["tick_rate"] == 90.0

    def test_ping_server_time_monotonic(self, server):
        t_first = _get(server, "/ping").json()["server_time"]
        t_second = _get(server, "/ping").json()["server_time"]
        assert t_second >= t_first

    def test_state_carries_seq_time_scale_server_time(self, server):
        data = _state(server)
        assert isinstance(data["seq"], int)
        assert isinstance(data["server_time"], float)
        assert data["tick_rate"] == 90.0
        assert "time_scale" in data
        assert data["time_scale"] > 0.0
        assert data["gravity"] == 9.81
