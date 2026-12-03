"""End-to-end inspection pipeline orchestration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from .config import CompletionParams
from .config import OUTPUTS_DIR
from .detect import (
    DetectedSegment,
    detect_gaps,
    validate_branch_params,
    validate_reference_frames,
)
from .features import build_background
from .flow import aggregate_motion, lucas_kanade_flow
from .fuse import build_condition_latent, check_pixel_range, decode_frames, propagate_latents
from .reference_flow import block_match_flow
from .score import CompletionResult, compare_completions, score_completion
from .store import (
    IndexStore,
    load_completed_frames,
    load_dataset_bundle,
    save_segment_artifacts,
)


def jsonable(value: Any) -> Any:
    """Convert NumPy / dataclass-ish values into JSON-safe Python objects."""
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def lk_flow(params: CompletionParams):
    return partial(
        lucas_kanade_flow,
        levels=int(params.flow_levels),
        window=int(params.flow_window),
        iterations=3,
    )


def reference_flow():
    return partial(block_match_flow, search_radius=10, block_radius=8)


def run_completion_once(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
    flow_fn=None,
    background: np.ndarray | None = None,
    flow_backend: str = "lucas_kanade_pyramid",
) -> dict[str, Any]:
    """One deterministic completion pass: latent -> steps -> decode -> score."""
    if flow_fn is None:
        flow_fn = lk_flow(params)
    if background is None:
        background = build_background(frames, mask, seed=params.seed)

    latent = build_condition_latent(
        frames, mask, segment, params, flow_fn, background
    )
    step = float(segment.step) if segment.step is not None else float(params.short_step)
    frame_states, schedule = propagate_latents(latent, segment.length, step)
    completed = decode_frames(latent, frame_states)

    intact_frames = np.asarray(frames)[np.asarray(mask) == 0]
    pixel_range = check_pixel_range(completed, intact_frames)

    result = score_completion(
        frames,
        mask,
        segment,
        completed,
        params,
        flow_fn,
        background,
        flow_backend=flow_backend,
    )
    result.pixel_range = pixel_range
    return {
        "latent": latent,
        "schedule": schedule,
        "completed": completed,
        "result": result,
        "background": background,
    }


def crosscheck_against_reference(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
    completed: np.ndarray,
    lk_scores: list[dict[str, Any]],
    background: np.ndarray,
    angle_tol_deg: float = 5.0,
) -> dict[str, Any]:
    """Re-score the same completed frames with the independent block matcher."""
    ref_result = score_completion(
        frames,
        mask,
        segment,
        completed,
        params,
        reference_flow(),
        background,
        flow_backend="full_search_block_match_sad",
    )
    rows: list[dict[str, Any]] = []
    max_angle_diff = 0.0
    flag_mismatch: list[int] = []
    for lk_score, ref_score in zip(lk_scores, ref_result.frame_scores):
        lk_angle = float(lk_score["flow_direction"]["max_angle_deg"])
        ref_angle = float(ref_score["flow_direction"]["max_angle_deg"])
        diff = abs(lk_angle - ref_angle)
        max_angle_diff = max(max_angle_diff, diff)
        lk_flag = bool(lk_score["flow_direction"]["flag"])
        ref_flag = bool(ref_score["flow_direction"]["flag"])
        if lk_flag != ref_flag:
            flag_mismatch.append(int(lk_score["global_frame"]))
        rows.append(
            {
                "global_frame": int(lk_score["global_frame"]),
                "lk_max_angle_deg": lk_angle,
                "reference_max_angle_deg": round(ref_angle, 3),
                "abs_angle_diff_deg": round(diff, 3),
                "lk_flow_flag": lk_flag,
                "reference_flow_flag": ref_flag,
                "lk_texture_diff": lk_score["texture"]["texture_diff"],
                "reference_texture_diff": ref_score["texture"]["texture_diff"],
                "texture_flag_agreement": bool(
                    lk_score["texture"]["flag"] == ref_score["texture"]["flag"]
                ),
            }
        )
    approved = bool(max_angle_diff <= angle_tol_deg and not flag_mismatch)
    return {
        "reference_implementation": "app.reference_flow.block_match_flow (dense SAD full-search)",
        "pipeline_implementation": "app.flow.lucas_kanade_flow (pyramid LK)",
        "angle_match_tolerance_deg": angle_tol_deg,
        "max_abs_angle_diff_deg": round(max_angle_diff, 3),
        "flow_flag_mismatch_frames": flag_mismatch,
        "per_frame": rows,
        "approved": approved,
        "reference_verdict": ref_result.verdict,
        "reference_anomaly_frames": ref_result.anomaly_frames,
    }


def build_segment_record(
    meta: dict[str, Any],
    frames: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
    first_pass: dict[str, Any],
    repro_report: dict[str, Any],
    crosscheck: dict[str, Any],
) -> dict[str, Any]:
    result: CompletionResult = first_pass["result"]
    latent = first_pass["latent"]
    schedule = first_pass["schedule"]
    fps = float(meta.get("fps", params.fps))
    segment_id = f"{meta['dataset_id']}_{segment.segment_id_suffix}"
    record = {
        "segment_id": segment_id,
        "dataset_id": meta["dataset_id"],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "video": {
            "frame_count": int(meta["frame_count"]),
            "height": int(frames.shape[1]),
            "width": int(frames.shape[2]),
            "fps": fps,
            "channels": int(frames.shape[3]) if frames.ndim == 4 else 1,
        },
        "original_interval": {
            "start_frame": int(segment.start),
            "end_frame": int(segment.end),
            "length": int(segment.length),
            "start_time_sec": round(segment.start / fps, 6),
            "end_time_sec": round(segment.end / fps, 6),
        },
        "completion_interval": {
            "frame_indices": list(range(segment.start, segment.end + 1)),
            "start_frame": int(segment.start),
            "end_frame": int(segment.end),
            "count": int(segment.length),
            "placeholder_replaced": True,
        },
        "branch": segment.branch,
        "step_used": float(latent["step"]),
        "detection": segment.to_dict(),
        "params_snapshot": params.snapshot(),
        "fusion": {
            "weights": latent["weights"],
            "latent_dim": latent["latent_dim"],
            "latent_norm": round(latent["latent_norm"], 6),
            "latent_checksum": latent["latent_checksum"],
            "latent_vector": [round(float(v), 6) for v in latent["latent_vector"]],
            "fused_embed_norm": round(latent["fused_embed_norm"], 6),
            "projection": latent["projection"],
            "appearance_summary": latent["appearance_summary"],
            "motion_summary": latent["motion_summary"],
        },
        "propagation": {
            "step": schedule["step"],
            "key_times": schedule["key_times"],
            "pushes": schedule["pushes"],
            "frame_states": schedule["frame_states"],
        },
        "scores": result.frame_scores,
        "anomaly_frames": result.anomaly_frames,
        "verdict": result.verdict,
        "verdict_label": "可疑补全段" if result.verdict == "suspicious" else "可信补全段",
        "boundary_continuity": result.boundary,
        "pixel_range": result.pixel_range,
        "reproducibility": repro_report,
        "flow_crosscheck": crosscheck,
        "artifacts": {},
    }
    return jsonable(record)


def process_segment(
    meta: dict[str, Any],
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
) -> tuple[dict[str, Any], np.ndarray]:
    """Run the full segment pipeline including double-run reproducibility."""
    validate_reference_frames(segment, int(frames.shape[0]), mask)
    step = validate_branch_params(segment, params)
    segment.step = step

    background = build_background(frames, mask, seed=params.seed)
    flow = lk_flow(params)

    first_pass = run_completion_once(
        frames, mask, segment, params, flow_fn=flow, background=background
    )
    second_pass = run_completion_once(
        frames, mask, segment, params, flow_fn=flow, background=background
    )
    repro_report = compare_completions(
        segment.start,
        first_pass["completed"],
        first_pass["result"].frame_scores,
        first_pass["result"].anomaly_frames,
        second_pass["completed"],
        second_pass["result"].frame_scores,
        second_pass["result"].anomaly_frames,
    )
    crosscheck = crosscheck_against_reference(
        frames,
        mask,
        segment,
        params,
        first_pass["completed"],
        first_pass["result"].frame_scores,
        background,
    )
    record = build_segment_record(
        meta, frames, segment, params, first_pass, repro_report, crosscheck
    )
    return record, first_pass["completed"]


def run_inspection(
    dataset_id: str,
    params: CompletionParams | None = None,
    store: IndexStore | None = None,
) -> dict[str, Any]:
    """Run detection + completion for every segment of a dataset.

    Successful segments are persisted immediately; a business rejection for one
    segment never rolls back records already saved for other segments.
    """
    store = store or IndexStore()
    meta, frames, mask = load_dataset_bundle(dataset_id)
    if params is None:
        params = CompletionParams(
            seed=int(meta.get("seed", CompletionParams.seed)),
            fps=float(meta.get("fps", CompletionParams.fps)),
        ).validate()
    else:
        params.validate()

    segments, detection_report = detect_gaps(frames, mask, params)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    inserted_completions: list[tuple[int, int, np.ndarray]] = []

    for segment in segments:
        segment_id = f"{dataset_id}_{segment.segment_id_suffix}"
        try:
            record, completed = process_segment(meta, frames, mask, segment, params)
            artifacts = save_segment_artifacts(segment_id, record, completed)
            record["artifacts"] = artifacts
            store.upsert(record)
            inserted_completions.append((segment.start, segment.end, completed))
            results.append(
                {
                    "segment_id": segment_id,
                    "status": "completed",
                    "branch": record["branch"],
                    "step_used": record["step_used"],
                    "start_frame": record["original_interval"]["start_frame"],
                    "end_frame": record["original_interval"]["end_frame"],
                    "length": record["original_interval"]["length"],
                    "verdict": record["verdict"],
                    "anomaly_frames": record["anomaly_frames"],
                    "reproducible": record["reproducibility"]["consistent"],
                    "flow_crosscheck_approved": record["flow_crosscheck"]["approved"],
                }
            )
        except Exception as exc:  # business rejection per segment
            from .errors import BusinessError

            if isinstance(exc, BusinessError):
                failure = {
                    "segment_id": segment_id,
                    "status": "rejected",
                    "start_frame": segment.start,
                    "end_frame": segment.end,
                    "branch": segment.branch,
                    "error": exc.to_payload(),
                }
                failures.append(failure)
            else:  # pragma: no cover - unexpected runtime error
                raise

    reconstructed_path: str | None = None
    if inserted_completions:
        reconstructed = frames.copy()
        for start, end, completed in inserted_completions:
            reconstructed[start:end + 1] = completed
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        reconstructed_file = OUTPUTS_DIR / f"{dataset_id}_reconstructed.npy"
        np.save(reconstructed_file, reconstructed.astype(np.uint8))
        reconstructed_path = str(reconstructed_file)
        for result in results:
            result["reconstructed_frames_npy"] = reconstructed_path

    return {
        "dataset_id": dataset_id,
        "params_snapshot": params.snapshot(),
        "reconstructed_frames_npy": reconstructed_path,
        "detection": {
            "n_segments": len(segments),
            "mask_runs": detection_report["mask_runs"],
            "score_runs": detection_report["score_runs"],
            "sharpness_floor": detection_report["sharpness_floor"],
            "median_intact_sharpness": detection_report["median_intact_sharpness"],
            "sharpness": detection_report["sharpness"],
            "frame_diff_edges": detection_report["frame_diff_edges"],
        },
        "completed": results,
        "failures": failures,
        "index_path": str(store.path),
        "status": "completed" if not failures else ("partial" if results else "failed"),
    }


def reverify_segment(segment_id: str, store: IndexStore | None = None) -> dict[str, Any]:
    """Re-run completion from the persisted parameter snapshot and compare."""
    store = store or IndexStore()
    record = store.get(segment_id)
    dataset_id = record["dataset_id"]
    meta, frames, mask = load_dataset_bundle(dataset_id)
    params = CompletionParams.from_dict(record["params_snapshot"])

    segments, _ = detect_gaps(frames, mask, params)
    target_start = int(record["original_interval"]["start_frame"])
    target_end = int(record["original_interval"]["end_frame"])
    segment = next(
        (seg for seg in segments if seg.start == target_start and seg.end == target_end),
        None,
    )
    if segment is None:
        from .errors import E_SEGMENT_NOT_FOUND, BusinessError

        raise BusinessError(
            E_SEGMENT_NOT_FOUND,
            f"当前掩码与索引记录的区间 [{target_start}, {target_end}] 不匹配",
            http_status=409,
            details={"segment_id": segment_id},
        )
    validate_reference_frames(segment, int(frames.shape[0]), mask)
    segment.step = validate_branch_params(segment, params)

    background = build_background(frames, mask, seed=params.seed)
    fresh = run_completion_once(
        frames, mask, segment, params, flow_fn=lk_flow(params), background=background
    )
    stored_completed = load_completed_frames(segment_id)
    comparison = compare_completions(
        segment.start,
        stored_completed,
        record["scores"],
        record["anomaly_frames"],
        fresh["completed"],
        fresh["result"].frame_scores,
        fresh["result"].anomaly_frames,
    )
    report = {
        "segment_id": segment_id,
        "dataset_id": dataset_id,
        "same_seed": bool(params.seed == record["params_snapshot"]["seed"]),
        "params_snapshot": params.snapshot(),
        "comparison": comparison,
        "fresh_verdict": fresh["result"].verdict,
        "stored_verdict": record["verdict"],
        "fresh_anomaly_frames": fresh["result"].anomaly_frames,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    record["last_reverify"] = jsonable(report)
    store.upsert(record)
    return jsonable(report)


def truth_motion_deviation(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    completed: np.ndarray,
    truth_vector: dict[str, float],
    flow_fn: Any | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Compare completed-frame adjacent flow against the independent truth vector.

    This helper is used by the acceptance script with the truth file; the main
    pipeline never calls it or reads truth.json.
    """
    if flow_fn is None:
        flow_fn = reference_flow()
    background = build_background(frames, mask, seed=seed)
    recon = frames.copy()
    recon[segment.start:segment.end + 1] = completed
    expected = np.array([float(truth_vector["dx"]), float(truth_vector["dy"])], dtype=np.float64)
    per_frame: list[dict[str, Any]] = []
    deviations: list[float] = []
    for global_frame in range(segment.start, segment.end + 1):
        flow = flow_fn(recon[global_frame - 1], recon[global_frame])
        support = foreground_mask_safe(recon[global_frame - 1], background)
        dx, dy, count = aggregate_motion(flow, support)
        deviation = float(np.hypot(dx - expected[0], dy - expected[1]))
        angle = float(np.degrees(np.arccos(np.clip(
            np.dot(np.array([dx, dy]), expected)
            / (np.hypot(dx, dy) * np.linalg.norm(expected) + 1e-12),
            -1, 1,
        ))))
        deviations.append(deviation)
        per_frame.append(
            {
                "global_frame": int(global_frame),
                "estimated_dx": round(dx, 4),
                "estimated_dy": round(dy, 4),
                "truth_dx": float(expected[0]),
                "truth_dy": float(expected[1]),
                "pixel_deviation": round(deviation, 4),
                "angle_error_deg": round(angle, 3),
                "support_pixels": count,
            }
        )
    return {
        "truth_vector": {"dx": float(expected[0]), "dy": float(expected[1])},
        "per_frame": per_frame,
        "max_pixel_deviation": round(max(deviations), 4),
        "mean_pixel_deviation": round(float(np.mean(deviations)), 4),
    }


def foreground_mask_safe(frame: np.ndarray, background: np.ndarray):
    from .imaging import foreground_mask

    return foreground_mask(frame, background, 38.0)
