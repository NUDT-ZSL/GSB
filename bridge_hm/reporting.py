"""Serialize accounting tables and human-readable diagnostic views."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .config import SENSOR_TYPES
from .generator import canonical_json


def write_json(path: Path, value: Any) -> None:
    path.write_text(canonical_json(value), encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            flat: dict[str, Any] = {}
            for key in fieldnames:
                value = row.get(key, "")
                if isinstance(value, (dict, list)):
                    flat[key] = json.dumps(value, ensure_ascii=False, sort_keys=True)
                elif isinstance(value, bool):
                    flat[key] = "true" if value else "false"
                elif value is None:
                    flat[key] = ""
                else:
                    flat[key] = value
            writer.writerow(flat)


def bias_table_rows(
    estimates: list[dict[str, Any]], ground_truth: dict[str, Any] | None
) -> list[dict[str, Any]]:
    clock_truth = (ground_truth or {}).get("clock_truth", {})
    rows = []
    for estimate in estimates:
        row = dict(estimate)
        truth = clock_truth.get(estimate["device_id"], {})
        truth_bias = truth.get("bias_ms")
        row["truth_bias_ms"] = truth_bias
        if truth_bias is not None:
            row["estimate_error_ms"] = int(estimate["point_bias_ms"]) - int(truth_bias)
            row["truth_in_interval"] = (
                int(estimate["interval_low_ms"])
                <= int(truth_bias)
                <= int(estimate["interval_high_ms"])
            )
        else:
            row["estimate_error_ms"] = None
            row["truth_in_interval"] = None
        rows.append(row)
    return rows


def normalized_csv_rows(mapped_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for event in mapped_events:
        payload = event.get("payload", {})
        rows.append(
            {
                "event_id": event["event_id"],
                "device_id": event["device_id"],
                "sensor_type": event["sensor_type"],
                "sensor_type_zh": event["sensor_type_zh"],
                "canonical_rank": event["canonical_rank"],
                "arrival_seq": event["arrival_seq"],
                "sequence_status": event["sequence_status"],
                "duplicate_timestamp": event["duplicate_timestamp"],
                "duplicate_group_size": event["duplicate_group_size"],
                "timestamp_regression": event["timestamp_regression"],
                "regression_against_event_id": event.get("regression_against_event_id"),
                "raw_timestamp_ms": event["device_timestamp_ms"],
                "payload_value": payload.get("value"),
                "payload_unit": payload.get("unit"),
                "rtt_ms": event.get("rtt_ms"),
                "anchor_id": event.get("anchor_id"),
                "bias_estimate_id": event["bias_estimate_id"],
                "bias_point_ms": event["bias_point_ms"],
                "bias_uncertainty_ms": event["bias_uncertainty_ms"],
                "confidence": event["confidence"],
                "bias_source": event["bias_source"],
                "mapped_time_ms": event["mapped_time_ms"],
                "time_low_ms": event["time_low_ms"],
                "time_high_ms": event["time_high_ms"],
                "coverage_window_id": event.get("coverage_window_id"),
                "point_relation": event.get("point_relation"),
                "boundary_window_ids": ";".join(event.get("boundary_window_ids", [])),
                "interval_crossing_window_ids": ";".join(
                    event.get("interval_crossing_window_ids", [])
                ),
            }
        )
    return rows


def coverage_csv_rows(coverage: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for row in coverage:
        rows.append(
            {
                "window_id": row["window_id"],
                "start_ms": row["start_ms"],
                "end_ms": row["end_ms"],
                "duration_ms": row["duration_ms"],
                "covered_event_count": row["covered_event_count"],
                "strain_count": row["type_counts"]["strain"],
                "displacement_count": row["type_counts"]["displacement"],
                "vibration_count": row["type_counts"]["vibration"],
                "device_counts": json.dumps(row["device_counts"], ensure_ascii=False, sort_keys=True),
                "high_confidence_covered_count": row["high_confidence_covered_count"],
                "low_confidence_covered_count": row["low_confidence_covered_count"],
                "boundary_event_count": row["boundary_event_count"],
                "interval_crossing_event_count": row["interval_crossing_event_count"],
                "covered_event_ids": ";".join(row["covered_event_ids"]),
                "boundary_event_ids": ";".join(row["boundary_event_ids"]),
                "interval_crossing_event_ids": ";".join(
                    row["interval_crossing_event_ids"]
                ),
            }
        )
    return rows


def verdict_csv_rows(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for verdict in verdicts:
        rows.append(
            {
                "decision_id": verdict["decision_id"],
                "replica_group": verdict["replica_group"],
                "action": verdict["action"],
                "decision_time_ms": verdict["decision_time_ms"],
                "window_id": verdict["window_id"],
                "window_start_ms": verdict.get("window_start_ms"),
                "window_end_ms": verdict.get("window_end_ms"),
                "decision_on_window_boundary": verdict["decision_on_window_boundary"],
                "ruling": verdict["ruling"],
                "ruling_zh": verdict["ruling_zh"],
                "trigger_event_count": verdict["trigger_event_count"],
                "strain_trigger_count": verdict["type_composition"].get("strain", 0),
                "displacement_trigger_count": verdict["type_composition"].get(
                    "displacement", 0
                ),
                "vibration_trigger_count": verdict["type_composition"].get("vibration", 0),
                "device_composition": json.dumps(
                    verdict["device_composition"], ensure_ascii=False, sort_keys=True
                ),
                "trigger_event_ids": ";".join(verdict["trigger_event_ids"]),
                "candidate_event_ids": ";".join(verdict["candidate_event_ids"]),
                "bias_estimate_sources": json.dumps(
                    verdict["bias_estimate_sources"], ensure_ascii=False, sort_keys=True
                ),
                "rationale": verdict["rationale"],
            }
        )
    return rows


def uncovered_csv_rows(uncovered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "event_id": item["event_id"],
            "device_id": item["device_id"],
            "sensor_type": item["sensor_type"],
            "sensor_type_zh": item["sensor_type_zh"],
            "arrival_seq": item["arrival_seq"],
            "raw_timestamp_ms": item["raw_timestamp_ms"],
            "mapped_time_ms": item["mapped_time_ms"],
            "time_low_ms": item["time_low_ms"],
            "time_high_ms": item["time_high_ms"],
            "confidence": item["confidence"],
            "reason_code": item["reason_code"],
            "reason_zh": item["reason_zh"],
            "coverage_window_id": item["coverage_window_id"],
            "boundary_window_ids": ";".join(item["boundary_window_ids"]),
            "interval_crossing_window_ids": ";".join(
                item["interval_crossing_window_ids"]
            ),
            "interval_overlap_window_ids": ";".join(
                item["interval_overlap_window_ids"]
            ),
            "bias_estimate_id": item["bias_estimate_id"],
            "bias_point_ms": item["bias_point_ms"],
            "bias_uncertainty_ms": item["bias_uncertainty_ms"],
            "bias_source": item["bias_source"],
            "detail": item["detail"],
        }
        for item in uncovered
    ]


def anomaly_csv_rows(anomalies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list(anomalies)


def build_device_sequences(mapped_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sequences: dict[str, dict[str, Any]] = {}
    for event in sorted(
        mapped_events,
        key=lambda item: (
            item["device_id"],
            item["canonical_rank"],
            item["event_id"],
        ),
    ):
        sequence = sequences.setdefault(
            event["device_id"],
            {
                "device_id": event["device_id"],
                "sensor_type": event["sensor_type"],
                "sensor_type_zh": event["sensor_type_zh"],
                "sequence_length": 0,
                "ordered_event_ids": [],
                "raw_timestamp_sequence_ms": [],
                "duplicate_event_ids": [],
                "regression_event_ids": [],
            },
        )
        sequence["sequence_length"] += 1
        sequence["ordered_event_ids"].append(event["event_id"])
        sequence["raw_timestamp_sequence_ms"].append(event["device_timestamp_ms"])
        if event["duplicate_timestamp"]:
            sequence["duplicate_event_ids"].append(event["event_id"])
        if event["timestamp_regression"]:
            sequence["regression_event_ids"].append(event["event_id"])
    return [sequences[device_id] for device_id in sorted(sequences)]


def _event_detail(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event["event_id"],
        "device_id": event["device_id"],
        "sensor_type": event["sensor_type"],
        "sensor_type_zh": event["sensor_type_zh"],
        "arrival_seq": event["arrival_seq"],
        "raw_timestamp_ms": event["device_timestamp_ms"],
        "mapped_time_ms": event["mapped_time_ms"],
        "time_low_ms": event["time_low_ms"],
        "time_high_ms": event["time_high_ms"],
        "confidence": event["confidence"],
        "bias_estimate_id": event["bias_estimate_id"],
        "bias_point_ms": event["bias_point_ms"],
        "bias_uncertainty_ms": event["bias_uncertainty_ms"],
        "bias_source": event["bias_source"],
        "point_relation": event.get("point_relation"),
        "sequence_status": event["sequence_status"],
    }


def build_diagnostic_views(
    dataset: dict[str, Any],
    analysis: dict[str, Any],
    revision: dict[str, Any] | None,
) -> dict[str, Any]:
    estimate_by_id = {item["bias_estimate_id"]: item for item in analysis["estimates"]}
    uncovered_by_event = {item["event_id"]: item for item in analysis["uncovered"]}
    verdict_by_window: dict[str, list[dict[str, Any]]] = {}
    for verdict in analysis["verdicts"]:
        if verdict["window_id"]:
            verdict_by_window.setdefault(verdict["window_id"], []).append(verdict)

    window_views = []
    for coverage in analysis["coverage"]:
        window_id = coverage["window_id"]
        related_event_ids = {event["event_id"] for event in coverage["covered_events"]}
        related_event_ids.update(event["event_id"] for event in coverage["boundary_events"])
        related_event_ids.update(event["event_id"] for event in coverage["crossing_events"])
        excluded = [
            uncovered_by_event[event_id]
            for event_id in sorted(uncovered_by_event)
            if event_id in related_event_ids
            or window_id in uncovered_by_event[event_id].get("boundary_window_ids", [])
            or window_id
            in uncovered_by_event[event_id].get("interval_crossing_window_ids", [])
            or window_id
            in uncovered_by_event[event_id].get("interval_overlap_window_ids", [])
        ]
        used_device_ids = {
            event["device_id"]
            for event in coverage["covered_events"]
            + coverage["boundary_events"]
            + coverage["crossing_events"]
        }
        bias_entries = [
            dict(estimate_by_id[f"BIAS-{device_id}"])
            for device_id in sorted(used_device_ids)
            if f"BIAS-{device_id}" in estimate_by_id
        ]
        window_views.append(
            {
                "window_id": window_id,
                "start_ms": coverage["start_ms"],
                "end_ms": coverage["end_ms"],
                "coverage_summary": {
                    key: coverage[key]
                    for key in (
                        "covered_event_count",
                        "type_counts",
                        "device_counts",
                        "high_confidence_covered_count",
                        "low_confidence_covered_count",
                        "boundary_event_count",
                        "interval_crossing_event_count",
                    )
                },
                "event_details": [_event_detail(event) for event in coverage["covered_events"]],
                "boundary_event_details": [
                    _event_detail(event) for event in coverage["boundary_events"]
                ],
                "excluded_events": excluded,
                "decision_verdicts": [
                    {
                        "decision_id": verdict["decision_id"],
                        "ruling": verdict["ruling"],
                        "ruling_zh": verdict["ruling_zh"],
                        "trigger_event_count": verdict["trigger_event_count"],
                        "type_composition": verdict["type_composition"],
                        "device_composition": verdict["device_composition"],
                        "rationale": verdict["rationale"],
                        "bias_estimate_sources": verdict["bias_estimate_sources"],
                    }
                    for verdict in verdict_by_window.get(window_id, [])
                ],
                "bias_estimate_entries": bias_entries,
            }
        )

    event_by_id = {event["event_id"]: event for event in analysis["mapped_events"]}
    decision_views = []
    for verdict in analysis["verdicts"]:
        evidence_details = [
            _event_detail(event_by_id[event_id])
            for event_id in verdict["trigger_event_ids"]
            if event_id in event_by_id
        ]
        candidate_details = [
            _event_detail(event_by_id[event_id])
            for event_id in verdict["candidate_event_ids"]
            if event_id in event_by_id
        ]
        decision_views.append(
            {
                "decision_id": verdict["decision_id"],
                "replica_group": verdict["replica_group"],
                "action": verdict["action"],
                "decision_time_ms": verdict["decision_time_ms"],
                "window_id": verdict["window_id"],
                "ruling": verdict["ruling"],
                "ruling_zh": verdict["ruling_zh"],
                "rationale": verdict["rationale"],
                "trigger_count": verdict["trigger_event_count"],
                "type_composition": verdict["type_composition"],
                "device_composition": verdict["device_composition"],
                "evidence_events": evidence_details,
                "candidate_events": candidate_details,
                "bias_estimate_sources": verdict["bias_estimate_sources"],
            }
        )

    return {
        "generator_seed": dataset["seed"],
        "time_base": dataset["params"]["time_base"],
        "policy": dataset["params"]["ruling_policy"],
        "boundary_policy": dataset["params"]["boundary_policy"],
        "window_views": window_views,
        "decision_views": decision_views,
        "revision_view": revision,
    }


def _markdown_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        rendered = []
        for value in row:
            text = "" if value is None else str(value)
            text = text.replace("|", "\\|").replace("\n", " ")
            rendered.append(text)
        lines.append("| " + " | ".join(rendered) + " |")
    return "\n".join(lines)


def render_diagnostic_markdown(view: dict[str, Any]) -> str:
    lines = [
        "# 桥梁健康监测覆盖裁决诊断视图",
        "",
        f"- 固定种子：`{view['generator_seed']}`",
        f"- 统一时间基：`{view['time_base']}`",
        f"- 边界策略：`{view['boundary_policy']}`",
        "",
        "## 逐稳定窗口账目",
        "",
    ]
    for window in view["window_views"]:
        summary = window["coverage_summary"]
        type_counts = summary["type_counts"]
        lines.extend(
            [
                f"### {window['window_id']} `{window['start_ms']}`–`{window['end_ms']}`",
                "",
                (
                    f"严格内部覆盖 `{summary['covered_event_count']}`；"
                    f"应变 `{type_counts['strain']}`、位移 `{type_counts['displacement']}`、"
                    f"振动 `{type_counts['vibration']}`；"
                    f"高置信 `{summary['high_confidence_covered_count']}`、"
                    f"低置信 `{summary['low_confidence_covered_count']}`；"
                    f"边界事件 `{summary['boundary_event_count']}`、"
                    f"区间跨窗 `{summary['interval_crossing_event_count']}`。"
                ),
                "",
            ]
        )
        event_rows = [
            [
                event["event_id"],
                event["device_id"],
                event["sensor_type_zh"],
                event["raw_timestamp_ms"],
                event["mapped_time_ms"],
                f"{event['time_low_ms']}~{event['time_high_ms']}",
                event["confidence"],
                event["sequence_status"],
            ]
            for event in window["event_details"]
        ]
        lines.append(
            _markdown_table(
                ["事件", "设备", "类型", "原始戳", "统一时刻", "时刻区间", "置信度", "序列状态"],
                event_rows or [["（无严格内部事件）", "", "", "", "", "", "", ""]],
            )
        )
        lines.append("")
        excluded_rows = [
            [
                item["event_id"],
                item["device_id"],
                item["sensor_type_zh"],
                item["mapped_time_ms"],
                item["reason_zh"],
                ";".join(item["boundary_window_ids"]),
                ";".join(item["interval_crossing_window_ids"]),
                item["confidence"],
            ]
            for item in window["excluded_events"]
        ]
        if excluded_rows:
            lines.extend(
                [
                    "**被排除或待复核事件**",
                    "",
                    _markdown_table(
                        ["事件", "设备", "类型", "映射时刻", "原因", "边界窗口", "跨窗窗口", "置信度"],
                        excluded_rows,
                    ),
                    "",
                ]
            )
        verdict_lines = []
        for verdict in window["decision_verdicts"]:
            verdict_lines.append(
                f"- `{verdict['decision_id']}` → **{verdict['ruling_zh']}** "
                f"({verdict['ruling']})，触发计数 {verdict['trigger_event_count']}；{verdict['rationale']}"
            )
        if verdict_lines:
            lines.extend(["**窗口内决策裁决**", ""] + verdict_lines + [""])
        bias_rows = [
            [
                entry["device_id"],
                entry["point_bias_ms"],
                f"{entry['interval_low_ms']}~{entry['interval_high_ms']}",
                entry["confidence"],
                entry["source"],
                ";".join(entry.get("confidence_reasons", [])),
            ]
            for entry in window["bias_estimate_entries"]
        ]
        if bias_rows:
            lines.extend(
                [
                    "**裁决依赖的偏差估计表项**",
                    "",
                    _markdown_table(
                        ["设备", "偏差估计 ms", "不确定区间 ms", "置信度", "来源", "分级原因"],
                        bias_rows,
                    ),
                    "",
                ]
            )

    lines.extend(["## 逐伸缩决策诊断", ""])
    for decision in view["decision_views"]:
        composition = decision["type_composition"]
        lines.extend(
            [
                f"### {decision['decision_id']} {decision['action']} / {decision['replica_group']}",
                "",
                f"- 决策时刻：`{decision['decision_time_ms']}`；所在窗口：`{decision['window_id']}`",
                f"- 裁决：**{decision['ruling_zh']}** (`{decision['ruling']}`)",
                f"- 触发事件：`{decision['trigger_count']}`；构成：应变 {composition['strain']}、"
                f"位移 {composition['displacement']}、振动 {composition['vibration']}",
                f"- 设备构成：`{json.dumps(decision['device_composition'], ensure_ascii=False, sort_keys=True)}`",
                f"- 说明：{decision['rationale']}",
                "",
            ]
        )
        evidence_rows = [
            [
                event["event_id"],
                event["device_id"],
                event["sensor_type_zh"],
                event["mapped_time_ms"],
                f"{event['time_low_ms']}~{event['time_high_ms']}",
                event["confidence"],
                event["bias_estimate_id"],
            ]
            for event in decision["evidence_events"]
        ]
        candidate_rows = [
            [
                event["event_id"],
                event["device_id"],
                event["sensor_type_zh"],
                event["mapped_time_ms"],
                f"{event['time_low_ms']}~{event['time_high_ms']}",
                event["confidence"],
            ]
            for event in decision["candidate_events"]
        ]
        if evidence_rows:
            lines.extend(
                [
                    "触发证据明细：",
                    "",
                    _markdown_table(
                        ["事件", "设备", "类型", "统一时刻", "时刻区间", "置信度", "偏差项"],
                        evidence_rows,
                    ),
                    "",
                ]
            )
        if candidate_rows:
            lines.extend(
                [
                    "边界/不确定候选：",
                    "",
                    _markdown_table(
                        ["事件", "设备", "类型", "统一时刻", "时刻区间", "置信度"],
                        candidate_rows,
                    ),
                    "",
                ]
            )
        source_rows = [
            [
                source["device_id"],
                source["bias_estimate_id"],
                source["point_bias_ms"],
                f"±{source['uncertainty_half_width_ms']}",
                source["confidence"],
                source["source"],
            ]
            for source in decision["bias_estimate_sources"]
        ]
        if source_rows:
            lines.extend(
                [
                    "依赖偏差表项：",
                    "",
                    _markdown_table(
                        ["设备", "偏差项", "偏差 ms", "不确定半宽", "置信度", "来源"],
                        source_rows,
                    ),
                    "",
                ]
            )

    revision = view.get("revision_view")
    if revision:
        comparison = revision["baseline_vs_revised"]
        lines.extend(
            [
                "## 时钟偏差修订与局部重算",
                "",
                f"- 修订设备：`{revision['device_id']}`；偏差："
                f"`{revision['baseline_bias_ms']}` → `{revision['revised_bias_ms']}` ms",
                f"- 重算窗口：`{', '.join(revision['recomputed_window_ids'])}`",
                f"- 受影响决策：`{', '.join(revision['affected_decision_ids'])}`",
                f"- 局部与全量重算一致：`{revision['local_vs_full']['consistent']}`",
                f"- 首个分歧窗口：`{comparison['first_divergent_window']}`；"
                f"覆盖计数 {comparison['first_covered_count_baseline']} → "
                f"{comparison['first_covered_count_revised']}，增量 "
                f"`{comparison['first_covered_count_delta']:+d}`",
                "",
                _markdown_table(
                    ["决策", "窗口", "基线裁决", "修订后局部裁决", "修订后全量裁决", "裁决是否变化"],
                    [
                        [
                            item["decision_id"],
                            item["window_id"],
                            item["baseline_ruling"],
                            item["local_revised_ruling"],
                            item["full_revised_ruling"],
                            item["ruling_changed_by_revision"],
                        ]
                        for item in revision["affected_decisions"]
                    ],
                ),
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def write_all_outputs(
    dataset: dict[str, Any],
    analysis: dict[str, Any],
    output_dir: str | Path,
    revision: dict[str, Any] | None = None,
) -> dict[str, str]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    bias_rows = bias_table_rows(analysis["estimates"], dataset.get("ground_truth"))
    write_json(out / "clock_bias_estimates.json", bias_rows)
    write_csv(
        out / "clock_bias_estimates.csv",
        bias_rows,
        [
            "device_id",
            "bias_estimate_id",
            "anchor_count",
            "point_bias_ms",
            "median_offset_ms",
            "uncertainty_half_width_ms",
            "interval_low_ms",
            "interval_high_ms",
            "confidence",
            "confidence_reasons",
            "median_rtt_ms",
            "p90_rtt_ms",
            "max_rtt_ms",
            "offset_iqr_ms",
            "offset_mad_ms",
            "truth_bias_ms",
            "estimate_error_ms",
            "truth_in_interval",
            "estimator",
            "source",
        ],
    )
    written["clock_bias_estimates"] = str(out / "clock_bias_estimates.csv")

    write_json(out / "normalized_events.json", analysis["mapped_events"])
    write_csv(
        out / "normalized_events.csv",
        normalized_csv_rows(analysis["mapped_events"]),
        [
            "event_id", "device_id", "sensor_type", "sensor_type_zh", "canonical_rank",
            "arrival_seq", "sequence_status", "duplicate_timestamp",
            "duplicate_group_size", "timestamp_regression",
            "regression_against_event_id", "raw_timestamp_ms", "payload_value",
            "payload_unit", "rtt_ms", "anchor_id", "bias_estimate_id", "bias_point_ms",
            "bias_uncertainty_ms", "confidence", "bias_source", "mapped_time_ms",
            "time_low_ms", "time_high_ms", "coverage_window_id", "point_relation",
            "boundary_window_ids", "interval_crossing_window_ids",
        ],
    )
    written["normalized_events"] = str(out / "normalized_events.csv")

    write_json(out / "anomaly_list.json", analysis["anomalies"])
    write_csv(
        out / "anomaly_list.csv",
        anomaly_csv_rows(analysis["anomalies"]),
        [
            "anomaly_id", "anomaly_type", "severity", "event_id", "device_id",
            "arrival_seq", "raw_timestamp_ms", "related_event_ids", "detail", "action",
        ],
    )
    written["anomaly_list"] = str(out / "anomaly_list.csv")

    device_sequences = build_device_sequences(analysis["mapped_events"])
    write_json(out / "device_sequences.json", device_sequences)
    written["device_sequences"] = str(out / "device_sequences.json")

    write_json(out / "window_coverage.json", analysis["coverage"])
    write_csv(
        out / "window_coverage.csv",
        coverage_csv_rows(analysis["coverage"]),
        [
            "window_id", "start_ms", "end_ms", "duration_ms", "covered_event_count",
            "strain_count", "displacement_count", "vibration_count", "device_counts",
            "high_confidence_covered_count", "low_confidence_covered_count",
            "boundary_event_count", "interval_crossing_event_count", "covered_event_ids",
            "boundary_event_ids", "interval_crossing_event_ids",
        ],
    )
    written["window_coverage"] = str(out / "window_coverage.csv")

    write_json(out / "decision_verdicts.json", analysis["verdicts"])
    write_csv(
        out / "decision_verdicts.csv",
        verdict_csv_rows(analysis["verdicts"]),
        [
            "decision_id", "replica_group", "action", "decision_time_ms", "window_id",
            "window_start_ms", "window_end_ms", "decision_on_window_boundary", "ruling",
            "ruling_zh", "trigger_event_count", "strain_trigger_count",
            "displacement_trigger_count", "vibration_trigger_count", "device_composition",
            "trigger_event_ids", "candidate_event_ids", "bias_estimate_sources",
            "rationale",
        ],
    )
    written["decision_verdicts"] = str(out / "decision_verdicts.csv")

    write_json(out / "uncovered_events.json", analysis["uncovered"])
    write_csv(
        out / "uncovered_events.csv",
        uncovered_csv_rows(analysis["uncovered"]),
        [
            "event_id", "device_id", "sensor_type", "sensor_type_zh", "arrival_seq",
            "raw_timestamp_ms", "mapped_time_ms", "time_low_ms", "time_high_ms",
            "confidence", "reason_code", "reason_zh", "coverage_window_id",
            "boundary_window_ids", "interval_crossing_window_ids",
            "interval_overlap_window_ids", "bias_estimate_id", "bias_point_ms",
            "bias_uncertainty_ms", "bias_source", "detail",
        ],
    )
    written["uncovered_events"] = str(out / "uncovered_events.csv")

    diagnostic = build_diagnostic_views(dataset, analysis, revision)
    write_json(out / "diagnostic_views.json", diagnostic)
    (out / "diagnostic_views.md").write_text(
        render_diagnostic_markdown(diagnostic), encoding="utf-8"
    )
    written["diagnostic_views"] = str(out / "diagnostic_views.md")

    if revision is not None:
        write_json(out / "revision_recompute.json", revision)
        comparison_rows = []
        baseline_by_id = {row["window_id"]: row for row in analysis["coverage"]}
        full_revised_by_id = {
            row["window_id"]: row for row in revision.get("full_revised_windows", [])
        }
        for revised_row in revision["recomputed_windows"]:
            baseline_row = baseline_by_id[revised_row["window_id"]]
            full_row = full_revised_by_id.get(revised_row["window_id"], revised_row)
            comparison_rows.append(
                {
                    "window_id": revised_row["window_id"],
                    "baseline_covered_event_count": baseline_row["covered_event_count"],
                    "local_revised_covered_event_count": revised_row["covered_event_count"],
                    "full_revised_covered_event_count": full_row["covered_event_count"],
                    "baseline_boundary_event_count": baseline_row["boundary_event_count"],
                    "revised_boundary_event_count": revised_row["boundary_event_count"],
                    "delta_covered_vs_baseline": revised_row["covered_event_count"]
                    - baseline_row["covered_event_count"],
                    "local_full_match": revision["local_vs_full"]["consistent"],
                    "first_divergent_window": revision["baseline_vs_revised"][
                        "first_divergent_window"
                    ]
                    == revised_row["window_id"],
                }
            )
        write_csv(
            out / "revision_window_comparison.csv",
            comparison_rows,
            [
                "window_id",
                "baseline_covered_event_count",
                "local_revised_covered_event_count",
                "full_revised_covered_event_count",
                "baseline_boundary_event_count",
                "revised_boundary_event_count",
                "delta_covered_vs_baseline",
                "local_full_match",
                "first_divergent_window",
            ],
        )
        write_csv(
            out / "revision_affected_decisions.csv",
            revision["affected_decisions"],
            [
                "decision_id",
                "replica_group",
                "action",
                "decision_time_ms",
                "window_id",
                "baseline_ruling",
                "local_revised_ruling",
                "full_revised_ruling",
                "ruling_changed_by_revision",
                "baseline_trigger_event_count",
                "revised_trigger_event_count",
                "revised_type_composition",
                "revised_device_composition",
                "revised_bias_sources",
                "revised_rationale",
            ],
        )
        written["revision_recompute"] = str(out / "revision_recompute.json")

    summary = {
        "seed": dataset["seed"],
        "counts": analysis["summary"],
        "output_files": sorted(path.name for path in out.iterdir() if path.is_file()),
    }
    write_json(out / "analysis_summary.json", summary)
    return written
