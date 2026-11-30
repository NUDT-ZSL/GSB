from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from .model import TraceBundle


def _json_default(value: Any) -> Any:
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def write_json(path: str | Path, payload: Any) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=_json_default,
        )
        + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=True, default=_json_default)
                + "\n"
            )


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_mapping_ledger(bundle: TraceBundle, path: str | Path) -> dict[str, Any]:
    useful_events = sum(
        1 for item in bundle.prefetch_audit_items if item["status"] == "useful"
    )
    unused_events = sum(
        1 for item in bundle.prefetch_audit_items if item["status"] == "unused"
    )
    ledger = {
        "schema_version": 1,
        "source_trace": bundle.source_path,
        "source_sha256": bundle.source_sha256,
        "mapping_fields": [
            "record_id",
            "access_seq",
            "page_no",
            "page_type",
            "table",
            "workload",
            "phase",
            "query_id",
            "event_kind",
            "event_key",
            "hot_for_alarm",
        ],
        "trace_counts": {
            "raw_record_count": len(bundle.raw_events),
            "canonical_event_count": len(bundle.canonical_events),
            "merged_duplicate_record_count": sum(
                len(group["dropped"]) for group in bundle.duplicate_groups
            ),
            "duplicate_group_count": len(bundle.duplicate_groups),
            "canonical_demand_event_count": sum(
                1 for event in bundle.canonical_events if event.event_kind == "demand"
            ),
            "canonical_prefetch_event_count": sum(
                1 for event in bundle.canonical_events if event.event_kind == "prefetch"
            ),
        },
        "merge_rule": (
            "One canonical event is retained per event_key, choosing the earliest raw "
            "record. Repeated visits to the same page at different access_seq values are "
            "not merged. Offline duplicate log lines share the original event_key."
        ),
        "duplicate_groups": bundle.duplicate_groups,
        "prefetch_audit": {
            "prefetch_rule": (
                "A canonical prefetch event is useful iff the same page has a canonical "
                "demand event at a later (access_seq, raw_order) position; otherwise the "
                "page is marked unused."
            ),
            "prefetch_event_count": len(bundle.prefetch_audit_items),
            "useful_prefetch_events": useful_events,
            "unused_prefetch_events": unused_events,
            "useful_distinct_pages": len(bundle.useful_prefetch_pages),
            "unused_distinct_pages": len(bundle.unused_prefetch_pages),
            "useful_prefetch_pages": sorted(bundle.useful_prefetch_pages),
            "unused_prefetch_pages": sorted(bundle.unused_prefetch_pages),
            "items": bundle.prefetch_audit_items,
        },
        "raw_records": [event.to_mapping_dict() for event in bundle.raw_events],
        "canonical_records": [
            event.to_mapping_dict() for event in bundle.canonical_events
        ],
    }
    write_json(path, ledger)
    return {
        "path": str(path),
        "sha256": sha256_file(path),
        "summary": ledger["trace_counts"],
        "prefetch_audit": {
            "useful_prefetch_events": useful_events,
            "unused_prefetch_events": unused_events,
            "unused_prefetch_pages": sorted(bundle.unused_prefetch_pages),
        },
    }


def write_canonical_schedule(bundle: TraceBundle, path: str | Path) -> dict[str, Any]:
    rows = [event.to_trace_dict() for event in bundle.canonical_events]
    write_jsonl(path, rows)
    return {"path": str(path), "sha256": sha256_file(path), "row_count": len(rows)}


def write_run_artifacts(
    result: dict[str, Any],
    artifact_dir: str | Path,
    run_name: str,
) -> dict[str, Any]:
    run_dir = Path(artifact_dir) / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    operations_path = run_dir / "operations.jsonl"
    evictions_path = run_dir / "evictions.csv"
    snapshot_path = run_dir / "cache_snapshot.json"

    write_jsonl(operations_path, result["operations"])
    eviction_fields = [
        "record_id",
        "access_seq",
        "timestamp_ms",
        "workload",
        "phase",
        "query_id",
        "inserted_page_no",
        "inserted_page_type",
        "inserted_table",
        "event_kind",
        "partition_id",
        "evicted_page_no",
        "evicted_page_type",
        "evicted_table",
        "evicted_hot_for_alarm",
    ]
    with evictions_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=eviction_fields)
        writer.writeheader()
        for eviction in result["evictions"]:
            writer.writerow({field: eviction[field] for field in eviction_fields})

    if result["mode"] == "unpartitioned":
        snapshot = result["cache_snapshot"]
    else:
        snapshot = result["cache_snapshots"]
    write_json(snapshot_path, snapshot)

    return {
        "operations": str(operations_path),
        "operations_sha256": sha256_file(operations_path),
        "evictions": str(evictions_path),
        "evictions_sha256": sha256_file(evictions_path),
        "cache_snapshot": str(snapshot_path),
        "cache_snapshot_sha256": sha256_file(snapshot_path),
        "operation_count": len(result["operations"]),
        "eviction_count": len(result["evictions"]),
    }


