"""Read and maintenance cost estimation built from period statistics only."""

from __future__ import annotations

from typing import Any


def _candidate_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        candidate["id"]: candidate
        for candidate in config["index_candidates"]
    }


def _template_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        template["id"]: template
        for template in config["query_templates"]
    }


def predicate_columns(template: dict[str, Any]) -> list[str]:
    columns = ["team"]
    if template.get("service_type") is not None:
        columns.append("service_type")
    return columns


def constrained_prefix(candidate: dict[str, Any],
                       template: dict[str, Any]) -> list[str]:
    predicates = set(predicate_columns(template))
    prefix: list[str] = []
    for column in candidate["columns"]:
        if column not in predicates:
            break
        prefix.append(column)
    return prefix


def index_is_applicable(candidate: dict[str, Any],
                        template: dict[str, Any]) -> bool:
    if not candidate["columns"]:
        return False
    return candidate["columns"][0] in predicate_columns(template)


def matching_rows_for_prefix(period_stats: dict[str, Any],
                             prefix: list[str],
                             template: dict[str, Any]) -> int:
    prefix_set = set(prefix)
    if prefix_set == {"team"}:
        return int(period_stats["team_counts"][template["team"]])
    if prefix_set == {"service_type"}:
        return int(period_stats["service_counts"][template["service_type"]])
    if prefix_set == {"team", "service_type"}:
        return int(
            period_stats["team_service_counts"][template["team"]][template["service_type"]]
        )
    raise ValueError(f"unsupported constrained prefix: {prefix}")


def template_matching_rows(period_stats: dict[str, Any],
                           template: dict[str, Any]) -> int:
    if template["service_type"] is None:
        return int(period_stats["team_counts"][template["team"]])
    return int(
        period_stats["team_service_counts"][template["team"]][template["service_type"]]
    )


def full_scan_cost(model: dict[str, Any], record_count: int) -> dict[str, float]:
    scan = model["full_scan_fixed"] + record_count * model["full_scan_row"]
    return {
        "total": scan,
        "fixed": model["full_scan_fixed"],
        "scan": record_count * model["full_scan_row"],
        "table_lookup": 0.0,
        "residual_filter": 0.0,
    }


def index_query_cost(candidate: dict[str, Any],
                     template: dict[str, Any],
                     period_stats: dict[str, Any],
                     model: dict[str, Any]) -> dict[str, Any] | None:
    if not index_is_applicable(candidate, template):
        return None
    prefix = constrained_prefix(candidate, template)
    prefix_rows = matching_rows_for_prefix(period_stats, prefix, template)
    final_rows = template_matching_rows(period_stats, template)
    residual_rows = max(0, prefix_rows - final_rows)
    index_scan = prefix_rows * model["index_scan_row"]
    table_lookup = prefix_rows * model["table_lookup_row"]
    residual_filter = residual_rows * model["residual_filter_row"]
    total = (
        model["index_seek_fixed"]
        + index_scan
        + table_lookup
        + residual_filter
    )
    return {
        "total": total,
        "fixed": model["index_seek_fixed"],
        "scan": index_scan,
        "table_lookup": table_lookup,
        "residual_filter": residual_filter,
        "prefix_columns": prefix,
        "prefix_rows": prefix_rows,
        "result_rows": final_rows,
    }


