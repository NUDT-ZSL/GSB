"""Safety threshold alerts with reproducible attribution evidence."""

from __future__ import annotations

from typing import Any

import numpy as np

from .pose import angular_difference_deg


def default_thresholds() -> dict[str, Any]:
    return {
        "roll_max_deg": 9.0,
        "pitch_max_deg": 8.0,
        "yaw_reference_deg": 180.0,
        "yaw_max_deviation_deg": 25.0,
        "attribution": {
            "glare_body_fraction_threshold": 0.10,
            "glare_marker_fraction_threshold": 0.12,
            "low_confidence_threshold": 0.65,
            "high_confidence_threshold": 0.75,
            "neighbor_radius": 2,
            "neighbor_slope_threshold_deg_per_frame": 0.10,
        },
    }


def _channel_limit(channel: str, thresholds: dict[str, Any]) -> dict[str, Any]:
    if channel == "roll":
        return {"kind": "absolute", "limit": float(thresholds["roll_max_deg"]), "unit": "deg"}
    if channel == "pitch":
        return {"kind": "absolute", "limit": float(thresholds["pitch_max_deg"]), "unit": "deg"}
    return {
        "kind": "wrapped_reference",
        "reference": float(thresholds["yaw_reference_deg"]),
        "limit": float(thresholds["yaw_max_deviation_deg"]),
        "unit": "deg",
    }


def _channel_measurement(channel: str, pose: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, float]:
    value = float(pose[f"{channel}_deg"])
    if channel == "yaw":
        deviation = float(angular_difference_deg(value, float(thresholds["yaw_reference_deg"])))
        return {"value_deg": value, "deviation_deg": deviation, "abs_deviation_deg": abs(deviation)}
    return {"value_deg": value, "deviation_deg": value, "abs_deviation_deg": abs(value)}


def _neighbor_evidence(
    frame_index: int,
    channel: str,
    frame_records: list[dict[str, Any]],
    thresholds: dict[str, Any],
    radius: int,
) -> dict[str, Any]:
    neighbors = []
    values: list[float] = []
    indices: list[int] = []
    limit = _channel_limit(channel, thresholds)["limit"]
    for j in range(max(0, frame_index - radius), min(len(frame_records), frame_index + radius + 1)):
        if j == frame_index:
            continue
        record = frame_records[j]
        pose = record.get("pose")
        if not pose or record.get("tracking_status") != "tracked":
            neighbors.append(
                {
                    "frame": j,
                    "status": record.get("tracking_status"),
                    "reason_code": record.get("tracking", {}).get("reason_code"),
                    "pose": None,
                }
            )
            continue
        measurement = _channel_measurement(channel, pose, thresholds)
        exceed = measurement["abs_deviation_deg"] > limit
        neighbors.append(
            {
                "frame": j,
                "status": "tracked",
                "value_deg": float(pose[f"{channel}_deg"]),
                "deviation_deg": measurement["deviation_deg"],
                "abs_deviation_deg": measurement["abs_deviation_deg"],
                "exceeds_threshold": bool(exceed),
                "trend_label": record.get("trend", {}).get("label"),
            }
        )
        if channel == "yaw":
            values.append(float(angular_difference_deg(pose["yaw_deg"], thresholds["yaw_reference_deg"])))
        else:
            values.append(float(pose[f"{channel}_deg"]))
        indices.append(j)

    slope = None
    if len(values) >= 2:
        slope = float(np.polyfit(np.asarray(indices, dtype=np.float64), np.asarray(values), 1)[0])
    return {
        "radius": radius,
        "neighbors": neighbors,
        "tracked_neighbor_count": len(values),
        "exceeding_neighbor_count": sum(1 for item in neighbors if item.get("exceeds_threshold")),
        "lost_neighbor_count": sum(1 for item in neighbors if item.get("status") != "tracked"),
        "neighbor_slope_deg_per_frame": slope,
    }


