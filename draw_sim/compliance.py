"""Independent rule-compliance verification over serialized draw records."""

from __future__ import annotations

from typing import Any

from .model import RarePolicy


def build_compliance_report(
    *,
    simulation: dict[str, Any],
    policy: RarePolicy,
) -> dict[str, Any]:
    records = sorted(simulation["records"], key=lambda record: record["round"])
    threshold = int(simulation["threshold"])
    rare_ids = set(policy.rare_ids)

    violations: list[dict[str, Any]] = []
    trigger_records: list[dict[str, Any]] = []
    expected_counter = 0

    for position, record in enumerate(records, start=1):
        round_number = int(record["round"])
        counter_before = int(record["pity_counter_before"])
        counter_after = int(record["pity_counter_after"])
        forced = bool(record["forced_by_guarantee"])
        selected_event_id = int(record["selected_event_id"])
        selected_is_rare = bool(record["selected_in_rare_set"])

        def add_violation(
            violation_type: str,
            counter_value: int,
            details: dict[str, Any] | None = None,
        ) -> None:
            violation: dict[str, Any] = {
                "round": round_number,
                "violation_type": violation_type,
                "counter_value": int(counter_value),
            }
            if details:
                violation["details"] = details
            violations.append(violation)

        if round_number != position:
            add_violation(
                "round_sequence_gap_or_duplicate",
                counter_before,
                {"expected_round": position, "actual_round": round_number},
            )

        if counter_before != expected_counter:
            add_violation(
                "counter_state_mismatch",
                counter_before,
                {"expected_counter_before": expected_counter},
            )

        if policy.enabled:
            if not forced and counter_before >= threshold:
                add_violation(
                    "missed_pity_trigger",
                    counter_before,
                    {
                        "threshold": threshold,
                        "required_condition": "counter_before < threshold for non-guaranteed draw",
                    },
                )

            if forced:
                if counter_before != threshold:
                    add_violation(
                        "guaranteed_counter_not_equal_threshold",
                        counter_before,
                        {"threshold": threshold},
                    )
                if selected_event_id not in rare_ids:
                    add_violation(
                        "guaranteed_result_not_in_rare_set",
                        counter_before,
                        {
                            "selected_event_id": selected_event_id,
                            "rare_event_ids": sorted(rare_ids),
                        },
                    )
        elif forced:
            add_violation(
                "guaranteed_draw_while_pity_disabled",
                counter_before,
                {"reason": "rare set is empty or has no positive weight"},
            )

        expected_after = 0 if (forced or selected_is_rare) else counter_before + 1
        if counter_after != expected_after:
            add_violation(
                "counter_after_transition_mismatch",
                counter_after,
                {"expected_counter_after": expected_after},
            )

        expected_branch = "guaranteed" if forced else "normal"
        if record.get("branch") != expected_branch:
            add_violation(
                "branch_flag_mismatch",
                counter_before,
                {"recorded_branch": record.get("branch"), "expected_branch": expected_branch},
            )

        if forced:
            trigger_records.append(
                {
                    "round": round_number,
                    "counter_before": counter_before,
                    "counter_after": counter_after,
                    "selected_event_id": selected_event_id,
                    "selected_event_name": record.get("selected_event_name"),
                    "weighted_random_integer": record.get("weighted_random_integer"),
                }
            )

        expected_counter = expected_after

    violation_count = len(violations)
    return {
        "schema_version": "1.0",
        "report_type": "rule_compliance_checklist",
        "seed": simulation["seed"],
        "threshold": threshold,
        "draws": int(simulation["draws"]),
        "pity_enabled": policy.enabled,
        "rare_event_ids": sorted(policy.rare_ids),
        "checks_performed": [
            "round_numbers_are_contiguous",
            "counter_before_matches_replayed_state",
            "non_guaranteed_draw_has_counter_before_less_than_threshold",
            "guaranteed_draw_has_counter_before_equal_to_threshold",
            "guaranteed_draw_result_belongs_to_rare_set",
            "rare_or_guaranteed_result_resets_counter",
            "non_rare_normal_result_increments_counter",
            "branch_flag_matches_forced_flag",
        ],
        "total_rounds_checked": len(records),
        "trigger_count": len(trigger_records),
        "trigger_rounds": [trigger["round"] for trigger in trigger_records],
        "trigger_records": trigger_records,
        "violation_count": violation_count,
        "violations": violations,
        "status": "pass" if violation_count == 0 else "fail",
        "warnings": simulation["warnings"],
        "summary": (
            "全部规则检查通过，未发现保底漏触发、误触发或计数器转移错误。"
            if violation_count == 0
            else f"发现 {violation_count} 条违规，详见 violations。"
        ),
    }
