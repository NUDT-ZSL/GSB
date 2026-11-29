"""补采 / 旁路 / 降级三类处置策略模拟与动作序列生成（业务要求 5）。"""
from __future__ import annotations

from typing import Any

from .common import (
    ACTION_BYPASS,
    ACTION_DEGRADE,
    ACTION_RECALL,
    permille,
)
from .model import NormalizedModel, Policy


def _recall_option(
    gap: dict[str, Any],
    policy: Policy,
    severity: int,
) -> dict[str, Any]:
    retries = policy.recall_max_retries
    success_prob = min(
        1000,
        policy.recall_base_success_permille
        + retries * policy.recall_retry_gain_permille,
    )
    missing = gap["missing_points"]
    expected_recovered = (missing * success_prob + 500) // 1000
    cost = policy.recall_cost_per_retry * max(1, retries)
    return {
        "action": ACTION_RECALL,
        "eligible": True,
        "params": {"max_retries": retries, "success_prob_permille": success_prob},
        "expected_recovered_points": expected_recovered,
        "allowed_dropped_points": 0,
        "cost": cost,
        "net_benefit": expected_recovered - cost,
        "simulation": {
            "success_prob_permille": success_prob,
            "recoverable_points": expected_recovered,
        },
    }


def _bypass_option(
    gap: dict[str, Any],
    policy: Policy,
    severity: int,
) -> dict[str, Any]:
    missing = gap["missing_points"]
    eligible = severity >= policy.bypass_switch_score_permille
    # 旁路切换后可恢复除最近一个周期外的历史缺失点
    recoverable = max(0, missing - 1) if eligible else 0
    return {
        "action": ACTION_BYPASS,
        "eligible": eligible,
        "params": {
            "switch_threshold_permille": policy.bypass_switch_score_permille,
            "severity_permille": severity,
        },
        "expected_recovered_points": recoverable,
        "allowed_dropped_points": 0,
        "cost": policy.bypass_cost if eligible else 0,
        "net_benefit": recoverable - (policy.bypass_cost if eligible else 0),
        "simulation": {"recoverable_points": recoverable},
    }


def _degrade_option(
    gap: dict[str, Any],
    policy: Policy,
    severity: int,
) -> dict[str, Any]:
    tier = policy.degrade_default_tier
    allowance = policy.degrade_tier_drop_allowance.get(tier, 0)
    missing = gap["missing_points"]
    accepted_drops = min(missing, allowance)
    return {
        "action": ACTION_DEGRADE,
        "eligible": True,
        "params": {"tier": tier, "allowed_dropped_points": allowance},
        "expected_recovered_points": 0,
        "allowed_dropped_points": accepted_drops,
        "cost": policy.degrade_cost,
        "net_benefit": accepted_drops - policy.degrade_cost,
        "simulation": {"accepted_dropped_points": accepted_drops},
    }


def plan_actions(
    gaps: list[dict[str, Any]],
    model: NormalizedModel,
    policy: Policy,
) -> dict[str, Any]:
    """对每个超限缺口模拟三类策略并选择一个动作，输出排序后的动作序列。"""
    over_limit = [gap for gap in gaps if gap["over_limit"]]
    action_records: list[dict[str, Any]] = []

    for gap in over_limit:
        meter = model.meters[gap["meter_id"]]
        series_len = len(model.series[gap["meter_id"]])
        severity = permille(gap["missing_points"], series_len)
        options = [
            _recall_option(gap, policy, severity),
            _bypass_option(gap, policy, severity),
            _degrade_option(gap, policy, severity),
        ]
        eligible = [option for option in options if option["eligible"]]
        value_weight = policy.service_value.get(meter.service_level, 1)

        def _score(option: dict[str, Any]) -> tuple[int, int]:
            # 净收益按业务价值加权，代价作为同分时的次级排序键
            return (
                option["expected_recovered_points"] * value_weight
                + option["allowed_dropped_points"]
                - option["cost"],
                -option["cost"],
            )

        chosen = max(eligible, key=lambda option: (_score(option), option["action"]))
        action_records.append(
            {
                "gap_id": gap["gap_id"],
                "meter_id": gap["meter_id"],
                "station": meter.station,
                "service_level": meter.service_level,
                "tick_start": gap["tick_start"],
                "tick_end": gap["tick_end"],
                "severity_permille": severity,
                "missing_points": gap["missing_points"],
                "chosen_action": chosen["action"],
                "chosen_params": chosen["params"],
                "expected_recovered_points": chosen["expected_recovered_points"],
                "allowed_dropped_points": chosen["allowed_dropped_points"],
                "cost": chosen["cost"],
                "options": options,
            }
        )

    # 业务等级优先（数字小=等级高），同等级按严重程度降序、代价升序、再按缺口标识
    action_records.sort(
        key=lambda record: (
            record["service_level"],
            -record["severity_permille"],
            record["cost"],
            record["gap_id"],
        )
    )
    for order, record in enumerate(action_records):
        record["sequence_no"] = order

    covered = sorted(record["gap_id"] for record in action_records)
    expected = sorted(gap["gap_id"] for gap in over_limit)
    return {
        "actions": action_records,
        "coverage_check": {
            "over_limit_gap_count": len(over_limit),
            "action_count": len(action_records),
            "covered_gap_ids": covered,
            "all_covered_exactly_once": covered == expected
            and len(covered) == len(set(covered)),
        },
    }
