"""端到端流水线：生成数据 -> 校验 -> 分层切分 -> 训练 -> 反事实搜索
-> 约束检查 -> 评分 -> 去重归因清单 -> 写出全部产物。

用法：
    python -m spectra_lab.pipeline                 # 写入仓库 outputs/
    python -m spectra_lab.pipeline --output-dir outputs/rerun_a
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from sklearn.model_selection import train_test_split

from . import config as cfg
from .attribution import aggregate_attributions, build_attribution_record
from .constraints import evaluate_feasibility
from .counterfactual import CounterfactualSearcher
from .features import SpectrumEncoder
from .model import GBDTEnsemble, compute_metrics
from .scoring import score_counterfactual
from .seed_data import generate_dataset, write_dataset
from .validation import load_raw_rows, validate_rows
from .utils import write_json

OUTPUT_FILES = [
    "anomalies.json",
    "dataset_summary.json",
    "feature_engineering.json",
    "model_metrics.json",
    "predictions.json",
    "counterfactuals.json",
    "attribution_list.json",
    "run_summary.json",
]


def _write_anomalies_csv(path: Path, anomalies: List[Dict[str, Any]]) -> None:
    fields = [
        "anomaly_id", "sample_id", "row_index", "field", "field_label_zh",
        "business_code", "severity", "raw_value", "parsed_value",
        "material_label", "sample_group", "message_zh",
    ]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for anomaly in anomalies:
            writer.writerow(anomaly)


def run_pipeline(output_dir: Path | str | None = None, *, write_data: bool = True) -> Dict[str, Any]:
    output_dir = Path(output_dir) if output_dir is not None else cfg.OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    model_config = cfg.load_model_config()
    instrument_config = cfg.load_instrument_ranges()
    physical_config = cfg.load_physical_constraints()
    seed = int(model_config["master_seed"])
    name_map = cfg.class_name_map(model_config)
    feature_order = cfg.FEATURE_ORDER

    # 1) 固定种子生成样本与曲线，并落盘 CSV/JSON（仓库内生成脚本产物）。
    dataset = generate_dataset(model_config)
    if write_data:
        write_dataset(dataset, cfg.DATA_DIR)

    # 2) 读取 CSV 并逐条校验；非法样本拒绝，不进入后续路径。
    raw_rows = load_raw_rows(cfg.SAMPLE_CSV)
    validation = validate_rows(raw_rows, instrument_config)
    write_json(
        output_dir / "anomalies.json",
        {
            "schema": "spectral-anomalies-v1",
            "source_csv": cfg.SAMPLE_CSV.name,
            "summary": validation.to_summary(),
            "anomalies": validation.anomalies,
        },
    )
    _write_anomalies_csv(output_dir / "anomalies.csv", validation.anomalies)

    records = validation.valid_records
    write_json(
        output_dir / "dataset_summary.json",
        {
            "master_seed": seed,
            "generator_manifest": dataset["manifest"],
            "validation_summary": validation.to_summary(),
            "feature_columns": feature_order,
            "label_column": "material_label",
            "classes": model_config["classes"],
        },
    )

    # 3) 分层切分（固定种子；按材料标签分层）。
    #    常规合成样本使用 sklearn 分层 train_test_split；
    #    编号 CASE-* 的定向复核探针是固定设计的边界/主线案例，全部固定进入留出集，
    #    保证“磷酸盐->硅酸盐”主线与越界拒绝案例在每次重跑中都可核对。
    split_cfg = model_config["split"]
    probe_records = [record for record in records if record.get("sample_group") == "probe"]
    bulk_records = [record for record in records if record.get("sample_group") != "probe"]
    indices = np.arange(len(bulk_records))
    labels = [record["material_label"] for record in bulk_records]
    train_idx, test_idx = train_test_split(
        indices,
        test_size=float(split_cfg["test_size"]),
        stratify=labels,
        random_state=int(split_cfg["random_state"]),
    )
    train_records = [bulk_records[int(i)] for i in train_idx]
    bulk_test_records = [bulk_records[int(i)] for i in test_idx]
    test_records = bulk_test_records + probe_records

    # 4) 特征工程：峰位等宽分箱 + 峰高强度方差筛选。
    encoder = SpectrumEncoder(model_config).fit(train_records)
    x_train = encoder.encode(train_records)
    x_test = encoder.encode(test_records)
    y_train = [record["material_label"] for record in train_records]
    y_test = [record["material_label"] for record in test_records]
    write_json(
        output_dir / "feature_engineering.json",
        {
            "master_seed": seed,
            "split": {
                "strategy": split_cfg["strategy"],
                "test_size": split_cfg["test_size"],
                "random_state": split_cfg["random_state"],
                "train_count": len(train_records),
                "bulk_test_count": len(bulk_test_records),
                "probe_holdout_count": len(probe_records),
                "test_count": len(test_records),
            },
            **encoder.artifact(),
        },
    )

    # 5) 训练梯度提升树集成并输出留出集概率与混淆矩阵。
    model = GBDTEnsemble(model_config).fit(x_train, y_train)
    test_proba = model.predict_proba(x_test)
    test_pred_index = np.argmax(test_proba, axis=1)
    test_pred_codes = [model.class_codes[int(i)] for i in test_pred_index]
    metrics = compute_metrics(y_test, test_pred_codes, model_config)
    metrics["master_seed"] = seed
    metrics["ensemble_member_seeds"] = model.member_seeds()
    metrics["split"] = {
        "train_count": len(train_records),
        "test_count": len(test_records),
        "test_size": split_cfg["test_size"],
        "random_state": split_cfg["random_state"],
    }
    write_json(output_dir / "model_metrics.json", metrics)

    prediction_samples: List[Dict[str, Any]] = []
    for row_index, record in enumerate(test_records):
        pred_code = test_pred_codes[row_index]
        probabilities = {
            code: round(float(test_proba[row_index, column]), 9)
            for column, code in enumerate(model.class_codes)
        }
        prediction_samples.append(
            {
                "sample_id": record["sample_id"],
                "sample_group": record.get("sample_group", "bulk"),
                "true_label": record["material_label"],
                "true_label_zh": name_map[record["material_label"]],
                "predicted_class": pred_code,
                "predicted_class_zh": name_map[pred_code],
                "is_correct": record["material_label"] == pred_code,
                "probabilities": probabilities,
            }
        )
    write_json(
        output_dir / "predictions.json",
        {
            "schema": "spectral-predictions-v1",
            "master_seed": seed,
            "class_order": model_config["classes"],
            "test_count": len(test_records),
            "samples": prediction_samples,
        },
    )

    # 6) 逐留出样本反事实搜索 + 约束检查 + 评分。
    searcher = CounterfactualSearcher(model, encoder, model_config, instrument_config)
    counterfactuals: List[Dict[str, Any]] = []
    attribution_candidates: List[Dict[str, Any]] = []
    flip_success = 0
    feasible_count = 0

    for record, predicted_code in zip(test_records, test_pred_codes):
        cf = searcher.search(record, predicted_code)
        cf["sample_group"] = record.get("sample_group", "bulk")
        cf["true_label"] = record["material_label"]
        cf["true_label_zh"] = name_map[record["material_label"]]
        cf["predicted_class_zh"] = name_map[predicted_code]

        if cf["flip_found"]:
            flip_success += 1
            original_vector = {feature: float(record[feature]) for feature in feature_order}
            feasibility = evaluate_feasibility(
                original_vector, cf["changes"], instrument_config, physical_config
            )
            cf["feasibility"] = feasibility
            if feasibility["feasible"]:
                cf["score"] = score_counterfactual(
                    float(cf["weighted_distance"]),
                    float(cf["confidence_gain"]),
                    model_config["scoring"],
                )
                feasible_count += 1
            else:
                cf["score"] = None
            attribution_candidates.append(build_attribution_record(cf, model_config))
        else:
            cf["feasibility"] = None
            cf["score"] = None
        counterfactuals.append(cf)

    write_json(
        output_dir / "counterfactuals.json",
        {
            "schema": "spectral-counterfactuals-v1",
            "master_seed": seed,
            "search_config": model_config["counterfactual_search"],
            "total_test_samples": len(test_records),
            "flip_success": flip_success,
            "feasible_counterfactuals": feasible_count,
            "counterfactuals": counterfactuals,
        },
    )

    # 7) 按预测类别汇总、评分降序、相同改动集合去重，产出归因清单。
    aggregated = aggregate_attributions(attribution_candidates, model_config)
    write_json(
        output_dir / "attribution_list.json",
        {
            "schema": "spectral-attribution-list-v1",
            "master_seed": seed,
            "scoring_config": model_config["scoring"],
            "summary": aggregated["summary"],
            "dedup_groups": aggregated["dedup_groups"],
            "attributions": aggregated["attributions"],
        },
    )

    # 8) 运行摘要（只含相对文件名，保证两次运行可逐字段对比）。
    cf_by_sample = {cf["sample_id"]: cf for cf in counterfactuals}
    attr_by_sample: Dict[str, Dict[str, Any]] = {}
    for record in aggregated["attributions"]:
        attr_by_sample[record["sample_id"]] = record
        for duplicate_id in record.get("duplicate_samples", []):
            attr_by_sample.setdefault(duplicate_id, record)
    story_cases: List[Dict[str, Any]] = []
    for item in prediction_samples:
        if not (item["true_label"] == "phosphate" and item["predicted_class"] == "silicate"):
            continue
        cf = cf_by_sample.get(item["sample_id"], {})
        attr = attr_by_sample.get(item["sample_id"])
        story_cases.append(
            {
                "sample_id": item["sample_id"],
                "sample_group": item.get("sample_group", ""),
                "true_label": item["true_label"],
                "true_label_zh": item["true_label_zh"],
                "predicted_class": item["predicted_class"],
                "predicted_class_zh": item["predicted_class_zh"],
                "predicted_probability_silicate": item["probabilities"].get("silicate"),
                "target_class": cf.get("target_class"),
                "target_class_zh": name_map.get(cf.get("target_class"), cf.get("target_class")),
                "flip_found": cf.get("flip_found", False),
                "changes": cf.get("changes", []),
                "weighted_distance": cf.get("weighted_distance"),
                "confidence_gain": cf.get("confidence_gain"),
                "feasible": (cf.get("feasibility") or {}).get("feasible"),
                "rejection_reasons": (cf.get("feasibility") or {}).get("rejection_reasons", []),
                "attribution_id": attr["attribution_id"] if attr else None,
                "attribution_representative_sample_id": attr["sample_id"] if attr else None,
                "feasibility_score": attr["feasibility_score"] if attr else None,
            }
        )
    run_summary = {
        "schema": "spectral-run-summary-v1",
        "master_seed": seed,
        "output_files": OUTPUT_FILES,
        "data_files": ["spectra_samples.csv", "spectra_curves.json", "generation_manifest.json"],
        "counts": {
            "generated_rows": dataset["manifest"]["total_rows"],
            "anomaly_records": len(validation.anomalies),
            "rejected_samples": len(validation.rejected_ids),
            "valid_samples": len(records),
            "train_samples": len(train_records),
            "test_samples": len(test_records),
            "test_correct": metrics["correct"],
            "test_accuracy": metrics["accuracy"],
            "counterfactual_flips": flip_success,
            "feasible_counterfactuals": feasible_count,
            "attribution_records": aggregated["summary"]["deduped_attributions"],
            "feasible_attributions": aggregated["summary"]["feasible"],
            "infeasible_attributions": aggregated["summary"]["infeasible"],
            "dedup_removed": aggregated["summary"]["dedup_removed"],
        },
        "phosphate_as_silicate_cases": story_cases,
        "rejection_code_counts": validation.to_summary()["business_code_counts"],
        "constraint_violation_code_counts": _violation_counts(aggregated["attributions"]),
    }
    write_json(output_dir / "run_summary.json", run_summary)

    return {
        "output_dir": output_dir,
        "run_summary": run_summary,
        "metrics": metrics,
        "attribution_summary": aggregated["summary"],
        "anomalies": validation.anomalies,
        "counterfactuals": counterfactuals,
    }


def _violation_counts(attributions: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for record in attributions:
        for reason in record.get("rejection_reasons", []):
            code = reason["code"]
            counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="光谱反事实工作台流水线")
    parser.add_argument("--output-dir", default=None, help="产物输出目录（默认 outputs/）")
    parser.add_argument("--no-write-data", action="store_true", help="不重新生成 data/ 下样本")
    args = parser.parse_args(argv)
    result = run_pipeline(args.output_dir, write_data=not args.no_write_data)
    summary = result["run_summary"]
    print("=" * 72)
    print("光谱反事实流水线完成")
    print(f"  输出目录: {result['output_dir']}")
    for key, value in summary["counts"].items():
        print(f"  {key}: {value}")
    print(f"  磷酸盐->硅酸盐 案例: {summary['phosphate_as_silicate_cases']}")
    print(f"  输入异常业务码计数: {summary['rejection_code_counts']}")
    print(f"  反事实越界约束码计数: {summary['constraint_violation_code_counts']}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
