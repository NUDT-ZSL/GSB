"""把流水线结果落盘为 CSV/JSON，并生成标注图与中文 Markdown 复核报告。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import CLASS_NAMES_ZH, REVIEW_REASONS_ZH
from .density import layer_label

CLASS_COLORS = {
    "copepod": (46, 124, 246),
    "cladoceran": (26, 168, 96),
    "rotifer": (156, 78, 221),
    "diatom": (230, 142, 24),
}

CSV_ENCODING = "utf-8-sig"


def _font(size: int = 13) -> ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if columns is None:
            columns = []
        with path.open("w", newline="", encoding=CSV_ENCODING) as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
        return
    columns = columns or list(rows[0].keys())
    with path.open("w", newline="", encoding=CSV_ENCODING) as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_detections_json(path: Path, result: Any, roles: dict[str, str]) -> None:
    payload = {
        "fields": [
            {
                "field_id": field.field_id,
                "image_file": field.record.image_file,
                "depth_m": field.record.depth_m,
                "captured_at": field.record.captured_at,
                "role": roles.get(field.field_id, "standalone"),
                "illumination_metric": round(field.illumination_metric, 4),
                "otsu_threshold": round(field.threshold, 2),
                "num_detections": len(field.detections),
                "mean_confidence": round(field.mean_confidence(), 4),
                "detections": [det.to_dict() for det in field.detections],
            }
            for field in result.fields
        ],
        "rejections": [item.to_row() for item in result.rejections],
        "duplicate_groups": [group.to_row() for group in result.groups],
    }
    write_json(path, payload)


def write_detections_csv(path: Path, result: Any, roles: dict[str, str]) -> None:
    rows = []
    for field in result.fields:
        for det in field.detections:
            x0, y0, x1, y1 = det.bbox
            rows.append({
                "field_id": field.field_id,
                "role": roles.get(field.field_id, "standalone"),
                "det_id": det.det_id,
                "class": det.class_key,
                "class_zh": CLASS_NAMES_ZH[det.class_key],
                "det_confidence": round(det.det_confidence, 4),
                "top_shape_prob": round(det.shape_prob[det.class_key], 4),
                "class_margin": round(det.class_margin, 4),
                "bbox_x0": round(x0, 1), "bbox_y0": round(y0, 1),
                "bbox_x1": round(x1, 1), "bbox_y1": round(y1, 1),
                "cx": round(det.centroid[0], 1), "cy": round(det.centroid[1], 1),
                "area_px": det.area_px,
                "split": det.split,
                "split_peak_count": det.split_peak_count,
                "review": det.review,
                "review_reasons": ";".join(det.review_reasons),
                "class_candidates": " | ".join(
                    f"{cls}:{score:.3f}" for cls, score, _ in det.review_candidates()
                ),
            })
    write_csv(path, rows)


def write_review_csv(path: Path, result: Any) -> int:
    rows = []
    review_index = 0
    for field in result.fields:
        for det in field.detections:
            if not det.review:
                continue
            review_index += 1
            x0, y0, x1, y1 = det.bbox
            candidates = det.review_candidates()
            rows.append({
                "review_id": f"RV-{review_index:03d}",
                "field_id": field.field_id,
                "image_file": field.record.image_file,
                "cx": round(det.centroid[0], 1),
                "cy": round(det.centroid[1], 1),
                "bbox_x0": round(x0, 1), "bbox_y0": round(y0, 1),
                "bbox_x1": round(x1, 1), "bbox_y1": round(y1, 1),
                "class_top": det.class_key,
                "class_top_zh": CLASS_NAMES_ZH[det.class_key],
                "class_candidates": " | ".join(
                    f"{CLASS_NAMES_ZH.get(cls, cls)}({cls})={score:.3f}"
                    for cls, score, _ in candidates
                ),
                "det_confidence": round(det.det_confidence, 4),
                "area_px": det.area_px,
                "split": det.split,
                "trigger_reason_codes": ";".join(det.review_reasons),
                "trigger_reasons_zh": "；".join(
                    REVIEW_REASONS_ZH.get(code, code) for code in det.review_reasons
                ),
            })
    columns = [
        "review_id", "field_id", "image_file", "cx", "cy",
        "bbox_x0", "bbox_y0", "bbox_x1", "bbox_y1",
        "class_top", "class_top_zh", "class_candidates", "det_confidence",
        "area_px", "split", "trigger_reason_codes", "trigger_reasons_zh",
    ]
    write_csv(path, rows, columns)
    return review_index


def write_rejections_csv(path: Path, result: Any) -> None:
    rows = [item.to_row() for item in result.rejections]
    columns = ["field_id", "image_file", "reject_code", "reject_reason_zh", "message", "details_json"]
    write_csv(path, rows, columns)


def write_dedup_csvs(group_path: Path, pair_path: Path, result: Any) -> None:
    write_csv(group_path, [group.to_row() for group in result.groups])
    write_csv(pair_path, [pair.to_row() for pair in result.pairs])


def write_field_density_csv(path: Path, result: Any) -> None:
    rows = [density.density_row() for density in result.densities]
    write_csv(path, rows)


def write_layer_report_csv(path: Path, layer_rows: list[dict]) -> None:
    columns = [
        "layer", "depth_m", "class", "class_zh", "num_fields", "total_count",
        "mean_field_density_ind_L", "pooled_density_ind_L",
        "field_density_min_ind_L", "field_density_max_ind_L",
        "field_density_std_ind_L",
        "poisson_ci_low_ind_L", "poisson_ci_high_ind_L",
        "review_interval_low_ind_L", "review_interval_high_ind_L",
        "review_low_count", "review_high_count",
    ]
    write_csv(path, layer_rows, columns)


def draw_annotated_image(field: Any, output_path: Path, role_label: str) -> None:
    base = Image.fromarray(field.corrected_u8, mode="L").convert("RGB")
    draw = ImageDraw.Draw(base)
    font = _font(13)
    title_font = _font(15)
    for det in field.detections:
        x0, y0, x1, y1 = [int(round(v)) for v in det.bbox]
        if det.review:
            box_color = (225, 60, 60)
            width = 3
        else:
            box_color = CLASS_COLORS.get(det.class_key, (255, 255, 255))
            width = 2
        draw.rectangle([x0, y0, x1, y1], outline=box_color, width=width)
        label = f"{det.class_key} {det.det_confidence:.2f}"
        if det.split:
            label += " SPLIT"
        if det.review:
            label += " REVIEW"
        text_box = draw.textbbox((x0, max(0, y0 - 16)), label, font=font)
        draw.rectangle(text_box, fill=(0, 0, 0))
        draw.text((x0 + 2, max(0, y0 - 15)), label, fill=box_color, font=font)

    title = f"{field.field_id}  depth={field.record.depth_m:g}m  {role_label}  " \
            f"n={len(field.detections)}  meanConf={field.mean_confidence():.2f}"
    draw.rectangle([0, 0, base.width, 22], fill=(0, 0, 0))
    draw.text((6, 3), title, fill=(255, 255, 255), font=title_font)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(output_path, format="PNG")


def _markdown_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return "\n".join(lines)


def render_markdown_report(result: Any, evaluation: dict | None = None) -> str:
    config = result.config
    lines: list[str] = []
    lines.append("# 浮游生物显微视野计数与密度统计报告")
    lines.append("")
    lines.append(f"- 数据目录：`{result.data_dir}`")
    lines.append(f"- 输出目录：`{result.out_dir}`")
    lines.append(f"- 生成种子：`{config.seed}`；图像规格：{config.image_width}×{config.image_height}，"
                 f"{config.bit_depth}bit；像素尺度 {config.pixel_size_mm} mm/px")
    lines.append(f"- 视野面积 {config.field_area_mm2:.2f} mm²；计数体积 "
                 f"{config.count_volume_ml:.6f} mL；沉降浓缩倍数 {config.concentration_factor:g}×；"
                 f"折算等效原水样体积 {config.equiv_original_volume_ml:.4f} mL/视野")
    lines.append("")

    total_records = len(result.records)
    accepted = len(result.fields)
    rejected = len(result.rejections)
    total_dets = sum(len(field.detections) for field in result.fields)
    review_count = sum(1 for field in result.fields for det in field.detections if det.review)
    merged_ids = [fid for group in result.groups for fid in group.merged]
    kept = {field.field_id for field in result.fields if field.field_id not in set(merged_ids)}
    lines.append("## 1. 运行概览")
    lines.append("")
    lines.append(_markdown_table(
        ["指标", "数值"],
        [
            ["视野记录总数", total_records],
            ["成功纳入检测", accepted],
            ["结构化拒收", rejected],
            ["检测个体候选框总数（含被合并重复视野）", total_dets],
            ["去重后参与密度统计视野数", len(kept)],
            ["重复组合并组数", len(result.groups)],
            ["被合并视野", ", ".join(merged_ids) if merged_ids else "无"],
            ["待复核项总数", review_count],
        ],
    ))
    lines.append("")

    lines.append("## 2. 结构化拒收记录")
    lines.append("")
    if result.rejections:
        rows = [
            [item.details.get("field_id", ""), item.code, item.message]
            for item in result.rejections
        ]
        lines.append(_markdown_table(["视野", "拒收代码", "原因说明"], rows))
    else:
        lines.append("无拒收视野。")
    lines.append("")

    lines.append("## 3. 重复视野去重合并")
    lines.append("")
    if result.groups:
        rows = []
        for group in result.groups:
            rows.append([
                group.group_id, group.depth_m, group.keeper,
                ", ".join(group.merged),
                f"{min(p.content_sim for p in group.pairs):.3f}",
                f"{min(p.detection_overlap_ratio for p in group.pairs):.3f}",
                f"{max(p.time_delta_s for p in group.pairs):.0f}s",
            ])
        lines.append(_markdown_table(
            ["组", "水层(m)", "保留视野", "合并视野", "最小内容相似度", "最小框重叠比例", "最大时间差"],
            rows,
        ))
        lines.append("")
        lines.append("> 判定规则：同水层、时间差 ≤ "
                     f"{config.dedup_time_window_s:.0f}s、内容相似度 ≥ "
                     f"{config.dedup_content_sim_min:.2f}、检测框重叠比例 ≥ "
                     f"{config.dedup_det_overlap_min:.2f}，三者同时满足。"
                     "被合并视野的计数不进入密度汇总，其检测产物仍保留以供追溯。")
    else:
        lines.append("未发现满足条件的重复视野组。")
    lines.append("")

    lines.append("## 4. 分层分类统计报告（去重后）")
    lines.append("")
    layer_rows = result.layer_rows
    table_rows = [
        [
            row["layer"], row["class_zh"], row["num_fields"], row["total_count"],
            f"{row['mean_field_density_ind_L']:.1f}",
            f"{row['pooled_density_ind_L']:.1f}",
            f"{row['field_density_min_ind_L']:.1f}~{row['field_density_max_ind_L']:.1f}",
            f"{row['poisson_ci_low_ind_L']:.1f}~{row['poisson_ci_high_ind_L']:.1f}",
            f"{row['review_interval_low_ind_L']:.1f}~{row['review_interval_high_ind_L']:.1f}",
        ]
        for row in layer_rows
    ]
    lines.append(_markdown_table(
        ["水层", "类别", "视野数", "总计数", "平均密度(ind/L)", "合并密度(ind/L)",
         "视野间波动范围", "泊松95%区间", "待复核不确定区间"],
        table_rows,
    ))
    lines.append("")
    lines.append("> 密度 = 类别计数 × 1000 /（视野计数体积 mL × 浓缩倍数）；"
                 "平均密度为各视野密度算术平均，合并密度为总计数除以总等效体积。"
                 "待复核区间下界仅计无标记个体，上界把每个待复核个体计入其所有候选类别。")
    lines.append("")

    lines.append("## 5. 待复核可疑列表")
    lines.append("")
    review_rows = []
    for field in result.fields:
        for det in field.detections:
            if not det.review:
                continue
            reasons = "；".join(REVIEW_REASONS_ZH.get(code, code) for code in det.review_reasons)
            candidates = " / ".join(
                f"{CLASS_NAMES_ZH.get(cls, cls)}({score:.2f})"
                for cls, score, _ in det.review_candidates()[:2]
            )
            review_rows.append([
                field.field_id,
                f"({det.centroid[0]:.0f},{det.centroid[1]:.0f})",
                CLASS_NAMES_ZH[det.class_key],
                candidates,
                f"{det.det_confidence:.2f}",
                det.area_px,
                reasons,
            ])
    if review_rows:
        lines.append(_markdown_table(
            ["视野", "位置(x,y)", "首选类别", "类别候选(得分)", "置信度", "面积px²", "触发原因"],
            review_rows,
        ))
    else:
        lines.append("无待复核项。")
    lines.append("")
    lines.append("完整列表见 `review_list.csv`，位置框见 `annotated/annotated_<field>.png`。")
    lines.append("")

    lines.append("## 6. 检测置信度空间栅格")
    lines.append("")
    raster_rows = [
        [
            item["field_id"], item["num_blocks"], item["blocks_with_detections"],
            item["low_conf_block_count"], item["edge_block_count"],
            item["blurry_block_count"],
            f"`rasters/confidence_{item['field_id']}.png`",
        ]
        for item in result.raster_summaries
    ]
    lines.append(_markdown_table(
        ["视野", "分块总数", "含检测块", "低置信块", "边缘块", "模糊块", "栅格图"],
        raster_rows,
    ))
    lines.append("")
    lines.append("每块的均值置信度、低置信个体数、拉普拉斯方差与标记见 "
                 "`rasters/blocks_<field>.csv` 与 `rasters/confidence_grid_<field>.npy`。")
    lines.append("")

    if evaluation is not None:
        lines.append("## 7. 真值核对（验收评估）")
        lines.append("")
        lines.append(f"- 逐视野检测精确率 Precision：**{evaluation['detection']['precision']:.4f}**")
        lines.append(f"- 召回率 Recall：**{evaluation['detection']['recall']:.4f}**")
        lines.append(f"- F1：**{evaluation['detection']['f1']:.4f}**")
        lines.append(f"- 类别判定准确率（匹配上的个体）：**{evaluation['detection']['class_accuracy']:.4f}**")
        density_eval = evaluation["density"]
        lines.append(f"- 分层密度平均绝对相对误差（按类别×水层）："
                     f"**{density_eval['mean_abs_relative_error']*100:.2f}%**")
        lines.append(f"- 总密度相对误差（去重后全部水层）："
                     f"**{density_eval['total_relative_error']*100:.2f}%**")
        dedup_eval = evaluation["dedup_check"]
        lines.append(f"- 去重组核对：预测 {dedup_eval['predicted_groups']} 组 / "
                     f"真值 {dedup_eval['expected_groups']} 组，"
                     f"完全匹配：**{dedup_eval['exact_match']}**")
        review_eval = evaluation["review_check"]
        lines.append(f"- 预期复核项召回：**{review_eval['expected_recall']:.4f}** "
                     f"（{review_eval['matched_expected']}/{review_eval['expected_total']}）；"
                     f"实际复核标记总数 {review_eval['flag_total']}")
        reject_eval = evaluation["rejection_check"]
        lines.append(f"- 拒收核对：预期 {reject_eval['expected']}，"
                     f"实际 {reject_eval['actual']}，匹配：**{reject_eval['match']}**")
        lines.append("")
        lines.append("详细指标与逐字段匹配见 `evaluation.json` / `evaluation.md`。")
        lines.append("")

    lines.append("## 8. 产物清单")
    lines.append("")
    lines.append("- `detections.json` / `detections.csv`：逐视野边界框、类别、得分与复核标记")
    lines.append("- `field_density.csv`：视野层面密度中间量与误差区间（可追溯）")
    lines.append("- `layer_report.csv`：分层分类统计报告数据")
    lines.append("- `review_list.csv`：可疑个体列表")
    lines.append("- `rejections.csv`：结构化拒收记录")
    lines.append("- `dedup_groups.csv` / `dedup_pairs.csv`：合并组与逐对相似度证据")
    lines.append("- `annotated/annotated_<field>.png`：检测框与类别标注图")
    lines.append("- `rasters/`：置信度分块 CSV、NPY 栅格与热力 PNG")
    lines.append("- `evaluation.json` / `evaluation.md`：真值核对结果")
    lines.append("")
    return "\n".join(lines)
