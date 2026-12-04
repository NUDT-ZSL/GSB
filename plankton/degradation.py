"""Degradation flags for matching / pose / triangulation failure regions."""

from __future__ import annotations


def collect_degradation(match_reports: dict, pose_results: dict, point_records: list,
                        segmentation_noise_ids: list, low_texture_frames: list) -> dict:
    events = []

    for frame_pair, report in match_reports.items():
        if report.get("degraded"):
            events.append(
                {
                    "region": f"frame_pair {frame_pair}",
                    "category": "matching_insufficient",
                    "reason": report.get("reason", "insufficient matches"),
                    "excluded_from_count": True,
                }
            )

    for frame_pair, result in pose_results.items():
        if not result.reliable:
            events.append(
                {
                    "region": f"frame_pair {frame_pair}",
                    "category": "pose_unreliable",
                    "reason": result.reason,
                    "excluded_from_count": True,
                }
            )
        elif result.ambiguity:
            events.append(
                {
                    "region": f"frame_pair {frame_pair}",
                    "category": "pose_ambiguity",
                    "reason": result.reason,
                    "excluded_from_count": True,
                }
            )

    rejected_points = 0
    for record in point_records:
        if not record.accepted:
            rejected_points += 1
            events.append(
                {
                    "region": f"point track {record.frame_ids}",
                    "category": "triangulation_rejected",
                    "reason": "; ".join(record.reject_reasons),
                    "excluded_from_count": True,
                }
            )

    for point_id in segmentation_noise_ids:
        events.append(
            {
                "region": f"point id {point_id}",
                "category": "unclustered_point",
                "reason": "point not assigned to any dense individual cluster",
                "excluded_from_count": True,
            }
        )

    for frame_id in low_texture_frames:
        events.append(
            {
                "region": f"frame {frame_id}",
                "category": "weak_texture",
                "reason": "scenario-level weak texture: reduced feature density",
                "excluded_from_count": False,
            }
        )

    summary = {}
    for event in events:
        summary[event["category"]] = summary.get(event["category"], 0) + 1
    return {
        "events": events,
        "category_counts": summary,
        "rejected_point_count": rejected_points,
        "excluded_from_individual_statistics": True,
    }
