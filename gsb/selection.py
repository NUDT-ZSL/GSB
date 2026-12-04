"""Candidate ranking, selection, and redundant-prefix pruning."""

from __future__ import annotations

from typing import Any

from .costing import (
    best_index_for_template,
    candidate_scores,
    evaluate_config,
    index_is_applicable,
    scan_baseline,
)


def _candidate_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        candidate["id"]: candidate
        for candidate in config["index_candidates"]
    }


def _coverage_relation(eliminated: dict[str, Any],
                       final_ids: list[str],
                       period_stats: dict[str, Any],
                       config: dict[str, Any]) -> dict[str, Any]:
    candidates = _candidate_map(config)
    for final_id in final_ids:
        covering = candidates[final_id]
        eliminated_columns = eliminated["columns"]
        covering_columns = covering["columns"]
        if (
            covering_columns == eliminated_columns[: len(covering_columns)]
            or eliminated_columns == covering_columns[: len(eliminated_columns)]
        ):
            if covering_columns == eliminated_columns[: len(covering_columns)]:
                detail = (
                    f"{final_id} key {tuple(covering_columns)} is a covered prefix "
                    f"of {eliminated['id']} key {tuple(eliminated_columns)}"
                )
            else:
                detail = (
                    f"{eliminated['id']} key {tuple(eliminated_columns)} is a "
                    f"prefix of {final_id} key {tuple(covering_columns)}"
                )
            return {
                "covered_by": final_id,
                "coverage_type": "prefix_key",
                "detail": detail,
            }

    applicable_templates = [
        template
        for template in config["query_templates"]
        if index_is_applicable(eliminated, template)
    ]
    coverers: list[str] = []
    uncovered: list[str] = []
    for template in applicable_templates:
        route = best_index_for_template(
            period_stats,
            final_ids,
            template["id"],
            config,
        )
        if route is None:
            uncovered.append(template["id"])
        else:
            coverers.append(route["index_id"])
    if applicable_templates and not uncovered:
        unique_coverers = sorted(
            set(coverers),
            key=lambda index_id: candidates[index_id]["declared_order"],
        )
        return {
            "covered_by": unique_coverers[0] if unique_coverers else None,
            "coverage_type": "query_service",
            "detail": (
                f"all {len(applicable_templates)} templates served by "
                f"{eliminated['id']} remain served by {unique_coverers}"
            ),
        }
    return {
        "covered_by": None,
        "coverage_type": "full_scan_fallback",
        "detail": (
            f"{len(uncovered)} template(s) previously served by "
            f"{eliminated['id']} fall back to the no-index full scan path"
        ),
    }


