"""Save-slot manager tests (uses a temp BIODEFENSE_SAVES_DIR)."""

import os

import pytest

from simulations.biodefense.backend import saves
from simulations.biodefense.backend.simulation import BiodefenseSimulation


@pytest.fixture
def saves_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BIODEFENSE_SAVES_DIR", str(tmp_path))
    return str(tmp_path)


def _snapshot(sim):
    return sim.export_snapshot()


def test_write_read_roundtrip(saves_dir):
    sim = BiodefenseSimulation()
    sim.reset()
    meta = saves.write_save("slot1", _snapshot(sim))
    assert meta.slot_id == "slot1"
    assert meta.map_id == sim.map_id
    restored = saves.read_save("slot1")
    assert restored.map_id == sim.map_id
    assert restored.tick == sim.tick


def test_list_saves_newest_first(saves_dir):
    sim = BiodefenseSimulation()
    sim.reset()
    saves.write_save("a", _snapshot(sim))
    saves.write_save("b", _snapshot(sim))
    metas = saves.list_saves()
    assert {m.slot_id for m in metas} == {"a", "b"}
    assert metas[0].saved_at >= metas[-1].saved_at


def test_delete_existing(saves_dir):
    sim = BiodefenseSimulation()
    sim.reset()
    saves.write_save("gone", _snapshot(sim))
    assert saves.delete_save("gone") is True
    with pytest.raises(FileNotFoundError):
        saves.read_save("gone")


def test_missing_slot_raises(saves_dir):
    with pytest.raises(FileNotFoundError):
        saves.read_save("nope")
    with pytest.raises(FileNotFoundError):
        saves.delete_save("nope")


def test_invalid_slot_id_rejected(saves_dir):
    for bad in ("", "with space", "a/b", "..", "x" * 65, "bad.json"):
        with pytest.raises(ValueError):
            saves.write_save(bad, _snapshot(BiodefenseSimulation()))


def test_list_skips_unreadable_and_junk_files(saves_dir):
    sim = BiodefenseSimulation()
    sim.reset()
    saves.write_save("good", _snapshot(sim))
    # Junk files: unreadable content and illegal slot name.
    with open(os.path.join(saves_dir, "broken.json"), "w") as fh:
        fh.write("not json")
    with open(os.path.join(saves_dir, "ok!.txt"), "w") as fh:
        fh.write("ignored")
    metas = saves.list_saves()
    assert [m.slot_id for m in metas] == ["good"]


def test_write_save_rejects_invalid_snapshot(saves_dir):
    with pytest.raises(Exception):
        saves.write_save("slot1", {"bogus": True})


def test_snapshot_dir_redirect_via_env(saves_dir):
    # BIODEFENSE_SAVES_DIR override honored.
    sim = BiodefenseSimulation()
    saves.write_save("envslot", _snapshot(sim))
    assert os.path.exists(os.path.join(saves_dir, "envslot.json"))
