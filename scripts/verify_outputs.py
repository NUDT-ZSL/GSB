#!/usr/bin/env python3
"""Independent standard-library reference checker for one output directory."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def independent_expected_counts(
    records: list[dict[str, Any]], report: dict[str, Any]
) -> list[float]:
    event_rows = report["events"]
    event_ids = [row["event_id"] for row in event_rows]
    weights = [int(row["base_weight"]) for row in event_rows]
    rare_ids = set(report["rare_policy"]["rare_event_ids"])
    threshold = int(report["threshold"])
    draws = int(report["draws"])
    enabled = bool(report["rare_policy"]["enabled"])
    total_weight = sum(weights)
    rare_total = sum(weight for event_id, weight in zip(event_ids, weights) if event_id in rare_ids)

    distribution: dict[int, float] = {0: 1.0}
    expected = [0.0 for _ in event_ids]

    for _ in range(draws):
        next_distribution: dict[int, float] = {}
        for counter, probability in distribution.items():
            forced = enabled and counter == threshold
            if forced:
                for index, event_id in enumerate(event_ids):
                    if event_id in rare_ids:
                        expected[index] += probability * weights[index] / rare_total
                next_distribution[0] = next_distribution.get(0, 0.0) + probability
                continue

            for index, weight in enumerate(weights):
                event_probability = weight / total_weight
                expected[index] += probability * event_probability
                event_id = event_ids[index]
                next_counter = 0 if event_id in rare_ids else counter + 1
                next_distribution[next_counter] = (
                    next_distribution.get(next_counter, 0.0)
                    + probability * event_probability
                )
        distribution = next_distribution

    return expected


def verify_directory(output_dir: Path) -> list[str]:
    errors: list[str] = []
    records = load_json(output_dir / "draw_records.json")
    if not isinstance(records, list):
        return ["draw_records.json 不是记录数组"]

    report = load_json(output_dir / "frequency_deviation_report.json")
    compliance = load_json(output_dir / "compliance_checklist.json")

    counts: dict[int, int] = {}
    for record in records:
        event_id = int(record["selected_event_id"])
        counts[event_id] = counts.get(event_id, 0) + 1

    if sum(counts.values()) != len(records):
        errors.append("记录计数合计与轮次数不一致")

    for row in report["events"]:
        event_id = int(row["event_id"])
        actual = counts.get(event_id, 0)
        if actual != int(row["actual_count"]):
            errors.append(
                f"事件 {event_id} 实际次数不一致: 独立重算 {actual}, 报告 {row['actual_count']}"
            )

    independent_expected = independent_expected_counts(records, report)
    for row, expected in zip(report["events"], independent_expected):
        reported = float(row["pity_adjusted"]["expected_count"])
        tolerance = 1e-9 * max(1.0, abs(expected)) + 1e-8
        if abs(reported - expected) > tolerance:
            errors.append(
                f"事件 {row['event_id']} 含保底期望次数不一致: "
                f"报告 {reported:.12f}, 独立 DP {expected:.12f}"
            )

    threshold = int(report["threshold"])
    rare_ids = set(report["rare_policy"]["rare_event_ids"])
    enabled = bool(report["rare_policy"]["enabled"])
    expected_counter = 0
    replay_violations: list[dict[str, Any]] = []
    replay_triggers: list[int] = []

    for record in sorted(records, key=lambda item: int(item["round"])):
        round_number = int(record["round"])
        before = int(record["pity_counter_before"])
        after = int(record["pity_counter_after"])
        forced = bool(record["forced_by_guarantee"])
        selected = int(record["selected_event_id"])
        selected_rare = bool(record["selected_in_rare_set"])

        if before != expected_counter:
            replay_violations.append(
                {"round": round_number, "type": "counter_state_mismatch", "counter": before}
            )
        if enabled and not forced and before >= threshold:
            replay_violations.append(
                {"round": round_number, "type": "missed_pity_trigger", "counter": before}
            )
        if forced:
            replay_triggers.append(round_number)
            if enabled and (before != threshold or selected not in rare_ids):
                replay_violations.append(
                    {
                        "round": round_number,
                        "type": "forced_rule_violation",
                        "counter": before,
                    }
                )
        expected_after = 0 if forced or selected_rare else before + 1
        if after != expected_after:
            replay_violations.append(
                {"round": round_number, "type": "counter_transition_mismatch", "counter": after}
            )
        expected_counter = expected_after

    if len(replay_violations) != int(compliance["violation_count"]):
        errors.append(
            f"合规违规数不一致: 独立重算 {len(replay_violations)}, "
            f"报告 {compliance['violation_count']}"
        )
    if replay_triggers != compliance["trigger_rounds"]:
        errors.append("保底触发轮次列表与独立重放不一致")

    timeline = output_dir / "timeline.txt"
    if not timeline.exists() or not timeline.read_text(encoding="utf-8").strip():
        errors.append("timeline.txt 缺失或为空")

    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法: python scripts/verify_outputs.py <输出目录>", file=sys.stderr)
        return 2

    output_dir = Path(argv[1])
    if not output_dir.is_dir():
        print(f"输出目录不存在: {output_dir}", file=sys.stderr)
        return 2

    errors = verify_directory(output_dir)
    if errors:
        for error in errors:
            print(f"VERIFY FAIL: {error}", file=sys.stderr)
        return 1

    print(f"VERIFY OK: {output_dir} 的计数、理论期望、合规重放和时间轴文件均通过独立核验")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
