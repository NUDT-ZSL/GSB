"""End-to-end analysis orchestration and report generation."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np

from .allocation import allocate_and_quantize
from .bands import CriticalBand, band_for_frequency, build_critical_bands
from .distortion import evaluate_distortion
from .json_utils import write_csv, write_json
from .masking import MaskingModelConfig, compute_masking
from .reference import compare_masking, reference_masking
from .snapshots import build_snapshot
from .transforms import (
    forward_transform,
    frame_signal,
    get_transform_metadata,
    inverse_transform,
    one_sided_power,
)


def _event_bounds(event: dict[str, Any], sample_rate: int) -> tuple[int, int]:
    start = int(round(float(event["start_seconds"]) * sample_rate))
    end = int(
        round(float(event.get("end_seconds", event["start_seconds"])) * sample_rate)
    )
    return start, end


def _validation_checks(
    experiment: dict[str, Any],
    candidate: dict[str, Any],
    mask: dict[str, np.ndarray],
    bands: list[CriticalBand],
    sample_count: int,
) -> list[dict[str, Any]]:
    sample_rate = int(experiment["sample_rate_hz"])
    frame_length = int(candidate["frame_length"])
    frame_count = mask["total_threshold_db_spl"].shape[0]
    checks: list[dict[str, Any]] = []

    for event in experiment["events"]:
        if event["kind"] != "pure_tone":
            continue
        start, end = _event_bounds(event, sample_rate)
        first_frame = int(math.ceil(start / frame_length))
        last_frame = int(math.floor(end / frame_length)) - 1
        if last_frame < first_frame:
            continue
        frame = (first_frame + last_frame) // 2
        nominal_band = band_for_frequency(float(event["frequency_hz"]), bands)
        band = nominal_band
        fallback_detail = ""
        if band.bin_count == 0:
            candidates = [
                candidate_band
                for candidate_band in bands[
                    max(0, band.index - 3) : min(len(bands), band.index + 4)
                ]
                if candidate_band.bin_count > 0
            ]
            if candidates:
                band = max(
                    candidates,
                    key=lambda candidate_band: float(
                        mask["band_energy_db_spl"][frame, candidate_band.index]
                    ),
                )
                fallback_detail = (
                    f"nominal band {nominal_band.index} is empty at this frame "
                    f"length; checked nearest occupied energy band {band.index}"
                )
        threshold = float(mask["total_threshold_db_spl"][frame, band.index])
        previous = (
            float(mask["total_threshold_db_spl"][frame, band.index - 1])
            if band.index > 0
            else float("-inf")
        )
        following = (
            float(mask["total_threshold_db_spl"][frame, band.index + 1])
            if band.index + 1 < len(bands)
            else float("-inf")
        )
        passed = threshold > previous and threshold > following
        checks.append(
            {
                "check_id": f"pure_tone_local_max_{event['id']}",
                "kind": "pure_tone_local_max",
                "event_id": event["id"],
                "frequency_hz": float(event["frequency_hz"]),
                "frame": frame,
                "frame_start_sample": frame * frame_length,
                "band": band.index,
                "band_label": band.label,
                "nominal_band": nominal_band.index,
                "previous_band_threshold_db_spl": previous,
                "tone_band_threshold_db_spl": threshold,
                "next_band_threshold_db_spl": following,
                "passed": bool(passed),
                "detail": "tone band threshold is higher than both adjacent bands",
                "fallback": fallback_detail,
            }
        )

    noise_events = [event for event in experiment["events"] if event["kind"] == "broadband_noise"]
    other_events = [
        event
        for event in experiment["events"]
        if event["kind"] in {"pure_tone", "short_pulse"}
    ]
    if noise_events:
        noise_event = noise_events[0]
        noise_start, noise_end = _event_bounds(noise_event, sample_rate)
        chosen_frame = None
        for frame in range(frame_count):
            frame_start = frame * frame_length
            frame_end = min(frame_start + frame_length, sample_count)
            if frame_start < noise_start or frame_end > noise_end:
                continue
            overlaps_other = False
            for event in other_events:
                event_start, event_end = _event_bounds(event, sample_rate)
                if event_start < frame_end and event_end > frame_start:
                    overlaps_other = True
                    break
            if not overlaps_other:
                chosen_frame = frame
                break
        if chosen_frame is None:
            chosen_frame = 0
        absolute = mask["absolute_threshold_db_spl"][chosen_frame]
        threshold = mask["total_threshold_db_spl"][chosen_frame]
        nonempty = np.asarray([band.bin_count > 0 for band in bands], dtype=bool)
        min_excess = float(experiment["model"]["active_band_min_excess_db"])
        active = (threshold > absolute + min_excess) & nonempty
        required = max(3, int(math.ceil(int(nonempty.sum()) / 2)))
        passed = int(active.sum()) >= required
        checks.append(
            {
                "check_id": f"broadband_noise_mask_floor_{noise_event['id']}",
                "kind": "broadband_noise_mask_floor",
                "event_id": noise_event["id"],
                "frame": chosen_frame,
                "frame_start_sample": chosen_frame * frame_length,
                "active_band_count": int(active.sum()),
                "nonempty_band_count": int(nonempty.sum()),
                "required_active_band_count": required,
                "passed": bool(passed),
                "detail": "noise-only frame raises thresholds above the quiet threshold",
            }
        )

    for event in experiment["events"]:
        if event["kind"] != "short_pulse":
            continue
        start, _ = _event_bounds(event, sample_rate)
        pulse_frame = min(start // frame_length, frame_count - 1)
        check_frames = list(range(pulse_frame + 1, min(pulse_frame + 5, frame_count)))
        if not check_frames:
            checks.append(
                {
                    "check_id": f"temporal_decay_{event['id']}",
                    "kind": "temporal_decay",
                    "event_id": event["id"],
                    "pulse_frame": pulse_frame,
                    "passed": False,
                    "detail": "no post-pulse frames available",
                }
            )
            continue
        row = mask["temporal_mask_db_spl"][pulse_frame + 1]
        band = int(np.argmax(row))
        values = [
            float(mask["temporal_mask_db_spl"][frame, band]) for frame in check_frames
        ]
        tolerance = float(experiment["model"]["temporal_decay_tolerance_db"])
        decreasing = all(
            values[index + 1] <= values[index] + tolerance
            for index in range(len(values) - 1)
        )
        checks.append(
            {
                "check_id": f"temporal_decay_{event['id']}",
                "kind": "temporal_decay",
                "event_id": event["id"],
                "pulse_frame": pulse_frame,
                "checked_frames": check_frames,
                "band": band,
                "band_label": bands[band].label,
                "temporal_mask_db_spl_sequence": values,
                "tolerance_db": tolerance,
                "passed": bool(decreasing),
                "detail": "post-pulse temporal mask is non-increasing for checked frames",
            }
        )

    return checks


def run_candidate(
    experiment: dict[str, Any],
    candidate: dict[str, Any],
    samples: np.ndarray,
    sample_metadata: dict[str, Any],
    model: MaskingModelConfig,
) -> dict[str, Any]:
    """Run the complete in-memory analysis for one candidate."""

    sample_rate = int(experiment["sample_rate_hz"])
    frame_length = int(candidate["frame_length"])
    transform_name = str(candidate["transform"])
    transform_metadata = get_transform_metadata(transform_name).as_dict()
    frames = frame_signal(samples, frame_length)
    frame_count = frames.shape[0]
    frame_start_sample = np.arange(frame_count, dtype=np.int64) * frame_length
    valid_samples = np.minimum(
        frame_length, int(samples.size) - frame_start_sample
    ).clip(min=0)

    real = np.zeros_like(frames, dtype=np.int64)
    imag = np.zeros_like(frames, dtype=np.int64)
    for frame in range(frame_count):
        real[frame], imag[frame] = forward_transform(frames[frame], transform_name)
    repeated_real, repeated_imag = forward_transform(frames[0], transform_name)
    repeatable = bool(
        np.array_equal(repeated_real, real[0])
        and np.array_equal(repeated_imag, imag[0])
    )
    reconstructed = np.zeros_like(frames, dtype=np.int64)
    for frame in range(frame_count):
        reconstructed[frame] = inverse_transform(
            real[frame], imag[frame], transform_name
        )
    roundtrip_max_abs_error = int(
        np.max(np.abs(reconstructed - frames)) if frames.size else 0
    )
    coefficient_hash = hashlib.sha256(
        real.astype(np.int64).tobytes() + imag.astype(np.int64).tobytes()
    ).hexdigest()

    bin_power, bin_frequencies_hz = one_sided_power(
        real, imag, transform_name, sample_rate
    )
    bands = build_critical_bands(sample_rate, bin_frequencies_hz)
    mask = compute_masking(bin_power, bin_frequencies_hz, bands, model)

    allocation = allocate_and_quantize(
        real,
        imag,
        bin_power,
        bin_frequencies_hz,
        bands,
        mask["total_threshold_linear"],
        transform_name,
        int(candidate["target_bitrate_bps"]),
        sample_rate,
        model.full_scale_spl_db,
    )
    noise_linear_spl = allocation.noise_linear * (
        10.0 ** (model.full_scale_spl_db / 10.0)
    )
    distortion = evaluate_distortion(
        noise_linear_spl,
        mask["total_threshold_linear"],
        np.asarray([band.bin_count for band in bands], dtype=np.int64),
    )

    reference = reference_masking(
        bin_power, bin_frequencies_hz, bands, model
    )
    reference_comparison = compare_masking(
        mask,
        reference,
        noise_linear_spl,
        model.reference_tolerance_db,
    )
    checks = _validation_checks(
        experiment, candidate, mask, bands, int(samples.size)
    )

    duration_seconds = frame_count * frame_length / sample_rate
    allowed_total_bits = int(
        math.floor(int(candidate["target_bitrate_bps"]) * duration_seconds)
    )
    allocated_total_bits = int(allocation.frame_bits_total.sum())
    effective_bitrate_bps = allocated_total_bits / duration_seconds
    budget = allocation.frame_bit_budget

    return {
        "experiment_id": experiment["experiment_id"],
        "candidate": {
            "id": candidate["id"],
            "transform": transform_name,
            "frame_length": frame_length,
            "target_bitrate_bps": int(candidate["target_bitrate_bps"]),
        },
        "model": model.as_dict(),
        "events": experiment["events"],
        "sample": sample_metadata,
        "frames": frames,
        "real": real,
        "imag": imag,
        "frame_start_sample": frame_start_sample,
        "valid_samples": valid_samples,
        "coefficient_hash_sha256": coefficient_hash,
        "transform_metadata": transform_metadata,
        "bin_power": bin_power,
        "bin_frequencies_hz": bin_frequencies_hz,
        "bands": bands,
        "mask": mask,
        "allocation": allocation,
        "noise_linear_spl": noise_linear_spl,
        "distortion": distortion,
        "reference": reference,
        "reference_comparison": reference_comparison,
        "checks": checks,
        "roundtrip": {
            "exact": roundtrip_max_abs_error == 0,
            "max_abs_error": roundtrip_max_abs_error,
            "repeatable": repeatable,
            "integer_reversible": bool(transform_metadata["integer_reversible"]),
        },
        "bitrate": {
            "target_bitrate_bps": int(candidate["target_bitrate_bps"]),
            "frame_bit_budget": int(budget),
            "allocated_total_bits": allocated_total_bits,
            "allowed_total_bits": allowed_total_bits,
            "effective_bitrate_bps": effective_bitrate_bps,
            "budget_utilization": (
                allocated_total_bits / allowed_total_bits
                if allowed_total_bits > 0
                else 0.0
            ),
            "max_frame_bits": int(allocation.frame_bits_total.max())
            if allocation.frame_bits_total.size
            else 0,
            "hard_constraint_respected": bool(
                allocated_total_bits <= allowed_total_bits
                and (
                    allocation.frame_bits_total.size == 0
                    or int(allocation.frame_bits_total.max()) <= budget
                )
            ),
            "duration_seconds": duration_seconds,
        },
    }


def _frame_summary(result: dict[str, Any]) -> list[dict[str, Any]]:
    mask = result["mask"]
    allocation = result["allocation"]
    distortion = result["distortion"]
    frame_length = int(result["candidate"]["frame_length"])
    rows: list[dict[str, Any]] = []
    for frame in range(result["real"].shape[0]):
        rows.append(
            {
                "frame": frame,
                "start_sample": frame * frame_length,
                "min_threshold_db_spl": float(
                    mask["total_threshold_db_spl"][frame].min()
                ),
                "max_threshold_db_spl": float(
                    mask["total_threshold_db_spl"][frame].max()
                ),
                "mean_threshold_db_spl": float(
                    mask["total_threshold_db_spl"][frame].mean()
                ),
                "bits_allocated": int(allocation.frame_bits_total[frame]),
                "over_threshold_band_count": int(
                    distortion["frame_over_threshold_count"][frame]
                ),
                "audible_distortion_ratio": float(
                    distortion["frame_audible_ratio"][frame]
                ),
                "perceptual_distortion_score": float(
                    distortion["frame_perceptual_score"][frame]
                ),
            }
        )
    return rows


def _masking_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    mask = result["mask"]
    candidate = result["candidate"]
    frame_length = int(candidate["frame_length"])
    rows: list[dict[str, Any]] = []
    for frame in range(mask["total_threshold_db_spl"].shape[0]):
        for band in result["bands"]:
            rows.append(
                {
                    "config_id": candidate["id"],
                    "transform": candidate["transform"],
                    "frame_length": frame_length,
                    "frame": frame,
                    "start_sample": frame * frame_length,
                    "band": band.index,
                    "band_label": band.label,
                    "f_low_hz": band.low_hz,
                    "f_high_hz": band.high_hz,
                    "f_center_hz": band.center_hz,
                    "bin_count": band.bin_count,
                    "band_energy_db_spl": float(
                        mask["band_energy_db_spl"][frame, band.index]
                    ),
                    "absolute_threshold_db_spl": float(
                        mask["absolute_threshold_db_spl"][frame, band.index]
                    ),
                    "simultaneous_mask_db_spl": float(
                        mask["simultaneous_mask_db_spl"][frame, band.index]
                    ),
                    "temporal_mask_db_spl": float(
                        mask["temporal_mask_db_spl"][frame, band.index]
                    ),
                    "total_threshold_db_spl": float(
                        mask["total_threshold_db_spl"][frame, band.index]
                    ),
                }
            )
    return rows


def _allocation_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    allocation = result["allocation"]
    mask = result["mask"]
    candidate = result["candidate"]
    frame_length = int(candidate["frame_length"])
    rows: list[dict[str, Any]] = []
    for frame in range(allocation.bits.shape[0]):
        for band in result["bands"]:
            rows.append(
                {
                    "config_id": candidate["id"],
                    "transform": candidate["transform"],
                    "frame_length": frame_length,
                    "frame": frame,
                    "start_sample": frame * frame_length,
                    "band": band.index,
                    "band_label": band.label,
                    "f_low_hz": band.low_hz,
                    "f_high_hz": band.high_hz,
                    "bin_count": band.bin_count,
                    "threshold_db_spl": float(
                        mask["total_threshold_db_spl"][frame, band.index]
                    ),
                    "allocated_bits": int(allocation.bits[frame, band.index]),
                    "bits_per_component": int(
                        allocation.component_bits[frame, band.index]
                    ),
                    "desired_bits": int(allocation.desired_bits[frame, band.index]),
                    "desired_bits_per_component": int(
                        allocation.desired_component_bits[frame, band.index]
                    ),
                    "quant_step": float(allocation.quant_step[frame, band.index]),
                    "required_quant_step": float(
                        allocation.required_quant_step[frame, band.index]
                    ),
                    "degraded_by_constraint": bool(
                        allocation.degraded[frame, band.index]
                    ),
                    "forced_step_increase": bool(
                        allocation.forced_step_increase[frame, band.index]
                    ),
                    "discarded": bool(allocation.discarded[frame, band.index]),
                    "quant_noise_db_spl": float(
                        allocation.noise_db_spl[frame, band.index]
                    ),
                    "frame_bit_budget": int(allocation.frame_bit_budget),
                    "frame_bits_total": int(allocation.frame_bits_total[frame]),
                    "target_bitrate_bps": int(candidate["target_bitrate_bps"]),
                }
            )
    return rows


def _distortion_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    mask = result["mask"]
    distortion = result["distortion"]
    allocation = result["allocation"]
    candidate = result["candidate"]
    frame_length = int(candidate["frame_length"])
    rows: list[dict[str, Any]] = []
    for frame in range(mask["total_threshold_db_spl"].shape[0]):
        for band in result["bands"]:
            rows.append(
                {
                    "config_id": candidate["id"],
                    "transform": candidate["transform"],
                    "frame_length": frame_length,
                    "frame": frame,
                    "start_sample": frame * frame_length,
                    "band": band.index,
                    "band_label": band.label,
                    "f_low_hz": band.low_hz,
                    "f_high_hz": band.high_hz,
                    "threshold_db_spl": float(
                        mask["total_threshold_db_spl"][frame, band.index]
                    ),
                    "quant_noise_db_spl": float(
                        allocation.noise_db_spl[frame, band.index]
                    ),
                    "excess_db": float(
                        distortion["excess_db"][frame, band.index]
                    ),
                    "over_threshold": bool(
                        distortion["over_threshold"][frame, band.index]
                    ),
                    "audible_distortion_ratio_frame": float(
                        distortion["frame_audible_ratio"][frame]
                    ),
                }
            )
    return rows


def _reference_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    comparison = result["reference_comparison"]
    frame_max = comparison["frame_max_abs_error_db"]
    frame_mean = comparison["frame_mean_abs_error_db"]
    mismatch = comparison["threshold_mismatch"]
    tolerance = comparison["tolerance_db"]
    rows: list[dict[str, Any]] = []
    for frame in range(frame_max.size):
        mismatch_indices = np.flatnonzero(mismatch[frame])
        rows.append(
            {
                "frame": frame,
                "max_abs_error_db": float(frame_max[frame]),
                "mean_abs_error_db": float(frame_mean[frame]),
                "tolerance_db": float(tolerance),
                "exceeds_tolerance": bool(frame_max[frame] > tolerance),
                "threshold_mismatch_band_count": int(mismatch_indices.size),
                "threshold_mismatch_bands": ";".join(
                    str(int(index)) for index in mismatch_indices
                ),
                "passed": bool(
                    frame_max[frame] <= tolerance and mismatch_indices.size == 0
                ),
            }
        )
    return rows


def _write_reports(
    result: dict[str, Any], config_dir: Path, snapshot: dict[str, Any]
) -> None:
    candidate = result["candidate"]
    frame_summary = _frame_summary(result)
    distortion = result["distortion"]
    bitrate = result["bitrate"]
    checks = result["checks"]
    reference_comparison = result["reference_comparison"]

    report = {
        "config_id": candidate["id"],
        "parameter_snapshot": {
            "transform": candidate["transform"],
            "transform_metadata": result["transform_metadata"],
            "frame_length": candidate["frame_length"],
            "target_bitrate_bps": candidate["target_bitrate_bps"],
            "sample_id": result["sample"]["sample_id"],
            "sample_fingerprint_sha256": result["sample"]["fingerprint_sha256"],
            "model": result["model"],
            "critical_band_count": len(result["bands"]),
        },
        "spectrum": {
            "frame_count": int(result["real"].shape[0]),
            "frame_length": int(result["real"].shape[1]),
            "coefficient_hash_sha256": result["coefficient_hash_sha256"],
            "roundtrip": result["roundtrip"],
        },
        "bit_allocation_total": {
            **bitrate,
            "degraded_band_count": int(result["allocation"].degraded.sum()),
            "forced_step_increase_band_count": int(
                result["allocation"].forced_step_increase.sum()
            ),
            "discarded_band_count": int(result["allocation"].discarded.sum()),
        },
        "distortion": {
            "audible_distortion_ratio": float(
                distortion["audible_distortion_ratio"]
            ),
            "perceptual_distortion_score": float(
                distortion["perceptual_distortion_score"]
            ),
            "audible_band_count": int(distortion["audible_band_count"]),
            "total_band_count": int(distortion["total_band_count"]),
            "worst_frame": int(distortion["worst_frame"]),
            "worst_band": int(distortion["worst_band"]),
            "worst_excess_db": float(distortion["worst_excess_db"]),
        },
        "reference_comparison": {
            key: value
            for key, value in reference_comparison.items()
            if key
            not in {
                "frame_max_abs_error_db",
                "frame_mean_abs_error_db",
                "main_over_threshold",
                "reference_over_threshold",
                "threshold_mismatch",
            }
        },
        "validation_checks": checks,
        "validation_checks_passed": all(check["passed"] for check in checks),
        "frame_threshold_summary": frame_summary,
        "snapshot_version_hash": snapshot["version_hash"],
    }
    write_json(config_dir / "report.json", report)

    lines = [
        f"# Candidate `{candidate['id']}`",
        "",
        "## Parameters",
        "",
        f"- Transform: `{candidate['transform']}`",
        f"- Frame length: {candidate['frame_length']} samples",
        f"- Target bitrate: {candidate['target_bitrate_bps']} bps",
        f"- Sample: `{result['sample']['sample_id']}`",
        f"- Snapshot version: `{snapshot['version_hash']}`",
        "",
        "## Spectrum",
        "",
        f"- Integer round-trip exact: {result['roundtrip']['exact']}",
        f"- Repeat calculation identical: {result['roundtrip']['repeatable']}",
        f"- Coefficient SHA-256: `{result['coefficient_hash_sha256']}`",
        f"- Fixed-point fraction bits: {result['transform_metadata']['fixed_point_fraction_bits']}",
        f"- Truncation: {', '.join(result['transform_metadata']['truncation_positions']) or 'none'}",
        "",
        "## Bit Allocation",
        "",
        f"- Allocated total: {bitrate['allocated_total_bits']} bits",
        f"- Allowed total: {bitrate['allowed_total_bits']} bits",
        f"- Per-frame budget: {bitrate['frame_bit_budget']} bits",
        f"- Effective bitrate: {bitrate['effective_bitrate_bps']:.2f} bps",
        f"- Budget utilization: {bitrate['budget_utilization'] * 100.0:.2f}%",
        f"- Hard constraint respected: {bitrate['hard_constraint_respected']}",
        "",
        "## Distortion",
        "",
        f"- Audible distortion ratio: {distortion['audible_distortion_ratio']:.8f}",
        f"- Perceptual distortion score: {distortion['perceptual_distortion_score']:.6f}",
        f"- Over-threshold bands: {distortion['audible_band_count']} / {distortion['total_band_count']}",
        f"- Worst frame/band: {distortion['worst_frame']} / {distortion['worst_band']}",
        f"- Worst excess: {distortion['worst_excess_db']:.6f} dB",
        "",
        "## Independent Reference",
        "",
        f"- Maximum absolute threshold error: {reference_comparison['max_abs_error_db']:.3e} dB",
        f"- Tolerance: {reference_comparison['tolerance_db']:.3e} dB",
        f"- Frames exceeding tolerance: {reference_comparison['frames_exceeding_tolerance_count']}",
        f"- Over-threshold marker mismatches: {reference_comparison['threshold_mismatch_band_count']}",
        f"- Passed: {reference_comparison['passed']}",
        "",
        "## Validation",
        "",
    ]
    for check in checks:
        lines.append(f"- `{check['check_id']}`: {'PASS' if check['passed'] else 'FAIL'}")
    lines.extend(
        [
            "",
            "## Per-Frame Threshold Summary",
            "",
            "| Frame | Start sample | Min dB SPL | Max dB SPL | Bits | Over bands | Audible ratio |",
            "|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in frame_summary:
        lines.append(
            f"| {row['frame']} | {row['start_sample']} | "
            f"{row['min_threshold_db_spl']:.3f} | {row['max_threshold_db_spl']:.3f} | "
            f"{row['bits_allocated']} | {row['over_threshold_band_count']} | "
            f"{row['audible_distortion_ratio']:.6f} |"
        )
    lines.append("")
    (config_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def write_candidate_artifacts(
    result: dict[str, Any], config_dir: Path
) -> dict[str, Any]:
    """Write all spectrum, table, report, and snapshot files for a candidate."""

    config_dir.mkdir(parents=True, exist_ok=True)
    candidate = result["candidate"]
    mask = result["mask"]
    allocation = result["allocation"]
    reference_comparison = result["reference_comparison"]

    np.savez_compressed(
        config_dir / "spectrum_coefficients.npz",
        frame_index=np.arange(result["real"].shape[0], dtype=np.int64),
        start_sample=result["frame_start_sample"],
        valid_samples=result["valid_samples"],
        sample_rate_hz=np.asarray(result["sample"]["sample_rate_hz"], dtype=np.int64),
        real_coefficients=result["real"],
        imaginary_coefficients=result["imag"],
        fixed_point_fraction_bits=np.asarray(
            result["transform_metadata"]["fixed_point_fraction_bits"], dtype=np.int64
        ),
    )
    write_json(
        config_dir / "spectrum_manifest.json",
        {
            "config_id": candidate["id"],
            "transform": result["transform_metadata"],
            "frame_count": int(result["real"].shape[0]),
            "frame_length": int(result["real"].shape[1]),
            "frame_index": list(range(result["real"].shape[0])),
            "start_sample": result["frame_start_sample"].tolist(),
            "valid_samples": result["valid_samples"].tolist(),
            "sample_rate_hz": result["sample"]["sample_rate_hz"],
            "coefficient_hash_sha256": result["coefficient_hash_sha256"],
            "roundtrip": result["roundtrip"],
            "notes": (
                "npz stores int64 coefficients; coefficient_scale and fixed-point "
                "truncation positions are recorded above and in transform metadata"
            ),
        },
    )
    write_json(
        config_dir / "critical_bands.json",
        {
            "sample_rate_hz": result["sample"]["sample_rate_hz"],
            "band_count": len(result["bands"]),
            "bands": [band.as_dict() for band in result["bands"]],
        },
    )
    write_csv(
        config_dir / "spectrum_frames.csv",
        [
            {
                "frame": frame,
                "start_sample": int(result["frame_start_sample"][frame]),
                "valid_samples": int(result["valid_samples"][frame]),
                "sample_rate_hz": result["sample"]["sample_rate_hz"],
            }
            for frame in range(result["real"].shape[0])
        ],
    )
    write_csv(config_dir / "masking_thresholds.csv", _masking_rows(result))
    write_csv(config_dir / "bit_allocation.csv", _allocation_rows(result))
    write_csv(config_dir / "distortion_bands.csv", _distortion_rows(result))
    write_csv(config_dir / "frame_summary.csv", _frame_summary(result))
    write_csv(config_dir / "reference_comparison.csv", _reference_rows(result))
    write_json(
        config_dir / "reference_comparison.json",
        {
            "tolerance_db": reference_comparison["tolerance_db"],
            "max_abs_error_db": reference_comparison["max_abs_error_db"],
            "mean_abs_error_db": reference_comparison["mean_abs_error_db"],
            "frames_exceeding_tolerance_count": reference_comparison[
                "frames_exceeding_tolerance_count"
            ],
            "frames_exceeding_tolerance": reference_comparison[
                "frames_exceeding_tolerance"
            ],
            "threshold_mismatch_band_count": reference_comparison[
                "threshold_mismatch_band_count"
            ],
            "threshold_mismatch_bands": reference_comparison[
                "threshold_mismatch_bands"
            ],
            "passed": reference_comparison["passed"],
        },
    )
    write_csv(
        config_dir / "validation_checks.csv",
        result["checks"],
        fieldnames=[
            "check_id",
            "kind",
            "event_id",
            "passed",
            "detail",
            "frame",
            "frame_start_sample",
            "band",
            "band_label",
            "nominal_band",
            "frequency_hz",
            "previous_band_threshold_db_spl",
            "tone_band_threshold_db_spl",
            "next_band_threshold_db_spl",
            "active_band_count",
            "nonempty_band_count",
            "required_active_band_count",
            "pulse_frame",
            "checked_frames",
            "temporal_mask_db_spl_sequence",
            "tolerance_db",
            "fallback",
        ],
    )
    snapshot = build_snapshot(result)
    write_json(config_dir / "snapshot.json", snapshot)
    _write_reports(result, config_dir, snapshot)
    return snapshot


def _comparison_row(result: dict[str, Any]) -> dict[str, Any]:
    candidate = result["candidate"]
    distortion = result["distortion"]
    bitrate = result["bitrate"]
    alloc = result["allocation"]
    over_indices = list(zip(*np.nonzero(distortion["over_threshold"]), strict=False))
    over_indices.sort(
        key=lambda item: (
            -float(distortion["excess_db"][item]),
            int(item[0]),
            int(item[1]),
        )
    )
    top_locations = "none"
    if over_indices:
        top_locations = "; ".join(
            f"frame {int(frame)} band {int(band)} "
            f"[{result['bands'][band].low_hz:.0f}-{result['bands'][band].high_hz:.0f} Hz] "
            f"+{float(distortion['excess_db'][frame, band]):.3f} dB"
            for frame, band in over_indices[:3]
        )
    return {
        "config_id": candidate["id"],
        "transform": candidate["transform"],
        "frame_length": candidate["frame_length"],
        "target_bitrate_bps": candidate["target_bitrate_bps"],
        "effective_bitrate_bps": bitrate["effective_bitrate_bps"],
        "budget_utilization": bitrate["budget_utilization"],
        "hard_constraint_respected": bitrate["hard_constraint_respected"],
        "audible_distortion_ratio": distortion["audible_distortion_ratio"],
        "perceptual_distortion_score": distortion["perceptual_distortion_score"],
        "over_threshold_band_count": distortion["audible_band_count"],
        "worst_frame": distortion["worst_frame"],
        "worst_band": distortion["worst_band"],
        "worst_excess_db": distortion["worst_excess_db"],
        "degraded_band_count": int(alloc.degraded.sum()),
        "forced_step_increase_band_count": int(alloc.forced_step_increase.sum()),
        "reference_passed": result["reference_comparison"]["passed"],
        "validation_passed": all(check["passed"] for check in result["checks"]),
        "top_over_threshold_locations": top_locations,
        "snapshot_version_hash": result["snapshot_version_hash"],
    }


def finalize_outputs(results: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    """Write the cross-configuration comparison and recommendation."""

    rows = [_comparison_row(result) for result in results]
    write_csv(out_dir / "comparison.csv", rows)
    over_rows: list[dict[str, Any]] = []
    for result in results:
        candidate = result["candidate"]
        distortion = result["distortion"]
        mask = result["mask"]
        allocation = result["allocation"]
        for frame, band in zip(
            *np.nonzero(distortion["over_threshold"]), strict=False
        ):
            critical_band = result["bands"][band]
            over_rows.append(
                {
                    "config_id": candidate["id"],
                    "transform": candidate["transform"],
                    "frame_length": candidate["frame_length"],
                    "target_bitrate_bps": candidate["target_bitrate_bps"],
                    "frame": int(frame),
                    "band": int(band),
                    "band_label": critical_band.label,
                    "f_low_hz": critical_band.low_hz,
                    "f_high_hz": critical_band.high_hz,
                    "threshold_db_spl": float(
                        mask["total_threshold_db_spl"][frame, band]
                    ),
                    "quant_noise_db_spl": float(
                        allocation.noise_db_spl[frame, band]
                    ),
                    "excess_db": float(distortion["excess_db"][frame, band]),
                    "audible_distortion_ratio": float(
                        distortion["audible_distortion_ratio"]
                    ),
                    "perceptual_distortion_score": float(
                        distortion["perceptual_distortion_score"]
                    ),
                }
            )
    over_rows.sort(
        key=lambda row: (
            row["config_id"],
            -row["excess_db"],
            row["frame"],
            row["band"],
        )
    )
    write_csv(
        out_dir / "over_threshold.csv",
        over_rows,
        fieldnames=[
            "config_id",
            "transform",
            "frame_length",
            "target_bitrate_bps",
            "frame",
            "band",
            "band_label",
            "f_low_hz",
            "f_high_hz",
            "threshold_db_spl",
            "quant_noise_db_spl",
            "excess_db",
            "audible_distortion_ratio",
            "perceptual_distortion_score",
        ],
    )

    ranked = sorted(
        results,
        key=lambda result: (
            round(float(result["distortion"]["perceptual_distortion_score"]), 12),
            float(result["bitrate"]["effective_bitrate_bps"]),
            result["candidate"]["id"],
        ),
    )
    recommendation = {
        "recommended_config_id": ranked[0]["candidate"]["id"],
        "ranking_objective": (
            "minimum perceptual distortion score, then minimum effective bitrate"
        ),
        "ranking": [
            {
                "rank": index + 1,
                "config_id": result["candidate"]["id"],
                "perceptual_distortion_score": float(
                    result["distortion"]["perceptual_distortion_score"]
                ),
                "audible_distortion_ratio": float(
                    result["distortion"]["audible_distortion_ratio"]
                ),
                "effective_bitrate_bps": float(
                    result["bitrate"]["effective_bitrate_bps"]
                ),
                "over_threshold_band_count": int(
                    result["distortion"]["audible_band_count"]
                ),
            }
            for index, result in enumerate(ranked)
        ],
        "recommended_over_threshold_examples": [
            row
            for row in over_rows
            if row["config_id"] == ranked[0]["candidate"]["id"]
        ][:10],
    }
    write_json(out_dir / "recommendation.json", recommendation)
    index = {
        "outputs": {
            "comparison": "comparison.csv",
            "over_threshold": "over_threshold.csv",
            "recommendation": "recommendation.json",
            "report": "report.md",
        },
        "configs": {
            result["candidate"]["id"]: {
                "directory": f"configs/{result['candidate']['id']}",
                "snapshot": f"configs/{result['candidate']['id']}/snapshot.json",
                "perceptual_distortion_score": float(
                    result["distortion"]["perceptual_distortion_score"]
                ),
                "effective_bitrate_bps": float(
                    result["bitrate"]["effective_bitrate_bps"]
                ),
                "reference_passed": result["reference_comparison"]["passed"],
                "validation_passed": all(
                    check["passed"] for check in result["checks"]
                ),
            }
            for result in results
        },
        "recommendation": recommendation,
    }
    write_json(out_dir / "index.json", index)

    lines = [
        "# Auditory Masking Comparison",
        "",
        f"Recommended configuration: `{recommendation['recommended_config_id']}`",
        "",
        "Ranking: minimum perceptual distortion, then minimum bitrate occupancy.",
        "",
        "| Rank | Config | Transform | Frame | Target bps | Effective bps | Distortion score | Audible ratio | Over bands | Reference |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for rank, result in enumerate(ranked, start=1):
        row = _comparison_row(result)
        lines.append(
            f"| {rank} | `{row['config_id']}` | `{row['transform']}` | "
            f"{row['frame_length']} | {row['target_bitrate_bps']} | "
            f"{row['effective_bitrate_bps']:.1f} | "
            f"{row['perceptual_distortion_score']:.6f} | "
            f"{row['audible_distortion_ratio']:.6f} | "
            f"{row['over_threshold_band_count']} | {row['reference_passed']} |"
        )
    lines.extend(
        [
            "",
            "## Recommended Configuration Over-Threshold Locations",
            "",
            "| Frame | Band | Frequency range (Hz) | Threshold dB SPL | Noise dB SPL | Excess dB |",
            "|---:|---:|---|---:|---:|---:|",
        ]
    )
    for row in recommendation["recommended_over_threshold_examples"]:
        lines.append(
            f"| {row['frame']} | {row['band']} | "
            f"{row['f_low_hz']:.0f}-{row['f_high_hz']:.0f} | "
            f"{row['threshold_db_spl']:.3f} | {row['quant_noise_db_spl']:.3f} | "
            f"{row['excess_db']:.3f} |"
        )
    lines.append("")
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return index

