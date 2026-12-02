"""Structured report assembly and Markdown rendering."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .attribution import attribute_findings


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_report(cfg, *, param_version: str, dataset_sha: str, identity: dict,
                 decomposition: list[dict], per_level: list[dict], metrics: dict,
                 extra: dict | None = None) -> dict[str, Any]:
    findings = attribute_findings(cfg, metrics, per_level)
    return {
        "report_schema": "cavity-bench.report/v1",
        "generated_at_utc": now_utc(),
        "tag": cfg.tag,
        "param_version": param_version,
        "dataset_sha256": dataset_sha,
        "config": cfg.canonical_dict(),
        "identity_baseline": identity,
        "decomposition": decomposition,
        "per_level": per_level,
        "metrics": metrics,
        "attribution": findings,
        "acceptance": {
            "edge_retention_min": cfg.metrics.edge_retention_min,
            "flat_amp_max": cfg.metrics.flat_amp_max,
            "edge_retention_actual": metrics["edge_gradient_retention"],
            "flat_amp_actual": metrics["flat_noise_amplification"],
            "pass": bool(metrics["overall_pass"] and identity["exact_match"]),
        },
        "extra": extra or {},
    }


def render_markdown(report: dict) -> str:
    m = report["metrics"]
    acc = report["acceptance"]
    lines: list[str] = []
    lines.append(f"# 腔体增强处理报告 — {report['tag']}")
    lines.append("")
    lines.append(f"- 生成时间 (UTC): {report['generated_at_utc']}")
    lines.append(f"- 参数版本: `{report['param_version'][:16]}`")
    lines.append(f"- 数据指纹: `{report['dataset_sha256'][:16]}`")
    pcfg = report["config"]["pyramid"]
    lines.append(f"- 金字塔层数: {pcfg['levels']}，缩放因子: {pcfg['scale_factor']}，"
                 f"边界处理: {pcfg['boundary']}")
    lines.append("")
    lines.append("## 验收指标")
    lines.append("")
    lines.append("| 指标 | 实际值 | 阈值/基线 | 结论 |")
    lines.append("|---|---:|---:|:---:|")
    edge_ok = "✅ 达标" if m["edge_retention_pass"] else "❌ 偏低"
    flat_ok = "✅ 达标" if m["flat_amp_pass"] else "❌ 偏高"
    id_ok = "✅ 逐像素一致" if report["identity_baseline"]["exact_match"] else "❌ 不一致"
    lines.append(f"| 掩码内边缘梯度保持率 | {m['edge_gradient_retention']:.4f} | "
                 f"≥ {acc['edge_retention_min']} | {edge_ok} |")
    lines.append(f"| 平坦区相对干净参考局部方差放大比 | {m['flat_noise_amplification']:.4f} | "
                 f"≤ {acc['flat_amp_max']} | {flat_ok} |")
    lines.append(f"| 无增益基线重构 vs 原图 | 差异像素 "
                 f"{report['identity_baseline']['differing_pixels']} | 0 | {id_ok} |")
    lines.append("")
    lines.append(f"输入原图参考值：边缘保持率 {m['edge_gradient_retention_input']:.3f}，"
                 f"平坦放大比 {m['flat_noise_amplification_input']:.3f}。")
    lines.append("")
    lines.append("## 逐级分解与滤波/增益统计")
    lines.append("")
    lines.append("| k | 尺寸 H×W | σs/σr/r | 平坦方差 前→后 | 噪声抑制比 | 边缘方差保留 | 平均增益 | 平坦带增益 | 边缘带增益 | 裁剪(下/上) |")
    lines.append("|---:|:---:|:---:|---:|---:|---:|---:|---:|---:|:---:|")
    for lv in report["per_level"]:
        bs = lv["bf_stats"]
        gr = lv["gain_record"]
        bf = lv["bf_params"]
        lines.append(
            f"| {lv['index']} | {bs['level_shape']['height']}×{bs['level_shape']['width']} "
            f"| {bf['sigma_spatial']:.1f}/{bf['sigma_range']:.1f}/{bf['radius']} "
            f"| {bs['flat_local_var_before']:.2f}→{bs['flat_local_var_after']:.2f} "
            f"| {bs['noise_suppression_factor']:.2f}× "
            f"| {bs['edge_variance_retention']:.3f} "
            f"| {gr['gain_mean']:.3f} "
            f"| {lv.get('flat_mean_gain', float('nan')):.3f} "
            f"| {lv.get('edge_mean_gain', float('nan')):.3f} "
            f"| {gr['n_clip_low']}/{gr['n_clip_high']} |"
        )
    lines.append("")
    lines.append("## 分解参数（尺度 / 尺寸 / 重采样）")
    lines.append("")
    for info in report["decomposition"]:
        lines.append(
            f"- k={info['level']}: 尺度 ×{info['scale']:g}，"
            f"近似 {info['approx_size']['height']}×{info['approx_size']['width']} → "
            f"{info['next_approx_size']['height']}×{info['next_approx_size']['width']}；"
            f"下采样 `{info['downsample']['method']}` "
            f"(σ={info['downsample']['gaussian_sigma']}, stride={info['downsample']['stride']}, "
            f"boundary={info['downsample']['boundary']})；"
            f"上采样 `{info['upsample']['method']}`。"
        )
    lines.append("")
    lines.append("## 归因与调参建议")
    lines.append("")
    for i, finding in enumerate(report["attribution"], start=1):
        lines.append(f"### {i}. [{finding['status']}] {finding['metric']} → "
                     f"归因：{finding['suspect_cause'] or '无'}")
        lines.append("")
        lines.append(f"- 证据：{finding['evidence']}")
        if finding.get("affected_levels"):
            brief = ", ".join(
                f"k={lv['level']}(抑制{lv['noise_suppression_factor']}×, "
                f"边缘保留{lv['edge_variance_retention']}, 平均增益{lv['mean_gain']})"
                for lv in finding["affected_levels"]
            )
            lines.append(f"- 涉及层级：{brief}")
        lines.append("- 建议方向：")
        for rec in finding["recommendation"]:
            lines.append(f"  - {rec}")
        lines.append(f"- 重跑范围：`{finding['rerun_scope']}`")
        lines.append("")
    lines.append("## 结论")
    lines.append("")
    if report["acceptance"]["pass"]:
        lines.append("两项业务阈值与基线恒等全部通过，该轮增强图可作为演示图取舍依据。")
    else:
        lines.append("仍有指标未达标，请按上方归因调整对应参数后重跑受影响层级，"
                     "并以局部重算/全量逐像素比对确认等价。")
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict, json_path: str | Path, md_path: str | Path) -> None:
    json_path = Path(json_path)
    md_path = Path(md_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    md_path.write_text(render_markdown(report), encoding="utf-8")
