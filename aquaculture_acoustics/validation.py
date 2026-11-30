from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import analyze_dataset
from .audio_io import load_manifest, read_wav, resample_audio, resolve_local_path
from .config import load_config
from .features import extract_features
from .synthetic import load_truth


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _overlap(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))


def _match_events(
    truth_events: list[dict[str, Any]],
    detected_events: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    used: set[str] = set()
    records: list[dict[str, Any]] = []
    matched_detected: set[str] = set()
    matched_truth: set[str] = set()
    for truth in truth_events:
        best = None
        best_overlap = 0.0
        for detected in detected_events:
            if detected["event_id"] in used:
                continue
            overlap = _overlap(
                truth["start_s"],
                truth["end_s"],
                detected["start_s"],
                detected["end_s"],
            )
            shortest = min(
                truth["end_s"] - truth["start_s"],
                detected["end_s"] - detected["start_s"],
            )
            if overlap > 0 and overlap / max(shortest, 1e-9) >= 0.2:
                if overlap > best_overlap:
                    best = detected
                    best_overlap = overlap
        if best is None:
            records.append(
                {
                    "truth_event_id": truth["id"],
                    "detected_event_id": "",
                    "matched": 0,
                    "start_error_s": None,
                    "end_error_s": None,
                    "center_error_s": None,
                    "mean_boundary_error_s": None,
                    "overlap_s": 0.0,
                    "truth_start_s": truth["start_s"],
                    "truth_end_s": truth["end_s"],
                    "detected_start_s": None,
                    "detected_end_s": None,
                    "truth_amplitude": truth.get("amplitude"),
                    "detected_intensity_index": None,
                }
            )
            continue
        used.add(best["event_id"])
        matched_detected.add(best["event_id"])
        matched_truth.add(truth["id"])
        start_error = abs(best["start_s"] - truth["start_s"])
        end_error = abs(best["end_s"] - truth["end_s"])
        truth_center = 0.5 * (truth["start_s"] + truth["end_s"])
        detected_center = 0.5 * (best["start_s"] + best["end_s"])
        records.append(
            {
                "truth_event_id": truth["id"],
                "detected_event_id": best["event_id"],
                "matched": 1,
                "start_error_s": round(start_error, 4),
                "end_error_s": round(end_error, 4),
                "center_error_s": round(abs(detected_center - truth_center), 4),
                "mean_boundary_error_s": round((start_error + end_error) / 2.0, 4),
                "overlap_s": round(best_overlap, 4),
                "truth_start_s": truth["start_s"],
                "truth_end_s": truth["end_s"],
                "detected_start_s": best["start_s"],
                "detected_end_s": best["end_s"],
                "truth_amplitude": truth.get("amplitude"),
                "detected_intensity_index": best["intensity_index"],
            }
        )
    false_positives = [
        event for event in detected_events if event["event_id"] not in matched_detected
    ]
    return records, false_positives, [
        event for event in detected_events if event["event_id"] in matched_detected
    ]


def _separation_metrics(
    base_dir: Path,
    manifest: dict[str, Any],
    truth: dict[str, Any],
    frame_config: dict[str, Any],
    analysis_dir: Path,
    run_report: dict[str, Any],
) -> list[dict[str, Any]]:
    components = manifest.get("truth_components", {})
    feeding_path = components.get("feeding")
    equipment_path = components.get("equipment")
    if not feeding_path or not equipment_path:
        return []
    feeding_audio, feeding_rate = read_wav(resolve_local_path(base_dir, feeding_path))
    equipment_audio, equipment_rate = read_wav(
        resolve_local_path(base_dir, equipment_path)
    )
    sample_rate = int(frame_config["sample_rate"])
    feeding_audio = resample_audio(feeding_audio, feeding_rate, sample_rate)
    equipment_audio = resample_audio(equipment_audio, equipment_rate, sample_rate)
    eval_intervals = truth.get("separation_eval_intervals", truth.get("events", []))
    processed_names = [channel["name"] for channel in run_report["channels"]]
    channel_indices = {
        str(spec.get("name")): int(index)
        for index, spec in enumerate(manifest.get("channels", []))
    }
    records: list[dict[str, Any]] = []
    for name in processed_names:
        index = channel_indices[name]
        if index >= feeding_audio.shape[1] or index >= equipment_audio.shape[1]:
            continue
        target_features = extract_features(
            feeding_audio[:, index], sample_rate, frame_config
        )
        interference_features = extract_features(
            equipment_audio[:, index], sample_rate, frame_config
        )
        with np.load(analysis_dir / "masks" / f"{name}.npz") as mask_data:
            times = mask_data["times"]
            observed_mel = mask_data["observed_mel"]
            equipment_est = mask_data["equipment_mel"]
            target_estimate = mask_data["feed_mel"]
            mask = mask_data["feed_mask"]
        frame_count = min(
            times.size,
            target_features.mel_power.shape[1],
            interference_features.mel_power.shape[1],
            observed_mel.shape[1],
        )
        for interval in eval_intervals:
            frame_mask = (times[:frame_count] >= float(interval["start_s"])) & (
                times[:frame_count] <= float(interval["end_s"])
            )
            if not np.any(frame_mask):
                continue
            target_energy = float(
                np.sum(target_features.mel_power[:, :frame_count][:, frame_mask])
            )
            interference_energy = float(
                np.sum(interference_features.mel_power[:, :frame_count][:, frame_mask])
            )
            equipment_energy = float(np.sum(equipment_est[:, frame_mask]))
            input_total = float(np.sum(observed_mel[:, frame_mask]))
            target_est_energy = float(np.sum(target_estimate[:, frame_mask]))
            eps = max(1e-18, input_total * 1e-12)
            before_snr = 10.0 * np.log10(
                (target_energy + eps) / (interference_energy + eps)
            )
            after_snr = 10.0 * np.log10(
                (target_energy + eps) / (equipment_energy + eps)
            )
            improvement = float(after_snr - before_snr)
            records.append(
                {
                    "channel": name,
                    "segment_id": interval.get(
                        "event_id", f"{interval['start_s']}-{interval['end_s']}"
                    ),
                    "start_s": float(interval["start_s"]),
                    "end_s": float(interval["end_s"]),
                    "frames": int(np.count_nonzero(frame_mask)),
                    "target_energy": target_energy,
                    "interference_energy": interference_energy,
                    "before_snr_db": round(float(before_snr), 4),
                    "after_snr_db": round(float(after_snr), 4),
                    "snr_improvement_db": round(improvement, 4),
                    "estimated_target_energy": target_est_energy,
                    "mean_feed_mask": round(float(np.mean(mask[:, frame_mask])), 4),
                }
            )
    return records


def _safe_correlation(x: list[float], y: list[float]) -> float | None:
    if len(x) < 2 or len(y) < 2:
        return None
    x_array = np.asarray(x, dtype=np.float64)
    y_array = np.asarray(y, dtype=np.float64)
    if np.std(x_array) <= 1e-12 or np.std(y_array) <= 1e-12:
        return None
    return float(np.corrcoef(x_array, y_array)[0, 1])


def validate_dataset(
    dataset_dir: str | Path,
    output_dir: str | Path,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    dataset = Path(dataset_dir).expanduser().resolve()
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    analysis_dir = output / "analysis"
    run_report = analyze_dataset(dataset, analysis_dir, config_path)
    manifest, base_dir = load_manifest(dataset / "manifest.json")
    truth = load_truth(dataset, manifest)
    config = load_config(config_path)
    frame_config = run_report["config"]

    truth_events = truth.get("events", [])
    accepted_events = run_report["accepted_events"]
    review_events = run_report["review_events"]
    match_records, false_positives, matched_events = _match_events(
        truth_events, accepted_events
    )
    matched_count = sum(record["matched"] for record in match_records)
    recall = matched_count / max(1, len(truth_events))
    boundary_errors = [
        float(record["mean_boundary_error_s"])
        for record in match_records
        if record["matched"]
    ]
    mean_boundary_error = (
        float(np.mean(boundary_errors)) if boundary_errors else None
    )
    max_boundary_error = (
        float(np.max(boundary_errors)) if boundary_errors else None
    )

    single_channel_truth = truth.get("single_channel_events", [])
    review_check_records: list[dict[str, Any]] = []
    for artifact in single_channel_truth:
        routed = [
            event
            for event in review_events
            if _overlap(
                event["start_s"],
                event["end_s"],
                artifact["start_s"],
                artifact["end_s"],
            )
            > 0
        ]
        review_check_records.append(
            {
                "event_id": artifact["id"],
                "start_s": artifact["start_s"],
                "end_s": artifact["end_s"],
                "expected_review": True,
                "review_event_ids": [event["event_id"] for event in routed],
                "routed_to_review": bool(routed),
            }
        )
    review_routing_passed = all(
        record["routed_to_review"] for record in review_check_records
    )

    snr_records = _separation_metrics(
        base_dir,
        manifest,
        truth,
        frame_config,
        analysis_dir,
        run_report,
    )
    improvements = [float(record["snr_improvement_db"]) for record in snr_records]
    median_improvement = (
        float(np.median(improvements)) if improvements else None
    )

    matched_truth_amplitudes = [
        float(record["truth_amplitude"])
        for record in match_records
        if record["matched"] and record["truth_amplitude"] is not None
    ]
    matched_intensities = [
        float(record["detected_intensity_index"])
        for record in match_records
        if record["matched"] and record["detected_intensity_index"] is not None
    ]
    intensity_correlation = _safe_correlation(
        matched_truth_amplitudes, matched_intensities
    )
    intensity_order = None
    if len(matched_truth_amplitudes) >= 2 and len(matched_intensities) >= 2:
        truth_order = np.argsort(matched_truth_amplitudes)
        detected_order = np.argsort(matched_intensities)
        intensity_order = bool(np.array_equal(truth_order, detected_order))

    acceptance = {
        "min_recall": 0.75,
        "max_mean_boundary_error_s": 0.75,
        "min_median_snr_improvement_db": 1.0,
        "require_single_channel_review": True,
    }
    checks = [
        {
            "name": "event_recall",
            "passed": recall >= acceptance["min_recall"],
            "value": round(recall, 4),
            "requirement": f">= {acceptance['min_recall']}",
        },
        {
            "name": "mean_boundary_error_s",
            "passed": (
                mean_boundary_error is not None
                and mean_boundary_error <= acceptance["max_mean_boundary_error_s"]
            ),
            "value": (
                round(mean_boundary_error, 4)
                if mean_boundary_error is not None
                else None
            ),
            "requirement": f"<= {acceptance['max_mean_boundary_error_s']}",
        },
        {
            "name": "median_snr_improvement_db",
            "passed": (
                median_improvement is not None
                and median_improvement
                >= acceptance["min_median_snr_improvement_db"]
            ),
            "value": (
                round(median_improvement, 4)
                if median_improvement is not None
                else None
            ),
            "requirement": f">= {acceptance['min_median_snr_improvement_db']}",
        },
        {
            "name": "single_channel_routed_to_review",
            "passed": review_routing_passed,
            "value": review_routing_passed,
            "requirement": "true",
        },
    ]
    passed = all(check["passed"] for check in checks)
    report = {
        "status": "passed" if passed else "failed",
        "dataset_id": manifest.get("dataset_id", dataset.name),
        "dataset_dir": str(dataset),
        "analysis_dir": str(analysis_dir),
        "truth_event_count": len(truth_events),
        "matched_truth_event_count": matched_count,
        "recall": round(recall, 4),
        "mean_boundary_error_s": (
            round(mean_boundary_error, 4)
            if mean_boundary_error is not None
            else None
        ),
        "max_boundary_error_s": (
            round(max_boundary_error, 4) if max_boundary_error is not None else None
        ),
        "false_positive_count": len(false_positives),
        "false_positive_event_ids": [
            event["event_id"] for event in false_positives
        ],
        "review_required_count": len(review_events),
        "single_channel_review_checks": review_check_records,
        "separation": {
            "record_count": len(snr_records),
            "median_snr_improvement_db": (
                round(median_improvement, 4)
                if median_improvement is not None
                else None
            ),
            "mean_before_snr_db": (
                round(float(np.mean([record["before_snr_db"] for record in snr_records])), 4)
                if snr_records
                else None
            ),
            "mean_after_snr_db": (
                round(float(np.mean([record["after_snr_db"] for record in snr_records])), 4)
                if snr_records
                else None
            ),
        },
        "intensity_trend": {
            "truth_amplitudes": matched_truth_amplitudes,
            "detected_intensities": matched_intensities,
            "pearson_r": (
                round(intensity_correlation, 4)
                if intensity_correlation is not None
                else None
            ),
            "order_preserved": intensity_order,
        },
        "acceptance": acceptance,
        "checks": checks,
        "event_matches": match_records,
        "separation_records": snr_records,
        "analysis_run_report": str(analysis_dir / "run_report.json"),
    }
    _json_dump(output / "validation_report.json", report)
    _write_validation_csv(output / "validation_records.csv", report)
    return report


def _write_validation_csv(path: Path, report: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "record_type",
                "item_id",
                "channel",
                "start_s",
                "end_s",
                "matched",
                "mean_boundary_error_s",
                "before_snr_db",
                "after_snr_db",
                "snr_improvement_db",
                "detail",
            ]
        )
        for record in report["event_matches"]:
            writer.writerow(
                [
                    "event_match",
                    record["truth_event_id"],
                    "",
                    record["truth_start_s"],
                    record["truth_end_s"],
                    record["matched"],
                    record["mean_boundary_error_s"],
                    "",
                    "",
                    "",
                    f"detected={record['detected_event_id'] or 'MISS'}",
                ]
            )
        for record in report["separation_records"]:
            writer.writerow(
                [
                    "separation_snr",
                    record["segment_id"],
                    record["channel"],
                    record["start_s"],
                    record["end_s"],
                    "",
                    "",
                    record["before_snr_db"],
                    record["after_snr_db"],
                    record["snr_improvement_db"],
                    f"frames={record['frames']}",
                ]
            )
        for record in report["single_channel_review_checks"]:
            writer.writerow(
                [
                    "review_routing",
                    record["event_id"],
                    "",
                    record["start_s"],
                    record["end_s"],
                    "",
                    "",
                    "",
                    "",
                    "",
                    (
                        "routed_to_review="
                        + str(record["routed_to_review"]).lower()
                        + "; review="
                        + ";".join(record["review_event_ids"])
                    ),
                ]
            )
