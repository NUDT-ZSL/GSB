"""End-to-end orchestration for generation, incremental work, and resume."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    FrameConfig,
    PIPELINE_VERSION,
    default_paths,
    validate_frame_config,
    validate_frame_range,
)
from .db import Repository, utc_now
from .errors import PipelineError, from_value_error
from .features import estimate_translation
from .imaging import read_png, write_png
from .metrics import evaluate_quality
from .rolling_shutter import (
    estimate_and_correct,
    estimate_horizontal_edges,
    estimate_readout_seconds,
    estimate_row_slopes,
)
from .stabilization import stabilize_frame
from .synthetic import generate_fixtures, load_metadata


def fixture_signature(metadata: dict[str, Any], fixtures_dir: Path) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode())
    for frame in metadata["frames"]:
        for key in ("distorted_file", "ideal_file"):
            data = (fixtures_dir / frame[key]).read_bytes()
            digest.update(frame[key].encode())
            digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def _new_run_id() -> str:
    stamp = utc_now().replace("-", "").replace(":", "").replace("T", "-")
    stamp = stamp.split(".")[0]
    return f"run-{stamp}-{uuid.uuid4().hex[:8]}"


def _repo(root: Path | None = None) -> tuple[dict[str, Path], Repository]:
    paths = default_paths(root)
    return paths, Repository(paths["database"])


def ensure_fixtures(
    root: Path | None = None,
    seed: int | None = None,
    frame_count: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    try:
        metadata = load_metadata(root)
        if force or (seed is not None and int(seed) != int(metadata["seed"])):
            metadata = generate_fixtures(
                root,
                seed=int(seed) if seed is not None else int(metadata["seed"]),
                frame_count=int(frame_count)
                if frame_count is not None
                else int(metadata["frame_count"]),
                width=int(metadata["width"]),
                height=int(metadata["height"]),
                fps=float(metadata["fps"]),
                readout_seconds=float(metadata["readout"]["row_readout_seconds"]),
                force=True,
            )
        elif frame_count is not None and int(frame_count) != int(metadata["frame_count"]):
            metadata = generate_fixtures(
                root,
                seed=int(metadata["seed"]),
                frame_count=int(frame_count),
                width=int(metadata["width"]),
                height=int(metadata["height"]),
                fps=float(metadata["fps"]),
                readout_seconds=float(metadata["readout"]["row_readout_seconds"]),
                force=True,
            )
        return metadata
    except FileNotFoundError:
        return generate_fixtures(
            root,
            seed=seed if seed is not None else 20261129,
            frame_count=frame_count if frame_count is not None else 20,
            force=True,
        )


def _derive_configs(
    metadata: dict[str, Any],
    base_configs: list[dict[str, Any]] | None,
    raw_patch: dict[str, Any],
    start: int | None,
    end: int | None,
) -> list[dict[str, Any]]:
    count = int(metadata["frame_count"])
    configs = (
        [dict(item) for item in base_configs]
        if base_configs is not None
        else [
            FrameConfig(
                target_width=int(metadata["width"]),
                target_height=int(metadata["height"]),
            ).to_dict()
            for _ in range(count)
        ]
    )
    if start is None:
        start = 0
    if end is None:
        end = count - 1
    start, end = validate_frame_range(start, end, count)
    for index in range(start, end + 1):
        current = FrameConfig.from_dict(configs[index])
        try:
            configs[index] = validate_frame_config(raw_patch, current).to_dict()
        except ValueError as exc:
            raise from_value_error(exc) from exc
    return configs


def _create_run(
    paths: dict[str, Path],
    repository: Repository,
    metadata: dict[str, Any],
    configs: list[dict[str, Any]],
    run_kind: str,
    baseline_run_id: str | None,
    signature: str,
) -> tuple[str, Path]:
    run_id = _new_run_id()
    output_dir = paths["runs"] / run_id
    for subdir in ("corrected", "stabilized", "final"):
        (output_dir / subdir).mkdir(parents=True, exist_ok=True)
    repository.create_run(
        run_id=run_id,
        run_kind=run_kind,
        seed=int(metadata["seed"]),
        frame_count=int(metadata["frame_count"]),
        source_width=int(metadata["width"]),
        source_height=int(metadata["height"]),
        baseline_run_id=baseline_run_id,
        fixture_signature=signature,
        output_dir=str(output_dir),
        frame_configs=configs,
    )
    return run_id, output_dir


def _copy_reused_frame(
    repository: Repository,
    base_record: dict[str, Any],
    run_id: str,
    output_dir: Path,
) -> None:
    index = int(base_record["frame_index"])
    paths = dict(base_record["paths"] or {})
    for key, subdir, suffix in (
        ("corrected", "corrected", "corrected"),
        ("stabilized", "stabilized", "stabilized"),
        ("final", "final", "final"),
    ):
        source = Path(paths[key])
        if not source.exists():
            raise PipelineError(
                "REUSE_SOURCE_MISSING",
                f"reuse source for frame {index} is missing: {source}",
                409,
            )
        destination = output_dir / subdir / f"frame_{index:04d}_{suffix}.png"
        shutil.copy2(source, destination)
        paths[key] = str(destination)
    record = {
        "config": base_record["config"],
        "status": "complete",
        "motion": base_record["motion"],
        "trajectory": base_record["trajectory"],
        "row_timing": base_record["row_timing"],
        "row_offsets": base_record["row_offsets"],
        "correction": base_record["correction"],
        "transform": base_record["transform"],
        "quality": base_record["quality"],
        "delivery": base_record["delivery"],
        "paths": paths,
        "truth_validation": base_record["truth_validation"],
        "reused": True,
        "source_run_id": base_record["run_id"],
        "source_frame_index": index,
    }
    repository.save_frame(run_id, index, record)


def _compact_motion(motion: dict[str, Any]) -> dict[str, Any]:
    compact = dict(motion)
    matches = compact.get("match_points") or []
    compact["match_points_sample"] = matches[:12]
    compact.pop("match_points", None)
    compact.pop("inlier_flags", None)
    return compact


def _anchored_path_y(
    parts: dict[str, float],
    velocity_y: float,
    readout_seconds: float,
    fps: float,
    height: int,
) -> float:
    reference_top = float(parts["reference_top"])
    current_top = float(parts["current_top"])
    reference_readout = float(parts["reference_readout"])
    reference_velocity = float(parts["reference_velocity_y"])
    rolling_term = (
        velocity_y * readout_seconds * current_top
        - reference_velocity * reference_readout * reference_top
    ) * fps / max(1, height - 1)
    return (reference_top - current_top) - rolling_term


def _process_one_frame(
    repository: Repository,
    run_id: str,
    output_dir: Path,
    fixtures_dir: Path,
    metadata: dict[str, Any],
    frame_index: int,
    config: dict[str, Any],
    previous_record: dict[str, Any] | None,
    path_history: list[dict[str, Any]],
) -> dict[str, Any]:
    frame_truth = metadata["frames"][frame_index]
    distorted_path = fixtures_dir / frame_truth["distorted_file"]
    ideal_path = fixtures_dir / frame_truth["ideal_file"]
    distorted = read_png(distorted_path)
    ideal = read_png(ideal_path)
    height, width = distorted.shape[:2]
    roi = [
        int(width * 0.14),
        int(height * 0.08),
        int(width * 0.93),
        int(height * 0.93),
    ]

    current_edge_info = estimate_row_slopes(distorted)
    current_edge_info.update(estimate_horizontal_edges(distorted))

    def _edge_center(info: dict[str, Any]) -> float:
        return 0.5 * (
            float(info["left_edge"]["intercept"])
            + float(info["right_edge"]["intercept"])
        )

    next_image: np.ndarray | None = None
    next_motion: dict[str, Any] | None = None
    next_edge_info: dict[str, Any] | None = None
    if frame_index + 1 < int(metadata["frame_count"]):
        next_image = read_png(
            fixtures_dir / metadata["frames"][frame_index + 1]["distorted_file"]
        )
        next_motion = estimate_translation(
            distorted, next_image, roi=tuple(roi)
        )
        next_edge_info = estimate_row_slopes(next_image)
        next_edge_info.update(estimate_horizontal_edges(next_image))

    if previous_record is not None:
        previous_image = read_png(
            fixtures_dir
            / metadata["frames"][frame_index - 1]["distorted_file"]
        )
        motion = estimate_translation(
            previous_image,
            distorted,
            roi=tuple(roi),
            prior=(
                float(previous_record["motion"]["dx"]),
                float(previous_record["motion"]["dy"]),
            ),
        )
    else:
        reference_confidence = (
            float(next_motion["confidence"]) if next_motion else 1.0
        )
        reference_reason = (
            next_motion["fallback_reason"] if next_motion else "single_frame_reference"
        )
        motion = {
            "dx": 0.0,
            "dy": 0.0,
            "confidence": reference_confidence,
            "low_confidence": False,
            "fallback_reason": reference_reason,
            "reference_frame": True,
            "reference_velocity": {
                "dx": float(next_motion["dx"]) if next_motion else 0.0,
                "dy": float(next_motion["dy"]) if next_motion else 0.0,
            },
            "match_count": 0,
            "inlier_count": 0,
            "feature_count_previous": 0,
            "feature_count_current": 0,
        }

    if previous_record is not None:
        previous_correction = previous_record.get("correction") or {}
        previous_left = previous_correction.get("left_edge")
        previous_right = previous_correction.get("right_edge")
        if previous_left is not None and previous_right is not None:
            motion["feature_dx"] = float(motion["dx"])
            motion["dx"] = 0.5 * (
                float(previous_left["intercept"])
                + float(previous_right["intercept"])
            ) - _edge_center(current_edge_info)
            motion["dx_source"] = "product_edge_intercept"
        else:
            motion["dx_source"] = "feature_motion"
        previous_top = previous_correction.get("top_edge_y")
        current_top = current_edge_info.get("top_edge_y")
        if previous_top is not None and current_top is not None:
            motion["feature_dy"] = float(motion["dy"])
            motion["dy"] = float(previous_top) - float(current_top)
            motion["dy_source"] = "product_edge_intercept"
        else:
            motion["dy_source"] = "feature_motion"
    if next_motion is not None and next_edge_info is not None:
        next_motion["feature_dx"] = float(next_motion["dx"])
        next_motion["dx"] = _edge_center(current_edge_info) - _edge_center(
            next_edge_info
        )
        current_top = current_edge_info.get("top_edge_y")
        next_top = next_edge_info.get("top_edge_y")
        if current_top is not None and next_top is not None:
            next_motion["feature_dy"] = float(next_motion["dy"])
            next_motion["dy"] = float(current_top) - float(next_top)

    if previous_record is not None:
        if next_motion is not None:
            row_velocity = (
                (float(motion["dx"]) + float(next_motion["dx"])) * 0.5,
                (float(motion["dy"]) + float(next_motion["dy"])) * 0.5,
            )
        else:
            row_velocity = (float(motion["dx"]), float(motion["dy"]))
        path_confidence = min(
            float(previous_record["trajectory"].get("confidence", 1.0)),
            float(motion["confidence"]),
        )
    else:
        row_velocity = (
            (float(next_motion["dx"]), float(next_motion["dy"]))
            if next_motion is not None
            else (0.0, 0.0)
        )
        path_confidence = float(motion["confidence"])

    provisional_readout = estimate_readout_seconds(
        float(current_edge_info["row_dx_slope"]),
        float(row_velocity[0]),
        height,
        float(metadata["fps"]),
    )["readout_seconds"]
    anchor_parts: dict[str, Any] | None = None
    if previous_record is not None and path_history:
        reference = path_history[0]
        reference_correction = reference.get("correction") or {}
        reference_left = reference_correction.get("left_edge")
        reference_right = reference_correction.get("right_edge")
        reference_top = reference_correction.get("top_edge_y")
        current_top = current_edge_info.get("top_edge_y")
        if reference_left is not None and reference_right is not None:
            reference_edge = 0.5 * (
                float(reference_left["intercept"])
                + float(reference_right["intercept"])
            )
            path_x = reference_edge - _edge_center(current_edge_info)
        else:
            path_x = float(previous_record["trajectory"]["x"]) + float(motion["dx"])
        if (
            reference_top is not None
            and current_top is not None
            and provisional_readout is not None
        ):
            reference_readout = (
                (reference.get("row_timing") or {}).get("row_readout_seconds")
                or provisional_readout
            )
            reference_velocity_y = float(
                reference["trajectory"].get("velocity_y_px_per_frame", 0.0)
            )
            anchor_parts = {
                "reference_top": float(reference_top),
                "current_top": float(current_top),
                "reference_readout": float(reference_readout),
                "reference_velocity_y": reference_velocity_y,
            }
            path_y = _anchored_path_y(
                anchor_parts,
                float(row_velocity[1]),
                float(provisional_readout),
                float(metadata["fps"]),
                height,
            )
        else:
            path_y = float(previous_record["trajectory"]["y"]) + float(motion["dy"])
    else:
        path_x, path_y = 0.0, 0.0
    trajectory = {
        "x": path_x,
        "y": path_y,
        "velocity_x_px_per_frame": row_velocity[0],
        "velocity_y_px_per_frame": row_velocity[1],
        "confidence": path_confidence,
    }

    corrected, correction_info = estimate_and_correct(
        distorted,
        row_velocity[0],
        row_velocity[1],
        float(metadata["fps"]),
        edge_info=current_edge_info,
    )
    if (
        anchor_parts is not None
        and correction_info.get("readout_seconds") is not None
    ):
        path_y = _anchored_path_y(
            anchor_parts,
            float(row_velocity[1]),
            float(correction_info["readout_seconds"]),
            float(metadata["fps"]),
            height,
        )
        trajectory["y"] = path_y
    corrected_path = output_dir / "corrected" / f"frame_{frame_index:04d}_corrected.png"
    write_png(corrected_path, corrected)

    frame_config = FrameConfig.from_dict(config)
    stabilization = stabilize_frame(
        corrected,
        {"x": path_x, "y": path_y},
        [
            {
                "x": float(record["trajectory"]["x"]),
                "y": float(record["trajectory"]["y"]),
            }
            for record in path_history
        ]
        + [{"x": path_x, "y": path_y}],
        frame_config,
        frame_truth,
        metadata["scene"],
    )
    stabilized_path = output_dir / "stabilized" / f"frame_{frame_index:04d}_stabilized.png"
    final_path = output_dir / "final" / f"frame_{frame_index:04d}_final.png"
    write_png(stabilized_path, stabilization["stabilized_image"])
    write_png(final_path, stabilization["final_image"])

    row_offsets = np.array(
        [
            [float(item["dx"]), float(item["dy"])]
            for item in correction_info["row_offsets"]
        ]
    )
    quality_record = {
        "trajectory": trajectory,
        "_row_offsets_array": row_offsets,
    }
    quality = evaluate_quality(
        stabilization["final_image"],
        ideal,
        frame_truth,
        quality_record,
        metadata.get("quality_limits"),
        fps=float(metadata["fps"]),
    )
    quality["critical_visible"] = stabilization["delivery"]["critical_visible"]
    quality["critical_min_coverage_ratio"] = stabilization["delivery"][
        "critical_min_coverage_ratio"
    ]
    quality["deliverable"] = bool(
        quality["passed"] and stabilization["delivery"]["deliverable"]
    )
    if not stabilization["delivery"]["critical_visible"]:
        quality["failures"].append("critical_region_cropped")
        quality["failure_sources"].append("motion_estimation_error")

    pose = frame_truth["pose"]
    true_delta = (
        (0.0, 0.0)
        if frame_index == 0
        else (
            float(metadata["frames"][frame_index]["pose"]["x"])
            - float(metadata["frames"][frame_index - 1]["pose"]["x"]),
            float(metadata["frames"][frame_index]["pose"]["y"])
            - float(metadata["frames"][frame_index - 1]["pose"]["y"]),
        )
    )
    estimated_readout = correction_info["readout_seconds"]
    true_readout = float(pose["row_readout_seconds"])
    readout_error = (
        None
        if estimated_readout is None
        else abs(float(estimated_readout) - true_readout) / true_readout
    )
    true_slope = (
        -float(pose["vx_px_per_frame"])
        * float(metadata["fps"])
        * true_readout
        / max(1, height - 1)
    )
    truth_validation = {
        "motion_delta_error_px": float(
            np.hypot(
                float(motion["dx"]) - true_delta[0],
                float(motion["dy"]) - true_delta[1],
            )
        )
        if frame_index > 0
        else 0.0,
        "trajectory_position_error_px": float(
            np.hypot(
                path_x - float(frame_truth["pose_relative_to_first"]["x"]),
                path_y - float(frame_truth["pose_relative_to_first"]["y"]),
            )
        ),
        "readout_relative_error": readout_error,
        "row_dx_slope_error": float(
            abs(float(correction_info["row_dx_slope"]) - true_slope)
        ),
        "ideal_line_straightness_px": quality["ideal_line_straightness_px"],
    }

    compact_motion = _compact_motion(motion)
    row_timing = {
        "frame_index": frame_index,
        "row_readout_seconds": correction_info["readout_seconds"],
        "row_time_seconds": (
            None
            if correction_info["readout_seconds"] is None
            else float(correction_info["readout_seconds"]) / max(1, height)
        ),
        "confidence": correction_info["readout_confidence"],
        "estimation_reason": correction_info["readout_reason"],
        "row_dx_slope": correction_info["row_dx_slope"],
        "row_dy_slope": correction_info["row_dy_slope"],
        "truth_readout_seconds": true_readout,
        "truth_row_dx_slope": true_slope,
    }
    correction = {
        "model": "row_varying_affine_translation",
        "interpolation": "bilinear",
        "row_dx_slope": correction_info["row_dx_slope"],
        "row_dy_slope": correction_info["row_dy_slope"],
        "left_edge": correction_info["left_edge"],
        "right_edge": correction_info["right_edge"],
        "top_edge_y": correction_info.get("top_edge_y"),
        "bottom_edge_y": correction_info.get("bottom_edge_y"),
        "top_edge_confidence": correction_info.get("top_edge_confidence"),
        "max_abs_dx": correction_info["max_abs_dx"],
        "max_abs_dy": correction_info["max_abs_dy"],
    }
    paths = {
        "distorted": str(distorted_path.resolve()),
        "ideal": str(ideal_path.resolve()),
        "corrected": str(corrected_path.resolve()),
        "stabilized": str(stabilized_path.resolve()),
        "final": str(final_path.resolve()),
    }
    return {
        "config": config,
        "status": "complete",
        "motion": compact_motion,
        "trajectory": trajectory,
        "row_timing": row_timing,
        "row_offsets": correction_info["row_offsets"],
        "correction": correction,
        "transform": stabilization["transform"],
        "quality": quality,
        "delivery": stabilization["delivery"],
        "paths": paths,
        "truth_validation": truth_validation,
        "reused": False,
        "source_run_id": None,
        "source_frame_index": None,
    }


def _summarize(
    repository: Repository,
    run_id: str,
) -> dict[str, Any]:
    run = repository.get_run(run_id)
    if run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {run_id} does not exist", 404)
    frames = repository.list_frames(run_id)
    complete = [frame for frame in frames if frame["status"] == "complete"]
    quality_passed = [
        frame for frame in complete if bool((frame["quality"] or {}).get("passed"))
    ]
    deliverable = [
        frame for frame in complete if bool((frame["quality"] or {}).get("deliverable"))
    ]
    failed = [
        frame["frame_index"]
        for frame in complete
        if not bool((frame["quality"] or {}).get("deliverable"))
    ]
    readouts = [
        float(frame["row_timing"]["row_readout_seconds"])
        for frame in complete
        if frame["row_timing"]
        and frame["row_timing"].get("row_readout_seconds") is not None
    ]
    line_values = [
        float(frame["quality"]["line_straightness_px"])
        for frame in complete
        if frame["quality"]
    ]
    sharpness = [
        float(frame["quality"]["label_sharpness_ratio"])
        for frame in complete
        if frame["quality"]
    ]
    low_confidence = [
        frame["frame_index"]
        for frame in complete
        if bool((frame["motion"] or {}).get("low_confidence"))
    ]
    fallbacks = [
        frame["frame_index"]
        for frame in complete
        if bool((frame["transform"] or {}).get("window_fallback"))
    ]
    reuse = [frame for frame in complete if frame["reused"]]
    summary = {
        "run_id": run_id,
        "status": run["status"],
        "run_kind": run["run_kind"],
        "baseline_run_id": run["baseline_run_id"],
        "frame_count": int(run["frame_count"]),
        "complete_frames": len(complete),
        "pending_frames": sum(1 for frame in frames if frame["status"] != "complete"),
        "quality_passed_frames": len(quality_passed),
        "deliverable_frames": len(deliverable),
        "not_deliverable_frames": failed,
        "low_confidence_frames": low_confidence,
        "window_fallback_frames": fallbacks,
        "reused_frames": [frame["frame_index"] for frame in reuse],
        "reused_frame_count": len(reuse),
        "median_readout_seconds": float(np.median(readouts)) if readouts else None,
        "max_line_straightness_px": max(line_values) if line_values else None,
        "min_label_sharpness_ratio": min(sharpness) if sharpness else None,
        "all_deliverable": bool(
            complete
            and len(complete) == int(run["frame_count"])
            and len(deliverable) == len(complete)
        ),
    }
    return summary


def _execute_run(
    paths: dict[str, Path],
    repository: Repository,
    run_id: str,
    metadata: dict[str, Any],
    max_new_frames: int | None = None,
) -> dict[str, Any]:
    run = repository.get_run(run_id)
    if run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {run_id} does not exist", 404)
    expected_signature = fixture_signature(metadata, paths["fixtures"])
    if run["fixture_signature"] != expected_signature:
        raise PipelineError(
            "FIXTURE_MISMATCH",
            "fixture files no longer match the run signature",
            409,
        )
    if run["status"] == "complete":
        return _summarize(repository, run_id)
    repository.update_run(run_id, status="processing", error="")
    records = {frame["frame_index"]: frame for frame in repository.list_frames(run_id)}
    output_dir = Path(run["output_dir"])
    processed = 0
    try:
        for frame_index in range(int(run["frame_count"])):
            current = records.get(frame_index)
            if current is None:
                raise PipelineError(
                    "FRAME_NOT_FOUND", f"frame {frame_index} has no record", 409
                )
            if current["status"] == "complete":
                continue
            if max_new_frames is not None and processed >= int(max_new_frames):
                break
            previous = records.get(frame_index - 1) if frame_index > 0 else None
            if frame_index > 0 and (
                previous is None or previous["status"] != "complete"
            ):
                raise PipelineError(
                    "RESUME_GAP",
                    f"cannot process frame {frame_index} before frame {frame_index - 1}",
                    409,
                )
            path_history = [
                records[index]
                for index in range(frame_index)
                if records[index]["status"] == "complete"
            ]
            record = _process_one_frame(
                repository,
                run_id,
                output_dir,
                paths["fixtures"],
                metadata,
                frame_index,
                current["config"],
                previous,
                path_history,
            )
            repository.save_frame(run_id, frame_index, record)
            records[frame_index] = repository.get_frame(run_id, frame_index) or record
            processed += 1
            repository.add_event(
                run_id,
                "frame_complete",
                frame_index,
                {
                    "confidence": record["motion"]["confidence"],
                    "quality_passed": record["quality"]["passed"],
                    "deliverable": record["quality"]["deliverable"],
                },
            )
    except PipelineError:
        repository.update_run(
            run_id,
            status="paused",
            error="pipeline interrupted",
            summary=_summarize(repository, run_id),
        )
        raise
    except Exception as exc:
        repository.update_run(run_id, status="failed", error=str(exc))
        repository.add_event(run_id, "run_failed", detail={"error": str(exc)})
        raise

    counts = repository.frame_status_counts(run_id)
    pending = sum(count for status, count in counts.items() if status != "complete")
    status = "paused" if pending else "complete"
    summary = _summarize(repository, run_id)
    summary["newly_processed_frames"] = processed
    summary["status"] = status
    repository.update_run(run_id, status=status, summary=summary, error="")
    repository.add_event(
        run_id,
        "run_paused" if pending else "run_complete",
        detail={"newly_processed_frames": processed},
    )
    return _summarize(repository, run_id)


def start_full_run(
    root: Path | str | None = None,
    config_patch: dict[str, Any] | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    max_new_frames: int | None = None,
) -> dict[str, Any]:
    paths, repository = _repo(Path(root) if root else None)
    metadata = ensure_fixtures(Path(root) if root else None)
    configs = _derive_configs(
        metadata, None, config_patch or {}, start_frame, end_frame
    )
    signature = fixture_signature(metadata, paths["fixtures"])
    run_id, _ = _create_run(
        paths, repository, metadata, configs, "full", None, signature
    )
    return _execute_run(
        paths, repository, run_id, metadata, max_new_frames=max_new_frames
    )


def adjust_run(
    base_run_id: str,
    config_patch: dict[str, Any],
    start_frame: int,
    end_frame: int,
    root: Path | str | None = None,
    max_new_frames: int | None = None,
) -> dict[str, Any]:
    base_root = Path(root) if root else None
    paths, repository = _repo(base_root)
    metadata = ensure_fixtures(base_root)
    base_run = repository.get_run(base_run_id)
    if base_run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {base_run_id} does not exist", 404)
    if base_run["status"] != "complete":
        raise PipelineError(
            "RUN_NOT_COMPLETE",
            f"baseline run {base_run_id} is not complete",
            409,
        )
    signature = fixture_signature(metadata, paths["fixtures"])
    if base_run["fixture_signature"] != signature:
        raise PipelineError(
            "FIXTURE_MISMATCH",
            "baseline run belongs to a different generated fixture set",
            409,
        )
    start, end = validate_frame_range(
        start_frame, end_frame, int(metadata["frame_count"])
    )
    base_frames = repository.list_frames(base_run_id)
    if len(base_frames) != int(metadata["frame_count"]):
        raise PipelineError(
            "RECORD_CONFLICT", "baseline frame records are incomplete", 409
        )
    base_configs = [frame["config"] for frame in base_frames]
    configs = _derive_configs(
        metadata, base_configs, config_patch, start, end
    )
    run_id, output_dir = _create_run(
        paths, repository, metadata, configs, "incremental", base_run_id, signature
    )
    repository.add_event(
        run_id,
        "incremental_scope",
        detail={
            "start_frame": start,
            "end_frame": end,
            "reuse_start": 0,
            "reuse_end": start - 1 if start > 0 else None,
            "reuse_after": end + 1,
        },
    )
    for frame in base_frames:
        index = int(frame["frame_index"])
        if index < start or index > end:
            _copy_reused_frame(repository, frame, run_id, output_dir)
    repository.add_event(
        run_id,
        "reuse_complete",
        detail={
            "reused_frames": [
                int(frame["frame_index"])
                for frame in base_frames
                if int(frame["frame_index"]) < start
                or int(frame["frame_index"]) > end
            ]
        },
    )
    return _execute_run(
        paths, repository, run_id, metadata, max_new_frames=max_new_frames
    )


def resume_run(
    run_id: str,
    root: Path | str | None = None,
    max_new_frames: int | None = None,
) -> dict[str, Any]:
    base_root = Path(root) if root else None
    paths, repository = _repo(base_root)
    metadata = ensure_fixtures(base_root)
    run = repository.get_run(run_id)
    if run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {run_id} does not exist", 404)
    if run["status"] == "complete":
        return _summarize(repository, run_id)
    repository.add_event(
        run_id,
        "run_resumed",
        detail={"resume_frame": repository.resume_index(run_id)},
    )
    return _execute_run(
        paths, repository, run_id, metadata, max_new_frames=max_new_frames
    )


def full_recompute_from(
    source_run_id: str,
    root: Path | str | None = None,
    max_new_frames: int | None = None,
) -> dict[str, Any]:
    base_root = Path(root) if root else None
    paths, repository = _repo(base_root)
    metadata = ensure_fixtures(base_root)
    source = repository.get_run(source_run_id)
    if source is None:
        raise PipelineError(
            "RUN_NOT_FOUND", f"run {source_run_id} does not exist", 404
        )
    frames = repository.list_frames(source_run_id)
    configs = [frame["config"] for frame in frames]
    signature = fixture_signature(metadata, paths["fixtures"])
    run_id, _ = _create_run(
        paths, repository, metadata, configs, "full_recompute", source_run_id, signature
    )
    return _execute_run(
        paths, repository, run_id, metadata, max_new_frames=max_new_frames
    )


def _file_hash(path: str | None) -> str | None:
    if not path:
        return None
    file_path = Path(path)
    if not file_path.exists():
        return None
    return hashlib.sha256(file_path.read_bytes()).hexdigest()


def _compare_values(
    a: Any,
    b: Any,
    path: str,
    mismatches: list[dict[str, Any]],
) -> None:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            if a != b:
                mismatches.append({"field": path, "left": a, "right": b})
            return
        if abs(float(a) - float(b)) > 1e-9:
            mismatches.append({"field": path, "left": a, "right": b})
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            _compare_values(a.get(key), b.get(key), f"{path}.{key}", mismatches)
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            mismatches.append(
                {"field": path, "left": len(a), "right": len(b)}
            )
            return
        for index, (left, right) in enumerate(zip(a, b)):
            _compare_values(left, right, f"{path}[{index}]", mismatches)
        return
    if a != b:
        mismatches.append({"field": path, "left": a, "right": b})


def compare_runs(
    left_run_id: str,
    right_run_id: str,
    root: Path | str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> dict[str, Any]:
    _, repository = _repo(Path(root) if root else None)
    left_run = repository.get_run(left_run_id)
    right_run = repository.get_run(right_run_id)
    if left_run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {left_run_id} does not exist", 404)
    if right_run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {right_run_id} does not exist", 404)
    count = int(left_run["frame_count"])
    start = 0 if start_frame is None else int(start_frame)
    end = count - 1 if end_frame is None else int(end_frame)
    try:
        start, end = validate_frame_range(start, end, count)
    except ValueError as exc:
        raise from_value_error(exc) from exc
    per_frame: list[dict[str, Any]] = []
    all_identical = True
    for index in range(start, end + 1):
        left = repository.get_frame(left_run_id, index)
        right = repository.get_frame(right_run_id, index)
        mismatches: list[dict[str, Any]] = []
        if left is None or right is None:
            mismatches.append(
                {
                    "field": "record",
                    "left": left is not None,
                    "right": right is not None,
                }
            )
        else:
            for field in (
                "config",
                "motion",
                "trajectory",
                "row_timing",
                "row_offsets",
                "correction",
                "transform",
                "quality",
                "delivery",
            ):
                _compare_values(left[field], right[field], field, mismatches)
            if _file_hash((left["paths"] or {}).get("final")) != _file_hash(
                (right["paths"] or {}).get("final")
            ):
                mismatches.append(
                    {"field": "final_image_sha256", "left": "different", "right": "different"}
                )
        identical = not mismatches
        all_identical = all_identical and identical
        per_frame.append(
            {
                "frame_index": index,
                "identical": bool(identical),
                "mismatch_count": len(mismatches),
                "mismatches": mismatches[:20],
            }
        )
    return {
        "left_run_id": left_run_id,
        "right_run_id": right_run_id,
        "start_frame": start,
        "end_frame": end,
        "all_identical": bool(all_identical),
        "frames_compared": len(per_frame),
        "identical_frames": sum(frame["identical"] for frame in per_frame),
        "frames": per_frame,
    }


def get_run_report(
    run_id: str,
    root: Path | str | None = None,
) -> dict[str, Any]:
    _, repository = _repo(Path(root) if root else None)
    run = repository.get_run(run_id)
    if run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {run_id} does not exist", 404)
    frames = repository.list_frames(run_id)
    report = {
        "run": {
            key: value
            for key, value in run.items()
            if key not in {"summary_json"}
        },
        "summary": _summarize(repository, run_id),
        "frames": [
            {
                "frame_index": frame["frame_index"],
                "status": frame["status"],
                "reused": frame["reused"],
                "source_run_id": frame["source_run_id"],
                "config": frame["config"],
                "motion": frame["motion"],
                "trajectory": frame["trajectory"],
                "row_timing": frame["row_timing"],
                "transform": frame["transform"],
                "quality": frame["quality"],
                "delivery": frame["delivery"],
                "truth_validation": frame["truth_validation"],
                "paths": frame["paths"],
            }
            for frame in frames
        ],
    }
    return report