def evaluate_config(period_stats: dict[str, Any], selected_ids: list[str],
                    config: dict[str, Any]) -> dict[str, Any]:
    model = config["cost_model"]
    candidates = _candidate_map(config)
    templates = _template_map(config)
    selected_ids = list(selected_ids)
    record_count = int(period_stats["record_count"])
    read_components = {
        "index_seek": 0.0,
        "index_scan": 0.0,
        "table_lookup": 0.0,
        "residual_filter": 0.0,
        "full_scan_fixed": 0.0,
        "full_scan_scan": 0.0,
        "active_index_overhead": 0.0,
    }
    template_plan = []
    query_cost = 0.0
    total_query_volume = 0.0

    for template_stat in period_stats["query_template_stats"]:
        template = templates[template_stat["template_id"]]
        volume = float(template_stat["effective_query_volume"])
        total_query_volume += volume
        best: tuple[float, str, dict[str, Any], dict[str, Any]] | None = None
        for candidate_id in selected_ids:
            candidate = candidates[candidate_id]
            detail = index_query_cost(candidate, template, period_stats, model)
            if detail is None:
                continue
            if best is None or detail["total"] < best[0] - model["selection_epsilon"]:
                best = (detail["total"], candidate_id, candidate, detail)
            elif abs(detail["total"] - best[0]) <= model["selection_epsilon"]:
                if candidate["declared_order"] < best[2]["declared_order"]:
                    best = (detail["total"], candidate_id, candidate, detail)

        if best is None:
            detail = full_scan_cost(model, record_count)
            query_cost += volume * detail["total"]
            read_components["full_scan_fixed"] += volume * detail["fixed"]
            read_components["full_scan_scan"] += volume * detail["scan"]
            template_plan.append(
                {
                    "template_id": template["id"],
                    "query_volume": round(volume, 8),
                    "path": "full_scan",
                    "index_id": None,
                    "per_query_cost": round(detail["total"], 8),
                    "index_rows_scanned": None,
                    "table_rows_looked_up": None,
                }
            )
            continue

        cost, candidate_id, candidate, detail = best
        query_cost += volume * cost
        read_components["index_seek"] += volume * detail["fixed"]
        read_components["index_scan"] += volume * detail["scan"]
        read_components["table_lookup"] += volume * detail["table_lookup"]
        read_components["residual_filter"] += volume * detail["residual_filter"]
        template_plan.append(
            {
                "template_id": template["id"],
                "query_volume": round(volume, 8),
                "path": candidate_id,
                "index_id": candidate_id,
                "per_query_cost": round(cost, 8),
                "prefix_columns": detail["prefix_columns"],
                "index_rows_scanned": detail["prefix_rows"],
                "table_rows_looked_up": detail["prefix_rows"],
                "result_rows": detail["result_rows"],
            }
        )

    active_overhead = (
        total_query_volume
        * len(selected_ids)
        * model["active_index_query_overhead"]
    )
    read_components["active_index_overhead"] = active_overhead
    read_cost = query_cost + active_overhead
    maintenance_cost = (
        record_count
        * sum(candidates[index_id]["key_width"] for index_id in selected_ids)
        * model["maintenance_row_key_unit"]
    )
    read_weight = float(period_stats["load"]["read_weight"])
    write_weight = float(period_stats["load"]["write_weight"])
    weighted_read = read_weight * read_cost
    weighted_maintenance = write_weight * maintenance_cost
    return {
        "period_id": period_stats["period_id"],
        "selected_indexes": selected_ids,
        "selected_count": len(selected_ids),
        "record_count": record_count,
        "query_volume": round(total_query_volume, 8),
        "read_cost": round(read_cost, 8),
        "read_components": {
            key: round(value, 8) for key, value in read_components.items()
        },
        "query_cost_before_overhead": round(query_cost, 8),
        "maintenance_cost": round(maintenance_cost, 8),
        "read_weight": read_weight,
        "write_weight": write_weight,
        "weighted_read_cost": round(weighted_read, 8),
        "weighted_maintenance_cost": round(weighted_maintenance, 8),
        "total_cost": round(weighted_read + weighted_maintenance, 8),
        "template_plan": template_plan,
    }


def scan_baseline(period_stats: dict[str, Any],
                  config: dict[str, Any]) -> dict[str, Any]:
    return evaluate_config(period_stats, [], config)


def full_index_baseline(period_stats: dict[str, Any],
                        config: dict[str, Any]) -> dict[str, Any]:
    all_ids = [
        candidate["id"] for candidate in config["index_candidates"]
    ]
    return evaluate_config(period_stats, all_ids, config)


