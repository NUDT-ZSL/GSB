from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .model import Capacity, PlanResult, ShardData


SCENARIO_LABELS = {
    "baseline_plan": "基线 / 方案额度 1.0x",
    "baseline_quota_1_5x": "基线 / 方案额度 1.5x",
    "peak_1_5x_plan": "峰值 1.5x / 方案额度 1.0x",
    "peak_1_5x_quota_1_5x": "峰值 1.5x / 方案额度 1.5x",
}


def _json_default(value: Any):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _write_csv(path: Path, header: list[str], rows: list[list[Any]] | Any) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        if isinstance(rows, list):
            writer.writerows(rows)
        else:
            writer.writerows(rows)


def core_summary_rows(data: ShardData, miss_idx: np.ndarray) -> list[list[Any]]:
    n_cores = data.n_cores
    counts = np.bincount(data.core_code, minlength=n_cores)
    byte_sums = np.bincount(data.core_code, weights=data.shard_bytes, minlength=n_cores)
    dup_sums = np.bincount(data.core_code, weights=data.duplicate_reports, minlength=n_cores)
    ret_sums = np.bincount(data.core_code, weights=data.retransmit_reports, minlength=n_cores)
    first = np.full(n_cores, np.inf)
    last = np.full(n_cores, -np.inf)
    np.minimum.at(first, data.core_code, data.arrival_s)
    np.maximum.at(last, data.core_code, data.arrival_s)
    missed = np.bincount(data.core_code[miss_idx], minlength=n_cores) if miss_idx.size else np.zeros(n_cores, dtype=np.int64)
    terminal_for_core = np.full(n_cores, np.iinfo(np.int32).max, dtype=np.int32)
    np.minimum.at(terminal_for_core, data.core_code, data.terminal_code)
    rows: list[list[Any]] = []
    for c in sorted(range(n_cores), key=lambda i: data.core_ids[i]):
        term = (
            data.terminal_ids[int(terminal_for_core[c])]
            if terminal_for_core[c] != np.iinfo(np.int32).max
            else ""
        )
        cnt = int(counts[c])
        rows.append(
            [
                data.core_ids[c],
                term,
                cnt,
                int(byte_sums[c]),
                round(float(first[c]), 3) if np.isfinite(first[c]) else "",
                round(float(last[c]), 3) if np.isfinite(last[c]) else "",
                int(dup_sums[c]),
                int(ret_sums[c]),
                int(missed[c]),
                round(float(missed[c]) / cnt, 6) if cnt else 0.0,
            ]
        )
    return rows


def _gap_rows(data: ShardData, scenario) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for idx in scenario.metrics["miss_indices"]:
        i = int(idx)
        lateness = float(scenario.completions_s[i] - scenario.metrics["deadline_s"])
        rows.append(
            [
                data.core_ids[int(data.core_code[i])],
                int(data.shard_no[i]),
                int(data.shard_bytes[i]),
                round(float(data.arrival_s[i]), 3),
                round(float(scenario.admitted_s[i]), 3),
                round(float(scenario.starts_s[i]), 3),
                round(float(scenario.completions_s[i]), 3),
                round(lateness, 3),
                round(float(scenario.waits_s[i]), 3),
                data.terminal_ids[int(data.terminal_code[i])],
                int(data.duplicate_reports[i]),
            ]
        )
    rows.sort(key=lambda r: (-r[7], r[0], r[1]))
    return rows


def _scenario_summary(plan: PlanResult) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, result in plan.scenarios.items():
        m = dict(result.metrics)
        m.pop("miss_indices", None)
        out[name] = {
            **m,
            "queue_peak": result.queue_peak,
        }
    return out


def _peak_core_gap_summary(data: ShardData, miss_idx: np.ndarray) -> list[dict[str, Any]]:
    if miss_idx.size == 0:
        return []
    counts = np.bincount(data.core_code[miss_idx], minlength=data.n_cores)
    bytes_missed = np.bincount(
        data.core_code[miss_idx], weights=data.shard_bytes[miss_idx], minlength=data.n_cores
    )
    rows = []
    for c in np.argsort(-counts):
        if counts[c] <= 0:
            break
        rows.append(
            {
                "core_id": data.core_ids[int(c)],
                "missed_shards": int(counts[c]),
                "missed_bytes": int(bytes_missed[c]),
            }
        )
    return rows


