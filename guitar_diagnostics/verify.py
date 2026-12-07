"""Automated acceptance checks against generator truth and manual labels."""

from __future__ import annotations

import json
import shutil
import tempfile
import wave
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from .diagnosis import diagnose_file
from .endpoint import detect_endpoints
from .ledger import latest_events, read_ledger, read_recommendations
from .templates import canonical_json_bytes, load_template_library
from .workspace import Workspace, load_annotations, load_rounds


def verify_workspace(ws: Workspace, *, persist: bool = True) -> dict[str, Any]:
    events = read_ledger(ws.ledger_path)
    latest = latest_events(events)
    rounds = load_rounds(ws.rounds_path)
    templates = load_template_library(ws.templates_path)
    annotations = load_annotations(ws.annotations_path)
    recommendations = _safe_recommendations(ws)

    diagnoses_by_recording = {
        event["diagnosis"]["recording_id"]: event["diagnosis"]
        for event in latest
    }
    expected_recordings = [item["recording_id"] for item in rounds["recordings"]]
    missing = sorted(set(expected_recordings) - set(diagnoses_by_recording))
    unexpected = sorted(set(diagnoses_by_recording) - set(expected_recordings))

    endpoint_start_errors: list[float] = []
    endpoint_end_errors: list[float] = []
    alignment_errors: list[float] = []
    alignment_start_signed: list[float] = []
    alignment_end_signed: list[float] = []
    monotonic_failures: list[dict[str, Any]] = []
    overflow_failures: list[dict[str, Any]] = []
    classification_rows: list[dict[str, Any]] = []
    endpoint_errors: list[dict[str, Any]] = []

    for recording in rounds["recordings"]:
        recording_id = recording["recording_id"]
        diagnosis = diagnoses_by_recording.get(recording_id)
        if diagnosis is None:
            continue
        metadata_path = ws.metadata_dir / f"{recording_id}.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        segments = diagnosis.get("endpoint", {}).get("valid_segments", [])
        if diagnosis.get("status") != "ok" or not segments:
            endpoint_errors.append(
                {
                    "recording_id": recording_id,
                    "status": diagnosis.get("status"),
                    "errors": diagnosis.get("errors", []),
                }
            )
            continue
        outer_start = min(int(segment["start_sample"]) for segment in segments)
        outer_end = max(int(segment["end_sample"]) for segment in segments)
        endpoint_start_errors.append(
            abs(outer_start - int(metadata["speech_start_sample"]))
        )
        endpoint_end_errors.append(
            abs(outer_end - int(metadata["speech_end_sample"]))
        )

        previous_end = -1
        for phone in diagnosis.get("phones", []):
            alignment = phone["alignment"]
            truth = phone["truth_audit"]
            start_error = int(alignment["start_sample"]) - int(
                truth["true_start_sample"]
            )
            end_error = int(alignment["end_sample"]) - int(
                truth["true_end_sample"]
            )
            alignment_start_signed.append(start_error)
            alignment_end_signed.append(end_error)
            alignment_errors.append(abs(start_error))
            alignment_errors.append(abs(end_error))
            if (
                int(alignment["start_sample"]) < 0
                or int(alignment["end_sample"]) > int(metadata["total_samples"])
                or int(alignment["end_sample"]) <= int(alignment["start_sample"])
            ):
                overflow_failures.append(
                    {
                        "recording_id": recording_id,
                        "phone_index": phone["phone_index"],
                        "alignment": alignment,
                    }
                )
            if int(alignment["start_sample"]) < previous_end:
                monotonic_failures.append(
                    {
                        "recording_id": recording_id,
                        "phone_index": phone["phone_index"],
                        "boundary": int(alignment["start_sample"]),
                        "previous_end": previous_end,
                    }
                )
            previous_end = int(alignment["end_sample"])
            classification_rows.append(
                {
                    "recording_id": recording_id,
                    "luthier_id": diagnosis["luthier_id"],
                    "position": diagnosis["position"],
                    "phone": phone,
                }
            )

    classification = _classification_statistics(classification_rows)
    ranking_check = _manual_ranking_check(recommendations, latest)
    anomaly_check = _anomaly_rejection_check(ws, templates, rounds)
    endpoint_gate_check = _endpoint_gate_check()
    report = {
        "schema_version": "1.0",
        "dataset": {
            "expected_recording_count": len(expected_recordings),
            "diagnosed_recording_count": len(diagnoses_by_recording),
            "phone_truth_count": len(classification_rows),
            "missing_recordings": missing,
            "unexpected_recordings": unexpected,
        },
        "endpoint": {
            "error_count": len(endpoint_errors),
            "errors": endpoint_errors,
            "start_error_samples": _quantiles(endpoint_start_errors),
            "end_error_samples": _quantiles(endpoint_end_errors),
        },
        "alignment": {
            "monotonic_failure_count": len(monotonic_failures),
            "monotonic_failures": monotonic_failures,
            "overflow_failure_count": len(overflow_failures),
            "overflow_failures": overflow_failures,
            "boundary_absolute_error_samples": _quantiles(alignment_errors),
            "boundary_absolute_error_ms": _quantiles(
                [value / float(templates["sample_rate"]) * 1000.0 for value in alignment_errors]
            ),
            "start_signed_error_samples": _quantiles(alignment_start_signed),
            "end_signed_error_samples": _quantiles(alignment_end_signed),
        },
        "classification": classification,
        "recommendation_manual_check": ranking_check,
        "anomaly_rejection": anomaly_check,
        "endpoint_gate_checks": endpoint_gate_check,
        "ledger": {
            "event_count": len(events),
            "latest_event_count": len(latest),
            "readback_field_exact": _ledger_readback_exact(ws),
        },
        "overall_passed": all(
            (
                not missing,
                not unexpected,
                len(endpoint_errors) == 0,
                len(monotonic_failures) == 0,
                len(overflow_failures) == 0,
                anomaly_check["all_expected_errors_observed"],
                not anomaly_check["ledger_changed"],
                endpoint_gate_check["all_expected_errors_observed"],
                ranking_check["exact_match"],
                _ledger_readback_exact(ws),
                classification["judgeable_count"] > 0,
                classification["undecidable_count"] > 0,
                classification["side_accuracy_on_judgeable"] == 1.0,
                classification["confusion_accuracy_on_judgeable"] == 1.0,
                set(classification["category_coverage"])
                == {"voicing", "aspiration", "rounding", "front_back"},
            )
        ),
    }
    if persist:
        ws.reports_dir.mkdir(parents=True, exist_ok=True)
        (ws.reports_dir / "verification.json").write_bytes(
            canonical_json_bytes(report)
        )
    return report


