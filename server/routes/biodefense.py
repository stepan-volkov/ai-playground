"""Biodefense simulation routes.

The browser only renders server-owned state and forwards user actions. All
game state, waves, fog, combat and lifecycle live in the pure-Python engine
(:mod:`simulations.biodefense.backend.simulation`); this blueprint owns the
HTTP surface only.
"""

import os
import threading

from flask import Blueprint, jsonify, request, send_from_directory
from pydantic import ValidationError

from simulations.biodefense.backend.models import ActionRequest, SaveOpRequest
from simulations.biodefense.backend.saves import (delete_save, list_saves,
                                                  read_save, write_save)
from simulations.biodefense.backend.simulation import (biodefense_sim,
                                                       simulation_loop,
                                                       state_lock)

_simulation_started = False

biodefense_bp = Blueprint("biodefense", __name__, url_prefix="/biodefense")

_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
_FRONTEND_DIR = os.path.join(_ROOT, "simulations", "biodefense", "frontend")


@biodefense_bp.route("/")
def serve_index():
    """Serve the frontend HTML."""
    return send_from_directory(_FRONTEND_DIR, "index.html")


@biodefense_bp.route("/frontend/<path:filename>")
def serve_frontend_file(filename):
    """Serve static frontend assets (engine modules, manifest, .glb files)."""
    return send_from_directory(_FRONTEND_DIR, filename)


@biodefense_bp.route("/map")
def get_map():
    """Layout of the selected map: obstacles, deposits, spawn zones."""
    with state_lock:
        map_preset = biodefense_sim.map
        return jsonify({
            "id": map_preset.id,
            "name": map_preset.name,
            "description": map_preset.description,
            "grid_size": map_preset.grid_size,
            "core_pos": {"x": map_preset.core_pos[0],
                       "y": map_preset.core_pos[1]},
            "starting_gold": map_preset.starting_gold,
            "obstacles": [o.model_dump() for o in map_preset.obstacles],
            "deposits": [d.model_dump() for d in map_preset.gold_deposits],
            "props": [p.model_dump() for p in map_preset.props],
            "spawn_zones": [
                {
                    "id": z.id,
                    "x": z.x,
                    "y": z.y,
                    "w": z.w,
                    "h": z.h,
                }
                for z in map_preset.spawn_zones
            ],
            "waves": [w.model_dump() for w in map_preset.waves],
        })


@biodefense_bp.route("/config")
def get_config():
    """Static config: definitions, map presets and the selected map."""
    with state_lock:
        return jsonify(biodefense_sim.config_response())


@biodefense_bp.route("/state")
def get_state():
    """Current authoritative simulation state."""
    with state_lock:
        return jsonify(biodefense_sim.state_dict())


@biodefense_bp.route("/action", methods=["POST"])
def post_action():
    """Apply one user action (validated against ActionRequest)."""
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"error": "JSON body required"}), 400
    try:
        request_obj = ActionRequest.model_validate(data)
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    with state_lock:
        try:
            result = biodefense_sim.action(request_obj)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "result": result})


@biodefense_bp.route("/saves", methods=["GET"])
def get_saves():
    """List valid save slots (newest first)."""
    metas = list_saves()
    return jsonify({"saves": [m.model_dump() for m in metas]})


@biodefense_bp.route("/saves", methods=["POST"])
def post_save_op():
    """save / load / import one save slot."""
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"error": "JSON body required"}), 400
    try:
        op = SaveOpRequest.model_validate(data)
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    if op.op not in ("save", "load", "import"):
        return jsonify(
            {"error": "op must be one of save | load | import"}
        ), 400

    try:
        if op.op == "save":
            with state_lock:
                snapshot = biodefense_sim.export_snapshot()
            meta = write_save(op.slot_id, snapshot)
            return jsonify({"ok": True, "slot": meta.model_dump()})
        if op.op == "load":
            snapshot = read_save(op.slot_id)
            with state_lock:
                biodefense_sim.import_snapshot(snapshot)
            slots = list_saves()
            slot = next((m for m in slots if m.slot_id == op.slot_id), None)
            slot_dump = slot.model_dump() if slot else None
            return jsonify({"ok": True, "slot": slot_dump})
        # import
        if op.snapshot is None:
            return jsonify({"error": "snapshot is required for import"}), 400
        from simulations.biodefense.backend.models import SaveGameSnapshot
        try:
            validated = SaveGameSnapshot.model_validate(op.snapshot)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        with state_lock:
            biodefense_sim.import_snapshot(validated)
        return jsonify({"ok": True, "map_id": validated.map_id})
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400


@biodefense_bp.route("/saves", methods=["DELETE"])
def delete_save_slot():
    """Delete one save slot."""
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id") or request.args.get("slot_id")
    if not isinstance(slot_id, str) or not slot_id.strip():
        return jsonify({"error": "slot_id is required"}), 400
    try:
        delete_save(slot_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "slot_id": slot_id})


def init_simulation():
    """Start the background 60 Hz loop. Idempotent."""
    global _simulation_started
    if not _simulation_started:
        thread = threading.Thread(target=simulation_loop, daemon=True)
        thread.start()
        _simulation_started = True
        print("Biodefense simulation initialized.")
    return _simulation_started
