"""梯度冲突诊断报告生成。"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .manifest import load_manifest


def _sparkline(values: list[float], width: int = 24) -> str:
    if not values:
        return ""
    blocks = "▁▂▃▄▅▆▇█"
    low, high = min(values), max(values)
    span = high - low
    if span < 1e-12:
        return blocks[0] * min(width, len(values))
    step = max(1, len(values) // width)
    picked = values[::step][:width]
    return "".join(blocks[min(int((value - low) / span * (len(blocks) - 1)), len(blocks) - 1)] for value in picked)


def _loss_curves(round_logs: list[dict], tasks: list[str]) -> dict[str, list[float]]:
    curves = defaultdict(list)
    for log in round_logs:
        for task in tasks:
            curves[task].append(log["losses"][task])
    return dict(curves)


def _weight_curves(round_logs: list[dict], tasks: list[str]) -> dict[str, list[float]]:
    curves = defaultdict(list)
    for log in round_logs:
        for task in tasks:
            curves[task].append(log["post_update_weights"][task])
    return dict(curves)


def worst_pairs(round_logs: list[dict], top_k: int = 5) -> list[dict]:
    aggregated: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"conflict_sum": 0.0, "max": 0.0, "rounds": 0, "cosine_sum": 0.0}
    )
    for log in round_logs:
        for pair in log["conflict"]["pair_conflicts"]:
            key = (pair["task_a"], pair["task_b"])
            entry = aggregated[key]
            entry["conflict_sum"] += pair["conflict"]
            entry["cosine_sum"] += pair["cosine"]
            entry["max"] = max(entry["max"], pair["conflict"])
            entry["rounds"] += 1
    rows = []
    for (task_a, task_b), entry in aggregated.items():
        rows.append(
            {
                "task_a": task_a,
                "task_b": task_b,
                "mean_conflict": round(entry["conflict_sum"] / entry["rounds"], 6),
                "max_conflict": round(entry["max"], 6),
                "mean_cosine": round(entry["cosine_sum"] / entry["rounds"], 6),
                "rounds": entry["rounds"],
            }
        )
    rows.sort(key=lambda item: item["mean_conflict"], reverse=True)
    return rows[:top_k]


def build_report_data(dynamic_manifest: dict, uniform_manifest: dict | None) -> dict:
    round_logs = dynamic_manifest["results"]["round_logs"]
    tasks = list(round_logs[0]["conflict"]["task_names"])
    loss_curves = _loss_curves(round_logs, tasks)
    weight_curves = _weight_curves(round_logs, tasks)
    pairs = worst_pairs(round_logs)

    comparison = None
    if uniform_manifest is not None:
        uniform_logs = uniform_manifest["results"]["round_logs"]
        uniform_loss = _loss_curves(uniform_logs, tasks)
        comparison = {
            "dynamic_final_validation": dynamic_manifest["results"]["final_validation"],
            "uniform_final_validation": uniform_manifest["results"]["final_validation"],
            "dynamic_general_retention": dynamic_manifest["results"]["general_qa_retention"],
            "uniform_general_retention": uniform_manifest["results"]["general_qa_retention"],
            "per_task_loss_delta": {
                task: {
                    "dynamic_first": loss_curves[task][0],
                    "dynamic_last": loss_curves[task][-1],
                    "uniform_first": uniform_loss[task][0],
                    "uniform_last": uniform_loss[task][-1],
                    "dynamic_drop": round(loss_curves[task][0] - loss_curves[task][-1], 6),
                    "uniform_drop": round(uniform_loss[task][0] - uniform_loss[task][-1], 6),
                }
                for task in tasks
            },
        }

    return {
        "run_name": dynamic_manifest["run_name"],
        "seed": dynamic_manifest["seed"],
        "freeze_base": dynamic_manifest["freeze_base"],
        "base_model_status": dynamic_manifest["base_model_status"],
        "tasks": tasks,
        "worst_pairs": pairs,
        "loss_curves": loss_curves,
        "weight_curves": weight_curves,
        "shelving_events": [
            {
                "round_index": log["round_index"],
                "newly_shelved": _newly_shelved(dynamic_manifest, log),
                "shelved_tasks": log["shelved_tasks"],
            }
            for log in round_logs
        ],
        "comparison": comparison,
        "final_validation": dynamic_manifest["results"]["final_validation"],
        "general_qa_retention": dynamic_manifest["results"]["general_qa_retention"],
    }


def _newly_shelved(manifest: dict, log: dict) -> list[str]:
    history = manifest["results"]["sampler_state"]["weight_history"]
    for entry in history:
        if entry["round_index"] == log["round_index"]:
            return entry.get("newly_shelved", [])
    return []


def render_markdown(report_data: dict) -> str:
    lines = [
        "# 梯度冲突诊断报告",
        "",
        f"- 运行名称: `{report_data['run_name']}`",
        f"- 随机种子: `{report_data['seed']}`",
        f"- 基座模型状态: `{report_data['base_model_status']}`（freeze_base={report_data['freeze_base']}）",
        f"- 训练任务: {', '.join(report_data['tasks'])}",
        "",
        "## 冲突最严重的任务对",
        "",
        "| 任务 A | 任务 B | 平均冲突强度 | 峰值冲突 | 平均余弦 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for pair in report_data["worst_pairs"]:
        lines.append(
            f"| {pair['task_a']} | {pair['task_b']} | {pair['mean_conflict']} | "
            f"{pair['max_conflict']} | {pair['mean_cosine']} |"
        )

    lines.extend(["", "## 逐任务损失曲线", ""])
    for task, values in report_data["loss_curves"].items():
        lines.append(f"- `{task}`: {_sparkline(values)} 首值={values[0]:.4f} 末值={values[-1]:.4f}")

    lines.extend(["", "## 任务权重演变", ""])
    for task, values in report_data["weight_curves"].items():
        lines.append(
            f"- `{task}`: {_sparkline(values)} 首权={values[0]:.4f} 末权={values[-1]:.4f}"
        )

    lines.extend(["", "## 课程暂存事件", ""])
    events = [event for event in report_data["shelving_events"] if event["newly_shelved"]]
    if events:
        for event in events:
            lines.append(f"- 第 {event['round_index']} 轮暂存: {', '.join(event['newly_shelved'])}")
    else:
        lines.append("- 本轮训练没有任务触发连续超阈暂存")

    lines.extend(["", "## 验证指标与通用问答保持率", ""])
    for task, metric in report_data["final_validation"].items():
        lines.append(f"- `{task}`: loss={metric['loss']:.4f} accuracy={metric['accuracy']:.4f} n={metric['count']}")
    lines.append(f"- 通用问答保持率: **{report_data['general_qa_retention']['retention_ratio']:.4f}**")

    comparison = report_data["comparison"]
    if comparison is not None:
        lines.extend(["", "## 动态重加权 vs 均匀采样消融", "",
                      "| 任务 | 动态末损失 | 均匀末损失 | 动态下降 | 均匀下降 |",
                      "| --- | --- | --- | --- | --- |"])
        for task, delta in comparison["per_task_loss_delta"].items():
            lines.append(
                f"| {task} | {delta['dynamic_last']:.4f} | {delta['uniform_last']:.4f} | "
                f"{delta['dynamic_drop']:.4f} | {delta['uniform_drop']:.4f} |"
            )
        lines.extend(
            [
                "",
                f"- 动态重加权通用保持率: {comparison['dynamic_general_retention']['retention_ratio']:.4f}",
                f"- 均匀采样通用保持率: {comparison['uniform_general_retention']['retention_ratio']:.4f}",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def write_reports(dynamic_manifest_path: str | Path, output_dir: str | Path,
                  uniform_manifest_path: str | Path | None = None) -> dict:
    dynamic_manifest = load_manifest(dynamic_manifest_path)
    uniform_manifest = load_manifest(uniform_manifest_path) if uniform_manifest_path else None
    report_data = build_report_data(dynamic_manifest, uniform_manifest)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "diagnostic_report.json"
    md_path = output_dir / "diagnostic_report.md"
    json_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report_data), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "data": report_data}
