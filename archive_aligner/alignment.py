"""Event-to-score-note alignment with ornament and ambiguity handling."""

from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np

from .beats import sample_at_score_beat
from .util import finite_float, rounded


def _score_note_rows(
    score: dict[str, Any], beats: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for measure in score["measures"]:
        for note in measure.get("notes", []):
            expected_sample = sample_at_score_beat(
                beats, finite_float(note.get("score_beat"), 0.0)
            )
            rows.append(
                {
                    "duration_beats": finite_float(note.get("duration_beats"), 1.0),
                    "expected_sample": expected_sample,
                    "expected_seconds": rounded(
                        expected_sample / int(score["sample_rate"]), 6
                    ),
                    "instrument": str(note["instrument"]),
                    "measure": int(measure["number"]),
                    "note_id": str(note["note_id"]),
                    "pitch": int(note["pitch"]),
                    "score_beat": finite_float(note.get("score_beat"), 0.0),
                    "role": str(note.get("role", "principal")),
                }
            )
    rows.sort(key=lambda item: (item["expected_sample"], item["note_id"]))
    return rows


def _expected_voice_profile(
    score: dict[str, Any], note: dict[str, Any]
) -> dict[str, float]:
    instrument = score["instruments"].get(note["instrument"], {})
    harmonics = instrument.get("harmonics", [1.0])
    frequency = 440.0 * 2.0 ** ((int(note["pitch"]) - 69) / 12.0)
    energies = {"low": 0.0, "mid": 0.0, "high": 0.0}
    for index, amplitude in enumerate(harmonics, start=1):
        harmonic_frequency = frequency * index
        if harmonic_frequency >= int(score["sample_rate"]) * 0.5:
            break
        energy = max(0.0, finite_float(amplitude, 0.0)) ** 2
        if harmonic_frequency < 900.0:
            energies["low"] += energy
        elif harmonic_frequency < 2700.0:
            energies["mid"] += energy
        else:
            energies["high"] += energy
    total = sum(energies.values())
    if total <= 1.0e-12:
        profile = {"high": 1.0 / 3.0, "low": 1.0 / 3.0, "mid": 1.0 / 3.0}
    else:
        profile = {key: value / total for key, value in energies.items()}
    return {key: rounded(value, 6) for key, value in profile.items()}


def _observed_voice_profile(event: dict[str, Any]) -> dict[str, float]:
    features = event["spectral_features"]
    low = finite_float(features.get("low_ratio"), 0.0)
    mid = finite_float(features.get("mid_ratio"), 0.0)
    high = finite_float(features.get("high_ratio"), 0.0)
    total = max(low + mid + high, 1.0e-12)
    return {
        "high": rounded(high / total, 6),
        "low": rounded(low / total, 6),
        "mid": rounded(mid / total, 6),
    }


def _cosine_profile(
    observed: dict[str, float], expected: dict[str, float]
) -> float:
    keys = ("low", "mid", "high")
    observed_vector = np.asarray([observed.get(key, 0.0) for key in keys])
    expected_vector = np.asarray([expected.get(key, 0.0) for key in keys])
    denominator = float(
        np.linalg.norm(observed_vector) * np.linalg.norm(expected_vector)
    )
    if denominator <= 1.0e-12:
        return 0.0
    return float(np.dot(observed_vector, expected_vector) / denominator)


def _best_pitch_candidate(
    event: dict[str, Any], score_pitch: int
) -> tuple[dict[str, Any], float]:
    candidates = event.get("pitch_candidates", [])
    if not candidates:
        return (
            {
                "candidate_confidence": 0.0,
                "estimated_frequency_hz": None,
                "estimated_midi": None,
                "score": 0.0,
                "semitone_distance": None,
            },
            0.05,
        )
    best = min(
        candidates,
        key=lambda item: (
            abs(int(item["midi"]) - score_pitch),
            -float(item.get("confidence", 0.0)),
        ),
    )
    distance = abs(int(best["midi"]) - int(score_pitch))
    # Fold common octave errors into a milder penalty while preserving the
    # actual measured semitone distance as review evidence.
    pitch_score = math.exp(-0.5 * (distance / 2.5) ** 2)
    pitch_score = max(0.04, pitch_score)
    evidence = {
        "candidate_confidence": rounded(best.get("confidence", 0.0), 6),
        "estimated_frequency_hz": best.get("frequency_hz"),
        "estimated_midi": int(best["midi"]),
        "score": rounded(best.get("score", 0.0), 6),
        "semitone_distance": distance,
    }
    return evidence, pitch_score


def _candidate_for_note(
    event: dict[str, Any],
    note: dict[str, Any],
    score: dict[str, Any],
    period_samples: float,
    sample_rate: int,
    params: dict[str, Any],
) -> dict[str, Any] | None:
    difference = int(event["peak_sample"]) - int(note["expected_sample"])
    tolerance_samples = max(
        float(params["max_principal_tolerance_seconds"]) * sample_rate,
        float(params["principal_tolerance_period_ratio"]) * period_samples,
    )
    if abs(difference) > tolerance_samples:
        return None
    time_score = math.exp(
        -0.5 * (abs(difference) / max(0.20 * period_samples, 1.0)) ** 2
    )
    pitch_evidence, pitch_score = _best_pitch_candidate(event, int(note["pitch"]))
    expected_voice = _expected_voice_profile(score, note)
    observed_voice = _observed_voice_profile(event)
    cosine = _cosine_profile(observed_voice, expected_voice)
    voice_score = max(0.0, cosine)
    confidence = (
        0.42 * time_score
        + 0.20 * pitch_score
        + 0.13 * voice_score
        + 0.25 * min(1.0, float(event["peak_intensity"]) / 0.70)
    )
    confidence = float(np.clip(confidence, 0.0, 1.0))
    return {
        "confidence": rounded(confidence, 6),
        "expected_sample": int(note["expected_sample"]),
        "expected_seconds": note["expected_seconds"],
        "instrument": note["instrument"],
        "measure": int(note["measure"]),
        "pitch": pitch_evidence,
        "score_beat": note["score_beat"],
        "score_note_id": note["note_id"],
        "score_note_pitch": int(note["pitch"]),
        "time_difference_ms": rounded(difference / sample_rate * 1000.0, 6),
        "time_difference_samples": int(difference),
        "time_score": rounded(time_score, 6),
        "voice": {
            "cosine": rounded(cosine, 6),
            "expected_profile": expected_voice,
            "observed_profile": observed_voice,
            "score": rounded(voice_score, 6),
            "spectral_centroid_hz": event["spectral_features"].get("centroid_hz"),
        },
    }


def _infer_instrument(
    event: dict[str, Any], score: dict[str, Any]
) -> str:
    observed = _observed_voice_profile(event)
    best_name = None
    best_score = -1.0
    pseudo_note = {
        "pitch": int(event["pitch_candidates"][0]["midi"])
        if event.get("pitch_candidates")
        else 60,
    }
    for name in score["instruments"]:
        instrument = score["instruments"][name]
        harmonics = instrument.get("harmonics", [1.0])
        frequency = 440.0 * 2.0 ** ((pseudo_note["pitch"] - 69) / 12.0)
        energies = {"low": 0.0, "mid": 0.0, "high": 0.0}
        for index, amplitude in enumerate(harmonics, start=1):
            harmonic_frequency = frequency * index
            if harmonic_frequency >= int(score["sample_rate"]) * 0.5:
                break
            energy = max(0.0, finite_float(amplitude, 0.0)) ** 2
            if harmonic_frequency < 900.0:
                energies["low"] += energy
            elif harmonic_frequency < 2700.0:
                energies["mid"] += energy
            else:
                energies["high"] += energy
        total = max(sum(energies.values()), 1.0e-12)
        expected = {key: value / total for key, value in energies.items()}
        cosine = _cosine_profile(observed, expected)
        if cosine > best_score:
            best_score = cosine
            best_name = name
    return str(best_name) if best_name is not None else "unknown"


def align_events(
    score: dict[str, Any],
    events: list[dict[str, Any]],
    beats: list[dict[str, Any]],
    sample_rate: int,
    params: dict[str, Any],
) -> dict[str, Any]:
    note_rows = _score_note_rows(score, beats)
    period_median = float(
        np.median([float(beat["period_samples"]) for beat in beats])
    )
    candidates_by_event: dict[str, list[dict[str, Any]]] = {}
    all_edges: list[dict[str, Any]] = []
    for event in events:
        local_period = period_median
        expected_beat = int(round(float(event["peak_sample"]) / max(local_period, 1.0)))
        if 0 <= expected_beat < len(beats):
            local_period = float(beats[expected_beat]["period_samples"])
        candidates = []
        for note in note_rows:
            candidate = _candidate_for_note(
                event, note, score, local_period, sample_rate, params
            )
            if candidate is not None:
                candidates.append(candidate)
                all_edges.append(
                    {
                        "event": event,
                        "note": note,
                        "candidate": candidate,
                        "confidence": candidate["confidence"],
                    }
                )
        candidates.sort(key=lambda item: item["confidence"], reverse=True)
        limit = int(params["candidate_note_limit"])
        candidates_by_event[str(event["event_id"])] = candidates[:limit]

    assigned_events: dict[str, dict[str, Any]] = {}
    assigned_notes: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    all_edges.sort(
        key=lambda item: (
            -float(item["confidence"]),
            abs(item["candidate"]["time_difference_samples"]),
            item["note"]["note_id"],
        )
    )
    principal_threshold = float(params["principal_confidence_threshold"])
    for edge in all_edges:
        event = edge["event"]
        note = edge["note"]
        event_id = str(event["event_id"])
        note_id = str(note["note_id"])
        if event_id in assigned_events or note_id in assigned_notes:
            continue
        if float(edge["confidence"]) < principal_threshold:
            continue
        assigned_events[event_id] = {
            "event": event,
            "note": note,
            "candidate": edge["candidate"],
            "relation": "principal",
        }
        assigned_notes[note_id] = (event, edge["candidate"])

    first_instrument_notes = {}
    for note in note_rows:
        first_instrument_notes.setdefault(note["instrument"], note)
    first_instrument_note_ids = {
        note["note_id"] for note in first_instrument_notes.values()
    }

    ambiguous_events: set[str] = set()
    for event in events:
        event_id = str(event["event_id"])
        candidates = candidates_by_event[event_id]
        if len(candidates) >= 2:
            top = float(candidates[0]["confidence"])
            second = float(candidates[1]["confidence"])
            if (
                top >= principal_threshold
                and second >= principal_threshold
                and top - second <= float(params["ambiguity_margin"])
            ):
                ambiguous_events.add(event_id)

    alignments: dict[str, dict[str, Any]] = {}
    for event in events:
        event_id = str(event["event_id"])
        candidates = candidates_by_event[event_id]
        if event_id in assigned_events:
            chosen = assigned_events[event_id]
            note = chosen["note"]
            candidate = chosen["candidate"]
            kind = (
                "instrument_entry"
                if note["note_id"] in first_instrument_note_ids
                else "note_onset"
            )
            alignments[event_id] = {
                "ambiguous": event_id in ambiguous_events,
                "candidates": candidates,
                "confidence": candidate["confidence"],
                "event_end_sample": int(event["end_sample"]),
                "event_id": event_id,
                "event_peak_sample": int(event["peak_sample"]),
                "event_seconds": rounded(event["peak_sample"] / sample_rate, 6),
                "event_start_sample": int(event["start_sample"]),
                "evidence": {
                    "band_evidence": copy.deepcopy(event["band_shares"]),
                    "candidate_count": len(candidates),
                    "pitch": copy.deepcopy(candidate["pitch"]),
                    "time_difference_ms": candidate["time_difference_ms"],
                    "time_difference_samples": candidate[
                        "time_difference_samples"
                    ],
                    "voice": copy.deepcopy(candidate["voice"]),
                },
                "instrument": note["instrument"],
                "kind": kind,
                "measure": int(note["measure"]),
                "notes": [],
                "ornament_of": None,
                "peak_intensity": event["peak_intensity"],
                "relation": "principal",
                "score_note": {
                    "duration_beats": note["duration_beats"],
                    "instrument": note["instrument"],
                    "measure": int(note["measure"]),
                    "note_id": note["note_id"],
                    "pitch": int(note["pitch"]),
                    "role": note["role"],
                    "score_beat": note["score_beat"],
                },
                "unmatched": False,
                "unmatched_reason": None,
            }
            continue

        # A weaker onset shortly before a principal onset is attached to the
        # same score note as a grace/ornament event, allowing one score note
        # to own multiple detected attacks.
        ornament_window = max(
            float(params["max_principal_tolerance_seconds"]) * sample_rate,
            float(params["ornament_window_period_ratio"]) * period_median,
        )
        best_parent: tuple[dict[str, Any], float, float] | None = None
        for note_id, (parent_event, parent_candidate) in assigned_notes.items():
            gap = int(parent_event["peak_sample"]) - int(event["peak_sample"])
            if gap < 0 or gap > ornament_window:
                continue
            note = next(row for row in note_rows if row["note_id"] == note_id)
            pitch_evidence, pitch_score = _best_pitch_candidate(
                event, int(note["pitch"])
            )
            expected_voice = _expected_voice_profile(score, note)
            observed_voice = _observed_voice_profile(event)
            cosine = _cosine_profile(observed_voice, expected_voice)
            gap_score = math.exp(
                -0.5 * (gap / max(0.32 * period_median, 1.0)) ** 2
            )
            strength_ratio = min(
                1.0,
                float(event["peak_intensity"])
                / max(float(parent_event["peak_intensity"]), 1.0e-12),
            )
            confidence = (
                0.48 * gap_score
                + 0.22 * pitch_score
                + 0.18 * max(0.0, cosine)
                + 0.12 * strength_ratio
            )
            confidence = float(np.clip(confidence, 0.0, 1.0))
            if best_parent is None or confidence > best_parent[1]:
                best_parent = (
                    {
                        "event": parent_event,
                        "note": note,
                        "candidate": parent_candidate,
                        "pitch": pitch_evidence,
                        "observed_voice": observed_voice,
                        "expected_voice": expected_voice,
                        "cosine": cosine,
                    },
                    confidence,
                    strength_ratio,
                )
        if (
            best_parent is not None
            and best_parent[1] >= float(params["ornament_confidence_threshold"])
        ):
            parent, confidence, strength_ratio = best_parent
            note = parent["note"]
            alignments[event_id] = {
                "ambiguous": event_id in ambiguous_events,
                "candidates": candidates,
                "confidence": rounded(confidence, 6),
                "event_end_sample": int(event["end_sample"]),
                "event_id": event_id,
                "event_peak_sample": int(event["peak_sample"]),
                "event_seconds": rounded(event["peak_sample"] / sample_rate, 6),
                "event_start_sample": int(event["start_sample"]),
                "evidence": {
                    "band_evidence": copy.deepcopy(event["band_shares"]),
                    "candidate_count": len(candidates),
                    "ornament_gap_ms": rounded(
                        (int(parent["event"]["peak_sample"]) - int(event["peak_sample"]))
                        / sample_rate
                        * 1000.0,
                        6,
                    ),
                    "parent_event_id": parent["event"]["event_id"],
                    "parent_event_strength": parent["event"]["peak_intensity"],
                    "pitch": parent["pitch"],
                    "voice": {
                        "cosine": rounded(parent["cosine"], 6),
                        "expected_profile": parent["expected_voice"],
                        "observed_profile": parent["observed_voice"],
                        "score": rounded(max(0.0, parent["cosine"]), 6),
                        "spectral_centroid_hz": event["spectral_features"].get(
                            "centroid_hz"
                        ),
                    },
                },
                "instrument": note["instrument"],
                "kind": "ornament_onset",
                "measure": int(note["measure"]),
                "notes": [],
                "ornament_of": note["note_id"],
                "peak_intensity": event["peak_intensity"],
                "relation": "ornament",
                "score_note": {
                    "duration_beats": note["duration_beats"],
                    "instrument": note["instrument"],
                    "measure": int(note["measure"]),
                    "note_id": note["note_id"],
                    "pitch": int(note["pitch"]),
                    "role": note["role"],
                    "score_beat": note["score_beat"],
                },
                "unmatched": False,
                "unmatched_reason": None,
            }
            continue

        if not candidates:
            reason = "no_score_note_within_time_window"
        elif all(
            candidate["score_note_id"] in assigned_notes for candidate in candidates
        ):
            reason = "candidate_note_already_matched"
        elif float(candidates[0]["confidence"]) < principal_threshold:
            reason = "low_confidence_time_pitch_voice_match"
        else:
            reason = "no_available_score_note"
        alignments[event_id] = {
            "ambiguous": event_id in ambiguous_events,
            "candidates": candidates,
            "confidence": rounded(
                float(candidates[0]["confidence"]) if candidates else 0.0, 6
            ),
            "event_end_sample": int(event["end_sample"]),
            "event_id": event_id,
            "event_peak_sample": int(event["peak_sample"]),
            "event_seconds": rounded(event["peak_sample"] / sample_rate, 6),
            "event_start_sample": int(event["start_sample"]),
            "evidence": {
                "band_evidence": copy.deepcopy(event["band_shares"]),
                "candidate_count": len(candidates),
                "pitch": (
                    copy.deepcopy(candidates[0]["pitch"]) if candidates else None
                ),
                "voice": (
                    copy.deepcopy(candidates[0]["voice"]) if candidates else None
                ),
            },
            "instrument": _infer_instrument(event, score),
            "kind": "unmatched_onset",
            "measure": None,
            "notes": [],
            "ornament_of": None,
            "peak_intensity": event["peak_intensity"],
            "relation": "unmatched",
            "score_note": None,
            "unmatched": True,
            "unmatched_reason": reason,
        }

    score_note_expected: list[dict[str, Any]] = []
    for note in note_rows:
        matched = assigned_notes.get(note["note_id"])
        matched_event_id = str(matched[0]["event_id"]) if matched else None
        ornament_event_ids = [
            event_id
            for event_id, alignment in alignments.items()
            if alignment["relation"] == "ornament"
            and alignment["ornament_of"] == note["note_id"]
        ]
        score_note_expected.append(
            {
                "duration_beats": note["duration_beats"],
                "expected_sample": note["expected_sample"],
                "expected_seconds": note["expected_seconds"],
                "instrument": note["instrument"],
                "matched_event_id": matched_event_id,
                "measure": note["measure"],
                "note_id": note["note_id"],
                "ornament_event_ids": ornament_event_ids,
                "pitch": note["pitch"],
                "score_beat": note["score_beat"],
            }
        )

    unmatched_score_notes: list[dict[str, Any]] = []
    for note in note_rows:
        if note["note_id"] in assigned_notes:
            continue
        nearby = [
            str(event["event_id"])
            for event in events
            if abs(int(event["peak_sample"]) - int(note["expected_sample"]))
            <= ornament_window
        ]
        if nearby:
            reason = "nearby_onset_assigned_to_another_note"
        else:
            reason = "no_detected_onset_within_tolerance"
        unmatched_score_notes.append(
            {
                "expected_sample": note["expected_sample"],
                "expected_seconds": note["expected_seconds"],
                "instrument": note["instrument"],
                "measure": note["measure"],
                "nearby_event_ids": nearby,
                "note_id": note["note_id"],
                "pitch": note["pitch"],
                "score_beat": note["score_beat"],
                "unmatched_reason": reason,
            }
        )

    event_alignments = [alignments[str(event["event_id"])] for event in events]
    unmatched_events = [
        alignment
        for alignment in event_alignments
        if alignment["unmatched"]
    ]
    matched_principal_notes = sum(
        1 for value in assigned_notes.values() if value is not None
    )
    matched_ornament_events = sum(
        1 for alignment in event_alignments if alignment["relation"] == "ornament"
    )
    return {
        "event_alignments": event_alignments,
        "params_effective": {
            "max_principal_tolerance_seconds": rounded(
                params["max_principal_tolerance_seconds"], 6
            ),
            "ornament_confidence_threshold": rounded(
                params["ornament_confidence_threshold"], 6
            ),
            "ornament_window_period_ratio": rounded(
                params["ornament_window_period_ratio"], 6
            ),
            "pitch_tolerance_semitones": rounded(
                params["pitch_tolerance_semitones"], 6
            ),
            "principal_confidence_threshold": rounded(
                params["principal_confidence_threshold"], 6
            ),
            "principal_tolerance_period_ratio": rounded(
                params["principal_tolerance_period_ratio"], 6
            ),
        },
        "score_note_expected": score_note_expected,
        "summary": {
            "ambiguous_events": len(ambiguous_events),
            "detected_events": len(events),
            "matched_ornament_events": matched_ornament_events,
            "matched_principal_notes": matched_principal_notes,
            "score_notes": len(note_rows),
            "unmatched_events": len(unmatched_events),
            "unmatched_score_notes": len(unmatched_score_notes),
        },
        "unmatched_events": unmatched_events,
        "unmatched_score_notes": unmatched_score_notes,
    }

