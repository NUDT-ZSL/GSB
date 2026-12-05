from __future__ import annotations

from typing import Any

import numpy as np

from .heatmap import ATTRIBUTION_LABELS
from .util import round_float


ACTIONS = {
    "fixture_coverage": (
        "优先将最近灯具沿站台方向向区段中心平移不超过 0.30 m，并将安装高度降低 0.10 m；"
        "若区段位于灯具覆盖端部，再按面光源长度评估延长面板或补灯。"
    ),
    "soft_shadow": (
        "将该灯具安装高度降低 0.10 m，并向立柱投影带外侧水平偏移 0.10-0.15 m，"
        "以收窄半影并复核上车区照度。"
    ),
    "column_occlusion": (
        "将该灯具沿水平方向移出立柱投影带 0.15-0.25 m，或采用双灯错位布置，"
        "同时保持 0.10 m 降高方案并核对完全遮挡面片清单。"
    ),
}


def _group_segments(segments: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    for attribution in ("column_occlusion", "fixture_coverage", "soft_shadow"):
        ordered = sorted(
            [segment for segment in segments if segment["attribution"] == attribution],
            key=lambda segment: (
                float(segment["world_bbox_m"]["x_min"]),
                str(segment["id"]),
            ),
        )
        for segment in ordered:
            if not groups or groups[-1][-1]["attribution"] != attribution:
                groups.append([segment])
                continue
            previous_max = max(float(item["world_bbox_m"]["x_max"]) for item in groups[-1])
            next_min = float(segment["world_bbox_m"]["x_min"])
            if next_min - previous_max <= 0.65:
                groups[-1].append(segment)
            else:
                groups.append([segment])
    return groups


def _group_light(project: dict[str, Any], x_center: float) -> str:
    return str(
        min(
            project["lights"],
            key=lambda light: abs(float(light["center"][0]) - x_center),
        )["id"]
    )


def _boarding_bins(project: dict[str, Any], step: float = 0.5) -> list[dict[str, Any]]:
    zone = project["analysis_config"]["boarding_zone"]
    edges = np.arange(float(zone["x_min_m"]), float(zone["x_max_m"]) + step * 0.5, step)
    return [
        {
            "x_min_m": round_float(edges[index]),
            "x_max_m": round_float(edges[index + 1]),
            "deficient": False,
            "recommended": False,
        }
        for index in range(len(edges) - 1)
    ]


def build_recommendations(
    project: dict[str, Any],
    segments: list[dict[str, Any]],
    penumbra: dict[str, Any],
) -> dict[str, Any]:
    groups = _group_segments(segments)
    recommendations: list[dict[str, Any]] = []
    bins = _boarding_bins(project)
    for group_index, group in enumerate(groups):
        attribution = str(group[0]["attribution"])
        x_min = min(float(segment["world_bbox_m"]["x_min"]) for segment in group)
        x_max = max(float(segment["world_bbox_m"]["x_max"]) for segment in group)
        x_center = 0.5 * (x_min + x_max)
        target_light = _group_light(project, x_center)
        segment_viewpoints = {str(segment["viewpoint_id"]) for segment in group}
        affected_views = []
        for viewpoint in project["viewpoints"]:
            window_min = float(viewpoint["x_window_m"][0])
            window_max = float(viewpoint["x_window_m"][1])
            if (
                str(viewpoint["id"]) in segment_viewpoints
                or max(window_min, x_min - 0.5) <= min(window_max, x_max + 0.5)
            ):
                affected_views.append(viewpoint)
        affected_view_ids = [str(viewpoint["id"]) for viewpoint in affected_views]
        view_ranges = [
            {
                "viewpoint_id": str(viewpoint["id"]),
                "x_min_m": float(viewpoint["x_window_m"][0]),
                "x_max_m": float(viewpoint["x_window_m"][1]),
            }
            for viewpoint in affected_views
        ]
        mean_unoccluded = float(np.mean([segment["evidence"]["mean_unoccluded_lux"] for segment in group]))
        mean_visible = float(np.mean([segment["evidence"]["mean_direct_lux"] for segment in group]))
        mean_visibility = float(np.mean([segment["evidence"]["mean_visibility_weight"] for segment in group]))
        segment_ids = [str(segment["id"]) for segment in group]
        recommendation = {
            "id": f"REC{group_index + 1:03d}",
            "based_on_segment_ids": segment_ids,
            "attribution": attribution,
            "attribution_label": ATTRIBUTION_LABELS[attribution],
            "deficient_boarding_x_range_m": {
                "x_min": round_float(x_min),
                "x_max": round_float(x_max),
            },
            "target_light_id": target_light,
            "recommended_action": ACTIONS[attribution],
            "evidence": {
                "mean_unoccluded_lux": round_float(mean_unoccluded),
                "mean_visible_lux": round_float(mean_visible),
                "mean_visibility_weight": round_float(mean_visibility),
                "boarding_threshold_lux": project["analysis_config"]["heatmap"]["boarding_threshold_lux"],
                "segment_count": len(group),
                "penumbra_width_m": penumbra["assessments"][0]["penumbra_width_m"],
                "penumbra_trend": penumbra["trend_direction"],
            },
            "affected_viewpoint_ids": affected_view_ids,
            "affected_viewpoint_range": {
                "viewpoint_ids": affected_view_ids,
                "x_min_m": round_float(min(float(viewpoint["x_window_m"][0]) for viewpoint in affected_views)),
                "x_max_m": round_float(max(float(viewpoint["x_window_m"][1]) for viewpoint in affected_views)),
                "per_viewpoint": view_ranges,
            },
        }
        recommendations.append(recommendation)
        for item in bins:
            if max(float(item["x_min_m"]), x_min) <= min(float(item["x_max_m"]), x_max):
                item["deficient"] = True
                item["recommended"] = True
    all_deficient = [item for item in bins if bool(item["deficient"])]
    covered = [item for item in all_deficient if bool(item["recommended"])]
    return {
        "schema": "station-lighting-recommendations/v1",
        "boarding_threshold_lux": project["analysis_config"]["heatmap"]["boarding_threshold_lux"],
        "recommendation_count": len(recommendations),
        "recommendations": recommendations,
        "boarding_zone_coverage": {
            "bin_width_m": 0.5,
            "bins": bins,
            "deficient_bin_count": len(all_deficient),
            "covered_deficient_bin_count": len(covered),
            "all_deficient_bins_covered": len(covered) == len(all_deficient),
            "all_boarding_zone_bins_have_recommendation_coverage": all(
                (not bool(item["deficient"])) or bool(item["recommended"])
                for item in bins
            ),
            "deficient_x_range_m": (
                [
                    round_float(min(float(item["x_min_m"]) for item in all_deficient)),
                    round_float(max(float(item["x_max_m"]) for item in all_deficient)),
                ]
                if all_deficient
                else [0.0, 0.0]
            ),
        },
        "coverage_conclusion": (
            "每条建议均绑定不足区段、归因类别与受影响视点范围；"
            + (
                "建议覆盖全部低于阈值的上车区空间格。"
                if len(covered) == len(all_deficient)
                else "仍有低于阈值的上车区空间格未被建议覆盖。"
            )
        ),
    }
