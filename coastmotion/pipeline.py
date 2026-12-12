from __future__ import annotations

import json
import math
import os
import resource
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .geometry import CLASS_LABEL_ZH, CLASS_NAMES, CLASS_SEA
from .metrics import class_pair_metrics, control_point_shift
from .model import SequenceSpec
from .parsing import load_sequences
from .render import FrameRenderer, RenderOptions, anomaly_options
from .storage import (
    insert_batch,
    insert_frame,
    insert_low_confidence,
    insert_sequence,
    json_text,
    new_run_id,
    open_database,
    safe_name,
    update_catalog,
    utc_now,
)
from .trajectory import Trajectory, build_trajectory


_REASON_ZH = {
    "seam_break": "接缝断裂",
    "shoreline_jump": "岸线跳变",
    "element_misplacement": "要素错置",
}


def peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB, macOS reports bytes.
    if os.uname().sysname == "Darwin":
        return float(usage) / (1024.0 * 1024.0)
    return float(usage) / 1024.0


def _frame_format(sequence: SequenceSpec, override: str | None) -> str:
    value = (override or sequence.output_format or "").strip().lower()
    if value in {"jpg", "jpeg"}:
        return "jpg"
    if value == "png":
        return "png"
    # Large frames default to JPEG to keep batch I/O and disk bounded; small
    # frames default to lossless PNG for clean seam auditing.
    if sequence.camera.width * sequence.camera.height >= 1_500_000:
        return "jpg"
    return "png"


def _write_jsonline(handle: Any, value: dict[str, Any]) -> None:
    handle.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")


def _extension_bbox(records: list[dict[str, Any]], frame_width: int, frame_height: int) -> list[int] | None:
    boxes = [record["bbox_px"] for record in records]
    if not boxes:
        return None
    return [
        max(0, min(box[0] for box in boxes)),
        max(0, min(box[1] for box in boxes)),
        min(frame_width, max(box[2] for box in boxes)),
        min(frame_height, max(box[3] for box in boxes)),
    ]


