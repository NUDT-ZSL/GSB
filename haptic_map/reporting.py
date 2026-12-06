"""Validation statistics, NumPy occupancy analysis, and report rendering."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from .engine import RunResult
from .scenario import write_json, write_jsonl


TILE_BIN_EDGES = [1, 9, 17, 25, 33, 41, 49, 65, 10**9]
TILE_BIN_LABELS = ["1-8", "9-16", "17-24", "25-32", "33-40", "41-48", "49-64", "65+"]
TIMEOUT_CATEGORY_LABELS = {
    "CAPACITY_INSUFFICIENT": "容量不足",
    "CONFIG_RECLAIMED": "配置变更回收",
    "THRESHOLD_TOO_STRICT": "等待阈值过严",
}


def build_intake_report(result: RunResult) -> dict[str, Any]:
    scenario = result.scenario
    issues = scenario.intake_issues
    requests = scenario.requests
    tile_counts = np.array([request.tile_count for request in requests], dtype=np.int64)

    by_model = Counter(request.model_version for request in requests)
    tile_frequency = dict(sorted(Counter(int(request.tile_count) for request in requests).items()))
    tile_bins: list[dict[str, Any]] = []
    if tile_counts.size:
        histogram, _ = np.histogram(tile_counts, bins=TILE_BIN_EDGES)
        tile_bins = [
            {"range": label, "count": int(count)}
            for label, count in zip(TILE_BIN_LABELS, histogram.tolist(), strict=True)
        ]
        tile_stats = {
            "min": int(np.min(tile_counts)),
            "max": int(np.max(tile_counts)),
            "mean": float(np.mean(tile_counts)),
            "median": float(np.median(tile_counts)),
            "std": float(np.std(tile_counts)),
            "sum": int(np.sum(tile_counts)),
        }
    else:
        tile_stats = {"min": None, "max": None, "mean": None, "median": None, "std": None, "sum": 0}

    error_code_counts = Counter(issue.error_code for issue in issues)
    field_path_counts = Counter(issue.field_path for issue in issues)
    rejected_lines = sorted({issue.line_number for issue in issues})

    return {
        "seed": scenario.config.get("seed"),
        "request_stream_file": "requests.jsonl",
        "raw_nonblank_line_count": scenario.raw_request_line_count,
        "valid_request_count": len(requests),
        "intake_issue_count": len(issues),
        "rejected_record_line_count": len(rejected_lines),
        "rejected_line_numbers": rejected_lines,
        "error_code_counts": dict(sorted(error_code_counts.items())),
        "field_path_counts": dict(sorted(field_path_counts.items())),
        "intake_rejections": [issue.to_dict() for issue in issues],
        "request_scale": {
            "total_valid_requests": len(requests),
            "by_model_version": dict(sorted(by_model.items())),
            "device_count": len({request.device_id for request in requests}),
            "priority_distribution": dict(sorted(Counter(request.priority for request in requests).items())),
            "tile_count_frequency": tile_frequency,
            "tile_count_bins": tile_bins,
            "tile_count_statistics": tile_stats,
        },
        "parsing_guarantee": "逐行解析；单个非法请求只产生受理问题，不中断其余请求。",
    }


def build_occupancy_curves(result: RunResult) -> dict[str, Any]:
    trace = result.trace
    ticks = trace["ticks"]
    times = np.asarray(trace["logical_times"], dtype=np.int64)
    global_reserved = np.asarray([tick["global_reserved_mib"] for tick in ticks], dtype=np.float64)
    global_free = np.asarray([tick["global_free_mib"] for tick in ticks], dtype=np.float64)
    capacity = float(trace["service_capacity_mib"])

    model_versions = list(trace["model_peak_reserved_mib"].keys())
    by_model: dict[str, Any] = {}
    model_sum = np.zeros_like(global_reserved)
    for version in model_versions:
        curve = np.asarray([tick["model_reserved_mib"].get(version, 0.0) for tick in ticks], dtype=np.float64)
        model_sum += curve
        peak_index = int(np.argmax(curve)) if curve.size else 0
        by_model[version] = {
            "reserved_curve_mib": [float(value) for value in curve],
            "peak_reserved_mib": float(np.max(curve)) if curve.size else 0.0,
            "peak_time_s": int(times[peak_index]) if curve.size else None,
            "final_reserved_mib": float(curve[-1]) if curve.size else 0.0,
        }

    peak_index = int(np.argmax(global_reserved)) if global_reserved.size else 0
    ledger = trace["ledger"]
    reserve_total = sum(float(entry["amount_mib"]) for entry in ledger if entry["operation"] == "RESERVE")
    release_total = sum(
        float(entry["amount_mib"])
        for entry in ledger
        if entry["operation"] in {"RELEASE_COMPLETION", "RELEASE_CONFIG_RECLAIM"}
    )
    final_total = float(trace["final_total_reserved_mib"])
    model_sum_diff = float(np.max(np.abs(model_sum - global_reserved))) if global_reserved.size else 0.0

    conservation = {
        "service_capacity_mib": capacity,
        "global_peak_reserved_mib": float(np.max(global_reserved)) if global_reserved.size else 0.0,
        "global_peak_time_s": int(times[peak_index]) if times.size else None,
        "max_free_mib": float(np.max(global_free)) if global_free.size else 0.0,
        "utilization_at_peak": float(np.max(global_reserved) / capacity) if capacity > 0 else 0.0,
        "never_exceeded_capacity": bool(np.all(global_reserved <= capacity + 1e-9)),
        "max_model_sum_vs_global_diff_mib": model_sum_diff,
        "model_sum_matches_global": model_sum_diff <= 1e-7,
        "total_reserved_event_mib": reserve_total,
        "total_released_event_mib": release_total,
        "reserve_minus_release_mib": reserve_total - release_total,
        "final_ledger_total_mib": final_total,
        "event_ledger_conserved": abs((reserve_total - release_total) - final_total) <= 1e-7,
        "all_config_reconciliations_passed": all(item["reconciled"] for item in trace["config_impacts"]),
        "ledger_invariant_holds": (
            bool(np.all(global_reserved <= capacity + 1e-9))
            and model_sum_diff <= 1e-7
            and abs((reserve_total - release_total) - final_total) <= 1e-7
            and all(item["reconciled"] for item in trace["config_impacts"])
        ),
    }

    return {
        "memory_unit": trace["memory_unit"],
        "time_axis_s": [int(value) for value in times],
        "global_reserved_curve_mib": [float(value) for value in global_reserved],
        "global_free_curve_mib": [float(value) for value in global_free],
        "global_peak_reserved_mib": conservation["global_peak_reserved_mib"],
        "global_peak_time_s": conservation["global_peak_time_s"],
        "by_model": by_model,
        "conservation": conservation,
    }


def build_capacity_report(result: RunResult, occupancy: dict[str, Any]) -> dict[str, Any]:
    requests = result.request_results
    initial_counts = Counter(row["initial_decision"] for row in requests)
    action_counts = Counter(event["action"] for event in result.trace["decision_sequence"])
    admitted = [row for row in requests if row.get("admitted_at_s") is not None]
    queued = [row for row in requests if row.get("queue") is not None]
    promoted = [row for row in requests if row.get("promoted_at_s") is not None]
    completed = [row for row in requests if row.get("final_state") == "COMPLETED"]
    config_active_reclaimed = [
        row
        for row in requests
        if (row.get("config_change") or {}).get("outcome") == "ACTIVE_RESERVATION_RECLAIMED"
    ]
    config_queue_reclaimed = [
        row
        for row in requests
        if (row.get("config_change") or {}).get("outcome") == "QUEUE_SLOT_RECLAIMED"
    ]
    rejected_final = [row for row in requests if str(row.get("final_state", "")).startswith("REJECTED")]
    oversized = [row for row in requests if row.get("final_state") == "REJECTED_OVERSIZED"]
    timeout_rows = [
        row for row in requests
        if row.get("timeout") and row["timeout"].get("category") in TIMEOUT_CATEGORY_LABELS
    ]
    degradation_rows = [row for row in requests if row.get("degradation_suggestion")]
    timeout_category_counts = Counter(row["timeout"]["category"] for row in timeout_rows)

    timeout_list = []
    def queue_exit_time(row: dict[str, Any]) -> int:
        timeout = row["timeout"]
        return int(timeout.get("timed_out_at_s", (row.get("config_change") or {}).get("time_s", 0)))

    for row in sorted(timeout_rows, key=lambda item: (queue_exit_time(item), item["request_id"])):
        timeout = row["timeout"]
        suggestion = row.get("degradation_suggestion")
        timeout_list.append(
            {
                "request_id": row["request_id"],
                "logical_time_s": queue_exit_time(row),
                "arrival_time_s": row["arrival_time_s"],
                "device_id": row["device_id"],
                "model_version": row["model_version"],
                "tile_count": row["tile_count"],
                "priority": row["priority"],
                "waited_s": timeout.get("waited_s", timeout.get("waited_s_at_reclaim")),
                "threshold_s": timeout["threshold_s"],
                "trigger_condition": timeout.get("trigger_condition", timeout.get("trigger")),
                "category": timeout["category"],
                "category_label": TIMEOUT_CATEGORY_LABELS.get(timeout["category"], timeout["category"]),
                "reason_code": timeout["reason_code"],
                "required_memory_mib": timeout["required_memory_mib"],
                "current_free_memory_mib": timeout["current_free_memory_mib"],
                "degradation_target": suggestion["to_model_version"] if suggestion else None,
                "degraded_required_memory_mib": suggestion["degraded_required_memory_mib"] if suggestion else None,
            }
        )

    config_summary = []
    for impact in result.trace["config_impacts"]:
        config_summary.append(
            {
                "event_id": impact["event_id"],
                "time_s": impact["time_s"],
                "device_id": impact["device_id"],
                "affected_model_versions": impact["affected_model_versions"],
                "affected_active_request_count": len(impact["affected_active_requests"]),
                "released_memory_mib": impact["released_memory_mib"],
                "reclaimed_queue_request_count": len(impact["reclaimed_queue_requests"]),
                "ledger_before_total_mib": impact["ledger_before_total_mib"],
                "ledger_after_total_mib": impact["ledger_after_total_mib"],
                "free_after_mib": impact["free_after_mib"],
                "reconciled": impact["reconciled"],
                "affected_active_requests": impact["affected_active_requests"],
                "reclaimed_queue_requests": impact["reclaimed_queue_requests"],
            }
        )

    conservation = occupancy["conservation"]
    recommendations: list[dict[str, str]] = []
    capacity_timeouts = timeout_category_counts.get("CAPACITY_INSUFFICIENT", 0)
    threshold_timeouts = timeout_category_counts.get("THRESHOLD_TOO_STRICT", 0)
    config_timeouts = timeout_category_counts.get("CONFIG_RECLAIMED", 0)
    if capacity_timeouts:
        recommendations.append(
            {
                "topic": "扩容与容量规划",
                "action": (
                    f"发现 {capacity_timeouts} 个容量不足超时；峰值占用 {conservation['global_peak_reserved_mib']:g} MiB / "
                    f"上限 {conservation['service_capacity_mib']:g} MiB（{conservation['utilization_at_peak']:.1%}）。"
                    "建议提高显存上限、增加推理副本，或把高精度模型的瓦片系数/批量策略下调。"
                ),
            }
        )
    if threshold_timeouts:
        recommendations.append(
            {
                "topic": "等待阈值调整",
                "action": (
                    f"发现 {threshold_timeouts} 个等待阈值过严分支；这些请求在超时时刻已有足够显存。"
                    "建议将 queue_timeout_s 适度延长，或在到达阈值时自动执行降级而不是直接拒绝。"
                ),
            }
        )
    if config_timeouts or config_summary:
        recommendations.append(
            {
                "topic": "配置变更灰度",
                "action": (
                    f"配置变更回收 {len(config_active_reclaimed)} 个在途预留和 {len(config_queue_reclaimed)} 个队列名额。"
                    "建议变更前先 drain 对应设备/版本，发布变更事件时附带影响窗口，并为受影响终端返回可重试或降级指令。"
                ),
            }
        )
    if degradation_rows:
        recommendations.append(
            {
                "topic": "降级路由",
                "action": (
                    f"生成 {len(degradation_rows)} 条降级建议；建议部署 haptic-tile-lite/standard 兜底版本，"
                    "并在客户端展示降精度瓦片与预计等待时间。"
                ),
            }
        )
    if not recommendations:
        recommendations.append({"topic": "保持现状", "action": "当前场景未触发超时或配置回收风险，保持现有容量与阈值。"})

    return {
        "seed": result.scenario.config.get("seed"),
        "counts": {
            "raw_request_lines": result.scenario.raw_request_line_count,
            "valid_requests": len(requests),
            "intake_issues": len(result.scenario.intake_issues),
            "arrival_initial_decision": {
                "ADMIT": initial_counts.get("ADMIT", 0),
                "QUEUE": initial_counts.get("QUEUE", 0),
                "REJECT": initial_counts.get("REJECT", 0),
            },
            "admitted_ever": len(admitted),
            "queued_ever": len(queued),
            "queue_promoted": len(promoted),
            "completed": len(completed),
            "rejected_final_valid_requests": len(rejected_final),
            "rejected_oversized": len(oversized),
            "config_active_reclaimed": len(config_active_reclaimed),
            "config_queue_reclaimed": len(config_queue_reclaimed),
            "degradation_suggestions": len(degradation_rows),
            "queue_unsuccessful_exits": len(timeout_rows),
            "still_in_flight_at_end": sum(1 for row in requests if row.get("final_state") == "IN_FLIGHT_AT_END"),
            "still_queued_at_end": sum(1 for row in requests if row.get("final_state") == "QUEUED_AT_END"),
        },
        "decision_action_counts": dict(sorted(action_counts.items())),
        "queue_timeout_category_counts": {
            category: {
                "count": timeout_category_counts.get(category, 0),
                "label": label,
            }
            for category, label in TIMEOUT_CATEGORY_LABELS.items()
        },
        "queue_timeout_list": timeout_list,
        "config_change_summary": config_summary,
        "capacity_peak": {
            "global_peak_reserved_mib": conservation["global_peak_reserved_mib"],
            "global_peak_time_s": conservation["global_peak_time_s"],
            "service_capacity_mib": conservation["service_capacity_mib"],
            "peak_utilization": conservation["utilization_at_peak"],
            "model_peaks": {
                version: {
                    "peak_reserved_mib": item["peak_reserved_mib"],
                    "peak_time_s": item["peak_time_s"],
                }
                for version, item in occupancy["by_model"].items()
            },
        },
        "ledger_conservation": conservation,
        "recommendations": recommendations,
        "queue_order_rule": result.trace["queue_order_rule"],
        "timeout_rule": f"waited_s >= queue_timeout_s({result.trace['queue_timeout_s']})",
    }


def render_capacity_markdown(report: dict[str, Any], intake: dict[str, Any], occupancy: dict[str, Any]) -> str:
    counts = report["counts"]
    peak = report["capacity_peak"]
    lines = [
        "# 触觉地图显存裁决容量报告",
        "",
        f"- 固定种子：`{report['seed']}`",
        f"- 逻辑时间范围：`{occupancy['time_axis_s'][0]}s–{occupancy['time_axis_s'][-1]}s`（逐秒快照）",
        f"- 显存单位：`{occupancy['memory_unit']}`",
        f"- 排队规则：`{report['queue_order_rule']}`",
        f"- 超时触发：`{report['timeout_rule']}`",
        "",
        "## 总量与裁决计数",
        "",
        f"- 请求流非空行：`{counts['raw_request_lines']}`；合法请求：`{counts['valid_requests']}`；受理问题：`{counts['intake_issues']}`",
        f"- 到达时初裁：准入 `{counts['arrival_initial_decision']['ADMIT']}`，排队 `{counts['arrival_initial_decision']['QUEUE']}`，拒绝 `{counts['arrival_initial_decision']['REJECT']}`",
        f"- 累计曾准入：`{counts['admitted_ever']}`；累计曾排队：`{counts['queued_ever']}`；队列提升：`{counts['queue_promoted']}`",
        f"- 完成：`{counts['completed']}`；合法请求最终拒绝：`{counts['rejected_final_valid_requests']}`；降级建议：`{counts['degradation_suggestions']}`",
        f"- 配置回收在途请求：`{counts['config_active_reclaimed']}`；配置回收队列名额：`{counts['config_queue_reclaimed']}`",
        "",
        "## 显存峰值与守恒",
        "",
        f"- 全局峰值预留：`{peak['global_peak_reserved_mib']:g} MiB` @ `{peak['global_peak_time_s']}s`",
        f"- 服务上限：`{peak['service_capacity_mib']:g} MiB`；峰值利用率：`{peak['peak_utilization']:.2%}`",
        f"- 账本不变量：`{'通过' if report['ledger_conservation']['ledger_invariant_holds'] else '失败'}`",
        f"- 预留事件合计：`{report['ledger_conservation']['total_reserved_event_mib']:g} MiB`；释放事件合计：`{report['ledger_conservation']['total_released_event_mib']:g} MiB`；期末账面：`{report['ledger_conservation']['final_ledger_total_mib']:g} MiB`",
        "",
        "| 模型版本 | 峰值预留 MiB | 峰值时刻 s | 期末预留 MiB |",
        "| --- | ---: | ---: | ---: |",
    ]
    for version, item in occupancy["by_model"].items():
        lines.append(
            f"| `{version}` | {item['peak_reserved_mib']:g} | {item['peak_time_s']} | {item['final_reserved_mib']:g} |"
        )
    lines.extend(
        [
            "",
            "## 排队超时归因",
            "",
            "| 原因 | 数量 | 含义 |",
            "| --- | ---: | --- |",
        ]
    )
    category_meanings = {
        "CAPACITY_INSUFFICIENT": "超时时剩余显存仍小于请求需求，需扩容或降配。",
        "CONFIG_RECLAIMED": "配置变更提前回收该版本队列名额。",
        "THRESHOLD_TOO_STRICT": "超时时刻已可容纳请求，但超时策略先于调度执行，阈值偏严。",
    }
    for category, info in report["queue_timeout_category_counts"].items():
        lines.append(f"| {info['label']} (`{category}`) | {info['count']} | {category_meanings[category]} |")

    lines.extend(["", "| 请求 | 时刻 s | 模型 | 等待/阈值 s | 原因 | 需求/剩余 MiB | 降级目标 |", "| --- | ---: | --- | --- | --- | --- | --- |"])
    if report["queue_timeout_list"]:
        for item in report["queue_timeout_list"]:
            lines.append(
                f"| `{item['request_id']}` | {item['logical_time_s']} | `{item['model_version']}` | "
                f"{item['waited_s']}/{item['threshold_s']} | {item['category_label']} | "
                f"{item['required_memory_mib']:g}/{item['current_free_memory_mib']:g} | "
                f"{item['degradation_target'] or '-'} |"
            )
    else:
        lines.append("| 无 | - | - | - | - | - | - |")

    lines.extend(["", "## 配置变更核对", ""])
    if report["config_change_summary"]:
        for impact in report["config_change_summary"]:
            lines.append(
                f"- `{impact['event_id']}` @ `{impact['time_s']}s`：范围设备 `{impact['device_id'] or 'ALL'}`，"
                f"模型 `{', '.join(impact['affected_model_versions'])}`；回收在途 `{impact['affected_active_request_count']}` 个、"
                f"释放 `{impact['released_memory_mib']:g} MiB`、回收队列 `{impact['reclaimed_queue_request_count']}` 个；"
                f"账面前后 `{impact['ledger_before_total_mib']:g} -> {impact['ledger_after_total_mib']:g}`，"
                f"核对 `{'一致' if impact['reconciled'] else '不一致'}`。"
            )
    else:
        lines.append("- 未发生配置变更。")

    lines.extend(
        [
            "",
            "## 非法请求受理清单",
            "",
            f"共 {intake['intake_issue_count']} 条字段问题，错误码分布：`{intake['error_code_counts']}`。",
            "",
        ]
    )
    if intake["intake_rejections"]:
        lines.extend(["| 行号 | 请求 ID | 错误码 | 字段路径 | 说明 |", "| ---: | --- | --- | --- | --- |"])
        for issue in intake["intake_rejections"]:
            lines.append(
                f"| {issue['line_number']} | `{issue['request_id'] or '-'}` | `{issue['error_code']}` | "
                f"`{issue['field_path']}` | {issue['message']} |"
            )
    else:
        lines.append("- 无非法请求。")

    lines.extend(["", "## 运维建议", ""])
    for recommendation in report["recommendations"]:
        lines.append(f"- **{recommendation['topic']}**：{recommendation['action']}")
    lines.append("")
    return "\n".join(lines)


def write_all(result: RunResult, output_dir: str | Path) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    intake = build_intake_report(result)
    occupancy = build_occupancy_curves(result)
    capacity = build_capacity_report(result, occupancy)
    markdown = render_capacity_markdown(capacity, intake, occupancy)

    paths = {
        "request_validation_report": out / "request_validation_report.json",
        "intake_rejections": out / "intake_rejections.jsonl",
        "adjudication_decisions": out / "adjudication_decisions.jsonl",
        "ledger": out / "ledger.jsonl",
        "queue_wait_trace": out / "queue_wait_trace.jsonl",
        "queue_snapshots": out / "queue_snapshots.json",
        "config_impacts": out / "config_change_impacts.json",
        "occupancy_curves": out / "occupancy_curves.json",
        "capacity_report_json": out / "capacity_report.json",
        "capacity_report_md": out / "capacity_report.md",
        "adjudication_trace": out / "adjudication_trace.json",
        "run_summary": out / "run_summary.json",
    }

    write_json(paths["request_validation_report"], intake)
    write_jsonl(paths["intake_rejections"], [issue.to_dict() for issue in result.scenario.intake_issues])
    write_jsonl(paths["adjudication_decisions"], result.request_results)
    write_jsonl(paths["ledger"], result.trace["ledger"])
    write_jsonl(paths["queue_wait_trace"], result.trace["queue_wait_events"])
    write_json(
        paths["queue_snapshots"],
        [{"time_s": tick["time_s"], "queue_snapshot": tick["queue_snapshot"]} for tick in result.trace["ticks"]],
    )
    write_json(paths["config_impacts"], result.trace["config_impacts"])
    write_json(paths["occupancy_curves"], occupancy)
    write_json(paths["capacity_report_json"], capacity)
    write_json(paths["adjudication_trace"], result.trace)
    summary = {
        "seed": result.scenario.config.get("seed"),
        "scenario_dir": str(result.scenario.scenario_dir),
        "output_dir": str(out),
        "counts": capacity["counts"],
        "peak": capacity["capacity_peak"],
        "ledger_invariant_holds": occupancy["conservation"]["ledger_invariant_holds"],
        "replay_check": None,
        "files": {key: str(path.name) for key, path in paths.items()},
    }
    write_json(paths["run_summary"], summary)
    paths["capacity_report_md"].write_text(markdown, encoding="utf-8")
    return paths
