from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .analyzer import percentile_summary
from .service import NetworkService


def _coverage(records: list[dict[str, Any]], prefix: str) -> dict[str, Any]:
    values = [
        item
        for item in records
        if item["status"] == "accepted"
        and f"truth_{prefix}_us" in item
        and f"est_{prefix}_us" in item
    ]
    if not values:
        return {"covered": 0, "total": 0, "rate": 0.0}
    covered = sum(1 for item in values if item[f"{prefix}_ci_covered"])
    return {
        "covered": covered,
        "total": len(values),
        "rate": covered / len(values),
    }


def _unconverged_segments(rows: list[dict[str, Any]]) -> int:
    segments = 0
    previous = False
    for row in sorted(rows, key=lambda item: item["sequence_no"]):
        if row["status"] != "accepted":
            continue
        current = bool(row["unconverged"])
        if current and not previous:
            segments += 1
        previous = current
    return segments


def build_report(service: NetworkService) -> dict[str, Any]:
    estimates = service.storage.get_estimates(include_rejected=True)
    truth_by_message = {item.message_id: item for item in service.dataset.ground_truth}
    estimate_by_message = {item["message_id"]: item for item in estimates}
    structural_errors = service.storage.get_structural_errors()
    anomalies = service.storage.get_anomalies()

    comparison_records: list[dict[str, Any]] = []
    for estimate in estimates:
        truth = truth_by_message.get(estimate["message_id"])
        record: dict[str, Any] = {
            "terminal_id": estimate["terminal_id"],
            "message_id": estimate["message_id"],
            "sequence_no": estimate["sequence_no"],
            "platform_time_us": estimate["platform_time_us"],
            "status": estimate["status"],
            "reject_reason": estimate["reject_reason"],
            "est_bias_us": estimate["bias_est_us"],
            "est_one_way_us": estimate["one_way_est_us"],
            "one_way_ci95_low_us": estimate["one_way_ci95_low_us"],
            "one_way_ci95_high_us": estimate["one_way_ci95_high_us"],
            "jump_detected": estimate["jump_detected"],
            "jump_event_id": estimate["jump_event_id"],
            "unconverged": estimate["unconverged"],
        }
        if truth is not None:
            bias_ci_low = (
                estimate["bias_est_us"]
                - service.filter.config.confidence_z
                * math.sqrt(max(estimate["bias_var_us2"], 0.0))
            )
            bias_ci_high = (
                estimate["bias_est_us"]
                + service.filter.config.confidence_z
                * math.sqrt(max(estimate["bias_var_us2"], 0.0))
            )
            record.update(
                {
                    "truth_bias_us": truth.true_bias_us,
                    "truth_one_way_us": truth.true_one_way_us,
                    "truth_path_baseline_us": truth.path_baseline_us,
                    "truth_injected_outlier": truth.injected_outlier,
                    "truth_outlier_kind": truth.outlier_kind,
                    "truth_clock_event_id": truth.clock_event_id,
                    "truth_transient_kind": truth.transient_kind,
                    "bias_error_us": estimate["bias_est_us"] - truth.true_bias_us,
                    "one_way_error_us": estimate["one_way_est_us"] - truth.true_one_way_us,
                    "bias_ci_covered": bias_ci_low <= truth.true_bias_us <= bias_ci_high,
                    "one_way_ci_covered": (
                        estimate["one_way_ci95_low_us"]
                        <= truth.true_one_way_us
                        <= estimate["one_way_ci95_high_us"]
                    ),
                }
            )
        comparison_records.append(record)

    terminal_reports: list[dict[str, Any]] = []
    for terminal_id in service.storage.get_terminal_ids():
        rows = [
            item
            for item in comparison_records
            if item["terminal_id"] == terminal_id
        ]
        accepted = [item for item in rows if item["status"] == "accepted"]
        rejected = [item for item in rows if item["status"] == "rejected"]
        truth_rows = [item for item in accepted if "truth_bias_us" in item]
        bias_errors = [item["bias_error_us"] for item in truth_rows]
        delay_errors = [item["one_way_error_us"] for item in truth_rows]
        one_way_values = [item["est_one_way_us"] for item in accepted]
        terminal_reports.append(
            {
                "terminal_id": terminal_id,
                "measurement_count": len(rows),
                "accepted_count": len(accepted),
                "rejected_count": len(rejected),
                "structural_error_count": sum(
                    1
                    for item in structural_errors
                    if item["terminal_id"] == terminal_id
                ),
                "bias_mean_us": (
                    float(sum(item["est_bias_us"] for item in accepted) / len(accepted))
                    if accepted
                    else 0.0
                ),
                "bias_error_mean_us": (
                    float(sum(bias_errors) / len(bias_errors)) if bias_errors else 0.0
                ),
                "bias_error_rmse_us": (
                    float(math.sqrt(sum(value * value for value in bias_errors) / len(bias_errors)))
                    if bias_errors
                    else 0.0
                ),
                "bias_ci_coverage": _coverage(truth_rows, "bias"),
                "one_way_p50_us": percentile_summary(one_way_values)["p50"],
                "one_way_p95_us": percentile_summary(one_way_values)["p95"],
                "one_way_max_us": percentile_summary(one_way_values)["max"],
                "one_way_error_mean_us": (
                    float(sum(delay_errors) / len(delay_errors)) if delay_errors else 0.0
                ),
                "one_way_ci_coverage": _coverage(truth_rows, "one_way"),
                "jump_count": sum(1 for item in accepted if item["jump_detected"]),
                "unconverged_segment_count": _unconverged_segments(rows),
            }
        )

    truth_injected_ids = {
        item.message_id for item in service.dataset.ground_truth if item.injected_outlier
    }
    rejected_ids = {
        item["message_id"] for item in estimates if item["status"] == "rejected"
    }
    correctly_rejected = sorted(truth_injected_ids.intersection(rejected_ids))
    missed_outliers = sorted(truth_injected_ids.difference(rejected_ids))
    false_rejections = sorted(rejected_ids.difference(truth_injected_ids))

    truth_events = service.dataset.manifest.get("seed")
    raw_truth = json.loads(
        (Path(service.dataset.project_dir) / "ground_truth.json").read_text(encoding="utf-8")
    )
    event_truth = raw_truth.get("clock_jump_events", [])
    detections = [
        {
            "terminal_id": item["terminal_id"],
            "trigger_message_id": item["message_id"],
            "trigger_time_us": item["platform_time_us"],
            "innovation_bias_us": item["innovation_bias_us"],
            "window_statistic": item["window_statistic"],
            "threshold": item["jump_threshold"],
            "associated_event_id": item["jump_event_id"],
        }
        for item in estimates
        if item["jump_detected"]
    ]
    detected_event_ids = {
        item["associated_event_id"] for item in detections if item["associated_event_id"]
    }
    truth_event_ids = {item["event_id"] for item in event_truth}
    matched_jump_events = sorted(truth_event_ids.intersection(detected_event_ids))
    missed_jump_events = sorted(truth_event_ids.difference(detected_event_ids))
    false_jump_events = sorted(detected_event_ids.difference(truth_event_ids))

    link_reports: list[dict[str, Any]] = []
    link_metadata = {item["link_id"]: item for item in service.storage.get_links()}
    link_excess: dict[str, list[float]] = defaultdict(list)
    link_bias: dict[str, list[float]] = defaultdict(list)
    link_one_way: dict[str, list[float]] = defaultdict(list)
    link_unconverged_transitions: dict[str, int] = defaultdict(int)
    link_previous_unconverged: dict[tuple[str, str], bool] = {}
    link_sample_counts: dict[str, int] = defaultdict(int)
    for estimate in estimates:
        if estimate["status"] != "accepted":
            continue
        excess = max(
            0.0,
            float(estimate["one_way_observation_us"]) - float(estimate["path_base_us"]),
        )
        for link_id in estimate["route_link_ids"]:
            link_sample_counts[link_id] += 1
            link_excess[link_id].append(excess)
            link_bias[link_id].append(float(estimate["bias_est_us"]))
            link_one_way[link_id].append(float(estimate["one_way_est_us"]))
            key = (link_id, str(estimate["terminal_id"]))
            current_unconverged = bool(estimate["unconverged"])
            if current_unconverged and not link_previous_unconverged.get(key, False):
                link_unconverged_transitions[link_id] += 1
            link_previous_unconverged[key] = current_unconverged
    for link_id in sorted(link_metadata):
        values = link_excess.get(link_id, [])
        summary = percentile_summary(values)
        one_way_summary = percentile_summary(link_one_way.get(link_id, []))
        matched = [item for item in anomalies if item["link_id"] == link_id]
        link_reports.append(
            {
                "link_id": link_id,
                "kind": link_metadata[link_id]["kind"],
                "base_delay_us": link_metadata[link_id]["base_delay_us"],
                "sample_count": link_sample_counts.get(link_id, 0),
                "bias_mean_us": (
                    float(
                        sum(link_bias.get(link_id, []))
                        / len(link_bias.get(link_id, []))
                    )
                    if link_bias.get(link_id)
                    else 0.0
                ),
                "one_way_p50_us": one_way_summary["p50"],
                "one_way_p95_us": one_way_summary["p95"],
                "one_way_max_us": one_way_summary["max"],
                "excess_p50_us": summary["p50"],
                "excess_p95_us": summary["p95"],
                "excess_max_us": summary["max"],
                "anomaly_interval_count": len(matched),
                "anomaly_duration_us": sum(
                    item["end_us"] - item["start_us"] for item in matched
                ),
                "dominant_interval_count": sum(
                    1 for item in matched if item["dominant_link_id"] == link_id
                ),
                "unconverged_segment_count": link_unconverged_transitions.get(link_id, 0),
            }
        )

    truth_anomalies = service.dataset.ground_truth_anomalies
    truth_anomaly_comparison = []
    for truth in truth_anomalies:
        matches = [
            item
            for item in anomalies
            if item["link_id"] == truth.link_id
            and item["start_us"] <= truth.end_us
            and item["end_us"] >= truth.start_us
            and item["cause"] == "link_degradation"
        ]
        overlap_us = sum(
            max(0, min(item["end_us"], truth.end_us) - max(item["start_us"], truth.start_us))
            for item in matches
        )
        duration = max(1, truth.end_us - truth.start_us)
        truth_anomaly_comparison.append(
            {
                "link_id": truth.link_id,
                "truth_start_us": truth.start_us,
                "truth_end_us": truth.end_us,
                "truth_extra_delay_us": truth.extra_delay_us,
                "truth_cause": truth.cause,
                "detected": bool(matches),
                "overlap_ratio": min(1.0, overlap_us / duration),
                "detected_intervals": [
                    {
                        "start_us": item["start_us"],
                        "end_us": item["end_us"],
                        "mean_extra_us": item["mean_extra_us"],
                        "peak_extra_us": item["peak_extra_us"],
                        "dominant_link_id": item["dominant_link_id"],
                        "attribution_order": item["attribution_order"],
                    }
                    for item in matches
                ],
            }
        )

    all_truth_rows = [
        item for item in comparison_records if item["status"] == "accepted"
    ]
    coverage_json = {
        "bias": _coverage(all_truth_rows, "bias"),
        "one_way": _coverage(all_truth_rows, "one_way"),
    }
    report = {
        "schema_version": "1.0",
        "project": {
            "seed": truth_events,
            "fingerprint": service.dataset.fingerprint,
            "terminals": len(service.dataset.terminals),
            "links": len(service.dataset.topology.links),
            "events": len(service.dataset.events),
        },
        "counts": {
            "measurement_rows": len(estimates),
            "accepted": sum(1 for item in estimates if item["status"] == "accepted"),
            "rejected": sum(1 for item in estimates if item["status"] == "rejected"),
            "structural_errors": len(structural_errors),
            "detected_link_anomalies": len(anomalies),
        },
        "uncertainty_coverage": coverage_json,
        "outlier_rejection": {
            "truth_injected_count": len(truth_injected_ids),
            "correctly_rejected_count": len(correctly_rejected),
            "correctly_rejected_message_ids": correctly_rejected,
            "missed_message_ids": missed_outliers,
            "false_rejected_message_ids": false_rejections,
        },
        "clock_jump_detection": {
            "truth_event_ids": sorted(truth_event_ids),
            "detected_event_ids": sorted(detected_event_ids),
            "matched_event_ids": matched_jump_events,
            "missed_event_ids": missed_jump_events,
            "false_event_ids": false_jump_events,
            "detections": detections,
        },
        "terminal_reports": terminal_reports,
        "link_reports": link_reports,
        "detected_anomalies": anomalies,
        "truth_anomaly_comparison": truth_anomaly_comparison,
        "structural_errors": structural_errors,
        "truth_comparison": comparison_records,
    }
    return report