def build_result(
    data: ShardData,
    capacity: Capacity,
    plan: PlanResult,
    *,
    elapsed_s: float,
    peak_rss_mib: float,
    input_dir: Path,
    validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    baseline = plan.scenarios["baseline_plan"]
    miss_idx = baseline.metrics["miss_indices"]
    resource_limits = {
        "shards_200k": {"elapsed_s": 180.0, "peak_rss_mib": 320.0},
        "shards_600k": {"elapsed_s": 480.0, "peak_rss_mib": 640.0},
    }
    resource_ok = True
    if data.n <= 200_000:
        resource_ok = elapsed_s <= 180.0 and peak_rss_mib <= 320.0
    else:
        resource_ok = elapsed_s <= 480.0 and peak_rss_mib <= 640.0
    result = {
        "schema_version": "shardflow.result/1.0",
        "entry_id": capacity.entry_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "input_fingerprint": data.fingerprint,
        "dataset": {
            "unique_shards": int(data.n),
            "reports": int(data.report_count),
            "duplicate_reports_removed": int(data.report_count - data.n),
            "retransmit_reports": int(data.retransmit_reports.sum()),
            "cores": int(data.n_cores),
            "terminals": len(data.terminal_ids),
            "upload_span_s": round(float(data.upload_span_s), 3),
            "deadline_offset_s": round(float(capacity.deadline_offset_s), 3),
            "total_bytes": int(data.total_bytes),
            "mean_shard_bytes": round(float(data.shard_bytes.mean()), 3),
        },
        "recommendation": plan.plan_record["recommendation"],
        "scenarios": _scenario_summary(plan),
        "checks": plan.checks,
        "capacity_margin": plan.capacity_margin,
        "deadline_gaps": {
            "count": int(miss_idx.size),
            "ratio": round(float(miss_idx.size) / data.n, 8) if data.n else 0.0,
            "cores": _peak_core_gap_summary(data, miss_idx),
        },
        "queue_peak": {
            "baseline_plan": baseline.queue_peak,
            "peak_1_5x_plan": plan.scenarios["peak_1_5x_plan"].queue_peak,
        },
        "resources": {
            "elapsed_s": round(float(elapsed_s), 3),
            "peak_rss_mib": round(float(peak_rss_mib), 3),
            "limits": resource_limits["shards_200k"] if data.n <= 200_000 else resource_limits["shards_600k"],
            "within_limits": bool(resource_ok),
        },
        "acceptance": {
            "all_scenarios_ok": bool(plan.checks["all_ok"]),
            "resource_ok": bool(resource_ok),
            "ok": bool(plan.checks["all_ok"] and resource_ok),
            "infeasible_reason": plan.infeasible_reason,
        },
    }
    if validation is not None:
        result["validation"] = validation
    return result


def write_outputs(
    out_dir: Path,
    data: ShardData,
    capacity: Capacity,
    plan: PlanResult,
    *,
    elapsed_s: float,
    peak_rss_mib: float,
    input_dir: Path,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    baseline = plan.scenarios["baseline_plan"]
    miss_idx = baseline.metrics["miss_indices"]

    shard_header = [
        "core_id",
        "shard_no",
        "shard_bytes",
        "upload_time_s",
        "first_upload_s",
        "last_upload_s",
        "terminal_location",
        "retransmit",
        "duplicate_reports",
        "retransmit_reports",
    ]
    with (out_dir / "shard_index.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(shard_header)
        index_order = np.lexsort((data.shard_no, data.core_code))
        for i in index_order:
            i = int(i)
            writer.writerow(
                [
                    data.core_ids[int(data.core_code[i])],
                    int(data.shard_no[i]),
                    int(data.shard_bytes[i]),
                    f"{float(data.arrival_s[i]):.6f}",
                    f"{float(data.first_upload_s[i]):.6f}",
                    f"{float(data.last_upload_s[i]):.6f}",
                    data.terminal_ids[int(data.terminal_code[i])],
                    int(data.retransmit[i]),
                    int(data.duplicate_reports[i]),
                    int(data.retransmit_reports[i]),
                ]
            )

    core_header = [
        "core_id",
        "terminal_location",
        "arrival_shards",
        "arrival_bytes",
        "first_upload_s",
        "last_upload_s",
        "duplicate_reports",
        "retransmit_reports",
        "missed_shards",
        "missed_ratio",
    ]
    _write_csv(out_dir / "core_summary.csv", core_header, core_summary_rows(data, miss_idx))

    gap_header = [
        "core_id",
        "shard_no",
        "shard_bytes",
        "upload_time_s",
        "admitted_s",
        "start_s",
        "completion_s",
        "lateness_s",
        "wait_s",
        "terminal_location",
        "duplicate_reports",
    ]
    _write_csv(out_dir / "deadline_gaps.csv", gap_header, _gap_rows(data, baseline))

    bucket_header = [
        "scenario",
        "bucket",
        "start_s",
        "end_s",
        "arrivals",
        "starts",
        "completions",
        "waiting_start",
        "waiting_end",
        "in_service_start",
        "in_service_end",
        "backlog_start",
        "backlog_end",
        "max_backlog_exact",
        "max_waiting_exact",
        "max_concurrency",
        "service_seconds_started",
        "busy_seconds_estimate",
        "wait_p50_s",
        "wait_p95_s",
        "wait_p99_s",
        "wait_max_s",
        "recheck_waiting_end",
        "recheck_in_service_end",
        "recheck_deviation_pct",
        "accounting_ok",
        "concurrency_ok",
    ]
    all_rows: list[list[Any]] = []
    for name, result in plan.scenarios.items():
        for row in result.bucket_rows:
            all_rows.append([name] + [row[key] for key in bucket_header[1:]])
    _write_csv(out_dir / "buckets_all.csv", bucket_header, all_rows)
    _write_csv(
        out_dir / "buckets.csv",
        bucket_header,
        [row for row in all_rows if row[0] == "baseline_plan"],
    )
    _write_csv(
        out_dir / "buckets_peak_1_5x.csv",
        bucket_header,
        [row for row in all_rows if row[0] == "peak_1_5x_plan"],
    )

    queue_peak = {
        name: result.queue_peak for name, result in plan.scenarios.items()
    }
    _write_json(out_dir / "queue_peak.json", queue_peak)

    plan_record = dict(plan.plan_record)
    plan_record["resources"] = {
        "elapsed_s": round(float(elapsed_s), 3),
        "peak_rss_mib": round(float(peak_rss_mib), 3),
    }
    plan_record["input"]["input_dir"] = str(input_dir)
    _write_json(out_dir / "plan_record.json", plan_record)

    result = build_result(
        data,
        capacity,
        plan,
        elapsed_s=elapsed_s,
        peak_rss_mib=peak_rss_mib,
        input_dir=input_dir,
    )
    _write_json(out_dir / "result.json", result)
    (out_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")
    return result


def render_markdown(result: dict[str, Any]) -> str:
    ds = result["dataset"]
    rec = result["recommendation"]
    lines = [
        "# 夜间岩芯分片汇聚容量评估",
        "",
        f"- 汇聚入口：`{result['entry_id']}`",
        f"- 输入指纹：`{result['input_fingerprint']}`",
        f"- 归集后分片：**{ds['unique_shards']:,}**；原始上报：{ds['reports']:,}；去重：{ds['duplicate_reports_removed']:,}",
        f"- 岩芯数：{ds['cores']}；终端位置：{ds['terminals']}；上传跨度：{ds['upload_span_s']:.0f}s；限期：{ds['deadline_offset_s']:.0f}s",
        "",
        "## 推荐方案",
        "",
        f"- 并发处理额度：**{rec['concurrency']}**（1.5x 组合：{rec['concurrency_1_5x']}）",
        f"- 限流准入：**{rec['admission_rate_per_s']:.1f} 分片/s**，突发 **{rec['admission_burst']:,}**",
        f"- 推荐排队容量：{rec['recommended_queue_capacity']:,}（声明值 {rec['declared_queue_capacity']:,}）",
        f"- 单分片平均处理时长：方案 {rec['mean_service_s_at_plan']:.3f}s；1.5x 额度 {rec['mean_service_s_at_1_5x']:.3f}s；上升 {rec['mean_service_increase_pct']:.2f}%",
        "",
        "## 情景复核",
        "",
        "| 情景 | 并发 | 完成率 | 等待 p95 | 等待最长 | 最大积压 | 越限时段 | 账目差额 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    labels = SCENARIO_LABELS
    for name, item in result["scenarios"].items():
        lines.append(
            "| {label} | {c} | {comp:.4%} | {p95:.2f}s | {mx:.2f}s | {backlog:,} | {ovf} | {acc} |".format(
                label=labels.get(name, name),
                c=item["concurrency"],
                comp=item["completion_ratio"],
                p95=item["wait_p95_s"],
                mx=item["wait_max_s"],
                backlog=item["max_backlog"],
                ovf=item["overflow_buckets"],
                acc=item["accounting_error"],
            )
        )
    lines += [
        "",
        "## 限期缺口",
        "",
        f"基线情景未在限期内完成 **{result['deadline_gaps']['count']:,}** 片，占 {result['deadline_gaps']['ratio']:.4%}。",
        "",
    ]
    if result["deadline_gaps"]["cores"]:
        lines += ["| 岩芯编号 | 缺口分片数 | 缺口字节 |", "|---|---:|---:|"]
        for core in result["deadline_gaps"]["cores"][:12]:
            lines.append(f"| {core['core_id']} | {core['missed_shards']:,} | {core['missed_bytes']:,} |")
    else:
        lines.append("无超限期缺口。")
    baseline_peak = result["queue_peak"]["baseline_plan"]
    lines += [
        "",
        "## 排队峰值与资源",
        "",
        f"- 基线最长排队时段：{baseline_peak.get('start_s', 0):.0f}s–{baseline_peak.get('end_s', 0):.0f}s，积压 {baseline_peak.get('max_backlog', 0):,} 片，等待 p95 {baseline_peak.get('wait_p95_s', 0):.2f}s。",
        f"- 评估耗时：{result['resources']['elapsed_s']:.2f}s；峰值 RSS：{result['resources']['peak_rss_mib']:.1f} MiB；资源界限内：{result['resources']['within_limits']}。",
        f"- 综合验收：**{'PASS' if result['acceptance']['ok'] else 'FAIL'}**。",
        "",
        "## 容量余量",
        "",
        "| 维度 | 余量 |",
        "|---|---:|",
        f"| 并发额度相对声明上限 | {result['capacity_margin']['concurrency_vs_declared_max_pct']:.1f}% |",
        f"| 1.5x 额度相对声明上限 | {result['capacity_margin']['concurrency_1_5x_headroom_pct']:.1f}% |",
        f"| 准入速率相对 1.5x 峰值 | {result['capacity_margin']['admission_rate_vs_1_5x_peak_pct']:.1f}% |",
        f"| 方案吞吐相对 1.5x 峰值 | {result['capacity_margin']['service_throughput_plan_vs_1_5x_peak_pct']:.1f}% |",
        f"| 声明排队容量相对最大积压 | {result['capacity_margin']['queue_declared_vs_observed_max_backlog_pct']:.1f}% |",
    ]
    stage_rows = result["capacity_margin"].get("stages", [])
    if stage_rows:
        lines += ["", "| 阶段资源 | 声明容量 | 估算需求 | 余量 |", "|---|---:|---:|---:|"]
        for stage in stage_rows:
            margin = stage["margin_pct"]
            lines.append(
                f"| {stage['name']} | {stage['capacity']:.1f} {stage['unit']} | "
                f"{stage['required_estimate']:.1f} | {'n/a' if margin is None else f'{margin:.1f}%'} |"
            )
    lines += [
        "",
        "> 逐时段到达、排队、处理并发与等待分位见 `buckets.csv`、`buckets_peak_1_5x.csv` 和 `buckets_all.csv`；缺口逐片清单见 `deadline_gaps.csv`。",
        "",
    ]
    return "\n".join(lines)
