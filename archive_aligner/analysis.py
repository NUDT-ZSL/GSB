"""End-to-end analysis, review exports and snapshot persistence."""

from __future__ import annotations

import csv
import copy
from pathlib import Path
from typing import Any

from .alignment import align_events
from .audio import read_wav
from .beats import (
    map_measures,
    score_beat_prior,
    track_beats,
)
from .config import load_score_config, resolve_analysis_params
from .detection import detect_onsets
from .util import (
    file_sha256,
    object_sha256,
    read_json,
    rounded,
    write_json,
)
from .version import ANALYZER_VERSION, SNAPSHOT_SCHEMA_VERSION


def _public_event(event: dict[str, Any]) -> dict[str, Any]:
    return {
        key: copy.deepcopy(value)
        for key, value in event.items()
        if not str(key).startswith("_")
    }


def _beat_candidate_annotations(
    events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    annotations = []
    for event in events:
        annotations.append(
            {
                "adaptive_threshold": event["adaptive_threshold"],
                "band_shares": copy.deepcopy(event["band_shares"]),
                "bands": copy.deepcopy(event["bands"]),
                "beat_candidate": bool(event.get("_beat_candidate", True)),
                "beat_candidate_reason": event.get(
                    "_beat_candidate_reason", "accepted_onset"
                ),
                "duration_samples": event["duration_samples"],
                "end_sample": event["end_sample"],
                "event_id": event["event_id"],
                "peak_frame": event["peak_frame"],
                "peak_intensity": event["peak_intensity"],
                "peak_sample": event["peak_sample"],
                "pitch_candidates": copy.deepcopy(event["pitch_candidates"]),
                "separation": event["separation"],
                "spectral_features": copy.deepcopy(event["spectral_features"]),
                "start_sample": event["start_sample"],
                "strength_to_following_onset": event.get(
                    "_strength_to_following", 1.0
                ),
                "score_beat_affinity": rounded(
                    event.get("_score_beat_affinity", 1.0), 6
                ),
            }
        )
    return annotations


def _event_timeline(
    events: list[dict[str, Any]], alignment: dict[str, Any]
) -> list[dict[str, Any]]:
    timeline = []
    for event, aligned in zip(events, alignment["event_alignments"]):
        row = _public_event(event)
        for key in (
            "ambiguous",
            "candidate_notes",
            "confidence",
            "evidence",
            "instrument",
            "kind",
            "measure",
            "ornament_of",
            "relation",
            "score_note",
            "unmatched",
            "unmatched_reason",
        ):
            source_key = "candidates" if key == "candidate_notes" else key
            row[key] = copy.deepcopy(aligned[source_key])
        row["event_end_sample"] = int(event["end_sample"])
        row["event_peak_sample"] = int(event["peak_sample"])
        row["event_start_sample"] = int(event["start_sample"])
        row["event_seconds"] = rounded(
            event["peak_sample"] / int(event["_sample_rate"]), 6
        )
        row.pop("_sample_rate", None)
        timeline.append(row)
    return timeline


def _snapshot_identity(
    audio_sha256: str,
    score_sha256: str,
    params_sha256: str,
) -> dict[str, Any]:
    identity = {
        "analyzer_version": ANALYZER_VERSION,
        "audio_sha256": audio_sha256,
        "params_sha256": params_sha256,
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "score_sha256": score_sha256,
    }
    return identity


def _measure_for_beat(
    score: dict[str, Any], score_beat: int
) -> dict[str, Any] | None:
    for measure in score["measures"]:
        if (
            float(measure.get("start_beat", 0.0)) <= score_beat
            < float(measure.get("end_beat", 0.0))
        ):
            return measure
    return None


def _write_csv(
    path: Path, fieldnames: list[str], rows: list[dict[str, Any]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fieldnames,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _export_review(
    output_dir: Path,
    score: dict[str, Any],
    beats: list[dict[str, Any]],
    measures: dict[str, Any],
    timeline: list[dict[str, Any]],
    alignment: dict[str, Any],
    snapshot_id: str,
) -> None:
    export_dir = output_dir / "export"
    export_dir.mkdir(parents=True, exist_ok=True)

    event_rows = []
    for row in timeline:
        note = row.get("score_note") or {}
        candidate = (row.get("candidate_notes") or [{}])[0]
        pitch_evidence = candidate.get("pitch") or {}
        voice = candidate.get("voice") or {}
        pitch_candidates = "; ".join(
            f"{item['midi']}:{item['confidence']}"
            for item in row.get("pitch_candidates", [])
        )
        band_evidence = ";".join(
            f"{key}={value}" for key, value in row["band_shares"].items()
        )
        event_rows.append(
            {
                "event_id": row["event_id"],
                "kind": row["kind"],
                "start_sample": row["start_sample"],
                "end_sample": row["end_sample"],
                "peak_sample": row["peak_sample"],
                "peak_seconds": row["event_seconds"],
                "peak_intensity": row["peak_intensity"],
                "relation": row["relation"],
                "score_note_id": note.get("note_id", ""),
                "pitch": note.get("pitch", ""),
                "instrument": row["instrument"],
                "measure": row["measure"] if row["measure"] is not None else "",
                "score_beat": note.get("score_beat", ""),
                "confidence": row["confidence"],
                "ambiguous": row["ambiguous"],
                "unmatched_reason": row["unmatched_reason"] or "",
                "time_difference_ms": candidate.get("time_difference_ms", ""),
                "pitch_semitone_distance": pitch_evidence.get(
                    "semitone_distance", ""
                ),
                "voice_score": voice.get("score", ""),
                "ornament_gap_ms": row["evidence"].get("ornament_gap_ms", ""),
                "parent_event_id": row["evidence"].get("parent_event_id", ""),
                "candidate_count": len(row.get("candidate_notes", [])),
                "pitch_candidates": pitch_candidates,
                "band_evidence": band_evidence,
            }
        )
    _write_csv(
        export_dir / "events.csv",
        [
            "event_id",
            "kind",
            "start_sample",
            "end_sample",
            "peak_sample",
            "peak_seconds",
            "peak_intensity",
            "relation",
            "score_note_id",
            "pitch",
            "instrument",
            "measure",
            "score_beat",
            "confidence",
            "ambiguous",
            "unmatched_reason",
            "time_difference_ms",
            "pitch_semitone_distance",
            "voice_score",
            "ornament_gap_ms",
            "parent_event_id",
            "candidate_count",
            "pitch_candidates",
            "band_evidence",
        ],
        event_rows,
    )

    beat_rows = []
    for beat in beats:
        measure = _measure_for_beat(score, int(beat["score_beat"]))
        beat_rows.append(
            {
                "measure": int(measure["number"]) if measure else "",
                "beat_in_measure": (
                    int(beat["score_beat"] - int(measure["start_beat"])) + 1
                    if measure
                    else ""
                ),
                "score_beat": beat["score_beat"],
                "sample": beat["sample"],
                "seconds": beat["seconds"],
                "confidence": beat["confidence"],
                "low_confidence": beat["low_confidence"],
                "low_confidence_reasons": ";".join(
                    beat["low_confidence_reasons"]
                ),
                "nearest_onset_event_id": beat["nearest_onset_event_id"] or "",
                "measure_uncertain": (
                    True
                    if measure is None
                    else _measure_record(measures, measure)["uncertain"]
                ),
                "measure_uncertainty_flags": (
                    ";".join(
                        _measure_record(measures, measure)["uncertainty_flags"]
                    )
                    if measure
                    else ""
                ),
            }
        )
    _write_csv(
        export_dir / "beats.csv",
        [
            "measure",
            "beat_in_measure",
            "score_beat",
            "sample",
            "seconds",
            "confidence",
            "low_confidence",
            "low_confidence_reasons",
            "nearest_onset_event_id",
            "measure_uncertain",
            "measure_uncertainty_flags",
        ],
        beat_rows,
    )

    measure_rows = []
    for measure in measures["measures"]:
        measure_rows.append(
            {
                "measure": measure["measure"],
                "start_beat": measure["start_beat"],
                "end_beat": measure["end_beat"],
                "start_sample": measure["start_sample"],
                "end_sample": measure["end_sample"],
                "start_seconds": measure["start_seconds"],
                "end_seconds": measure["end_seconds"],
                "boundary_deviation_samples": measure[
                    "boundary_deviation_samples"
                ],
                "boundary_deviation_ms": measure["boundary_deviation_ms"],
                "boundary_uncertainty_ms": measure["boundary_uncertainty_ms"],
                "uncertain": measure["uncertain"],
                "uncertainty_flags": ";".join(measure["uncertainty_flags"]),
                "score_beat_positions": ";".join(
                    str(value) for value in measure["score_beat_positions"]
                ),
            }
        )
    _write_csv(
        export_dir / "measures.csv",
        [
            "measure",
            "start_beat",
            "end_beat",
            "start_sample",
            "end_sample",
            "start_seconds",
            "end_seconds",
            "boundary_deviation_samples",
            "boundary_deviation_ms",
            "boundary_uncertainty_ms",
            "uncertain",
            "uncertainty_flags",
            "score_beat_positions",
        ],
        measure_rows,
    )

    review = {
        "alignment_summary": copy.deepcopy(alignment["summary"]),
        "beats": copy.deepcopy(beats),
        "events": copy.deepcopy(timeline),
        "measures": copy.deepcopy(measures["measures"]),
        "snapshot_id": snapshot_id,
        "unmatched_events": copy.deepcopy(alignment["unmatched_events"]),
        "unmatched_score_notes": copy.deepcopy(
            alignment["unmatched_score_notes"]
        ),
    }
    write_json(export_dir / "review.json", review)


def _measure_record(measures: dict[str, Any], measure: dict[str, Any]) -> dict[str, Any]:
    number = int(measure["number"])
    for record in measures["measures"]:
        if int(record["measure"]) == number:
            return record
    return {
        "uncertain": True,
        "uncertainty_flags": ["missing_measure_record"],
    }


def _write_snapshot(
    snapshot_dir: Path,
    identity: dict[str, Any],
    snapshot_id: str,
    score: dict[str, Any],
    recording: dict[str, Any],
    params_effective: dict[str, Any],
    beats: list[dict[str, Any]],
    measures: dict[str, Any],
    timeline: list[dict[str, Any]],
    alignment: dict[str, Any],
    beat_tracking: dict[str, Any],
) -> Path:
    snapshot = {
        "alignment_summary": copy.deepcopy(alignment["summary"]),
        "beats": copy.deepcopy(beats),
        "events": copy.deepcopy(timeline),
        "identity": copy.deepcopy(identity),
        "measures": copy.deepcopy(measures["measures"]),
        "params_effective": copy.deepcopy(params_effective),
        "recording": copy.deepcopy(recording),
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "score": copy.deepcopy(score),
        "snapshot_id": snapshot_id,
        "tempo_track": {
            "initial_period_seconds": beat_tracking["initial_period_seconds"],
            "initial_tempo_bpm": beat_tracking["initial_tempo_bpm"],
            "local_period_track": copy.deepcopy(
                beat_tracking["local_period_track"]
            ),
        },
        "unmatched_events": copy.deepcopy(alignment["unmatched_events"]),
        "unmatched_score_notes": copy.deepcopy(
            alignment["unmatched_score_notes"]
        ),
    }
    path = snapshot_dir / f"{snapshot_id}.json"
    existing = None
    if path.exists():
        try:
            existing = read_json(path)
        except Exception:
            existing = None
    if existing is not None and existing.get("identity") != identity:
        raise ValueError(
            f"snapshot identity collision at {path}; refusing to reuse stale grid"
        )
    write_json(path, snapshot)
    return path


def analyze_performance(
    score_path: Path,
    audio_path: Path,
    output_dir: Path,
    snapshot_dir: Path | None = None,
    config_path: Path | None = None,
    label: str | None = None,
    analysis_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    score_raw = read_json(score_path)
    if not isinstance(score_raw, dict):
        raise ValueError(f"{score_path}: score markup must be a JSON object")
    if analysis_params is not None:
        params_effective = resolve_analysis_params(analysis_params)
    elif config_path is not None:
        config = load_score_config(config_path)
        params_effective = resolve_analysis_params(config.get("analysis"))
    else:
        params_effective = resolve_analysis_params(
            score_raw.get("analysis")
            if isinstance(score_raw.get("analysis"), dict)
            else None
        )
    sample_rate = int(score_raw["sample_rate"])
    signal, file_sample_rate, audio_metadata = read_wav(audio_path)
    if file_sample_rate != sample_rate:
        raise ValueError(
            f"sample-rate mismatch: score={sample_rate}, audio={file_sample_rate}"
        )

    detection_params = params_effective["detection"]
    detection = detect_onsets(signal, sample_rate, detection_params)
    events = detection["events"]
    beats_params = dict(params_effective["beats"])
    beats_params["stft_hop"] = int(detection["stft_hop"])
    beat_tracking = track_beats(
        score_raw, detection["envelope"], events, sample_rate, beats_params
    )
    beats = beat_tracking["beats"]
    prior = score_beat_prior(score_raw)
    measure_mapping = map_measures(
        score_raw, beats, prior["samples"][:-1], sample_rate, beats_params
    )
    alignment = align_events(
        score_raw,
        events,
        beats,
        sample_rate,
        params_effective["alignment"],
    )
    for event in events:
        event["_sample_rate"] = sample_rate
    event_timeline = _event_timeline(events, alignment)
    for event in events:
        event.pop("_sample_rate", None)
    beat_candidate_annotations = _beat_candidate_annotations(events)

    audio_sha = file_sha256(audio_path)
    score_sha = object_sha256(score_raw)
    params_sha = object_sha256(params_effective)
    identity = _snapshot_identity(audio_sha, score_sha, params_sha)
    snapshot_id = object_sha256(identity)
    recording_label = label or f"{audio_path.stem}-synthetic-performance"
    recording = {
        "audio_file": audio_path.name,
        "audio_sha256": audio_sha,
        "duration_samples": int(signal.size),
        "duration_seconds": rounded(signal.size / sample_rate, 6),
        "label": recording_label,
        "sample_rate": sample_rate,
    }
    score_summary = {
        "beat_count": len(beats),
        "measure_count": len(score_raw["measures"]),
        "score_file": score_path.name,
        "score_note_count": sum(
            len(measure.get("notes", [])) for measure in score_raw["measures"]
        ),
        "score_sha256": score_sha,
        "title": str(score_raw.get("title", "")),
    }
    summary = {
        "ambiguous_event_count": alignment["summary"]["ambiguous_events"],
        "beat_count": len(beats),
        "detected_event_count": len(events),
        "detected_principal_or_ornament_event_count": sum(
            1
            for row in event_timeline
            if row["relation"] in {"principal", "ornament"}
        ),
        "estimated_median_bpm": rounded(
            sample_rate * 60.0
            / float(
                sorted(beat["period_samples"] for beat in beats)[
                    len(beats) // 2
                ]
            ),
            6,
        ),
        "low_confidence_beat_count": beat_tracking["low_confidence_beat_count"],
        "matched_ornament_event_count": alignment["summary"][
            "matched_ornament_events"
        ],
        "matched_principal_note_count": alignment["summary"][
            "matched_principal_notes"
        ],
        "measure_count": len(measure_mapping["measures"]),
        "score_note_count": score_summary["score_note_count"],
        "suppressed_merged_candidates": detection["suppressed_merged_candidates"],
        "uncertain_measure_count": measure_mapping["uncertain_measure_count"],
        "unmatched_event_count": alignment["summary"]["unmatched_events"],
        "unmatched_score_note_count": alignment["summary"][
            "unmatched_score_notes"
        ],
    }
    public_detection = {
        key: copy.deepcopy(value)
        for key, value in detection.items()
        if key != "events"
    }
    public_detection["events"] = [
        _public_event(event) for event in events
    ]
    analysis = {
        "alignment": alignment,
        "analyzer_version": ANALYZER_VERSION,
        "beat_candidate_annotations": beat_candidate_annotations,
        "beat_tracking": {
            **{
                key: copy.deepcopy(value)
                for key, value in beat_tracking.items()
                if key != "beats"
            },
            "beats": copy.deepcopy(beats),
        },
        "detection": public_detection,
        "event_timeline": event_timeline,
        "measure_mapping": measure_mapping,
        "params": params_effective,
        "params_sha256": params_sha,
        "recording": recording,
        "schema_version": "analysis/1.0",
        "score": score_summary,
        "snapshot_id": snapshot_id,
        "snapshot_identity": identity,
        "summary": summary,
    }
    write_json(output_dir / "analysis.json", analysis)
    _export_review(
        output_dir,
        score_raw,
        beats,
        measure_mapping,
        event_timeline,
        alignment,
        snapshot_id,
    )
    if snapshot_dir is not None:
        _write_snapshot(
            snapshot_dir,
            identity,
            snapshot_id,
            score_raw,
            recording,
            params_effective,
            beats,
            measure_mapping,
            event_timeline,
            alignment,
            beat_tracking,
        )
    return analysis


def load_snapshot(path: Path) -> dict[str, Any]:
    snapshot = read_json(path)
    if not isinstance(snapshot, dict) or "snapshot_id" not in snapshot:
        raise ValueError(f"{path}: invalid snapshot")
    identity = snapshot.get("identity")
    if not isinstance(identity, dict):
        raise ValueError(f"{path}: snapshot missing identity")
    expected = object_sha256(identity)
    if expected != snapshot["snapshot_id"]:
        raise ValueError(f"{path}: snapshot id does not match identity")
    return snapshot

