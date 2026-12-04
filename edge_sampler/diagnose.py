"""偏差/预算问题站点的触发事件回查与调整诊断（E_DIAG）。"""

from __future__ import annotations

from typing import Any

from .allocation import retained_estimate, reallocate_with_pin
from .constants import E_DIAG
from .reconcile import reconcile_cell


def _cell_index(cells: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f"{c['site_id']}|{c['type']}": c for c in cells}


def _recon_index(recon: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f"{r['site_id']}|{r['type']}": r for r in recon}


def _site_retained_total(
    sid: str,
    override: dict[str, int] | None,
    cells_by_key: dict[str, dict[str, Any]],
    final_strides: dict[str, int],
    types: list[str],
) -> int:
    total = 0
    for event_type in types:
        key = f"{sid}|{event_type}"
        n = int(cells_by_key[key]["event_count"])
        k = int(override.get(event_type, final_strides.get(key, 1))) if override else int(
            final_strides.get(key, 1)
        )
        total += retained_estimate(n, k)
    return total


def trace_trigger(
    cell: dict[str, Any],
    episodes_by_cell: dict[tuple[str, str], list[dict[str, Any]]],
) -> dict[str, Any]:
    """把分层峰值簇与构造器注入突发片段对齐，输出可回溯的触发证据。"""
    key = (cell["site_id"], cell["type"])
    episodes = episodes_by_cell.get(key, [])
    peak = cell.get("peak_cluster", {}) or {}
    anchor = None
    peak_events = peak.get("events", []) or []
    if peak_events:
        anchor = next((e for e in peak_events if e.get("error")), peak_events[-1])
    return {
        "surge_ratio": cell.get("surge_ratio"),
        "surge_capped": cell.get("surge_capped"),
        "error_density": cell.get("error_density"),
        "window_error_density": cell.get("window_error_density"),
        "zero_sample": cell.get("zero_sample"),
        "peak_cluster": {
            "start_ts": peak.get("start_ts"),
            "end_ts": peak.get("end_ts"),
            "count": peak.get("count"),
            "anchor_event": anchor,
            "events": peak_events,
        },
        "injected_episodes": [
            {
                "episode_id": ep["episode_id"],
                "kind": ep["kind"],
                "at_sec": ep["at_sec"],
                "span_sec": ep["span_sec"],
                "count": ep["count"],
                "error_ratio": ep["error_ratio"],
                "anchor_event_ids": ep["anchor_event_ids"],
                "peak_ts": ep["peak_ts"],
                "note": ep.get("note", ""),
            }
            for ep in episodes
        ],
    }


