from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .cache import aggregate_query_json, build_cache, query_all_views
from .heatmap import analyze_low_segments, frame_to_json, render_viewpoint
from .lighting import compute_surface
from .local_update import apply_light_adjustment, run_local_update_comparison
from .penumbra import evaluate_penumbra
from .physics import evaluate_point
from .recommendations import build_recommendations
from .util import read_json, round_float, sha256_file, write_json


def _merge_adjustment(project: dict[str, Any], adjustment: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(project["analysis_config"]["default_adjustment"])
    if adjustment:
        merged.update(adjustment)
    return merged


def evaluate_references(
    project: dict[str, Any],
    reference_payload: dict[str, Any],
) -> dict[str, Any]:
    config = project["analysis_config"]["sampling"]
    tolerance = project["analysis_config"]["consistency"]
    sample_count = int(config["samples_per_light"])
    abs_tolerance = float(tolerance["reference_absolute_tolerance_lux"])
    rel_tolerance = float(tolerance["reference_relative_tolerance"])
    vis_tolerance = float(tolerance["reference_visibility_tolerance"])
    points: list[dict[str, Any]] = []
    for reference in reference_payload["samples"]:
        point = np.asarray(reference["point"], dtype=np.float64)
        normal = np.asarray(reference["normal"], dtype=np.float64)
        result = evaluate_point(project, point, normal, sample_count=sample_count)
        expected_direct = float(reference["expected_direct_lux"])
        direct_error = abs(float(result["direct_lux"]) - expected_direct)
        relative_error = direct_error / max(abs(expected_direct), 1.0e-12)
        visibility_error = abs(
            float(result["visibility_weight"]) - float(reference["expected_visibility_weight"])
        )
        direct_pass = bool(direct_error <= abs_tolerance or relative_error <= rel_tolerance)
        visibility_pass = bool(visibility_error <= vis_tolerance)
        unoccluded_error = None
        unoccluded_relative_error = None
        unoccluded_pass = None
        if "expected_unoccluded_direct_lux" in reference:
            expected_unoccluded = float(reference["expected_unoccluded_direct_lux"])
            unoccluded_error = abs(float(result["unoccluded_lux"]) - expected_unoccluded)
            unoccluded_relative_error = unoccluded_error / max(abs(expected_unoccluded), 1.0e-12)
            unoccluded_pass = bool(
                unoccluded_error <= abs_tolerance
                or unoccluded_relative_error <= rel_tolerance
            )
        points.append(
            {
                "reference_id": str(reference["id"]),
                "kind": str(reference["kind"]),
                "reference_method": str(reference["reference_method"]),
                "point": reference["point"],
                "solver_sample_count_per_light": sample_count,
                "solver_direct_lux": round_float(result["direct_lux"]),
                "expected_direct_lux": round_float(expected_direct),
                "direct_absolute_error_lux": round_float(direct_error),
                "direct_relative_error": round_float(relative_error),
                "direct_within_tolerance": direct_pass,
                "solver_visibility_weight": round_float(result["visibility_weight"]),
                "expected_visibility_weight": round_float(reference["expected_visibility_weight"]),
                "visibility_absolute_error": round_float(visibility_error),
                "visibility_within_tolerance": visibility_pass,
                "solver_unoccluded_lux": round_float(result["unoccluded_lux"]),
                "expected_unoccluded_direct_lux": (
                    round_float(reference["expected_unoccluded_direct_lux"])
                    if "expected_unoccluded_direct_lux" in reference
                    else None
                ),
                "unoccluded_absolute_error_lux": (
                    round_float(unoccluded_error)
                    if unoccluded_error is not None
                    else None
                ),
                "unoccluded_relative_error": (
                    round_float(unoccluded_relative_error)
                    if unoccluded_relative_error is not None
                    else None
                ),
                "unoccluded_within_tolerance": unoccluded_pass,
            }
        )
    all_direct = all(item["direct_within_tolerance"] for item in points)
    all_visibility = all(item["visibility_within_tolerance"] for item in points)
    all_unoccluded = all(
        item["unoccluded_within_tolerance"] is not False for item in points
    )
    return {
        "schema": "station-reference-comparison/v1",
        "seed": int(project["seed"]),
        "scale": str(project["scale"]),
        "reference_file_sample_count_per_light": reference_payload.get(
            "high_resolution_sample_count_per_light"
        ),
        "tolerances": {
            "absolute_lux": abs_tolerance,
            "relative": rel_tolerance,
            "visibility_absolute": vis_tolerance,
        },
        "comparisons": points,
        "max_direct_absolute_error_lux": round_float(
            max((item["direct_absolute_error_lux"] for item in points), default=0.0)
        ),
        "max_direct_relative_error": round_float(
            max((item["direct_relative_error"] for item in points), default=0.0)
        ),
        "max_visibility_absolute_error": round_float(
            max((item["visibility_absolute_error"] for item in points), default=0.0)
        ),
        "all_direct_within_tolerance": all_direct,
        "all_visibility_within_tolerance": all_visibility,
        "all_unoccluded_within_tolerance": all_unoccluded,
        "conclusion": (
            "解析/高分辨率参考点上的直接照度与软阴影可见性权重均在容差内。"
            if all_direct and all_visibility and all_unoccluded
            else "存在参考点超出容差，请检查采样数或几何遮挡。"
        ),
    }


def _heatmap_payload(
    project: dict[str, Any],
    frames: list[Any],
    segments: list[dict[str, Any]],
) -> dict[str, Any]:
    attribution_counts = {
        category: sum(1 for segment in segments if segment["attribution"] == category)
        for category in ("fixture_coverage", "soft_shadow", "column_occlusion")
    }
    return {
        "schema": "station-viewpoint-heatmaps/v1",
        "projection": project["analysis_config"]["heatmap"]["projection"],
        "tooltip": "illuminance_lux 为 null 表示非地面像素；column_occluded_mask 是观察射线先撞立柱的像素。",
        "view_count": len(frames),
        "viewpoint_heatmaps": [frame_to_json(frame) for frame in frames],
        "below_threshold_segments": segments,
        "summary": {
            "boarding_threshold_lux": project["analysis_config"]["heatmap"]["boarding_threshold_lux"],
            "segment_count": len(segments),
            "attribution_counts": attribution_counts,
            "every_segment_has_attribution": all(
                segment["attribution"]
                in {"fixture_coverage", "soft_shadow", "column_occlusion"}
                for segment in segments
            ),
            "every_segment_has_evidence": all(
                bool(segment.get("evidence")) for segment in segments
            ),
            "all_threshold_segments_boundary_marked": all(
                bool(segment.get("iso_boundary_pixel_edges")) for segment in segments
            ),
        },
    }


def run_audit(
    project_path: Path | str,
    reference_path: Path | str,
    outdir: Path | str,
    adjustment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    project_path = Path(project_path)
    reference_path = Path(reference_path)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    project = read_json(project_path)
    references = read_json(reference_path)
    if int(project.get("seed", -1)) != int(references.get("seed", -2)):
        raise ValueError("project and reference seed mismatch")
    if str(project.get("scale")) != str(references.get("scale")):
        raise ValueError("project and reference scale mismatch")

    floor = compute_surface(project, "floor", include_error_estimates=True)
    canopy = compute_surface(project, "canopy", include_error_estimates=False)
    reference_comparison = evaluate_references(project, references)
    penumbra = evaluate_penumbra(project, floor)
    frames = [
        render_viewpoint(project, floor, viewpoint)
        for viewpoint in project["viewpoints"]
    ]
    segments: list[dict[str, Any]] = []
    for index, frame in enumerate(frames):
        segments.extend(analyze_low_segments(project, frame, index))
    heatmaps = _heatmap_payload(project, frames, segments)

    baseline_cache = build_cache(project, floor)
    baseline_queries = query_all_views(baseline_cache, floor, frames)
    cache_queries = aggregate_query_json(baseline_queries, frames)
    cache_payload = baseline_cache.to_json(cache_queries)

    adjustment_value = _merge_adjustment(project, adjustment)
    updated_project, adjustment_metadata = apply_light_adjustment(project, adjustment_value)
    updated_floor = compute_surface(
        updated_project,
        "floor",
        include_error_estimates=False,
    )
    local_update = run_local_update_comparison(
        project,
        updated_project,
        floor,
        updated_floor,
        frames,
        baseline_cache,
        baseline_queries,
        adjustment_metadata,
    )
    recommendations = build_recommendations(project, segments, penumbra)

    direct_payload = {
        "schema": "station-direct-illuminance/v1",
        "project_seed": int(project["seed"]),
        "project_scale": str(project["scale"]),
        "sample_sequence": project["analysis_config"]["sampling"]["sequence"],
        "sample_count_per_light": floor.sample_count,
        "error_estimate_rule": (
            "解析无遮挡矩形光源边积分误差与半采样可见性/照度差，"
            "掠射或部分遮挡面片标记 flagged"
        ),
        "surfaces": {
            "floor": floor.to_json(),
            "canopy": canopy.to_json(),
        },
        "fully_occluded_floor_face_ids": floor.fully_occluded_faces(),
        "fully_occluded_floor_face_count": len(floor.fully_occluded_faces()),
    }

    heatmap_summary = heatmaps["summary"]
    cache_summary = cache_queries["aggregate"]
    mutation = local_update["cache_mutation"]
    checks = {
        "reference_direct_within_tolerance": reference_comparison[
            "all_direct_within_tolerance"
        ],
        "reference_soft_shadow_weight_within_tolerance": reference_comparison[
            "all_visibility_within_tolerance"
        ],
        "reference_unoccluded_within_tolerance": reference_comparison[
            "all_unoccluded_within_tolerance"
        ],
        "penumbra_fixed_metric_applied": penumbra["metric_applied_consistently"],
        "below_threshold_segments_attributed": heatmap_summary[
            "every_segment_has_attribution"
        ],
        "below_threshold_segments_have_iso_boundaries": heatmap_summary[
            "all_threshold_segments_boundary_marked"
        ],
        "column_occlusion_attribution_observed": heatmap_summary[
            "attribution_counts"
        ]["column_occlusion"] > 0,
        "cache_fallback_never_blank": all(
            item["no_probe_fallback_count"] == 0
            for item in cache_queries["per_viewpoint"]
        ),
        "invalidated_cache_set_equals_actual_changed_set": mutation[
            "invalidated_set_equals_actual_changed_set"
        ],
        "noninvalidated_cache_entries_reused_verbatim": mutation[
            "noninvalidated_entries_reused_verbatim"
        ],
        "unaffected_viewpoints_exactly_equal": local_update[
            "unaffected_viewpoints_exactly_equal"
        ],
        "recommendations_cover_all_deficient_bins": recommendations[
            "boarding_zone_coverage"
        ]["all_deficient_bins_covered"],
    }
    overall_pass = all(bool(value) for value in checks.values())
    summary = {
        "schema": "station-illumination-audit-summary/v1",
        "inputs": {
            "project": str(project_path),
            "project_sha256": sha256_file(project_path),
            "references": str(reference_path),
            "reference_sha256": sha256_file(reference_path),
        },
        "project": {
            "seed": int(project["seed"]),
            "scale": str(project["scale"]),
            "floor_face_count": len(floor.faces),
            "canopy_face_count": len(canopy.faces),
            "light_count": len(project["lights"]),
            "column_count": len(project["columns"]),
            "viewpoint_count": len(project["viewpoints"]),
        },
        "reference_comparison": {
            "max_direct_absolute_error_lux": reference_comparison[
                "max_direct_absolute_error_lux"
            ],
            "max_direct_relative_error": reference_comparison[
                "max_direct_relative_error"
            ],
            "max_visibility_absolute_error": reference_comparison[
                "max_visibility_absolute_error"
            ],
            "all_pass": (
                reference_comparison["all_direct_within_tolerance"]
                and reference_comparison["all_visibility_within_tolerance"]
                and reference_comparison["all_unoccluded_within_tolerance"]
            ),
        },
        "soft_shadow": {
            "fully_occluded_floor_face_count": len(floor.fully_occluded_faces()),
            "partially_occluded_floor_face_count": floor.to_json()["summary"][
                "partially_occluded_count"
            ],
            "penumbra_width_m_by_scale": [
                item["penumbra_width_m"] for item in penumbra["assessments"]
            ],
            "penumbra_trend_direction": penumbra["trend_direction"],
        },
        "heatmap": {
            "threshold_lux": project["analysis_config"]["heatmap"]["boarding_threshold_lux"],
            "segment_count": heatmap_summary["segment_count"],
            "attribution_counts": heatmap_summary["attribution_counts"],
        },
        "cache": {
            "entry_count": len(baseline_cache.entries),
            "candidate_cell_count": baseline_cache.candidate_cell_count,
            "hit_count": cache_summary["hit_count"],
            "fallback_count": cache_summary["fallback_count"],
            "hit_rate": cache_summary["hit_rate"],
            "error_distribution": cache_summary["error_distribution"]["absolute_lux"],
        },
        "local_update": {
            "adjustment": adjustment_metadata,
            "invalidated_cache_cell_count": mutation[
                "invalidated_cache_cell_count"
            ],
            "affected_viewpoint_ids": local_update["affected_viewpoint_ids"],
            "unaffected_viewpoint_ids": local_update["unaffected_viewpoint_ids"],
            "unaffected_viewpoints_exactly_equal": local_update[
                "unaffected_viewpoints_exactly_equal"
            ],
            "affected_viewpoint_max_deviation_lux": local_update[
                "affected_viewpoint_max_deviation_lux"
            ],
            "divergence_status": local_update["divergence_status"],
        },
        "recommendations": {
            "count": recommendations["recommendation_count"],
            "all_deficient_bins_covered": recommendations[
                "boarding_zone_coverage"
            ]["all_deficient_bins_covered"],
            "coverage_conclusion": recommendations["coverage_conclusion"],
        },
        "checks": checks,
        "overall_pass": overall_pass,
        "conclusion": (
            "照度评估、软阴影评值、热力图归因、缓存回退与局部更新一致性检查全部通过。"
            if overall_pass
            else "部分验收项未通过，请查看 checks 与对应明细文件。"
        ),
    }

    output_paths = {
        "direct_illuminance": outdir / "direct_illuminance.json",
        "reference_comparison": outdir / "reference_comparison.json",
        "penumbra_assessment": outdir / "penumbra_assessment.json",
        "heatmaps": outdir / "heatmaps.json",
        "irradiance_cache": outdir / "irradiance_cache.json",
        "local_update_consistency": outdir / "local_update_consistency.json",
        "recommendations": outdir / "recommendations.json",
        "audit_summary": outdir / "audit_summary.json",
    }
    digests: dict[str, str] = {}
    digests[output_paths["direct_illuminance"].name] = write_json(
        output_paths["direct_illuminance"], direct_payload
    )
    digests[output_paths["reference_comparison"].name] = write_json(
        output_paths["reference_comparison"], reference_comparison
    )
    digests[output_paths["penumbra_assessment"].name] = write_json(
        output_paths["penumbra_assessment"], penumbra
    )
    digests[output_paths["heatmaps"].name] = write_json(
        output_paths["heatmaps"], heatmaps
    )
    digests[output_paths["irradiance_cache"].name] = write_json(
        output_paths["irradiance_cache"], cache_payload
    )
    digests[output_paths["local_update_consistency"].name] = write_json(
        output_paths["local_update_consistency"], local_update
    )
    digests[output_paths["recommendations"].name] = write_json(
        output_paths["recommendations"], recommendations
    )
    digests[output_paths["audit_summary"].name] = write_json(
        output_paths["audit_summary"], summary
    )
    write_json(
        outdir / "run_manifest.json",
        {
            "schema": "station-illumination-run-manifest/v1",
            "outputs": digests,
        },
    )
    return {
        "summary": summary,
        "output_paths": {name: str(path) for name, path in output_paths.items()},
        "reference_comparison": reference_comparison,
        "penumbra": penumbra,
        "heatmaps": heatmaps,
        "cache": cache_payload,
        "local_update": local_update,
        "recommendations": recommendations,
    }
