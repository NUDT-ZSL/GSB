"""Write human- and machine-readable analysis artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import write_json, write_text


def _action_line(action: dict[str, Any]) -> str:
    adjustment = action["target_quota_adjustment"]
    return (
        f"{action['rank']}. {action['instance_id']} "
        f"[{', '.join(action['affected_metrics'])}] "
        f"score={action['priority_score']:.6f} "
        f"action={action['suggested_action']} "
        f"quota_adjustment={adjustment}"
    )


def write_reports(report: dict[str, Any], output_dir: str | Path) -> list[str]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    files: list[str] = []

    def emit(name: str, payload: Any) -> None:
        path = destination / name
        write_json(path, payload)
        files.append(str(path))

    emit("report.json", report)
    emit("load_report.json", report["load"])
    emit(
        "slopes.json",
        {
            "config": report["config"],
            "slopes": report["slopes"],
        },
    )
    emit(
        "baselines.json",
        {
            "baselines": report["baselines"],
            "sample_insufficient": report["sample_insufficient"],
        },
    )
    emit("anomalies.json", report["anomalies"])
    emit(
        "event_associations.json",
        {
            "event_linked_instances": report["event_associations"],
            "isolated_growth": report["isolated_growth"],
        },
    )
    emit("forecasts.json", report["forecasts"])
    emit("actions.json", report["actions"])
    if report.get("truth_validation") is not None:
        emit("truth_validation.json", report["truth_validation"])

    summary = report["summary"]
    lines = [
        "分发实例增长归因摘要",
        "=" * 24,
        f"装载有效: {summary['valid_load']}",
        f"装载错误: {summary['load_error_count']}",
        f"合法序列: {summary['series_count']}",
        f"异常实例: {summary['anomaly_instance_count']}",
        f"异常度量序列: {summary['metric_anomaly_count']}",
        f"有事件关联实例: {summary['event_linked_instance_count']}",
        f"孤立增长实例: {summary['isolated_instance_count']}",
        f"真值核对: {summary['truth_all_passed']}",
        "",
        "处置动作（稳定排序）:",
    ]
    if report["actions"]:
        lines.extend(f"- {_action_line(action)}" for action in report["actions"])
    else:
        lines.append("- 无")

    lines.extend(["", "异常实例外推:"])
    if report["forecasts"]:
        for forecast in report["forecasts"]:
            lines.append(
                "- "
                f"{forecast['instance_id']}: "
                f"earliest={forecast['earliest_predicted_exhaustion_time']}, "
                f"linked_events={forecast['linked_event_count']}"
            )
    else:
        lines.append("- 无")

    lines.extend(["", "孤立增长（未关联事件）:"])
    if report["isolated_growth"]:
        for isolated in report["isolated_growth"]:
            intervals = [
                (
                    f"{evidence['metric']}:"
                    f"{interval['start_timestamp']}-{interval['end_timestamp']}"
                )
                for evidence in isolated["evidence_by_metric"]
                for interval in evidence["evidence_intervals"]
            ]
            lines.append(
                f"- {isolated['instance_id']} [{', '.join(intervals) or '无证据区间'}]"
            )
    else:
        lines.append("- 无")

    errors = report["load"]["errors"]
    if errors:
        lines.extend(["", "装载错误:"])
        for error in errors:
            context = []
            if error.get("instance_id"):
                context.append(f"instance={error['instance_id']}")
            if error.get("role"):
                context.append(f"role={error['role']}")
            if error.get("instance_ids"):
                context.append(
                    f"instances={','.join(error['instance_ids'])}"
                )
            suffix = f" ({', '.join(context)})" if context else ""
            lines.append(
                f"- {error['path']}: {error['code']}: {error['message']}{suffix}"
            )

    summary_path = destination / "summary.txt"
    write_text(summary_path, "\n".join(lines) + "\n")
    files.append(str(summary_path))
    return files

