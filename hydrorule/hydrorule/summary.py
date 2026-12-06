"""把结构化报告渲染为终端可读的纯文本摘要。"""

from typing import Any, Dict, List


def _table(headers: List[str], rows: List[List[str]]) -> str:
    widths = [
        max(len(header), *(len(row[index]) for row in rows)) if rows
        else len(header)
        for index, header in enumerate(headers)
    ]
    line = "  ".join(header.ljust(widths[index])
                     for index, header in enumerate(headers))
    separator = "  ".join("-" * width for width in widths)
    body = [
        "  ".join(row[index].ljust(widths[index])
                  for index in range(len(headers)))
        for row in rows
    ]
    return "\n".join([line, separator] + body)


def render_summary(report: Dict[str, Any],
                   verification: Dict[str, Any] | None = None) -> str:
    metadata = report["metadata"]
    lines = [
        "Hydropower Alarm Rule Governance Report",
        f"seed={metadata['seed']} windows={','.join(metadata['window_ids'])} "
        f"rules={metadata['rule_count']} triggers={metadata['trigger_record_count']}",
        "",
        "[Coverage] rule point triggers abnormal normal coverage false_alarm",
    ]
    coverage_rows = []
    for rule_id in sorted(report["coverage"]["total"]):
        item = report["coverage"]["total"][rule_id]
        coverage_rows.append([
            rule_id, item["point_id"], str(item["trigger_count"]),
            str(item["abnormal_trigger_count"]),
            str(item["normal_trigger_count"]),
            f"{item['coverage']:.4f}", f"{item['false_alarm_rate']:.4f}",
        ])
    lines.append(_table(
        ["rule", "point", "trig", "abn", "norm", "coverage", "false"],
        coverage_rows,
    ))

    lines.extend(["", "[Redundancy]"])
    if report["redundancy"]["redundant_pairs"]:
        for pair in report["redundancy"]["redundant_pairs"]:
            lines.append(
                f"pair {'-'.join(pair['rules'])} overlap={pair['overlap']:.4f}"
            )
        for group in report["redundancy"]["redundant_groups"]:
            lines.append(
                "group members=" + ",".join(group["member_ids"])
                + " low_coverage=" + ",".join(group["low_coverage_members"])
            )
    else:
        lines.append("no redundant pair above threshold")

    lines.extend(["", "[Never Triggered]"])
    for item in report["never_triggered"]["never_triggered"]:
        lines.append(f"{item['rule_id']} ({item['point_id']}): {item['classification']}")

    lines.extend(["", "[Over Triggered]"])
    if report["over_triggered"]["over_triggered"]:
        for item in report["over_triggered"]["over_triggered"]:
            distribution = item["status_distribution"]
            lines.append(
                f"{item['rule_id']} total={item['total_trigger_count']} "
                f"limit={item['declared_limit']} min_gap={item['min_interval_seconds']}s "
                f"abnormal={distribution['abnormal']} normal={distribution['normal']}"
            )
    else:
        lines.append("none")

    lines.extend(["", "[Priority Suggestions]"])
    suggestion_rows = []
    for item in report["priority"]["suggestions"]:
        suggestion_rows.append([
            str(item["rank"]), item["rule_id"], item["action"],
            f"{item['priority_score']:.4f}", item["rationale"],
        ])
    lines.append(_table(
        ["rank", "rule", "action", "score", "rationale"], suggestion_rows
    ))

    dangling = report["index"]["dangling_triggers"]
    lines.extend(["", f"[Dangling Triggers] count={len(dangling)}"])
    for item in dangling:
        lines.append(
            f"{item['trigger_id']} rule={item['rule_id']} "
            f"ts=[{item['start_ts']},{item['end_ts']})"
        )

    if verification is not None:
        status = "PASS" if verification["passed"] else "FAIL"
        lines.extend([
            "",
            f"[Truth Verification] {status} checks={verification['checks']}",
        ])
        for failure in verification["failures"]:
            lines.append(f"  - {failure}")
    return "\n".join(lines)