def diagnose(
    *,
    sites: dict[str, dict[str, Any]],
    cells: list[dict[str, Any]],
    cell_events: dict[str, list[dict[str, Any]]],
    recon: list[dict[str, Any]],
    allocations: dict[str, dict[str, Any]],
    hierarchy_result: dict[str, Any],
    episodes: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """对超差单元与预算始终不足站点做回查与可行性调整搜索。"""
    diag_cfg = config.get("diagnosis", {})
    candidate_strides = [int(k) for k in diag_cfg.get("candidate_strides", [1, 2, 3, 4, 6, 8])]
    tolerance = float(config.get("reconcile", {}).get("relative_tolerance", 0.10))
    gate_basis = str(config.get("reconcile", {}).get("gate_basis", "expansion"))
    event_types = list(config.get("event_types") or []) or [
        "MEASURE",
        "LINK_STATE",
        "LINK_QOS",
        "FAULT",
        "HEARTBEAT",
    ]

    cells_by_key = _cell_index(cells)
    recon_by_key = _recon_index(recon)
    final_strides = hierarchy_result["final_strides"]
    inheritance = hierarchy_result["inheritance"]
    episodes_by_cell: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for ep in episodes:
        episodes_by_cell.setdefault((ep["site_id"], ep["type"]), []).append(ep)

    findings: list[dict[str, Any]] = []
    site_diagnostics: dict[str, dict[str, Any]] = {}

    flagged_keys: set[str] = set()
    for result in recon:
        if not result["reconstructable"]:
            flagged_keys.add(f"{result['site_id']}|{result['type']}")
    for sid, allocation in allocations.items():
        if allocation.get("hard_insufficient"):
            for event_type in event_types:
                flagged_keys.add(f"{sid}|{event_type}")

    for sid in sorted(sites):
        allocation = allocations.get(sid, {})
        budget_b = int(allocation.get("budget_effective", sites[sid].get("budget", 0) or 0))
        site_cells_diag: list[dict[str, Any]] = []
        site_has_viable = False
        site_block_reasons: list[str] = []

        for event_type in event_types:
            key = f"{sid}|{event_type}"
            if key not in flagged_keys:
                continue
            cell = cells_by_key[key]
            current = recon_by_key.get(key)
            k_current = int(final_strides.get(key, current["stride"] if current else 1))
            trace = trace_trigger(cell, episodes_by_cell)
            recommendations: list[dict[str, Any]] = []

            trigger_cell = bool(episodes_by_cell.get(key)) or (
                not cell.get("zero_sample")
                and (
                    (cell.get("surge_ratio") is not None
                     and float(cell["surge_ratio"]) >= float(config.get("layering", {}).get("surge_mid", 1.5)))
                    or float(cell.get("error_density", 0.0))
                    >= float(config.get("layering", {}).get("error_mid", 0.03))
                )
            )

            def gate_passes(k_candidate: int) -> tuple[bool, dict[str, Any] | None]:
                candidate_recon = reconcile_cell(
                    cell,
                    cell_events.get(key, []),
                    k_candidate,
                    tolerance,
                    gate_basis=gate_basis,
                )
                anchor_ok = candidate_recon.get("anchor_covered")
                coverage_ok = (not trigger_cell) or anchor_ok is not False
                return candidate_recon["reconstructable"] and coverage_ok, candidate_recon

            # 方案 A：提高该类型采样率（减小 k），将该类型固定为候选步长后，
            # 其余类型按优先级重新做预算降档，判断是否可行。
            for k_candidate in sorted({k for k in candidate_strides if k < k_current}, reverse=True):
                realloc = reallocate_with_pin(
                    sites, cells_by_key, event_types, config, sid, event_type, k_candidate
                )
                if not realloc["feasible"]:
                    continue
                ok, candidate_recon = gate_passes(k_candidate)
                if not ok:
                    continue
                recommendations.append(
                    {
                        "action": "RAISE_TYPE_SAMPLING_RATE",
                        "target": f"{sid}/{event_type}",
                        "from_stride": k_current,
                        "to_stride": k_candidate,
                        "budget_after_retained": realloc["allocated_retained_total"],
                        "budget_cap": budget_b,
                        "expected_relative_deviation": candidate_recon["relative_deviation"],
                        "anchor_covered": candidate_recon["anchor_covered"],
                        "conclusion": f"将 {sid} 的 {event_type} 采样率由 k={k_current} 提高到 "
                        f"k={k_candidate}（每 {k_candidate} 条保留 1 条），"
                        f"预算重排后站点保留 {realloc['allocated_retained_total']}/{budget_b} 条，偏差降至 "
                        f"{candidate_recon['relative_deviation']:.4f}",
                    }
                )
                break  # 候选按 k 降序遍历，首个可行即最粗的可行细化，预算代价最小

            # 方案 B1：解除该类型的层级继承，恢复预算分配粒度。
            inherited = inheritance.get(key)
            if inherited:
                k_alloc = int(allocation.get("cells", {}).get(event_type, {}).get("allocated_stride", k_current))
                if k_alloc < k_current:
                    total_after = _site_retained_total(
                        sid, {event_type: k_alloc}, cells_by_key, final_strides, event_types
                    )
                    ok, candidate_recon = gate_passes(k_alloc)
                    if ok and total_after <= budget_b:
                        recommendations.append(
                            {
                                "action": "EXEMPT_HIERARCHY_INHERITANCE",
                                "target": f"{sid}/{event_type}",
                                "inherited_from": inherited["inherited_from"],
                                "from_stride": k_current,
                                "use_allocated_stride": k_alloc,
                                "budget_after_retained": total_after,
                                "budget_cap": budget_b,
                                "conclusion": f"该单元被仲裁继承自上游 {inherited['inherited_from']} "
                                f"的 k={k_current}；可对 {event_type} 解除继承、恢复本站预算分配的 "
                                f"k={k_alloc}，并在层级配置中为突发类型设置继承豁免",
                            }
                        )

            # 方案 B2：细化上游同类型粒度，下游随之继承。
            if inherited:
                parent = inherited["inherited_from"]
                parent_key = f"{parent}|{event_type}"
                parent_budget = int(allocations.get(parent, {}).get("budget_effective", 0) or 0)
                for k_candidate in sorted(
                    {k for k in candidate_strides if k < k_current}, reverse=True
                ):
                    parent_realloc = reallocate_with_pin(
                        sites, cells_by_key, event_types, config, parent, event_type, k_candidate
                    )
                    if not parent_realloc["feasible"]:
                        continue
                    # 下游按继承规则同步为更细粒度后，也必须满足下游本站预算上限。
                    child_realloc = reallocate_with_pin(
                        sites, cells_by_key, event_types, config, sid, event_type, k_candidate
                    )
                    if not child_realloc["feasible"]:
                        continue
                    ok_child, child_recon = gate_passes(k_candidate)
                    parent_cell = cells_by_key.get(parent_key)
                    ok_parent = True
                    if parent_cell is not None:
                        parent_recon = reconcile_cell(
                            parent_cell,
                            cell_events.get(parent_key, []),
                            k_candidate,
                            tolerance,
                            gate_basis=gate_basis,
                        )
                        ok_parent = parent_recon["reconstructable"] and (
                            parent_recon.get("anchor_covered") is not False
                            or int(parent_cell["event_count"]) == 0
                        )
                    if ok_child and ok_parent:
                        recommendations.append(
                            {
                                "action": "REFINE_UPSTREAM_GRANULARITY",
                                "target": f"{parent}/{event_type}",
                                "upstream_site_id": parent,
                                "downstream_site_id": sid,
                                "from_stride": k_current,
                                "suggested_upstream_stride": k_candidate,
                                "child_resolved_stride": k_candidate,
                                "upstream_budget_after_retained": parent_realloc["allocated_retained_total"],
                                "upstream_budget_cap": parent_budget,
                                "conclusion": f"将上游 {parent} 的 {event_type} 采样率细化至 "
                                f"k={k_candidate}（预算重排后保留 "
                                f"{parent_realloc['allocated_retained_total']}/{parent_budget} 条），"
                                f"下游 {sid} 按继承规则同步为 k={k_candidate}",
                            }
                        )
                        break

            if recommendations:
                site_has_viable = True
            else:
                reasons = []
                if allocation.get("hard_insufficient"):
                    reasons.append(
                        f"站点预算硬上限 {budget_b} 低于最大步长下最小保留量 "
                        f"{allocation.get('allocated_retained_total')}"
                    )
                if inherited and sites.get(inherited["inherited_from"]):
                    parent = inherited["inherited_from"]
                    reasons.append(
                        f"继承来源上游 {parent} 无预算余量细化 {event_type}"
                    )
                if not inherited and sites[sid].get("parent_id") is None:
                    reasons.append("父引用缺失或为根站点，无层级继承路径可调整")
                if not reasons:
                    reasons.append(
                        f"在候选步长 {candidate_strides} 与预算 {budget_b} 内无满足容差 "
                        f"{tolerance} 的可行采样率"
                    )
                site_block_reasons.extend(reasons)

            site_cells_diag.append(
                {
                    "site_id": sid,
                    "type": event_type,
                    "current_stride": k_current,
                    "reconstructable": bool(current["reconstructable"]) if current else None,
                    "deviation": current["deviation"] if current else None,
                    "relative_deviation": current["relative_deviation"] if current else None,
                    "trace": trace,
                    "recommendations": recommendations,
                    "no_feasible_adjustment": not recommendations,
                }
            )

        e_diag = bool(site_cells_diag) and not site_has_viable
        if e_diag:
            findings.append(
                {
                    "code": E_DIAG,
                    "severity": "critical",
                    "kind": "NO_FEASIBLE_ADJUSTMENT",
                    "site_id": sid,
                    "budget_effective": budget_b,
                    "block_reasons": sorted(set(site_block_reasons)),
                    "flagged_types": [d["type"] for d in site_cells_diag],
                    "message": f"站点 {sid} 存在无法重建的类型 {[d['type'] for d in site_cells_diag]}，"
                    "在预算硬约束与层级继承规则下无可行调整，标注 E_DIAG",
                }
            )
        if site_cells_diag:
            site_diagnostics[sid] = {
                "site_id": sid,
                "e_diag": e_diag,
                "e_diag_reasons": sorted(set(site_block_reasons)) if e_diag else [],
                "cells": site_cells_diag,
            }

    return {"site_diagnostics": site_diagnostics, "diag_findings": findings}
