from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from .capacity import estimate_current_qps
from .common import FLOAT_EPS, ArchiveFailoverError, canonical_hash, parse_timestamp
from .validation import effective_policy, validate_event

PLAN_META = {
    "full_switch": {
        "name": "整体切换：全部主区检索流量切到东区入口",
        "intervention_order": 0,
        "rate_control": False,
        "read_only": False,
    },
    "read_only": {
        "name": "降级只读条目查询：保留请求数，压低单查询扫描量",
        "intervention_order": 1,
        "rate_control": False,
        "read_only": True,
    },
    "east_rate_limit_overflow_west": {
        "name": "东区入口限流，溢出请求按安全水头规则路由西区",
        "intervention_order": 2,
        "rate_control": True,
        "read_only": False,
    },
    "combined_readonly_rate_limit": {
        "name": "组合方案：只读扫描闸值 + 东区限流与西区溢出",
        "intervention_order": 3,
        "rate_control": True,
        "read_only": True,
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _category_flows(categories: list[dict[str, Any]], share: float) -> dict[str, float]:
    return {category["code"]: category["qps"] * share for category in categories}


def _fixed_allocation(
    main_qps: float,
    categories: list[dict[str, Any]],
    primary_region: str,
    backup_ids: list[str],
) -> dict[str, Any]:
    migrated = {region_id: 0.0 for region_id in backup_ids}
    shares = {region_id: 0.0 for region_id in backup_ids}
    category_flows = {
        region_id: {category["code"]: 0.0 for category in categories}
        for region_id in backup_ids
    }
    migrated[primary_region] = main_qps
    shares[primary_region] = 1.0 if main_qps > FLOAT_EPS else 0.0
    category_flows[primary_region] = _category_flows(categories, shares[primary_region])
    return {
        "allocation_rule": "fixed_all_main_qps_to_policy_primary_entry",
        "migrated_qps": migrated,
        "destination_shares": shares,
        "category_flows": category_flows,
        "safe_caps": {},
        "headrooms": {},
    }


def _spill_allocation(
    main_qps: float,
    categories: list[dict[str, Any]],
    current_qps: dict[str, float],
    effective_quota: dict[str, float],
    policy: dict[str, Any],
) -> dict[str, Any]:
    routing = policy["routing"]
    primary = routing["primary_entry_region"]
    overflow = routing["overflow_region"]
    water = float(policy["safe_load_ratio"])
    backup_ids = [primary, overflow]

    safe_caps = {region_id: water * effective_quota[region_id] for region_id in backup_ids}
    headrooms = {
        region_id: max(0.0, safe_caps[region_id] - current_qps[region_id])
        for region_id in backup_ids
    }
    primary_headroom = headrooms[primary]
    overflow_headroom = headrooms[overflow]
    total_headroom = primary_headroom + overflow_headroom

    migrated = {region_id: 0.0 for region_id in backup_ids}
    if main_qps <= FLOAT_EPS:
        rule = "zero_main_qps_no_migration"
    elif main_qps <= total_headroom + FLOAT_EPS:
        rule = "proportional_to_safe_headroom"
        if total_headroom <= FLOAT_EPS:
            migrated[primary] = 0.0
            migrated[overflow] = main_qps
        else:
            migrated[primary] = main_qps * primary_headroom / total_headroom
            migrated[overflow] = main_qps - migrated[primary]
    else:
        rule = "fill_primary_safe_headroom_then_overflow_all_remaining"
        migrated[primary] = min(main_qps, primary_headroom)
        migrated[overflow] = main_qps - migrated[primary]

    shares = {
        region_id: (migrated[region_id] / main_qps if main_qps > FLOAT_EPS else 0.0)
        for region_id in backup_ids
    }
    category_flows = {
        region_id: _category_flows(categories, shares[region_id]) for region_id in backup_ids
    }
    return {
        "allocation_rule": rule,
        "migrated_qps": migrated,
        "destination_shares": shares,
        "category_flows": category_flows,
        "safe_caps": safe_caps,
        "headrooms": headrooms,
        "total_safe_headroom_qps": total_headroom,
    }


def _region_state(
    region: dict[str, Any],
    current_qps: float,
    effective_quota: float,
    water: float,
    migrated_qps: float,
    category_flows: dict[str, float],
) -> dict[str, Any]:
    post_qps = current_qps + migrated_qps
    safe_cap = water * effective_quota
    safe_gap = max(0.0, post_qps - safe_cap)
    return {
        "region_id": region["region_id"],
        "display_name": region["display_name"],
        "role": region.get("role", ""),
        "current_qps": current_qps,
        "physical_quota_qps": float(region["query_quota_qps"]),
        "avg_entries_scanned_per_query": float(region["avg_entries_scanned_per_query"]),
        "scan_capacity_entries_per_second": float(
            region["scan_capacity_entries_per_second"]
        ),
        "scan_limited_quota_qps": float(region["scan_limited_quota_qps"]),
        "effective_quota_qps": effective_quota,
        "effective_quota_source": (
            "scan_throughput_converted" if region.get("scan_adjusted") else "physical_query_quota"
        ),
        "safe_water_ratio": water,
        "safe_cap_qps": safe_cap,
        "migrated_qps": migrated_qps,
        "migrated_by_category": category_flows,
        "post_qps": post_qps,
        "load_ratio": post_qps / effective_quota if effective_quota > 0 else float("inf"),
        "safe_gap_qps": safe_gap,
        "over_safe": safe_gap > FLOAT_EPS,
        "safe_headroom_qps": safe_cap - post_qps,
        "expansion_minutes": float(region["expansion_minutes"]),
        "allows_write": bool(region["allows_write"]),
    }


def _gap_severity(gap_qps: float, policy: dict[str, Any]) -> str:
    thresholds = policy["gap_severity_qps"]
    if gap_qps <= FLOAT_EPS:
        return "none"
    if gap_qps >= float(thresholds["severe"]):
        return "severe"
    if gap_qps >= float(thresholds["moderate"]):
        return "moderate"
    return "minor"


def _expansion_assessment(states: dict[str, dict[str, Any]], policy: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for state in states.values():
        if state["safe_gap_qps"] <= FLOAT_EPS:
            continue
        minutes = float(state["expansion_minutes"])
        if minutes <= float(policy["expansion_fast_minutes"]):
            expansion_class = "fast"
        elif minutes <= float(policy["expansion_slow_minutes"]):
            expansion_class = "standard"
        else:
            expansion_class = "slow"
        items.append(
            {
                "region_id": state["region_id"],
                "display_name": state["display_name"],
                "safe_gap_qps": state["safe_gap_qps"],
                "expansion_minutes": minutes,
                "expansion_class": expansion_class,
                "within_decision_window": minutes <= float(policy["decision_window_minutes"]),
                "decision_window_minutes": float(policy["decision_window_minutes"]),
            }
        )
    max_minutes = max((item["expansion_minutes"] for item in items), default=None)
    return {
        "gap_region_count": len(items),
        "items": items,
        "max_expansion_minutes": max_minutes,
        "all_within_decision_window": all(item["within_decision_window"] for item in items),
        "note": (
            "所有残留缺口区域的扩容时长均不超过决策窗口"
            if items and all(item["within_decision_window"] for item in items)
            else "存在残留缺口；对应区域扩容时长高于几分钟决策窗口，不能把扩容当作切换前的容量依据"
            if items
            else "方案已清零安全水位缺口，无需在切换前等待扩容"
        ),
    }


def _assemble_plan(
    code: str,
    allocation: dict[str, Any],
    effective_quota: dict[str, float],
    current_qps: dict[str, float],
    capacity_by_id: dict[str, dict[str, Any]],
    policy: dict[str, Any],
    scan_info: dict[str, Any] | None,
) -> dict[str, Any]:
    meta = PLAN_META[code]
    water = float(policy["safe_load_ratio"])
    states: dict[str, dict[str, Any]] = {}
    for region_id in allocation["migrated_qps"]:
        states[region_id] = _region_state(
            capacity_by_id[region_id],
            current_qps[region_id],
            effective_quota[region_id],
            water,
            allocation["migrated_qps"][region_id],
            allocation["category_flows"][region_id],
        )

    residual_gap = sum(state["safe_gap_qps"] for state in states.values())
    total_migrated = sum(allocation["migrated_qps"].values())
    parameters: dict[str, Any] = {
        "allocation_rule": allocation["allocation_rule"],
        "destination_migrated_qps": copy.deepcopy(allocation["migrated_qps"]),
        "destination_shares": copy.deepcopy(allocation["destination_shares"]),
    }

    routing = policy["routing"]
    primary = routing["primary_entry_region"]
    overflow = routing["overflow_region"]
    if meta["rate_control"]:
        parameters.update(
            {
                "rate_limited_entry_region": primary,
                "rate_limit_metric": "相对主区故障 QPS 的东区入口迁入比例",
                "east_migrated_rate_limit_qps": allocation["migrated_qps"][primary],
                "east_rate_limit_ratio": allocation["destination_shares"][primary],
                "east_total_expected_ingress_qps": (
                    current_qps[primary] + allocation["migrated_qps"][primary]
                ),
                "overflow_region": overflow,
                "overflow_routed_qps": allocation["migrated_qps"][overflow],
                "overflow_ratio_of_main_qps": allocation["destination_shares"][overflow],
                "derivation": (
                    "先按 W×折算有效配额−当前 QPS 求各区安全水头；"
                    "总水头不小于主区 QPS 时按水头比例分配，否则东区先填满自身水头，"
                    "剩余全部按规则路由西区"
                ),
                "safe_headroom_qps": copy.deepcopy(allocation["headrooms"]),
                "safe_caps_qps": copy.deepcopy(allocation["safe_caps"]),
            }
        )

    if scan_info is not None:
        parameters.update(scan_info)

    expansion = _expansion_assessment(states, policy)
    return {
        "plan_code": code,
        "plan_name": meta["name"],
        "intervention_order": meta["intervention_order"],
        "scan_mode": "read_only" if meta["read_only"] else "normal",
        "rate_control": meta["rate_control"],
        "capacity_basis": (
            "read_only_scan_cap_converted_effective_quota"
            if meta["read_only"]
            else "archive_scan_converted_effective_quota"
        ),
        "regions": states,
        "allocation": allocation,
        "parameters": parameters,
        "totals": {
            "main_event_qps": 0.0,
            "migrated_qps": total_migrated,
            "accepted_migrated_qps": total_migrated,
            "dropped_qps": 0.0,
            "residual_gap_qps": residual_gap,
            "over_safe_region_count": sum(1 for state in states.values() if state["over_safe"]),
            "gap_severity": _gap_severity(residual_gap, policy),
        },
        "feasible": residual_gap <= FLOAT_EPS,
        "expansion_assessment": expansion,
    }


def _read_only_scan_info(event: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    ro_config = policy["read_only"]
    if not ro_config.get("enabled", True):
        raise ArchiveFailoverError("策略未启用只读降级方案")
    rule = ro_config.get("scan_cap_rule")
    categories = event["request_categories"]
    degradable = [category for category in categories if category.get("degradable", True)]
    if rule == "max_category_read_only_scan_entries":
        scan_cap = max(float(category["read_only_scan_entries"]) for category in degradable)
        source = (
            "policy.read_only.scan_cap_rule=max_category_read_only_scan_entries；"
            "取 request_categories.read_only_scan_entries 的最大值作为只读扫描量上限"
        )
    else:
        raise ArchiveFailoverError(f"不支持的只读扫描闸值规则: {rule}")

    main_qps = float(event["inbound_query_qps"])
    normal_scan_demand = sum(
        float(category["qps"]) * float(category["normal_avg_scan_entries"])
        for category in categories
    )
    read_only_scan_demand = sum(
        float(category["qps"]) * float(category["read_only_scan_entries"])
        for category in categories
    )
    weighted_read_only_scan = (
        read_only_scan_demand / main_qps if main_qps > FLOAT_EPS else 0.0
    )
    return {
        "read_only_scan_cap_entries": scan_cap,
        "read_only_scan_cap_source": source,
        "read_only_mode_label": ro_config.get("mode_label", "只读条目查询"),
        "migrated_normal_scan_demand_entries_per_second": normal_scan_demand,
        "migrated_read_only_scan_demand_entries_per_second": read_only_scan_demand,
        "migrated_scan_reduction_entries_per_second": normal_scan_demand - read_only_scan_demand,
        "weighted_read_only_avg_scan_entries_per_query": weighted_read_only_scan,
    }


def _select_recommendation(plans: dict[str, dict[str, Any]], policy: dict[str, Any]) -> dict[str, Any]:
    priority = list(policy["plan_priority"])
    ordered = [plans[code] for code in priority if code in plans]
    feasible = [plan for plan in ordered if plan["feasible"]]

    if feasible:
        selected = feasible[0]
        selection_mode = "zero_residual_gap_with_input_plan_priority"
    else:
        selected = min(
            ordered,
            key=lambda plan: (
                plan["totals"]["residual_gap_qps"],
                plan["expansion_assessment"]["max_expansion_minutes"]
                if plan["expansion_assessment"]["max_expansion_minutes"] is not None
                else 10**9,
                priority.index(plan["plan_code"]),
            ),
        )
        selection_mode = "minimum_residual_gap_expansion_then_priority_fallback"

    rationale: list[str] = []
    water = float(policy["safe_load_ratio"])
    rationale.append(
        f"当前安全水位 W={water:.2f}（来自 {policy.get('policy_id')} / 命令行或交互临时覆盖）；"
        f"选择规则为 {selection_mode}。"
    )
    if selected["feasible"]:
        rationale.append(
            f"{selected['plan_name']} 是按输入方案优先序中第一个使所有备用区 "
            f"负载率≤W 且剩余缺口为 0 的方案。"
        )
    else:
        rationale.append(
            "没有任何方案能在当前水位下清零缺口；按剩余缺口、瓶颈区扩容时长和输入优先序选择相对最优方案。"
        )
    if selected["parameters"].get("read_only_scan_cap_entries") is not None:
        rationale.append(
            f"只读扫描量上限 {selected['parameters']['read_only_scan_cap_entries']:g} 条/查询，"
            "由请求类别中的 read_only_scan_entries 按策略规则取最大值推出。"
        )
    if selected["rate_control"]:
        params = selected["parameters"]
        rationale.append(
            f"东区限流迁入闸值 {params['east_migrated_rate_limit_qps']:.6f} QPS "
            f"（占主区流量 {params['east_rate_limit_ratio'] * 100:.2f}%）；"
            f"溢出西区 {params['overflow_routed_qps']:.6f} QPS "
            f"（占 {params['overflow_ratio_of_main_qps'] * 100:.2f}%），比例由安全水头分配规则推出。"
        )
    expansion_note = selected["expansion_assessment"]["note"]
    rationale.append(expansion_note)

    excluded: list[dict[str, Any]] = []
    selected_priority_index = priority.index(selected["plan_code"])
    for plan in ordered:
        if plan["plan_code"] == selected["plan_code"]:
            continue
        reasons: list[str] = []
        if not plan["feasible"]:
            for state in plan["regions"].values():
                if state["over_safe"]:
                    reasons.append(
                        f"{state['display_name']} 切换后负载率 "
                        f"{state['load_ratio'] * 100:.2f}%，超过 W={water:.2f} 的安全闸值 "
                        f"{state['safe_cap_qps']:.6f} QPS，缺口 "
                        f"{state['safe_gap_qps']:.6f} QPS"
                    )
            assessment = plan["expansion_assessment"]
            if assessment["items"]:
                timing = "；".join(
                    f"{item['display_name']}扩容需 {item['expansion_minutes']:g} 分钟"
                    f"（决策窗口 {item['decision_window_minutes']:g} 分钟）"
                    for item in assessment["items"]
                )
                reasons.append(timing)
        elif priority.index(plan["plan_code"]) > selected_priority_index:
            reasons.append(
                "该方案也能清零缺口，但输入 plan_priority 将其排在当前选中方案之后；"
                "在安全水位已满足时优先选择干预步骤更少的方案"
            )
        else:
            reasons.append("该方案虽未产生核算缺口，但按输入优先序应先考虑更靠前方案")
        excluded.append(
            {
                "plan_code": plan["plan_code"],
                "plan_name": plan["plan_name"],
                "residual_gap_qps": plan["totals"]["residual_gap_qps"],
                "feasible": plan["feasible"],
                "exclusion_reasons": reasons,
            }
        )

    affected_categories: list[dict[str, Any]] = []
    return {
        "selected_plan_code": selected["plan_code"],
        "selected_plan_name": selected["plan_name"],
        "selection_mode": selection_mode,
        "rationale": rationale,
        "excluded_plans": excluded,
        "final_regions": selected["regions"],
        "final_totals": selected["totals"],
        "parameters": selected["parameters"],
        "affected_categories": affected_categories,
        "expansion_assessment": selected["expansion_assessment"],
        "thresholds": {
            "safe_load_ratio": water,
            "critical_load_ratio": float(policy["critical_load_ratio"]),
            "gap_severity_qps": policy["gap_severity_qps"],
            "decision_window_minutes": float(policy["decision_window_minutes"]),
            "expansion_fast_minutes": float(policy["expansion_fast_minutes"]),
            "expansion_slow_minutes": float(policy["expansion_slow_minutes"]),
            "plan_priority": priority,
        },
    }


def _build_checklist(
    selected: dict[str, Any],
    recommendation: dict[str, Any],
    event: dict[str, Any],
    policy: dict[str, Any],
    capacity: dict[str, Any],
    normal_effective: dict[str, float],
) -> dict[str, Any]:
    plan_code = selected["plan_code"]
    plan = selected
    main_qps = float(event["inbound_query_qps"])
    backup_ids = list(plan["regions"].keys())
    water = float(policy["safe_load_ratio"])

    state = {
        region_id: {
            "qps": float(plan["regions"][region_id]["current_qps"]),
            "effective_quota_qps": normal_effective[region_id],
            "basis": "archive_normal_scan_converted",
        }
        for region_id in backup_ids
    }
    steps: list[dict[str, Any]] = []
    cumulative = 0.0

    def snapshot() -> dict[str, Any]:
        result: dict[str, Any] = {}
        for region_id, current_state in state.items():
            effective = current_state["effective_quota_qps"]
            qps = current_state["qps"]
            safe_cap = water * effective
            result[region_id] = {
                "display_name": capacity["regions_by_id"][region_id]["display_name"],
                "qps": qps,
                "effective_quota_qps": effective,
                "capacity_basis": current_state["basis"],
                "safe_water_ratio": water,
                "safe_cap_qps": safe_cap,
                "load_ratio": qps / effective if effective > 0 else float("inf"),
                "safe_gap_qps": max(0.0, qps - safe_cap),
                "over_safe": qps > safe_cap + FLOAT_EPS,
            }
        return result

    def add_step(
        code: str,
        title: str,
        kind: str,
        action: str,
        migrated: float,
        before: dict[str, Any],
        after: dict[str, Any],
        controls: dict[str, Any] | None = None,
        category_breakdown: dict[str, Any] | None = None,
    ) -> None:
        nonlocal cumulative
        cumulative += migrated
        steps.append(
            {
                "step_id": f"S{len(steps) + 1:02d}",
                "order": len(steps) + 1,
                "code": code,
                "title": title,
                "kind": kind,
                "action": action,
                "controls": controls or {},
                "migrated_qps": migrated,
                "cumulative_migrated_qps": cumulative,
                "before_regions": before,
                "after_regions": after,
                "category_breakdown": category_breakdown or {},
                "account_check": (
                    f"本步迁移 {migrated:.6f} QPS；累计迁移 {cumulative:.6f} / "
                    f"主区故障 QPS {main_qps:.6f}"
                ),
            }
        )

    main_region = capacity["regions_by_id"][event["region_id"]]
    initial_snapshot = snapshot()
    add_step(
        "freeze_main_writes",
        "冻结主区写入并确认故障节点隔离",
        "control",
        (
            f"对主区域 {event['region_id']} 执行写入冻结，确认故障检索节点不再承载查询；"
            f"档案显示该区域 allows_write={main_region['allows_write']}，切换前必须先冻结写入。"
        ),
        0.0,
        initial_snapshot,
        copy.deepcopy(initial_snapshot),
        {
            "main_region_id": event["region_id"],
            "write_freeze_required": bool(main_region["allows_write"]),
            "fault_event_id": event.get("event_id"),
        },
    )

    capacity_check_snapshot = snapshot()
    add_step(
        "verify_capacity_accounts",
        "核对容量折算、采样老化与守恒口径",
        "verification",
        "逐项核对三区条目/配额守恒、扫描折算有效配额、东区当前采样与西区老化修正来源；"
        "所有后续负载率均以本步确认的有效配额为分母。",
        0.0,
        capacity_check_snapshot,
        copy.deepcopy(capacity_check_snapshot),
        {
            "caliber_bias_count": len(capacity["caliber_biases"]),
            "entry_conservation_ok": capacity["entry_conservation_ok"],
            "quota_conservation_ok": capacity["quota_conservation_ok"],
        },
    )

    if plan["scan_mode"] == "read_only":
        before_ro = snapshot()
        scan_cap = plan["parameters"]["read_only_scan_cap_entries"]
        for region_id in backup_ids:
            state[region_id]["effective_quota_qps"] = plan["regions"][region_id][
                "effective_quota_qps"
            ]
            state[region_id]["basis"] = "read_only_scan_cap_converted"
        after_ro = snapshot()
        add_step(
            "enable_read_only_mode",
            f"启用只读条目查询，扫描量上限设为 {scan_cap:g} 条/查询",
            "control",
            (
                "将备用检索服务切换为只读条目查询；请求数不削减，"
                f"单查询扫描量闸值 {scan_cap:g} 来自请求类别只读扫描量最大值，"
                "有效配额按扫描吞吐能力除以该闸值并与物理配额取小。"
            ),
            0.0,
            before_ro,
            after_ro,
            {
                "read_only_scan_cap_entries": scan_cap,
                "scan_cap_source": plan["parameters"]["read_only_scan_cap_source"],
                "read_only_mode_label": plan["parameters"]["read_only_mode_label"],
            },
        )

    if plan["rate_control"]:
        params = plan["parameters"]
        before_control = snapshot()
        add_step(
            "configure_east_limit_and_west_overflow",
            "配置东区入口限流与西区溢出路由规则",
            "control",
            (
                f"东区入口迁入闸值 {params['east_migrated_rate_limit_qps']:.6f} QPS"
                f"（限流比例 {params['east_rate_limit_ratio'] * 100:.2f}%）；"
                f"超出部分 {params['overflow_routed_qps']:.6f} QPS"
                f"（溢出比例 {params['overflow_ratio_of_main_qps'] * 100:.2f}%）"
                f"路由至 {params['overflow_region']}。规则：{params['allocation_rule']}。"
            ),
            0.0,
            before_control,
            copy.deepcopy(before_control),
            {
                "rate_limited_entry_region": params["rate_limited_entry_region"],
                "east_migrated_rate_limit_qps": params["east_migrated_rate_limit_qps"],
                "east_rate_limit_ratio": params["east_rate_limit_ratio"],
                "overflow_region": params["overflow_region"],
                "overflow_routed_qps": params["overflow_routed_qps"],
                "overflow_ratio": params["overflow_ratio_of_main_qps"],
                "allocation_rule": params["allocation_rule"],
            },
        )

    for region_id in backup_ids:
        migrated = float(plan["regions"][region_id]["migrated_qps"])
        if migrated <= FLOAT_EPS:
            continue
        before_migration = snapshot()
        state[region_id]["qps"] += migrated
        after_migration = snapshot()
        region_name = capacity["regions_by_id"][region_id]["display_name"]
        is_rate_gate = plan["rate_control"] and region_id == policy["routing"]["primary_entry_region"]
        title = (
            f"按限流闸值向东区迁入 {migrated:.6f} QPS"
            if is_rate_gate
            else f"将溢出流量路由至{region_name} {migrated:.6f} QPS"
            if plan["rate_control"] and region_id == policy["routing"]["overflow_region"]
            else f"切换检索入口并向{region_name}迁移 {migrated:.6f} QPS"
        )
        action = (
            f"执行主区故障流量迁移：{region_name}承接迁移量 {migrated:.6f} QPS；"
            "题名录与文号精确两类请求按同一目的地比例拆分。"
        )
        add_step(
            f"migrate_to_{region_id}",
            title,
            "migration",
            action,
            migrated,
            before_migration,
            after_migration,
            {
                "destination_region": region_id,
                "destination_share_of_main_qps": plan["parameters"]["destination_shares"].get(
                    region_id, 1.0
                ),
            },
            category_breakdown=copy.deepcopy(
                plan["regions"][region_id]["migrated_by_category"]
            ),
        )

    final_snapshot = snapshot()
    add_step(
        "observe_post_cutover",
        f"观察 {policy['observation_minutes']:g} 分钟并比对实时曲线",
        "observe",
        "核对各区实际 QPS、负载率、超时率与限流/路由计数；若采样偏离核算值，按同一输入公式重新核算，不得凭感觉追加切流。",
        0.0,
        final_snapshot,
        copy.deepcopy(final_snapshot),
        {"observation_minutes": float(policy["observation_minutes"])},
    )

    migration_sum = sum(step["migrated_qps"] for step in steps if step["kind"] == "migration")
    routed_sum = sum(float(region["migrated_qps"]) for region in plan["regions"].values())
    category_checks: list[dict[str, Any]] = []
    for category in event["request_categories"]:
        code = category["code"]
        allocated = sum(
            float(region["migrated_by_category"].get(code, 0.0))
            for region in plan["regions"].values()
        )
        category_checks.append(
            {
                "category_code": code,
                "category_name": category["name"],
                "expected_qps": float(category["qps"]),
                "allocated_qps": allocated,
                "passed": abs(allocated - float(category["qps"])) <= FLOAT_EPS,
            }
        )

    final_region_checks: list[dict[str, Any]] = []
    for region_id, final_state in final_snapshot.items():
        one_shot = plan["regions"][region_id]
        qps_passed = abs(final_state["qps"] - one_shot["post_qps"]) <= FLOAT_EPS
        ratio_passed = abs(final_state["load_ratio"] - one_shot["load_ratio"]) <= FLOAT_EPS * 100
        final_region_checks.append(
            {
                "region_id": region_id,
                "step_final_qps": final_state["qps"],
                "one_shot_post_qps": one_shot["post_qps"],
                "step_final_load_ratio": final_state["load_ratio"],
                "one_shot_load_ratio": one_shot["load_ratio"],
                "passed": qps_passed and ratio_passed,
            }
        )

    checks = [
        {
            "check": "migration_steps_sum_equals_main_event_qps",
            "expected": main_qps,
            "actual": migration_sum,
            "passed": abs(migration_sum - main_qps) <= FLOAT_EPS * 100,
        },
        {
            "check": "routed_region_sum_equals_main_event_qps",
            "expected": main_qps,
            "actual": routed_sum,
            "passed": abs(routed_sum - main_qps) <= FLOAT_EPS * 100,
        },
        {"check": "request_category_accounting", "passed": all(item["passed"] for item in category_checks), "details": category_checks},
        {"check": "final_step_matches_one_shot_plan", "passed": all(item["passed"] for item in final_region_checks), "details": final_region_checks},
    ]
    conservation = {
        "passed": all(check["passed"] for check in checks if "passed" in check),
        "main_event_qps": main_qps,
        "migration_step_sum_qps": migration_sum,
        "routed_region_sum_qps": routed_sum,
        "cumulative_after_last_migration_qps": cumulative,
        "checks": checks,
    }
    if not conservation["passed"]:
        raise ArchiveFailoverError(f"分步核对账目守恒失败: {conservation}")

    add_step(
        "reconcile_capacity_accounts",
        "汇总迁移账目并确认与一次性核算一致",
        "reconciliation",
        "比对所有迁移步骤之和、两类请求分摊、各区最终 QPS/负载率与推荐方案一次性结果；全部通过后本切换核对表闭环。",
        0.0,
        final_snapshot,
        copy.deepcopy(final_snapshot),
        {"conservation": conservation},
    )
    return {"steps": steps, "conservation": conservation}


def build_analysis(
    bundle: dict[str, Any],
    safe_water_override: float | None = None,
) -> dict[str, Any]:
    generated_at = _now_iso()
    scenario = bundle["scenario"]
    policy = effective_policy(bundle["policy_document"], safe_water_override)
    event, errors, warnings = validate_event(bundle)

    input_summary = {
        "scenario_id": scenario.get("scenario_id"),
        "scenario_title": scenario.get("title"),
        "scenario_path": str(bundle["scenario_path"]),
        "capacity_path": str(bundle["capacity_path"]),
        "policy_path": str(bundle["policy_path"]),
        "policy_id": policy.get("policy_id"),
        "event": copy.deepcopy(scenario.get("event")),
        "monitoring": copy.deepcopy(scenario.get("monitoring")),
    }

    if errors or event is None:
        return {
            "status": "rejected",
            "generated_at": generated_at,
            "input_summary": input_summary,
            "policy": policy,
            "capacity": bundle["capacity"],
            "warnings": warnings,
            "rejection_reasons": errors,
            "recommendation": None,
            "plans": {},
            "checklist": None,
        }

    capacity = bundle["capacity"]
    event_region = event["region_id"]
    backup_ids = [region_id for region_id in capacity["region_order"] if region_id != event_region]
    routing = policy["routing"]
    primary = routing["primary_entry_region"]
    overflow = routing["overflow_region"]
    if primary not in backup_ids or overflow not in backup_ids:
        raise ArchiveFailoverError(
            f"策略路由区域 {primary}/{overflow} 必须是故障主区之外的备用副本"
        )
    if len(backup_ids) != 2:
        raise ArchiveFailoverError("当前样本架构要求除主区外恰好有东区、西区两个备用副本")

    evaluation_at = parse_timestamp(event["_evaluation_at"], "event evaluation_at")
    estimates = {
        region_id: estimate_current_qps(
            region_id, scenario["monitoring"], evaluation_at
        )
        for region_id in backup_ids
    }
    current_qps = {region_id: estimates[region_id]["current_qps"] for region_id in backup_ids}
    normal_effective = {
        region_id: capacity["regions_by_id"][region_id]["effective_quota_qps"]
        for region_id in backup_ids
    }
    main_qps = float(event["inbound_query_qps"])
    categories = event["request_categories"]

    full_allocation = _fixed_allocation(main_qps, categories, primary, backup_ids)
    full_plan = _assemble_plan(
        "full_switch",
        full_allocation,
        normal_effective,
        current_qps,
        capacity["regions_by_id"],
        policy,
        None,
    )
    full_plan["totals"]["main_event_qps"] = main_qps

    scan_info = _read_only_scan_info(event, policy)
    ro_scan_cap = scan_info["read_only_scan_cap_entries"]
    read_only_effective = {
        region_id: min(
            float(capacity["regions_by_id"][region_id]["query_quota_qps"]),
            float(capacity["regions_by_id"][region_id]["scan_capacity_entries_per_second"])
            / ro_scan_cap,
        )
        for region_id in backup_ids
    }
    ro_allocation = _fixed_allocation(main_qps, categories, primary, backup_ids)
    ro_plan = _assemble_plan(
        "read_only",
        ro_allocation,
        read_only_effective,
        current_qps,
        capacity["regions_by_id"],
        policy,
        scan_info,
    )
    ro_plan["totals"]["main_event_qps"] = main_qps

    rate_allocation = _spill_allocation(
        main_qps, categories, current_qps, normal_effective, policy
    )
    rate_plan = _assemble_plan(
        "east_rate_limit_overflow_west",
        rate_allocation,
        normal_effective,
        current_qps,
        capacity["regions_by_id"],
        policy,
        None,
    )
    rate_plan["totals"]["main_event_qps"] = main_qps

    combined_allocation = _spill_allocation(
        main_qps, categories, current_qps, read_only_effective, policy
    )
    combined_plan = _assemble_plan(
        "combined_readonly_rate_limit",
        combined_allocation,
        read_only_effective,
        current_qps,
        capacity["regions_by_id"],
        policy,
        scan_info,
    )
    combined_plan["totals"]["main_event_qps"] = main_qps

    plans = {
        plan["plan_code"]: plan
        for plan in (full_plan, ro_plan, rate_plan, combined_plan)
    }
    recommendation = _select_recommendation(plans, policy)
    selected_plan = plans[recommendation["selected_plan_code"]]

    recommendation["affected_categories"] = [
        {
            "code": category["code"],
            "name": category["name"],
            "event_qps": category["qps"],
            "routed_qps_by_region": {
                region_id: selected_plan["regions"][region_id]["migrated_by_category"].get(
                    category["code"], 0.0
                )
                for region_id in backup_ids
            },
            "destination_share_by_region": selected_plan["parameters"]["destination_shares"],
            "scan_mode": selected_plan["scan_mode"],
            "normal_scan_entries_per_query": category["normal_avg_scan_entries"],
            "effective_scan_entries_per_query": (
                category["read_only_scan_entries"]
                if selected_plan["scan_mode"] == "read_only"
                else category["normal_avg_scan_entries"]
            ),
            "impact": (
                "全部请求保留；题名检索扫描量按只读闸值下降，"
                "并按限流/溢出目的地比例拆分"
                if selected_plan["scan_mode"] == "read_only" and selected_plan["rate_control"]
                else "全部请求保留；题名检索切换为只读扫描闸值，请求类别总量不变"
                if selected_plan["scan_mode"] == "read_only"
                else "请求类别按入口限流与溢出路由比例拆分，扫描口径不变"
                if selected_plan["rate_control"]
                else "两类请求按整体切换路由全部迁移至主入口备用区"
            ),
        }
        for category in categories
    ]

    checklist = _build_checklist(
        selected_plan,
        recommendation,
        event,
        policy,
        capacity,
        normal_effective,
    )

    baseline = {
        "plan_code": "full_switch",
        "plan_name": PLAN_META["full_switch"]["name"],
        "routing_rule": routing["overall_switch_rule"],
        "current_estimates": estimates,
        "regions": full_plan["regions"],
        "totals": full_plan["totals"],
        "feasible": full_plan["feasible"],
    }

    return {
        "status": "ok",
        "generated_at": generated_at,
        "input_summary": input_summary,
        "policy": policy,
        "capacity": capacity,
        "caliber_biases": capacity["caliber_biases"],
        "current_estimates": estimates,
        "baseline": baseline,
        "plans": plans,
        "plan_order": list(PLAN_META.keys()),
        "recommendation": recommendation,
        "checklist": checklist,
        "warnings": warnings,
    }


def conclusion_signature(result: dict[str, Any]) -> str:
    if result.get("status") != "ok" or not result.get("recommendation"):
        return canonical_hash(
            {
                "status": result.get("status"),
                "rejection_reasons": result.get("rejection_reasons"),
                "policy_safe_water": result.get("policy", {}).get("safe_load_ratio"),
            }
        )
    recommendation = result["recommendation"]
    return canonical_hash(
        {
            "policy_id": result["policy"].get("policy_id"),
            "safe_load_ratio": result["policy"].get("safe_load_ratio"),
            "selected_plan_code": recommendation["selected_plan_code"],
            "final_regions": {
                region_id: {
                    "post_qps": state["post_qps"],
                    "load_ratio": state["load_ratio"],
                    "safe_gap_qps": state["safe_gap_qps"],
                }
                for region_id, state in recommendation["final_regions"].items()
            },
            "parameters": recommendation["parameters"],
        }
    )


def event_key_for_result(result: dict[str, Any]) -> str:
    summary = result.get("input_summary", {})
    event = summary.get("event") or {}
    if event.get("event_id"):
        return f"event:{event['event_id']}"
    scenario_path = summary.get("scenario_path") or "unknown-scenario"
    return f"scenario-file:{scenario_path}"
