"""用生成器内嵌真值独立核对分析内核结论。"""

from typing import Any, Dict, List


def verify_against_truth(report: Dict[str, Any],
                         dataset: Dict[str, Any]) -> Dict[str, Any]:
    truth = dataset["truth"]
    failures: List[str] = []
    checks = 0

    for rule_id, expected_counts in truth["trigger_counts"].items():
        for window_id, expected in expected_counts.items():
            if window_id == "total":
                actual = report["coverage"]["total"][rule_id]["trigger_count"]
            else:
                actual = report["coverage"]["by_window"][window_id][rule_id][
                    "trigger_count"
                ]
            checks += 1
            if actual != expected:
                failures.append(
                    f"{rule_id}.{window_id}.trigger_count expected={expected} "
                    f"actual={actual}"
                )

    for rule_id, expected_item in truth["coverage"].items():
        actual = report["coverage"]["total"][rule_id]
        for key in ("abnormal_trigger_count", "normal_trigger_count",
                    "coverage", "false_alarm_rate"):
            checks += 1
            if actual[key] != expected_item[key]:
                failures.append(
                    f"{rule_id}.{key} expected={expected_item[key]} "
                    f"actual={actual[key]}"
                )

    actual_pairs = [
        sorted(item["rules"]) for item in report["redundancy"]["redundant_pairs"]
    ]
    expected_pairs = [
        sorted(item["rules"]) for item in truth["redundant_pairs"]
    ]
    checks += 1
    if actual_pairs != expected_pairs:
        failures.append(f"redundant_pairs expected={expected_pairs} actual={actual_pairs}")
    actual_pair_overlap = {
        tuple(sorted(item["rules"])): item["overlap"]
        for item in report["redundancy"]["redundant_pairs"]
    }
    for expected_pair in truth["redundant_pairs"]:
        key = tuple(sorted(expected_pair["rules"]))
        checks += 1
        if actual_pair_overlap.get(key) != expected_pair["overlap"]:
            failures.append(
                f"overlap {key} expected={expected_pair['overlap']} "
                f"actual={actual_pair_overlap.get(key)}"
            )

    actual_groups = [
        {"member_ids": group["member_ids"],
         "low_coverage_members": group["low_coverage_members"]}
        for group in report["redundancy"]["redundant_groups"]
    ]
    checks += 1
    if actual_groups != truth["redundant_groups"]:
        failures.append(
            f"redundant_groups expected={truth['redundant_groups']} actual={actual_groups}"
        )

    actual_dead = {
        item["rule_id"]: item["classification"]
        for item in report["never_triggered"]["never_triggered"]
    }
    expected_dead = {
        rule_id: item["classification"]
        for rule_id, item in truth["dead_rules"].items()
    }
    checks += 1
    if actual_dead != expected_dead:
        failures.append(f"dead_rules expected={expected_dead} actual={actual_dead}")

    actual_over = {
        item["rule_id"]: {
            "total": item["total_trigger_count"],
            "min_gap": item["min_interval_seconds"],
        }
        for item in report["over_triggered"]["over_triggered"]
    }
    expected_over = {
        rule_id: {
            "total": item["counts"]["total"],
            "min_gap": item["min_gap_seconds"],
        }
        for rule_id, item in truth["over_triggered"].items()
    }
    checks += 1
    if actual_over != expected_over:
        failures.append(
            f"over_triggered expected={expected_over} actual={actual_over}"
        )

    return {
        "passed": not failures,
        "checks": checks,
        "failures": failures,
    }

