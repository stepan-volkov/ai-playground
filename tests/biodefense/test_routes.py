"""HTTP surface tests via the Flask test client."""

import pytest

from server.app import app
from server.routes.biodefense import biodefense_bp
from simulations.biodefense.backend.simulation import biodefense_sim

_registered = False


def _register_once():
    global _registered
    if not _registered:
        app.register_blueprint(biodefense_bp)
        _registered = True


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BIODEFENSE_SAVES_DIR", str(tmp_path))
    _register_once()
    biodefense_sim.reset()
    with app.test_client() as client:
        yield client


def test_index_ok(client):
    resp = client.get("/biodefense/")
    assert resp.status_code == 200
    body = resp.data.lower()
    assert b"biodefense" in body or b"bio" in body


def test_config_ok(client):
    resp = client.get("/biodefense/config")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["total_waves"] >= 1
    expected_z = {"shambler", "runner", "brute", "spitter"}
    assert set(data["zombie_types"]) == expected_z


def test_state_ok(client):
    resp = client.get("/biodefense/state")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "fog_mask_base64" in data
    assert "threat_markers" in data
    assert "events" in data


def test_action_rejects_bad_schema(client):
    resp = client.post(
        "/biodefense/action",
        json={"action": "reset", "bogus": 1},
    )
    assert resp.status_code == 400


def test_action_rejects_unknown_action(client):
    resp = client.post("/biodefense/action", json={"action": "nope"})
    assert resp.status_code == 400


def test_action_reset(client):
    resp = client.post("/biodefense/action", json={"action": "reset"})
    assert resp.status_code == 200
    resp_json = resp.get_json()
    assert resp_json["ok"] is True


def test_saves_list_empty_then_save_and_delete(client):
    resp = client.get("/biodefense/saves")
    assert resp.status_code == 200
    assert resp.get_json()["saves"] == []

    resp = client.post(
        "/biodefense/saves", json={"op": "save", "slot_id": "demo"}
    )
    assert resp.status_code == 200
    assert resp.get_json()["slot"]["slot_id"] == "demo"

    resp = client.get("/biodefense/saves")
    assert resp.status_code == 200
    metas = resp.get_json()["saves"]
    assert [m["slot_id"] for m in metas] == ["demo"]

    resp = client.delete("/biodefense/saves", json={"slot_id": "demo"})
    assert resp.status_code == 200

    resp = client.delete("/biodefense/saves", json={"slot_id": "demo"})
    assert resp.status_code == 404


def test_saves_load_requires_existing_slot(client):
    resp = client.post(
        "/biodefense/saves", json={"op": "load", "slot_id": "ghost"}
    )
    assert resp.status_code == 404


def test_saves_import_requires_snapshot(client):
    resp = client.post("/biodefense/saves",
                       json={"op": "import", "slot_id": "x"})
    assert resp.status_code == 400


def test_saves_delete_requires_slot(client):
    resp = client.delete("/biodefense/saves", json={})
    assert resp.status_code == 400


def test_saves_invalid_slot_id(client):
    resp = client.post("/biodefense/saves",
                       json={"op": "save", "slot_id": "bad/slot"})
    assert resp.status_code == 400


def test_map_includes_props(client):
    resp = client.get("/biodefense/map")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "props" in data
    assert isinstance(data["props"], list)
    assert data["props"], "expected sample props on the active map"
    for prop in data["props"]:
        assert prop["glb_key"].startswith("prop_")
        assert prop["prop_type"] in {
            "debris", "tree", "house", "car", "wall", "rock"}
        assert prop["glb_key"] == f"prop_{prop['prop_type']}"
        assert "rotation_y" in prop
        assert "blocking" in prop
