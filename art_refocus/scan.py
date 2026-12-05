"""Focus-sweep consistency checks and per-frame diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import FocusCandidate, FocusConfig
from .estimator import FrameRadiusResult
from .imageops import clipped_laplacian_energy
from .refocus import RefocusResult
from .validation import FrameRecord


@dataclass
class FocusScanReport:
    data: dict[str, Any]
    text: str


def analyze_focus_scan(
    frames: list[FrameRecord],
    radius_results: list[FrameRadiusResult],
    refocus_results: dict[tuple[int, str], RefocusResult],
    focus_config: FocusConfig,
    *,
    jump_threshold: float = 0.72,
    temporal_jump_threshold: float = 0.45,
    radius_bias_threshold: float = 0.8,
) -> FocusScanReport:
    candidates = sorted(focus_config.candidates, key=lambda item: (item.depth, item.id))
    layer_names = focus_config.layer_names
    frame_entries: list[dict[str, Any]] = []
    focus_curves: list[dict[str, Any]] = []
    candidate_jumps: list[dict[str, Any]] = []
    temporal_jumps: list[dict[str, Any]] = []
    frame_flags: dict[int, set[str]] = {frame.frame_id: set() for frame in frames}
    frame_reasons: dict[int, list[str]] = {frame.frame_id: [] for frame in frames}

    for frame, radius_result in zip(frames, radius_results):
        core_masks = frame.layer_valid_masks & frame.valid_mask[:, :, None]
        per_layer_curves: dict[int, list[dict[str, Any]]] = {}
        for layer_index in range(frame.layer_count):
            sampled = []
            for candidate in candidates:
                result = refocus_results[(frame.frame_id, candidate.id)]
                weights = core_masks[:, :, layer_index].astype(np.float64)
                clarity = clipped_laplacian_energy(result.image, weights)
                sampled.append(
                    {
                        "candidate_id": candidate.id,
                        "focus_depth": float(candidate.depth),
                        "clarity": float(clarity),
                    }
                )
            per_layer_curves[layer_index] = sampled
            values = np.asarray([entry["clarity"] for entry in sampled], dtype=np.float64)
            baseline = float(np.median(values[values > 0])) if np.any(values > 0) else 1e-12
            expected_index = int(
                np.argmin(np.abs(np.asarray([item.depth for item in candidates]) - frame.layer_depths[layer_index]))
            )
            peak_index = int(np.argmax(values))
            peak_conflict = False
            if values.size > 1 and np.isfinite(values).all():
                peak_conflict = bool(
                    peak_index != expected_index
                    and values[peak_index] > 1.45 * values[expected_index]
                )
                if peak_conflict:
                    frame_flags[frame.frame_id].add("focus_curve_anomaly")
                    frame_reasons[frame.frame_id].append(
                        f"layer {layer_names[layer_index]} peaks at {candidates[peak_index].id} "
                        f"instead of depth-nearest {candidates[expected_index].id}"
                    )
            for index in range(len(candidates) - 1):
                left = sampled[index]
                right = sampled[index + 1]
                denominator = max(abs(left["clarity"]), abs(right["clarity"]), 1e-12)
                relative_jump = abs(right["clarity"] - left["clarity"]) / denominator
                if relative_jump >= jump_threshold:
                    candidate_jumps.append(
                        {
                            "frame_id": frame.frame_id,
                            "layer_index": layer_index,
                            "layer": layer_names[layer_index],
                            "from_candidate": left["candidate_id"],
                            "to_candidate": right["candidate_id"],
                            "from_depth": left["focus_depth"],
                            "to_depth": right["focus_depth"],
                            "clarity_before": left["clarity"],
                            "clarity_after": right["clarity"],
                            "relative_jump": float(relative_jump),
                            "peak_conflict": peak_conflict,
                        }
                    )
            focus_curves.append(
                {
                    "frame_id": frame.frame_id,
                    "layer_index": layer_index,
                    "layer": layer_names[layer_index],
                    "expected_candidate_id": candidates[expected_index].id,
                    "observed_peak_candidate_id": candidates[peak_index].id,
                    "peak_conflict": peak_conflict,
                    "normalized_curve": (
                        (values / baseline).tolist() if baseline > 0 else values.tolist()
                    ),
                    "samples": sampled,
                }
            )

        for candidate in focus_config.candidates:
            result = refocus_results[(frame.frame_id, candidate.id)]
            frame_entries.append(
                {
                    "frame_id": frame.frame_id,
                    "focus_candidate": candidate.id,
                    "target_layer": candidate.target_layer,
                    "target_layer_name": layer_names[candidate.target_layer],
                    "focus_depth": float(candidate.depth),
                    "radius_estimates_px": radius_result.radii.tolist(),
                    "radius_synthesis_px": radius_result.synthesis_radii.tolist(),
                    "radius_truth_px": radius_result.truth.tolist(),
                    "radius_bias_px": radius_result.bias.tolist(),
                    "target_sharpness": result.metrics["target_layer_sharpness_after"],
                    "target_sharpness_gain_ratio": result.metrics[
                        "target_sharpness_gain_ratio"
                    ],
                    "background_diffusion_sigma_px": result.metrics[
                        "background_diffusion_sigma_px"
                    ],
                    "background_high_frequency_ratio": result.metrics[
                        "background_high_frequency_ratio"
                    ],
                    "flags": [],
                }
            )

        layer_records = [
            layer.as_dict(frame.frame_id, layer_names[layer.layer_index])
            for layer in radius_result.layers
        ]
        for layer, layer_record in zip(radius_result.layers, layer_records):
            bias = layer_record["bias_px"]
            if np.isfinite(bias) and abs(bias) > radius_bias_threshold:
                frame_flags[frame.frame_id].add("estimate_quality_warning")
                frame_reasons[frame.frame_id].append(
                    f"layer {layer_record['layer']} radius bias {bias:+.3f}px exceeds "
                    f"{radius_bias_threshold:.3f}px"
                )
            if (
                layer.applied is not None
                and abs(float(layer.applied) - float(layer.truth)) > 0.35
            ):
                frame_flags[frame.frame_id].add("upstream_radius_parameter_mismatch")
                frame_reasons[frame.frame_id].append(
                    f"layer {layer_record['layer']} applied radius differs from analytic truth"
                )

    # Frame-to-frame discontinuities for each focus candidate.
    for candidate in focus_config.candidates:
        ordered = sorted(frames, key=lambda item: item.frame_id)
        values = []
        for frame in ordered:
            result = refocus_results[(frame.frame_id, candidate.id)]
            values.append(float(result.metrics["target_layer_sharpness_after"]))
        values_array = np.asarray(values, dtype=np.float64)
        for index in range(1, len(ordered) - 1):
            local = np.median(values_array[index - 1 : index + 2])
            relative = abs(values_array[index] - local) / max(abs(local), 1e-12)
            if relative >= temporal_jump_threshold:
                previous_id = ordered[index - 1].frame_id
                frame_id = ordered[index].frame_id
                next_id = ordered[index + 1].frame_id
                temporal_jumps.append(
                    {
                        "focus_candidate": candidate.id,
                        "frame_id": frame_id,
                        "previous_frame_id": previous_id,
                        "next_frame_id": next_id,
                        "target_sharpness": float(values_array[index]),
                        "local_median": float(local),
                        "relative_jump": float(relative),
                    }
                )
                frame_flags[frame_id].add("temporal_clarity_jump")
                frame_reasons[frame_id].append(
                    f"focus {candidate.id} target clarity jumps {relative:.1%} "
                    f"against neighbouring frames"
                )

    outlier_frames = sorted(
        int(frame_id)
        for frame_id, flags in frame_flags.items()
        if "upstream_radius_parameter_mismatch" in flags
        or (
            "temporal_clarity_jump" in flags
            and "estimate_quality_warning" in flags
        )
    )
    warning_frames = sorted(
        int(frame_id)
        for frame_id, flags in frame_flags.items()
        if int(frame_id) not in outlier_frames and flags
    )
    flag_records = [
        {
            "frame_id": int(frame_id),
            "flags": sorted(flags),
            "reasons": frame_reasons[frame_id],
        }
        for frame_id, flags in sorted(frame_flags.items())
        if flags
    ]
    outlier_details = [
        entry for entry in flag_records if entry["frame_id"] in outlier_frames
    ]
    warning_details = [
        entry for entry in flag_records if entry["frame_id"] in warning_frames
    ]
    data = {
        "schema_version": 1,
        "thresholds": {
            "adjacent_candidate_jump": jump_threshold,
            "temporal_sharpness_jump": temporal_jump_threshold,
            "radius_bias_px": radius_bias_threshold,
        },
        "candidate_sequence": [
            {
                "id": candidate.id,
                "depth": float(candidate.depth),
                "target_layer": int(candidate.target_layer),
            }
            for candidate in candidates
        ],
        "summary": {
            "frames_scanned": len(frames),
            "focus_candidates": len(focus_config.candidates),
            "candidate_jump_count": len(candidate_jumps),
            "temporal_jump_count": len(temporal_jumps),
            "outlier_frame_count": len(outlier_frames),
            "outlier_frames": outlier_frames,
            "parameter_mismatch_frames": outlier_frames,
            "quality_warning_frame_count": len(warning_frames),
            "quality_warning_frames": warning_frames,
            "consistent_enough_for_exhibition": len(outlier_frames) == 0,
        },
        "outlier_frames": outlier_frames,
        "outlier_frame_details": outlier_details,
        "quality_warning_details": warning_details,
        "all_frame_flags": flag_records,
        "candidate_jumps": candidate_jumps,
        "temporal_jumps": temporal_jumps,
        "focus_curves": focus_curves,
        "frame_scan": frame_entries,
    }
    return FocusScanReport(data=data, text=format_focus_scan(data, focus_config))


def format_focus_scan(data: dict[str, Any], focus_config: FocusConfig) -> str:
    summary = data["summary"]
    lines = [
        "FOCUS SCAN CONSISTENCY REPORT",
        f"frames={summary['frames_scanned']} candidates={summary['focus_candidates']} "
        f"candidate_jumps={summary['candidate_jump_count']} "
        f"temporal_jumps={summary['temporal_jump_count']}",
        f"exhibition_ready={summary['consistent_enough_for_exhibition']}",
        f"outlier_frames={','.join(str(value) for value in summary['outlier_frames']) or '-'}",
        "",
        "frame  candidate              layer          clarity      gain    bg_sigma  bg_hf_ratio  flags",
    ]
    frame_flags = {
        int(entry["frame_id"]): set(entry["flags"])
        for entry in data.get("all_frame_flags", data["outlier_frame_details"])
    }
    for entry in data["frame_scan"]:
        flags = set(frame_flags.get(int(entry["frame_id"]), set()))
        if not np.isfinite(entry["target_sharpness"]):
            clarity_text = "nan"
        else:
            clarity_text = f"{entry['target_sharpness']:.4g}"
        gain = entry["target_sharpness_gain_ratio"]
        gain_text = "nan" if not np.isfinite(gain) else f"{gain:.3f}"
        bg = entry["background_high_frequency_ratio"]
        bg_text = "n/a" if not np.isfinite(bg) else f"{bg:.3f}"
        lines.append(
            f"{entry['frame_id']:5d}  {entry['focus_candidate']:<20} "
            f"{entry['target_layer_name']:<13} {clarity_text:>10}  {gain_text:>6}  "
            f"{entry['background_diffusion_sigma_px']:8.3f}  {bg_text:>8}  "
            f"{','.join(sorted(flags)) or '-'}"
        )
    if data["candidate_jumps"]:
        lines.extend(["", "ADJACENT-CANDIDATE CLARITY JUMPS"])
        for jump in data["candidate_jumps"]:
            lines.append(
                f"  frame {jump['frame_id']} layer {jump['layer']}: "
                f"{jump['from_candidate']} -> {jump['to_candidate']} "
                f"jump={jump['relative_jump']:.1%}"
            )
    if data["temporal_jumps"]:
        lines.extend(["", "TEMPORAL TARGET-CLARITY JUMPS"])
        for jump in data["temporal_jumps"]:
            lines.append(
                f"  frame {jump['frame_id']} focus {jump['focus_candidate']} "
                f"local_jump={jump['relative_jump']:.1%}"
            )
    lines.extend(["", "OUT-OF-TOLERANCE FRAMES"])
    if data["outlier_frame_details"]:
        for entry in data["outlier_frame_details"]:
            lines.append(
                f"  frame {entry['frame_id']}: {','.join(entry['flags'])}; "
                + "; ".join(entry["reasons"])
            )
    else:
        lines.append("  none")
    warning_details = data.get("quality_warning_details", [])
    if warning_details:
        lines.extend(
            [
                "",
                "QUALITY WARNING FRAMES (not classified as parameter mismatch by themselves)",
                *[
                    f"  frame {entry['frame_id']}: "
                    f"{','.join(entry['flags'])}; " + "; ".join(entry["reasons"])
                    for entry in warning_details
                ],
            ]
        )
    return "\n".join(lines) + "\n"


def frame_diagnostics_text(
    frames: list[FrameRecord],
    radius_results: list[FrameRadiusResult],
    refocus_results: dict[tuple[int, str], RefocusResult],
    focus_config: FocusConfig,
    scan_data: dict[str, Any],
) -> str:
    flags_by_frame = {
        int(entry["frame_id"]): set(entry["flags"])
        for entry in scan_data.get("all_frame_flags", scan_data["outlier_frame_details"])
    }
    lines = [
        "PER-FRAME FOCUS AND CLARITY DIAGNOSTICS",
        "frame  focus       target_layer  radii_px  target_clarity  bg_sigma  bg_hf_ratio  flag",
    ]
    for frame, radius_result in zip(frames, radius_results):
        flags = flags_by_frame.get(frame.frame_id, set())
        for candidate in focus_config.candidates:
            result = refocus_results[(frame.frame_id, candidate.id)]
            layer_name = focus_config.layer_names[candidate.target_layer]
            radii_text = "[" + ",".join(f"{value:.3f}" for value in radius_result.radii) + "]"
            clarity = float(result.metrics["target_layer_sharpness_after"])
            bg_sigma = float(result.metrics["background_diffusion_sigma_px"])
            bg_ratio = float(result.metrics["background_high_frequency_ratio"])
            bg_text = "n/a" if not np.isfinite(bg_ratio) else f"{bg_ratio:.3f}"
            lines.append(
                f"{frame.frame_id:5d}  {candidate.id:<11} {layer_name:<13} "
                f"{radii_text:<25}  {clarity:14.5g}  {bg_sigma:8.3f}  {bg_text:>8}  "
                f"{','.join(sorted(flags)) or '-'}"
            )
    return "\n".join(lines) + "\n"

