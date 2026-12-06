"""Deterministic report persistence for planner review."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .compare import comparison_rows_for_csv
from .engine import SimulationBundle
from .model import Scenario, STATIC_TABLE, SCHEMA_VERSION
from .util import write_json, write_jsonl


OUTPUT_FILES = (
    "scenario.json",
    "load_findings.json",
    "load_errors.json",
    "load_warnings.json",
    "messages_by_station.json",
    "timeline.jsonl",
    "evictions.jsonl",
    "rejections.jsonl",
    "decoder_rejections.jsonl",
    "blocks.jsonl",
    "blocked_messages.json",
    "attribution.json",
    "config_comparison.json",
    "config_comparison.csv",
    "recommendations.json",
    "recommendations.csv",
    "summary.md",
)


def _jsonish(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(value)


def _write_csv(path: Path, rows: Iterable[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _jsonish(row.get(key, "")) for key in fieldnames})


def build_messages_by_station(
    scenario: Scenario,
    bundle: SimulationBundle,
) -> list[dict[str, Any]]:
    stations: list[dict[str, Any]] = []
    for station_code in scenario.station_codes:
        messages = [
            message for message in scenario.messages if message.station_code == station_code
        ]
        timeline_by_id = {
            item["message_id"]: item
            for item in bundle.timeline
            if item["station_code"] == station_code
        }
        summary = next(
            (
                item
                for item in bundle.station_summaries
                if item["station_code"] == station_code
            ),
            {},
        )
        station_messages: list[dict[str, Any]] = []
        for message in messages:
            timeline = timeline_by_id[message.message_id]
            station_messages.append(
                {
                    "message_id": message.message_id,
                    "message_index": message.raw_index,
                    "station_message_index": timeline["station_message_index"],
                    "station_code": message.station_code,
                    "train_id": message.train_id,
                    "job_type": message.job_type,
                    "payload_kind": message.payload_kind,
                    "event_time": message.event_time,
                    "received_at": message.received_at,
                    "latency_seconds": timeline["latency_seconds"],
                    "late": timeline["late"],
                    "blocked": timeline["blocked"],
                    "blocked_field_count": timeline["blocked_field_count"],
                    "blocked_field_names": [
                        item["field_name"] for item in timeline["blocked_fields"]
                    ],
                    "generator_tags": list(message.generator_tags),
                    "capacity_declaration": message.capacity.as_dict(),
                    "header_fields": [
                        {
                            "header_index": field.raw_index,
                            "field_path": field.path,
                            "name": field.name,
                            "value": field.value,
                        }
                        for field in message.header_fields
                    ],
                    "payload": message.payload,
                }
            )
        stations.append(
            {
                "station_code": station_code,
                "config": scenario.config_for_station(station_code).as_dict(),
                "message_count": len(station_messages),
                "messages": station_messages,
                "summary": summary,
            }
        )
    return stations


def build_blocked_messages(bundle: SimulationBundle) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for record in bundle.timeline:
        if not record["blocked"]:
            continue
        result.append(
            {
                "message_id": record["message_id"],
                "message_index": record["message_index"],
                "station_message_index": record["station_message_index"],
                "station_code": record["station_code"],
                "train_id": record["train_id"],
                "job_type": record["job_type"],
                "payload_kind": record["payload_kind"],
                "blocked_field_count": record["blocked_field_count"],
                "blocked_fields": record["blocked_fields"],
                "encoder_table": record["encoder_table"],
                "decoder_table": record["decoder_table"],
            }
        )
    return result


def _summary_markdown(
    scenario: Scenario,
    bundle: SimulationBundle,
    attribution: dict[str, Any],
    comparison: dict[str, Any],
) -> str:
    lines: list[str] = []
    lines.append("# 交换站场头部动态表离线分析")
    lines.append("")
    lines.append(f"- 场景指纹: `{scenario.fingerprint}`")
    lines.append(f"- 固定种子: `{scenario.seed}`")
    lines.append(f"- 消息数: `{len(scenario.messages)}`")
    lines.append(f"- 站场数: `{len(scenario.station_codes)}`")
    lines.append(f"- 校验错误/警告: `{len(scenario.errors)}` / `{len(scenario.warnings)}`")
    lines.append(
        f"- 阻塞消息/字段: `{bundle.global_stats['blocked_message_count']}` / "
        f"`{bundle.global_stats['blocked_field_count']}`"
    )
    lines.append(
        f"- 编码端/解码端逐出: `{bundle.global_stats['encoder_eviction_count']}` / "
        f"`{bundle.global_stats['decoder_eviction_count']}`"
    )
    lines.append("")
    lines.append("## 站场汇总")
    lines.append("")
    lines.append(
        "| 站场 | 消息 | 阻塞消息 | 阻塞字段 | 迟到 | 编码逐出 | 解码逐出 | "
        "解码峰值/容量 | 策略 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for summary in bundle.station_summaries:
        config = summary["config"]
        lines.append(
            f"| {summary['station_code']} | {summary['message_count']} | "
            f"{summary['blocked_message_count']} | {summary['blocked_field_count']} | "
            f"{summary['late_message_count']} | {summary['encoder_eviction_count']} | "
            f"{summary['decoder_eviction_count']} | "
            f"{summary['decoder_peak_used_bytes']}/{config['decoder_dynamic_table_capacity']} | "
            f"{config['insertion_policy']} |"
        )
    lines.append("")
    lines.append("## 阻塞根因")
    lines.append("")
    lines.append("| 根因类别 | 次数 | 说明 |")
    lines.append("|---|---:|---|")
    category_notes = {
        "insertion_pressure": "新插入的长尾字段挤出热点字段后再被引用",
        "capacity_shortage": "声明容量不足以保留热点集合或条目大于容量",
        "state_desynchronization": "相对索引越界或索引指向不同条目",
    }
    for category, count in attribution["summary"]["attribution_categories"].items():
        lines.append(
            f"| {category} | {count} | {category_notes.get(category, '其他')} |"
        )
    lines.append("")
    lines.append("## 反复受阻字段集")
    lines.append("")
    lines.append(
        "| 头部字段集 | 阻塞次数 | 阻塞消息 | 插入挤出 | 容量不足 | 状态失配 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|")
    for row in attribution.get("by_header_set", [])[:12]:
        lines.append(
            f"| `{row['header_set']}` | {row['blocked_count']} | "
            f"{row['blocked_message_count']} | {row['insertion_pressure_count']} | "
            f"{row['capacity_shortage_count']} | "
            f"{row['state_desynchronization_count']} |"
        )
    lines.append("")
    lines.append("## 推荐参数")
    lines.append("")
    lines.append(
        "| 站场 | 推荐编码容量 | 推荐解码容量 | 推荐策略 | 基线阻塞 | 推荐阻塞 | "
        "减少消息 | 依据 |"
    )
    lines.append("|---|---:|---:|---|---:|---:|---:|---|")
    for recommendation in comparison["recommendations"]:
        baseline = recommendation.get("baseline", {})
        recommended = recommendation.get("recommended", {})
        lines.append(
            f"| {recommendation['station_code']} | "
            f"{recommendation.get('encoder_dynamic_table_capacity', '')} | "
            f"{recommendation.get('decoder_dynamic_table_capacity', '')} | "
            f"{recommendation.get('insertion_policy', '')} | "
            f"{baseline.get('blocked_message_count', '')} | "
            f"{recommended.get('blocked_message_count', '')} | "
            f"{recommendation.get('blocked_messages_reduced', '')} | "
            f"{recommendation.get('rationale_zh', '')} |"
        )
    lines.append("")
    lines.append("## 口径")
    lines.append("")
    lines.append(
        "- 动态表条目字节数 = UTF-8 的字段名字节数 + 字段值字节数 + 配置的 overhead。"
    )
    lines.append(
        "- 相对索引 `0` 表示最新插入条目；每次插入使旧条目相对索引加一，"
        "逐出最旧条目后相对索引映射会按当前存活表重新输出。"
    )
    lines.append(
        "- `dynamic_table_capacity < max_table_capacity` 是允许配置，"
        "报告中作为容量余量警告，不作为装载错误。"
    )
    lines.append("- 最大表容量是硬上限；容量超过最大值才属于装载错误。")
    lines.append("")
    lines.append("## 回查文件")
    lines.append("")
    for filename in OUTPUT_FILES:
        lines.append(f"- `{filename}`")
    lines.append("")
    return "\n".join(lines)


def write_reports(
    *,
    scenario: Scenario,
    bundle: SimulationBundle,
    attribution: dict[str, Any],
    comparison: dict[str, Any],
    output_dir: str | Path,
) -> dict[str, Any]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    write_json(output_path / "scenario.json", scenario.raw)
    findings = [item.as_dict() for item in scenario.findings]
    write_json(output_path / "load_findings.json", findings)
    write_json(output_path / "load_errors.json", [item.as_dict() for item in scenario.errors])
    write_json(output_path / "load_warnings.json", [item.as_dict() for item in scenario.warnings])
    write_json(
        output_path / "messages_by_station.json",
        build_messages_by_station(scenario, bundle),
    )
    write_jsonl(output_path / "timeline.jsonl", bundle.timeline)
    write_jsonl(output_path / "evictions.jsonl", bundle.evictions)
    write_jsonl(output_path / "rejections.jsonl", bundle.rejections)
    write_jsonl(
        output_path / "decoder_rejections.jsonl",
        [item for item in bundle.rejections if item["side"] == "decoder"],
    )
    write_jsonl(output_path / "blocks.jsonl", bundle.blocks)
    write_json(
        output_path / "blocked_messages.json",
        build_blocked_messages(bundle),
    )
    write_json(output_path / "attribution.json", attribution)
    write_json(output_path / "config_comparison.json", comparison)
    _write_csv(
        output_path / "config_comparison.csv",
        comparison_rows_for_csv(comparison),
        [
            "station_code",
            "candidate",
            "encoder_capacity",
            "decoder_capacity",
            "insertion_policy",
            "blocked_message_count",
            "blocked_field_count",
            "insertion_pressure_count",
            "capacity_shortage_count",
            "dynamic_reference_count",
            "decoder_eviction_count",
            "is_baseline",
            "blocked_message_delta_vs_baseline",
            "capacity_delta_bytes",
        ],
    )
    recommendations = {
        "recommendations": comparison["recommendations"],
        "note": "排序优先级：阻塞消息数、阻塞字段数、动态引用复用数、容量成本、策略偏好。",
    }
    write_json(output_path / "recommendations.json", recommendations)
    _write_csv(
        output_path / "recommendations.csv",
        [
            {
                "station_code": item["station_code"],
                "encoder_dynamic_table_capacity": item.get(
                    "encoder_dynamic_table_capacity", ""
                ),
                "decoder_dynamic_table_capacity": item.get(
                    "decoder_dynamic_table_capacity", ""
                ),
                "max_table_capacity": item.get("max_table_capacity", ""),
                "insertion_policy": item.get("insertion_policy", ""),
                "baseline_blocked_messages": item.get("baseline", {}).get(
                    "blocked_message_count", ""
                ),
                "recommended_blocked_messages": item.get("recommended", {}).get(
                    "blocked_message_count", ""
                ),
                "blocked_messages_reduced": item.get(
                    "blocked_messages_reduced", ""
                ),
                "rationale_zh": item.get("rationale_zh", ""),
            }
            for item in comparison["recommendations"]
        ],
        [
            "station_code",
            "encoder_dynamic_table_capacity",
            "decoder_dynamic_table_capacity",
            "max_table_capacity",
            "insertion_policy",
            "baseline_blocked_messages",
            "recommended_blocked_messages",
            "blocked_messages_reduced",
            "rationale_zh",
        ],
    )
    summary_markdown = _summary_markdown(scenario, bundle, attribution, comparison)
    (output_path / "summary.md").write_text(summary_markdown, encoding="utf-8")

    files: list[dict[str, Any]] = []
    for filename in OUTPUT_FILES:
        path = output_path / filename
        payload = path.read_bytes()
        files.append(
            {
                "path": filename,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "case_name": bundle.case_name,
        "scenario_fingerprint": scenario.fingerprint,
        "seed": scenario.seed,
        "counts": {
            "messages": len(scenario.messages),
            "stations": len(scenario.station_codes),
            "load_errors": len(scenario.errors),
            "load_warnings": len(scenario.warnings),
            "blocked_messages": bundle.global_stats["blocked_message_count"],
            "blocked_fields": bundle.global_stats["blocked_field_count"],
            "evictions": len(bundle.evictions),
            "decoder_rejections": sum(
                1 for item in bundle.rejections if item["side"] == "decoder"
            ),
        },
        "static_table_size": len(STATIC_TABLE),
        "relative_index_semantics": "0 = newest entry",
        "files": files,
    }
    write_json(output_path / "manifest.json", manifest)
    return manifest
