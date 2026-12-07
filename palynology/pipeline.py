"""End-to-end orchestration and deterministic, stable-order output writing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from .attribution import attribute_misclassifications
from .config import PipelineConfig
from .decomposition import run_pca
from .features import build_cross_table, select_cross_features
from .generator import MEASUREMENT_COLS, generate_samples
from .modeling import make_stratified_split, train_evaluate
from .preprocessing import preprocess

CSV_FORMAT = {"index": False, "float_format": "%.6f", "lineterminator": "\n"}


def _write_csv(frame: pd.DataFrame, path: Path) -> None:
    frame.to_csv(path, **CSV_FORMAT)


def _write_json(payload: dict, path: Path) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _prediction_frame(
    encoded: pd.DataFrame,
    class_result: dict,
    anomaly_result: dict,
    component_names: list[str],
    scores_full: np.ndarray,
) -> pd.DataFrame:
    frame = encoded[
        ["sample_id", "layer_name", "depth_m", "class_label", "morphology_anomaly"]
    ].copy()
    for index, pc_name in enumerate(component_names):
        frame[f"{pc_name}_score"] = np.round(scores_full[:, index], 6)

    for prefix, result in (
        ("pollen_class", class_result),
        ("morphology_anomaly", anomaly_result),
    ):
        val_index = result["val_index"]
        prediction = np.full(len(frame), "", dtype=object)
        lr_prob = np.full(len(frame), np.nan)
        gbt_prob = np.full(len(frame), np.nan)
        fused_prob = np.full(len(frame), np.nan)
        for local_pos, global_index in enumerate(val_index):
            predicted = result["pred_fused"][local_pos]
            pred_pos = result["labels"].index(predicted)
            prediction[global_index] = predicted
            lr_prob[global_index] = result["prob_lr"][local_pos, pred_pos]
            gbt_prob[global_index] = result["prob_gbt"][local_pos, pred_pos]
            fused_prob[global_index] = result["fused_prob"][local_pos, pred_pos]
        frame[f"{prefix}_prediction"] = prediction
        frame[f"{prefix}_split"] = np.where(
            np.isin(np.arange(len(frame)), val_index), "validation", "train"
        )
        frame[f"{prefix}_lr_probability"] = np.round(lr_prob, 6)
        frame[f"{prefix}_gbt_probability"] = np.round(gbt_prob, 6)
        frame[f"{prefix}_fused_probability"] = np.round(fused_prob, 6)
    return frame.sort_values("sample_id").reset_index(drop=True)


def _write_report(
    path: Path,
    config: PipelineConfig,
    feature_summary: dict,
    pca_result: dict,
    class_result: dict,
    anomaly_result: dict,
    class_errors: pd.DataFrame,
    anomaly_errors: pd.DataFrame,
    rejected: pd.DataFrame,
) -> None:
    lines = [
        "# 孢粉形态离线判别流程结果报告",
        "",
        "## 1. 运行配置",
        "",
        f"- 随机种子: `{config.seed}`",
        f"- 样本数 / 样层数: `{config.n_samples}` / `{config.n_layers}`",
        f"- 类别及比例: `{dict(zip(config.class_names, config.class_ratios))}`",
        f"- 相关强度: `{config.correlation_strength}`",
        f"- 分层留出比例: `{config.test_size}`",
        "",
        "## 2. 数据清洗与编码",
        "",
        f"- 测量列: `{MEASUREMENT_COLS}`",
        f"- 稳健 z 阈值: `{config.robust_z_threshold}`，剔除读数 `{len(rejected)}` 条",
        f"- 等频分箱数: `{config.n_bins}`，交叉候选 `{len(feature_summary['candidate_cols'])}` 列",
        f"- 入选交叉特征: `{len(feature_summary['selected_cols'])}` 列",
        "",
        "## 3. 入选交叉特征（稳定顺序）",
        "",
    ]
    lines.extend(f"- `{name}`" for name in feature_summary["selected_cols"])
    lines.extend(
        [
            "",
            "## 4. 主成分降维",
            "",
            f"- 选定低秩维度数 k: `{pca_result['chosen_k']}`",
            f"- 维度选择理由: {pca_result['chosen_reason']}",
            "- 各主成分解释方差与累计解释方差见 `09_pca_explained_variance.csv`",
            "- 载荷方向见 `10_pca_loadings.csv`",
            "",
            "## 5. 模型对照（同一划分、同一低秩表示）",
            "",
        ]
    )
    for target_label, result in (
        ("花粉类别", class_result),
        ("形态异常", anomaly_result),
    ):
        lines.append(f"### {target_label}")
        lines.append("")
        for row in result["metrics"].to_dict(orient="records"):
            recall_part = ", ".join(
                key.replace("recall_", "召回 ") + "=" + str(value)
                for key, value in row.items()
                if key.startswith("recall_")
            )
            lines.append(
                f"- `{row['model']}`: macro-F1={row['macro_f1']:.6f}; {recall_part}"
            )
        lines.append(
            f"- 融合权重 P(LR)={result['weight_lr']:.2f}, "
            f"P(GBDT)={1.0 - result['weight_lr']:.2f}"
        )
        lines.append("")
    lines.extend(
        [
            "## 6. 错分归因",
            "",
            f"- 花粉类别错分样本: `{len(class_errors)}` 条，见 `15_pollen_misclassification_attribution.csv`",
            f"- 形态异常错分样本: `{len(anomaly_errors)}` 条，见 `16_anomaly_misclassification_attribution.csv`",
            "- 每条归因包含偏离形态组合、主成分得分方向与 LR/GBDT 概率差。",
            "",
            "## 7. 可复现性",
            "",
            "- 所有随机过程固定 `seed`；输出文件采用稳定排序与固定浮点格式。",
            "- 同配置重跑同名文件逐字节一致，可按 `sample_id` 与 `depth_m` 回查。",
            "",
        ]
    )
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


def run_pipeline(config: PipelineConfig, output_dir: str | Path) -> dict:
    output_dir = Path(output_dir)
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reproducible generator.
    raw = generate_samples(config)
    _write_csv(raw, output_dir / "01_generated_measurements.csv")

    # 2. Layer-aware cleaning, imputation, robust scaling and binning.
    pre = preprocess(raw, config)
    _write_csv(pre["work"], output_dir / "02_cleaned_imputed_scaled.csv")
    _write_csv(pre["encoded"], output_dir / "03_encoded_features.csv")
    _write_csv(pre["depth_alignment"], output_dir / "04_depth_alignment.csv")
    _write_csv(pre["bin_edges"], output_dir / "05_equal_frequency_bin_edges.csv")
    if pre["rejected"].empty:
        rejected = pd.DataFrame(
            columns=[
                "sample_id", "layer_name", "depth_m", "measurement",
                "rejected_value", "layer_median", "robust_scale",
                "scale_basis", "robust_z", "criterion",
            ]
        )
    else:
        rejected = pre["rejected"]
    _write_csv(rejected, output_dir / "06_rejected_outlier_readings.csv")

    # 3. Morphology-constrained cross features.
    cross_table, pair_names = build_cross_table(pre["encoded"], config.n_bins)
    encoded = pre["encoded"]
    class_y = encoded["class_label"].to_numpy()
    anomaly_y = encoded["morphology_anomaly"].to_numpy()

    # One fixed stratified split; reuse identical indices for both targets.
    train_index, val_index = make_stratified_split(class_y, config)

    feature_selection = select_cross_features(
        cross_table, train_index, class_y[train_index], config
    )
    _write_csv(feature_selection["audit"], output_dir / "07_cross_feature_screening.csv")
    selected_cols = feature_selection["selected_cols"]
    selected_matrix = cross_table[selected_cols].to_numpy(dtype=np.float64)

    selected_list = pd.DataFrame(
        {
            "rank": np.arange(1, len(selected_cols) + 1),
            "cross_feature": selected_cols,
            "morphology_pair": selected_cols,
        }
    )
    _write_csv(selected_list, output_dir / "07_selected_cross_features.csv")

    # 4. Standardisation and PCA on the shared low-rank representation.
    pca_result = run_pca(
        selected_matrix, train_index, selected_cols, config, output_dir
    )
    _write_csv(pca_result["explained"], output_dir / "09_pca_explained_variance.csv")
    _write_csv(pca_result["loadings_wide"], output_dir / "10_pca_loadings.csv")
    _write_csv(pca_result["loading_long"], output_dir / "10_pca_loading_directions.csv")
    _write_csv(pca_result["selection_table"], output_dir / "11_pca_dimension_audit.csv")
    _write_json(
        {
            "chosen_k": pca_result["chosen_k"],
            "cumvar_threshold": config.cumvar_threshold,
            "loading_sparsity_target": config.loading_sparsity_target,
            "loading_epsilon": config.loading_epsilon,
            "reason": pca_result["chosen_reason"],
        },
        output_dir / "11_pca_dimension_selection_reason.json",
    )

    scores_full = pca_result["scores_full"]

    # 5. Shared-split training and fusion for both prediction targets.
    class_result = train_evaluate(
        scores_full, class_y, train_index, val_index, config, "pollen_class"
    )
    anomaly_result = train_evaluate(
        scores_full, anomaly_y, train_index, val_index, config, "morphology_anomaly"
    )

    combined_metrics = pd.concat(
        [class_result["metrics"], anomaly_result["metrics"]], ignore_index=True
    )
    _write_csv(combined_metrics, output_dir / "12_model_comparison.csv")
    _write_csv(class_result["confusion"], output_dir / "12_pollen_confusion_matrix.csv")
    _write_csv(anomaly_result["confusion"], output_dir / "13_anomaly_confusion_matrix.csv")
    _write_json(
        {
            "pollen_class": {
                "weight_logistic_regression": class_result["weight_lr"],
                "weight_gradient_boosting": round(1.0 - class_result["weight_lr"], 2),
            },
            "morphology_anomaly": {
                "weight_logistic_regression": anomaly_result["weight_lr"],
                "weight_gradient_boosting": round(1.0 - anomaly_result["weight_lr"], 2),
            },
        },
        output_dir / "12_fusion_weights.json",
    )
    _write_csv(class_result["weight_audit"], output_dir / "12_pollen_weight_grid.csv")
    _write_csv(anomaly_result["weight_audit"], output_dir / "13_anomaly_weight_grid.csv")

    # 6. Per-sample predictions and error attribution.
    predictions = _prediction_frame(
        encoded, class_result, anomaly_result,
        pca_result["component_names"], scores_full,
    )
    _write_csv(predictions, output_dir / "14_per_sample_predictions.csv")

    class_errors = attribute_misclassifications(
        class_result, encoded, cross_table, selected_cols, scores_full,
        pca_result["component_names"], train_index, "pollen_class", "class_label",
    )
    anomaly_errors = attribute_misclassifications(
        anomaly_result, encoded, cross_table, selected_cols, scores_full,
        pca_result["component_names"], train_index,
        "morphology_anomaly", "morphology_anomaly",
    )
    _write_csv(class_errors, output_dir / "15_pollen_misclassification_attribution.csv")
    _write_csv(anomaly_errors, output_dir / "16_anomaly_misclassification_attribution.csv")

    _write_json(config.to_dict(), output_dir / "00_run_config.json")
    _write_report(
        output_dir / "17_report.md",
        config,
        feature_selection,
        pca_result,
        class_result,
        anomaly_result,
        class_errors,
        anomaly_errors,
        rejected,
    )

    return {
        "output_dir": output_dir,
        "config": config,
        "feature_selection": feature_selection,
        "pca": pca_result,
        "class_result": class_result,
        "anomaly_result": anomaly_result,
        "class_errors": class_errors,
        "anomaly_errors": anomaly_errors,
        "rejected": rejected,
        "predictions": predictions,
    }