def candidate_scores(period_stats: dict[str, Any],
                     config: dict[str, Any]) -> list[dict[str, Any]]:
    baseline = scan_baseline(period_stats, config)
    scores = []
    for candidate in config["index_candidates"]:
        evaluated = evaluate_config(period_stats, [candidate["id"]], config)
        net_benefit = baseline["total_cost"] - evaluated["total_cost"]
        total_query_volume = sum(
            item["query_volume"] for item in evaluated["template_plan"]
        )
        indexed_plan = [
            item for item in evaluated["template_plan"]
            if item["index_id"] == candidate["id"]
        ]
        indexed_volume = sum(item["query_volume"] for item in indexed_plan)
        weighted_prefix_rows = sum(
            item["query_volume"] * (item["index_rows_scanned"] or 0)
            for item in indexed_plan
        )
        weighted_result_rows = sum(
            item["query_volume"] * (item.get("result_rows") or 0)
            for item in indexed_plan
        )
        record_count = int(period_stats["record_count"])
        estimated_index_selectivity = (
            weighted_prefix_rows / (record_count * indexed_volume)
            if record_count and indexed_volume
            else 0.0
        )
        estimated_result_selectivity = (
            weighted_result_rows / (record_count * indexed_volume)
            if record_count and indexed_volume
            else 0.0
        )
        scores.append(
            {
                "index_id": candidate["id"],
                "columns": candidate["columns"],
                "key_width": candidate["key_width"],
                "declared_order": candidate["declared_order"],
                "read_cost": evaluated["read_cost"],
                "read_components": evaluated["read_components"],
                "maintenance_cost": evaluated["maintenance_cost"],
                "weighted_read_cost": evaluated["weighted_read_cost"],
                "weighted_maintenance_cost": evaluated["weighted_maintenance_cost"],
                "total_cost": evaluated["total_cost"],
                "net_benefit": round(net_benefit, 8),
                "coverage": {
                    "indexed_template_count": len(indexed_plan),
                    "fallback_template_count": len(evaluated["template_plan"]) - len(indexed_plan),
                    "indexed_query_volume": round(indexed_volume, 8),
                    "fallback_query_volume": round(total_query_volume - indexed_volume, 8),
                    "estimated_index_selectivity": round(estimated_index_selectivity, 8),
                    "estimated_result_selectivity": round(estimated_result_selectivity, 8),
                    "weighted_rows_scanned_per_indexed_query": round(
                        weighted_prefix_rows / indexed_volume, 8
                    ) if indexed_volume else 0.0,
                    "weighted_table_rows_per_indexed_query": round(
                        weighted_prefix_rows / indexed_volume, 8
                    ) if indexed_volume else 0.0,
                },
                "standalone_templates": evaluated["template_plan"],
            }
        )
    scores.sort(key=lambda item: (item["total_cost"], item["declared_order"]))
    for rank, score in enumerate(scores, start=1):
        score["rank"] = rank
    return scores


def best_index_for_template(period_stats: dict[str, Any], selected_ids: list[str],
                            template_id: str, config: dict[str, Any]) -> dict[str, Any] | None:
    model = config["cost_model"]
    candidates = _candidate_map(config)
    template = _template_map(config)[template_id]
    best: tuple[float, str, dict[str, Any], dict[str, Any]] | None = None
    for candidate_id in selected_ids:
        candidate = candidates[candidate_id]
        detail = index_query_cost(candidate, template, period_stats, model)
        if detail is None:
            continue
        if best is None or detail["total"] < best[0] - model["selection_epsilon"]:
            best = (detail["total"], candidate_id, candidate, detail)
        elif abs(detail["total"] - best[0]) <= model["selection_epsilon"]:
            if candidate["declared_order"] < best[2]["declared_order"]:
                best = (detail["total"], candidate_id, candidate, detail)
    if best is None:
        return None
    return {
        "index_id": best[1],
        "per_query_cost": best[0],
        "prefix_columns": best[3]["prefix_columns"],
        "index_rows_scanned": best[3]["prefix_rows"],
        "table_rows_looked_up": best[3]["prefix_rows"],
        "result_rows": best[3]["result_rows"],
    }


def build_cost(candidate: dict[str, Any], backfill_rows: int,
               config: dict[str, Any]) -> float:
    model = config["cost_model"]
    return (
        candidate["build_fixed"]
        + backfill_rows
        * candidate["key_width"]
        * model["build_backfill_row_key_unit"]
    )
