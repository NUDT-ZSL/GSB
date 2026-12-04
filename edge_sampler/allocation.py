"""分层触发的整数采样率分配与站点预算裁决（E_BUDGET）。"""

from __future__ import annotations

from typing import Any

from .constants import (
    DEFAULT_STRIDE_LADDER,
    E_BUDGET,
    TRIGGER_DEFAULT,
    TRIGGER_ERROR_CRITICAL,
    TRIGGER_ERROR_HIGH,
    TRIGGER_ERROR_MID,
    TRIGGER_SURGE_CRITICAL,
    TRIGGER_SURGE_BASELINE_ZERO,
    TRIGGER_SURGE_HIGH,
    TRIGGER_SURGE_MID,
    TRIGGER_ZERO_WINDOW,
)


def retained_estimate(event_count: int, stride: int) -> int:
    """确定性等距抽样（保留序号 i % k == 0）的保留条数 = ceil(N/k)。"""
    if event_count <= 0:
        return 0
    return (event_count + stride - 1) // stride


def snap_to_ladder(k: int, ladder: list[int]) -> int:
    for value in ladder:
        if value >= k:
            return value
    return ladder[-1]


def evaluate_desired(cell: dict[str, Any], layering_cfg: dict[str, Any]) -> dict[str, Any]:
    """依据速率突变与错误密度规则确定该单元的期望（最细可接受）整数采样率。

    返回 ``{desired_stride, triggers: [{code, value, threshold, detail}], priority_key}``。
    采样率 k 表示“每 k 个事件保留一条”，k 越小粒度越细。
    """
    thresholds = layering_cfg
    surge_critical = float(thresholds.get("surge_critical", 4.0))
    surge_high = float(thresholds.get("surge_high", 2.5))
    surge_mid = float(thresholds.get("surge_mid", 1.5))
    err_critical = float(thresholds.get("error_critical", 0.20))
    err_high = float(thresholds.get("error_high", 0.08))
    err_mid = float(thresholds.get("error_mid", 0.03))
    default_stride = int(thresholds.get("default_stride", 8))
    zero_stride = int(thresholds.get("zero_window_stride", 32))

    triggers: list[dict[str, Any]] = []
    finest = default_stride

    if cell.get("zero_sample"):
        finest = zero_stride
        triggers.append(
            {
                "code": TRIGGER_ZERO_WINDOW,
                "value": cell.get("window_count", 0),
                "threshold": 0,
                "detail": "近时段窗口内无到达，标注为零样本，不沿用基线速率",
            }
        )
    else:
        surge = cell.get("surge_ratio")
        if cell.get("surge_capped") or (surge is not None and surge >= surge_critical):
            finest = min(finest, 1)
            code = TRIGGER_SURGE_BASELINE_ZERO if cell.get("surge_capped") else TRIGGER_SURGE_CRITICAL
            triggers.append(
                {
                    "code": code,
                    "value": surge,
                    "threshold": surge_critical,
                    "detail": f"窗口/基线速率突变幅度={surge} ≥ {surge_critical}",
                }
            )
        elif surge is not None and surge >= surge_high:
            finest = min(finest, 2)
            triggers.append(
                {
                    "code": TRIGGER_SURGE_HIGH,
                    "value": surge,
                    "threshold": surge_high,
                    "detail": f"速率突变幅度={surge} ≥ {surge_high}",
                }
            )
        elif surge is not None and surge >= surge_mid:
            finest = min(finest, 3)
            triggers.append(
                {
                    "code": TRIGGER_SURGE_MID,
                    "value": surge,
                    "threshold": surge_mid,
                    "detail": f"速率突变幅度={surge} ≥ {surge_mid}",
                }
            )

        error_density = float(cell.get("error_density", 0.0))
        if error_density >= err_critical:
            finest = min(finest, 1)
            triggers.append(
                {
                    "code": TRIGGER_ERROR_CRITICAL,
                    "value": error_density,
                    "threshold": err_critical,
                    "detail": f"错误事件密度={error_density:.4f} ≥ {err_critical}",
                }
            )
        elif error_density >= err_high:
            finest = min(finest, 2)
            triggers.append(
                {
                    "code": TRIGGER_ERROR_HIGH,
                    "value": error_density,
                    "threshold": err_high,
                    "detail": f"错误事件密度={error_density:.4f} ≥ {err_high}",
                }
            )
        elif error_density >= err_mid:
            finest = min(finest, 3)
            triggers.append(
                {
                    "code": TRIGGER_ERROR_MID,
                    "value": error_density,
                    "threshold": err_mid,
                    "detail": f"错误事件密度={error_density:.4f} ≥ {err_mid}",
                }
            )

        if not triggers:
            triggers.append(
                {
                    "code": TRIGGER_DEFAULT,
                    "value": None,
                    "threshold": None,
                    "detail": f"无突变/错误触发，采用默认整数采样率 k={default_stride}",
                }
            )

    # 优先级：错误密度高者优先保住细粒度，其次突变幅度、事件量。
    surge_value = cell.get("surge_ratio")
    priority_key = (
        round(float(cell.get("error_density", 0.0)), 6),
        min(float(surge_value if surge_value is not None else 0.0), 10.0),
        int(cell.get("event_count", 0)),
    )
    return {
        "desired_stride": int(finest),
        "triggers": triggers,
        "priority_key": priority_key,
    }