def summarize_run(result: dict[str, Any], artifacts: dict[str, Any]) -> dict[str, Any]:
    summary = {
        "mode": result["mode"],
        "strategy": result["strategy"],
        "prefetch_enabled": result["prefetch_enabled"],
        "capacity": result["capacity"],
        "initial_pages": result["initial_pages"],
        "metrics": result["metrics"],
        "artifacts": artifacts,
    }
    if result["mode"] == "partitioned":
        summary["partition_plan"] = result["partition_plan"]
    return summary


def _pct(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    add("# 供水管网页访问迹调优报告")
    add("")
    add(
        "本报告由 `water_trace` 确定性模拟器生成。所有数值均来自规范化访问迹、"
        "初始缓冲池、容量配置、策略规则和显式预取事件，可用随附操作日志复算。"
    )
    add("")
    add("## 输入与账目")
    add("")
    counts = report["mapping_ledger"]["summary"]
    add(f"- 原始记录数：{counts['raw_record_count']}")
    add(f"- 合并后事件数：{counts['canonical_event_count']}")
    add(f"- 合并重复日志行：{counts['merged_duplicate_record_count']}")
    add(f"- 规范化 demand 事件：{counts['canonical_demand_event_count']}")
    add(f"- 规范化 prefetch 事件：{counts['canonical_prefetch_event_count']}")
    add(f"- 告警热点集合：{len(report['alarm_hot_set'])} 页")
    add(f"- 缓冲池容量：{report['config']['pool_capacity_pages']} 页")
    add(f"- 映射账目：`{report['mapping_ledger']['path']}`")
    add(f"- 规范化访问迹：`{report['canonical_schedule']['path']}`")
    add("")

    add("## 策略对比（未分区）")
    add("")
    add("| 策略 | 预取 | 命中率 | 命中/未命中 | 物理读 | 逐出 | 告警热点逐出 | 严格污染率 |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|")
    for strategy, data in report["strategies"].items():
        for prefetch_key in ("prefetch_off", "prefetch_on"):
            run = data["unpartitioned"][prefetch_key]
            pollution = data["pollution"][prefetch_key]
            metrics = run["metrics"]
            add(
                f"| {strategy} | {prefetch_key.replace('prefetch_', '')} "
                f"| {_pct(metrics['demand_hit_rate'])} "
                f"| {metrics['demand_hits']}/{metrics['demand_misses']} "
                f"| {metrics['physical_reads']} | {metrics['eviction_count']} "
                f"| {pollution['hot_pages_evicted_count']} "
                f"| {_pct(pollution['strict_hot_pollution_ratio'])} |"
            )
    add("")

    add("## 污染诊断")
    add("")
    for strategy, data in report["strategies"].items():
        for prefetch_key in ("prefetch_off", "prefetch_on"):
            pollution = data["pollution"][prefetch_key]
            interval = pollution["scan_interval"]
            contamination = pollution["contamination_interval"]
            add(
                f"### {strategy} / {prefetch_key}"
            )
            add("")
            add(
                f"- 扫描访问序号边界：{interval['phase_start_seq']}–{interval['phase_end_seq']}；"
                f"demand 边界：{interval['demand_start_seq']}–{interval['demand_end_seq']}"
            )
            add(
                (
                    f"- 热点污染区间：{contamination['start_seq']}–{contamination['end_seq']}；"
                    f"首次热点逐出序号：{_num(contamination['first_hot_eviction_seq'])}"
                    if contamination["active"]
                    else "- 热点污染区间：未发生（扫描期间没有告警热点页被逐出）"
                )
            )
            add(
                f"- 扫描期间逐出 {pollution['scan_eviction_count']} 页，其中 "
                f"{pollution['hot_pages_evicted_count']}/{pollution['hot_set_size']} 个告警热点页被逐出，"
                f"污染率 {_pct(pollution['strict_hot_pollution_ratio'])}。"
            )
            if pollution["hot_pages_evicted"]:
                page_list = ", ".join(
                    f"{row['page_no']}({row['alias']})@{row['first_evicted_at_seq']}"
                    for row in pollution["hot_pages_evicted"]
                )
                add(f"- 被逐热点页：{page_list}")
            add("")

    add("## 分区建议与验证")
    add("")
    plan = report["partition_plan"]
    add(f"- 规则：{plan['rule']}")
    add(f"- 表页容量合计：{plan['by_page_type'].get('table', 0)}；索引页容量合计：{plan['by_page_type'].get('index', 0)}")
    add("")
    add("| 分区 | 热点页 | 观测页 | demand 访问 | 基础容量 | 剩余份额 | 分配容量 |")
    add("|---|---:|---:|---:|---:|---:|---:|")
    for row in plan["partitions"]:
        add(
            f"| {row['table']} / {row['page_type']} | {row['hot_page_count']} "
            f"| {row['observed_distinct_pages']} | {row['demand_accesses']} "
            f"| {row['base_capacity']} | {row['remaining_share']} "
            f"| {row['allocated_capacity']} |"
        )
    add("")
    add("| 策略 | 预取 | 扫描期热点探针命中率（未分区→分区） | 避免未命中 | 告警尾 p95 ms（未分区→分区） | 改善 |")
    add("|---|---|---:|---:|---:|---:|")
    for strategy, data in report["strategies"].items():
        prefetch_key = (
            "prefetch_on"
            if data["prefetch_evaluation"]["policy"]["enabled_recommendation"]
            else "prefetch_off"
        )
        comparison = data["partition_comparison"][prefetch_key]
        before = comparison["before_unpartitioned"]["hot_probe_hit_rate"]
        after = comparison["after_partitioned"]["hot_probe_hit_rate"]
        tail = comparison["alarm_tail_latency"]
        add(
            f"| {strategy} | {prefetch_key.replace('prefetch_', '')} "
            f"| {_pct(before)} → {_pct(after)} "
            f"| {comparison['delta']['hot_probe_misses_avoided']} "
            f"| {_num(tail['before']['p95_latency_ms'])} → {_num(tail['after']['p95_latency_ms'])} "
            f"| {_num(tail['p95_improvement_ms'])} ms ({_pct(tail['p95_improvement_pct'])}) |"
        )
    add("")

    add("## 预取收益与风险")
    add("")
    add("| 策略 | 关闭预取 demand 未命中/物理读 | 开启预取 demand 未命中/物理读 | 避免未命中 | 未用预取页 | 峰值占用 | 判定 |")
    add("|---|---:|---:|---:|---:|---:|---|")
    for strategy, data in report["strategies"].items():
        evaluation = data["prefetch_evaluation"]
        policy = evaluation["policy"]
        add(
            f"| {strategy} | {evaluation['demand_misses_off']}/{evaluation['physical_reads_off']} "
            f"| {evaluation['demand_misses_on']}/{evaluation['physical_reads_on']} "
            f"| {evaluation['demand_misses_saved']} "
            f"| {evaluation['unused_distinct_pages']} "
            f"| {policy['unused_prefetch_peak_resident_pages']} 页 "
            f"({_pct(policy['unused_prefetch_peak_capacity_pct'])}) "
            f"| {policy['judgement']} |"
        )
    add("")

    add("## 敏感性核验")
    add("")
    add("| 策略 | 原始迹命中率 | 合并后命中率 | 是否一致 | 重复项 |")
    add("|---|---:|---:|---|---:|")
    for strategy, data in report["strategies"].items():
        sensitivity = data["dedupe_sensitivity"]
        add(
            f"| {strategy} | {_pct(sensitivity['raw_hit_rate'])} "
            f"| {_pct(sensitivity['canonical_hit_rate'])} "
            f"| {'是' if sensitivity['rates_equal'] else '否'} "
            f"| {sensitivity['dropped_duplicate_records']} |"
        )
    add("")
    add("| 策略 | 严格热点污染率 | 计入预取误差后的保守污染率 | 聚合“是否污染”布尔变化 | 调优结论翻转 |")
    add("|---|---:|---:|---|---|")
    for strategy, data in report["strategies"].items():
        sensitivity = data["prefetch_error_sensitivity"]
        add(
            f"| {strategy} | {_pct(sensitivity['strict_hot_pollution']['ratio'])} "
            f"| {_pct(sensitivity['prefetch_error_inclusive_pollution']['ratio'])} "
            f"| {'是' if sensitivity['aggregate_pollution_binary_changes'] else '否'} "
            f"| {'是' if sensitivity['conclusion_flips'] else '否'} |"
        )
    add("")
    add(
        "说明：调优结论按“告警热点是否被扫描污染”判定。若热点未被逐出，"
        "未使用预取页会改变更宽泛的“是否存在污染页”布尔值，但不会把热点污染结论翻转。"
    )
    add("")

    recommendation = report["recommendation"]
    add("## 调优结论")
    add("")
    add(
        f"- 推荐策略：`{recommendation['strategy']}`；预取："
        f"{'开启' if recommendation['prefetch_enabled'] else '关闭'}。"
    )
    add(
        f"- 池分区：{', '.join(f'`{key}`={value}' for key, value in recommendation['partition_plan'].items())}。"
    )
    add(
        f"- 告警扫描期热点探针命中率：{_pct(recommendation['alarm_probe_hit_rate_before'])} → "
        f"{_pct(recommendation['alarm_probe_hit_rate_after'])}。"
    )
    add(
        f"- 告警尾延迟 p95：{_num(recommendation['alarm_tail_p95_before_ms'])} ms → "
        f"{_num(recommendation['alarm_tail_p95_after_ms'])} ms，"
        f"改善 {_num(recommendation['alarm_tail_p95_improvement_ms'])} ms。"
    )
    add(
        f"- 推荐运行总体 demand 命中率 {_pct(recommendation['demand_hit_rate'])}，"
        f"物理读 {recommendation['physical_reads']} 次，"
        f"其中 demand 未命中 {recommendation['demand_misses']} 次。"
    )
    add(f"- 预取判定依据：{recommendation['prefetch_judgement']}")
    add("")

    add("## 推荐运行的分区账目")
    add("")
    selected_strategy = recommendation["strategy"]
    selected_setting = recommendation["prefetch_setting"]
    selected_metrics = report["strategies"][selected_strategy]["partitioned"][
        selected_setting
    ]["metrics"]
    add("| 分区 | demand 命中/访问 | 命中率 | demand 未命中 | 预取填充 | 物理读 |")
    add("|---|---:|---:|---:|---:|---:|")
    for part_id, bucket in selected_metrics["by_partition"].items():
        add(
            f"| `{part_id}` | {bucket['demand_hits']}/{bucket['demand_accesses']} "
            f"| {_pct(bucket['hit_rate'])} | {bucket['demand_misses']} "
            f"| {bucket['prefetch_fills']} | {bucket['physical_reads']} |"
        )
    add("")
    add("| 页类型 | demand 命中/访问 | 命中率 | demand 未命中 | 预取填充 | 物理读 |")
    add("|---|---:|---:|---:|---:|---:|")
    for page_type, bucket in selected_metrics["by_page_type"].items():
        add(
            f"| {page_type} | {bucket['demand_hits']}/{bucket['demand_accesses']} "
            f"| {_pct(bucket['hit_rate'])} | {bucket['demand_misses']} "
            f"| {bucket['prefetch_fills']} | {bucket['physical_reads']} |"
        )
    add("")
    add("## 复算口径")
    add("")
    add(
        "- 命中率 = demand_hits / demand_accesses；重复日志行不进入规范化访问迹，"
        "也不计入命中率分母。"
    )
    add("- 物理读 = demand_misses + prefetch_fills；预取命中不产生物理读。")
    latency_model = report["accounting"]["configuration_numbers"]["latency_model_ms"]
    add(
        f"- 告警查询延迟 = hits×{latency_model['hit_latency_ms']} ms + "
        f"table_misses×{latency_model['table_miss_read_latency_ms']} ms + "
        f"index_misses×{latency_model['index_miss_read_latency_ms']} ms；"
        "尾延迟取告警尾查询的 nearest-rank p95。"
    )
    add("- 污染率 = 扫描期间被逐出的不同告警热点页数 / 告警热点集合大小。")
    add("- 分区计划容量之和严格等于缓冲池容量。")
    add("")
    add("## 复算与核验入口")
    add("")
    add("```bash")
    add("python3 main.py")
    add("python3 verify_report.py --report reports/tuning_report.json")
    add("python3 -m unittest discover -s tests -v")
    add("```")
    return "\n".join(lines) + "\n"


def write_markdown(path: str | Path, report: dict[str, Any]) -> str:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_markdown(report), encoding="utf-8")
    return str(output)

