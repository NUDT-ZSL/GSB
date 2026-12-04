"""SLO 分位判定、错误预算消耗与告警。"""

from collections import defaultdict

from .percentile import nearest_rank_order, sort_requests


def _round(value, digits=6):
    return round(float(value), digits)


def evaluate_windows(decomposed, config):
    """按窗口、按接口复算 SLO 分位并统计错误预算。"""
    specs = {spec.name: spec.slo for spec in config.interfaces}
    grouped = defaultdict(list)
    for item in decomposed:
        grouped[(item.window_index, item.interface)].append(item)

    results = []
    for (window_index, interface), items in sorted(grouped.items()):
        slo = specs[interface]
        ordered = sort_requests([item.to_dict() for item in items])
        n = len(ordered)
        order = nearest_rank_order(n, slo.percentile)
        quantile_record = ordered[order - 1]
        quantile_value = quantile_record["end_to_end_ms"]

        boundary_judgments = []
        for rank, record in ((order - 1, ordered[order - 2] if order > 1 else None),
                             (order, quantile_record),
                             (order + 1, ordered[order] if order < n else None)):
            if record is None:
                continue
            boundary_judgments.append(_judge_boundary(rank, order, record, slo, quantile_value))
        present_ids = {item["request_id"] for item in boundary_judgments}
        rank_by_id = {record["request_id"]: idx + 1 for idx, record in enumerate(ordered)}
        crafted_ids = {item.request_id for item in items
                       if item.crafted and item.crafted_kind.startswith("boundary")}
        for judgment in boundary_judgments:
            if judgment["request_id"] in crafted_ids:
                judgment["relation_to_quantile"] = "crafted_slo_boundary_sample"
        for item in items:
            if item.crafted and item.crafted_kind.startswith("boundary") and item.request_id not in present_ids:
                record = next(entry for entry in ordered if entry["request_id"] == item.request_id)
                judgment = _judge_boundary(rank_by_id[item.request_id], order, record, slo, quantile_value)
                judgment["relation_to_quantile"] = "crafted_slo_boundary_sample"
                boundary_judgments.append(judgment)
        boundary_judgments.sort(key=lambda item: (item["order"], item["request_id"]))

        timeouts = [item for item in items if item.is_timeout]
        consumed = sum(item.overshoot_ms for item in timeouts)
        window_seconds = config.window_ms / 1000.0
        burn_rate = consumed / window_seconds
        remaining = max(0, slo.error_budget - consumed)
        alert = consumed >= 0.5 * slo.error_budget or (
            consumed >= 0.2 * slo.error_budget and burn_rate > slo.error_budget / config.period_ms * 1000.0
        )
        results.append(
            {
                "window_index": window_index,
                "window_start_ms": items[0].window_start_ms,
                "window_end_ms": items[0].window_end_ms,
                "interface": interface,
                "slo_percentile": slo.percentile,
                "slo_threshold_ms": slo.threshold_ms,
                "sample_count": n,
                "nearest_rank_order": order,
                "quantile_value_ms": quantile_value,
                "quantile_request_id": quantile_record["request_id"],
                "slo_met": quantile_value <= slo.threshold_ms,
                "boundary_judgments": boundary_judgments,
                "timeout_count": len(timeouts),
                "timeout_request_ids": [item.request_id for item in timeouts],
                "budget_consumed_ms": consumed,
                "budget_total_ms": slo.error_budget,
                "budget_remaining_ms": remaining,
                "burn_rate_ms_per_second": _round(burn_rate),
                "budget_alert": alert,
                "alert_rule": (
                    "consumed>=50%_budget 或 consumed>=20%_budget且瞬时燃烧率高于全日均摊速率"
                ),
            }
        )
    return results


def _judge_boundary(rank, boundary_order, record, slo, quantile_value):
    latency = record["end_to_end_ms"]
    over_threshold = latency > slo.threshold_ms
    return {
        "order": rank,
        "inside_quantile_boundary": rank <= boundary_order,
        "request_id": record["request_id"],
        "end_to_end_ms": latency,
        "relation_to_quantile": (
            "at_quantile_boundary" if latency == quantile_value
            else ("inside_quantile" if latency < quantile_value else "outside_quantile")
        ),
        "relation_to_threshold": (
            "on_threshold" if latency == slo.threshold_ms
            else ("within_threshold" if latency < slo.threshold_ms else "over_threshold")
        ),
        "is_timeout": over_threshold,
        "budget_delta_ms": max(0, latency - slo.threshold_ms),
        "judgment": "计入预算消耗" if over_threshold else "不消耗预算（含恰好等于阈值）",
    }
