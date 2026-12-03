"""把流水线结果落盘为 JSON 清单与管理员可读的 Markdown 报告。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

def write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    tmp.replace(path)
    return path


def build_markdown_report(result) -> str:
    sample = result.sample
    lines: list[str] = []
    lines.append("# 建材再利用检测站 · 资料交接门禁分析报告")
    lines.append("")
    lines.append(f"- 样本种子：`{sample['seed']}`；逻辑时钟基准：{sample['base_iso']}；"
                 f" tick={sample['tick_seconds']}s，共 {sample['n_ticks']} 个逻辑时刻")
    lines.append(f"- 阈值窗口大小：{result.config.window_size}；"
                 f"门禁等级：{result.config.gate.required_grade}，"
                 f"等待时限：{result.config.gate.wait_seconds}s")
    lines.append(f"- 归一化接受观测 **{len(result.observations)}** 条；"
                 f"校验错误跳过 **{len(result.errors)}** 条；"
                 f"同刻裁决保留 **{len(result.kept)}** 条、弃用 **{len(result.dropped)}** 条")
    lines.append("")

    lines.append("## 1. 归一化错误清单（缺失/非法记录）")
    if result.errors:
        lines.append("| 行号 | 批次 | 终端标识 | 项目 | 实例 | 固件 | 问题 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for err in result.errors:
            lines.append(
                f"| {err.row_no} | {err.batch_id} | `{err.terminal_id or '-'}` | "
                f"{err.project_id or '-'} | `{err.instance_id or '-'}` | "
                f"{err.firmware or '-'} | {'；'.join(err.reasons)} |"
            )
    else:
        lines.append("无错误记录。")
    lines.append("")

    lines.append("## 2. 同刻冲突弃用理由（摘要）")
    if result.dropped:
        lines.append(f"共弃用 {len(result.dropped)} 条，完整理由见 `dedup_dropped.json`。")
        lines.append("")
        lines.append("| 实例 | 逻辑时刻 | 弃用行 | 终端/固件 | 保留行 | 判定理由 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for d in result.dropped[:40]:
            reason_short = d["reason"].split("判定依据：")[-1]
            lines.append(
                f"| `{d['instance_id']}` | {d['logical_iso']} | #{d['row_no']} | "
                f"`{d['terminal_id']}` / {d['firmware']} | #{d['kept_row_no']} | {reason_short} |"
            )
        if len(result.dropped) > 40:
            lines.append(f"| … | 其余 {len(result.dropped) - 40} 条见 JSON | | | | | |")
    else:
        lines.append("无重复/冲突记录。")
    lines.append("")

    lines.append("## 3. 实例最新健康分级与门禁裁决")
    lines.append("| 接收实例 | 自身最新分级 | 门禁裁决 | 放行/截止时刻 | 等待剩余(s) | 阻塞依赖 | 结论依据 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for dec in result.decisions:
        timing = dec["released_iso"] if dec["verdict"] == "released" else dec["deadline_iso"]
        remaining = dec.get("wait_remaining_seconds")
        remaining_text = "-" if remaining is None else str(remaining)
        blockers = ", ".join(dec["blocking_dependencies"]) or "-"
        reason = dec["reasons"][0]
        if len(reason) > 120:
            reason = reason[:117] + "…"
        lines.append(
            f"| `{dec['instance_id']}` | {dec['self_grade_at_eval_cn']} | "
            f"**{dec['verdict_cn']}** | {timing} | {remaining_text} | {blockers} | {reason} |"
        )
    lines.append("")

    summary = result.summary
    lines.append("## 4. 可调度集合与交接请求结论")
    lines.append("")
    lines.append(f"- 可调度（门禁放行）实例集合：{', '.join(f'`{i}`' for i in summary['schedulable_instances'])}")
    lines.append(f"- 拦截实例清单：{', '.join(f'`{i}`' for i in summary['blocked_instances'])}")
    counts = summary["request_conclusion_counts"]
    lines.append(f"- 交接请求 {summary['total_requests']} 个：即时调度 {counts.get('scheduled', 0)}、"
                 f"排队 {counts.get('queued', 0)}、拦截 {counts.get('blocked', 0)}")
    lines.append("")
    lines.append("| 顺序 | 请求 | 提交时刻 | 目标实例 | 结论 | 排队至/剩余 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for req in result.requests:
        extra = ""
        if req["conclusion"] == "queued":
            extra = f"排队至 {req.get('queue_until_iso')}（{req.get('queue_wait_seconds')}s）"
        elif req["conclusion"] == "blocked":
            extra = f"提交时距截止剩 {req.get('wait_remaining_at_submit')}s"
        else:
            extra = "即时交接"
        reason = req["reason"]
        if len(reason) > 100:
            reason = reason[:97] + "…"
        lines.append(
            f"| {req['seq']} | `{req['request_id']}` | {req['submit_iso']} | "
            f"`{req['target_instance']}` | {req['conclusion_cn']} | {extra} | {reason} |"
        )
    lines.append("")
    lines.append("## 5. 快照恢复")
    lines.append("")
    lines.append(f"- 本次快照版本：v{result.snapshot['snapshot_version']}；"
                 f"SQLite：`{result.paths.get('db', '')}`；快照文件：`{result.paths.get('snapshot', '')}`")
    lines.append("- 重启恢复入口：`python3 station_pipeline.py restore`，"
                 "从 SQLite `snapshots` 表读取最新版本并校验单调性与裁决不变量。")
    lines.append("")
    return "\n".join(lines)


def console_summary(result) -> str:
    s = result.summary
    out: list[str] = []
    out.append("=" * 72)
    out.append("建材再利用检测站 · 交接门禁流水线运行摘要")
    out.append("=" * 72)
    out.append(f"seed={result.sample['seed']}  观测接受={len(result.observations)}  "
               f"错误跳过={len(result.errors)}  弃用重复/冲突={len(result.dropped)}")
    out.append(f"快照版本 v{result.snapshot['snapshot_version']}")
    out.append("-" * 72)
    for dec in result.decisions:
        grade = dec["self_grade_at_eval_cn"]
        tag = "放行" if dec["verdict"] == "released" else "拦截"
        extra = ""
        if dec["verdict"] == "blocked":
            extra = f" 剩余等待={dec.get('wait_remaining_seconds')}s 阻塞={dec['blocking_dependencies']}"
        else:
            extra = f" 就绪时刻={dec['released_iso']} 余量={dec.get('release_margin_seconds')}s"
        out.append(f"[{tag}] {dec['instance_id']:<18} 自身分级={grade:<4}{extra}")
    out.append("-" * 72)
    out.append(f"可调度集合: {s['schedulable_instances']}")
    out.append(f"拦截清单  : {s['blocked_instances']}")
    c = s["request_conclusion_counts"]
    out.append(f"交接请求  : 共{s['total_requests']} 调度={c.get('scheduled',0)} "
               f"排队={c.get('queued',0)} 拦截={c.get('blocked',0)}")
    out.append("=" * 72)
    return "\n".join(out)


def write_all_reports(result, outdir: str | Path) -> dict[str, str]:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    artifacts = {
        "samples": outdir / f"samples_seed{result.sample['seed']}.json",
        "normalization_errors": outdir / "normalization_errors.json",
        "dedup_groups": outdir / "dedup_groups.json",
        "dedup_dropped": outdir / "dedup_dropped.json",
        "window_stats": outdir / "window_stats.json",
        "grades": outdir / "grades.json",
        "gate_decisions": outdir / "gate_decisions.json",
        "handover_queue": outdir / "handover_queue.json",
        "snapshot": Path(result.paths["snapshot"]),
    }
    write_json(artifacts["samples"], result.sample)
    write_json(artifacts["normalization_errors"],
               [e.to_dict() for e in result.errors])
    write_json(artifacts["dedup_groups"], result.groups)
    write_json(artifacts["dedup_dropped"], result.dropped)
    write_json(artifacts["window_stats"], result.windows)
    write_json(artifacts["grades"], result.grades)
    write_json(artifacts["gate_decisions"], result.decisions)
    write_json(artifacts["handover_queue"], {
        "summary": result.summary, "requests": result.requests,
    })
    write_json(artifacts["snapshot"], result.snapshot)
    report_path = outdir / "report.md"
    report_path.write_text(build_markdown_report(result), encoding="utf-8")
    paths["report"] = str(report_path)
    for key, path in artifacts.items():
        paths[key] = str(path)
    return paths
