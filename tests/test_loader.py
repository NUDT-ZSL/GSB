from __future__ import annotations

import pytest

from patrol_hint.errors import OUT_OF_BOUNDS, STEP_GAP, UNKNOWN_CHANNEL, BusinessError
from patrol_hint.loader import load_level


def test_normalizes_steps_and_pairs(minimal_config_factory):
    level = load_level(minimal_config_factory())
    assert [item.step for item in level.timeline] == [0, 1, 2]
    assert level.timeline[0].patrol == (4, 3)
    assert level.timeline[0].direction.name == "W"
    assert level.timeline[0].time == 0.0


def test_rejects_step_gap(minimal_config_factory):
    config = minimal_config_factory()
    config["player"][2]["step"] = 3
    with pytest.raises(BusinessError) as caught:
        load_level(config)
    assert caught.value.code == STEP_GAP
    assert caught.value.step == 2


def test_rejects_out_of_bounds_player(minimal_config_factory):
    config = minimal_config_factory()
    config["player"][1]["position"] = [99, 1]
    with pytest.raises(BusinessError) as caught:
        load_level(config)
    assert caught.value.code == OUT_OF_BOUNDS
    assert caught.value.step == 1


def test_rejects_out_of_bounds_patrol(minimal_config_factory):
    config = minimal_config_factory()
    config["patrol"]["positions"][0] = [-1, 0]
    with pytest.raises(BusinessError) as caught:
        load_level(config)
    assert caught.value.code == OUT_OF_BOUNDS
    assert caught.value.step == 0


def test_rejects_unregistered_channel(minimal_config_factory):
    config = minimal_config_factory()
    config["player"][1]["event"] = {"type": "enter_channel", "channel_id": "C404"}
    with pytest.raises(BusinessError) as caught:
        load_level(config)
    assert caught.value.code == UNKNOWN_CHANNEL
    assert caught.value.step == 1


def test_business_error_is_serializable(minimal_config_factory):
    config = minimal_config_factory()
    config["player"][0]["position"] = [8, 8]
    with pytest.raises(BusinessError) as caught:
        load_level(config)
    payload = caught.value.to_dict()
    assert payload["ok"] is False
    assert payload["code"] == OUT_OF_BOUNDS
    assert payload["error_code"] == OUT_OF_BOUNDS