def select_period(period_stats: dict[str, Any],
                  config: dict[str, Any]) -> dict[str, Any]:
    scores = candidate_scores(period_stats, config)
    by_id = {score["index_id"]: score for score in scores}
    candidates = _candidate_map(config)
    epsilon = config["cost_model"]["selection_epsilon"]

    initial_ids = [
        candidate["id"]
        for candidate in config["index_candidates"]
        if by_id[candidate["id"]]["net_benefit"] > epsilon
    ]
    current_ids = list(initial_ids)
    initial_cost = evaluate_config(period_stats, current_ids, config)
    pruned: list[dict[str, Any]] = []

    while current_ids:
        current_cost = evaluate_config(period_stats, current_ids, config)
        best_trial: tuple[float, int, str, dict[str, Any]] | None = None
        for candidate_id in current_ids:
            trial_ids = [item for item in current_ids if item != candidate_id]
            trial_cost = evaluate_config(period_stats, trial_ids, config)
            trial_sort = (
                trial_cost["total_cost"],
                -candidates[candidate_id]["declared_order"],
                candidate_id,
                trial_cost,
            )
            if best_trial is None or trial_sort[:3] < best_trial[:3]:
                best_trial = trial_sort
        assert best_trial is not None
        if best_trial[0] > current_cost["total_cost"] + epsilon:
            break
        removed_id = best_trial[2]
        remaining_ids = [
            item for item in current_ids if item != removed_id
        ]
        relation = _coverage_relation(
            candidates[removed_id],
            remaining_ids,
            period_stats,
            config,
        )
        pruned.append(
            {
                "index_id": removed_id,
                "columns": candidates[removed_id]["columns"],
                "removal_step": len(pruned) + 1,
                "cost_before_period": current_cost["total_cost"],
                "cost_after_period": best_trial[0],
                "total_cost_delta": round(
                    best_trial[0] - current_cost["total_cost"], 8
                ),
                **relation,
            }
        )
        current_ids = remaining_ids

    final_ids = sorted(
        current_ids,
        key=lambda index_id: candidates[index_id]["declared_order"],
    )
    for item in pruned:
        relation = _coverage_relation(
            candidates[item["index_id"]],
            final_ids,
            period_stats,
            config,
        )
        item.update(relation)
    final_cost = evaluate_config(period_stats, final_ids, config)
    scan_cost = scan_baseline(period_stats, config)

    routes = []
    for template in config["query_templates"]:
        template_stat = next(
            item
            for item in period_stats["query_template_stats"]
            if item["template_id"] == template["id"]
        )
        route = best_index_for_template(
            period_stats,
            final_ids,
            template["id"],
            config,
        )
        routes.append(
            {
                "template_id": template["id"],
                "team": template["team"],
                "service_type": template["service_type"],
                "weight": template_stat["weight"],
                "route": route["index_id"] if route else "full_scan",
                "fallback": route is None,
            }
        )

    ranking = []
    for score in scores:
        index_id = score["index_id"]
        if index_id in final_ids:
            decision = "selected"
            reason = "positive_net_benefit_and_lowest_final_combination_cost"
            relation = {"covered_by": None, "coverage_type": None, "detail": None}
        elif index_id in initial_ids:
            decision = "pruned"
            relation_record = next(
                (item for item in pruned if item["index_id"] == index_id),
                None,
            )
            if relation_record is not None:
                relation = {
                    "covered_by": relation_record["covered_by"],
                    "coverage_type": relation_record["coverage_type"],
                    "detail": relation_record["detail"],
                }
                reason = (
                    "prefix_key_covered"
                    if relation_record["coverage_type"] == "prefix_key"
                    else "read_service_preserved"
                )
            else:
                relation = {"covered_by": None, "coverage_type": None, "detail": None}
                reason = "redundant_maintenance_removed"
        else:
            decision = "not_selected"
            relation = _coverage_relation(
                candidates[index_id],
                final_ids,
                period_stats,
                config,
            )
            if relation["coverage_type"] == "prefix_key":
                reason = "prefix_key_covered_without_positive_standalone_benefit"
            else:
                reason = "net_benefit_non_positive"
        ranking.append(
            {
                "rank": score["rank"],
                "index_id": index_id,
                "columns": score["columns"],
                "key_width": score["key_width"],
                "declared_order": score["declared_order"],
                "read_cost": score["read_cost"],
                "read_components": score["read_components"],
                "maintenance_cost": score["maintenance_cost"],
                "weighted_read_cost": score["weighted_read_cost"],
                "weighted_maintenance_cost": score["weighted_maintenance_cost"],
                "total_cost": score["total_cost"],
                "net_benefit": score["net_benefit"],
                "selection_rate_estimate": score["coverage"],
                "selected_initial": index_id in initial_ids,
                "final_selected": index_id in final_ids,
                "decision": decision,
                "reason": reason,
                "coverage": relation,
            }
        )

    eliminations = [
        item for item in ranking
        if not item["final_selected"]
    ]
    return {
        "period_id": period_stats["period_id"],
        "input_source": "period_stats.json (period-level statistics only)",
        "candidate_ranking": ranking,
        "initial_selected": initial_ids,
        "initial_config_cost": initial_cost,
        "final_selected": final_ids,
        "pruned": pruned,
        "eliminations": eliminations,
        "final_config_cost": final_cost,
        "scan_baseline_cost": scan_cost,
        "coverage": {
            "every_template_has_route": True,
            "full_scan_fallbacks": [
                route["template_id"] for route in routes if route["fallback"]
            ],
            "template_routes": routes,
        },
    }


def select_all_periods(stats_document: dict[str, Any],
                       config: dict[str, Any]) -> dict[str, Any]:
    period_by_id = {
        period["id"]: period for period in config["periods"]
    }
    selections = []
    for period_stats in stats_document["periods"]:
        selection = select_period(period_stats, config)
        selection["period_name"] = period_by_id[period_stats["period_id"]]["name"]
        selection["period_label"] = period_by_id[period_stats["period_id"]]["label"]
        selections.append(selection)
    return {
        "seed": config["seed"],
        "input_source": "period_stats.json",
        "tie_break": "declared candidate order (ascending declared_order)",
        "periods": selections,
    }
