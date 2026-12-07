"""Disagreement and low-confidence review queue."""

from __future__ import annotations

from typing import Any

from .models import PreparedDataset


def build_review_queue(
    dataset: PreparedDataset,
    score_records: list[dict[str, Any]],
    min_support: int = 5,
    high_relevance: float = 2.0,
    low_score: float = 0.34,
    high_score: float = 0.67,
    high_raw_click_rate: float = 0.50,
) -> dict[str, Any]:
    """Flag score/click disagreements and statistically weak evidence."""

    queue = []
    for score in score_records:
        reasons: list[str] = []
        direction: str | None = None
        severity = 0
        true_relevance = score.get("true_relevance")
        raw_clicks = int(score["raw_clicks"])
        raw_click_rate = float(score["raw_click_rate"])
        weighted_score = float(score["score"])
        support_count = int(score["known_click_observations"])
        missing_clicks = int(score["missing_click_observations"])

        if (
            true_relevance is not None
            and float(true_relevance) >= high_relevance
            and raw_clicks == 0
        ):
            direction = "真实相关性高但零点击"
            reasons.append(
                "true relevance is high but no clicked exposure supports the document"
            )
            severity = max(severity, 4)
        if (
            true_relevance is not None
            and float(true_relevance) >= high_relevance
            and weighted_score <= low_score
        ):
            direction = direction or "真实相关性高但加权得分低"
            reasons.append(
                "metadata relevance is high yet the IPS-weighted score is low"
            )
            severity = max(severity, 3)
        if raw_click_rate >= high_raw_click_rate and weighted_score <= low_score:
            direction = direction or "点击高但加权后相关性低"
            reasons.append(
                "raw clicks are frequent, but most are explained away after inverse-propensity correction"
            )
            severity = max(severity, 4)
        if (
            true_relevance is not None
            and float(true_relevance) <= 1.0
            and weighted_score >= high_score
        ):
            direction = direction or "加权得分高但真实相关性低"
            reasons.append(
                "weighted relevance is high while the metadata relevance label is low"
            )
            severity = max(severity, 3)
        if support_count < min_support:
            reasons.append(
                f"only {support_count} known-click samples support the score; minimum is {min_support}"
            )
            severity = max(severity, 2)
        significant_missing = missing_clicks >= 3 and missing_clicks > max(
            2, support_count * 0.20
        )
        if significant_missing:
            reasons.append(
                f"{missing_clicks} exposure(s) lack a click field, a material share of the evidence"
            )
            severity = max(severity, 1)
        bucket_stability = "high"
        if score.get("position_buckets") and score.get("mean_weight", 0.0):
            # Per-bucket stability is carried on the primary driver, while the
            # full provenance table is the authoritative audit source.
            driver = score.get("primary_driver") or {}
            bucket_stability = driver.get("bucket_stability", "unknown")
            if bucket_stability in {"low", "unusable", "medium"}:
                reasons.append(
                    f"primary propensity bucket {driver.get('position_bucket')} has {bucket_stability} stability"
                )
                severity = max(severity, 2)

        if not reasons or severity < 2:
            continue
        if direction is None:
            direction = "低置信证据"
        queue.append(
            {
                "family_id": score["family_id"],
                "query_normalized": score["query_normalized"],
                "source_lang": score["source_lang"],
                "target_lang": score["target_lang"],
                "document_id": score["document_id"],
                "direction": direction,
                "reasons": reasons,
                "priority": severity,
                "supporting_sample_count": support_count,
                "missing_click_sample_count": missing_clicks,
                "raw_clicks": raw_clicks,
                "raw_click_rate": raw_click_rate,
                "ips_click_rate": score["ips_click_rate"],
                "weighted_relevance_score": weighted_score,
                "true_relevance": true_relevance,
                "position_buckets": score.get("position_buckets", []),
                "primary_bucket_stability": bucket_stability,
                "primary_weighted_sample": score.get("primary_driver"),
            }
        )

    queue.sort(
        key=lambda row: (
            -int(row["priority"]),
            row["family_id"],
            row["document_id"],
        )
    )
    return {
        "thresholds": {
            "high_relevance_grade": high_relevance,
            "low_weighted_score": low_score,
            "high_weighted_score": high_score,
            "high_raw_click_rate": high_raw_click_rate,
            "minimum_supporting_samples": min_support,
        },
        "item_count": len(queue),
        "items": queue,
    }
