"""端到端管线：需求 1→7 的编排、持久化与回看数据包；需求 8 调用独立对照。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import joblib
import numpy as np

from . import config as C
from .data_generator import generate_all
from .dataset import build_dataset
from .density import (batch_divergence_row, compute_batch_density, ranking_rows,
                       ratio_curve_rows)
from .diagnosis import build_diagnosis, decide_release, write_diagnosis_artifacts
from .independent import run_independent
from .io_csv import read_csv_dicts, write_csv_rows, write_json
from .logutil import get_logger
from .modeling import (choose_threshold, classification_metrics, feature_importance_map,
                       fit_classifier, positive_scores)
from .weights import (build_weights, clip_change_rows, distribution_row, reason_rows,
                      weight_table_rows)

LOG = get_logger("pipeline")

BEFORE_POINT = "before_unweighted_source_threshold"
AFTER_POINT = "after_transfer_weighted_target_cal"


def run_pipeline(*, regenerate_data: bool = True, run_independent_compare: bool = True) -> dict:
    C.ensure_dirs()
    LOG.info("=== 跨批次缺陷迁移管线开始 (seed=%s) ===", C.SEED)

    if regenerate_data:
        truth = generate_all(force=True)
        LOG.info("确定性样本已生成：%d 个批次", len(truth["scenarios"]))
    else:
        truth = None

    # 需求 1：读取 / 对齐 / 补齐 / 规范化并落盘
    ds = build_dataset(persist=True)
    LOG.info("特征矩阵就绪：%d 样本 × %d 特征；缺测单元 %d",
             ds.Xz.shape[0], ds.Xz.shape[1], int(ds.missing_mask.sum()))

    # 需求 2：各批次 × 设备状态的各维密度比、差异度量、偏移排序
    density_results = {bid: compute_batch_density(ds, bid) for bid in C.CURRENT_BATCH_IDS}
    curve_rows = [row for bid in C.CURRENT_BATCH_IDS
                  for row in ratio_curve_rows(density_results[bid])]
    rank_rows = [row for bid in C.CURRENT_BATCH_IDS
                 for row in ranking_rows(density_results[bid])]
    divergence_rows = [batch_divergence_row(density_results[bid]) for bid in C.CURRENT_BATCH_IDS]
    write_csv_rows(C.DIAGNOSTICS_DIR / "density_ratio_curves.csv",
                   ["target_batch", "equipment_state", "feature", "bin_index", "bin_left",
                    "bin_right", "bin_center", "ref_prop", "target_prop", "density_ratio",
                    "log_density_ratio"], curve_rows)
    write_csv_rows(C.DIAGNOSTICS_DIR / "feature_shift_ranking.csv",
                   ["target_batch", "equipment_state", "rank", "feature", "feature_cn",
                    "feature_group", "process_factor", "psi", "tv_distance", "mean_diff_std",
                    "inferred_direction", "ratio_slope_corr", "shifted_flag", "severity"],
                   rank_rows)
    write_csv_rows(C.DIAGNOSTICS_DIR / "batch_divergence.csv",
                   ["target_batch", "role", "equipment_state", "powder_lot", "scenario",
                    "reference_batches", "reference_equipment", "n_reference", "n_target",
                    "mmd_rbf", "mean_psi", "max_psi", "n_shifted_features"], divergence_rows)
    for row in divergence_rows:
        LOG.info("批次 %s 分布差异 MMD=%.4f meanPSI=%.4f 显著偏移=%d",
                 row["target_batch"], row["mmd_rbf"], row["mean_psi"], row["n_shifted_features"])

    # 需求 3：权重表、裁剪台账、逐维原因、批次分布
    weight_results = {bid: build_weights(ds, density_results[bid]) for bid in C.CURRENT_BATCH_IDS}
    wtable = [row for bid in C.CURRENT_BATCH_IDS for row in weight_table_rows(weight_results[bid])]
    changes = [row for bid in C.CURRENT_BATCH_IDS for row in clip_change_rows(weight_results[bid])]
    reasons = [row for bid in C.CURRENT_BATCH_IDS for row in reason_rows(weight_results[bid])]
    dist_rows = [distribution_row(weight_results[bid]) for bid in C.CURRENT_BATCH_IDS]
    write_csv_rows(C.TABLES_DIR / "weight_table.csv",
                    ["target_batch", "equipment_state", "table_row", "dataset_row", "source_batch",
                     "sample_id", "raw_weight", "q85_quantile", "quantile_clip_value",
                     "upper_cap", "clipped_weight", "weight_used_for_training", "was_clipped",
                     "clip_rule", "cap_hit", "top_reason_feature", "top_reason_factor",
                     "top_log_ratio_contrib"], wtable)
    write_csv_rows(C.TABLES_DIR / "clip_changes.csv",
                    ["target_batch", "equipment_state", "change_position_table_row",
                     "change_position_dataset_row", "source_batch", "sample_id",
                     "raw_weight_before", "quantile_clip_value", "upper_cap",
                     "clipped_weight_after", "training_weight_after_normalize", "clip_rule",
                     "top_reason_feature", "top_reason_factor"], changes)
    write_csv_rows(C.TABLES_DIR / "weight_reasons.csv",
                    ["target_batch", "sample_id", "source_batch", "feature", "feature_cn",
                     "process_factor", "log_ratio_contribution", "ratio_contribution"], reasons)
    write_csv_rows(C.TABLES_DIR / "weight_distribution.csv",
                    ["target_batch", "equipment_state", "n_source_samples", "raw_mean", "raw_std",
                     "raw_min", "raw_p05", "raw_p50", "raw_p85", "raw_p95", "raw_max",
                     "q_clip_value", "top_k_clipped", "upper_cap", "clipped_mean", "clipped_std",
                     "final_weight_mean", "final_weight_std", "final_weight_min", "final_weight_max",
                     "max_to_median_raw", "ess_raw", "ess_clipped", "ess_ratio_clipped",
                     "clip_changed_count", "clip_changed_fraction", "cap_hit_count"], dist_rows)
    for row in dist_rows:
        LOG.info("权重 %s：裁剪改动 %d/%d (%.1f%%)，ESS/N=%.3f，raw max=%.2f",
                 row["target_batch"], row["clip_changed_count"], row["n_source_samples"],
                 100 * row["clip_changed_fraction"], row["ess_ratio_clipped"], row["raw_max"])

    # 需求 4：基线分类器（迁移前）+ 源校准阈值
    fit_pos = np.concatenate([ds.batch_index[b] for b in C.REFERENCE_BATCH_IDS])
    base_model = fit_classifier(ds.Xz[fit_pos], ds.y[fit_pos])
    joblib.dump(base_model, C.MODEL_DIR / "baseline_rf_unweighted.joblib")
    importance = feature_importance_map(base_model, ds.feature_names)

    src_cal_pos = ds.batch_index[C.SOURCE_CALIB_BATCH_ID]
    src_scores = positive_scores(base_model, ds.Xz[src_cal_pos])
    src_choice = choose_threshold(ds.y[src_cal_pos], src_scores, policy="f1")
    t_src = src_choice.threshold
    src_cal_metrics_default = classification_metrics(ds.y[src_cal_pos], src_scores, 0.5)
    src_cal_metrics_cal = classification_metrics(ds.y[src_cal_pos], src_scores, t_src)
    LOG.info("源校准阈值 t_src=%.4f（%s）；源校准集漏检 %.3f→%.3f，误判 %.3f→%.3f",
             t_src, src_choice.rule, src_cal_metrics_default["miss_rate"],
             src_cal_metrics_cal["miss_rate"], src_cal_metrics_default["false_alarm_rate"],
             src_cal_metrics_cal["false_alarm_rate"])

    metric_rows: list[dict] = []
    calib_rows: list[dict] = []
    attribution_rows: list[dict] = []
    review_batches: dict[str, dict] = {}
    threshold_bundle = {
        "policy": {"recall_target": C.CALIB_RECALL_TARGET, "clip_top_frac": C.CLIP_TOP_FRAC,
                   "weight_cap": C.WEIGHT_CAP},
        "source_calibration_batch": C.SOURCE_CALIB_BATCH_ID,
        "source_threshold": t_src,
        "source_threshold_rule": src_choice.rule,
        "source_youden_threshold": src_choice.youden_threshold,
        "source_recall95_threshold": src_choice.recall95_threshold,
        "source_calib_default_0.5": src_cal_metrics_default,
        "source_calib_calibrated": src_cal_metrics_cal,
        "targets": {},
    }

    # 源留出批次的域内参照
    src_eval_pos = ds.batch_index[C.SOURCE_HOLDOUT_BATCH_ID]
    src_eval_scores = positive_scores(base_model, ds.Xz[src_eval_pos])
    for stage, thr in [("source_holdout_default_0.5", 0.5),
                       ("source_holdout_baseline_source_threshold", t_src)]:
        m = classification_metrics(ds.y[src_eval_pos], src_eval_scores, thr)
        metric_rows.append({"target_batch": C.SOURCE_HOLDOUT_BATCH_ID, "equipment_state": "EQ-STD",
                            "split": "source_eval",
                            "implementation": "main_rf", "operating_point": stage, **m})

    for bid in C.CURRENT_BATCH_IDS:
        wr = weight_results[bid]
        dr = density_results[bid]
        bpos = ds.batch_index[bid]
        split_arr = np.array(ds.splits)[bpos]
        calib_pos = bpos[np.where(split_arr == "calib")[0]]
        eval_pos = bpos[np.where(split_arr == "eval")[0]]

        # 需求 4：裁剪权重上重训练 + 目标校准集阈值校准
        w_model = fit_classifier(ds.Xz[fit_pos], ds.y[fit_pos], wr.weight)
        joblib.dump(w_model, C.MODEL_DIR / f"weighted_rf__{bid}.joblib")
        w_cal_scores = positive_scores(w_model, ds.Xz[calib_pos])
        choice = choose_threshold(ds.y[calib_pos], w_cal_scores, policy="f1")
        t_b = choice.threshold
        # 基线模型在同一目标校准集上的独立阈值，用于严谨的 2×2 归因。
        base_cal_scores = positive_scores(base_model, ds.Xz[calib_pos])
        base_choice = choose_threshold(ds.y[calib_pos], base_cal_scores, policy="f1")
        t_b_base = base_choice.threshold
        m_cal_default = classification_metrics(ds.y[calib_pos], w_cal_scores, 0.5)
        m_cal_cal = classification_metrics(ds.y[calib_pos], w_cal_scores, t_b)
        m_cal_f1 = classification_metrics(ds.y[calib_pos], w_cal_scores, choice.f1_threshold)
        m_cal_recall_floor = classification_metrics(ds.y[calib_pos], w_cal_scores,
                                                      choice.recall_floor_threshold)
        m_cal_youden = classification_metrics(ds.y[calib_pos], w_cal_scores,
                                               choice.youden_threshold)
        m_cal_recall95 = classification_metrics(ds.y[calib_pos], w_cal_scores,
                                                 choice.recall95_threshold)
        calib_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                           "dataset_split": "target_calib_audit", "model": "weighted_rf_clipped",
                           "stage": "default_threshold_0.5", "threshold": 0.5, **m_cal_default})
        calib_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                           "dataset_split": "target_calib_audit", "model": "weighted_rf_clipped",
                           "stage": "calibrated_f1_primary", "threshold": t_b, **m_cal_cal})
        calib_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                           "dataset_split": "target_calib_audit", "model": "weighted_rf_clipped",
                           "stage": "calibrated_recall_floor85",
                           "threshold": choice.recall_floor_threshold, **m_cal_recall_floor})
        calib_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                           "dataset_split": "target_calib_audit", "model": "weighted_rf_clipped",
                           "stage": "calibrated_youden", "threshold": choice.youden_threshold,
                           **m_cal_youden})
        calib_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                           "dataset_split": "target_calib_audit", "model": "weighted_rf_clipped",
                           "stage": "calibrated_recall95_conservative",
                           "threshold": choice.recall95_threshold, **m_cal_recall95})
        threshold_bundle["targets"][bid] = {
            "calib_n": int(calib_pos.size),
            "threshold": t_b,
            "rule": choice.rule,
            "baseline_target_calibrated_threshold": t_b_base,
            "f1_threshold": choice.f1_threshold,
            "recall_floor85_threshold": choice.recall_floor_threshold,
            "calib_recall_at_choice": choice.recall,
            "calib_precision_at_choice": choice.precision,
            "calib_f1_at_choice": choice.f1,
            "youden_threshold": choice.youden_threshold,
            "recall95_threshold": choice.recall95_threshold,
            "calib_default_0.5": m_cal_default,
            "calib_calibrated": m_cal_cal,
            "calib_f1": m_cal_f1,
            "calib_recall_floor85": m_cal_recall_floor,
            "calib_youden": m_cal_youden,
            "calib_recall95": m_cal_recall95,
            "classifier_artifact": str(C.MODEL_DIR / f"weighted_rf__{bid}.joblib"),
        }
        LOG.info("批次 %s 校准阈值(%s) t=%.4f；校准集漏检 %.3f→%.3f，误判 %.3f→%.3f；"
                 "recall95 保守阈值=%.4f",
                 bid, choice.rule, t_b, m_cal_default["miss_rate"], m_cal_cal["miss_rate"],
                 m_cal_default["false_alarm_rate"], m_cal_cal["false_alarm_rate"],
                 choice.recall95_threshold)

        # 需求 5：留出评估集上的 2×2 因子对照（重加权 × 阈值）
        base_eval_scores = positive_scores(base_model, ds.Xz[eval_pos])
        w_eval_scores = positive_scores(w_model, ds.Xz[eval_pos])
        points = [
            ("base_default_0.5", "baseline_rf", base_eval_scores, 0.5),
            (BEFORE_POINT, "baseline_rf_unweighted", base_eval_scores, t_src),
            ("threshold_only_unweighted_target_cal", "baseline_rf_unweighted", base_eval_scores, t_b_base),
            ("reweight_only_weighted_source_threshold", "weighted_rf_clipped", w_eval_scores, t_src),
            ("weighted_default_0.5", "weighted_rf_clipped", w_eval_scores, 0.5),
            (AFTER_POINT, "weighted_rf_clipped", w_eval_scores, t_b),
        ]
        metrics_by_point: dict[str, dict] = {}
        for stage, model_name, scores, thr in points:
            m = classification_metrics(ds.y[eval_pos], scores, thr)
            metrics_by_point[stage] = m
            metric_rows.append({"target_batch": bid, "equipment_state": wr.equipment_state,
                                "split": "target_eval_heldout", "implementation": "main_rf",
                                "operating_point": stage, "model": model_name, **m})

        m0 = metrics_by_point[BEFORE_POINT]["miss_rate"]
        m_t = metrics_by_point["threshold_only_unweighted_target_cal"]["miss_rate"]
        m_w = metrics_by_point["reweight_only_weighted_source_threshold"]["miss_rate"]
        m_wt = metrics_by_point[AFTER_POINT]["miss_rate"]
        effect_reweight = 0.5 * ((m_w - m0) + (m_wt - m_t))
        effect_threshold = 0.5 * ((m_t - m0) + (m_wt - m_w))
        if effect_reweight < -0.02 and effect_reweight <= effect_threshold:
            driver = "reweighting"
        elif effect_threshold < -0.02 and effect_threshold < effect_reweight:
            driver = "threshold_adjustment"
        elif m_wt < m0 - 0.02:
            driver = "combined_reweight_and_threshold"
        else:
            driver = "no_material_change"
        attribution_rows.append({
            "target_batch": bid,
            "equipment_state": wr.equipment_state,
            "before_miss_rate": m0,
            "threshold_only_miss_rate": m_t,
            "reweight_only_miss_rate": m_w,
            "after_miss_rate": m_wt,
            "miss_delta_after_minus_before": round(m_wt - m0, 5),
            "reweight_main_effect_on_miss": round(effect_reweight, 5),
            "threshold_main_effect_on_miss": round(effect_threshold, 5),
            "improvement_driver": driver,
            "before_recall": metrics_by_point[BEFORE_POINT]["recall"],
            "after_recall": metrics_by_point[AFTER_POINT]["recall"],
            "before_accuracy": metrics_by_point[BEFORE_POINT]["accuracy"],
            "after_accuracy": metrics_by_point[AFTER_POINT]["accuracy"],
            "before_false_alarm_rate": metrics_by_point[BEFORE_POINT]["false_alarm_rate"],
            "after_false_alarm_rate": metrics_by_point[AFTER_POINT]["false_alarm_rate"],
        })
        LOG.info("批次 %s 迁移前后漏检 %.3f→%.3f（Δ=%+.3f），归因=%s",
                 bid, m0, m_wt, m_wt - m0, driver)

        # 需求 6：诊断报告与补采样组合
        diagnosis = build_diagnosis(ds, dr, importance)
        dist = distribution_row(wr)
        release = decide_release(metrics_by_point[AFTER_POINT], diagnosis, dist)

        # 需求 7：逐样本回看数据包（整批打分，含 split 与真实标注供复核）
        all_scores_transfer = positive_scores(w_model, ds.Xz[bpos])
        all_scores_base = positive_scores(base_model, ds.Xz[bpos])
        sample_reviews = []
        for local_i, global_i in enumerate(bpos):
            sid = ds.sample_ids[int(global_i)]
            sample_reviews.append({
                "sample_id": sid,
                "layer_id": ds.layer_ids[int(global_i)],
                "split": ds.splits[int(global_i)],
                "y_true": int(ds.y[int(global_i)]),
                "score_baseline": round(float(all_scores_base[local_i]), 5),
                "score_transfer": round(float(all_scores_transfer[local_i]), 5),
                "pred_before": int(all_scores_base[local_i] >= t_src),
                "pred_after": int(all_scores_transfer[local_i] >= t_b),
                "layer_release_after": "hold_for_inspection" if all_scores_transfer[local_i] >= t_b
                else "release_layer",
            })
        # 权重回看对象是源训练样本（weight_table.csv / weight_reasons.csv），
        # 这里附带该批次被加高权重的 Top 样本摘要，便于 JSON 直接展示。
        bid_weight_rows = [r for r in wtable if r["target_batch"] == bid]
        top_weight_samples = sorted(bid_weight_rows,
                                   key=lambda r: float(r["weight_used_for_training"]),
                                   reverse=True)[:15]
        weight_highlights = [{
            "sample_id": r["sample_id"],
            "source_batch": r["source_batch"],
            "raw_weight": r["raw_weight"],
            "clipped_weight": r["clipped_weight"],
            "weight_used_for_training": r["weight_used_for_training"],
            "was_clipped": r["was_clipped"],
            "clip_rule": r["clip_rule"],
            "top_reason_feature": r["top_reason_feature"],
            "top_reason_factor": r["top_reason_factor"],
            "top_log_ratio_contrib": r["top_log_ratio_contrib"],
        } for r in top_weight_samples]

        review_batches[bid] = {
            "meta": next(m for m in ds.batch_meta if m["batch_id"] == bid),
            "divergence": batch_divergence_row(dr),
            "ranking": ranking_rows(dr),
            "diagnosis": diagnosis,
            "weight_distribution": dist,
            "threshold": threshold_bundle["targets"][bid],
            "metrics_by_point": metrics_by_point,
            "attribution": attribution_rows[-1],
            "release": release,
            "sample_reviews": sample_reviews,
            "weight_highlights": weight_highlights,
        }

    write_csv_rows(C.METRICS_DIR / "batch_metrics.csv",
                    ["target_batch", "equipment_state", "split", "implementation", "operating_point",
                     "model", "threshold", "accuracy", "precision", "recall", "miss_rate",
                     "false_alarm_rate", "specificity", "f1", "tp", "fp", "tn", "fn", "n",
                     "n_positive", "n_negative", "predicted_positive"], metric_rows)
    write_csv_rows(C.METRICS_DIR / "calibration_comparison.csv",
                    ["target_batch", "equipment_state", "dataset_split", "model", "stage",
                     "threshold", "accuracy", "precision", "recall", "miss_rate",
                     "false_alarm_rate", "specificity", "f1", "tp", "fp", "tn", "fn", "n",
                     "n_positive", "n_negative", "predicted_positive"], calib_rows)
    write_csv_rows(C.METRICS_DIR / "transfer_attribution.csv",
                    ["target_batch", "equipment_state", "before_miss_rate", "threshold_only_miss_rate",
                     "reweight_only_miss_rate", "after_miss_rate", "miss_delta_after_minus_before",
                     "reweight_main_effect_on_miss", "threshold_main_effect_on_miss",
                     "improvement_driver", "before_recall", "after_recall", "before_accuracy",
                     "after_accuracy", "before_false_alarm_rate", "after_false_alarm_rate"],
                    attribution_rows)
    write_json(C.METRICS_DIR / "thresholds.json", threshold_bundle)

    diagnoses = [review_batches[bid]["diagnosis"] for bid in C.CURRENT_BATCH_IDS]
    write_diagnosis_artifacts(diagnoses)

    review_bundle = {
        "title": "金属增材制造跨批次缺陷迁移 · 质检员回看数据包",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": C.SEED,
        "feature_order": ds.feature_names,
        "source_reference_batches": C.REFERENCE_BATCH_IDS,
        "source_threshold": t_src,
        "policy": threshold_bundle["policy"],
        "batches": review_batches,
    }
    write_json(C.REVIEW_DIR / "batch_review.json", review_bundle)

    # 需求 8：独立对照实现（读取已落盘的主流程权重/指标做方向一致性比较）
    comparison_summary = None
    if run_independent_compare:
        comparison_summary = run_independent(ds)
        LOG.info("独立对照完成：全部批次方向稳健=%s", comparison_summary["all_batches_robust"])

    manifest = _write_manifest(truth, review_batches, comparison_summary)
    _append_history(review_batches, comparison_summary)
    LOG.info("=== 管线完成，产物目录 %s ===", C.ARTIFACT_DIR)
    return {"review": review_bundle, "comparison": comparison_summary, "manifest": manifest}


def _write_manifest(truth, review_bundle, comparison_summary) -> dict:
    key_files = [
        C.PROCESSED_DIR / "normalized_features.csv",
        C.TABLES_DIR / "weight_table.csv",
        C.TABLES_DIR / "clip_changes.csv",
        C.TABLES_DIR / "weight_distribution.csv",
        C.DIAGNOSTICS_DIR / "feature_shift_ranking.csv",
        C.DIAGNOSTICS_DIR / "batch_divergence.csv",
        C.DIAGNOSTICS_DIR / "resampling_plan.csv",
        C.METRICS_DIR / "batch_metrics.csv",
        C.METRICS_DIR / "calibration_comparison.csv",
        C.METRICS_DIR / "transfer_attribution.csv",
        C.METRICS_DIR / "thresholds.json",
        C.REVIEW_DIR / "batch_review.json",
        C.COMPARISON_DIR / "comparison_summary.json",
        C.GROUND_TRUTH_DIR / "shift_truth.json",
    ]
    files_meta = {}
    for path in key_files:
        if path.exists():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            files_meta[str(path.relative_to(C.REPO_ROOT))] = {"bytes": path.stat().st_size, "sha256_16": digest}
    manifest = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": C.SEED,
        "python": _python_version(),
        "key_artifacts": files_meta,
        "batch_summary": {
            bid: {
                "branch": review_bundle[bid]["diagnosis"]["branch"],
                "before_miss": review_bundle[bid]["attribution"]["before_miss_rate"],
                "after_miss": review_bundle[bid]["attribution"]["after_miss_rate"],
                "delta_miss": review_bundle[bid]["attribution"]["miss_delta_after_minus_before"],
                "driver": review_bundle[bid]["attribution"]["improvement_driver"],
                "release": review_bundle[bid]["release"]["verdict"],
            } for bid in C.CURRENT_BATCH_IDS
        },
        "independent_all_robust": None if comparison_summary is None
        else comparison_summary["all_batches_robust"],
    }
    write_json(C.ARTIFACT_DIR / "run_manifest.json", manifest)
    return manifest


def _append_history(review_bundle: dict, comparison_summary) -> None:
    history_path = C.ARTIFACT_DIR / "run_history.jsonl"
    entry = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": C.SEED,
        "batches": {
            bid: {
                "branch": review_bundle[bid]["diagnosis"]["branch"],
                "before_miss": review_bundle[bid]["attribution"]["before_miss_rate"],
                "after_miss": review_bundle[bid]["attribution"]["after_miss_rate"],
                "delta_miss": review_bundle[bid]["attribution"]["miss_delta_after_minus_before"],
                "driver": review_bundle[bid]["attribution"]["improvement_driver"],
                "release_verdict": review_bundle[bid]["release"]["verdict"],
            } for bid in C.CURRENT_BATCH_IDS
        },
        "independent_all_robust": None if comparison_summary is None
        else comparison_summary["all_batches_robust"],
    }
    with open(history_path, "a", encoding="utf-8") as handle:
        handle.write(__import__("json").dumps(entry, ensure_ascii=False) + "\n")


def _python_version() -> str:
    import sys
    return sys.version.split()[0]
