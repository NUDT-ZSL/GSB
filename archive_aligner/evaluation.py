"""Truth-based event and measure-boundary acceptance evaluation."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .util import (
    read_json,
    rounded,
    summary_stats,
    write_json,
)


def _measure_numbers(segment: dict[str, Any]) -> list[int]:
    measures = [int(value) for value in segment.get("measures", [])]
    if not measures:
        return []
    if len(measures) == 2 and measures[1] > measures[0]:
        return list(range(measures[0], measures[1] + 1))
    return measures


def _empty_source_counts() -> dict[str, dict[str, int]]:
    return {
        "beat_period_estimation": {
            "boundary": 0,
            "false_positive": 0,
            "missed": 0,
            "relation_error": 0,
        },
        "note_matching": {
            "boundary": 0,
            "false_positive": 0,
            "missed": 0,
            "relation_error": 0,
        },
        "onset_envelope": {
            "boundary": 0,
            "false_positive": 0,
            "missed": 0,
            "relation_error": 0,
        },
    }


def _relation_matches(
    truth_note: dict[str, Any], alignment: dict[str, Any]
) -> bool:
    score_note = alignment.get("score_note")
    if score_note is None:
        return False
    if truth_note["role"] == "ornament":
        return (
            alignment.get("relation") == "ornament"
            and alignment.get("ornament_of") == truth_note.get("ornament_of")
        )
    return (
        alignment.get("relation") == "principal"
        and score_note.get("note_id") == truth_note["note_id"]
    )


def evaluate_analysis(
    truth_path: Path,
    analysis_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    truth = read_json(truth_path)
    analysis = read_json(analysis_path)
    params = analysis["params"]["evaluation"]
    onset_tolerance_ms = float(params["onset_tolerance_ms"])
    boundary_tolerance_ms = float(params["boundary_tolerance_ms"])
    sample_rate = int(analysis["recording"]["sample_rate"])
    onset_tolerance_samples = onset_tolerance_ms * sample_rate / 1000.0

    truth_notes = list(truth["notes"])
    timeline = list(analysis["event_timeline"])
    timeline_by_id = {event["event_id"]: event for event in timeline}
    truth_by_id = {note["event_id"]: note for note in truth_notes}
    pair_candidates: list[tuple[float, int, int]] = []
    for truth_index, truth_note in enumerate(truth_notes):
        for event_index, event in enumerate(timeline):
            error = int(event["peak_sample"]) - int(truth_note["start_sample"])
            if abs(error) <= onset_tolerance_samples:
                pair_candidates.append((abs(error), truth_index, event_index))
    pair_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    used_truth: set[int] = set()
    used_events: set[int] = set()
    pair_map: dict[int, int] = {}
    for _, truth_index, event_index in pair_candidates:
        if truth_index in used_truth or event_index in used_events:
            continue
        used_truth.add(truth_index)
        used_events.add(event_index)
        pair_map[truth_index] = event_index

    matches = []
    relation_errors = []
    for truth_index in sorted(pair_map):
        event_index = pair_map[truth_index]
        truth_note = truth_notes[truth_index]
        event = timeline[event_index]
        error_samples = int(event["peak_sample"]) - int(truth_note["start_sample"])
        relation_ok = _relation_matches(truth_note, event)
        match = {
            "detected_event_id": event["event_id"],
            "detected_peak_sample": int(event["peak_sample"]),
            "onset_error_ms": rounded(error_samples / sample_rate * 1000.0, 6),
            "onset_error_samples": int(error_samples),
            "truth_event_id": truth_note["event_id"],
            "truth_instrument": truth_note["instrument"],
            "truth_measure": int(truth_note["measure"]),
            "truth_note_id": truth_note["note_id"],
            "truth_pitch": int(truth_note["pitch"]),
            "truth_role": truth_note["role"],
            "truth_start_sample": int(truth_note["start_sample"]),
            "relation_ok": bool(relation_ok),
        }
        matches.append(match)
        if not relation_ok:
            relation_errors.append(
                {
                    "detected_event_id": event["event_id"],
                    "detected_score_note_id": (
                        (event.get("score_note") or {}).get("note_id")
                    ),
                    "detected_relation": event.get("relation"),
                    "ornament_of": event.get("ornament_of"),
                    "truth_event_id": truth_note["event_id"],
                    "truth_note_id": truth_note["note_id"],
                    "truth_ornament_of": truth_note.get("ornament_of"),
                    "truth_role": truth_note["role"],
                }
            )

    missed_truth_notes = []
    false_positive_events = []
    for truth_index, truth_note in enumerate(truth_notes):
        if truth_index in pair_map:
            continue
        nearest_event_delta = min(
            (
                abs(int(event["peak_sample"]) - int(truth_note["start_sample"]))
                for event in timeline
            ),
            default=None,
        )
        missed_truth_notes.append(
            {
                "instrument": truth_note["instrument"],
                "measure": int(truth_note["measure"]),
                "note_id": truth_note["note_id"],
                "nearest_event_distance_ms": (
                    rounded(nearest_event_delta / sample_rate * 1000.0, 6)
                    if nearest_event_delta is not None
                    else None
                ),
                "pitch": int(truth_note["pitch"]),
                "role": truth_note["role"],
                "start_sample": int(truth_note["start_sample"]),
            }
        )
    for event_index, event in enumerate(timeline):
        if event_index in used_events:
            continue
        nearest_truth_delta = min(
            (
                abs(int(event["peak_sample"]) - int(note["start_sample"]))
                for note in truth_notes
            ),
            default=None,
        )
        false_positive_events.append(
            {
                "detected_peak_sample": int(event["peak_sample"]),
                "event_id": event["event_id"],
                "instrument": event.get("instrument"),
                "nearest_truth_distance_ms": (
                    rounded(nearest_truth_delta / sample_rate * 1000.0, 6)
                    if nearest_truth_delta is not None
                    else None
                ),
                "unmatched_reason": event.get("unmatched_reason"),
            }
        )

    measure_boundaries = []
    truth_boundaries = list(truth["measure_boundaries"])
    analysis_measure_by_number = {
        int(measure["measure"]): measure
        for measure in analysis["measure_mapping"]["measures"]
    }
    boundary_records: list[dict[str, Any]] = []
    for measure in truth_boundaries:
        number = int(measure["measure"])
        analysis_measure = analysis_measure_by_number.get(number)
        analysis_sample = (
            int(analysis_measure["start_sample"])
            if analysis_measure is not None
            else None
        )
        boundary_records.append(
            {
                "analysis_sample": analysis_sample,
                "analysis_uncertain": (
                    bool(analysis_measure["uncertain"])
                    if analysis_measure is not None
                    else True
                ),
                "boundary_type": "start",
                "measure": number,
                "truth_sample": int(measure["start_sample"]),
                "uncertainty_flags": (
                    list(analysis_measure["uncertainty_flags"])
                    if analysis_measure is not None
                    else ["missing_analysis_measure"]
                ),
            }
        )
    if truth_boundaries:
        last_truth = truth_boundaries[-1]
        number = int(last_truth["measure"])
        analysis_measure = analysis_measure_by_number.get(number)
        boundary_records.append(
            {
                "analysis_sample": (
                    int(analysis_measure["end_sample"])
                    if analysis_measure is not None
                    else None
                ),
                "analysis_uncertain": (
                    bool(analysis_measure["uncertain"])
                    if analysis_measure is not None
                    else True
                ),
                "boundary_type": "end",
                "measure": number,
                "truth_sample": int(last_truth["end_sample"]),
                "uncertainty_flags": (
                    list(analysis_measure["uncertainty_flags"])
                    if analysis_measure is not None
                    else ["missing_analysis_measure"]
                ),
            }
        )
    for record in boundary_records:
        if record["analysis_sample"] is None:
            continue
        error = int(record["analysis_sample"]) - int(record["truth_sample"])
        record["error_samples"] = int(error)
        record["error_ms"] = rounded(error / sample_rate * 1000.0, 6)
        measure_boundaries.append(record)

    source_counts = _empty_source_counts()
    for item in missed_truth_notes:
        nearest = item["nearest_event_distance_ms"]
        if nearest is not None and nearest <= 2.0 * onset_tolerance_ms:
            source_counts["note_matching"]["missed"] += 1
        else:
            source_counts["onset_envelope"]["missed"] += 1
    for item in false_positive_events:
        nearest = item["nearest_truth_distance_ms"]
        if nearest is not None and nearest <= 2.0 * onset_tolerance_ms:
            source_counts["note_matching"]["false_positive"] += 1
        else:
            source_counts["onset_envelope"]["false_positive"] += 1
    source_counts["note_matching"]["relation_error"] += len(relation_errors)
    for boundary in measure_boundaries:
        if abs(float(boundary["error_ms"])) > boundary_tolerance_ms:
            source_counts["beat_period_estimation"]["boundary"] += 1

    onset_errors = [abs(float(match["onset_error_ms"])) for match in matches]
    boundary_errors = [abs(float(item["error_ms"])) for item in measure_boundaries]
    precision = (
        len(matches) / len(timeline) if timeline else 0.0
    )
    recall = len(matches) / len(truth_notes) if truth_notes else 0.0
    onset_stats = summary_stats(onset_errors, "ms")
    boundary_stats = summary_stats(boundary_errors, "ms")

    overall = {
        "alignment_relation_error_count": len(relation_errors),
        "ambiguous_event_count": int(analysis["summary"]["ambiguous_event_count"]),
        "detected_event_count": len(timeline),
        "error_source_counts": copy.deepcopy(source_counts),
        "false_positive_count": len(false_positive_events),
        "low_confidence_beat_count": int(
            analysis["summary"]["low_confidence_beat_count"]
        ),
        "matched_count": len(matches),
        "measure_boundary_abs_error_ms": boundary_stats,
        "missed_count": len(missed_truth_notes),
        "onset_abs_error_ms": onset_stats,
        "onset_precision": rounded(precision, 6),
        "onset_recall": rounded(recall, 6),
        "truth_note_count": len(truth_notes),
        "uncertain_measure_count": int(
            analysis["summary"]["uncertain_measure_count"]
        ),
    }
    passes_acceptance = bool(
        precision >= 0.90
        and recall >= 0.90
        and onset_stats["mean"] <= onset_tolerance_ms
        and onset_stats["p95"] <= onset_tolerance_ms
        and boundary_stats["max"] <= boundary_tolerance_ms
        and (
            len(relation_errors) / max(len(timeline), 1) <= 0.02
        )
    )

    segments = []
    for segment in truth.get("segments", []):
        measures = _measure_numbers(segment)
        segment_truth_indices = {
            index
            for index, note in enumerate(truth_notes)
            if int(note["measure"]) in measures
        }
        segment_matches = [
            matches[match_index]
            for match_index, truth_index in enumerate(sorted(pair_map))
            if truth_index in segment_truth_indices
        ]
        segment_missed = [
            item
            for item in missed_truth_notes
            if int(item["measure"]) in measures
        ]
        segment_false = []
        for item in false_positive_events:
            measure = event_to_truth_measure(
                item["detected_peak_sample"], truth_notes, truth
            )
            if measure is not None and measure in measures:
                segment_false.append(item)
        segment_boundaries = [
            item
            for item in measure_boundaries
            if int(item["measure"]) in measures
        ]
        segment_low_beats = 0
        for beat in analysis["beat_tracking"]["beats"]:
            score_measure = None
            for measure in analysis["measure_mapping"]["measures"]:
                positions = [
                    int(value) for value in measure["score_beat_positions"]
                ]
                if int(beat["score_beat"]) in positions:
                    score_measure = int(measure["measure"])
                    break
            if score_measure is not None and score_measure in measures:
                if beat["low_confidence"]:
                    segment_low_beats += 1
        segment_uncertain = sum(
            1
            for measure in analysis["measure_mapping"]["measures"]
            if int(measure["measure"]) in measures and measure["uncertain"]
        )
        segment_sources = _empty_source_counts()
        for item in segment_missed:
            nearest = item["nearest_event_distance_ms"]
            if nearest is not None and nearest <= 2.0 * onset_tolerance_ms:
                segment_sources["note_matching"]["missed"] += 1
            else:
                segment_sources["onset_envelope"]["missed"] += 1
        for item in segment_false:
            nearest = item["nearest_truth_distance_ms"]
            if nearest is not None and nearest <= 2.0 * onset_tolerance_ms:
                segment_sources["note_matching"]["false_positive"] += 1
            else:
                segment_sources["onset_envelope"]["false_positive"] += 1
        for error in relation_errors:
            truth_note = truth_by_id[error["truth_event_id"]]
            if int(truth_note["measure"]) in measures:
                segment_sources["note_matching"]["relation_error"] += 1
        for boundary in segment_boundaries:
            if abs(float(boundary["error_ms"])) > boundary_tolerance_ms:
                segment_sources["beat_period_estimation"]["boundary"] += 1
        segments.append(
            {
                "description": segment.get("description", ""),
                "detected_event_count": sum(
                    1
                    for event in timeline
                    if event.get("measure") in measures
                ),
                "error_source_counts": segment_sources,
                "false_positive_count": len(segment_false),
                "false_positive_event_ids": [
                    item["event_id"] for item in segment_false
                ],
                "low_confidence_beat_count": segment_low_beats,
                "matched_count": len(segment_matches),
                "measure_boundary_abs_error_ms": summary_stats(
                    [abs(float(item["error_ms"])) for item in segment_boundaries],
                    "ms",
                ),
                "measure_boundary_count": len(segment_boundaries),
                "measures": measures,
                "missed_count": len(segment_missed),
                "missed_truth_notes": segment_missed,
                "onset_abs_error_ms": summary_stats(
                    [abs(float(item["onset_error_ms"])) for item in segment_matches],
                    "ms",
                ),
                "segment": segment.get("name", ""),
                "truth_note_count": len(segment_truth_indices),
                "uncertain_measure_count": segment_uncertain,
            }
        )

    evaluation = {
        "acceptance_params": {
            "boundary_tolerance_ms": boundary_tolerance_ms,
            "onset_tolerance_ms": onset_tolerance_ms,
        },
        "alignment_relation_errors": relation_errors,
        "analysis_snapshot": {
            "analyzer_version": analysis["analyzer_version"],
            "recording_label": analysis["recording"]["label"],
            "snapshot_id": analysis["snapshot_id"],
        },
        "false_positive_events": false_positive_events,
        "matches": matches,
        "measure_boundaries": measure_boundaries,
        "missed_truth_notes": missed_truth_notes,
        "overall": overall,
        "passes_acceptance": passes_acceptance,
        "schema_version": "evaluation/1.0",
        "segments": segments,
        "truth": {
            "audio_sha256": truth["audio_sha256"],
            "note_count": len(truth_notes),
            "seed": int(truth["seed"]),
            "title": str(truth.get("title", "")),
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "evaluation.json", evaluation)
    _write_markdown(output_dir / "evaluation.md", evaluation)
    return evaluation


def event_to_truth_measure(
    sample: int,
    truth_notes: list[dict[str, Any]],
    truth: dict[str, Any],
) -> int | None:
    for measure in truth["measure_boundaries"]:
        if (
            int(measure["start_sample"]) <= sample
            < int(measure["end_sample"])
        ):
            return int(measure["measure"])
    if truth_notes:
        nearest = min(
            truth_notes,
            key=lambda note: abs(int(note["start_sample"]) - sample),
        )
        return int(nearest["measure"])
    return None


def _write_markdown(path: Path, evaluation: dict[str, Any]) -> None:
    overall = evaluation["overall"]
    lines = [
        "# Alignment Evaluation",
        "",
        f"- Snapshot: `{evaluation['analysis_snapshot']['snapshot_id']}`",
        f"- Truth notes: {overall['truth_note_count']}",
        f"- Matched: {overall['matched_count']}",
        f"- Missed: {overall['missed_count']}",
        f"- False positives: {overall['false_positive_count']}",
        f"- Onset precision: {overall['onset_precision']:.4f}",
        f"- Onset recall: {overall['onset_recall']:.4f}",
        (
            f"- Onset absolute error (mean / p95 / max): "
            f"{overall['onset_abs_error_ms']['mean']:.3f} / "
            f"{overall['onset_abs_error_ms']['p95']:.3f} / "
            f"{overall['onset_abs_error_ms']['max']:.3f} ms"
        ),
        (
            f"- Measure boundary absolute error (mean / p95 / max): "
            f"{overall['measure_boundary_abs_error_ms']['mean']:.3f} / "
            f"{overall['measure_boundary_abs_error_ms']['p95']:.3f} / "
            f"{overall['measure_boundary_abs_error_ms']['max']:.3f} ms"
        ),
        f"- Acceptance: {'PASS' if evaluation['passes_acceptance'] else 'FAIL'}",
        "",
        "## Segments",
        "",
        "| segment | truth | matched | missed | false+ | onset mean ms | boundary p95 ms |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for segment in evaluation["segments"]:
        lines.append(
            f"| {segment['segment']} | {segment['truth_note_count']} | "
            f"{segment['matched_count']} | {segment['missed_count']} | "
            f"{segment['false_positive_count']} | "
            f"{segment['onset_abs_error_ms']['mean']:.3f} | "
            f"{segment['measure_boundary_abs_error_ms']['p95']:.3f} |"
        )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")

