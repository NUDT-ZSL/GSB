"""Validation-loss curves (CSV/SVG) and the configuration comparison report."""

from __future__ import annotations

import csv
import json
import os

from .metrics import summarize


def write_loss_curves(metric_dir: str, train_results: list[dict]) -> None:
    os.makedirs(metric_dir, exist_ok=True)
    csv_path = os.path.join(metric_dir, "validation_loss_curves.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["experiment", "epoch", "train_loss", "val_loss", "val_per_step"])
        for result in train_results:
            for point in result["history"]:
                writer.writerow([result["name"], point["epoch"],
                                 f"{point['train_loss']:.6f}",
                                 f"{point['val_loss']:.6f}",
                                 json.dumps(point["val_per_step"], sort_keys=True)])
    svg_path = os.path.join(metric_dir, "validation_loss_curves.svg")
    with open(svg_path, "w", encoding="utf-8") as handle:
        handle.write(_loss_svg(train_results))


def _loss_svg(train_results: list[dict]) -> str:
    width, height, pad = 760, 420, 60
    epochs = max(len(r["history"]) for r in train_results)
    all_losses = [p["val_loss"] for r in train_results for p in r["history"]]
    lo, hi = min(all_losses), max(all_losses)
    span = max(hi - lo, 1e-6)
    colors = ["#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c"]

    def x_pos(epoch):
        return pad + (epoch - 1) * (width - 2 * pad) / max(epochs - 1, 1)

    def y_pos(loss):
        return height - pad - (loss - lo) / span * (height - 2 * pad)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             f'<text x="{width/2}" y="30" text-anchor="middle" font-size="18" font-family="monospace">validation loss by configuration</text>']
    for i in range(5):
        y = pad + i * (height - 2 * pad) / 4
        value = hi - i * span / 4
        parts.append(f'<line x1="{pad}" y1="{y:.1f}" x2="{width-pad}" y2="{y:.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{pad-8}" y="{y+4:.1f}" text-anchor="end" font-size="11" font-family="monospace">{value:.3f}</text>')
    for epoch in range(1, epochs + 1):
        x = x_pos(epoch)
        parts.append(f'<text x="{x:.1f}" y="{height-pad+20}" text-anchor="middle" font-size="11" font-family="monospace">{epoch}</text>')
    for idx, result in enumerate(train_results):
        color = colors[idx % len(colors)]
        points = " ".join(f"{x_pos(p['epoch']):.1f},{y_pos(p['val_loss']):.1f}"
                          for p in result["history"])
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{points}"/>')
        last = result["history"][-1]
        parts.append(f'<circle cx="{x_pos(last['epoch']):.1f}" cy="{y_pos(last['val_loss']):.1f}" r="4" fill="{color}"/>')
        parts.append(f'<text x="{x_pos(last['epoch'])+8:.1f}" y="{y_pos(last['val_loss'])+4:.1f}" font-size="12" font-family="monospace" fill="{color}">{result["name"]}</text>')
    parts.append(f'<text x="{width/2}" y="{height-10}" text-anchor="middle" font-size="12" font-family="monospace">epoch</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def build_report(cfg: dict, train_results: list[dict], score_summary: dict,
                 volatility: list[dict], recommended: str, gap_notes: str) -> str:
    lines = [
        "# DNS 域名领域自适应配置对比报告",
        "",
        f"- 固定种子: `{cfg['seed']}`，纯本地 NumPy 实现，无外部网络/模型依赖",
        f"- 推荐配置: **{recommended}**",
        "",
        "## 1. 各配置验证损失",
        "",
        "| 配置 | 窗口 | 预测步长 k | 训练窗口数 | 最终验证损失 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for result in train_results:
        lines.append(
            f"| {result['name']} | {result['window']} | "
            f"{','.join(map(str, result['k_list']))} | {result['n_train_windows']} | "
            f"{result['final_val_loss']:.6f} |")
    lines += ["", "完整逐轮曲线见 `results/metrics/validation_loss_curves.csv` 与 "
              "`results/metrics/validation_loss_curves.svg`。", "",
              "## 2. 困惑度分布与区分度", "",
              "| 配置 | 正常PP中位数 | 异常PP中位数 | 正常PP均值 | 异常PP均值 | 均值差距 | ROC-AUC | KS |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, summary in score_summary.items():
        lines.append(
            f"| {name} | {summary['normal']['median']:.3f} | {summary['anomaly']['median']:.3f} | "
            f"{summary['normal']['mean']:.3f} | {summary['anomaly']['mean']:.3f} | "
            f"{summary['mean_pp_gap']:.3f} | {summary['auc']:.4f} | {summary['ks']:.4f} |")
    lines += ["", "## 3. 推荐配置与差距来源", "", gap_notes, "",
              "## 4. 跨配置名次波动最大的域名", "",
              "| 域名 | 最前/最后名次 | 名次极差 | 各配置名次 |",
              "| --- | --- | --- | --- |"]
    for item in volatility:
        ranks = ", ".join(f"{exp}={rank}" for exp, rank in sorted(item["ranks"].items()))
        lines.append(f"| {item['domain']} | {item['min_rank']}/{item['max_rank']} | "
                     f"{item['rank_range']} | {ranks} |")
    lines += ["", "## 5. 复现方式", "",
              "```bash",
              "python main.py run-all --config configs/config.json",
              "python main.py verify --config configs/config.json",
              "```", ""]
    return "\n".join(lines)


def write_report(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def write_summary_json(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False, default=_json_default)


def _json_default(value):
    if isinstance(value, float):
        return value
    raise TypeError(f"not serializable: {type(value)}")

