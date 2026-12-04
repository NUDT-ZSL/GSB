"""结果序列化、中文 Markdown 报告与验收门禁判定。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np

from .config import FusionConfig


def jsonable(obj: Any) -> Any:
    """把 NumPy 标量/数组/ dataclass 安全转为 JSON 可序列化对象。"""
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8"
    )


def write_csv(path: Path, rows: Sequence[Dict[str, Any]], fieldnames: Sequence[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    if fieldnames is None:
        keys: List[str] = []
        for row in rows:
            for key in row.keys():
                if key not in keys:
                    keys.append(key)
        fieldnames = keys
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(jsonable(row))


def evaluate_acceptance(config: FusionConfig, evidence: Dict[str, Any]) -> Dict[str, Any]:
    """汇总全部验收条件，返回逐项检查与总判定。"""
    checks: List[Dict[str, Any]] = []

    def add(check_id: str, name: str, passed: bool, value: Any, threshold: str,
            detail: str = "") -> None:
        checks.append({
            "id": check_id, "name": name, "passed": bool(passed),
            "value": jsonable(value), "threshold": threshold, "detail": detail,
        })

    # 1. 金字塔无误差重构 + 尺寸基准
    exact = evidence["pyramid_exactness"]
    add("pyramid_exact", "拉普拉斯金字塔逐级/全图无误差重构",
        exact["all_levels_exact"],
        exact["full_reconstruction_max_abs_error"], "< 1e-10",
        "每级 A_l = D_l + Expand(A_{l+1}) 恒等核验")
    sizes_ok = evidence["sizes_match_generator"]
    add("pyramid_sizes", "各级金字塔尺寸与生成器预期一致", sizes_ok,
        evidence["actual_sizes"], "与 expected_pyramid_sizes 完全一致")

    # 2. 贡献占比与权重图求和一致
    contrib_ok = True
    contrib_detail: List[str] = []
    for stage, rows in evidence["contribution_rows"].items():
        for row in rows:
            err = max(row["share_vs_sum_err"], row["share_sum_err"], row["normalization_max_err"])
            if err >= 1e-12:
                contrib_ok = False
            contrib_detail.append(f"{stage} L{row['level']}: err={err:.2e}")
    add("contribution_consistency", "波段贡献占比与逐像素权重求和一致",
        contrib_ok, evidence["contribution_max_err"], "< 1e-12", "; ".join(contrib_detail[:6]))

    # 3. 边缘偏移在像素容差内（平滑后最终底图）
    edge = evidence["edge_smooth_summary"]
    add("edge_mean_offset", "平滑后平均边缘偏移 ≤ 均值容差",
        edge["mean_abs_offset_px"] <= config.edge_mean_tol_px,
        round(edge["mean_abs_offset_px"], 4), f"≤ {config.edge_mean_tol_px} px")
    add("edge_p95_offset", "平滑后 95 分位边缘偏移 ≤ P95 容差",
        edge["p95_abs_offset_px"] <= config.edge_p95_tol_px,
        round(edge["p95_abs_offset_px"], 4), f"≤ {config.edge_p95_tol_px} px")
    add("edge_within_ratio", "平滑后偏移落在像素容差内的采样点比例 ≥ 95%",
        edge["within_tolerance_ratio"] >= 0.95,
        round(edge["within_tolerance_ratio"], 4), "≥ 0.95")
    add("edge_unresolved_ratio", "边缘剖面不可定位（边界锁峰）采样占比 ≤ 6%",
        edge.get("unresolved_ratio", 0.0) <= config.unresolved_ratio_max,
        edge.get("unresolved_ratio", 0.0), f"≤ {config.unresolved_ratio_max}")
    seg_table = evidence["segment_table"]
    passing_segments = sum(1 for row in seg_table if row["passes_segment_tol"])
    add("edge_segments_pass", "通过段级容差的边缘段比例 ≥ 90%",
        passing_segments / max(len(seg_table), 1) >= 0.90,
        f"{passing_segments}/{len(seg_table)}", "≥ 90%")

    # 4. 偏差清单位置与标注掩码吻合
    pos_check = evidence["deviation_position_check"]
    add("deviation_positions_match", "偏差清单锚点与人工标注边缘掩码吻合",
        pos_check["all_match"],
        {"checked": pos_check["checked"], "max_distance_px": pos_check["max_distance_px"],
         "mismatch_count": pos_check["mismatch_count"]},
        f"最大距离 ≤ {pos_check['match_tol_px']} px")
    mask_check = evidence["mask_cross_check"]
    add("mask_edge_consistency", "标注邻域内融合边缘与掩码偏差像素数受控",
        mask_check["mask_deviation_count"] <= config.mask_far_edge_max,
        mask_check["mask_deviation_count"], f"≤ {config.mask_far_edge_max}")
    add("mask_annotation_coverage", "标注边缘在容差内被融合边缘覆盖比例 ≥ 90%",
        mask_check["annotation_coverage_within_tol"] >= 0.90,
        round(mask_check["annotation_coverage_within_tol"], 4), "≥ 0.90")

    # 5. 异常保留率逐区域达标
    anomaly = evidence["anomaly_report"]
    failed_regions = [r["region_id"] for r in anomaly["regions"]
                      if not r["passes_min_retention"]]
    add("anomaly_retention", "每个声学异常区域保留率 ≥ 验收下限",
        anomaly["all_regions_pass"],
        {r["region_id"]: r["retention_rate"] for r in anomaly["regions"]},
        f"每个区域 ≥ {config.anomaly_min_retention}",
        f"未达标区域: {failed_regions}" if failed_regions else "全部区域达标")

    # 6. 生成器可重复
    add("generator_reproducible", "固定种子重复生成结果逐像素一致",
        evidence["generator_reproducible"], True, "两次生成数组完全相等")

    # 7. 可视化与数值同源（底图 PNG 可由同一融合数组无损还原）
    add("visualization_same_run", "导出底图与同次融合数组一致",
        evidence["png_matches_fusion"], True, "fused_base.png == to_uint8(fused_base.npy)")

    passed = all(check["passed"] for check in checks)
    return {
        "passed": passed,
        "checks": checks,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
    }


def write_markdown_report(path: Path, config: FusionConfig, evidence: Dict[str, Any],
                          acceptance: Dict[str, Any], comparison: Dict[str, Any] | None) -> None:
    edge = evidence["edge_smooth_summary"]
    raw = evidence["edge_raw_summary"]
    naive = evidence["edge_naive_summary"]
    anomaly = evidence["anomaly_report"]
    lines: List[str] = []
    lines.append("# 海底设施双波段融合 — 本轮融合报告")
    lines.append("")
    lines.append(f"- 参数版本：`{config.param_version}`；种子：`{config.seed}`；"
                 f"金字塔级数：`{config.pyramid_levels}`；尺寸：`{config.size}×{config.size}`")
    lines.append(f"- 验收结论：**{'全部通过 ✅' if acceptance['passed'] else '存在未通过项 ❌'}**"
                 f"（{acceptance['passed_count']}/{acceptance['total_count']} 项检查）")
    lines.append("")
    lines.append("## 1. 金字塔与重构")
    exact = evidence["pyramid_exactness"]
    lines.append(f"- 全图重构最大绝对误差：`{exact['full_reconstruction_max_abs_error']:.3e}`；"
                 f"逐级恒等核验：{'通过' if exact['all_levels_exact'] else '失败'}")
    lines.append("- 各级近似尺寸：" + ", ".join(
        f"L{l}={size[0]}×{size[1]}" for l, size in evidence["actual_sizes"].items()
    ))
    lines.append("")
    lines.append("## 2. 波段贡献占比（与权重图求和一致）")
    lines.append("| 权重阶段 | 级 | 像素数 | 声学权重和 | 可见光权重和 | 声学占比 | 可见光占比 | 求和误差 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for stage, rows in evidence["contribution_rows"].items():
        for row in rows:
            lines.append(
                f"| {stage} | L{row['level']} | {row['pixels']} | "
                f"{row['weight_sum_acoustic']:.1f} | {row['weight_sum_visible']:.1f} | "
                f"{row['share_acoustic']:.4f} | {row['share_visible']:.4f} | "
                f"{row['share_vs_sum_err']:.1e} |"
            )
    lines.append("")
    lines.append("## 3. 边缘偏移对照（像素，按边缘段）")
    lines.append("")
    lines.append("整体采样点统计：")
    lines.append("| 融合方式 | 平均绝对偏移 | P95 | 最大 | 容差内比例 |")
    lines.append("|---|---:|---:|---:|---:|")
    for name, stats in (("朴素等权平均", naive), ("原始权重融合", raw), ("平滑权重融合（最终）", edge)):
        lines.append(
            f"| {name} | {stats.get('mean_abs_offset_px', 0):.3f} | "
            f"{stats.get('p95_abs_offset_px', 0):.3f} | {stats.get('max_abs_offset_px', 0):.3f} | "
            f"{stats.get('within_tolerance_ratio', 0):.3f} |"
        )
    lines.append("")
    lines.append("按边缘段（平滑后）：")
    lines.append("| 部件 | 边缘段 | 朴素平均均值 | 原始权重均值 | 平滑后均值 | 平滑后P95 | 平滑后最大 | 平滑改善 | 段级判定 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|:---:|")
    for row in evidence["segment_table"]:
        lines.append(
            f"| {row['component_name']} | `{row['segment_id']}` | "
            f"{row.get('naive_mean_abs_px', 0):.2f} | {row.get('raw_mean_abs_px', 0):.2f} | "
            f"{row.get('smooth_mean_abs_px', 0):.2f} | {row.get('smooth_p95_abs_px', 0):.2f} | "
            f"{row.get('smooth_max_abs_px', 0):.2f} | {row.get('smoothing_improvement_px', 0):.2f} | "
            f"{'✅' if row['passes_segment_tol'] else '❌'} |"
        )
    lines.append("")
    lines.append("## 4. 边缘一致性偏差清单（按部件归组）")
    groups = evidence["deviation_groups"]["group_rows"]
    if not groups:
        lines.append("- 无超过报告阈值的偏差点。")
    else:
        lines.append("| 部件 | 偏差像素数 | 平均幅度(px) | 最大幅度(px) | 超容差点数 |")
        lines.append("|---|---:|---:|---:|---:|")
        for group in groups:
            lines.append(
                f"| {group['component_name']} (`{group['component_id']}`) | "
                f"{group['deviation_points']} | {group['mean_magnitude_px']:.3f} | "
                f"{group['max_magnitude_px']:.3f} | {group['out_of_tolerance_points']} |"
            )
    pos = evidence["deviation_position_check"]
    lines.append("")
    lines.append(f"- 偏差锚点与标注掩码独立复核：{pos['checked']} 条，最大距离 "
                 f"`{pos['max_distance_px']:.3f} px`，不吻合 `{pos['mismatch_count']}` 条。")
    mc = evidence["mask_cross_check"]
    lines.append(f"- 掩码独立核对：融合候选边缘 {mc['candidate_edge_pixels']} 像素，"
                 f"超出 {mc['match_tol_px']} px 的偏差像素 {mc['mask_deviation_count']} 个，"
                 f"标注覆盖率 {mc['annotation_coverage_within_tol']:.3f}。")
    lines.append("")
    lines.append("## 5. 声学异常区域保留率（逐区域）")
    lines.append("| 区域 | 归属部件 | 面积 | 声学对比度 | 融合后对比度 | 保留率 | 朴素平均保留率 | 区域内声学权重均值 | 削减清单 | 判定 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|:---:|:---:|")
    for row in anomaly["regions"]:
        lines.append(
            f"| {row['region_id']} {row['name']} | {row['component_id'] or '海床'} | "
            f"{row['area_pixels']} | {row['acoustic_contrast']:.3f} | {row['fused_contrast']:.3f} | "
            f"**{row['retention_rate']:.3f}** | {row['naive_avg_retention_rate']:.3f} | "
            f"{row['weight_acoustic_mean_l0']:.3f} | "
            f"{'是' if row['suppressed_by_weights'] else '否'} | "
            f"{'✅' if row['passes_min_retention'] else '❌'} |"
        )
    if anomaly["suppressed_regions"]:
        lines.append("")
        lines.append("因权重压制被削减的区域：")
        for item in anomaly["suppressed_regions"]:
            lines.append(f"- `{item['region_id']}` {item['name']}：{item['reason']}")
    else:
        lines.append("")
        lines.append("因权重压制被削减的区域：无（所有区域保留率均高于削减报告线）。")
    lines.append("")
    lines.append("## 6. 验收检查")
    lines.append("| 检查项 | 结果 | 实测值 | 阈值 |")
    lines.append("|---|:---:|---|---|")
    for check in acceptance["checks"]:
        value = check["value"]
        if isinstance(value, dict):
            value = ", ".join(f"{k}={v}" for k, v in list(value.items())[:6])
        lines.append(f"| {check['name']} | {'✅' if check['passed'] else '❌'} | `{value}` | {check['threshold']} |")
    if comparison is not None:
        lines.append("")
        lines.append("## 7. 与上一轮快照比较")
        lines.append(f"- 上一轮：`{comparison['previous_run']}`（参数版本 "
                     f"{comparison['previous_param_version']}）；本轮：`{comparison['current_run']}`"
                     f"（{comparison['current_param_version']}）；同参数版本："
                     f"{'是' if comparison['same_param_version'] else '否'}")
        diff = comparison.get("fused_base_diff")
        if diff:
            lines.append(f"- 融合底图逐像素差异：平均 `{diff['mean_abs_diff']:.5f}`，"
                         f"最大 `{diff['max_abs_diff']:.5f}`，显著变化像素占比 "
                         f"`{diff['changed_pixel_ratio_gt_0.02']:.4f}`。")
        deltas = comparison.get("metric_deltas", {})
        if deltas:
            lines.append("- 指标变化：" + ", ".join(f"`{k}`={v:+.4f}" for k, v in deltas.items()
                                                  if isinstance(v, (int, float))))
    lines.append("")
    lines.append("## 8. 产物索引")
    lines.append("- `outputs/fused_base.png` / `.npy`：平滑权重逐级重构的融合底图；")
    lines.append("- `outputs/overlay_combined.png`：权重图 + 偏差位置叠加图层；")
    lines.append("- `outputs/overview_comparison.png`：六联对照；")
    lines.append("- `weights/`：各级原始/平滑逐像素权重图；`pyramid_source/`、`pyramid_fused/`：层级矩阵；")
    lines.append("- `reports/`：全部 CSV/JSON 数值结果与本报告；`manifest.json`：版本与校验和。")
    path.write_text("\n".join(lines), encoding="utf-8")