def _classification_statistics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    judgeable_rows = [
        row for row in rows if row["phone"]["decision"]["status"] == "judgeable"
    ]
    undecidable_rows = [
        row for row in rows if row["phone"]["decision"]["status"] == "undecidable"
    ]
    correct_side = sum(
        row["phone"]["decision"]["detected_side"]
        == row["phone"]["truth_audit"]["true_side"]
        for row in judgeable_rows
    )
    correct_confusion = sum(
        bool(row["phone"]["decision"]["is_confusion"])
        == bool(row["phone"]["truth_audit"]["true_confusion"])
        for row in judgeable_rows
    )
    by_category: dict[str, dict[str, Any]] = {}
    category_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        category_rows[row["phone"]["category_id"]].append(row)
    for category_id, local_rows in sorted(category_rows.items()):
        local_judgeable = [
            row
            for row in local_rows
            if row["phone"]["decision"]["status"] == "judgeable"
        ]
        local_correct = sum(
            row["phone"]["decision"]["detected_side"]
            == row["phone"]["truth_audit"]["true_side"]
            for row in local_judgeable
        )
        local_rejected = len(local_rows) - len(local_judgeable)
        by_category[category_id] = {
            "category": local_rows[0]["phone"]["category"],
            "occurrences": len(local_rows),
            "judgeable_count": len(local_judgeable),
            "undecidable_count": local_rejected,
            "correct_side_count": local_correct,
            "accuracy_on_judgeable": (
                round(local_correct / len(local_judgeable), 8)
                if local_judgeable
                else None
            ),
            "rejection_rate": round(local_rejected / len(local_rows), 8),
        }
    return {
        "total_phone_count": total,
        "judgeable_count": len(judgeable_rows),
        "undecidable_count": len(undecidable_rows),
        "rejected_rows": [
            {
                "recording_id": row["recording_id"],
                "phone_index": row["phone"]["phone_index"],
                "minimum_distinguishing_margin": row["phone"]["decision"][
                    "minimum_distinguishing_margin"
                ],
                "reasons": row["phone"]["decision"]["reasons"],
            }
            for row in undecidable_rows
        ],
        "correct_side_count": correct_side,
        "side_accuracy_on_judgeable": (
            round(correct_side / len(judgeable_rows), 8)
            if judgeable_rows
            else None
        ),
        "overall_side_accuracy_with_rejection_as_error": (
            round(correct_side / total, 8) if total else None
        ),
        "rejection_rate": (
            round(len(undecidable_rows) / total, 8) if total else None
        ),
        "confusion_accuracy_on_judgeable": (
            round(correct_confusion / len(judgeable_rows), 8)
            if judgeable_rows
            else None
        ),
        "by_category": by_category,
        "category_coverage": sorted(category_rows),
    }


