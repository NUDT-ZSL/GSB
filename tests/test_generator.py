from __future__ import annotations

import json

from app.event_generator import generate_event_stream


def test_event_generator_is_repeatable():
    first = generate_event_stream(20261206)
    second = generate_event_stream(20261206)
    assert first == second
    assert first["seed"] == 20261206
    assert len(first["events"]) == 19

