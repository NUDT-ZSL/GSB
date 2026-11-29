"""评估流水线：全量重算、受影响范围识别与增量重算（业务要求 6）。"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from . import actions as actions_mod
from . import accounting as accounting_mod
from . import attribution as attribution_mod
from . import gaps as gaps_mod
from . import validation, windows
from .common import stable_hash
from .model import Adjustment, NormalizedModel, Policy


def evaluate_pipeline(
    raw_meters: list,
    raw_records: list,
    tasks: list,
    health: list,
    horizon: int,
    policy: Policy,
) -> dict[str, Any]:
    """对一份策略参数执行全量评估。"""
    model = validation.normalize(raw_meters, raw_records, tasks, health, horizon)
    return evaluate_from_model(model, policy)


def evaluate_from_model(model: NormalizedModel, policy: Policy) -> dict[str, Any]:
    window_map = windows.evaluate_windows(model, policy)
    gap_list = gaps_mod.build_gaps(model, policy, window_map)
    over_limit = gaps_mod.over_limit_gaps(gap_list)
    attribution_list = attribution_mod.attribute_all(over_limit, model, policy)
    action_plan = actions_mod.plan_actions(gap_list, model, policy)
    accounting = accounting_mod.build_accounting(
        model, gap_list, action_plan, policy
    )
    return {
        "policy_version": policy.version,
        "policy_hash": stable_hash(policy.to_dict()),
        "model": _model_to_dict(model),
        "windows": window_map,
        "gaps": gap_list,
        "attributions": attribution_list,
        "action_plan": action_plan,
        "accounting": accounting,
        "anomalies": model.anomalies,
    }


def changed_parameters(old: Policy, new: Policy) -> dict[str, Any]:
    """逐参数识别两份策略的差异，仅关注调整声明允许的四类参数。"""
    changes: dict[str, Any] = {}
    levels = sorted(set(old.allowed_gap_ticks) | set(new.allowed_gap_ticks))
    allowed_change = {
        level: {
            "old": old.allowed_gap_ticks.get(level),
            "new": new.allowed_gap_ticks.get(level),
        }
        for level in levels
        if old.allowed_gap_ticks.get(level) != new.allowed_gap_ticks.get(level)
    }
    if allowed_change:
        changes["allowed_gap_ticks"] = allowed_change
    if old.recall_max_retries != new.recall_max_retries:
        changes["recall_max_retries"] = {
            "old": old.recall_max_retries,
            "new": new.recall_max_retries,
        }
    if old.bypass_switch_score_permille != new.bypass_switch_score_permille:
        changes["bypass_switch_score_permille"] = {
            "old": old.bypass_switch_score_permille,
            "new": new.bypass_switch_score_permille,
        }
    if (
        old.degrade_tier_drop_allowance != new.degrade_tier_drop_allowance
        or old.degrade_default_tier != new.degrade_default_tier
    ):
        changes["degrade"] = {
            "old_tier": old.degrade_default_tier,
            "new_tier": new.degrade_default_tier,
            "old_allowance": old.degrade_tier_drop_allowance,
            "new_allowance": new.degrade_tier_drop_allowance,
        }
    return changes


def affected_scope(
    model: NormalizedModel,
    old: Policy,
    new: Policy,
    adjustment: Adjustment,
) -> dict[str, Any]:
    """依据调整参数识别受影响的计量点与窗口。

    - 允许缺口上限变化：对应业务等级全部计量点的窗口几何与超限标记受影响；
    - 补采/旁路/降级参数变化：新策略下存在超限缺口的计量点动作模拟受影响；
    - 任何超限标记发生翻转的计量点也纳入重算范围。
    """
    param_changes = changed_parameters(old, new)
    changed_levels = {
        int(level)
        for level in param_changes.get("allowed_gap_ticks", {}).keys()
    }
    action_param_changed = any(
        key in param_changes
        for key in ("recall_max_retries", "bypass_switch_score_permille", "degrade")
    )

    window_meters = {
        meter_id
        for meter_id, meter in model.meters.items()
        if meter.service_level in changed_levels
    }

    # 用旧策略结果的缺口几何（序列不变，几何恒定）判定新旧超限标记
    baseline_windows = windows.evaluate_windows(model, old)
    baseline_gaps = gaps_mod.build_gaps(model, old, baseline_windows)
    flipped_meters: set[str] = set()
    new_over_limit_meters: set[str] = set()
    gap_flag_change: list[dict[str, Any]] = []
    for gap in baseline_gaps:
        meter = model.meters[gap["meter_id"]]
        old_limit = old.allowed_gap_ticks[meter.service_level]
        new_limit = new.allowed_gap_ticks[meter.service_level]
        old_flag = gap["duration_ticks"] > old_limit
        new_flag = gap["duration_ticks"] > new_limit
        if old_flag != new_flag:
            flipped_meters.add(gap["meter_id"])
            gap_flag_change.append(
                {
                    "gap_id": gap["gap_id"],
                    "meter_id": gap["meter_id"],
                    "duration_ticks": gap["duration_ticks"],
                    "old_over_limit": old_flag,
                    "new_over_limit": new_flag,
                }
            )
        if new_flag:
            new_over_limit_meters.add(gap["meter_id"])

    action_meters = set(new_over_limit_meters) if action_param_changed else set()
    recompute_meters = window_meters | flipped_meters | action_meters

    affected_windows: list[str] = []
    for meter_id in recompute_meters:
        affected_windows.extend(
            window["window_id"] for window in baseline_windows[meter_id]
        )
    return {
        "changed_parameters": param_changes,
        "adjustment_reason": adjustment.reason,
        "changed_service_levels": sorted(changed_levels),
        "window_recompute_meters": sorted(window_meters),
        "over_limit_flipped_meters": sorted(flipped_meters),
        "action_recompute_meters": sorted(action_meters),
        "recompute_meter_ids": sorted(recompute_meters),
        "affected_window_ids": sorted(affected_windows),
        "gap_flag_changes": gap_flag_change,
    }


def incremental_evaluate(
    raw_meters: list,
    raw_records: list,
    tasks: list,
    health: list,
    horizon: int,
    old_policy: Policy,
    new_policy: Policy,
    adjustment: Adjustment,
    baseline_result: dict[str, Any],
) -> dict[str, Any]:
    """只重算受影响计量点与窗口，其余结果直接复用基线。"""
    model = validation.normalize(raw_meters, raw_records, tasks, health, horizon)
    scope = affected_scope(model, old_policy, new_policy, adjustment)
    recompute_set = set(scope["recompute_meter_ids"])

    old_window_map = baseline_result["windows"]
    new_window_map: dict[str, list[dict[str, Any]]] = {}
    recomputed_windows = 0
    for meter_id in sorted(model.meters):
        if meter_id in recompute_set:
            meter = model.meters[meter_id]
            size = windows.window_size_slots(meter, new_policy)
            piece = windows.evaluate_windows(
                NormalizedModel(
                    meters={meter_id: meter},
                    series={meter_id: model.series[meter_id]},
                    tasks=[],
                    health=[],
                    horizon=model.horizon,
                ),
                new_policy,
            )
            new_window_map[meter_id] = piece[meter_id]
            recomputed_windows += len(piece[meter_id])
        else:
            new_window_map[meter_id] = old_window_map[meter_id]

    # 缺口几何只依赖序列，保持不变；仅受影响计量点重算超限标记与窗口回链，
    # 未受影响计量点的缺口整条复用基线结果
    full_new_gaps = gaps_mod.build_gaps(model, new_policy, new_window_map)
    unchanged_gap_ids = {
        gap["gap_id"]
        for gap in baseline_result["gaps"]
        if gap["meter_id"] not in recompute_set
    }
    merged_gaps: list[dict[str, Any]] = []
    recomputed_gaps = 0
    for gap in full_new_gaps:
        if gap["gap_id"] in unchanged_gap_ids:
            merged_gaps.append(_find_gap(baseline_result["gaps"], gap["gap_id"]))
        else:
            merged_gaps.append(gap)
            recomputed_gaps += 1

    over_limit = gaps_mod.over_limit_gaps(merged_gaps)
    old_attribution_ids = {item["gap_id"]: item for item in baseline_result["attributions"]}
    merged_attributions: list[dict[str, Any]] = []
    recomputed_attributions = 0
    for gap in over_limit:
        if gap["gap_id"] in old_attribution_ids and gap["meter_id"] not in recompute_set:
            merged_attributions.append(old_attribution_ids[gap["gap_id"]])
        else:
            merged_attributions.extend(
                attribution_mod.attribute_all([gap], model, new_policy)
            )
            recomputed_attributions += 1

    action_plan = actions_mod.plan_actions(merged_gaps, model, new_policy)
    accounting = accounting_mod.build_accounting(
        model, merged_gaps, action_plan, new_policy
    )
    incremental_result = {
        "policy_version": new_policy.version,
        "policy_hash": stable_hash(new_policy.to_dict()),
        "model": _model_to_dict(model),
        "windows": new_window_map,
        "gaps": merged_gaps,
        "attributions": merged_attributions,
        "action_plan": action_plan,
        "accounting": accounting,
        "anomalies": model.anomalies,
    }

    full_result = evaluate_pipeline(
        raw_meters, raw_records, tasks, health, horizon, new_policy
    )
    diff = diff_reports(full_result, incremental_result)
    full_window_count = sum(len(items) for items in full_result["windows"].values())
    return {
        "scope": scope,
        "recompute_stats": {
            "full_meter_count": len(model.meters),
            "recomputed_meter_count": len(recompute_set),
            "full_window_count": full_window_count,
            "recomputed_window_count": recomputed_windows,
            "full_gap_count": len(full_result["gaps"]),
            "recomputed_gap_count": recomputed_gaps,
            "recomputed_attribution_count": recomputed_attributions,
        },
        "diff_report": diff,
        "incremental_result": _slim(incremental_result),
        "full_result": _slim(full_result),
    }


def diff_reports(full: dict[str, Any], incremental: dict[str, Any]) -> dict[str, Any]:
    """逐计量点逐窗口、逐缺口、逐动作、逐账目比对全量与增量结果。"""
    mismatches: list[dict[str, Any]] = []

    full_windows = {
        (meter_id, window["window_id"]): window
        for meter_id, items in full["windows"].items()
        for window in items
    }
    inc_windows = {
        (meter_id, window["window_id"]): window
        for meter_id, items in incremental["windows"].items()
        for window in items
    }
    if set(full_windows) != set(inc_windows):
        mismatches.append({"level": "window", "issue": "窗口标识集合不一致"})
    for key in sorted(set(full_windows) & set(inc_windows)):
        if full_windows[key] != inc_windows[key]:
            mismatches.append({"level": "window", "issue": f"窗口内容不一致: {key}"})

    for level_name, field_name in (
        ("gap", "gaps"),
        ("attribution", "attributions"),
        ("action", "action_plan"),
        ("accounting", "accounting"),
    ):
        left = full[field_name]
        right = incremental[field_name]
        if level_name == "action":
            left = full["action_plan"]["actions"]
            right = incremental["action_plan"]["actions"]
        if stable_hash(left) != stable_hash(right):
            mismatches.append({"level": level_name, "issue": "内容哈希不一致"})

    return {
        "compared_window_count": len(full_windows),
        "compared_gap_count": len(full["gaps"]),
        "compared_attribution_count": len(full["attributions"]),
        "compared_action_count": len(full["action_plan"]["actions"]),
        "mismatches": mismatches,
        "identical": not mismatches,
    }


def _find_gap(gaps: list[dict[str, Any]], gap_id: str) -> dict[str, Any]:
    for gap in gaps:
        if gap["gap_id"] == gap_id:
            return gap
    raise KeyError(gap_id)


def _slim(result: dict[str, Any]) -> dict[str, Any]:
    """落盘时去掉重复的大块模型数据，保留可核对结果。"""
    return {
        key: value
        for key, value in result.items()
        if key != "model"
    }


def _model_to_dict(model: NormalizedModel) -> dict[str, Any]:
    return {
        "meters": {
            meter_id: asdict(meter) for meter_id, meter in model.meters.items()
        },
        "series": model.series,
        "tasks": [asdict(task) for task in model.tasks],
        "health": [asdict(sample) for sample in model.health],
        "horizon": model.horizon,
        "anomalies": model.anomalies,
    }
