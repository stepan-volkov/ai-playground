"""Schema strictness tests."""

import pytest
from pydantic import ValidationError

from simulations.biodefense.backend.models import (ActionRequest,
                                                   SaveGameSnapshot)


def test_action_request_strict_rejects_extra_keys():
    with pytest.raises(ValidationError):
        ActionRequest.model_validate({"action": "reset", "bogus": 1})


def test_action_request_strict_rejects_int_for_str():
    with pytest.raises(ValidationError):
        ActionRequest.model_validate({"action": 1})


def test_action_request_strict_rejects_string_number_for_float():
    with pytest.raises(ValidationError):
        ActionRequest.model_validate({"action": "set_speed", "speed": "fast"})


def test_action_request_allows_none_fields():
    req = ActionRequest.model_validate({"action": "reset"})
    assert req.slot_id is None
    assert req.speed is None


def test_snapshot_round_trip_validation():
    from simulations.biodefense.backend.simulation import BiodefenseSimulation
    sim = BiodefenseSimulation()
    sim.reset()
    snapshot = sim.export_snapshot()
    validated = SaveGameSnapshot.model_validate(snapshot)
    assert validated.map_id == sim.map_id
    assert validated.tick == 0
    assert len(validated.core.model_dump()) > 0