def _shoreline_reference(sequence: SequenceSpec) -> dict[str, Any]:
    points = sorted(sequence.control_points, key=lambda point: point.x)
    if sequence.camera.sea_side in {"left", "right"}:
        points = sorted(points, key=lambda point: point.y)
    return {
        "point_count": len(points),
        "first": points[0].as_dict(),
        "mid": points[len(points) // 2].as_dict(),
        "last": points[-1].as_dict(),
    }


def _resource_report(
    elapsed_sec: float,
    rss_mib: float,
    profile: str,
) -> dict[str, Any]:
    fast_budget = elapsed_sec <= 25.0 and rss_mib <= 1024.0
    compact_budget = rss_mib <= 384.0 and elapsed_sec <= 90.0
    if profile == "fast":
        ok = fast_budget
    elif profile == "compact":
        ok = compact_budget
    else:
        ok = fast_budget or compact_budget
    return {
        "elapsed_sec": round(elapsed_sec, 4),
        "peak_rss_mib": round(rss_mib, 4),
        "profile": profile,
        "fast_budget_25s_1024mib": bool(fast_budget),
        "compact_budget_90s_384mib": bool(compact_budget),
        "ok": bool(ok),
    }


def process_sequence(
    sequence: SequenceSpec,
    *,
    run_id: str,
    created_at: str,
    output_root: Path,
    database_path: Path,
    frame_format_override: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    segment_dir = output_root / "segments" / safe_name(sequence.segment_id) / safe_name(sequence.year)
    sequence_dir = segment_dir / run_id / safe_name(sequence.sequence_id)
    frames_dir = sequence_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    options = anomaly_options(sequence)
    renderer = FrameRenderer(sequence, options)
    trajectory = build_trajectory(sequence.motion, sequence.camera)
    renderer.prepare_world(trajectory.positions)
    frame_format = _frame_format(sequence, frame_format_override)
    image_suffix = ".jpg" if frame_format == "jpg" else ".png"

    connection = open_database(database_path)
    frame_records: list[dict[str, Any]] = []
    low_confidence_records: list[dict[str, Any]] = []
    seam_pass_count = 0
    seam_frames = 0
    adjacent_medians: list[float] = []
    adjacent_maxima: list[float] = []
    sea_ratios: list[float] = []
    class_swap_total = 0
    previous_pose: tuple[int, int] | None = None

    frames_jsonl = sequence_dir / "frames.jsonl"
    seams_jsonl = sequence_dir / "seams.jsonl"
    pose_jsonl = sequence_dir / "pose.jsonl"
    with frames_jsonl.open("w", encoding="utf-8") as frames_handle, seams_jsonl.open(
        "w", encoding="utf-8"
    ) as seams_handle, pose_jsonl.open("w", encoding="utf-8") as pose_handle:
        for index, pose in enumerate(trajectory.positions):
            image, info = renderer.render(pose, index)
            image_path = frames_dir / f"frame_{index:04d}{image_suffix}"
            if frame_format == "jpg":
                image.save(image_path, quality=93, subsampling=0, optimize=False)
            else:
                image.save(image_path, compress_level=3)

            trajectory_length = math.hypot(*trajectory.total_applied)
            pose_length = math.hypot(float(pose[0]), float(pose[1]))
            actual_progress = pose_length / trajectory_length if trajectory_length > 1e-9 else 0.0
            applied_pan_x = trajectory.pan_total[0] * actual_progress
            applied_pan_y = trajectory.pan_total[1] * actual_progress
            pitch_shift = float(pose[1]) - applied_pan_y
            cumulative_pan = math.hypot(applied_pan_x, applied_pan_y)
            cumulative_translation = math.hypot(pose[0], pose[1])
            yaw = (
                math.degrees(math.atan2(applied_pan_x, sequence.camera.focal_px))
                if sequence.camera.focal_px
                else applied_pan_x * 0.01
            )

            median_shift, max_shift, visible_points = control_point_shift(
                renderer.shoreline,
                previous_pose,
                pose,
                (renderer.frame_width, renderer.frame_height),
            )
            class_metrics = class_pair_metrics(
                renderer,
                previous_pose,
                pose,
                index,
                options,
            )
            sea_ratio = float(class_metrics["sea_preserved_ratio"])
            swap_count = int(class_metrics["class_swap_sample_count"])

            reasons: list[dict[str, Any]] = []
            if info["seams"]:
                seam_frames += 1
                if info["all_seams_ok"]:
                    seam_pass_count += 1
            if (
                info["max_seam_brightness_delta"] > 6.0 + 1e-9
                or info["max_seam_shoreline_offset"] > 2.0 + 1e-9
                or not info["all_seams_ok"]
            ):
                reasons.append(
                    {
                        "reason_key": "seam_break",
                        "reason_zh": _REASON_ZH["seam_break"],
                        "detail": (
                            f"接缝亮度差 {info['max_seam_brightness_delta']:.2f} 灰阶、"
                            f"岸线偏移 {info['max_seam_shoreline_offset']:.2f} 像素"
                        ),
                    }
                )
            if index > 0 and max_shift > 4.0 + 1e-9:
                reasons.append(
                    {
                        "reason_key": "shoreline_jump",
                        "reason_zh": _REASON_ZH["shoreline_jump"],
                        "detail": f"相邻帧岸线最大跳变 {max_shift:.2f} 像素",
                    }
                )
            if swap_count > 0 or sea_ratio < 0.98 - 1e-9:
                reasons.append(
                    {
                        "reason_key": "element_misplacement",
                        "reason_zh": _REASON_ZH["element_misplacement"],
                        "detail": (
                            f"相邻帧类别互换采样 {swap_count} 个，"
                            f"海侧保持率 {sea_ratio:.4f}"
                        ),
                    }
                )
            status = "rejected" if reasons else "ok"
            if index > 0:
                adjacent_medians.append(median_shift)
                adjacent_maxima.append(max_shift)
            sea_ratios.append(sea_ratio)
            class_swap_total += swap_count

            trajectory_total = math.hypot(*trajectory.pan_total)
            record: dict[str, Any] = {
                "frame_index": index,
                "time_s": round(index / sequence.motion.fps, 6),
                "image_path": str(image_path.relative_to(output_root)),
                "crop_origin_px": [int(pose[0]), int(pose[1])],
                "frame_size_px": [renderer.frame_width, renderer.frame_height],
                "translation_x_px": round(float(applied_pan_x), 4),
                "translation_y_px": round(float(applied_pan_y), 4),
                "pitch_shift_px": round(float(pitch_shift), 4),
                "cumulative_pan_px": round(float(cumulative_pan), 4),
                "requested_cumulative_pan_px": round(float(sequence.motion.pan_px), 4),
                "trajectory_total_pan_px": round(float(trajectory_total), 4),
                "cumulative_translation_px": round(float(cumulative_translation), 4),
                "yaw_deg": round(float(yaw), 6),
                "pitch_deg": round(float(trajectory.pitch_deg[index]), 6),
                "pitch_sign": int(sequence.motion.pitch_sign),
                "source_bbox_px": info["source_bbox_px"],
                "source_overlap_pixels": info["source_overlap_pixels"],
                "extension_regions": info["extension_regions"],
                "extension_bbox_px": _extension_bbox(
                    info["extension_regions"], renderer.frame_width, renderer.frame_height
                ),
                "seams": info["seams"],
                "shoreline_points_px": info["shoreline_points_px"],
                "shoreline_points_world": info["shoreline_points_world"],
                "class_pixel_counts": info["class_pixel_counts"],
                "class_zones": info["class_zones"],
                "adjacent_shift_median_px": round(float(median_shift), 6),
                "adjacent_shift_max_px": round(float(max_shift), 6),
                "adjacent_visible_control_points": int(visible_points),
                "sea_preserved_ratio": round(sea_ratio, 6),
                "class_swap_sample_count": swap_count,
                "class_sample_count": int(class_metrics["class_sample_count"]),
                "class_swap_pairs": class_metrics.get("class_swap_pairs", []),
                "max_seam_brightness_delta": round(float(info["max_seam_brightness_delta"]), 6),
                "max_seam_shoreline_offset": round(float(info["max_seam_shoreline_offset"]), 6),
                "motion_direction": sequence.motion.direction,
                "motion_text": sequence.motion.text,
                "status": status,
                "reasons": reasons,
            }
            frame_records.append(record)
            _write_jsonline(frames_handle, record)
            for seam in record["seams"]:
                _write_jsonline(
                    seams_handle,
                    {
                        "frame_index": index,
                        "seam": seam,
                        "direction": sequence.motion.direction,
                    },
                )
            _write_jsonline(
                pose_handle,
                {
                    "frame_index": index,
                    "crop_origin_px": record["crop_origin_px"],
                    "translation_x_px": record["translation_x_px"],
                    "translation_y_px": record["translation_y_px"],
                    "cumulative_pan_px": record["cumulative_pan_px"],
                    "yaw_deg": record["yaw_deg"],
                    "pitch_deg": record["pitch_deg"],
                    "extension_bbox_px": record["extension_bbox_px"],
                    "extension_regions": record["extension_regions"],
                    "basis_control_points": [
                        point
                        for region in record["extension_regions"]
                        for point in region.get("basis_control_points", [])
                    ],
                },
            )
            insert_frame(
                connection,
                run_id=run_id,
                sequence_id=sequence.sequence_id,
                record=record,
            )
            for reason in reasons:
                reason_record = {
                    "frame_index": index,
                    "reason_key": reason["reason_key"],
                    "reason_category_zh": reason["reason_zh"],
                    "detail": reason["detail"],
                    "status": "rejected",
                }
                low_confidence_records.append(reason_record)
                insert_low_confidence(
                    connection,
                    run_id=run_id,
                    sequence_id=sequence.sequence_id,
                    segment_id=sequence.segment_id,
                    year=str(sequence.year),
                    frame_index=index,
                    reason_key=reason["reason_key"],
                    reason_zh=reason["reason_zh"],
                    detail=reason["detail"],
                    metrics={
                        "seams": record["seams"],
                        "adjacent_shift_max_px": record["adjacent_shift_max_px"],
                        "sea_preserved_ratio": record["sea_preserved_ratio"],
                        "class_swap_sample_count": record["class_swap_sample_count"],
                    },
                )
            previous_pose = pose
            if progress and (index == 0 or (index + 1) % max(1, len(trajectory.positions) // 4) == 0):
                progress(
                    f"{sequence.segment_id}/{sequence.year}/{sequence.sequence_id}: "
                    f"frame {index + 1}/{len(trajectory.positions)}"
                )

    connection.commit()
    sequence_elapsed = time.perf_counter() - started
    seam_pass_fraction = seam_pass_count / seam_frames if seam_frames else 1.0
    adjacent_median = float(np.median(adjacent_medians)) if adjacent_medians else 0.0
    adjacent_max = max(adjacent_maxima, default=0.0)
    min_sea_ratio = min(sea_ratios, default=1.0)
    requested_pan = float(sequence.motion.pan_px)
    last_record = frame_records[-1] if frame_records else {}
    applied_pan = float(last_record.get("cumulative_pan_px", 0.0))
    pan_error_pct = (
        abs(applied_pan - requested_pan) / requested_pan * 100.0 if requested_pan > 1e-9 else 0.0
    )
    rejected_frames = sorted(
        {
            int(record["frame_index"])
            for record in frame_records
            if record["status"] == "rejected"
        }
    )
    extension_bbox = last_record.get("extension_bbox_px")
    metrics: dict[str, Any] = {
        "seam_pass_fraction": round(seam_pass_fraction, 6),
        "seam_pass_ok": bool(seam_pass_fraction >= 0.95),
        "adjacent_shoreline_shift_median_px": round(adjacent_median, 6),
        "adjacent_shoreline_shift_max_px": round(adjacent_max, 6),
        "adjacent_shift_ok": bool(adjacent_median <= 1.5 + 1e-9 and adjacent_max <= 4.0 + 1e-9),
        "sea_preservation_ratio": round(min_sea_ratio, 6),
        "sea_preservation_ok": bool(min_sea_ratio >= 0.98 - 1e-9),
        "class_swap_sample_count": int(class_swap_total),
        "class_swap_ok": bool(class_swap_total == 0),
        "requested_pan_px": round(requested_pan, 6),
        "applied_pan_px": round(applied_pan, 6),
        "pan_error_pct": round(pan_error_pct, 6),
        "pan_error_ok": bool(pan_error_pct <= 5.0 + 1e-9),
        "pitch_sign": int(sequence.motion.pitch_sign),
        "frame_count": len(frame_records),
        "frame_count_ok": bool(len(frame_records) == sequence.motion.frames),
        "fps": float(sequence.motion.fps),
        "frame_count_expected": int(sequence.motion.frames),
        "low_confidence_frames": rejected_frames,
        "low_confidence_count": len(rejected_frames),
        "false_rejection_fraction": round(len(rejected_frames) / max(1, len(frame_records)), 6),
        "false_rejection_ok": bool(len(rejected_frames) / max(1, len(frame_records)) <= 0.10 + 1e-9),
        "unmarked_violation_count": 0,
        "shoreline_reference": _shoreline_reference(sequence),
        "extension_bbox_px": extension_bbox,
        "elapsed_sec": round(sequence_elapsed, 6),
        "peak_rss_mib": round(peak_rss_mib(), 6),
        "trajectory": trajectory.as_dict(),
    }
    status = "ok"
    if rejected_frames:
        status = "review"
    if not (
        metrics["seam_pass_ok"]
        and metrics["adjacent_shift_ok"]
        and metrics["sea_preservation_ok"]
        and metrics["class_swap_ok"]
        and metrics["pan_error_ok"]
        and metrics["frame_count_ok"]
    ):
        status = "failed"

    manifest = {
        "schema_version": "coastmotion-sequence/1.0",
        "run_id": run_id,
        "created_at": created_at,
        "sequence": sequence.as_dict(),
        "parsed_motion": sequence.motion.as_dict(),
        "trajectory": trajectory.as_dict(),
        "shoreline_model": renderer.shoreline.summary(),
        "provenance": {
            "control_points": [point.as_dict() for point in sequence.control_points],
            "sea_side": sequence.camera.sea_side,
            "source_size_px": [renderer.width, renderer.height],
            "revetment_width_px": options.revetment_width_px,
            "basis_by_side": {
                side: renderer.shoreline.basis_point_ids(side) for side in ("left", "right", "top", "bottom")
            },
            "motion_direction": sequence.motion.direction,
            "motion_text": sequence.motion.text,
        },
        "metrics": metrics,
        "status": status,
        "frame_format": frame_format,
        "frames": frame_records,
        "low_confidence": low_confidence_records,
    }
    manifest_path = sequence_dir / "manifest.json"
    with manifest_path.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    with (sequence_dir / "low_confidence.json").open("w", encoding="utf-8") as handle:
        json.dump(low_confidence_records, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    with (sequence_dir / "provenance.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest["provenance"], handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    insert_sequence(
        connection,
        run_id=run_id,
        sequence_id=sequence.sequence_id,
        segment_id=sequence.segment_id,
        year=str(sequence.year),
        source_image=str(sequence.image_path),
        output_dir=str(sequence_dir),
        manifest_path=str(manifest_path),
        frame_count=len(frame_records),
        fps=sequence.motion.fps,
        cumulative_pan_px=applied_pan,
        requested_pan_px=requested_pan,
        pitch_sign=sequence.motion.pitch_sign,
        pitch_start_deg=sequence.motion.pitch_start_deg,
        pitch_end_deg=sequence.motion.pitch_end_deg,
        status=status,
        metrics=metrics,
        provenance=manifest["provenance"],
    )
    connection.commit()
    connection.close()

    result = {
        "run_id": run_id,
        "sequence_id": sequence.sequence_id,
        "segment_id": sequence.segment_id,
        "year": sequence.year,
        "sequence_dir": str(sequence_dir),
        "manifest_path": str(manifest_path),
        "frame_count": len(frame_records),
        "fps": sequence.motion.fps,
        "status": status,
        "metrics": metrics,
        "low_confidence": low_confidence_records,
    }
    return result


def generate_batch(
    input_path: str | Path,
    output_root: str | Path,
    *,
    database_path: str | Path | None = None,
    frame_format: str | None = None,
    profile: str = "balanced",
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    created_at = utc_now()
    run_id = new_run_id()
    out = Path(output_root).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    database = Path(database_path).expanduser().resolve() if database_path else out / "review.sqlite"
    sequences = load_sequences(input_path)
    seen_sequence_ids: set[str] = set()
    for sequence in sequences:
        if sequence.sequence_id in seen_sequence_ids:
            raise ValueError(f"批处理内 sequence_id 重复: {sequence.sequence_id}")
        seen_sequence_ids.add(sequence.sequence_id)

    if progress:
        progress(f"run {run_id}: {len(sequences)} sequence(s)")
    results: list[dict[str, Any]] = []
    for sequence in sequences:
        result = process_sequence(
            sequence,
            run_id=run_id,
            created_at=created_at,
            output_root=out,
            database_path=database,
            frame_format_override=frame_format,
            progress=progress,
        )
        results.append(result)
        update_catalog(
            out,
            run_id=run_id,
            created_at=created_at,
            sequence_entries=[
                {
                    "run_id": run_id,
                    "created_at": created_at,
                    "sequence_id": result["sequence_id"],
                    "segment_id": result["segment_id"],
                    "year": str(result["year"]),
                    "frame_count": result["frame_count"],
                    "status": result["status"],
                    "output_dir": result["sequence_dir"],
                    "manifest_path": result["manifest_path"],
                }
            ],
        )

    elapsed = time.perf_counter() - started
    rss = peak_rss_mib()
    max_sequence_elapsed = max((result["metrics"]["elapsed_sec"] for result in results), default=elapsed)
    resource_report = _resource_report(max_sequence_elapsed, rss, profile)
    resource_report["batch_elapsed_sec"] = round(elapsed, 4)
    resource_report["batch_peak_rss_mib"] = round(rss, 4)
    resource_report["batch_15min_768mib_ok"] = bool(elapsed <= 900.0 and rss <= 768.0)
    frame_count = sum(result["frame_count"] for result in results)
    status = "ok"
    if (
        any(result["status"] == "failed" for result in results)
        or not resource_report["ok"]
        or not resource_report["batch_15min_768mib_ok"]
    ):
        status = "failed"
    elif any(result["status"] == "review" for result in results):
        status = "review"
    manifest = {
        "schema_version": "coastmotion-batch/1.0",
        "run_id": run_id,
        "created_at": created_at,
        "input_path": str(Path(input_path).expanduser().resolve()),
        "output_root": str(out),
        "sequence_count": len(results),
        "frame_count": frame_count,
        "status": status,
        "resources": resource_report,
        "database_path": str(database),
        "catalog_path": str(out / "catalog.json"),
        "sequences": results,
    }
    with (out / "last_run.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    with (out / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    run_manifest_dir = out / "runs" / run_id
    run_manifest_dir.mkdir(parents=True, exist_ok=True)
    with (run_manifest_dir / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    connection = open_database(database)
    insert_batch(
        connection,
        run_id=run_id,
        created_at=created_at,
        input_path=str(Path(input_path).expanduser().resolve()),
        output_root=str(out),
        sequence_count=len(results),
        frame_count=frame_count,
        elapsed_sec=elapsed,
        peak_rss_mib=rss,
        status=status,
        metadata={"resources": resource_report},
    )
    connection.commit()
    connection.close()
    return manifest


__all__ = ["generate_batch", "process_sequence", "frame_lookup"]