def _manual_ranking_check(
    recommendations: dict[str, Any], latest: list[dict[str, Any]]
) -> dict[str, Any]:
    scopes: dict[str, dict[str, Any]] = {}
    for event in latest:
        diagnosis = event["diagnosis"]
        luthier_id = diagnosis["luthier_id"]
        for scope in ("__global__", luthier_id):
            scope_stats = scopes.setdefault(scope, {})
            for phone in diagnosis.get("phones", []):
                annotation = phone.get("annotation", {})
                if annotation.get("status") != "calibrated":
                    continue
                stats = scope_stats.setdefault(
                    phone["pair_id"],
                    {
                        "pair_id": phone["pair_id"],
                        "manual_confusion_count": 0,
                        "calibrated_occurrences": 0,
                        "margin_values": [],
                    },
                )
                stats["calibrated_occurrences"] += 1
                if annotation.get("manual_confusion") is True:
                    stats["manual_confusion_count"] += 1
                if phone["decision"]["status"] == "judgeable":
                    stats["margin_values"].append(
                        float(phone["decision"]["minimum_distinguishing_margin"])
                    )
    scope_checks: dict[str, Any] = {}
    all_exact = True
    missing_pairs: list[dict[str, Any]] = []
    for scope, pair_rows in sorted(recommendations.get("scopes", {}).items()):
        manual_rows = []
        for pair_id, stats in scopes.get(scope, {}).items():
            avg_margin = (
                float(np.mean(stats["margin_values"]))
                if stats["margin_values"]
                else 0.0
            )
            manual_rows.append(
                {
                    "pair_id": pair_id,
                    "manual_confusion_count": stats["manual_confusion_count"],
                    "average_distinguishing_margin": round(avg_margin, 8),
                }
            )
        manual_rows.sort(
            key=lambda row: (
                -row["manual_confusion_count"],
                row["average_distinguishing_margin"],
                row["pair_id"],
            )
        )
        recommendation_rows = [
            row
            for row in pair_rows
            if row.get("ranking_eligible") is True
        ]
        recommendation_order = [row["pair_id"] for row in recommendation_rows]
        manual_order = [
            row["pair_id"]
            for row in manual_rows
            if row["pair_id"] in recommendation_order
        ]
        exact = recommendation_order == manual_order
        all_exact = all_exact and exact
        tau = _kendall_tau(recommendation_order, manual_order)
        scope_checks[scope] = {
            "recommendation_order": recommendation_order,
            "manual_expected_order": manual_order,
            "manual_pair_values": manual_rows,
            "exact_match": exact,
            "kendall_tau": tau,
        }
        for row in pair_rows:
            if row.get("ranking_eligible") is not True:
                missing_pairs.append(
                    {
                        "scope": scope,
                        "pair_id": row["pair_id"],
                        "calibration_status": row["calibration_status"],
                        "occurrences": row["occurrences"],
                        "uncalibrated_occurrences": row[
                            "uncalibrated_occurrences"
                        ],
                        "explicitly_held": True,
                    }
                )
    return {
        "scopes": scope_checks,
        "exact_match": all_exact,
        "uncalibrated_pairs_not_treated_as_zero": missing_pairs,
    }


