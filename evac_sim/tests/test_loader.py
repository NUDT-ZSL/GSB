"""Acceptance: E_SCHEMA / E_RANGE carry the offending field; loads are atomic."""

import pytest

from evac_lab.errors import RangeError, SchemaError
from evac_lab.loader import load_scenario


def _base():
    return {
        "seed": 7,
        "grid": {"width": 5, "height": 5},
        "workstations": [{"id": "ws0", "origin": [1, 1], "size": [2, 1],
                          "occlusion_height": 1.5}],
        "workers": [{"id": "w0", "pos": [0, 0], "move": 3, "priority": 0}],
        "visitor": {"pos": [0, 4], "goal": [4, 4], "move": 2},
        "threats": [{"id": "t0", "pos": [4, 0], "eye_height": 2.5,
                     "range": 8.0, "sector_deg": 360.0, "facing_deg": 0.0}],
    }


def test_valid_scenario_loads():
    sc = load_scenario(_base())
    assert sc.width == 5 and len(sc.workers) == 1
    assert not sc.walkable((1, 1)) and sc.walkable((0, 0))


def test_missing_field_raises_e_schema_with_field():
    data = _base()
    del data["workers"]
    with pytest.raises(SchemaError) as ei:
        load_scenario(data)
    assert ei.value.code == "E_SCHEMA" and ei.value.field == "workers"

    data = _base()
    del data["threats"][0]["eye_height"]
    with pytest.raises(SchemaError) as ei:
        load_scenario(data)
    assert ei.value.field == "threats[0].eye_height"


def test_out_of_range_cell_raises_e_range_with_field():
    data = _base()
    data["workers"][0]["pos"] = [9, 0]
    with pytest.raises(RangeError) as ei:
        load_scenario(data)
    assert ei.value.code == "E_RANGE" and ei.value.field == "workers[0].pos"


def test_non_finite_occlusion_height_raises_e_range():
    data = _base()
    data["workstations"][0]["occlusion_height"] = float("nan")
    with pytest.raises(RangeError) as ei:
        load_scenario(data)
    assert ei.value.field == "workstations[0].occlusion_height"


def test_illegal_heights_and_sector_raise_e_range():
    data = _base()
    data["threats"][0]["eye_height"] = -1.0
    with pytest.raises(RangeError) as ei:
        load_scenario(data)
    assert ei.value.field == "threats[0].eye_height"

    data = _base()
    data["threats"][0]["sector_deg"] = 400.0
    with pytest.raises(RangeError) as ei:
        load_scenario(data)
    assert ei.value.field == "threats[0].sector_deg"


def test_worker_inside_volume_raises_e_range():
    data = _base()
    data["workers"][0]["pos"] = [1, 1]
    with pytest.raises(RangeError) as ei:
        load_scenario(data)
    assert ei.value.field == "workers[0].pos"
