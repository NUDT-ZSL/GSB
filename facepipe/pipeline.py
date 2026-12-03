"""End-to-end offline facial animation run and output writers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .animation import read_animation, write_animation
from .audio import (
    analyze_audio,
    build_condition_vectors,
    load_audio_tracks,
    load_emotion,
)
from .bind import check_all_frames, load_constraints
from .collision import Intersection, UniformGridDetector
from .correction import CorrectionResult, correct_sequence
from .errors import FacePipeError
from .motion import drive_pose
from .rig import Rig, load_mesh_and_rig, skin_sequence
from .util import (
    read_json,
    sha256_file,
    stratified_sample_indices,
    write_json,
    write_text,
)


@dataclass
class RunConfig:
    sample_dir: Path
    output_dir: Path
    frame_shift_seconds: float | None = None
    tolerance: float | None = None
    sample_vertex_count: int = 64
    cell_size: float | None = None
    max_correction_iterations: int = 24


REQUIRED_SAMPLE_KEYS = {
    "mesh": "mesh.json",
    "rig": "rig.json",
    "bind_constraints": "bind_constraints.json",
    "emotions": "emotions.json",
    "audio_manifest": "audio/manifest.json",
}


def _input_error(message: str, missing: list[Path] | None = None, **extra: Any) -> FacePipeError:
    details = dict(extra)
    if missing:
        details["missing"] = [str(path) for path in missing]
    return FacePipeError("E_INPUT", message, details)


def resolve_sample(sample_dir: Path) -> tuple[dict[str, Any], dict[str, Path]]:
    if not sample_dir.is_dir():
        raise _input_error("sample directory is missing", [sample_dir])
    sample_path = sample_dir / "sample.json"
    if not sample_path.is_file():
        raise _input_error("missing required input path(s): sample.json", [sample_path])
    try:
        sample = read_json(sample_path)
    except (OSError, ValueError) as exc:
        raise _input_error(f"cannot parse sample.json: {exc}", [sample_path]) from None
    paths: dict[str, Path] = {"sample": sample_path}
    missing: list[Path] = []
    for key, default in REQUIRED_SAMPLE_KEYS.items():
        relative = str(sample.get(key, default))
        path = sample_dir / relative
        paths[key] = path
        if not path.is_file():
            missing.append(path)
    if missing:
        raise _input_error(
            "missing required input path(s): " + ", ".join(str(path) for path in missing),
            missing,
        )
    try:
        default_shift = float(sample.get("default_frame_shift_seconds", 0.04))
        default_tolerance = float(sample.get("default_tolerance", 0.18))
    except (TypeError, ValueError):
        raise _input_error("sample defaults must be numeric", [sample_path]) from None
    if not math.isfinite(default_shift) or default_shift <= 0.0:
        raise _input_error("default_frame_shift_seconds must be positive", [sample_path])
    if not math.isfinite(default_tolerance) or default_tolerance < 0.0:
        raise _input_error("default_tolerance must be non-negative", [sample_path])
    sample["_default_frame_shift_seconds"] = default_shift
    sample["_default_tolerance"] = default_tolerance
    return sample, paths


def _max_overshoot(violations: list[dict[str, Any]]) -> float:
    if not violations:
        return 0.0
    return float(max(float(item.get("excess_deg", 0.0)) for item in violations))


def _intersection_stats(items: list[Intersection]) -> dict[str, Any]:
    return {
        "triangle_pair_count": len(items),
        "max_penetration_depth": round(
            float(max((item.depth for item in items), default=0.0)), 8
        ),
        "new_pair_count": sum(1 for item in items if item.status == "new"),
        "carried_pair_count": sum(1 for item in items if item.status == "carried"),
    }


def _frame_metrics(
    violations_by_frame: dict[int, list[dict[str, Any]]],
    intersections_by_frame: list[list[Intersection]],
    envelope: np.ndarray,
    frame_count: int,
) -> list[dict[str, Any]]:
    metrics: list[dict[str, Any]] = []
    for frame in range(frame_count):
        items = intersections_by_frame[frame]
        stats = _intersection_stats(items)
        metrics.append(
            {
                "frame": frame,
                "max_overshoot_deg": round(_max_overshoot(violations_by_frame.get(frame, [])), 8),
                "violation_count": len(violations_by_frame.get(frame, [])),
                **stats,
                "emotion_envelope": round(float(envelope[frame]), 8),
            }
        )
    return metrics


def _cause(raw_overshoot: bool, raw_intersections: bool, frame: int) -> tuple[str, str]:
    if raw_overshoot and raw_intersections:
        return "both", "两者兼有"
    if raw_overshoot:
        return "overshoot", "越界"
    if raw_intersections:
        return "intersection", "穿插"
    return "none", "无"


def _intersection_records(items: list[list[Intersection]]) -> list[dict[str, Any]]:
    return [
        item.as_dict()
        for frame_items in items
        for item in frame_items
    ]


def _report_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# 面部动画修正核对报告",
        "",
        "## 运行口径",
        "",
        f"- 帧移：{report['metadata']['frame_shift_seconds']} s",
        f"- 帧率：{report['metadata']['frame_rate']} fps",
        f"- 情绪包络容差：{report['metadata']['emotion_envelope_tolerance']}",
        f"- 帧数：{report['metadata']['frame_count']}",
        f"- 关节数：{report['metadata']['joint_count']}",
        "- 情绪权重：逐帧取剧本段强度；valence/arousal 直接来自情绪 profile；"
        "各音轨能量为 RMS/energy_reference 后截断到 [0,1]。",
        "",
        "## 结论",
        "",
        f"- 原始越界帧：{summary['raw_overshoot_frame_count']}",
        f"- 原始穿插帧：{summary['raw_intersection_frame_count']}",
        f"- 修正后越界帧：{summary['corrected_overshoot_frame_count']}",
        f"- 修正后穿插帧：{summary['corrected_intersection_frame_count']}",
        f"- 修正后最大关节越界：{summary['corrected_max_overshoot_deg']} deg",
        f"- 修正后最大穿透深度：{summary['corrected_max_penetration_depth']}",
        f"- 包络最大相对偏差：{summary['max_envelope_relative_error']}",
        f"- 顽固帧：{summary['stubborn_frame_count']}",
        f"- 二进制头部读回一致：{summary['binary_header_consistent']}",
        f"- 总体通过：{summary['ok']}",
        "",
        "## 逐帧核对",
        "",
        "| 帧 | 时间(s) | 修正前最大越界 | 修正后最大越界 | 前穿插对 | 后穿插对 | 最大穿透 | 包络偏差 | 归因 | 顽固 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for item in report["frames"]:
        lines.append(
            "| {frame} | {time} | {raw_over} | {cor_over} | {raw_pairs} | {cor_pairs} | "
            "{depth} | {error} | {cause} | {stubborn} |".format(
                frame=item["frame"],
                time=item["time_sec"],
                raw_over=item["raw"]["max_overshoot_deg"],
                cor_over=item["corrected"]["max_overshoot_deg"],
                raw_pairs=item["raw"]["triangle_pair_count"],
                cor_pairs=item["corrected"]["triangle_pair_count"],
                depth=item["corrected"]["max_penetration_depth"],
                error=item["envelope_relative_error"],
                cause=item["cause_label_zh"],
                stubborn="是" if item["stubborn"] else "否",
            )
        )
    lines.extend(
        [
            "",
            "## 说明",
            "",
            "- 穿插状态 `new` 表示该三角形对在本帧新出现；`carried` 表示同一三角形对在上一帧已存在且尚未修复。",
            "- 包络使用下颌、嘴角、眉、颏与头部的合法活动范围归一化后加权，截断到 [0,1]。",
            "- `animation.bin` 为 128 字节定长头 + JROT/ROOT/VERT/SVID 描述符与数据块；头部读取后已重新计算 CRC32。",
            "",
        ]
    )
    return "\n".join(lines)


def run_pipeline(config: RunConfig) -> dict[str, Any]:
    sample, paths = resolve_sample(config.sample_dir)
    frame_shift = (
        float(config.frame_shift_seconds)
        if config.frame_shift_seconds is not None
        else float(sample["_default_frame_shift_seconds"])
    )
    tolerance = (
        float(config.tolerance)
        if config.tolerance is not None
        else float(sample["_default_tolerance"])
    )
    if not math.isfinite(frame_shift) or frame_shift <= 0.0:
        raise _input_error("frame shift must be a positive number", [paths["sample"]])
    if not math.isfinite(tolerance) or tolerance < 0.0:
        raise _input_error("tolerance must be non-negative", [paths["sample"]])

    mesh, rig = load_mesh_and_rig(paths["mesh"], paths["rig"])
    constraints = load_constraints(paths["bind_constraints"], rig.joint_names)
    tracks, audio_manifest = load_audio_tracks(
        paths["audio_manifest"].parent, paths["audio_manifest"]
    )
    analysis = analyze_audio(tracks, audio_manifest, frame_shift_seconds=frame_shift)
    emotion_data, frame_emotions = load_emotion(paths["emotions"], analysis.times)
    conditions, condition_records = build_condition_vectors(analysis, frame_emotions)
    condition_names = [
        "combined_energy",
        "f0_norm",
        "valence",
        "arousal",
        "intensity",
        *[f"track:{track.name}" for track in tracks],
    ]
    if conditions.shape[1] != len(condition_names):
        raise FacePipeError("E_RUN", "condition vector width mismatch", {})
    if "condition_schema" in sample:
        declared = sample["condition_schema"].get("names")
        if declared and list(declared) != condition_names:
            condition_records = [
                {
                    **record,
                    "declared_condition_schema": list(declared),
                }
                for record in condition_records
            ]
    drive_parameters = sample.get("drive_parameters", {})
    raw_curves, root_translations = drive_pose(
        conditions,
        condition_names,
        rig.joint_names,
        drive_parameters=drive_parameters,
    )
    vertices = np.asarray(mesh["vertices"], dtype=np.float64)
    triangles = np.asarray(mesh["triangles"], dtype=np.int64)
    triangle_regions = [str(item) for item in mesh.get("triangle_regions", ["face"] * len(triangles))]
    if len(triangle_regions) != len(triangles):
        raise _input_error("mesh triangle_regions length must match triangles", [paths["mesh"]])
    detector = UniformGridDetector(
        vertices,
        triangles,
        triangle_regions,
        cell_size=config.cell_size,
    )
    raw_deformed = skin_sequence(vertices, rig, raw_curves, root_translations)
    raw_intersections = detector.detect_sequence(raw_deformed)
    correction = correct_sequence(
        raw_curves,
        root_translations,
        vertices,
        rig,
        constraints,
        detector,
        tolerance=tolerance,
        max_iterations=config.max_correction_iterations,
        raw_intersections=raw_intersections,
    )
    corrected_deformed = skin_sequence(
        vertices, rig, correction.corrected_curves, root_translations
    )
    corrected_violations = check_all_frames(
        correction.corrected_curves, rig.joint_names, constraints
    )
    corrected_intersections = correction.corrected_intersections

    output_dir = config.output_dir
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise FacePipeError("E_RUN", f"cannot create output directory: {exc}", {"output_dir": str(output_dir)}) from None

    frame_count = len(raw_curves)
    frame_rate = 1.0 / analysis.frame_shift_seconds
    sample_count = min(max(1, int(config.sample_vertex_count)), len(vertices))
    vertex_regions = [str(item) for item in mesh.get("vertex_regions", ["face"] * len(vertices))]
    if len(vertex_regions) != len(vertices):
        raise _input_error("mesh vertex_regions length must match vertices", [paths["mesh"]])
    sample_indices = np.asarray(
        stratified_sample_indices(vertex_regions, sample_count), dtype=np.int64
    )
    sampled_corrected_vertices = corrected_deformed[:, sample_indices, :]

    raw_violations_by_frame: dict[int, list[dict[str, Any]]] = {
        frame: [] for frame in range(frame_count)
    }
    for item in correction.raw_violations:
        raw_violations_by_frame[int(item["frame"])].append(item)
    corrected_violations_by_frame: dict[int, list[dict[str, Any]]] = {
        frame: [] for frame in range(frame_count)
    }
    for item in corrected_violations:
        corrected_violations_by_frame[int(item["frame"])].append(item)
    raw_frame_metrics = _frame_metrics(
        raw_violations_by_frame,
        raw_intersections,
        correction.raw_envelope,
        frame_count,
    )
    corrected_frame_metrics = _frame_metrics(
        corrected_violations_by_frame,
        corrected_intersections,
        correction.corrected_envelope,
        frame_count,
    )

    raw_violation_frames = {frame for frame, items in raw_violations_by_frame.items() if items}
    raw_intersection_frames = {
        frame for frame, items in enumerate(raw_intersections) if items
    }
    corrected_violation_frames = {
        frame for frame, items in corrected_violations_by_frame.items() if items
    }
    corrected_intersection_frames = {
        frame for frame, items in enumerate(corrected_intersections) if items
    }
    envelope_bad_frames = {
        frame
        for frame, error in enumerate(correction.envelope_relative_error)
        if float(error) > tolerance + 1e-9
    }
    stubborn_frames = sorted(
        corrected_violation_frames.union(corrected_intersection_frames).union(envelope_bad_frames)
    )
    stubborn_set = set(stubborn_frames)

    frames: list[dict[str, Any]] = []
    for frame in range(frame_count):
        raw_has_overshoot = frame in raw_violation_frames
        raw_has_intersection = frame in raw_intersection_frames
        cause, cause_zh = _cause(raw_has_overshoot, raw_has_intersection, frame)
        frames.append(
            {
                "frame": frame,
                "time_sec": round(float(analysis.times[frame]), 8),
                "raw": raw_frame_metrics[frame],
                "corrected": corrected_frame_metrics[frame],
                "raw_violations": raw_violations_by_frame[frame],
                "corrected_violations": corrected_violations_by_frame[frame],
                "raw_envelope": round(float(correction.raw_envelope[frame]), 8),
                "corrected_envelope": round(float(correction.corrected_envelope[frame]), 8),
                "envelope_relative_error": round(
                    float(correction.envelope_relative_error[frame]), 8
                ),
                "cause": cause,
                "cause_label_zh": cause_zh,
                "stubborn": frame in stubborn_set,
            }
        )

    sample_metadata = {
        "format": "facepipe.conditions.v1",
        "frame_shift_seconds": analysis.frame_shift_seconds,
        "window_seconds": analysis.window_seconds,
        "sample_rate": analysis.sample_rate,
        "frame_count": analysis.frame_count,
        "condition_names": condition_names,
        "emotion_weight_rule": (
            "per-frame intensity is the script segment intensity; profile valence/arousal "
            "are inserted directly; audio energy is RMS divided by energy_reference and "
            "clipped to [0,1]; silence F0 is stored as zero in raw_f0_hz and interpolation "
            "of natural-log F0 is used for control features"
        ),
        "condition_vectors": conditions,
        "frames": condition_records,
    }
    write_json(output_dir / "frame_conditions.json", sample_metadata)

    rig_tree = rig.tree_json()
    write_json(output_dir / "rig_tree.json", rig_tree)
    weight_rows = []
    for vertex_id, row in enumerate(rig.vertex_weights):
        weight_rows.append(
            {
                "vertex": vertex_id,
                "weights": {
                    rig.joint_names[index]: round(float(row[index]), 8)
                    for index in range(len(rig.joint_names))
                    if row[index] > 0.0
                },
            }
        )
    write_json(
        output_dir / "skin_weights.json",
        {
            "format": "facepipe.skin_weights.v1",
            "joint_names": rig.joint_names,
            "vertices": weight_rows,
        },
    )

    write_json(
        output_dir / "motion_raw.json",
        {
            "format": "facepipe.motion.v1",
            "stage": "raw",
            "frame_count": frame_count,
            "frame_rate": frame_rate,
            "joint_names": rig.joint_names,
            "rotations_deg": raw_curves,
            "root_translations": root_translations,
            "vertices": raw_deformed,
        },
    )
    write_json(
        output_dir / "motion_corrected.json",
        {
            "format": "facepipe.motion.v1",
            "stage": "corrected",
            "frame_count": frame_count,
            "frame_rate": frame_rate,
            "joint_names": rig.joint_names,
            "rotations_deg": correction.corrected_curves,
            "root_translations": root_translations,
            "vertices": corrected_deformed,
        },
    )

    delta_frames = []
    for frame in range(frame_count):
        delta = correction.deltas[frame]
        changed_axes = []
        for joint_index, joint_name in enumerate(rig.joint_names):
            for axis_index, axis_name in enumerate(("x", "y", "z")):
                if abs(float(delta[joint_index, axis_index])) > 1e-9:
                    changed_axes.append(
                        {
                            "joint": joint_name,
                            "axis": axis_name,
                            "delta_deg": round(float(delta[joint_index, axis_index]), 8),
                        }
                    )
        delta_frames.append(
            {
                "frame": frame,
                "max_abs_delta_deg": round(float(np.max(np.abs(delta))), 8),
                "changed_axes": changed_axes,
            }
        )
    write_json(
        output_dir / "correction_deltas.json",
        {
            "format": "facepipe.correction_deltas.v1",
            "tolerance": tolerance,
            "iterations": correction.iterations,
            "envelope_repair_iterations": correction.envelope_repair_iterations,
            "frames": delta_frames,
        },
    )

    write_json(
        output_dir / "bind_check.json",
        {
            "format": "facepipe.bind_check.v1",
            "raw_violation_count": len(correction.raw_violations),
            "raw_violation_frames": sorted(raw_violation_frames),
            "raw_violations": correction.raw_violations,
            "corrected_violation_count": len(corrected_violations),
            "corrected_violation_frames": sorted(corrected_violation_frames),
            "corrected_violations": corrected_violations,
            "all_joints_legal_after_correction": not corrected_violations,
        },
    )

    raw_by_frame = []
    corrected_by_frame = []
    for frame in range(frame_count):
        raw_stats = _intersection_stats(raw_intersections[frame])
        corrected_stats = _intersection_stats(corrected_intersections[frame])
        raw_by_frame.append({"frame": frame, **raw_stats})
        corrected_by_frame.append({"frame": frame, **corrected_stats})
    write_json(
        output_dir / "collision_report.json",
        {
            "format": "facepipe.collision_report.v1",
            "uniform_grid_cell_size": round(float(detector.cell_size), 8),
            "triangle_count": int(len(triangles)),
            "raw": {
                "intersection_frame_count": len(raw_intersection_frames),
                "total_pair_count": sum(len(items) for items in raw_intersections),
                "intersections": _intersection_records(raw_intersections),
                "by_frame": raw_by_frame,
            },
            "corrected": {
                "intersection_frame_count": len(corrected_intersection_frames),
                "total_pair_count": sum(
                    len(items) for items in corrected_intersections
                ),
                "intersections": _intersection_records(corrected_intersections),
                "by_frame": corrected_by_frame,
            },
            "all_intersections_clear_after_correction": not any(
                corrected_intersections
            ),
        },
    )

    animation_path = output_dir / "animation.bin"
    animation_write = write_animation(
        animation_path,
        rotations=correction.corrected_curves,
        root_translations=root_translations,
        sampled_vertices=sampled_corrected_vertices,
        sample_indices=sample_indices,
        fps=frame_rate,
    )
    readback = read_animation(animation_path)
    header_consistent = bool(
        readback.checks["declared_frame_count"] == readback.checks["actual_frame_count"]
        and readback.checks["declared_joint_count"] == readback.checks["actual_joint_count"]
        and readback.checks["declared_sample_vertex_count"]
        == readback.checks["actual_sample_vertex_count"]
        and readback.checks["declared_block_count"] == readback.checks["actual_block_count"]
        and readback.checks["declared_payload_bytes"] == readback.checks["actual_payload_bytes"]
        and readback.checks["declared_checksum"] == readback.checks["actual_checksum"]
        and readback.header["frame_rate_milli"] == animation_write["fps_milli"]
    )
    write_json(
        output_dir / "animation_readback.json",
        {
            "format": "facepipe.animation_readback.v1",
            "header": readback.header,
            "checks": readback.checks,
            "header_consistent": header_consistent,
            "expected_frame_rate_milli": animation_write["fps_milli"],
            "sample_vertex_indices": readback.sample_indices.tolist(),
            "write_summary": animation_write,
        },
    )

    corrected_max_overshoot = max(
        (item["max_overshoot_deg"] for item in corrected_frame_metrics), default=0.0
    )
    corrected_max_depth = max(
        (item["max_penetration_depth"] for item in corrected_frame_metrics), default=0.0
    )
    envelope_within_tolerance = not envelope_bad_frames
    all_joints_legal = not corrected_violations
    all_intersections_clear = not any(corrected_intersections)
    ok = bool(
        all_joints_legal
        and all_intersections_clear
        and envelope_within_tolerance
        and header_consistent
    )
    report = {
        "format": "facepipe.report.v1",
        "metadata": {
            "sample_format": sample.get("format", ""),
            "frame_shift_seconds": analysis.frame_shift_seconds,
            "frame_rate": frame_rate,
            "window_seconds": analysis.window_seconds,
            "sample_rate": analysis.sample_rate,
            "frame_count": frame_count,
            "joint_count": len(rig.joint_names),
            "joint_names": rig.joint_names,
            "emotion_envelope_tolerance": tolerance,
            "emotion_weight_rule": sample_metadata["emotion_weight_rule"],
            "condition_names": condition_names,
            "euler_order": "Rz @ Ry @ Rx",
            "truth_used_for_generation": False,
        },
        "summary": {
            "raw_overshoot_frame_count": len(raw_violation_frames),
            "raw_intersection_frame_count": len(raw_intersection_frames),
            "raw_overlap_frame_count": len(raw_violation_frames.intersection(raw_intersection_frames)),
            "raw_violation_count": len(correction.raw_violations),
            "raw_intersection_pair_count": sum(len(items) for items in raw_intersections),
            "raw_max_overshoot_deg": round(
                _max_overshoot(correction.raw_violations), 8
            ),
            "raw_max_penetration_depth": round(
                max(
                    (item.depth for items in raw_intersections for item in items),
                    default=0.0,
                ),
                8,
            ),
            "corrected_overshoot_frame_count": len(corrected_violation_frames),
            "corrected_intersection_frame_count": len(corrected_intersection_frames),
            "corrected_violation_count": len(corrected_violations),
            "corrected_intersection_pair_count": sum(
                len(items) for items in corrected_intersections
            ),
            "corrected_max_overshoot_deg": round(float(corrected_max_overshoot), 8),
            "corrected_max_penetration_depth": round(float(corrected_max_depth), 8),
            "envelope_within_tolerance": envelope_within_tolerance,
            "max_envelope_relative_error": round(
                float(np.max(correction.envelope_relative_error)), 8
            ),
            "mean_envelope_relative_error": round(
                float(np.mean(correction.envelope_relative_error)), 8
            ),
            "all_joints_legal_after_correction": all_joints_legal,
            "all_intersections_clear_after_correction": all_intersections_clear,
            "binary_header_consistent": header_consistent,
            "stubborn_frame_count": len(stubborn_frames),
            "stubborn_frames": stubborn_frames,
            "ok": ok,
        },
        "frames": frames,
        "correction": {
            "iterations": correction.iterations,
            "envelope_repair_iterations": correction.envelope_repair_iterations,
            "outputs": {
                "animation": "animation.bin",
                "conditions": "frame_conditions.json",
                "bind_check": "bind_check.json",
                "collision_report": "collision_report.json",
                "correction_deltas": "correction_deltas.json",
                "motion_raw": "motion_raw.json",
                "motion_corrected": "motion_corrected.json",
            },
        },
    }
    write_json(output_dir / "report.json", report)
    write_text(output_dir / "report.md", _report_markdown(report))

    input_files: list[Path] = [
        paths["sample"],
        paths["mesh"],
        paths["rig"],
        paths["bind_constraints"],
        paths["emotions"],
        paths["audio_manifest"],
    ]
    for track in tracks:
        input_files.append(track.path)
    input_hashes = {
        str(path.relative_to(config.sample_dir)): sha256_file(path)
        for path in sorted(set(input_files), key=lambda path: str(path))
    }
    output_files = [
        "frame_conditions.json",
        "rig_tree.json",
        "skin_weights.json",
        "motion_raw.json",
        "motion_corrected.json",
        "correction_deltas.json",
        "bind_check.json",
        "collision_report.json",
        "animation.bin",
        "animation_readback.json",
        "report.json",
        "report.md",
    ]
    output_hashes = {
        name: sha256_file(output_dir / name) for name in output_files
    }
    run_manifest = {
        "format": "facepipe.run_manifest.v1",
        "ok": ok,
        "truth_used_for_generation": False,
        "frame_shift_seconds": analysis.frame_shift_seconds,
        "tolerance": tolerance,
        "input_sha256": input_hashes,
        "output_sha256": output_hashes,
        "animation_checksum": animation_write["checksum"],
        "counts": {
            "frames": frame_count,
            "joints": len(rig.joint_names),
            "sample_vertices": sample_count,
            "vertices": len(vertices),
            "triangles": len(triangles),
        },
    }
    write_json(output_dir / "run_manifest.json", run_manifest)
    return {
        "ok": ok,
        "output_dir": str(output_dir),
        "frame_shift_seconds": analysis.frame_shift_seconds,
        "tolerance": tolerance,
        "frame_count": frame_count,
        "raw_overshoot_frame_count": len(raw_violation_frames),
        "raw_intersection_frame_count": len(raw_intersection_frames),
        "corrected_overshoot_frame_count": len(corrected_violation_frames),
        "corrected_intersection_frame_count": len(corrected_intersection_frames),
        "stubborn_frame_count": len(stubborn_frames),
        "binary_header_consistent": header_consistent,
        "report": "report.json",
    }


def verify_run(sample_dir: Path, run_dir: Path) -> dict[str, Any]:
    truth_path = sample_dir / "truth.json"
    if not truth_path.is_file():
        raise _input_error("missing truth file for external verification", [truth_path])
    report_path = run_dir / "report.json"
    if not report_path.is_file():
        raise _input_error("missing run report", [report_path])
    try:
        truth = read_json(truth_path)
        report = read_json(report_path)
    except (OSError, ValueError) as exc:
        raise _input_error(f"cannot parse verification input: {exc}", [truth_path, report_path]) from None
    truth_overshoot = set(int(value) for value in truth.get("overshoot_frames", []))
    truth_intersection = set(int(value) for value in truth.get("intersection_frames", []))
    raw_flagged_overshoot = set(
        frame["frame"]
        for frame in report["frames"]
        if frame["raw"]["violation_count"] > 0
    )
    raw_flagged_intersection = set(
        frame["frame"]
        for frame in report["frames"]
        if frame["raw"]["triangle_pair_count"] > 0
    )

    def recall(reference: set[int], detected: set[int]) -> float:
        if not reference:
            return 1.0
        return len(reference.intersection(detected)) / len(reference)

    summary = report["summary"]
    readback = read_animation(run_dir / "animation.bin")
    header_consistent = bool(
        readback.checks["declared_frame_count"] == readback.checks["actual_frame_count"]
        and readback.checks["declared_joint_count"] == readback.checks["actual_joint_count"]
        and readback.checks["declared_sample_vertex_count"]
        == readback.checks["actual_sample_vertex_count"]
        and readback.checks["declared_payload_bytes"] == readback.checks["actual_payload_bytes"]
        and readback.checks["declared_checksum"] == readback.checks["actual_checksum"]
        and readback.header["frame_rate_milli"]
        == int(
            round(
                (1.0 / float(report["metadata"]["frame_shift_seconds"])) * 1000.0
            )
        )
    )
    correction_ok = bool(
        summary["all_joints_legal_after_correction"]
        and summary["all_intersections_clear_after_correction"]
        and summary["envelope_within_tolerance"]
        and header_consistent
    )
    result = {
        "format": "facepipe.verification.v1",
        "ok": bool(
            recall(truth_overshoot, raw_flagged_overshoot) >= 1.0
            and recall(truth_intersection, raw_flagged_intersection) >= 1.0
            and correction_ok
        ),
        "truth_overshoot_frame_count": len(truth_overshoot),
        "truth_intersection_frame_count": len(truth_intersection),
        "flagged_overshoot_frame_count": len(raw_flagged_overshoot),
        "flagged_intersection_frame_count": len(raw_flagged_intersection),
        "overshoot_frame_recall": round(recall(truth_overshoot, raw_flagged_overshoot), 8),
        "intersection_frame_recall": round(
            recall(truth_intersection, raw_flagged_intersection), 8
        ),
        "corrected_joints_legal": summary["all_joints_legal_after_correction"],
        "corrected_intersections_clear": summary[
            "all_intersections_clear_after_correction"
        ],
        "envelope_within_tolerance": summary["envelope_within_tolerance"],
        "binary_header_consistent": header_consistent,
        "report_ok": bool(summary["ok"]),
    }
    write_json(run_dir / "verification.json", result)
    return result