def allocate_site(
    site: dict[str, Any],
    site_cells: list[dict[str, Any]],
    config: dict[str, Any],
    *,
    pinned: dict[str, int] | None = None,
) -> dict[str, Any]:
    """为一个站点的全部事件类型分配采样率并执行预算封顶。

    ``pinned`` 中的类型被固定在指定步长（诊断可行性搜索用），预算降档只作用于
    其余类型；返回结果额外包含 ``feasible``（预算是否可满足）。
    """
    alloc_cfg = config.get("allocation", {})
    ladder = list(alloc_cfg.get("stride_ladder", DEFAULT_STRIDE_LADDER))
    ladder = sorted(set(int(k) for k in ladder))
    budget_scale = float(alloc_cfg.get("budget_scale", 1.0))
    budget_registered = int(site.get("budget", 0) or 0)
    budget_effective = max(1, int(round(budget_registered * budget_scale)))
    pinned = {k: snap_to_ladder(int(v), ladder) for k, v in (pinned or {}).items()}

    decisions: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for cell in sorted(site_cells, key=lambda c: c["type"]):
        verdict = evaluate_desired(cell, config.get("layering", {}))
        k0 = snap_to_ladder(verdict["desired_stride"], ladder)
        start_k = pinned.get(cell["type"], k0)
        decisions[cell["type"]] = {
            "site_id": site["site_id"],
            "type": cell["type"],
            "desired_stride": k0,
            "allocated_stride": start_k,
            "triggers": verdict["triggers"],
            "priority_key": list(verdict["priority_key"]),
            "event_count": int(cell["event_count"]),
            "error_density": float(cell["error_density"]),
            "surge_ratio": cell.get("surge_ratio"),
            "downgrade_steps": [],
            "budget_downgraded": False,
            "pinned": cell["type"] in pinned,
        }
        order.append(cell["type"])

    def total_retained() -> int:
        return sum(
            retained_estimate(decisions[t]["event_count"], decisions[t]["allocated_stride"])
            for t in order
        )

    findings: list[dict[str, Any]] = []
    current_total = total_retained()
    hard_insufficient = False

    # 预算耗尽时，每轮优先降档优先级最低（错误密度/突变最弱）的类型。
    while current_total > budget_effective:
        candidates = [
            t
            for t in order
            if not decisions[t].get("pinned") and decisions[t]["allocated_stride"] < ladder[-1]
        ]
        if not candidates:
            hard_insufficient = True
            break
        # 优先级键越小越先被降档；同优先级按事件量升序、类型字典序保证稳定。
        victim = min(
            candidates,
            key=lambda t: (
                tuple(decisions[t]["priority_key"]),
                decisions[t]["event_count"],
                t,
            ),
        )
        current_k = decisions[victim]["allocated_stride"]
        next_k = next(k for k in ladder if k > current_k)
        decisions[victim]["downgrade_steps"].append({"from": current_k, "to": next_k})
        decisions[victim]["allocated_stride"] = next_k
        if next_k > decisions[victim]["desired_stride"]:
            decisions[victim]["budget_downgraded"] = True
        current_total = total_retained()

    if hard_insufficient:
        min_total = sum(
            retained_estimate(decisions[t]["event_count"], ladder[-1]) for t in order
        )
        findings.append(
            {
                "code": E_BUDGET,
                "severity": "critical",
                "kind": "BUDGET_HARD_INSUFFICIENT",
                "site_id": site["site_id"],
                "budget_registered": budget_registered,
                "budget_effective": budget_effective,
                "minimum_retained_at_max_stride": min_total,
                "allocated_retained_total": current_total,
                "message": f"站点 {site['site_id']} 预算上限 {budget_effective} 条，"
                f"即便所有类型取最大步长 {ladder[-1]} 仍至少需保留 {min_total} 条，"
                "预算物理不可满足",
                "details": {"stride_ladder_max": ladder[-1]},
            }
        )

    for t in order:
        decision = decisions[t]
        if decision["budget_downgraded"]:
            findings.append(
                {
                    "code": E_BUDGET,
                    "severity": "warning",
                    "kind": "TYPE_DOWNGRADED",
                    "site_id": site["site_id"],
                    "type": t,
                    "requested_stride": decision["desired_stride"],
                    "allocated_stride": decision["allocated_stride"],
                    "budget_effective": budget_effective,
                    "site_retained_total": current_total,
                    "error_density": decision["error_density"],
                    "surge_ratio": decision["surge_ratio"],
                    "downgrade_steps": decision["downgrade_steps"],
                    "message": f"站点 {site['site_id']} 类型 {t} 因预算耗尽被迫降档："
                    f"k={decision['desired_stride']} → k={decision['allocated_stride']}"
                    f"（错误密度={decision['error_density']:.4f}，"
                    f"突变幅度={decision['surge_ratio']}）",
                }
            )

    return {
        "site_id": site["site_id"],
        "budget_registered": budget_registered,
        "budget_effective": budget_effective,
        "budget_scale": budget_scale,
        "budget_hard": bool(site.get("budget_hard", False)),
        "hard_insufficient": hard_insufficient,
        "feasible": not hard_insufficient and current_total <= budget_effective,
        "allocated_retained_total": current_total,
        "cells": decisions,
        "findings": findings,
    }