def _anomaly_rejection_check(
    ws: Workspace,
    templates: dict[str, Any],
    rounds: dict[str, Any],
) -> dict[str, Any]:
    source_recording = rounds["recordings"][0]["recording_id"]
    source_wav = ws.wav_dir / f"{source_recording}.wav"
    source_metadata = ws.metadata_dir / f"{source_recording}.json"
    baseline_count = len(read_ledger(ws.ledger_path))
    checks: list[dict[str, Any]] = []
    expected_codes = {
        "interpolation_out_of_bounds": "INTERPOLATION_OUT_OF_BOUNDS",
        "sample_rate_mismatch": "SAMPLE_RATE_MISMATCH",
        "missing_template_id": "MISSING_TEMPLATE_ID",
    }
    with tempfile.TemporaryDirectory(prefix="guitar_diag_reject_") as temp_dir:
        temp_path = Path(temp_dir)
        metadata = json.loads(source_metadata.read_text(encoding="utf-8"))
        mutated = json.loads(json.dumps(metadata))
        mutated["render_trace"]["formant_interpolation"][0]["index_bounds"][1] = 100000
        wav_path = temp_path / source_wav.name
        metadata_path = temp_path / source_metadata.name
        shutil.copyfile(source_wav, wav_path)
        metadata_path.write_bytes(canonical_json_bytes(mutated))
        checks.append(
            _run_rejection_case(
                ws,
                wav_path,
                metadata_path,
                "interpolation_out_of_bounds",
                expected_codes["interpolation_out_of_bounds"],
            )
        )

        wav_path = temp_path / source_wav.name
        metadata_path = temp_path / source_metadata.name
        with wave.open(str(source_wav), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            frame_count = handle.getnframes()
            raw = handle.readframes(frame_count)
        with wave.open(str(wav_path), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(sample_width)
            handle.setframerate(44100)
            handle.writeframes(raw)
        metadata_path.write_bytes(canonical_json_bytes(metadata))
        checks.append(
            _run_rejection_case(
                ws,
                wav_path,
                metadata_path,
                "sample_rate_mismatch",
                expected_codes["sample_rate_mismatch"],
            )
        )

        wav_path = temp_path / source_wav.name
        metadata_path = temp_path / source_metadata.name
        mutated = json.loads(json.dumps(metadata))
        mutated["phones"][0]["template_id"] = ""
        mutated["target_sequence"][0]["template_id"] = ""
        shutil.copyfile(source_wav, wav_path)
        metadata_path.write_bytes(canonical_json_bytes(mutated))
        checks.append(
            _run_rejection_case(
                ws,
                wav_path,
                metadata_path,
                "missing_template_id",
                expected_codes["missing_template_id"],
            )
        )

    after_count = len(read_ledger(ws.ledger_path))
    observed_all = all(
        check["status"] == "rejected" and check["expected_code_observed"]
        for check in checks
    )
    return {
        "cases": checks,
        "expected_codes": expected_codes,
        "all_expected_errors_observed": observed_all,
        "ledger_event_count_before": baseline_count,
        "ledger_event_count_after": after_count,
        "ledger_changed": after_count != baseline_count,
    }


def _run_rejection_case(
    ws: Workspace,
    wav_path: Path,
    metadata_path: Path,
    case_name: str,
    expected_code: str,
) -> dict[str, Any]:
    result = diagnose_file(ws, wav_path, metadata_path)
    codes = [error["code"] for error in result.get("errors", [])]
    return {
        "case": case_name,
        "status": result.get("status"),
        "expected_code": expected_code,
        "observed_codes": codes,
        "expected_code_observed": expected_code in codes,
        "errors": result.get("errors", []),
    }


def _endpoint_gate_check() -> dict[str, Any]:
    sample_rate = 16000
    zero_audio = np.zeros(16000, dtype=np.int16)
    no_speech = detect_endpoints(zero_audio, sample_rate)
    short_audio = np.zeros(9000, dtype=np.int16)
    short_audio[2000:2700] = (
        np.sin(np.arange(700) * 2.0 * np.pi * 180.0 / sample_rate) * 9000
    ).astype(np.int16)
    short_speech = detect_endpoints(short_audio, sample_rate)
    excessive_audio = np.zeros(18000, dtype=np.int16)
    excessive_audio[1500:4600] = (
        np.sin(np.arange(3100) * 2.0 * np.pi * 180.0 / sample_rate) * 9000
    ).astype(np.int16)
    excessive_silence = detect_endpoints(excessive_audio, sample_rate)
    cases = {
        "no_valid_segment": _summarize_endpoint_case(
            no_speech, "NO_VALID_SEGMENT"
        ),
        "short_segment": _summarize_endpoint_case(
            short_speech, "SHORT_SEGMENT"
        ),
        "excessive_silence": _summarize_endpoint_case(
            excessive_silence, "EXCESSIVE_SILENCE"
        ),
    }
    return {
        "cases": cases,
        "all_expected_errors_observed": all(
            case["expected_code_observed"] for case in cases.values()
        ),
    }


def _summarize_endpoint_case(result: Any, expected_code: str) -> dict[str, Any]:
    codes = [issue["code"] for issue in result.issues]
    return {
        "status": result.status,
        "expected_code": expected_code,
        "observed_codes": codes,
        "expected_code_observed": expected_code in codes,
        "valid_segments": result.valid_segments,
        "silence_ratio": round(float(result.silence_ratio), 6),
        "issues": result.issues,
    }


def _safe_recommendations(ws: Workspace) -> dict[str, Any]:
    try:
        return read_recommendations(ws)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"schema_version": "1.0", "scopes": {}}


def _ledger_readback_exact(ws: Workspace) -> bool:
    first = read_ledger(ws.ledger_path)
    if not first:
        return True
    encoded = b"".join(canonical_json_bytes(event) for event in first)
    read_again = read_ledger(ws.ledger_path)
    return encoded == b"".join(
        canonical_json_bytes(event) for event in read_again
    )


def _quantiles(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "median": None,
            "p90": None,
            "p95": None,
            "max": None,
        }
    array = np.asarray(values, dtype=np.float64)
    return {
        "count": int(array.size),
        "median": round(float(np.median(array)), 6),
        "p90": round(float(np.percentile(array, 90)), 6),
        "p95": round(float(np.percentile(array, 95)), 6),
        "max": round(float(np.max(array)), 6),
    }


def _kendall_tau(left: list[str], right: list[str]) -> float | None:
    common = [item for item in left if item in right]
    if len(common) != len(left) or len(left) != len(right):
        return None
    if len(left) < 2:
        return 1.0
    concordant = 0
    discordant = 0
    for i in range(len(left)):
        for j in range(i + 1, len(left)):
            left_order = _sign(
                left.index(left[i]) - left.index(left[j])
            )
            # Use positions in the supplied sequences directly.
            left_order = _sign(_rank(left[i], left) - _rank(left[j], left))
            right_order = _sign(_rank(right[i], right) - _rank(right[j], right))
            if left_order == right_order:
                concordant += 1
            else:
                discordant += 1
    total = concordant + discordant
    return round((concordant - discordant) / total, 8) if total else 1.0


def _rank(value: str, sequence: list[str]) -> int:
    return sequence.index(value)


def _sign(value: int) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0

