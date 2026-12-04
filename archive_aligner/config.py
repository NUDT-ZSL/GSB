"""Configuration loading, validation and parameter defaults."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .util import finite_float, read_json


DEFAULT_ANALYSIS_PARAMS: dict[str, Any] = {
    "detection": {
        "stft_window": 1024,
        "stft_hop": 128,
        "band_edges_hz": [0.0, 420.0, 900.0, 1650.0, 2700.0, 4400.0, 11025.0],
        "adaptive_window_seconds": 0.48,
        "threshold_mad_multiplier": 1.15,
        "threshold_floor_ratio": 0.024,
        "peak_min_distance_ms": 24.0,
        "peak_neighborhood_frames": 2,
        "peak_prominence_ratio": 0.16,
        "peak_pre_merge_ms": 70.0,
        "onset_start_threshold_ratio": 0.28,
        "onset_end_threshold_ratio": 0.18,
        "tail_suppression_ms": 250.0,
        "tail_relative_ratio": 0.30,
        "reject_narrowband_low": True,
        "pitch_min_midi": 30,
        "pitch_max_midi": 90,
        "pitch_harmonics": 7,
    },
    "beats": {
        "bpm_min": 40.0,
        "bpm_max": 200.0,
        "initial_tempo_prior_weight": 0.85,
        "beat_onset_reward_weight": 1.9,
        "beat_candidate_window_ratio": 0.24,
        "beat_transition_tolerance_ratio": 0.36,
        "score_tempo_prior_weight": 1.8,
        "score_grid_prior_weight": 0.88,
        "tempo_change_penalty": 0.22,
        "local_period_prior_weight": 1.0,
        "local_period_search_ratio": 0.42,
        "local_period_smoothing_weight": 0.18,
        "local_tempo_window_seconds": 2.1,
        "local_tempo_step_seconds": 0.28,
        "low_confidence_support": 0.13,
        "low_confidence_offset_ratio": 0.24,
        "low_confidence_tempo_change": 0.22,
        "ornament_strength_ratio": 1.0,
        "ornament_mask_seconds": 0.018,
        "ornament_lookahead_beats": 0.46,
    },
    "alignment": {
        "max_principal_tolerance_seconds": 0.24,
        "principal_tolerance_period_ratio": 0.38,
        "principal_confidence_threshold": 0.34,
        "pitch_tolerance_semitones": 4.0,
        "ornament_window_period_ratio": 0.50,
        "ornament_confidence_threshold": 0.28,
        "ambiguity_margin": 0.075,
        "candidate_note_limit": 4,
    },
    "evaluation": {
        "onset_tolerance_ms": 60.0,
        "boundary_tolerance_ms": 80.0,
    },
}


def _deep_update(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_update(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def resolve_analysis_params(raw: dict[str, Any] | None) -> dict[str, Any]:
    return _deep_update(DEFAULT_ANALYSIS_PARAMS, raw or {})


def validate_score_config(config: dict[str, Any], source: Path) -> None:
    required = ["sample_rate", "seed", "measures", "instruments", "tempo_curve"]
    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError(f"{source}: missing fields: {', '.join(missing)}")
    if int(config["sample_rate"]) <= 0:
        raise ValueError(f"{source}: sample_rate must be positive")
    if not isinstance(config["measures"], list) or not config["measures"]:
        raise ValueError(f"{source}: measures must be a non-empty array")
    if not isinstance(config["instruments"], dict) or not config["instruments"]:
        raise ValueError(f"{source}: instruments must be a non-empty object")
    if not isinstance(config["tempo_curve"], list) or not config["tempo_curve"]:
        raise ValueError(f"{source}: tempo_curve must be a non-empty array")

    previous_beat = -float("inf")
    for point in config["tempo_curve"]:
        beat = finite_float(point.get("beat"), -1.0)
        bpm = finite_float(point.get("bpm"), 0.0)
        if beat < previous_beat or bpm <= 0:
            raise ValueError(f"{source}: invalid tempo curve point")
        previous_beat = beat

    note_ids: set[str] = set()
    instrument_ids = set(map(str, config["instruments"].keys()))
    for measure in config["measures"]:
        if int(measure.get("number", -1)) <= 0:
            raise ValueError(f"{source}: every measure needs a positive number")
        for note in measure.get("notes", []):
            note_id = str(note.get("note_id", ""))
            if not note_id:
                raise ValueError(f"{source}: every note needs a note_id")
            if note_id in note_ids:
                raise ValueError(f"{source}: duplicate note_id {note_id}")
            note_ids.add(note_id)
            if str(note.get("instrument")) not in instrument_ids:
                raise ValueError(
                    f"{source}: note {note_id} uses unknown instrument "
                    f"{note.get('instrument')}"
                )
            pitch = int(note.get("pitch", -1))
            if not 0 <= pitch <= 127:
                raise ValueError(f"{source}: invalid MIDI pitch on {note_id}")


def load_score_config(path: Path) -> dict[str, Any]:
    config = read_json(path)
    if not isinstance(config, dict):
        raise ValueError(f"{path}: score configuration must be a JSON object")
    validate_score_config(config, path)
    config = copy.deepcopy(config)
    config.setdefault("title", path.stem)
    config.setdefault("pre_roll_seconds", 0.4)
    config.setdefault("tail_seconds", 0.08)
    config.setdefault("beats_per_measure", 4.0)
    config.setdefault("pickup_beats", 0.0)
    config.setdefault("ornament_rules", [])
    config.setdefault("segments", [])
    config.setdefault("render", {})
    config["analysis"] = resolve_analysis_params(config.get("analysis"))
    return config


def score_document(config: dict[str, Any]) -> dict[str, Any]:
    """Return the stable score-markup document used by analysis exports."""

    instruments = {}
    for key, instrument in config["instruments"].items():
        item = copy.deepcopy(instrument)
        item.setdefault("id", key)
        item.setdefault("name", key)
        instruments[str(key)] = item
    return {
        "beats_per_measure": finite_float(config.get("beats_per_measure"), 4.0),
        "instruments": instruments,
        "measures": copy.deepcopy(config["measures"]),
        "ornament_rules": copy.deepcopy(config.get("ornament_rules", [])),
        "pickup_beats": finite_float(config.get("pickup_beats"), 0.0),
        "pre_roll_seconds": finite_float(config.get("pre_roll_seconds"), 0.4),
        "sample_rate": int(config["sample_rate"]),
        "schema_version": "score/1.0",
        "seed": int(config["seed"]),
        "segments": copy.deepcopy(config.get("segments", [])),
        "tempo_curve": copy.deepcopy(config["tempo_curve"]),
        "title": str(config.get("title", "")),
    }

