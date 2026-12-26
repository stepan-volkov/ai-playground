"""File-backed save-slot manager for the biodefense simulation.

Save slots live in ``simulations/biodefense/backend/save_data/`` (gitignored)
or in the directory named by the ``BIODEFENSE_SAVES_DIR`` environment variable
(tests redirect the manager there). Slot ids are strictly sanitized: only
1-64 chars of ``[A-Za-z0-9_-]`` are accepted, which guarantees the resolved
file path stays inside the saves directory.
"""

from __future__ import annotations

import json
import os
import re
import time

from simulations.biodefense.backend.models import (SaveGameSnapshot,
                                                   SaveSlotMeta)

SAVE_VERSION = 1

_SAVES_DIR = os.path.join(os.path.dirname(__file__), "save_data")
_SLOT_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _saves_dir() -> str:
    return os.environ.get("BIODEFENSE_SAVES_DIR") or _SAVES_DIR


def _slot_path(slot_id: str) -> str:
    if not isinstance(slot_id, str) or not _SLOT_PATTERN.fullmatch(slot_id):
        raise ValueError(
            "Invalid slot_id: must be 1-64 chars of [A-Za-z0-9_-]"
        )
    directory = _saves_dir()
    path = os.path.join(directory, f"{slot_id}.json")
    # Belt-and-braces containment check after path resolution.
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(directory):
        raise ValueError("Invalid slot_id")
    return path


def _meta_from_raw(slot_id: str, raw: dict) -> SaveSlotMeta | None:
    try:
        snapshot = SaveGameSnapshot.model_validate(raw["snapshot"])
    except Exception:
        return None
    try:
        return SaveSlotMeta(
            slot_id=slot_id,
            saved_at=float(raw.get("saved_at", 0.0)),
            map_id=snapshot.map_id,
            tick=snapshot.tick,
            elapsed_sec=snapshot.sim_time,
            wave=snapshot.wave.current_wave,
            gold=snapshot.gold,
        )
    except Exception:
        return None


def list_saves() -> list[SaveSlotMeta]:
    """List valid save slots (skips unreadable files, newest first)."""
    directory = _saves_dir()
    if not os.path.isdir(directory):
        return []
    metas: list[SaveSlotMeta] = []
    for filename in sorted(os.listdir(directory)):
        if not filename.endswith(".json"):
            continue
        slot_id = filename[: -len(".json")]
        if not _SLOT_PATTERN.fullmatch(slot_id):
            continue
        try:
            with open(
                os.path.join(directory, filename),
                "r", encoding="utf-8"
            ) as handle:
                raw = json.load(handle)
        except Exception:
            continue
        meta = _meta_from_raw(slot_id, raw)
        if meta is not None:
            metas.append(meta)
    metas.sort(key=lambda meta: meta.saved_at, reverse=True)
    return metas


def write_save(
    slot_id: str,
    snapshot: SaveGameSnapshot | dict,
) -> SaveSlotMeta:
    """Validate and atomically write a snapshot into ``slot_id``."""
    path = _slot_path(slot_id)
    validated = (
        snapshot if isinstance(snapshot, SaveGameSnapshot)
        else SaveGameSnapshot.model_validate(snapshot)
    )
    meta = SaveSlotMeta(
        slot_id=slot_id,
        saved_at=time.time(),
        map_id=validated.map_id,
        tick=validated.tick,
        elapsed_sec=validated.sim_time,
        wave=validated.wave.current_wave,
        gold=validated.gold,
    )
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp_path = os.path.join(directory, f".{slot_id}.{time.time_ns()}.tmp")
    payload = {
        "version": SAVE_VERSION,
        "saved_at": meta.saved_at,
        "snapshot": validated.model_dump(),
    }
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(tmp_path, path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return meta


def read_save(slot_id: str) -> SaveGameSnapshot:
    """Read and validate a slot. Raises FileNotFoundError if missing."""
    path = _slot_path(slot_id)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Save slot not found: {slot_id}")
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return SaveGameSnapshot.model_validate(raw["snapshot"])


def delete_save(slot_id: str) -> bool:
    """Delete a slot. Raises FileNotFoundError if missing."""
    path = _slot_path(slot_id)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Save slot not found: {slot_id}")
    os.remove(path)
    return True
