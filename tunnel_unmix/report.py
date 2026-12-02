"""结构化核验报告的构建、范围校验与 JSON/Markdown 输出。"""

from __future__ import annotations

import json
import math
import os
from typing import Any

from . import SCHEMA_VERSION
from .errors import ReportError


REQUIRED_TOP_LEVEL = [
    "schema_version", "tool", "seed", "mode", "sample", "validation",
    "estimation", "unmix", "statistics", "edge", "grading",
    "reproducibility", "artifact_files",
]


def _round(value: Any, digits: int = 6) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return round(value, digits)
    if isinstance(value, dict):
        return {k: _round(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round(v, digits) for v in value]
    return value


def build_report(*, cfg: dict, manifest: dict, validation_checks: list[dict],
                 est: Any, unmix: Any, element_rows: list[dict],
                 region_stats: dict, edge: dict, grading: dict,
                 repro: dict, artifact_files: dict) -> dict:
    c_count = len(manifest["channel_ids"])
    matrix_true = np_list(manifest["matrix_true"])
    matrix_est = est.matrix.tolist()

    abs_errors = [row["abs_error"] for row in element_rows]
    matrix_rmse = math.sqrt(sum((row["abs_error"]) ** 2 for row in element_rows)
                            / max(1, len(element_rows)))
    gain_true = manifest["gains_true"]
    gain_est = est.gains.tolist()
    gain_abs = [abs(a - b) for a, b in zip(gain_true, gain_est)]

    report = {
        "schema_version": SCHEMA_VERSION,
        "tool": "tunnel-unmix-pipeline",
        "tool_version": "1.0.0",
        "mode": cfg.get("mode", "single"),
        "seed": int(cfg["seed"]),
        "config": {
            "regularization_strength": float(cfg["unmix"]["regularization_strength"]),
            "condition_limit": float(cfg["estimation"]["condition_limit"]),
            "grading_thresholds": cfg["grading"],
            "edge_contrast_drop_limit": float(cfg["edge"]["contrast_drop_limit"]),
        },
        "sample": {
            "schema": manifest["schema"],
            "bundle_schema": manifest["schema"],
            "channel_count": c_count,
            "channel_ids": manifest["channel_ids"],
            "channels": manifest["channels"],
            "bit_depth": manifest["bit_depth"],
            "bit_depth_max": manifest["bit_depth_max"],
            "shape": manifest["shape"],
            "geometry": manifest["geometry"],
            "dark_readings": manifest["dark_readings"],
            "leak": manifest["leak"],
            "regions": manifest["regions"],
            "generation_stats": manifest.get("generation_stats", {}),
        },
        "validation": {
            "ok": True,
            "checks": validation_checks,
            "offset_measured_px": list(est.offset_used),
        },
        "estimation": {
            "method": "NNLS(非负最小二乘) + 逐行和归一；A=diag(gain)@T",
            "matrix_true": _round(matrix_true, 8),
            "matrix_estimated": _round(matrix_est, 8),
            "gains_true": _round(gain_true, 6),
            "gains_estimated": _round(gain_est, 6),
            "gain_abs_error_max": _round(max(gain_abs), 8),
            "gain_abs_error_mean": _round(sum(gain_abs) / len(gain_abs), 8),
            "matrix_element_error": {
                "max_abs": _round(max(abs_errors), 8),
                "mean_abs": _round(sum(abs_errors) / len(abs_errors), 8),
                "rmse": _round(matrix_rmse, 8),
            },
            "elementwise": _round(element_rows, 8),
            "condition_number_raw": _round(est.condition_raw, 6),
            "condition_number_matrix": _round(est.condition_matrix, 6),
            "condition_limit": float(cfg["estimation"]["condition_limit"]),
            "nnls_iterations": est.nnls_iterations,
            "nnls_relative_residual": _round(est.nnls_residual, 8),
            "row_sum_check": [
                {"channel": cid, "row_sum_estimated": _round(float(est.matrix[c].sum()), 12)}
                for c, cid in enumerate(manifest["channel_ids"])
            ],
        },
        "unmix": {
            "method": "岭正则逆（增益归一化空间）",
            "regularization_strength": float(unmix.strength),
            "lambda_value": _round(unmix.lambda_value, 8),
            "clip_range": [unmix.clip_min, unmix.clip_max],
            "truncated_pixels": {
                "below_zero": unmix.below_zero,
                "above_max": unmix.above_max,
                "total": unmix.truncated_total,
                "per_channel": unmix.truncated_per_channel,
                "total_possible_channel_pixels": c_count * int(manifest["shape"][0])
                * int(manifest["shape"][1]),
            },
            "residual_operator_offdiag_mass": _round(
                [float(np_sum_abs_offdiag_row(unmix.residual_operator, c))
                 for c in range(c_count)], 6),
            "regularization_tradeoff": _round(unmix.tradeoff, 6),
        },
        "statistics": region_stats,
        "edge": {
            "contrast_drop_limit": edge["contrast_drop_limit"],
            "max_contrast_drop": _round(edge["max_contrast_drop"], 6),
            "flagged": edge["flagged"],
            "flag_reason": edge["flag_reason"],
            "gradient_mean_after_before_ratio": _round(edge["gradient_mean_ratio"], 6),
        "detail_preservation_gradient_vs_clean": _round(
            edge.get("detail_preservation_gradient_vs_clean"), 6),
        "detail_preservation_contrast_vs_clean": _round(
            edge.get("detail_preservation_contrast_vs_clean"), 6),
        "min_detail_preservation_contrast": _round(
            edge.get("min_detail_preservation_contrast"), 6),
            "worst_contrast_drop": _round(edge["worst_contrast_drop"], 6)
            if edge["worst_contrast_drop"] is not None else None,
            "segments": _round(edge["segments"], 6),
        },
        "grading": grading,
        "reproducibility": repro,
        "artifact_files": artifact_files,
    }
    return report


def np_list(value: Any) -> list:
    if hasattr(value, "tolist"):
        return value.tolist()
    return list(value)


def np_sum_abs_offdiag_row(matrix: Any, row: int) -> float:
    import numpy as np
    arr = np.asarray(matrix, dtype=float)
    total = float(np.abs(arr[row]).sum() - abs(arr[row, row]))
    return total


def validate_report(report: dict) -> None:
    """报告字段完整性与数值声明范围校验；失败抛 E_REPORT。"""
    for key in REQUIRED_TOP_LEVEL:
        if key not in report:
            raise ReportError(f"核验报告缺少必需顶层字段: {key}", field=key)
    if not isinstance(report.get("seed"), int):
        raise ReportError("report.seed 必须是整数", field="seed")

    sample = report["sample"]
    ids = sample.get("channel_ids")
    if not isinstance(ids, list) or len(ids) < 4 or len(set(ids)) != len(ids):
        raise ReportError("sample.channel_ids 至少 4 个且唯一",
                          field="sample.channel_ids")
    c_count = len(ids)
    bd = sample.get("bit_depth")
    if bd not in (8, 10, 12, 16):
        raise ReportError(f"sample.bit_depth 越界: {bd}", field="sample.bit_depth")

    est = report["estimation"]
    for name in ("matrix_true", "matrix_estimated"):
        mat = est.get(name)
        if not (isinstance(mat, list) and len(mat) == c_count
                and all(isinstance(row, list) and len(row) == c_count for row in mat)):
            raise ReportError(f"estimation.{name} 必须是 {c_count}×{c_count} 矩阵",
                              field=f"estimation.{name}")
        for r_i, row in enumerate(mat):
            for c_i, value in enumerate(row):
                if not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ReportError(
                        f"estimation.{name}[{r_i}][{c_i}] 非有限数值",
                        field=f"estimation.{name}[{r_i}][{c_i}]")
    cond = est.get("condition_number_raw")
    if not isinstance(cond, (int, float)) or not (0 < cond < 1e9):
        raise ReportError(f"条件数超出声明范围: {cond}",
                          field="estimation.condition_number_raw")
    elem = est.get("elementwise")
    if not isinstance(elem, list) or len(elem) != c_count * c_count:
        raise ReportError(
            f"elementwise 记录数应为 {c_count * c_count}",
            field="estimation.elementwise")
    for row in elem:
        if row.get("abs_error", -1) < 0:
            raise ReportError("矩阵元素绝对误差不能为负",
                              field="estimation.elementwise[*].abs_error")

    unmix = report["unmix"]
    trunc = unmix.get("truncated_pixels", {})
    per_channel = trunc.get("per_channel")
    if not isinstance(per_channel, list) or len(per_channel) != c_count:
        raise ReportError("truncated_pixels.per_channel 长度必须等于通道数",
                          field="unmix.truncated_pixels.per_channel")
    if sum(per_channel) != trunc.get("total"):
        raise ReportError("截断像素总数与逐通道计数之和不一致",
                          field="unmix.truncated_pixels.total")
    max_possible = trunc.get("total_possible_channel_pixels", 0)
    if trunc.get("total", 0) < 0 or trunc["total"] > max_possible:
        raise ReportError("截断像素计数超出声明范围",
                          field="unmix.truncated_pixels.total")

    stats = report["statistics"].get("regions", {})
    if not isinstance(stats, dict) or not stats:
        raise ReportError("statistics.regions 不能为空", field="statistics.regions")
    for rid, region_stat in stats.items():
        for pair in region_stat.get("correlation_pairs", []):
            for key in ("r_before", "r_after", "r_clean"):
                value = pair.get(key)
                if value is not None and not (-1.0001 <= float(value) <= 1.0001):
                    raise ReportError(
                        f"相关系数 {key}={value} 超出 [-1,1] 声明范围 "
                        f"(region={rid}, pair={pair.get('pair')})",
                        field=f"statistics.regions.{rid}.correlation_pairs.{key}")
        for noise in region_stat.get("noise", []):
            amp = noise.get("noise_amplification")
            if amp is None or not (0 < float(amp) < 100):
                raise ReportError(
                    f"噪声放大比越界: {amp} (region={rid})",
                    field=f"statistics.regions.{rid}.noise.noise_amplification")

    edge = report["edge"]
    if not isinstance(edge.get("segments"), list) or not edge["segments"]:
        raise ReportError("edge.segments 不能为空", field="edge.segments")
    worst = edge.get("worst_contrast_drop")
    if worst is not None:
        drop = worst.get("contrast_drop_ratio")
        if drop is None or not (0.0 <= float(drop) <= 2.0):
            raise ReportError(f"边缘对比度下降幅度越界: {drop}",
                              field="edge.worst_contrast_drop.contrast_drop_ratio")

    grading = report["grading"]
    for entry in grading.get("entries", []):
        if entry.get("grade") not in ("L1", "L2", "L3"):
            raise ReportError(f"分级条目级别非法: {entry.get('grade')}",
                              field="grading.entries[*].grade")
        if not (1 <= int(entry.get("grade_level", 0)) <= 3):
            raise ReportError("分级 grade_level 必须在 1..3",
                              field="grading.entries[*].grade_level")
    if grading.get("max_grade_level", 0) not in (0, 1, 2, 3):
        raise ReportError("grading.max_grade_level 越界",
                          field="grading.max_grade_level")

    repro = report.get("reproducibility", {})
    if repro.get("double_run") and repro.get("identical") is not True:
        raise ReportError("同一固定种子两次运行的逐项一致性对照未通过",
                          field="reproducibility.identical")
    for item in repro.get("item_by_item", []):
        if item.get("equal") is not True:
            raise ReportError(
                f"复现性对照项不一致: {item.get('item')}",
                field=f"reproducibility.item_by_item.{item.get('item')}")


def write_json(path: str, report: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_partial_report(path: str, report: dict, error: Exception) -> None:
    """报告校验/写入失败时保留已构建的部分报告与错误信息。"""
    partial = dict(report)
    partial["_partial"] = True
    partial["_write_error"] = {
        "code": getattr(error, "code", "E_REPORT"),
        "message": str(error),
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(partial, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_markdown(path: str, report: dict) -> None:
    lines: list[str] = []
    add = lines.append
    add("# 隧道多通道扫描串扰解混核验报告")
    add("")
    add(f"- 报告版本: `{report['schema_version']}`")
    add(f"- 固定种子: `{report['seed']}`；模式: `{report['mode']}`")
    add(f"- 通道: {report['sample']['channel_count']} 个 -> "
        + ", ".join(f"`{cid}`" for cid in report["sample"]["channel_ids"]))
    add(f"- 位深: {report['sample']['bit_depth']}bit "
        f"(上限 {report['sample']['bit_depth_max']})；"
        f"几何尺寸 {report['sample']['shape']}")
    geo = report["sample"]["geometry"]
    add(f"- 色卡-扫描偏移(声明/实测): "
        f"{geo['card_to_scan_offset_px']} / "
        f"{report['validation']['offset_measured_px']} px；"
        f"容差 {geo['align_tolerance_px']} px")
    add("")
    add("## 1. 矩阵估计与真值比对")
    est = report["estimation"]
    add(f"- 条件数(原始 A): {est['condition_number_raw']:.4f}；"
        f"矩阵 M: {est['condition_number_matrix']:.4f}；"
        f"配置上限: {est['condition_limit']}")
    add(f"- 矩阵元素误差: max={est['matrix_element_error']['max_abs']:.6f}, "
        f"mean={est['matrix_element_error']['mean_abs']:.6f}, "
        f"RMSE={est['matrix_element_error']['rmse']:.6f}")
    add(f"- 增益误差 max={est['gain_abs_error_max']:.6f}, "
        f"mean={est['gain_abs_error_mean']:.6f}")
    add("")
    add("真值矩阵 T（行=观测通道，列=源通道）:")
    add("")
    add(_matrix_md(est["matrix_true"], report["sample"]["channel_ids"]))
    add("")
    add("估计矩阵 M:")
    add("")
    add(_matrix_md(est["matrix_estimated"], report["sample"]["channel_ids"]))
    add("")
    add("## 2. 正则解混与截断")
    unmix = report["unmix"]
    add(f"- 正则强度 strength={unmix['regularization_strength']}，"
        f"实际 λ={unmix['lambda_value']:.6f}")
    add(f"- 位深限幅区间 [{unmix['clip_range'][0]}, {unmix['clip_range'][1]}]；"
        f"截断像素 total={unmix['truncated_pixels']['total']} "
        f"(负值 {unmix['truncated_pixels']['below_zero']}, "
        f"越上限 {unmix['truncated_pixels']['above_max']})，"
        f"逐通道 {unmix['truncated_pixels']['per_channel']}")
    add("")
    add("正则强度取舍（去除率↑ 与噪声增益↓ 的权衡）:")
    add("")
    add("| strength | λ | 串扰去除率 | 噪声增益RMS | 残余泄漏质量 |")
    add("|---|---|---|---|---|")
    for row in unmix["regularization_tradeoff"]:
        add(f"| {row['strength']} | {row['lambda'] if row['lambda'] is not None else '-'} "
            f"| {row['removal_rate']:.4f} | {row['noise_gain_rms']:.4f} "
            f"| {row['residual_leak_mass']:.4f} |"
            if row.get("solve_ok") else f"| {row['strength']} | 求解失败 | | | |")
    add("")
    add("## 3. 平坦区相关系数与噪声放大（按通道对/区域）")
    for rid, stat in report["statistics"]["regions"].items():
        add(f"### 区域 `{rid}`（{stat['kind']}，bbox={stat['bbox']}）")
        add("")
        add("| 通道对 | r 校正前 | r 校正后 | r 干净真值 | \\|r\\|下降 |")
        add("|---|---|---|---|---|")
        for p in stat["correlation_pairs"]:
            clean = f"{p['r_clean']:.4f}" if p.get("r_clean") is not None else "-"
            add(f"| {p['pair']} | {p['r_before']:.4f} | {p['r_after']:.4f} "
                f"| {clean} | {p['abs_reduction']:.4f} |")
        add("")
        add("| 通道 | 噪声std前 | 噪声std后 | 噪声放大比 | 对干净图比值 |")
        add("|---|---|---|---|---|")
        for n in stat["noise"]:
            clean_std = f"{n['std_clean']:.2f}" if "std_clean" in n else "-"
            amp_clean = f"{n['amp_vs_clean']:.3f}" if "amp_vs_clean" in n else "-"
            add(f"| {report['sample']['channel_ids'][n['channel_index']]} "
                f"| {n['std_before']:.2f} | {n['std_after']:.2f} "
                f"| {n['noise_amplification']:.3f} | {amp_clean} |")
        add("")
    add("## 4. 裂缝边缘带细节保持")
    edge = report["edge"]
    add(f"- 对比度下降限度: {edge['contrast_drop_limit']}；"
        f"实测最大下降: {edge['max_contrast_drop']:.4f}；"
        f"区域标记: **{'是（需复核）' if edge['flagged'] else '否（通过）'}**")
    if edge.get("detail_preservation_contrast_vs_clean") is not None:
        add(f"- 相对干净真值的细节保持率: 梯度 "
            f"{edge['detail_preservation_gradient_vs_clean']:.4f}，"
            f"局部对比度均值 {edge['detail_preservation_contrast_vs_clean']:.4f} "
            f"(最差片段通道 {edge.get('min_detail_preservation_contrast'):.4f})，"
            f"接近 1 表示未发生过度平滑")
    worst = edge.get("worst_contrast_drop")
    if worst:
        add(f"- 下降最大片段: `{worst['segment_id']}` 通道 `{worst['channel']}` "
            f"bbox={worst['bbox']}；对比度前={worst['contrast_before']:.2f}，"
            f"后={worst['contrast_after']:.2f}，"
            f"下降率={worst['contrast_drop_ratio']:.4f}")
    add("")
    add("| 片段 | 通道 | 梯度前 | 梯度后 | 梯度相对变化 | 对比度前 | 对比度后 | 对比度下降 |")
    add("|---|---|---|---|---|---|---|---|")
    for row in edge["segments"]:
        add(f"| {row['segment_id']} | {row['channel']} | {row['gradient_before']:.2f} "
            f"| {row['gradient_after']:.2f} | {row['gradient_rel_change']:+.3f} "
            f"| {row['contrast_before']:.2f} | {row['contrast_after']:.2f} "
            f"| {row['contrast_drop_ratio']:.4f} |")
    add("")
    add("## 5. 分级核验清单")
    grading = report["grading"]
    add(f"- 级别计数: {grading['grade_counts']}；最高级别: **{grading['max_grade']}**")
    add("")
    if grading["entries"]:
        add("| 级别 | 通道 | 区域 | 坐标范围 bbox | 残余泄漏 | 噪声放大 | 边缘下降 | 触发规则 |")
        add("|---|---|---|---|---|---|---|---|")
        for e in grading["entries"]:
            add(f"| {e['grade']} | {e['channel']} | {e['region_id']} "
                f"| {e['bbox']} | {e['residual_leak']} "
                f"| {e['noise_amplification']} "
                f"| {e['edge_contrast_drop'] if e['edge_contrast_drop'] is not None else '-'} "
                f"| {'; '.join(e['reasons'])} |")
    else:
        add("所有通道-区域均低于 L1 阈值，清单为空。")
    add("")
    add("## 6. 固定种子两次运行一致性对照")
    repro = report["reproducibility"]
    add(f"- 双跑对照: {'启用' if repro.get('double_run') else '未启用'}；"
        f"逐项一致: **{repro.get('identical')}**")
    add(f"- 运行 A 指纹: `{repro.get('run_a_digest')}`")
    add(f"- 运行 B 指纹: `{repro.get('run_b_digest')}`")
    add("")
    add("| 对照项 | 一致 | A 摘要 | B 摘要 |")
    add("|---|---|---|---|")
    for item in repro.get("item_by_item", []):
        add(f"| {item['item']} | {'是' if item['equal'] else '否'} "
            f"| `{item.get('digest_a','')}` | `{item.get('digest_b','')}` |")
    add("")
    add("## 7. 输出文件")
    for key, rel in report.get("artifact_files", {}).items():
        add(f"- `{key}`: `{rel}`")
    add("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _matrix_md(matrix: list[list[float]], ids: list[str]) -> str:
    header = "| 行\\列 | " + " | ".join(ids) + " |"
    sep = "|---" * (len(ids) + 1) + "|"
    rows = [header, sep]
    for i, row in enumerate(matrix):
        rows.append(f"| {ids[i]} | " + " | ".join(f"{v:.4f}" for v in row) + " |")
    return "\n".join(rows)
