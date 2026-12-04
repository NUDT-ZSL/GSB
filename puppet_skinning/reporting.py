"""Artifact writers for per-frame meshes, diagnostics and reproducibility."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .constants import SCHEMA_VERSION
from .model import PuppetSample, serializable, serialize_pose
from .pipeline import AnalysisPipeline, FrameAnalysis
from .weights import WeightNormalizationResult


def _dump_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(serializable(payload), handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def _write_obj(
    path: Path,
    vertices: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    header: str,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        handle.write(f"# {header}\n")
        for p in np.asarray(vertices, dtype=float):
            handle.write(f"v {p[0]:.10f} {p[1]:.10f} {p[2]:.10f}\n")
        for n in np.asarray(normals, dtype=float):
            handle.write(f"vn {n[0]:.10f} {n[1]:.10f} {n[2]:.10f}\n")
        for face in np.asarray(triangles, dtype=int):
            a, b, c = (int(face[0]) + 1, int(face[1]) + 1, int(face[2]) + 1)
            handle.write(f"f {a}//{a} {b}//{b} {c}//{c}\n")


def _weight_entries(
    sample: PuppetSample,
    normalization: WeightNormalizationResult,
    deformation_weights: WeightNormalizationResult,
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for vertex in range(sample.vertex_count):
        entries.append(
            {
                "vertex": int(vertex),
                "raw_weights": [[bone, float(w)] for bone, w in sample.weights[vertex]],
                "raw_sum": float(normalization.raw_sums[vertex]),
                "normalization_scale": float(normalization.scale_factors[vertex]),
                "applied_positive_sum": float(normalization.applied_sums[vertex]),
                "normalized_weights": [
                    [bone, float(w)] for bone, w in normalization.normalized_weights[vertex]
                ],
                "deformation_weights": [
                    [bone, float(w)]
                    for bone, w in deformation_weights.normalized_weights[vertex]
                ],
                "normalized_sum": float(normalization.normalized_weight_sum(vertex)),
                "deformation_weight_sum": float(
                    deformation_weights.normalized_weight_sum(vertex)
                ),
                "reason_codes": list(normalization.reason_codes[vertex]),
                "flagged_degenerate": bool(normalization.flagged[vertex]),
                "deformable": bool(normalization.deformable[vertex]),
                "metrics_eligible": bool(normalization.metrics_eligible[vertex]),
                "bind_pose_fallback": bool(normalization.bind_pose_mask[vertex]),
                "fallback_used": bool(normalization.fallback_used[vertex]),
                "strict_degenerate_excluded": bool(
                    normalization.flagged[vertex]
                    and not deformation_weights.deformable[vertex]
                ),
            }
        )
    return entries


def _frame_payload(
    sample: PuppetSample,
    analysis: FrameAnalysis,
    threshold: float,
) -> dict[str, object]:
    comparison = analysis.comparison
    metrics = analysis.metrics
    return {
        "sample_id": sample.sample_id,
        "frame_index": int(analysis.frame_index),
        "label": analysis.pose.label,
        "pose": serialize_pose(analysis.pose),
        "collapse_threshold": float(threshold),
        "vertices": sample.vertices,
        "triangles": sample.triangles,
        "lbs": {
            "positions": analysis.lbs.positions,
            "normals": analysis.lbs.normals,
        },
        "dqs": {
            "positions": analysis.dqs.positions,
            "normals": analysis.dqs.normals,
        },
        "palette": {
            "order": analysis.palette.order,
            "world_transforms": analysis.palette.world_transforms,
            "skinning_matrices": analysis.palette.skinning_matrices,
        },
        "collapse": {
            "twist_active": bool(metrics.twist_active),
            "twist_angle_deg": float(metrics.twist_angle_deg),
            "twist_region_mask": metrics.twist_region_mask,
            "collapse_mask": metrics.collapse_mask,
            "collapse_score": metrics.collapse_score,
            "collapsed_vertices": metrics.collapsed_vertices,
            "collapse_count": len(metrics.collapsed_vertices),
            "max_collapse_ratio": float(metrics.max_collapse_ratio),
            "max_twist_region_collapse_ratio": float(
                metrics.max_twist_region_collapse_ratio
            ),
            "min_volume_ratio": float(metrics.min_volume_ratio),
            "min_perimeter_ratio": float(metrics.min_perimeter_ratio),
            "volume_ratio": metrics.volume_ratio,
            "perimeter_ratio": metrics.perimeter_ratio,
            "area_ratio": metrics.area_ratio,
            "rings": [metric.to_dict() for metric in metrics.ring_metrics],
        },
        "dqs_comparison": {
            "per_vertex_position_deviation": comparison.position_deviation,
            "per_vertex_volume_improvement": comparison.volume_improvement,
            "per_vertex_perimeter_improvement": comparison.perimeter_improvement,
            "improvement_labels": comparison.improvement_label,
            "collapse_vertices": comparison.collapse_vertices,
            "positive_count": comparison.positive_count,
            "negative_count": comparison.negative_count,
            "zero_count": comparison.zero_count,
            "mean_position_deviation": comparison.mean_position_deviation,
            "max_position_deviation": comparison.max_position_deviation,
            "mean_volume_improvement": comparison.mean_volume_improvement,
            "max_volume_improvement": comparison.max_volume_improvement,
            "min_volume_improvement": comparison.min_volume_improvement,
            "dqs_min_volume_ratio": comparison.dqs_min_volume_ratio,
            "dqs_min_perimeter_ratio": comparison.dqs_min_perimeter_ratio,
            "lbs_outside_bbox": comparison.lbs_outside_bbox,
            "dqs_outside_bbox": comparison.dqs_outside_bbox,
            "new_outside_bbox": comparison.new_outside_bbox,
            "new_outside_bbox_count": comparison.new_outside_count,
        },
    }


def _manifest(
    sample: PuppetSample,
    pipeline: AnalysisPipeline,
    rigid_report: list[dict[str, object]],
    consistency: dict[str, object],
    incremental: dict[str, object],
) -> dict[str, object]:
    bone_info = {}
    for name, bone in sample.bones.items():
        bone_info[name] = {
            "parent": bone.parent,
            "bind_local_translation": bone.bind_local_translation,
            "bind_local_rotation": bone.bind_local_rotation,
            "length": bone.length,
            "label": bone.label,
        }
    frame_info = []
    for analysis in pipeline.cache.values():
        diagnostics = analysis.diagnostics()
        frame_info.append(
            {
                "index": int(analysis.frame_index),
                "label": analysis.pose.label,
                "twist_angle_deg": float(analysis.pose.twist_angle_deg),
                "pose_signature": analysis.pose_signature,
                "collapse_count": int(diagnostics["collapse_count"]),
                "max_collapse_ratio": float(diagnostics["max_collapse_ratio"]),
                "dqs_new_outside_bbox_count": int(
                    diagnostics["dqs"]["new_outside_bbox_count"]  # type: ignore[index]
                ),
            }
        )
    rigid_ok = all(bool(case.get("ok", False)) for case in rigid_report)
    flagged = pipeline.normalization.flagged
    flagged_in_collapse: list[dict[str, int]] = []
    dqs_positive = 0
    dqs_negative = 0
    new_bbox_escapes = 0
    max_collapse = 0.0
    for idx in range(pipeline.frame_count):
        analysis = pipeline.cache[idx]
        dqs_positive += analysis.comparison.positive_count
        dqs_negative += analysis.comparison.negative_count
        new_bbox_escapes += analysis.comparison.new_outside_count
        max_collapse = max(max_collapse, analysis.metrics.max_collapse_ratio)
        for vertex in analysis.metrics.collapsed_vertices:
            if bool(flagged[vertex]):
                flagged_in_collapse.append({"frame": idx, "vertex": int(vertex)})
    if flagged_in_collapse:
        collapse_source = "flagged weight anomaly participates in collapse"
    elif dqs_positive > 0 and dqs_negative == 0:
        collapse_source = "LBS twist blending (DQS improves every collapsed vertex)"
    else:
        collapse_source = "mixed or indeterminate; inspect per-vertex diagnostics"
    return {
        "schema_version": SCHEMA_VERSION,
        "sample_id": sample.sample_id,
        "source_sample_id": sample.source_sample_id,
        "seed": int(sample.seed),
        "generator_version": sample.generator_version,
        "collapse_threshold": float(pipeline.collapse_threshold),
        "vertex_count": sample.vertex_count,
        "triangle_count": sample.triangle_count,
        "bone_count": len(sample.bones),
        "frame_count": pipeline.frame_count,
        "twist_pair": list(sample.twist_pair),
        "twist_axis": sample.twist_axis,
        "joint_pairs": [[a, b] for a, b in sample.joint_pairs],
        "removed_joints": sample.removed_joints,
        "bones": bone_info,
        "frames": frame_info,
        "rings": [
            {
                "index": ring.index,
                "axis_position": ring.axis_position,
                "segment": ring.segment,
                "vertex_indices": ring.vertex_indices,
                "center": ring.center,
            }
            for ring in sample.rings
        ],
        "segments": sample.segments,
        "face_segments": sample.face_segments,
        "generator_metadata": sample.metadata,
        "weight_policy": {
            "strict_degenerate_exclusion": bool(pipeline.strict_degenerate),
            "default_policy": "repair fallback; unrepairable vertices stay at bind pose",
        },
        "rigid_case_summary": {
            "ok": bool(rigid_ok),
            "case_count": len(rigid_report),
            "cases": rigid_report,
        },
        "acceptance_checks": {
            "rigid_cases_ok": bool(rigid_ok),
            "incremental_full_recompute_ok": bool(consistency.get("ok", False)),
            "incremental_demo": incremental,
        },
        "classroom_review": {
            "collapse_source_hint": collapse_source,
            "flagged_vertices_in_collapse": flagged_in_collapse,
            "max_collapse_ratio": float(max_collapse),
            "dqs_positive_improvement_count_total": int(dqs_positive),
            "dqs_negative_improvement_count_total": int(dqs_negative),
            "dqs_new_bbox_escape_count_total": int(new_bbox_escapes),
        },
    }


def _summary_markdown(
    sample: PuppetSample,
    pipeline: AnalysisPipeline,
    rigid_report: list[dict[str, object]],
    consistency: dict[str, object],
) -> str:
    norm = pipeline.normalization
    dqs_positive = sum(
        pipeline.cache[i].comparison.positive_count for i in range(pipeline.frame_count)
    )
    dqs_negative = sum(
        pipeline.cache[i].comparison.negative_count for i in range(pipeline.frame_count)
    )
    new_bbox = sum(
        pipeline.cache[i].comparison.new_outside_count for i in range(pipeline.frame_count)
    )
    flagged_in_collapse = [
        (i, int(vertex))
        for i in range(pipeline.frame_count)
        for vertex in pipeline.cache[i].metrics.collapsed_vertices
        if bool(norm.flagged[vertex])
    ]
    lines = [
        "# Puppet elbow skinning diagnostic",
        "",
        f"- Sample ID: `{sample.sample_id}`",
        f"- Seed: `{sample.seed}`",
        f"- Collapse threshold: `{pipeline.collapse_threshold:.3f}`",
        f"- Mesh: {sample.vertex_count} vertices, {sample.triangle_count} triangles, {len(sample.rings)} rings",
        f"- Rigid truth cases passed: `{all(bool(c.get('ok', False)) for c in rigid_report)}`",
        f"- Local/full recompute agreement: `{consistency.get('ok', False)}`",
        "",
        "## Weight anomalies",
        "",
        f"- Degenerate entries: {len(norm.degenerate_vertices)}",
        f"- Strict degenerate exclusion: `{pipeline.strict_degenerate}`",
    ]
    for reason, count in sorted(norm.reason_counts().items()):
        lines.append(f"- `{reason}`: {count}")
    if norm.degenerate_vertices:
        lines.append("")
        lines.append("| vertex | reasons | action | deformable |")
        lines.append("| --- | --- | --- | --- |")
        for entry in norm.degenerate_vertices:
            lines.append(
                f"| {entry.vertex} | {', '.join(entry.reason_codes)} | {entry.action} | {entry.deformable} |"
            )
    lines.extend(
        [
            "",
            "## Per-frame collapse / DQS diagnostics",
            "",
            "| frame | angle | active | twist verts | collapsed | max collapse | min volume | DQS + | DQS - | new bbox out |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for idx in range(pipeline.frame_count):
        analysis = pipeline.cache[idx]
        lines.append(
            "| {idx} | {angle:.1f} | {active} | {region} | {collapsed} | {maxc:.4f} | {minv:.4f} | {pos} | {neg} | {newout} |".format(
                idx=idx,
                angle=analysis.pose.twist_angle_deg,
                active=analysis.metrics.twist_active,
                region=int(np.count_nonzero(analysis.metrics.twist_region_mask)),
                collapsed=len(analysis.metrics.collapsed_vertices),
                maxc=analysis.metrics.max_collapse_ratio,
                minv=analysis.metrics.min_volume_ratio,
                pos=analysis.comparison.positive_count,
                neg=analysis.comparison.negative_count,
                newout=analysis.comparison.new_outside_count,
            )
        )
    lines.extend(
        [
            "",
            "## Classroom decision hints",
            "",
            f"- Flagged degenerate vertices inside collapse sets: `{len(flagged_in_collapse)}` "
            f"{flagged_in_collapse if flagged_in_collapse else ''}",
            f"- DQS volume improvement: `{dqs_positive}` positive, `{dqs_negative}` negative vertex reports",
            f"- DQS-only bind-AABB escapes across all frames: `{new_bbox}`",
            "- If there are no flagged vertices in the collapse sets and DQS improves every collapsed vertex,",
            "  the observed candy-wrapper collapse is attributable to linear blending rather than bad weights.",
            "- A classroom-ready decision should still inspect DQS bbox escapes and the weight anomaly list.",
            "",
            "## Interpretation",
            "",
            "- The flagged weight vertices are listed separately above. Their anomalous influences are repaired or dropped;",
            "  vertices with no surviving influence are rendered at bind pose and excluded from collapse statistics.",
            "- Use `--strict-degenerate` to freeze every flagged vertex at bind pose while preserving the diagnostic list.",
            "- Collapse metrics are evaluated only on vertices influenced by both `upper_arm` and `forearm` while twist exceeds 30 degrees.",
            "- DQS improvement is reported per collapse vertex; a positive value means the DQS ring volume ratio is closer to 1.",
            "- `new bbox out` counts vertices that leave the bind-pose AABB only after DQS compensation.",
            "",
        ]
    )
    return "\n".join(lines)


def write_artifacts(
    sample: PuppetSample,
    pipeline: AnalysisPipeline,
    output_dir: str | Path,
    rigid_report: list[dict[str, object]],
    consistency: dict[str, object],
    incremental: dict[str, object],
    write_obj: bool = True,
) -> dict[str, object]:
    pipeline.ensure_all()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    manifest = _manifest(sample, pipeline, rigid_report, consistency, incremental)
    _dump_json(out / "manifest.json", manifest)
    _dump_json(out / "rigid_cases.json", {
        "sample_id": sample.sample_id,
        "cases": rigid_report,
        "all_ok": all(bool(c.get("ok", False)) for c in rigid_report),
    })
    _dump_json(
        out / "weights_degenerate.json",
        {
            "sample_id": sample.sample_id,
            "summary": {
                "degenerate_count": len(pipeline.normalization.degenerate_vertices),
                "reason_counts": pipeline.normalization.reason_counts(),
                "bind_pose_fallback_count": int(np.count_nonzero(pipeline.normalization.bind_pose_mask)),
                "fallback_used_count": int(np.count_nonzero(pipeline.normalization.fallback_used)),
            },
            "entries": [entry.to_dict() for entry in pipeline.normalization.degenerate_vertices],
        },
    )
    _dump_json(
        out / "weights_normalization.json",
        {
            "sample_id": sample.sample_id,
            "vertices": _weight_entries(
                sample,
                pipeline.normalization,
                pipeline.deformation_weights,
            ),
        },
    )
    _dump_json(
        out / "diagnostics.json",
        {
            "sample_id": sample.sample_id,
            "threshold": pipeline.collapse_threshold,
            "frames": [pipeline.cache[idx].diagnostics() for idx in range(pipeline.frame_count)],
            "incremental_recompute": incremental,
            "full_recompute_consistency": consistency,
        },
    )
    _dump_json(out / "incremental_recompute.json", incremental)
    _dump_json(out / "full_recompute_consistency.json", consistency)

    if write_obj:
        _write_obj(
            out / "bind_pose.obj",
            sample.vertices,
            sample.bind_normals,
            sample.triangles,
            f"bind pose sample={sample.sample_id}",
        )

    frame_indices = []
    lbs_positions = []
    lbs_normals = []
    dqs_positions = []
    dqs_normals = []
    collapse_masks = []
    volume_ratios = []
    perimeter_ratios = []
    deviations = []
    improvements = []
    outside = []
    for idx in range(pipeline.frame_count):
        analysis = pipeline.cache[idx]
        frame_indices.append(idx)
        _dump_json(
            frames_dir / f"frame_{idx:03d}.json",
            _frame_payload(sample, analysis, pipeline.collapse_threshold),
        )
        if write_obj:
            _write_obj(
                frames_dir / f"frame_{idx:03d}_lbs.obj",
                analysis.lbs.positions,
                analysis.lbs.normals,
                sample.triangles,
                f"LBS frame={idx} sample={sample.sample_id}",
            )
            _write_obj(
                frames_dir / f"frame_{idx:03d}_dqs.obj",
                analysis.dqs.positions,
                analysis.dqs.normals,
                sample.triangles,
                f"DQS frame={idx} sample={sample.sample_id}",
            )
        lbs_positions.append(analysis.lbs.positions)
        lbs_normals.append(analysis.lbs.normals)
        dqs_positions.append(analysis.dqs.positions)
        dqs_normals.append(analysis.dqs.normals)
        collapse_masks.append(analysis.metrics.collapse_mask)
        volume_ratios.append(analysis.metrics.volume_ratio)
        perimeter_ratios.append(analysis.metrics.perimeter_ratio)
        deviations.append(analysis.comparison.position_deviation)
        improvements.append(analysis.comparison.volume_improvement)
        outside.append(analysis.comparison.new_outside_bbox)

    np.savez_compressed(
        out / "deformed_meshes.npz",
        sample_id=np.array(sample.sample_id),
        seed=np.array(sample.seed),
        triangles=sample.triangles,
        bind_vertices=sample.vertices,
        bind_normals=sample.bind_normals,
        frame_indices=np.asarray(frame_indices, dtype=np.int64),
        twist_angles_deg=np.asarray(
            [pipeline.cache[i].pose.twist_angle_deg for i in range(pipeline.frame_count)],
            dtype=float,
        ),
        lbs_positions=np.stack(lbs_positions, axis=0),
        lbs_normals=np.stack(lbs_normals, axis=0),
        dqs_positions=np.stack(dqs_positions, axis=0),
        dqs_normals=np.stack(dqs_normals, axis=0),
        collapse_masks=np.stack(collapse_masks, axis=0),
        volume_ratios=np.stack(volume_ratios, axis=0),
        perimeter_ratios=np.stack(perimeter_ratios, axis=0),
        dqs_position_deviation=np.stack(deviations, axis=0),
        dqs_volume_improvement=np.stack(improvements, axis=0),
        dqs_new_outside_bbox=np.stack(outside, axis=0),
    )

    (out / "summary.md").write_text(
        _summary_markdown(sample, pipeline, rigid_report, consistency),
        encoding="utf-8",
    )
    return manifest

