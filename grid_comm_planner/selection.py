"""Explainable path scoring and first-hop backup rules."""

from __future__ import annotations

from typing import Any, Iterable

from .model import FlowModel, PathModel
from .util import clean_number, round6


def snapshot_metrics(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    metrics = snapshot.get("metrics")
    return metrics if isinstance(metrics, dict) else None


def current_capacity(path: PathModel, snapshot: dict[str, Any]) -> float:
    metrics = snapshot_metrics(snapshot)
    if metrics is None or snapshot.get("state") != "available":
        return 0.0
    measured = float(metrics.get("available_bandwidth_mbps", 0.0))
    if path.capacity_mbps is not None:
        measured = min(measured, float(path.capacity_mbps))
    return max(0.0, measured)


def score_breakdown(
    path: PathModel,
    snapshot: dict[str, Any],
    flow: FlowModel,
    policy: dict[str, Any],
    *,
    allocated_before_mbps: float = 0.0,
) -> dict[str, Any]:
    """Compute a lower-is-better weighted cost.

    Components are normalized to the flow's latency limit, a 0-100% loss scale,
    and the path's measured/nominal bandwidth.  The load-balance penalty is only
    used when choosing among alternatives that can actually carry the flow.
    """
    metrics = snapshot_metrics(snapshot)
    if metrics is None:
        return {
            "weighted_score": None,
            "components": None,
            "formula": "weighted_latency_loss_bandwidth_cost",
        }
    weights = policy["score_weights"]
    latency = float(metrics["latency_ms"])
    loss = float(metrics["loss_pct"])
    bandwidth = float(metrics["available_bandwidth_mbps"])
    capacity_reference = max(
        bandwidth,
        float(path.capacity_mbps or 0.0),
        float(flow.bandwidth_mbps),
        1e-9,
    )
    latency_component = latency / max(float(flow.max_latency_ms), 1e-9)
    loss_component = loss / 100.0
    bandwidth_component = 1.0 - min(1.0, bandwidth / capacity_reference)
    weighted = (
        float(weights["latency"]) * latency_component
        + float(weights["loss"]) * loss_component
        + float(weights["bandwidth"]) * bandwidth_component
    )
    capacity = current_capacity(path, snapshot)
    load_penalty = (
        float(policy["balance_weight"])
        * ((allocated_before_mbps + float(flow.bandwidth_mbps)) / capacity)
        if capacity > 0
        else 0.0
    )
    return {
        "weighted_score": round6(weighted),
        "components": {
            "latency": round6(latency_component),
            "loss": round6(loss_component),
            "bandwidth": round6(bandwidth_component),
        },
        "weights": {
            "latency": weights["latency"],
            "loss": weights["loss"],
            "bandwidth": weights["bandwidth"],
        },
        "raw": {
            "latency_ms": round6(latency),
            "loss_pct": round6(loss),
            "available_bandwidth_mbps": round6(bandwidth),
            "capacity_reference_mbps": round6(capacity_reference),
        },
        "load_balance_penalty": round6(load_penalty),
        "balance_adjusted_cost": round6(weighted + load_penalty),
        "formula": "w_latency*(latency/max_latency)+w_loss*(loss/100)+w_bandwidth*(1-min(1,bw/capacity_ref))",
        "orientation": "lower_is_better",
    }


def base_eligibility(
    path: PathModel,
    snapshot: dict[str, Any],
    flow: FlowModel,
) -> tuple[bool, str | None]:
    state = snapshot.get("state", "unknown")
    if state != "available":
        return False, f"path_state_{state}"
    metrics = snapshot_metrics(snapshot)
    if metrics is None:
        return False, "missing_sample"
    if float(metrics["latency_ms"]) > float(flow.max_latency_ms):
        return False, "flow_latency_limit_exceeded"
    if float(metrics["available_bandwidth_mbps"]) < float(flow.bandwidth_mbps):
        return False, "flow_bandwidth_requirement_exceeded"
    return True, None


def backup_candidates(
    primary_id: str,
    eligible_path_ids: Iterable[str],
    score_map: dict[str, float | None],
    paths: dict[str, PathModel],
    policy: dict[str, Any],
) -> list[str]:
    primary = paths[primary_id] if primary_id in paths else None
    primary_hop = primary.first_hop if primary else None
    disjoint = []
    shared = []
    for path_id in eligible_path_ids:
        if path_id == primary_id:
            continue
        path = paths[path_id]
        if primary_hop is not None and path.first_hop != primary_hop:
            disjoint.append(path_id)
        else:
            shared.append(path_id)
    sort_key = lambda path_id: (
        score_map.get(path_id) is None,
        score_map.get(path_id) if score_map.get(path_id) is not None else float("inf"),
        path_id,
    )
    disjoint.sort(key=sort_key)
    shared.sort(key=sort_key)
    mode = policy["backup_rule"]["mode"]
    if mode == "strict":
        return disjoint
    if mode == "prefer":
        return disjoint + shared
    return disjoint + shared


def first_hop_difference(
    primary: PathModel | None,
    backup: PathModel | None,
    *,
    backup_rule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    primary_hop = None if primary is None else primary.first_hop
    backup_hop = None if backup is None else backup.first_hop
    if primary is None:
        explanation = "没有可用主用路径，无法比较首跳"
        disjoint = False
    elif backup is None:
        explanation = f"主用路径经首跳 {primary_hop}，没有满足规则的备用路径"
        disjoint = False
    elif primary_hop != backup_hop:
        explanation = f"主用经首跳 {primary_hop}，备用经首跳 {backup_hop}，首跳不共享"
        disjoint = True
    else:
        explanation = f"主备均经首跳 {primary_hop}，首跳重叠"
        disjoint = False
    return {
        "primary_first_hop": primary_hop,
        "backup_first_hop": backup_hop,
        "disjoint": disjoint,
        "shared": bool(primary is not None and backup is not None and not disjoint),
        "backup_rule": backup_rule or {"mode": "strict"},
        "explanation": explanation,
    }


def candidate_state_summary(
    path_id: str,
    path: PathModel,
    snapshot: dict[str, Any],
    flow: FlowModel,
    policy: dict[str, Any],
    *,
    allocated_before_mbps: float,
) -> dict[str, Any]:
    score = score_breakdown(
        path,
        snapshot,
        flow,
        policy,
        allocated_before_mbps=allocated_before_mbps,
    )
    eligible, reason = base_eligibility(path, snapshot, flow)
    capacity = current_capacity(path, snapshot)
    remaining = max(0.0, capacity - allocated_before_mbps)
    capacity_eligible = eligible and remaining >= float(flow.bandwidth_mbps)
    if eligible and not capacity_eligible:
        capacity_reason = "insufficient_remaining_bandwidth"
    else:
        capacity_reason = None
    metrics = snapshot_metrics(snapshot)
    return {
        "path_id": path_id,
        "state": snapshot.get("state", "unknown"),
        "operator_id": path.operator_id,
        "first_hop": path.first_hop,
        "metrics": (
            None
            if metrics is None
            else {
                "latency_ms": round6(float(metrics["latency_ms"])),
                "loss_pct": round6(float(metrics["loss_pct"])),
                "available_bandwidth_mbps": round6(
                    float(metrics["available_bandwidth_mbps"])
                ),
            }
        ),
        "capacity_mbps": round6(capacity),
        "allocated_before_mbps": round6(allocated_before_mbps),
        "remaining_before_mbps": round6(remaining),
        "weighted_score": score["weighted_score"],
        "components": score["components"],
        "weights": score["weights"],
        "load_balance_penalty": score["load_balance_penalty"],
        "balance_adjusted_cost": score["balance_adjusted_cost"],
        "eligible": eligible,
        "capacity_eligible": capacity_eligible,
        "reason": reason or capacity_reason or "eligible",
    }


def clean_cost(value: Any) -> Any:
    return value if value is None else clean_number(float(value))
