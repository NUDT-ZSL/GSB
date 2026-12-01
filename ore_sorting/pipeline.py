"""离线工作台主流水线编排与结果落盘。"""

from dataclasses import dataclass, field

import numpy as np
from sklearn.model_selection import train_test_split

from . import config
from .crosses import build_cross_features
from .encoding import FeatureEncoder, load_and_clean
from .errors import ErrorLog
from .features import build_importance_report
from .model import class_weights_from_cost, sample_weights, save_model_bundle, train_gbt
from .cost import assert_optimized_is_minimum, audit
from .scenarios import cost_reversal_test, gangue_surge_test
from .table import write_json
from .thresholds import search_thresholds


@dataclass
class PipelineResult:
    out_dir: str
    error_log: ErrorLog
    summary: dict = field(default_factory=dict)


def run_pipeline(sample_csv, out_dir, cost_matrix=None, tag="run"):
    """运行完整流水线并把所有可复核产物写入 out_dir。"""
    import os

    os.makedirs(out_dir, exist_ok=True)
    error_log = ErrorLog()
    cost_matrix = (config.default_cost_matrix() if cost_matrix is None
                   else np.asarray(cost_matrix, dtype=float))

    # 1) 读取 + 清洗（业务错误码 E1001/E1002/E1003）
    clean_table, kept = load_and_clean(sample_csv, error_log, stage="ingest")
    labels = clean_table.col(config.LABEL_COL).astype(int)

    # 8) 固定种子 + 分层切分
    indices = np.arange(len(clean_table))
    idx_train, idx_eval = train_test_split(
        indices,
        test_size=config.TEST_SIZE,
        stratify=labels,
        random_state=config.SEED,
    )
    train_table = clean_table.take(idx_train)
    eval_table = clean_table.take(idx_eval)
    split_log = _split_log(clean_table, labels, idx_train, idx_eval)
    write_json(f"{out_dir}/split_log.json", split_log)

    # 1) 编码（仅在训练集拟合）
    encoder = FeatureEncoder().fit(train_table)
    enc_train = encoder.transform(train_table)
    enc_eval = encoder.transform(eval_table)
    enc_train.to_csv(f"{out_dir}/encoded_features_train.csv")
    enc_eval.to_csv(f"{out_dir}/encoded_features_eval.csv")
    write_json(f"{out_dir}/transform_record.json", encoder.transform_record())

    # 3) 代价权重
    cls_weights = class_weights_from_cost(cost_matrix)
    y_train = enc_train.col(config.LABEL_COL).astype(int)
    y_eval = enc_eval.col(config.LABEL_COL).astype(int)
    sw_train = sample_weights(y_train, cls_weights)

    # 2) 纹理—波段受限交叉
    selector = build_cross_features(enc_train, sw_train, error_log)
    selector.add_columns(enc_train)
    selector.add_columns(enc_eval)
    write_json(f"{out_dir}/cross_retention.json", selector.retention_record())

    feature_names = encoder.feature_cols + selector.selected
    x_train = enc_train.matrix(feature_names)
    x_eval = enc_eval.matrix(feature_names)

    # 3) 代价加权 GBT
    model, train_cfg, cls_weights_fit = train_gbt(
        x_train, y_train, sw_train, cost_matrix
    )
    write_json(f"{out_dir}/training_config.json", train_cfg)
    save_model_bundle(
        f"{out_dir}/model_bundle.pkl",
        {
            "model": model,
            "encoder": encoder,
            "cross_selector": selector,
            "feature_names": feature_names,
            "cost_matrix": cost_matrix,
            "class_weights": cls_weights_fit,
            "seed": config.SEED,
        },
    )

    # 4) 同一模型上的阈值搜索
    threshold_result, cost_curve, _ = search_thresholds(
        model, x_eval, y_eval, cost_matrix
    )
    write_json(f"{out_dir}/thresholds.json", threshold_result)
    write_json(f"{out_dir}/cost_curve.json", {
        "tag": tag,
        "points": cost_curve,
        "knee_points": threshold_result["knee_points"],
    })
    _write_confusion_csv(f"{out_dir}/confusion_matrix.csv", threshold_result)

    # 6) 独立代价核算审计
    audit_report = audit(threshold_result, cost_matrix, error_log)
    minimum_ok = assert_optimized_is_minimum(threshold_result, error_log)
    audit_report["optimized_not_worse_than_baseline"] = minimum_ok
    write_json(f"{out_dir}/cost_audit.json", audit_report)

    # 5) 特征贡献（含脉石专项）
    importance = build_importance_report(
        model, feature_names, x_eval, y_eval,
        np.array(threshold_result["threshold_deltas"]), cost_matrix
    )
    write_json(f"{out_dir}/feature_importance.json", importance)

    # 7) 两个场景检验
    surge = gangue_surge_test(
        encoder, selector, model,
        np.array(threshold_result["threshold_deltas"]), cost_matrix, error_log
    )
    reversal = cost_reversal_test(
        x_eval, y_eval, model, cost_matrix,
        config.reversed_cost_matrix(), error_log
    )
    write_json(f"{out_dir}/scenario_tests.json", {
        "gangue_surge": surge,
        "cost_reversal": reversal,
    })

    summary = {
        "tag": tag,
        "n_clean_samples": len(clean_table),
        "n_train": len(idx_train),
        "n_eval": len(idx_eval),
        "n_features": len(feature_names),
        "n_cross_retained": len(selector.selected),
        "threshold_deltas": threshold_result["threshold_deltas"],
        "baseline_total_cost": threshold_result["baseline_total_cost"],
        "optimized_total_cost": threshold_result["optimized_total_cost"],
        "cost_weighted_error_rate": threshold_result["cost_weighted_error_rate"],
        "audit_consistent": audit_report["consistent"],
        "scenario_surge_passed": surge["passed"],
        "scenario_reversal_passed": reversal["passed"],
        "error_codes": error_log.codes(),
    }
    write_json(f"{out_dir}/summary.json", summary)
    write_json(f"{out_dir}/error_codes.json", {
        "codes": error_log.codes(),
        "records": error_log.as_dicts(),
    })
    return PipelineResult(out_dir=out_dir, error_log=error_log, summary=summary)


def _split_log(clean_table, labels, idx_train, idx_eval):
    def counts(idx):
        vals = labels[idx]
        return {
            config.CLASSES[k]: int((vals == k).sum())
            for k in range(config.N_CLASSES)
        }

    return {
        "seed": config.SEED,
        "test_size": config.TEST_SIZE,
        "strategy": "分层抽样 stratify=label",
        "n_total": len(clean_table),
        "train_counts": counts(idx_train),
        "eval_counts": counts(idx_eval),
        "train_index_head": idx_train[:10].tolist(),
        "eval_index_head": idx_eval[:10].tolist(),
    }


def _write_confusion_csv(path, threshold_result):
    import csv

    opt = threshold_result["optimized_confusion"]
    base = threshold_result["baseline_confusion"]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["matrix_type", "true\\pred", *config.CLASS_CN])
        for k, row in enumerate(opt):
            writer.writerow(["optimized", config.CLASS_CN[k], *row])
        for k, row in enumerate(base):
            writer.writerow(["baseline_argmax", config.CLASS_CN[k], *row])
