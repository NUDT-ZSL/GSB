"""End-to-end repair pipeline and artifact generation."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .audio_ops import (
    detect_gaps,
    detect_pops,
    fill_all_gaps,
    match_gap_intervals,
    match_points,
    residual_gap_list,
)
from .config import load_config
from .flicker import (
    apply_notch_filter,
    deviation_sources,
    estimate_flicker,
    shot_residual_table,
)
from .generator import load_generated_sample
from .io_utils import ensure_dir, sha256_file, write_json, write_npy, write_wav
from .mapping import av_clock_report, build_frame_map, derive_truth_views


def _public_estimate(estimate: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "period_frames",
        "amplitude",
        "phase_rad",
        "frequency_cycles_per_frame",
        "fft_peak_bin",
        "fft_peak_hz_equiv",
        "frequency_confidence",
        "spectral_snr_db",
        "explained_variance",
        "fit_residual_rms",
        "interpolated_frames",
    )
    return {key: estimate[key] for key in keys}


def _assign_gap_truth_ids(
    detected: list[dict[str, Any]],
    match: dict[str, Any],
) -> None:
    truth_by_detected = {
        item["detected_id"]: item["truth_id"] for item in match["matched"]
    }
    for gap in detected:
        gap["gap_id"] = truth_by_detected.get(
            str(gap["detected_gap_id"]), str(gap["detected_gap_id"])
        )
        gap["matched_truth_id"] = truth_by_detected.get(str(gap["detected_gap_id"]))


def _assign_pop_truth_ids(
    detected: list[dict[str, Any]],
    match: dict[str, Any],
) -> None:
    truth_by_detected = {
        item["detected_id"]: item["truth_id"] for item in match["matched"]
    }
    for pop in detected:
        pop["pop_id"] = truth_by_detected.get(
            str(pop["detected_pop_id"]), str(pop["detected_pop_id"])
        )
        pop["matched_truth_id"] = truth_by_detected.get(str(pop["detected_pop_id"]))


def _frame_equal(
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> bool:
    if int(expected["frame"]) != int(actual["frame"]):
        return False
    if int(expected["start_sample"]) != int(actual["start_sample"]):
        return False
    if int(expected["end_sample"]) != int(actual["end_sample"]):
        return False
    if list(expected["gap_ids"]) != list(actual["gap_ids"]):
        return False
    expected_pops = [
        (str(item["pop_id"]), int(item["sample"]), int(item["offset_in_frame"]))
        for item in expected["pops"]
    ]
    actual_pops = [
        (str(item["pop_id"]), int(item["sample"]), int(item["offset_in_frame"]))
        for item in actual["pops"]
    ]
    return expected_pops == actual_pops


def _compare_frame_maps(
    expected_rows: list[dict[str, Any]],
    actual_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    limit = min(len(expected_rows), len(actual_rows))
    for index in range(limit):
        if not _frame_equal(expected_rows[index], actual_rows[index]):
            mismatches.append(
                {
                    "frame": int(expected_rows[index]["frame"]),
                    "expected": expected_rows[index],
                    "actual": actual_rows[index],
                }
            )
            if len(mismatches) >= 20:
                break
    if len(expected_rows) != len(actual_rows):
        mismatches.append(
            {
                "frame": None,
                "error": "frame_count_mismatch",
                "expected_count": len(expected_rows),
                "actual_count": len(actual_rows),
            }
        )
    matched = sum(
        1 for index in range(limit) if _frame_equal(expected_rows[index], actual_rows[index])
    )
    return {
        "all_pass": bool(not mismatches),
        "matched_frame_count": int(matched),
        "expected_frame_count": len(expected_rows),
        "actual_frame_count": len(actual_rows),
        "first_mismatch_frame": (
            None if not mismatches else mismatches[0].get("frame")
        ),
        "mismatches": mismatches,
    }


def _shot_id_for_frame(frame: int, shots: list[dict[str, Any]]) -> str:
    for shot in shots:
        if int(shot["start_frame"]) <= frame <= int(shot["end_frame"]):
            return str(shot["shot_id"])
    return "UNKNOWN"


def _write_flicker_csv(
    path: Path,
    rows: list[dict[str, Any]],
) -> None:
    ensure_dir(path.parent)
    columns = [
        "frame",
        "shot_id",
        "original_brightness",
        "corrected_brightness",
        "correction_amount",
        "residual_before",
        "residual_after",
        "field_parity",
        "damage_flagged",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            output_row = dict(row)
            output_row["field_parity"] = (
                "" if row["field_parity"] is None else str(int(row["field_parity"]))
            )
            output_row["damage_flagged"] = str(bool(row["damage_flagged"])).lower()
            for key in (
                "original_brightness",
                "corrected_brightness",
                "correction_amount",
                "residual_before",
                "residual_after",
            ):
                output_row[key] = f"{float(row[key]):.10f}"
            writer.writerow(output_row)


def _write_frame_map_csv(
    path: Path,
    rows: list[dict[str, Any]],
    flicker_rows: list[dict[str, Any]],
    shot_reports: list[dict[str, Any]],
) -> None:
    ensure_dir(path.parent)
    columns = [
        "frame",
        "time_seconds",
        "shot_id",
        "start_sample",
        "end_sample",
        "last_sample",
        "gap_ids",
        "pop_ids",
        "pop_samples",
        "residual_before",
        "residual_after",
        "flicker_correction_amount",
    ]
    shots = [
        {
            "shot_id": shot["shot_id"],
            "start_frame": shot["start_frame"],
            "end_frame": shot["end_frame"],
        }
        for shot in shot_reports
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        fps = float(shot_reports[0]["fps"]) if shot_reports else 24.0
        for row, flicker_row in zip(rows, flicker_rows):
            writer.writerow(
                {
                    "frame": int(row["frame"]),
                    "time_seconds": f"{float(row['frame']) / fps:.10f}",
                    "shot_id": _shot_id_for_frame(int(row["frame"]), shots),
                    "start_sample": int(row["start_sample"]),
                    "end_sample": int(row["end_sample"]),
                    "last_sample": int(row["last_sample"]),
                    "gap_ids": ";".join(row["gap_ids"]),
                    "pop_ids": ";".join(item["pop_id"] for item in row["pops"]),
                    "pop_samples": ";".join(str(item["sample"]) for item in row["pops"]),
                    "residual_before": f"{float(flicker_row['residual_before']):.10f}",
                    "residual_after": f"{float(flicker_row['residual_after']):.10f}",
                    "flicker_correction_amount": f"{float(flicker_row['correction_amount']):.10f}",
                }
            )


def _build_merged_frame_rows(
    frame_map: list[dict[str, Any]],
    flicker_rows: list[dict[str, Any]],
    fills: list[dict[str, Any]],
    shot_reports: list[dict[str, Any]],
    fps: float,
) -> list[dict[str, Any]]:
    fill_by_id = {str(item["gap_id"]): item for item in fills}
    shots = [
        {
            "shot_id": shot["shot_id"],
            "start_frame": shot["start_frame"],
            "end_frame": shot["end_frame"],
        }
        for shot in shot_reports
    ]
    merged: list[dict[str, Any]] = []
    for frame_row, flicker_row in zip(frame_map, flicker_rows):
        frame = int(frame_row["frame"])
        gap_details = []
        for gap_id in frame_row["gap_ids"]:
            result = fill_by_id.get(str(gap_id))
            if result is None:
                continue
            gap_details.append(
                {
                    "gap_id": str(gap_id),
                    "start_sample": int(result["start_sample"]),
                    "end_sample": int(result["end_sample"]),
                    "status": str(result["status"]),
                    "reason": result["reason"],
                    "anchor_sample": result["anchor_sample"],
                    "anchor_pop_id": result["anchor_pop_id"],
                    "correlation_score": result["correlation_score"],
                    "gain": float(result["gain"]),
                    "residual_spans": result["residual_spans"],
                }
            )
        merged.append(
            {
                "frame": frame,
                "time_seconds": float(frame / fps),
                "shot_id": _shot_id_for_frame(frame, shots),
                "sample_span": {
                    "start": int(frame_row["start_sample"]),
                    "end": int(frame_row["end_sample"]),
                    "last": int(frame_row["last_sample"]),
                },
                "gaps": gap_details,
                "pops": frame_row["pops"],
                "flicker": {
                    "original_brightness": float(flicker_row["original_brightness"]),
                    "corrected_brightness": float(flicker_row["corrected_brightness"]),
                    "correction_amount": float(flicker_row["correction_amount"]),
                    "residual_before": float(flicker_row["residual_before"]),
                    "residual_after": float(flicker_row["residual_after"]),
                },
            }
        )
    return merged


def _fill_reconciliation(
    truth_gaps: list[dict[str, Any]],
    fill_results: list[dict[str, Any]],
    anchor_tolerance: int,
) -> dict[str, Any]:
    result_by_id = {str(item["gap_id"]): item for item in fill_results}
    checks: list[dict[str, Any]] = []
    all_pass = True
    for truth_gap in truth_gaps:
        gap_id = str(truth_gap["gap_id"])
        result = result_by_id.get(gap_id)
        expected_fillable = bool(truth_gap["injected_fillable"])
        if result is None:
            record = {
                "gap_id": gap_id,
                "expected_fillable": expected_fillable,
                "status": "MISSING_RESULT",
                "pass": False,
            }
            all_pass = False
            checks.append(record)
            continue
        status = str(result["status"])
        if expected_fillable:
            expected_anchor = truth_gap.get("expected_anchor_sample")
            anchor_ok = (
                expected_anchor is not None
                and result["anchor_sample"] is not None
                and abs(int(result["anchor_sample"]) - int(expected_anchor))
                <= int(anchor_tolerance)
            )
            passed = bool(status == "filled" and anchor_ok)
            record = {
                "gap_id": gap_id,
                "expected_fillable": True,
                "status": status,
                "expected_anchor_sample": expected_anchor,
                "detected_anchor_sample": result["anchor_sample"],
                "anchor_error": (
                    None
                    if expected_anchor is None or result["anchor_sample"] is None
                    else abs(int(result["anchor_sample"]) - int(expected_anchor))
                ),
                "pass": passed,
            }
        else:
            passed = bool(status == "unfillable" and result["residual_spans"])
            record = {
                "gap_id": gap_id,
                "expected_fillable": False,
                "status": status,
                "reason": result["reason"],
                "residual_spans": result["residual_spans"],
                "pass": passed,
            }
        all_pass = all_pass and record["pass"]
        checks.append(record)
    return {"all_pass": bool(all_pass), "checks": checks}


def run_pipeline(
    data_dir: Path | str,
    output_dir: Path | str,
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run the complete deterministic repair pipeline."""

    data_dir = Path(data_dir)
    output_dir = ensure_dir(output_dir)
    sample = load_generated_sample(data_dir)
    truth = sample["truth"]
    brightness = np.asarray(sample["brightness"], dtype=np.float64)
    damage = np.asarray(sample["damage_flags"], dtype=bool)
    pcm = np.asarray(sample["pcm"], dtype=np.int16)
    sample_rate = int(sample["sample_rate"])
    config = load_config(config_path) if config_path is not None else load_config()
    processing = config["processing"]
    tolerances = config["tolerances"]
    fps = float(truth["fps"])

    corrected_brightness = brightness.copy()
    flicker_rows: list[dict[str, Any]] = []
    shot_reports: list[dict[str, Any]] = []
    for shot in truth["shots"]:
        start = int(shot["start_frame"])
        end = int(shot["end_frame"]) + 1
        y = brightness[start:end]
        dmg = damage[start:end]
        estimate = estimate_flicker(y, dmg, config)
        corrected, notch = apply_notch_filter(
            y, dmg, float(estimate["period_frames"]), config
        )
        corrected_brightness[start:end] = corrected
        rows = shot_residual_table(
            str(shot["shot_id"]),
            start,
            y,
            corrected,
            estimate,
            dmg,
            np.asarray(sample["field_parity"], dtype=np.int8)[start:end],
        )
        flicker_rows.extend(rows)

        true_period = float(shot["period_frames"])
        true_amplitude = float(shot["amplitude"])
        period_error = abs(float(estimate["period_frames"]) - true_period)
        amplitude_error = abs(float(estimate["amplitude"]) - true_amplitude)
        amplitude_rel_error = amplitude_error / max(true_amplitude, 1e-12)
        period_ok = bool(period_error <= float(tolerances["period_frames"]))
        amplitude_ok = bool(
            amplitude_error <= float(tolerances["amplitude_abs"])
            and amplitude_rel_error <= float(tolerances["amplitude_rel"])
        )
        damage_ratio = float(np.mean(dmg)) if dmg.size else 0.0
        sources = deviation_sources(
            estimate,
            int(y.size),
            true_period,
            damage_ratio,
            period_ok,
            amplitude_ok,
        )
        before_values = np.asarray(
            [row["residual_before"] for row in rows], dtype=np.float64
        )
        before_rms = (
            float(np.sqrt(np.mean(before_values**2))) if before_values.size else 0.0
        )
        after_values = np.asarray([row["residual_after"] for row in rows], dtype=np.float64)
        after_rms = float(np.sqrt(np.mean(after_values**2))) if after_values.size else 0.0
        reduction_db = float(
            20.0 * np.log10(max(float(estimate["amplitude"]), 1e-15) / max(float(notch["residual_amplitude_after"]), 1e-15))
        )
        delivery_ok = bool(
            float(notch["residual_amplitude_after"])
            <= float(tolerances["max_delivery_flicker_residual"])
        )
        pure_sine_ok = True
        if bool(shot["pure_sine"]):
            pure_sine_ok = bool(
                float(notch["residual_amplitude_after"])
                <= float(tolerances["pure_sine_residual_amplitude"])
            )
        public_estimate = _public_estimate(estimate)
        shot_reports.append(
            {
                "shot_id": str(shot["shot_id"]),
                "start_frame": start,
                "end_frame": int(shot["end_frame"]),
                "frame_count": int(shot["frame_count"]),
                "fps": fps,
                "true_period_frames": true_period,
                "estimated_period_frames": float(estimate["period_frames"]),
                "period_error_frames": float(period_error),
                "period_tolerance_frames": float(tolerances["period_frames"]),
                "true_amplitude": true_amplitude,
                "estimated_amplitude": float(estimate["amplitude"]),
                "amplitude_error": float(amplitude_error),
                "amplitude_relative_error": float(amplitude_rel_error),
                "amplitude_tolerances": {
                    "absolute": float(tolerances["amplitude_abs"]),
                    "relative": float(tolerances["amplitude_rel"]),
                },
                "frequency_confidence": float(estimate["frequency_confidence"]),
                "spectral_snr_db": float(estimate["spectral_snr_db"]),
                "explained_variance": float(estimate["explained_variance"]),
                "damage_ratio": damage_ratio,
                "interpolated_damage_frames": int(np.sum(dmg)),
                "before_flicker_amplitude": float(estimate["amplitude"]),
                "after_flicker_amplitude": float(notch["residual_amplitude_after"]),
                "before_residual_rms": before_rms,
                "after_residual_rms": after_rms,
                "attenuation_db": reduction_db,
                "notch_filter": {key: value for key, value in notch.items() if key != "residual_amplitude_after"},
                "notch_filter_applied": True,
                "delivery_residual_threshold": float(tolerances["max_delivery_flicker_residual"]),
                "delivery_residual_pass": delivery_ok,
                "pure_sine": bool(shot["pure_sine"]),
                "pure_sine_residual_threshold": float(tolerances["pure_sine_residual_amplitude"]),
                "pure_sine_suppression_pass": pure_sine_ok,
                "period_check_pass": period_ok,
                "amplitude_check_pass": amplitude_ok,
                "status": (
                    "PASS"
                    if period_ok and amplitude_ok and delivery_ok and pure_sine_ok
                    else "FAIL"
                ),
                "deviation_sources": sources,
                "estimate": public_estimate,
            }
        )

    write_npy(output_dir / "flicker_corrected.npy", corrected_brightness)
    _write_flicker_csv(output_dir / "flicker_frames.csv", flicker_rows)

    pcm_float = pcm.astype(np.float64) / 32767.0
    detected_gaps = detect_gaps(pcm, processing)
    detected_pops = detect_pops(pcm, processing)
    gap_match = match_gap_intervals(
        detected_gaps, truth["gaps"], int(tolerances["audio_sample"])
    )
    pop_match = match_points(
        detected_pops,
        truth["pops"],
        detected_key="sample",
        truth_key="sample",
        detected_id_key="detected_pop_id",
        truth_id_key="pop_id",
        tolerance=int(tolerances["audio_sample"]),
    )
    _assign_gap_truth_ids(detected_gaps, gap_match)
    _assign_pop_truth_ids(detected_pops, pop_match)

    filled, fill_results = fill_all_gaps(
        pcm_float,
        detected_gaps,
        detected_pops,
        processing,
    )
    filled_pcm = np.clip(np.rint(filled * 32767.0), -32768, 32767).astype("<i2")
    filled_wav_path = output_dir / "soundtrack_filled.wav"
    write_wav(filled_wav_path, filled_pcm, sample_rate)

    candidate_dir = ensure_dir(output_dir / "fill_candidates")
    for result in fill_results:
        write_npy(candidate_dir / f"{result['gap_id']}.npy", np.asarray(result["replacement"]))

    filled_pops = detect_pops(filled_pcm, processing)
    post_fill_pop_match = match_points(
        filled_pops,
        truth["pops"],
        detected_key="sample",
        truth_key="sample",
        detected_id_key="detected_pop_id",
        truth_id_key="pop_id",
        tolerance=int(tolerances["audio_sample"]),
    )
    transient_shift = 0
    if post_fill_pop_match["matched"]:
        transient_shift = int(post_fill_pop_match["max_error"])
    fill_reconciliation = _fill_reconciliation(
        truth["gaps"], fill_results, int(tolerances["anchor_sample"])
    )
    residual_gaps = residual_gap_list(fill_results)
    injected_unfillable_ids = sorted(
        str(gap["gap_id"]) for gap in truth["gaps"] if not bool(gap["injected_fillable"])
    )
    detected_unfillable_ids = sorted(
        str(result["gap_id"]) for result in fill_results if result["status"] == "unfillable"
    )
    audio_report = {
        "sample_rate": sample_rate,
        "pcm_sample_count": int(pcm.size),
        "silence_threshold_counts": int(processing["silence_abs_threshold_counts"]),
        "pop_threshold_counts": int(processing["pop_threshold_counts"]),
        "gaps_detected": detected_gaps,
        "gap_match": gap_match,
        "pops_detected": detected_pops,
        "pop_match": pop_match,
        "fill_results": [
            {key: value for key, value in result.items() if key != "replacement"}
            for result in fill_results
        ],
        "fill_reconciliation": fill_reconciliation,
        "residual_gaps": residual_gaps,
        "injected_unfillable_gap_ids": injected_unfillable_ids,
        "detected_unfillable_gap_ids": detected_unfillable_ids,
        "injected_unfillable_all_detected": bool(
            set(injected_unfillable_ids) <= set(detected_unfillable_ids)
        ),
        "post_fill_pop_match": post_fill_pop_match,
        "transient_max_shift_samples": int(transient_shift),
        "transient_no_drift_pass": bool(
            post_fill_pop_match["all_pass"] and transient_shift <= int(tolerances["audio_sample"])
        ),
        "transient_truth_count": len(truth["pops"]),
        "filled_pcm_sha256": sha256_file(filled_wav_path),
    }

    frame_map = build_frame_map(
        int(truth["frame_count"]),
        sample_rate,
        fps,
        detected_gaps,
        detected_pops,
    )
    frame_map_compare = _compare_frame_maps(truth["frame_map"], frame_map)
    actual_gap_frames, actual_pop_frames = derive_truth_views(frame_map, detected_gaps)
    gap_frame_compare = {
        gap_id: {
            "truth_frames": truth["gap_frame_spans"].get(gap_id, []),
            "detected_frames": actual_gap_frames.get(gap_id, []),
            "pass": truth["gap_frame_spans"].get(gap_id, []) == actual_gap_frames.get(gap_id, []),
        }
        for gap_id in truth["gap_frame_spans"]
    }
    pop_frame_compare = {
        pop_id: {
            "truth_frame": truth["pop_frames"].get(pop_id),
            "detected_frame": actual_pop_frames.get(pop_id),
            "pass": truth["pop_frames"].get(pop_id) == actual_pop_frames.get(pop_id),
        }
        for pop_id in truth["pop_frames"]
    }
    clock = av_clock_report(frame_map, sample_rate, fps, int(pcm.size))
    audio_clock_truth = truth["audio_clock"]
    av_sync = {
        "clock": clock,
        "truth": audio_clock_truth,
        "same_time_base": bool(
            clock["same_time_base"]
            and abs(
                float(clock["samples_per_frame"]) - float(audio_clock_truth["samples_per_frame"])
            )
            <= 1e-12
            and int(clock["audio_end_vs_picture_end_error_samples"]) == 0
        ),
        "frame_gap_check_pass": all(item["pass"] for item in gap_frame_compare.values()),
        "frame_pop_check_pass": all(item["pass"] for item in pop_frame_compare.values()),
    }
    frame_report = {
        "frame_map": frame_map,
        "compare_truth": frame_map_compare,
        "gap_frame_spans": actual_gap_frames,
        "gap_frame_compare": gap_frame_compare,
        "pop_frames": actual_pop_frames,
        "pop_frame_compare": pop_frame_compare,
        "av_sync": av_sync,
    }
    _write_frame_map_csv(
        output_dir / "frame_map.csv", frame_map, flicker_rows, shot_reports
    )
    write_json(output_dir / "frame_map.json", frame_report)

    merged_frames = _build_merged_frame_rows(
        frame_map, flicker_rows, fill_results, shot_reports, fps
    )
    merged_diagnostic = {
        "schema_version": "1.0",
        "frame_count": int(truth["frame_count"]),
        "fps": fps,
        "sample_rate": sample_rate,
        "samples_per_frame": float(sample_rate) / fps,
        "timeline_unit": "frame",
        "frames": merged_frames,
        "audio_residual_gaps": residual_gaps,
    }
    write_json(output_dir / "merged_diagnostic.json", merged_diagnostic)

    write_json(
        output_dir / "flicker_report.json",
        {
            "shots": shot_reports,
            "all_period_checks_pass": all(item["period_check_pass"] for item in shot_reports),
            "all_amplitude_checks_pass": all(item["amplitude_check_pass"] for item in shot_reports),
            "all_pure_sine_checks_pass": all(
                item["pure_sine_suppression_pass"] for item in shot_reports
            ),
            "all_delivery_residual_checks_pass": all(
                item["delivery_residual_pass"] for item in shot_reports
            ),
            "corrected_brightness_npy": "flicker_corrected.npy",
            "per_frame_csv": "flicker_frames.csv",
        },
    )
    write_json(output_dir / "audio_report.json", audio_report)

    report = {
        "schema_version": "1.0",
        "meta": {
            "seed": int(truth["seed"]),
            "fps": fps,
            "sample_rate": sample_rate,
            "samples_per_frame": float(sample_rate) / fps,
            "frame_count": int(truth["frame_count"]),
            "pcm_sample_count": int(pcm.size),
            "data_dir": str(data_dir),
            "output_dir": str(output_dir),
        },
        "flicker": {
            "shots": shot_reports,
            "all_period_checks_pass": all(item["period_check_pass"] for item in shot_reports),
            "all_amplitude_checks_pass": all(item["amplitude_check_pass"] for item in shot_reports),
            "all_pure_sine_checks_pass": all(
                item["pure_sine_suppression_pass"] for item in shot_reports
            ),
            "all_delivery_residual_checks_pass": all(
                item["delivery_residual_pass"] for item in shot_reports
            ),
        },
        "audio": audio_report,
        "frame_map": {
            key: value for key, value in frame_report.items() if key != "frame_map"
        },
        "merged_diagnostic": "merged_diagnostic.json",
        "artifacts": {
            "flicker_corrected": "flicker_corrected.npy",
            "flicker_frames": "flicker_frames.csv",
            "soundtrack_filled": "soundtrack_filled.wav",
            "fill_candidates_dir": "fill_candidates",
            "frame_map_json": "frame_map.json",
            "frame_map_csv": "frame_map.csv",
            "diagnostic_timeline": "diagnostic_timeline.svg",
        },
    }
    write_json(output_dir / "report.json", report)

    return {
        "config": config,
        "truth": truth,
        "sample": sample,
        "corrected_brightness": corrected_brightness,
        "flicker_rows": flicker_rows,
        "shot_reports": shot_reports,
        "fill_results": fill_results,
        "frame_map": frame_map,
        "merged_frames": merged_frames,
        "report": report,
        "output_dir": output_dir,
        "data_dir": data_dir,
        "pcm_float": pcm_float,
        "filled_audio": filled,
        "detected_gaps": detected_gaps,
        "detected_pops": detected_pops,
    }

