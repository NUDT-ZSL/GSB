from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import write_json
from .params import MappingParams
from .pipeline import PipelineResult
from .sample import CLASS_NAMES, CLASS_NAMES_ZH
from .snapshot import parameter_version_id


def build_review_report(
    result: PipelineResult,
    snapshot_manifest: dict[str, Any],
    verification: dict[str, Any],
    incremental_reports: dict[str, dict[str, Any]],
    sample_dir: str,
    output_dir: str,
) -> dict[str, Any]:
    height, width = result.layers.shape
    version_id = parameter_version_id(result.params, result.seed, height, width)
    level_counts = {
        str(level): int(count)
        for level, count in enumerate(result.quantization.level_counts)
    }
    sample_truth_counts: dict[str, int] = {}
    if "category_id" in result.layers.region_truth:
        labels = result.layers.region_truth["category_id"]
        counts = np.bincount(labels.ravel(), minlength=4)
        sample_truth_counts = {CLASS_NAMES[index]: int(counts[index]) for index in range(4)}

    report = {
        "schema_version": "review-report-v1",
        "input_sample": {
            "seed": int(result.seed),
            "height": int(height),
            "width": int(width),
            "sample_directory": sample_dir,
            "sample_truth_category_counts": sample_truth_counts,
        },
        "mapping_parameter_snapshot": {
            "version_id": version_id,
            "path": str(Path(output_dir) / "snapshot" / "manifest.json"),
            "status": snapshot_manifest.get("status"),
            "stage": snapshot_manifest.get("stage"),
            "parameters": result.params.to_dict(),
        },
        "region_category_counts": {
            "counts": result.fusion.pixel_counts,
            "class_names": CLASS_NAMES,
            "class_names_zh": CLASS_NAMES_ZH,
            "opacity": result.params.opacity,
        },
        "damage_quantization": {
            "emphasis": result.params.emphasis,
            "levels": result.params.levels,
            "boundaries": [round(float(value), 9) for value in result.quantization.boundaries],
            "level_counts": level_counts,
            "level_count_total": int(np.count_nonzero(result.quantization.level_map >= 0)),
            "boundary_decision_record": "quantization/boundary_decision_records.csv",
        },
        "lossless_hue_mapping": {
            "target_gamut": result.params.target_gamut.to_dict(),
            "hue_shift_limit_deg": result.params.hue_shift_limit_deg,
            "lossless_pixel_count": int(np.count_nonzero(result.region_class == 0)),
            "outside_gamut_count": int(np.count_nonzero(result.gamut.outside_gamut_mask)),
            "hue_shift_distribution": result.gamut.hue_shift_distribution,
            "hue_shift_stats": result.gamut.hue_shift_stats,
            "hue_violation_count": len(result.gamut.violation_records),
            "hue_violations": result.gamut.violation_records,
        },
        "damage_contrast": {
            "window": result.contrast.window,
            "metric": "CIELAB L* max-minus-min in an odd local window",
            "low_contrast_threshold": result.contrast.threshold,
            "identifiability_index": round(result.contrast.identifiability_index, 9),
            "identifiability_formula": "mean(damage-pixel local contrast after quantization) / 100",
            "contrast_before_mean": round(result.contrast.contrast_before_mean, 9),
            "contrast_after_mean": round(result.contrast.contrast_after_mean, 9),
            "contrast_gain_mean": round(result.contrast.contrast_gain_mean, 9),
            "per_class": result.contrast.per_class,
            "low_contrast_pixel_count": len(result.contrast.low_contrast_points),
            "low_contrast_region_count": len(result.contrast.low_contrast_regions),
            "low_contrast_regions": result.contrast.low_contrast_regions,
            "low_contrast_pixels": result.contrast.low_contrast_points,
        },
        "incremental_recompute": {
            name: {
                "parameters_after": payload.get("parameters_after"),
                "changed_mask_pixel_count": payload.get("changed_mask_pixel_count"),
                "recomputed_pixel_count": payload.get("recomputed_pixel_count"),
                "diff_count": payload.get("diff_count"),
                "diff_array_names": payload.get("diff_array_names"),
                "diff_pixels": payload.get("diff_pixels"),
                "all_arrays_equal": payload.get("all_arrays_equal"),
                "array_comparison": payload.get("array_comparison"),
            }
            for name, payload in incremental_reports.items()
        },
        "generated_truth_verification": verification,
        "artifact_paths": {
            "fused_image": "fusion/fused_rgb.png",
            "fused_boundary_overlay": "fusion/fused_boundary_overlay.png",
            "region_class_map": "fusion/region_class.png",
            "quantized_image": "quantization/quantized_rgb.png",
            "quantized_level_map": "quantization/level_map.png",
            "gamut_mapped_image": "gamut/mapped_rgb.png",
            "hue_violations": "gamut/hue_violations.json",
            "low_contrast_mask": "contrast/low_contrast_mask.png",
            "low_contrast_points": "contrast/low_contrast_points.csv",
            "diagnostic_view": "diagnostics/diagnostic_view.html",
            "snapshot_parameters": "snapshot/params.json",
        },
    }
    return report