def reallocate_with_pin(
    sites: dict[str, dict[str, Any]],
    cells_by_key: dict[str, dict[str, Any]],
    event_types: list[str],
    config: dict[str, Any],
    site_id: str,
    pin_type: str,
    pin_stride: int,
) -> dict[str, Any]:
    """诊断用：把某类型固定为候选步长，其余类型重新做预算裁决。"""
    site_cells = [cells_by_key[f"{site_id}|{t}"] for t in event_types
                  if f"{site_id}|{t}" in cells_by_key]
    return allocate_site(sites[site_id], site_cells, config, pinned={pin_type: pin_stride})


def allocate_all(
    sites: dict[str, dict[str, Any]],
    cells: list[dict[str, Any]],
    config: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """逐站点分配，返回 ``{site_id: allocation}`` 与汇总 E_BUDGET 发现。"""
    by_site: dict[str, list[dict[str, Any]]] = {}
    for cell in cells:
        by_site.setdefault(cell["site_id"], []).append(cell)
    allocations: dict[str, dict[str, Any]] = {}
    findings: list[dict[str, Any]] = []
    for sid in sorted(sites):
        allocation = allocate_site(sites[sid], by_site.get(sid, []), config)
        allocations[sid] = allocation
        findings.extend(allocation["findings"])
    return allocations, findings
