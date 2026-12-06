"""Independent ground-truth comparison view."""

from __future__ import annotations

from typing import Any

from .utils import rounded


def build_audit_view(
    *,
    config: dict[str, Any],
    ground_truth: dict[str, Any],
    capacity_result: dict[str, Any],
    decision_result: dict[str, Any],
) -> dict[str, Any]:
    truth_points = ground_truth["saturation_points"]
    decisions = {item["dimension"]: item for item in decision_result["decisions"]}
    tolerance = float(config["thresholds"].get("fit_deviation_tolerance_pct", 8.0))
    rows: list[dict[str, Any]] = []

    for dimension_result in capacity_result["dimensions"]:
        dimension = dimension_result["dimension"]
        truth = float(truth_points[dimension]["value"])
        fit_value = dimension_result["saturation_point"]["estimate"]
        fit = float(fit_value) if fit_value is not None else None
        decision = decisions[dimension]
        load = decision["basis"]["current_load"]
        threshold = float(decision["basis"]["headroom_trigger_pct"])
        current_replicas = int(decision["basis"]["current_replicas"])
        target_headroom = float(decision["basis"]["target_headroom_pct"])
        per_replica = float(decision["basis"]["instance_capacity_per_replica"])
        max_replicas = int(config["instance_spec"].get("max_replicas", current_replicas))

        signed_deviation = fit - truth if fit is not None else None
        deviation_pct = (
            signed_deviation / truth * 100.0
            if signed_deviation is not None and truth
            else None
        )
        fit_headroom = decision["basis"]["headroom_pct"]
        truth_headroom = ((truth - load) / truth * 100.0) if truth and load is not None else None
        truth_triggered = truth_headroom is not None and truth_headroom <= threshold
        trigger_matches = bool(decision["triggered"]) == bool(truth_triggered)
        truth_margin = (
            truth_headroom - threshold if truth_headroom is not None else None
        )
        fit_margin = fit_headroom - threshold if fit_headroom is not None else None

        if load is None:
            truth_expected_replicas = None
        else:
            target_fraction = max(0.0, min(0.99, target_headroom / 100.0))
            required = max(0.0, load) / (1.0 - target_fraction)
            truth_expected_replicas = min(
                max_replicas,
                max(current_replicas, int(__import__("math").ceil(required / per_replica))),
            )

        sat_owner = (
            "insufficient_data"
            if fit is None
            else "curve_fit"
            if abs(deviation_pct or 0.0) > tolerance
            else "within_tolerance"
        )
        if fit is None:
            trigger_owner = "insufficient_data"
        elif not trigger_matches:
            trigger_owner = "curve_fit"
        elif truth_margin is not None and abs(truth_margin) <= tolerance:
            trigger_owner = "threshold_rule"
        else:
            trigger_owner = "none"
        if fit is None:
            primary_owner = "insufficient_data"
        elif not trigger_matches:
            primary_owner = "curve_fit"
        elif sat_owner == "curve_fit":
            primary_owner = "curve_fit"
        elif trigger_owner == "threshold_rule":
            primary_owner = "threshold_rule"
        else:
            primary_owner = "within_tolerance"

        explanation_parts = []
        if fit is None:
            explanation_parts.append(
                "no fittable saturation point was available; decision is withheld as insufficient data"
            )
        else:
            explanation_parts.append(
                f"fit saturation deviation is {deviation_pct:.2f}% "
                f"(tolerance {tolerance:.2f}%)"
            )
        if fit is not None and not trigger_matches:
            explanation_parts.append(
                "trigger decision differs from the truth-based threshold check; "
                "the shared config threshold is unchanged, so the difference is attributed to curve fitting"
            )
        elif fit is not None and trigger_owner == "threshold_rule":
            explanation_parts.append(
                "the truth-based headroom is close to the configured threshold boundary"
            )
        elif fit is not None:
            explanation_parts.append("trigger decision agrees with the truth-based threshold check")

        rows.append(
            {
                "dimension": dimension,
                "label_zh": dimension_result["label_zh"],
                "ground_truth": {
                    "saturation_point": rounded(truth),
                    "source": "generator_embedded_ground_truth",
                },
                "fit": {
                    "saturation_point": rounded(fit) if fit is not None else None,
                    "confidence_interval_95": dimension_result["saturation_point"][
                        "confidence_interval_95"
                    ],
                    "confidence": dimension_result["confidence"]["label"],
                },
                "saturation_deviation": {
                    "signed": rounded(signed_deviation) if signed_deviation is not None else None,
                    "absolute_pct": rounded(abs(deviation_pct) if deviation_pct is not None else None),
                    "direction": (
                        "over_estimate"
                        if signed_deviation is not None and signed_deviation > 0
                        else "under_estimate"
                        if signed_deviation is not None and signed_deviation < 0
                        else "exact"
                        if signed_deviation == 0
                        else "unavailable"
                    ),
                    "within_config_tolerance": sat_owner == "within_tolerance",
                    "owner": sat_owner,
                },
                "trigger_check": {
                    "config_threshold_pct": rounded(threshold),
                    "fit_headroom_pct": fit_headroom,
                    "truth_headroom_pct": rounded(truth_headroom),
                    "actual_triggered": decision["triggered"],
                    "truth_expected_triggered": truth_triggered,
                    "match": trigger_matches,
                    "fit_margin_to_threshold_pct": rounded(fit_margin),
                    "truth_margin_to_threshold_pct": rounded(truth_margin),
                    "owner": trigger_owner,
                },
                "replica_check": {
                    "actual_suggested_replicas": decision["suggested_replicas"],
                    "truth_expected_replicas_if_allowed": truth_expected_replicas,
                    "decision_status": decision["status"],
                    "comparison": (
                        "not_withheld"
                        if decision["suggested_replicas"] is not None
                        else "withheld_by_decision_gate"
                    ),
                },
                "attribution": {
                    "primary_owner": primary_owner,
                    "saturation_owner": sat_owner,
                    "trigger_owner": trigger_owner,
                    "explanation": "; ".join(explanation_parts),
                },
                "cited_in_decision": {
                    "primary_curve_id": decision["basis"]["primary_curve_id"],
                    "secondary_curve_id": decision["basis"]["secondary_curve_id"],
                    "decision_id": decision["decision_id"],
                },
            }
        )

    return {
        "schema_version": "1.0",
        "purpose": (
            "Independent comparison against generator-embedded saturation truth and "
            "the configured trigger threshold; excludes truth from production fitting."
        ),
        "tolerance_pct": tolerance,
        "dimensions": rows,
        "summary": {
            "max_abs_saturation_deviation_pct": max(
                [
                    row["saturation_deviation"]["absolute_pct"]
                    for row in rows
                    if row["saturation_deviation"]["absolute_pct"] is not None
                ],
                default=None,
            ),
            "trigger_matches": sum(1 for row in rows if row["trigger_check"]["match"]),
            "trigger_mismatches": sum(
                1 for row in rows if not row["trigger_check"]["match"]
            ),
            "primary_owners": {
                owner: sum(1 for row in rows if row["attribution"]["primary_owner"] == owner)
                for owner in (
                    "curve_fit",
                    "threshold_rule",
                    "within_tolerance",
                    "insufficient_data",
                )
            },
        },
    }