def write_review_report(
    report: dict[str, Any],
    output_dir: str | Path,
) -> dict[str, str]:
    root = Path(output_dir)
    report_dir = root / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "review_report.json"
    write_json(json_path, report)

    sample = report["input_sample"]
    snapshot = report["mapping_parameter_snapshot"]
    counts = report["region_category_counts"]["counts"]
    quantization = report["damage_quantization"]
    hue = report["lossless_hue_mapping"]
    contrast = report["damage_contrast"]
    incrementals = report["incremental_recompute"]
    verification = report["generated_truth_verification"]
    class_rows = "\n".join(
        f"| {name} | {CLASS_NAMES_ZH.get(index, name)} | {counts[name]} |"
        for index, name in enumerate(("lossless", "blistering", "peeling", "hollowing"))
    )
    level_rows = "\n".join(
        f"| {level} | {count} |"
        for level, count in quantization["level_counts"].items()
    )
    hue_rows = "\n".join(
        f"| {name} | {count} |"
        for name, count in hue["hue_shift_distribution"].items()
    )
    incremental_rows = "\n".join(
        f"| {name} | {item['changed_mask_pixel_count']} | {item['recomputed_pixel_count']} | "
        f"{item['diff_count']} | {item['all_arrays_equal']} |"
        for name, item in incrementals.items()
    )
    verification_rows = "\n".join(
        f"| {name} | {value} |"
        for name, value in verification["checks"].items()
    )
    markdown = f"""# 古建彩绘修复评审报告

## 输入与参数

- 样本种子：`{sample['seed']}`
- 图层尺寸：`{sample['width']} × {sample['height']}`
- 参数快照标识：`{snapshot['version_id']}`
- 快照状态：`{snapshot['status']} / {snapshot['stage']}`
- 量化级数：`{quantization['levels']}`
- 损伤强调系数：`{quantization['emphasis']}`
- 目标色域：`{hue['target_gamut']}`
- 色相偏移上限：`{hue['hue_shift_limit_deg']}°`
- 可辨识度指标：`{contrast['identifiability_index']:.9f}`

## 区域类别统计

| class | 中文名 | pixels |
|---|---:|---:|
{class_rows}

## 损伤量化级归属

| level | pixels |
|---:|---:|
{level_rows}

量化边界判定逐像素记录见 `quantization/boundary_decision_records.csv`。

## 无损区色相偏移

| shift bin (deg) | pixels |
|---|---:|
{hue_rows}

- 色域外无损像素：`{hue['outside_gamut_count']}`
- 超限像素：`{hue['hue_violation_count']}`
- 均值偏移：`{hue['hue_shift_stats']['mean_deg']}°`
- P95 偏移：`{hue['hue_shift_stats']['p95_deg']}°`
- 最大偏移：`{hue['hue_shift_stats']['max_deg']}°`

超限像素及原色相角完整清单见 `gamut/hue_violations.json` 与 `gamut/hue_violations.csv`。

## 损伤可辨识度

- 小窗口：`{contrast['window']} × {contrast['window']}`
- 局部对比度定义：`{contrast['metric']}`
- 量化前损伤均值：`{contrast['contrast_before_mean']:.9f}`
- 量化后损伤均值：`{contrast['contrast_after_mean']:.9f}`
- 均值增益：`{contrast['contrast_gain_mean']:.9f}`
- 指标定义：`{contrast['identifiability_formula']}`
- 低对比度阈值：`{contrast['low_contrast_threshold']}`
- 低对比度像素数：`{contrast['low_contrast_pixel_count']}`
- 低对比度区域数：`{contrast['low_contrast_region_count']}`

低对比度区域与坐标完整清单见 `contrast/low_contrast_regions.json` 与 `contrast/low_contrast_points.csv`。

## 增量重算对照

| scenario | changed mask pixels | recomputed pixels | diff pixels | all arrays equal |
|---|---:|---:|---:|---|
{incremental_rows}

逐像素差异索引与数组哈希见各场景的 `diff_index.json`；全量重算数组位于 `full_recompute/`。

## 生成真值核对

| check | pass |
|---|---|
{verification_rows}

## 诊断视图

打开 `diagnostics/diagnostic_view.html` 查看融合、量化色阶、色域映射、局部对比度与低对比度标记的并列视图。
"""
    markdown_path = report_dir / "review_report.md"
    markdown_path.write_text(markdown, encoding="utf-8")
    html_path = report_dir / "review_report.html"
    escaped_markdown = (
        markdown.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>古建彩绘修复评审报告</title>
<style>body{{font-family:serif;max-width:1100px;margin:30px auto;line-height:1.6;color:#27251f}}
pre{{white-space:pre-wrap;background:#f4f0e5;padding:20px;border:1px solid #d3cab8}}
a{{color:#315f73}}</style></head><body>
<p><a href="../diagnostics/diagnostic_view.html">打开诊断视图</a> ·
<a href="review_report.json">查看结构化 JSON 报告</a></p>
<pre>{escaped_markdown}</pre></body></html>"""
    html_path.write_text(html, encoding="utf-8")
    return {
        "json": str(json_path),
        "markdown": str(markdown_path),
        "html": str(html_path),
    }
