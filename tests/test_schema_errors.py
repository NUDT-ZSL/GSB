import json

import pytest

from ritual_binaural import OCTAVE_BANDS_HZ, ROOM_SCHEMA
from ritual_binaural.errors import (
    E_COORD_OUT_OF_BOUNDS,
    E_MATERIAL_COEFFICIENT_INVALID,
    E_MATERIAL_UNREGISTERED,
    E_SAMPLE_RATE_MISMATCH,
    BusinessError,
)
from ritual_binaural.schema import load_events, load_room


def _base_doc():
    return {
        "schema": ROOM_SCHEMA,
        "seed": 3,
        "sample_rate": 48000,
        "dimensions_cm": {"x": 1000, "y": 800, "z": 400},
        "surfaces": {k: {"material_id": "m"} for k in
                     ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")},
        "materials": {"m": {"absorption": {str(b): 0.1 for b in OCTAVE_BANDS_HZ}}},
        "listener": {"position_cm": [500, 400, 120]},
        "sources": [{"id": "s", "track": "s.wav", "position_cm": [500, 400, 100]}],
    }


def _write_room(tmp_path, doc):
    p = tmp_path / "room.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def test_out_of_bounds_coordinate_has_code(tmp_path):
    doc = _base_doc()
    doc["sources"][0]["position_cm"] = [1001, 400, 100]
    with pytest.raises(BusinessError) as ei:
        load_room(_write_room(tmp_path, doc))
    assert ei.value.code == E_COORD_OUT_OF_BOUNDS
    assert ei.value.details["axis"] == "x"


def test_non_integer_coordinate_has_code(tmp_path):
    doc = _base_doc()
    doc["listener"]["position_cm"] = [500.5, 400, 120]
    with pytest.raises(BusinessError) as ei:
        load_room(_write_room(tmp_path, doc))
    assert ei.value.code == "E_COORD_NOT_INTEGER"


def test_unregistered_material_has_code(tmp_path):
    doc = _base_doc()
    doc["surfaces"]["z_plus"]["material_id"] = "ghost_mat"
    with pytest.raises(BusinessError) as ei:
        load_room(_write_room(tmp_path, doc))
    assert ei.value.code == E_MATERIAL_UNREGISTERED


def test_bad_absorption_has_code(tmp_path):
    doc = _base_doc()
    doc["materials"]["m"]["absorption"]["1000"] = 1.5
    with pytest.raises(BusinessError) as ei:
        load_room(_write_room(tmp_path, doc))
    assert ei.value.code == E_MATERIAL_COEFFICIENT_INVALID


def test_sample_rate_mismatch_with_track(tmp_path):
    import soundfile as sf

    doc = _base_doc()
    doc["sample_rate"] = 22050
    room_path = _write_room(tmp_path, doc)
    tracks = tmp_path / "tracks"
    tracks.mkdir()
    sf.write(str(tracks / "s.wav"), __import__("numpy").zeros(22050), 48000, subtype="FLOAT")
    events = {
        "schema": "ritual-events/v1",
        "events": [{"event_id": "e1", "source_id": "s", "track": "s.wav", "start_s": 0.0}],
    }
    ev_path = tmp_path / "events.json"
    ev_path.write_text(json.dumps(events), encoding="utf-8")
    room = load_room(room_path)
    with pytest.raises(BusinessError) as ei:
        load_events(ev_path, room, tracks)
    assert ei.value.code == E_SAMPLE_RATE_MISMATCH


def test_missing_room_file_code(tmp_path):
    with pytest.raises(BusinessError) as ei:
        load_room(tmp_path / "nope.json")
    assert ei.value.code == "E_ROOM_FILE_NOT_FOUND"