def _attribution(
    *,
    channel: str,
    frame_index: int,
    pose: dict[str, Any],
    record: dict[str, Any],
    neighbor: dict[str, Any],
    trend_label: str,
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    cfg = thresholds["attribution"]
    tracking = record.get("tracking", {})
    mask = tracking.get("mask_evidence", {})
    body_glare = float(mask.get("body_roi_glare_fraction", 0.0))
    marker_coverages = [
        float(item.get("mask_fraction", 0.0))
        for item in mask.get(
            "predicted_marker_mask_coverage",
            mask.get("marker_mask_coverage", []),
        )
    ]
    max_marker_glare = max(marker_coverages, default=0.0)
    confidence = float(tracking.get("tracking_confidence", 0.0))
    matched_count = int(tracking.get("matched_count", 0))
    expected_count = int(tracking.get("expected_feature_count", 5))
    missing_count = max(0, expected_count - matched_count)
    neighbor_slope = neighbor.get("neighbor_slope_deg_per_frame")
    consistent_neighbors = int(neighbor.get("exceeding_neighbor_count", 0))
    lost_neighbors = int(neighbor.get("lost_neighbor_count", 0))

    if (
        confidence >= float(cfg["high_confidence_threshold"])
        and body_glare < float(cfg["glare_body_fraction_threshold"])
        and max_marker_glare < float(cfg["glare_marker_fraction_threshold"])
        and consistent_neighbors >= 1
        and (trend_label == "tilting" or (neighbor_slope is not None and abs(neighbor_slope) >= float(cfg["neighbor_slope_threshold_deg_per_frame"])))
    ):
        label = "true_tilt"
        rule_id = "ATTR_REAL_TILT_SUSTAINED"
        description = (
            "高置信度、低反光覆盖，且邻域存在同向超差；姿态走势表明超差来自真实姿态变化而非单帧干扰。"
        )
        checks = [
            {
                "name": "tracking_confidence",
                "observed": confidence,
                "operator": ">=",
                "threshold": float(cfg["high_confidence_threshold"]),
            },
            {
                "name": "body_glare_fraction",
                "observed": body_glare,
                "operator": "<",
                "threshold": float(cfg["glare_body_fraction_threshold"]),
            },
            {
                "name": "neighbor_exceeding_count",
                "observed": consistent_neighbors,
                "operator": ">=",
                "threshold": 1,
            },
            {
                "name": "neighbor_slope_deg_per_frame",
                "observed": neighbor_slope,
                "operator": "abs(observed)>=",
                "threshold": float(cfg["neighbor_slope_threshold_deg_per_frame"]),
            },
        ]
    elif body_glare >= float(cfg["glare_body_fraction_threshold"]) or max_marker_glare >= float(
        cfg["glare_marker_fraction_threshold"]
    ):
        label = "glare_interference"
        rule_id = "ATTR_GLARE_COVERAGE"
        description = "浮标区域或特征标记被反光掩码覆盖，超差同时伴随可见度下降，优先归因于反光干扰。"
        checks = [
            {
                "name": "body_glare_fraction",
                "observed": body_glare,
                "operator": ">=",
                "threshold": float(cfg["glare_body_fraction_threshold"]),
            },
            {
                "name": "max_marker_glare_fraction",
                "observed": max_marker_glare,
                "operator": ">=",
                "threshold": float(cfg["glare_marker_fraction_threshold"]),
            },
        ]
    elif (
        confidence < float(cfg["low_confidence_threshold"])
        or missing_count > 0
        or lost_neighbors > 0
    ):
        label = "feature_loss"
        rule_id = "ATTR_FEATURE_DEGRADED"
        description = "跟踪置信度偏低、存在未匹配特征或邻近帧跟踪丢失；该超差不能直接作为真实倾斜证据。"
        checks = [
            {
                "name": "tracking_confidence",
                "observed": confidence,
                "operator": "<",
                "threshold": float(cfg["low_confidence_threshold"]),
            },
            {
                "name": "missing_feature_count",
                "observed": missing_count,
                "operator": ">",
                "threshold": 0,
            },
            {
                "name": "lost_neighbor_count",
                "observed": lost_neighbors,
                "operator": ">",
                "threshold": 0,
            },
        ]
    else:
        label = "true_tilt"
        rule_id = "ATTR_REAL_TILT_ISOLATED_HIGH_CONFIDENCE"
        description = "反光覆盖低且跟踪置信度达标；在无邻帧丢失时，按真实姿态超差处理。"
        checks = [
            {
                "name": "tracking_confidence",
                "observed": confidence,
                "operator": ">=",
                "threshold": float(cfg["low_confidence_threshold"]),
            },
            {
                "name": "body_glare_fraction",
                "observed": body_glare,
                "operator": "<",
                "threshold": float(cfg["glare_body_fraction_threshold"]),
            },
        ]

    return {
        "label": label,
        "label_zh": {
            "glare_interference": "反光干扰",
            "feature_loss": "特征丢失",
            "true_tilt": "真实倾斜",
        }[label],
        "rule_id": rule_id,
        "rule_description": description,
        "checks": checks,
        "evidence": {
            "frame": frame_index,
            "tracking_confidence": confidence,
            "matched_count": matched_count,
            "expected_feature_count": expected_count,
            "body_roi_glare_fraction": body_glare,
            "marker_mask_coverage": mask.get("marker_mask_coverage", []),
            "predicted_marker_mask_coverage": mask.get("predicted_marker_mask_coverage", []),
            "frame_glare_fraction": mask.get("frame_glare_fraction", 0.0),
            "fog_visibility": tracking.get("fog_visibility", 0.0),
            "neighbor_pose_trend": neighbor,
            "trend_label": trend_label,
            "current_value_deg": pose.get(f"{channel}_deg"),
            "channel": channel,
        },
    }


def evaluate_alerts(
    frame_records: list[dict[str, Any]],
    *,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = {**default_thresholds(), **(thresholds or {})}
    if "attribution" in (thresholds or {}):
        cfg["attribution"] = {
            **default_thresholds()["attribution"],
            **(thresholds or {}).get("attribution", {}),
        }
    alerts: list[dict[str, Any]] = []
    suppressed = []
    for index, record in enumerate(frame_records):
        tracking = record.get("tracking", {})
        pose = record.get("pose")
        if tracking.get("status") != "tracked" or not pose:
            if tracking.get("status") == "lost":
                suppressed.append(
                    {
                        "frame": index,
                        "reason_code": tracking.get("reason_code"),
                        "reason": "跟踪丢失帧不参与阈值告警（仍保留在序列中）",
                    }
                )
            continue
        trend_label = record.get("trend", {}).get("label", "insufficient")
        for channel in ("roll", "pitch", "yaw"):
            measurement = _channel_measurement(channel, pose, cfg)
            limit = _channel_limit(channel, cfg)
            if measurement["abs_deviation_deg"] <= limit["limit"]:
                continue
            neighbor = _neighbor_evidence(
                index,
                channel,
                frame_records,
                cfg,
                int(cfg["attribution"]["neighbor_radius"]),
            )
            attribution = _attribution(
                channel=channel,
                frame_index=index,
                pose=pose,
                record=record,
                neighbor=neighbor,
                trend_label=trend_label,
                thresholds=cfg,
            )
            alerts.append(
                {
                    "alert_id": f"AL-{index:04d}-{channel.upper()}",
                    "frame": index,
                    "time_s": record.get("time_s"),
                    "channel": channel,
                    "value_deg": measurement["value_deg"],
                    "deviation_deg": measurement["deviation_deg"],
                    "limit_deg": limit["limit"],
                    "exceedance_deg": float(measurement["abs_deviation_deg"] - limit["limit"]),
                    "severity": "critical" if measurement["abs_deviation_deg"] > limit["limit"] * 1.35 else "warning",
                    "limit_rule": limit,
                    "attribution": attribution,
                    "trend_label_at_frame": trend_label,
                }
            )

    by_label = {"glare_interference": 0, "feature_loss": 0, "true_tilt": 0}
    for alert in alerts:
        by_label[alert["attribution"]["label"]] += 1
    return {
        "thresholds": cfg,
        "alerts": alerts,
        "alert_count": len(alerts),
        "alert_count_by_attribution": by_label,
        "suppressed_by_tracking_loss": suppressed,
        "rules": {
            "threshold_rule": "tracked pose deviation > configured safety threshold",
            "tracking_loss_rule": "lost frames remain in sequence but are excluded from safety alerts",
            "attribution_rule": "explicit threshold checks on glare coverage, marker coverage, confidence and neighboring trend",
        },
    }
