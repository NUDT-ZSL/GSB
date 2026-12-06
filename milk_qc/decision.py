"""Batch recheck decision derived from segment reductions and invalid markers."""

from __future__ import annotations

from typing import Any

from .config import PipelineConfig


def build_recheck_decision(
    reductions: list[dict[str, Any]], config: PipelineConfig
) -> dict[str, Any]:
    segment_decisions: list[dict[str, Any]] = []
    trigger_counts = {
        "anomaly_max_reading_above_threshold": 0,
        "all_masked_segment": 0,
        "empty_segment": 0,
    }

    for reduction in reductions:
        reasons: list[dict[str, Any]] = []
        if reduction["status"] == "all_masked" and config.recheck_on_all_masked:
            reasons.append(
                {
                    "code": "all_masked_segment",
                    "message": "all valid-mask bits are false; segment metrics are unavailable",
                    "marker": reduction["marker"],
                    "masked_bit_count": reduction["length"],
                }
            )
            trigger_counts["all_masked_segment"] += 1
        elif reduction["status"] == "empty_segment" and config.recheck_on_empty_segment:
            reasons.append(
                {
                    "code": "empty_segment",
                    "message": "segment contains no collection elements; segment metrics are unavailable",
                    "marker": reduction["marker"],
                    "collection_size": 0,
                }
            )
            trigger_counts["empty_segment"] += 1
        elif reduction["status"] == "valid" and reduction["max"] > config.anomaly_threshold:
            reasons.append(
                {
                    "code": "anomaly_max_reading_above_threshold",
                    "message": "maximum valid reading is above the configured anomaly threshold",
                    "observed_max": reduction["max"],
                    "threshold": config.anomaly_threshold,
                    "segment_mean": reduction["mean"],
                    "valid_count": reduction["valid_count"],
                }
            )
            trigger_counts["anomaly_max_reading_above_threshold"] += 1

        segment_decisions.append(
            {
                "segment_id": reduction["segment_id"],
                "order": reduction["order"],
                "status": reduction["status"],
                "marker": reduction["marker"],
                "max": reduction["max"],
                "mean": reduction["mean"],
                "valid_count": reduction["valid_count"],
                "requires_recheck": bool(reasons),
                "reasons": reasons,
            }
        )

    triggering_segment_ids = [
        item["segment_id"] for item in segment_decisions if item["requires_recheck"]
    ]
    requires_recheck = bool(triggering_segment_ids)
    return {
        "schema_version": "1.0",
        "requires_recheck": requires_recheck,
        "decision": "RECHECK_REQUIRED" if requires_recheck else "NO_RECHECK_REQUIRED",
        "criteria": {
            "anomaly_max_reading_threshold": config.anomaly_threshold,
            "recheck_on_all_masked": config.recheck_on_all_masked,
            "recheck_on_empty_segment": config.recheck_on_empty_segment,
            "all_masked_marker": config.markers.all_masked,
            "empty_segment_marker": config.markers.empty_segment,
        },
        "basis": {
            "total_segments": len(reductions),
            "triggered_segment_count": len(triggering_segment_ids),
            "triggering_segment_ids": triggering_segment_ids,
            "counts": trigger_counts,
        },
        "segment_decisions": segment_decisions,
    }


__all__ = ["build_recheck_decision"]
