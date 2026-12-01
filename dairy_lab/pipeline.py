"""分析编排：读取样本目录 -> 平滑 -> 特征 -> 距离 -> 自适应判定 -> 归因 -> 分级 -> 档案/清单/报告。"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from . import archive as archive_io
from . import config as C
from .attribution import attribute_batch
from .detection import detect_cohort
from .distance import build_time_weights, weighted_shape_distance
from .features import extract_features
from .grading import grade_batch
from .smoothing import smooth_curve


def load_sample_inputs(samples_dir: Path) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], tuple[np.ndarray, np.ndarray], dict[str, Any]]:
    samples_dir = Path(samples_dir)
    batch_curves: dict[str, list[tuple[float, float]]] = {}
    with (samples_dir / "batch_curves.csv").open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            batch_curves.setdefault(row["batch_id"], []).append((float(row["time_min"]), float(row["response_ru"])))

    batches: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for batch_id, points in batch_curves.items():
        points.sort(key=lambda p: p[0])
        arr = np.asarray(points, dtype=float)
        batches[batch_id] = (arr[:, 0], arr[:, 1])

    standard_points: list[tuple[float, float]] = []
    with (samples_dir / "standard_curves.csv").open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            standard_points.append((float(row["time_min"]), float(row["response_ru"])))
    standard_points.sort(key=lambda p: p[0])
    std_arr = np.asarray(standard_points, dtype=float)

    conditions = archive_io.load_json(samples_dir / "conditions.json")
    return batches, (std_arr[:, 0], std_arr[:, 1]), conditions


def _build_report(records: list[dict[str, Any]], cohort_params: dict[str, Any], summary: dict[str, Any]) -> str:
    grade_counts = summary["grade_counts"]
    det = cohort_params
    lines: list[str] = []
    lines.append("# 发酵乳曲线形态分析报告")
    lines.append("")
    lines.append(f"- 固定随机种子：`{C.SEED}`；批次数量：{summary['batch_count']}；时间刻度：{C.TIME_UNIT}；响应单位：{C.RESPONSE_UNIT}")
    lines.append(
        f"- 平滑表示：{C.BASIS_TYPE}（degree={C.BSPLINE_DEGREE}，节点步长 {C.KNOT_STEP_MIN} min，"
        f"{len(C.bspline_knots()) - C.BSPLINE_DEGREE - 1} 个系数），统一评估网格 {C.N_EVAL} 点（步长 {C.EVAL_DT} min）"
    )
    lines.append(
        f"- 形态距离：标准样函数表示为参考的带权重时间域 RMSE（按标准峰幅归一化），"
        f"含基线通道 `D_base` 与峰形通道 `D_peak`"
    )
    lines.append(
        f"- 自适应阈值：方法 `{det['threshold_method']}`，异常分数阈值 **{det['threshold']}**"
        f"（稳健围栏 {det['threshold_robust_fence']}，k={det['robust_k_fence']}；关注带 {det['threshold_watch_band']}，k={det['robust_k_watch']}）"
    )
    dens = det["density"]
    lines.append(
        f"- 局部密度：高斯 KDE，带宽方法 `{dens['bandwidth_method']}`，带宽 h={dens['bandwidth']}；"
        f"密度谷候选阈值 {dens['valley_threshold_candidate']}"
    )
    lines.append("")
    lines.append("## 分级总览")
    lines.append("")
    lines.append("| 等级 | 批次数 | 批号 |")
    lines.append("| --- | --- | --- |")
    for grade in (C.GRADE_REJECT, C.GRADE_WATCH, C.GRADE_PASS):
        ids = [r["batch_id"] for r in records if r["grading"]["grade"] == grade]
        lines.append(f"| {grade} | {len(ids)} | {', '.join(ids) if ids else '—'} |")
    lines.append("")
    lines.append(f"分级计数：不合格 {grade_counts.get(C.GRADE_REJECT, 0)}、关注 {grade_counts.get(C.GRADE_WATCH, 0)}、合格 {grade_counts.get(C.GRADE_PASS, 0)}；"
                 f"自适应判定异常 {det['anomaly_count']} 批。")
    lines.append("")

    anomaly_records = [r for r in records if r["detection"]["per_batch"]["is_anomaly"]]
    lines.append("## 异常批次清单与形态归因")
    lines.append("")
    if not anomaly_records:
        lines.append("本批样本未检出形态异常批次。")
    for record in anomaly_records:
        bid = record["batch_id"]
        feat = record["morphological_features"]
        dist = record["shape_distance"]
        drow = record["detection"]["per_batch"]
        grade = record["grading"]
        lines.append(f"### {bid}（{grade['grade']}）")
        lines.append("")
        lines.append(
            f"- 异常分数 {drow['anomaly_score']}（分数/阈值 {drow['score_over_threshold']}），"
            f"加权形态距离 {dist['morph_distance_weighted']}（基线通道 {dist['baseline_channel_distance']}、"
            f"峰形通道 {dist['peak_channel_distance']}），局部密度 {drow['local_density']}"
        )
        lines.append(
            f"- 关键特征：峰位 {feat['peak_t_min']:.2f} min（标准 {summary['standard_reference']['peak_t_min']:.2f}）；"
            f"FWHM {feat['fwhm_min']:.2f} min（标准 {summary['standard_reference']['fwhm_min']:.2f}，比值 "
            f"{grade['boundary_values']['fwhm_ratio']:.2f}）；"
            f"上升/下降斜率 {feat['rise_slope_abs_ru_per_min']:.2f}/{feat['fall_slope_abs_ru_per_min']:.2f} RU/min；"
            f"候选峰记录 {len(feat['candidate_peaks'])} 条"
        )
        lines.append(f"- 归因结论：{record['attribution']['conclusion']}")
        for ev in record["attribution"]["evidence_index"]:
            lines.append(f"  - [{ev['evidence_id']}][{ev['category_label']}][{ev['confidence']}] {ev['evidence_text']}")
        legacy = record["legacy_check"]
        lines.append(
            f"- 旧指标对照：终点酸度 {legacy['endpoint_acidity_degt']} °T（合格区间 {legacy['acidity_spec_degt']}，"
            f"通过={legacy['legacy_acidity_pass']}）；峰值单点 {legacy['peak_single_point_ru']} RU"
            f"（区间 {legacy['peak_single_point_spec_ru']}，通过={legacy['legacy_single_point_pass']}）。"
        )
        lines.append(f"- 复核档案：`output/archives/{bid}.json`")
        lines.append("")

    watch_records = [r for r in records if r["grading"]["grade"] == C.GRADE_WATCH]
    if watch_records:
        lines.append("## 关注批次（未达异常阈值，建议加严复检）")
        lines.append("")
        for record in watch_records:
            basis = "；".join(record["grading"]["soft_triggers"] + record["grading"]["hard_triggers"]) or "边界特征轻微偏离"
            lines.append(f"- `{record['batch_id']}`：{basis}。档案：`output/archives/{record['batch_id']}.json`")
        lines.append("")

    lines.append("## 复核指引")
    lines.append("")
    lines.append("- 每批完整平滑系数、统一网格平滑值、候选峰、特征、距离、分数、阈值参数与归因证据见 `output/archives/<批号>.json`。")
    lines.append("- 机器可读清单：`output/grading_list.csv`（分级清单）、`output/batch_features.csv`（全特征表）、`output/anomaly_list.csv`（异常清单）。")
    lines.append("- 验收核对：`python verify_acceptance.py` 输出 `output/acceptance_report.json`。")
    lines.append("")
    return "\n".join(lines)


def run_analysis(
    samples_dir: Path = C.SAMPLES_DIR,
    output_dir: Path = C.OUTPUT_DIR,
) -> dict[str, Any]:
    samples_dir = Path(samples_dir)
    output_dir = Path(output_dir)
    archive_dir = output_dir / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)

    batch_curves, (std_t, std_y), conditions_doc = load_sample_inputs(samples_dir)
    conditions_by_id = {b["batch_id"]: b for b in conditions_doc["batches"]}

    knots = C.bspline_knots()
    eval_t = C.eval_time_grid()

    # 标准样函数型参考表示（与批次完全相同的基组与网格）
    std_smooth = smooth_curve(C.STD_CURVE_ID, std_t, std_y, knots=knots, eval_t=eval_t)
    std_feat = extract_features(eval_t, std_smooth.eval_y, std_smooth.residual_rmse)
    weights = build_time_weights(eval_t, std_smooth.eval_y)
    std_reference = {
        "curve_id": C.STD_CURVE_ID,
        "seed": conditions_doc.get("seed", C.SEED),
        "functional_representation": std_smooth.to_archive_dict(),
        "features": std_feat,
        "time_weights": [float(w) for w in weights],
        "standard_truth": {
            "known_peak_t_min": C.STD_PEAK_T,
            "known_fwhm_min": round(float(2.0 * np.sqrt(2.0 * np.log(2.0)) * C.STD_SIGMA), 4),
            "known_amplitude_ru": C.STD_AMPLITUDE,
            "known_baseline_ru": C.STD_BASELINE,
        },
    }
    archive_io.write_json(output_dir / "standard_reference.json", std_reference)

    # 逐批平滑、特征、距离（批号排序保证遍历顺序确定；各批计算相互独立）
    records: list[dict[str, Any]] = []
    cohort_rows: list[dict[str, Any]] = []
    smooth_by_id: dict[str, Any] = {}
    feat_by_id: dict[str, dict[str, Any]] = {}
    dist_by_id: dict[str, dict[str, Any]] = {}

    for batch_id in C.BATCH_IDS:
        if batch_id not in batch_curves:
            raise FileNotFoundError(f"样本目录缺少批号 {batch_id} 的曲线数据")
        raw_t, raw_y = batch_curves[batch_id]
        smooth = smooth_curve(batch_id, raw_t, raw_y, knots=knots, eval_t=eval_t)
        feat = extract_features(eval_t, smooth.eval_y, smooth.residual_rmse)
        dist = weighted_shape_distance(smooth.eval_y, std_smooth.eval_y, eval_t, std_feat, weights, feat)
        smooth_by_id[batch_id] = smooth
        feat_by_id[batch_id] = feat
        dist_by_id[batch_id] = dist
        cohort_rows.append({"batch_id": batch_id, "distance": dist, "features": feat})

    detection = detect_cohort(cohort_rows, std_feat)
    cohort_params = detection["cohort_params"]

    for batch_id in C.BATCH_IDS:
        cond = conditions_by_id[batch_id]
        feat = feat_by_id[batch_id]
        dist = dist_by_id[batch_id]
        det_row = detection["per_batch"][batch_id]
        attribution = attribute_batch(feat, dist, std_feat, det_row)
        grade = grade_batch(feat, dist, det_row, attribution, std_feat, cohort_params)

        record = {
            "archive_schema_version": "1.0",
            "batch_id": batch_id,
            "analyzer": "dairy_lab",
            "seed": C.SEED,
            "input": {
                "batch_curves_csv": str((samples_dir / "batch_curves.csv").name),
                "standard_curves_csv": str((samples_dir / "standard_curves.csv").name),
                "conditions_json": str((samples_dir / "conditions.json").name),
                "sample_grid": {"start_min": C.T_MIN, "stop_min": C.T_MAX, "dt_min": C.SAMPLE_DT, "n": C.N_SAMPLE},
                "processing_order": "sorted batch id; per-batch independent fit",
            },
            "condition": cond,
            "functional_representation": smooth_by_id[batch_id].to_archive_dict(),
            "morphological_features": feat,
            "shape_distance": dist,
            "detection": {"per_batch": det_row, "cohort": cohort_params},
            "attribution": attribution,
            "grading": grade,
            "legacy_check": {
                "endpoint_acidity_degt": cond["endpoint_acidity_degt"],
                "acidity_spec_degt": cond["acidity_spec_degt"],
                "legacy_acidity_pass": cond["legacy_acidity_pass"],
                "peak_single_point_ru": cond["peak_single_point_ru"],
                "peak_single_point_spec_ru": cond["peak_single_point_spec_ru"],
                "legacy_single_point_pass": cond["legacy_single_point_pass"],
                "note": "终点酸度与峰值单点为旧核对口径，仅作对照；分级与归因以整条平滑曲线形态为准。",
            },
            "evidence_index": attribution["evidence_index"],
        }
        archive_io.write_batch_archive(record, archive_dir)
        records.append(record)

    archive_io.write_features_csv(records, output_dir / "batch_features.csv")
    archive_io.write_grading_csv(records, output_dir / "grading_list.csv")
    anomaly_count = archive_io.write_anomaly_csv(records, output_dir / "anomaly_list.csv")

    grade_counts = Counter(r["grading"]["grade"] for r in records)
    summary = {
        "schema": "dairy-pipeline-summary/v1",
        "seed": C.SEED,
        "generator_version": C.GENERATOR_VERSION,
        "batch_count": len(records),
        "samples_dir": str(samples_dir),
        "output_dir": str(output_dir),
        "grade_counts": dict(grade_counts),
        "anomaly_count_csv": anomaly_count,
        "detection": cohort_params,
        "standard_reference": {
            "curve_id": C.STD_CURVE_ID,
            "peak_t_min": std_feat["peak_t_min"],
            "fwhm_min": std_feat["fwhm_min"],
            "peak_y_ru": std_feat["peak_y_ru"],
            "known_peak_t_min": C.STD_PEAK_T,
            "known_fwhm_min": round(float(2.0 * np.sqrt(2.0 * np.log(2.0)) * C.STD_SIGMA), 4),
        },
        "batch_ids": C.BATCH_IDS,
        "archive_dir": str(archive_dir),
        "outputs": {
            "grading_list": str(C.GRADING_CSV.name),
            "features": str(C.FEATURES_CSV.name),
            "anomaly_list": str(C.ANOMALY_CSV.name),
            "standard_reference": C.STANDARD_REF_JSON.name,
            "report": C.REPORT_MD.name,
        },
    }
    archive_io.write_json(output_dir / "pipeline_summary.json", summary)

    report = _build_report(records, cohort_params, summary)
    (output_dir / C.REPORT_MD.name).write_text(report, encoding="utf-8")

    return summary