def report_to_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 机场地面保障网络估计验收报表",
        "",
        f"- 固定种子：`{report['project']['seed']}`",
        f"- 工程指纹：`{report['project']['fingerprint']}`",
        f"- 测量估计行：{report['counts']['measurement_rows']}",
        f"- 接受/拒绝：{report['counts']['accepted']} / {report['counts']['rejected']}",
        f"- 结构错误：{report['counts']['structural_errors']}",
        "",
        "## 不确定度覆盖",
        "",
        "| 状态量 | 覆盖数 | 总数 | 覆盖率 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, key in (("时钟偏差", "bias"), ("单向时延", "one_way")):
        coverage = report["uncertainty_coverage"][key]
        lines.append(
            f"| {name} | {coverage['covered']} | {coverage['total']} | {coverage['rate']:.4f} |"
        )
    lines.extend(
        [
            "",
            "## 异常测量剔除",
            "",
            f"- 真值异常：{report['outlier_rejection']['truth_injected_count']}",
            f"- 正确剔除：{report['outlier_rejection']['correctly_rejected_count']}",
            f"- 漏剔除：{', '.join(report['outlier_rejection']['missed_message_ids']) or '无'}",
            f"- 误剔除：{', '.join(report['outlier_rejection']['false_rejected_message_ids']) or '无'}",
            "",
            "## 终端汇总",
            "",
            "| 终端 | 样本 | 接受 | 拒绝 | 偏差均值(us) | 偏差RMSE(us) | 偏差覆盖率 | 时延P95(us) | 未收敛段 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in report["terminal_reports"]:
        lines.append(
            "| {terminal_id} | {measurement_count} | {accepted_count} | {rejected_count} | "
            "{bias_mean_us:.2f} | {bias_error_rmse_us:.2f} | {bias_rate:.4f} | "
            "{one_way_p95_us:.2f} | {unconverged_segment_count} |".format(
                bias_rate=item["bias_ci_coverage"]["rate"], **item
            )
        )
    lines.extend(
        [
            "",
            "## 链路汇总",
            "",
            "| 链路 | 类别 | 样本 | 偏差均值(us) | 时延P95(us) | 超额P95(us) | 未收敛段 | 异常区间 | 主导区间 |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in report["link_reports"]:
        lines.append(
            f"| {item['link_id']} | {item['kind']} | {item['sample_count']} | "
            f"{item['bias_mean_us']:.2f} | {item['one_way_p95_us']:.2f} | "
            f"{item['excess_p95_us']:.2f} | {item['unconverged_segment_count']} | "
            f"{item['anomaly_interval_count']} | {item['dominant_interval_count']} |"
        )
    lines.extend(
        [
            "",
            "## 异常链路时段",
            "",
            "| 排序 | 链路 | 起(us) | 止(us) | 均值超额(us) | 峰值超额(us) | 原因 | 归属顺序 |",
            "| ---: | --- | ---: | ---: | ---: | ---: | --- | --- |",
        ]
    )
    for item in report["detected_anomalies"]:
        order = " > ".join(
            f"{entry['link_id']}({entry['extra_us']:.0f})"
            for entry in item["attribution_order"]
        )
        lines.append(
            f"| {item['severity_rank']} | {item['link_id']} | {item['start_us']} | {item['end_us']} | "
            f"{item['mean_extra_us']:.2f} | {item['peak_extra_us']:.2f} | "
            f"{item['cause']} | {order} |"
        )
    lines.extend(
        [
            "",
            "## 时钟跳变判定",
            "",
            "| 终端 | 触发测量 | 触发时刻(us) | 新息(us) | 滑窗统计量 | 阈值 | 关联事件 |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for item in report["clock_jump_detection"]["detections"]:
        lines.append(
            f"| {item['terminal_id']} | {item['trigger_message_id']} | "
            f"{item['trigger_time_us']} | {item['innovation_bias_us']:.2f} | "
            f"{item['window_statistic']:.3f} | {item['threshold']:.1f} | "
            f"{item['associated_event_id'] or '-'} |"
        )
    lines.extend(
        [
            "",
            "## 真值异常链路对照",
            "",
            "| 真值链路 | 真值起止(us) | 注入超额(us) | 检出 | 时段重叠率 | 主导归因 |",
            "| --- | --- | ---: | --- | ---: | --- |",
        ]
    )
    for item in report["truth_anomaly_comparison"]:
        dominant = (
            item["detected_intervals"][0]["dominant_link_id"]
            if item["detected_intervals"]
            else "-"
        )
        lines.append(
            f"| {item['link_id']} | {item['truth_start_us']}..{item['truth_end_us']} | "
            f"{item['truth_extra_delay_us']:.1f} | {item['detected']} | "
            f"{item['overlap_ratio']:.3f} | {dominant} |"
        )
    return "\n".join(lines) + "\n"


def write_reports(service: NetworkService, output_dir: str | Path) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    report = build_report(service)
    json_path = root / "verification_report.json"
    markdown_path = root / "verification_report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(report_to_markdown(report), encoding="utf-8")
    return json_path, markdown_path
