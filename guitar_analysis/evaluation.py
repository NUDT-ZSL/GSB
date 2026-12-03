"""Truth-based accuracy and paired-sample validation."""

from __future__ import annotations

from statistics import median
from typing import Any

import numpy as np

def _median(values: list[float]) -> float | None:
    if not values:
        return None
    return float(median(values))


def _error_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "mean_abs": None,
            "max_abs": None,
            "mean_signed": None,
            "count": 0,
        }
    array = np.asarray(values, dtype=np.float64)
    absolute = np.abs(array)
    return {
        "mean_abs": round(float(np.mean(absolute)), 6),
        "max_abs": round(float(np.max(absolute)), 6),
        "mean_signed": round(float(np.mean(array)), 6),
        "count": int(len(array)),
    }


def _guitar_lookup(analysis: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {guitar["guitar_id"]: guitar for guitar in analysis.get("guitars", [])}


def evaluate_synthetic_accuracy(
    analysis: dict[str, Any],
    truth: dict[str, Any],
) -> dict[str, Any]:
    guitar_lookup = _guitar_lookup(analysis)
    synthetic_entries = [
        (guitar_id, value)
        for guitar_id, value in truth.items()
        if isinstance(value, dict) and isinstance(value.get("notes"), dict)
    ]
    evaluated_notes: list[dict[str, Any]] = []
    exceeded: list[dict[str, Any]] = []
    pitch_errors: list[float] = []
    f0_errors: list[float] = []
    formant_errors: list[float] = []
    formant_errors_by_rank: dict[int, list[float]] = {1: [], 2: [], 3: []}
    decay_errors: list[float] = []
    configured_tolerance: dict[str, Any] | None = None

    for guitar_id, synthetic in synthetic_entries:
        guitar = guitar_lookup.get(guitar_id)
        if not guitar:
            continue
        note_lookup = {note["note_id"]: note for note in guitar.get("notes", [])}
        tolerance = synthetic.get("tolerance") or {
            "pitch_cents": 3.0,
            "formant_hz": 18.0,
            "decay_db_per_harmonic": 1.5,
        }
        if configured_tolerance is None:
            configured_tolerance = {
                "pitch_cents": float(tolerance["pitch_cents"]),
                "formant_hz": float(tolerance["formant_hz"]),
                "decay_db_per_harmonic": float(
                    tolerance["decay_db_per_harmonic"]
                ),
            }
        for note_id, note_truth in synthetic["notes"].items():
            estimated = note_lookup.get(note_id)
            if not estimated:
                exceeded.append(
                    {
                        "guitar_id": guitar_id,
                        "note_id": note_id,
                        "reasons": ["note_missing_from_analysis"],
                    }
                )
                continue
            true_cents = float(note_truth["true_cents_offset"])
            estimated_cents = float(estimated["pitch"]["mean_cents_from_target"])
            cents_error = estimated_cents - true_cents
            true_f0 = float(note_truth["true_f0_hz"])
            estimated_f0 = float(estimated["pitch"]["mean_f0_hz"])
            f0_error = estimated_f0 - true_f0
            true_formants = [
                float(value) for value in note_truth["true_formants_hz"]
            ]
            estimated_formants = [
                float(formant["frequency_hz"])
                for formant in estimated.get("formants", [])
            ]
            formant_note_errors: list[float] = []
            for rank, (estimated_hz, true_hz) in enumerate(
                zip(estimated_formants, true_formants), start=1
            ):
                error = estimated_hz - true_hz
                formant_note_errors.append(error)
                formant_errors.append(error)
                formant_errors_by_rank[rank].append(error)
            true_decay = float(note_truth["true_decay_db_per_harmonic"])
            estimated_decay = float(
                estimated["harmonics"]["decay_magnitude_db_per_harmonic"]
            )
            decay_error = estimated_decay - true_decay

            pitch_ok = abs(cents_error) <= float(tolerance["pitch_cents"])
            formants_ok = all(
                abs(error) <= float(tolerance["formant_hz"])
                for error in formant_note_errors
            )
            decay_ok = abs(decay_error) <= float(
                tolerance["decay_db_per_harmonic"]
            )
            reasons = []
            if not pitch_ok:
                reasons.append("pitch_cents_out_of_tolerance")
            if not formants_ok:
                reasons.append("formant_hz_out_of_tolerance")
            if not decay_ok:
                reasons.append("harmonic_decay_out_of_tolerance")
            record = {
                "guitar_id": guitar_id,
                "note_id": note_id,
                "target_hz": float(note_truth["target_hz"]),
                "true_cents_offset": true_cents,
                "estimated_cents_offset": round(estimated_cents, 6),
                "pitch_cents_error": round(cents_error, 6),
                "true_f0_hz": true_f0,
                "estimated_f0_hz": round(estimated_f0, 6),
                "f0_hz_error": round(f0_error, 6),
                "true_formants_hz": true_formants,
                "estimated_formants_hz": [
                    round(value, 6) for value in estimated_formants
                ],
                "formant_hz_errors": [
                    round(value, 6) for value in formant_note_errors
                ],
                "true_decay_db_per_harmonic": true_decay,
                "estimated_decay_db_per_harmonic": round(estimated_decay, 6),
                "decay_db_per_harmonic_error": round(decay_error, 6),
                "passes_pitch_tolerance": pitch_ok,
                "passes_formant_tolerance": formants_ok,
                "passes_decay_tolerance": decay_ok,
            }
            evaluated_notes.append(record)
            pitch_errors.append(cents_error)
            f0_errors.append(f0_error)
            decay_errors.append(decay_error)
            if reasons:
                exceeded.append(
                    {
                        "guitar_id": guitar_id,
                        "note_id": note_id,
                        "reasons": reasons,
                        "pitch_cents_error": round(cents_error, 6),
                        "formant_hz_errors": [
                            round(value, 6) for value in formant_note_errors
                        ],
                        "decay_db_per_harmonic_error": round(decay_error, 6),
                    }
                )

    return {
        "tolerance": (
            configured_tolerance
            if configured_tolerance is not None
            else {
                "pitch_cents": 3.0,
                "formant_hz": 18.0,
                "decay_db_per_harmonic": 1.5,
            }
        ),
        "note_count": len(evaluated_notes),
        "metrics": {
            "pitch_cents_error": _error_stats(pitch_errors),
            "f0_hz_error": _error_stats(f0_errors),
            "formant_hz_error_all_ranks": _error_stats(formant_errors),
            "formant_hz_error_by_rank": {
                str(rank): _error_stats(values)
                for rank, values in formant_errors_by_rank.items()
            },
            "harmonic_decay_db_per_harmonic_error": _error_stats(decay_errors),
        },
        "notes": evaluated_notes,
        "exceeded_notes": exceeded,
        "passed": len(exceeded) == 0 and len(evaluated_notes) > 0,
    }


def _formant_medians(guitar: dict[str, Any]) -> list[float | None]:
    values: list[list[float]] = [[], [], []]
    for note in guitar.get("notes", []):
        for formant in note.get("formants", []):
            rank = int(formant["rank"])
            if 1 <= rank <= 3:
                values[rank - 1].append(float(formant["frequency_hz"]))
    return [_median(item) for item in values]


def _direction(delta_pct: float, tolerance_pct: float = 0.5) -> str:
    if delta_pct > tolerance_pct:
        return "up"
    if delta_pct < -tolerance_pct:
        return "down"
    return "flat"


def evaluate_pairs(
    analysis: dict[str, Any],
    truth: dict[str, Any],
) -> dict[str, Any]:
    guitar_lookup = _guitar_lookup(analysis)
    pair_records: list[dict[str, Any]] = []
    pair_failures: list[str] = []
    for pair in truth.get("pairs", []):
        pre_id = pair["pre"]
        post_id = pair["post"]
        pre = guitar_lookup.get(pre_id)
        post = guitar_lookup.get(post_id)
        if not pre or not post:
            pair_failures.append(f"{pair.get('pair_id')}: pre/post 分析结果缺失")
            continue
        pre_formants = _formant_medians(pre)
        post_formants = _formant_medians(post)
        expected_pcts = [
            float(value) for value in pair.get("expected_formant_shift_pct", [])
        ]
        expected_directions = pair.get("expected_formant_directions", [])
        formant_matches = []
        estimated_shifts = []
        for rank, (pre_hz, post_hz) in enumerate(
            zip(pre_formants, post_formants), start=1
        ):
            if pre_hz is None or post_hz is None:
                estimated_shifts.append(None)
                formant_matches.append(
                    {
                        "rank": rank,
                        "passes": False,
                        "reason": "missing_formant",
                    }
                )
                continue
            delta_hz = post_hz - pre_hz
            delta_pct = 100.0 * delta_hz / pre_hz
            direction = _direction(delta_pct)
            expected_direction = (
                expected_directions[rank - 1]
                if rank - 1 < len(expected_directions)
                else None
            )
            expected_pct = (
                expected_pcts[rank - 1] if rank - 1 < len(expected_pcts) else None
            )
            estimated_shifts.append(
                {
                    "rank": rank,
                    "pre_hz": round(pre_hz, 6),
                    "post_hz": round(post_hz, 6),
                    "delta_hz": round(delta_hz, 6),
                    "delta_pct": round(delta_pct, 6),
                    "direction": direction,
                    "expected_direction": expected_direction,
                    "expected_shift_pct": expected_pct,
                }
            )
            formant_matches.append(
                {
                    "rank": rank,
                    "direction": direction,
                    "expected_direction": expected_direction,
                    "passes": (
                        expected_direction is not None
                        and direction == expected_direction
                    ),
                }
            )

        expected_status = pair.get("expected_post_attribution", "carving")
        post_statuses = [
            note["diagnosis"]["status"] for note in post.get("notes", [])
        ]
        allowed_statuses = (
            {expected_status, "combined"}
            if expected_status == "carving"
            else {expected_status}
        )
        attribution_count = sum(
            status in allowed_statuses for status in post_statuses
        )
        attribution_ok = bool(
            post_statuses
            and attribution_count == len(post_statuses)
            and "review" not in post_statuses
        )

        expected_rec_directions = pair.get(
            "expected_recommendation_directions", []
        )
        recommendation_checks = []
        for note in post.get("notes", []):
            for suggestion in note.get("suggestions", []):
                if not suggestion.get("in_carving_worklist"):
                    continue
                target_formant = str(suggestion.get("target_formant", ""))
                try:
                    rank = int(target_formant.lstrip("F"))
                except ValueError:
                    rank = 0
                expected = (
                    expected_rec_directions[rank - 1]
                    if 1 <= rank <= len(expected_rec_directions)
                    else None
                )
                direction = suggestion.get("expected_formant_shift_direction")
                recommendation_checks.append(
                    {
                        "note_id": note["note_id"],
                        "target_formant": target_formant,
                        "direction": direction,
                        "expected_direction": expected,
                        "passes": expected is not None and direction == expected,
                    }
                )
        recommendations_ok = bool(
            recommendation_checks
            and all(item["passes"] for item in recommendation_checks)
        )
        pair_ok = (
            all(item["passes"] for item in formant_matches)
            and attribution_ok
            and recommendations_ok
        )
        if not pair_ok:
            pair_failures.append(f"{pair.get('pair_id')}: 配对方向/归因/建议未通过")
        pair_records.append(
            {
                "pair_id": pair["pair_id"],
                "pre": pre_id,
                "post": post_id,
                "only_changed_fields": pair.get("only_changed_fields", []),
                "estimated_formant_shifts": estimated_shifts,
                "formant_direction_matches": formant_matches,
                "post_attribution_statuses": post_statuses,
                "expected_post_attribution": expected_status,
                "attribution_matches": attribution_ok,
                "recommendation_checks": recommendation_checks,
                "recommendations_match_expected_direction": recommendations_ok,
                "passes": pair_ok,
            }
        )

    material_records: list[dict[str, Any]] = []
    for check in truth.get("material_control_checks", []):
        sample_id = check["sample"]
        sample = guitar_lookup.get(sample_id)
        if not sample:
            pair_failures.append(f"{sample_id}: 材料对照样本分析结果缺失")
            continue
        sample_formants = _formant_medians(sample)
        reference_formants = analysis.get("reference_profile", {}).get(
            "formants_hz", [None, None, None]
        )
        low_directions = []
        for rank in (1, 2):
            sample_hz = sample_formants[rank - 1]
            reference_hz = reference_formants[rank - 1]
            if sample_hz is None or reference_hz is None:
                low_directions.append("unknown")
                continue
            low_directions.append(
                _direction(100.0 * (sample_hz - reference_hz) / reference_hz)
            )
        statuses = [note["diagnosis"]["status"] for note in sample.get("notes", [])]
        forbidden = check.get("forbidden_attribution", "carving")
        failed_forbidden = [
            status
            for status in statuses
            if status in {forbidden, "combined"} or status == "carving"
        ]
        expected_status = check.get("expected_attribution", "material")
        status_match = bool(
            statuses
            and all(
                status in {expected_status, "review"} for status in statuses
            )
            and any(status == expected_status for status in statuses)
        )
        expected_low = check.get("expected_low_formant_direction", "down")
        low_match = all(
            direction == expected_low for direction in low_directions
        )
        no_carving = len(failed_forbidden) == 0
        passes = no_carving and status_match and low_match
        if not passes:
            pair_failures.append(f"{sample_id}: 纯材料变化样本校验未通过")
        material_records.append(
            {
                "sample": sample_id,
                "expected_attribution": expected_status,
                "attribution_statuses": statuses,
                "attribution_matches": status_match,
                "low_formant_directions": low_directions,
                "expected_low_formant_direction": expected_low,
                "low_formant_direction_matches": low_match,
                "no_carving_attribution": no_carving,
                "passes": passes,
            }
        )

    return {
        "pairs": pair_records,
        "material_control_checks": material_records,
        "failures": pair_failures,
        "passed": len(pair_failures) == 0
        and bool(pair_records)
        and bool(material_records),
    }


def evaluate_all(analysis: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    accuracy = evaluate_synthetic_accuracy(analysis, truth)
    pairs = evaluate_pairs(analysis, truth)
    return {
        "synthetic_accuracy": accuracy,
        "paired_validation": pairs,
        "passed": bool(accuracy.get("passed")) and bool(pairs.get("passed")),
    }
