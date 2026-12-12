"""Acceptance metrics corresponding to the four hard business limits."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

from .contracts import InputBundle, canonical_cause


def classification_metrics(y_true: pd.Series, y_pred: pd.Series, class_order: list[str]) -> dict[str, Any]:
    y_true = y_true.astype(str)
    y_pred = y_pred.astype(str)
    labels = [code for code in class_order if code in set(y_true) or code in set(y_pred)]
    macro_f1 = float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0))
    recalls = recall_score(y_true, y_pred, labels=labels, average=None, zero_division=0)
    precisions = precision_score(y_true, y_pred, labels=labels, average=None, zero_division=0)
    f1s = f1_score(y_true, y_pred, labels=labels, average=None, zero_division=0)
    support = pd.Series(y_true).value_counts().to_dict()
    per_class = {}
    for index, code in enumerate(labels):
        per_class[code] = {
            "precision": float(precisions[index]),
            "recall": float(recalls[index]),
            "f1": float(f1s[index]),
            "support": int(support.get(code, 0)),
        }
    confusion = confusion_matrix(y_true, y_pred, labels=labels).tolist()
    return {
        "macro_f1": macro_f1,
        "per_class": per_class,
        "confusion_labels": labels,
        "confusion_matrix": confusion,
        "erosion_recall": per_class.get("erosion", {}).get("recall", 0.0),
        "stable_recall": per_class.get("stable", {}).get("recall", 0.0),
        "predicted_counts": y_pred.value_counts().to_dict(),
        "true_counts": y_true.value_counts().to_dict(),
    }


def _cause_truth_map(bundle: InputBundle) -> dict[str, str]:
    if bundle.cause_truth is None or bundle.cause_truth.empty:
        return {}
    frame = bundle.cause_truth
    cause_column = "cause_code" if "cause_code" in frame.columns else None
    if cause_column is None and "error_cause" in frame.columns:
        frame = frame.copy()
        frame["cause_code"] = frame["error_cause"].map(canonical_cause)
        cause_column = "cause_code"
    if cause_column is None:
        for column in frame.columns:
            mapped = frame[column].map(canonical_cause)
            if mapped.notna().any():
                frame = frame.copy()
                frame["cause_code"] = mapped
                cause_column = "cause_code"
                break
    if cause_column is None:
        return {}
    return {str(row["segment_id"]): str(row[cause_column]) for _, row in frame.iterrows() if pd.notna(row.get(cause_column))}


def evaluate_results(
    predictions: pd.DataFrame,
    disagreement_list: pd.DataFrame,
    attributions: pd.DataFrame,
    bundle: InputBundle,
    class_order: list[str],
) -> dict[str, Any]:
    required = {"segment_id", "in_holdout", "fusion_code", "true_code"}
    missing_columns = required - set(predictions.columns)
    if missing_columns:
        raise ValueError(f"predictions 缺少验收列: {sorted(missing_columns)}")

    hold = predictions[predictions["in_holdout"].astype(bool)].copy()
    n_holdout = int(len(hold))
    if n_holdout == 0:
        raise ValueError("没有留出岸段，无法计算业务验收指标")

    class_metrics = classification_metrics(hold["true_code"], hold["fusion_code"], class_order)
    predicted_erosion_count = int((hold["fusion_code"] == "erosion").sum())
    all_erosion_cheat = predicted_erosion_count == n_holdout

    model_pred_columns = [c for c in ("model_pred_hgb", "model_pred_logreg", "model_pred_rf") if c in hold.columns]
    raw_disagreement: set[str] = set()
    if len(model_pred_columns) >= 2:
        for _, row in hold.iterrows():
            labels = {str(row[column]) for column in model_pred_columns if pd.notna(row[column])}
            if len(labels) >= 2:
                raw_disagreement.add(str(row["segment_id"]))
    listed = [str(sid) for sid in disagreement_list["segment_id"]] if not disagreement_list.empty else []
    listed_set = set(listed)
    omitted = sorted(raw_disagreement - listed_set)
    extra_listed = sorted(listed_set - raw_disagreement)
    disagreement_ratio = len(listed_set) / n_holdout

    errors_all = {
        str(row.segment_id)
        for row in hold.itertuples()
        if str(row.true_code) != str(row.fusion_code)
    }
    error_in_disagreement = errors_all & raw_disagreement

    ordered_list = disagreement_list.copy()
    if "review_rank" in ordered_list.columns:
        ordered_list = ordered_list.sort_values("review_rank", kind="stable")
    elif "urgency_score" in ordered_list.columns:
        ordered_list = ordered_list.sort_values(["urgency_score", "segment_id"], ascending=[False, True], kind="stable")
    d_count = len(ordered_list)
    top_count_ceil = max(1, math.ceil(d_count / 2)) if d_count else 0
    top_count_floor = d_count // 2
    top_ids = [str(sid) for sid in ordered_list["segment_id"].head(top_count_ceil)]
    top_set = set(top_ids)
    top_error_coverage_all = len(top_set & errors_all) / len(errors_all) if errors_all else 1.0
    top_error_coverage_in_d = len(top_set & error_in_disagreement) / len(error_in_disagreement) if error_in_disagreement else 1.0
    ranking_coverage_for_check = top_error_coverage_in_d if error_in_disagreement else top_error_coverage_all
    top_half_ratio = top_count_ceil / n_holdout
    floor_top_ids = set(str(sid) for sid in ordered_list["segment_id"].head(top_count_floor))
    floor_coverage_all = len(floor_top_ids & errors_all) / len(errors_all) if errors_all else 1.0
    floor_top_ratio = top_count_floor / n_holdout

    truth_causes = _cause_truth_map(bundle)
    attr_by_sid = {}
    if not attributions.empty:
        for _, row in attributions.iterrows():
            attr_by_sid[str(row["segment_id"])] = row
    scored_cause_records: list[dict[str, Any]] = []
    cause_matches = 0
    cause_total = 0
    for sid in sorted(error_in_disagreement):
        truth_cause = truth_causes.get(sid)
        attr = attr_by_sid.get(sid)
        if truth_cause is None or attr is None:
            continue
        predicted_cause = str(attr.get("cause_code", ""))
        predicted_family = str(attr.get("cause_family", ""))
        truth_family = "missing_dominant" if truth_cause == "missing_dominant" else (
            "observed_dominant" if truth_cause in {"observed_dominant", "observed_wet_sand_jump", "observed_wave_tide", "observed_indicator_conflict", "observed_boundary"} else truth_cause
        )
        match = predicted_cause == truth_cause or predicted_family == truth_family or canonical_cause(predicted_cause) == canonical_cause(truth_cause)
        cause_total += 1
        cause_matches += int(match)
        scored_cause_records.append({
            "segment_id": sid,
            "true_cause": truth_cause,
            "predicted_cause": predicted_cause,
            "predicted_family": predicted_family,
            "match": bool(match),
        })
    attribution_consistency = cause_matches / cause_total if cause_total else None

    high_missing_counts = {"missing_dominant": 0, "observed_dominant": 0, "other": 0}
    if "missing_cell_ratio" in predictions.columns:
        ratio_map = {str(row.segment_id): float(row.missing_cell_ratio) for row in hold.itertuples()}
    elif "missing_cell_ratio" in disagreement_list.columns:
        ratio_map = {str(row.segment_id): float(row.missing_cell_ratio) for row in disagreement_list.itertuples()}
    else:
        ratio_map = {}
    for sid in listed_set:
        if ratio_map.get(sid, 0.0) <= 0.20:
            continue
        attr = attr_by_sid.get(sid)
        cause = str(attr.get("cause_code", "")) if attr is not None else ""
        family = str(attr.get("cause_family", "")) if attr is not None else ""
        normalized = canonical_cause(cause) or canonical_cause(family) or ""
        if normalized == "missing_dominant" or cause == "missing_dominant":
            high_missing_counts["missing_dominant"] += 1
        elif normalized in {"observed_dominant", "observed_wet_sand_jump", "observed_wave_tide", "observed_indicator_conflict", "observed_boundary"} or family == "observed_dominant":
            high_missing_counts["observed_dominant"] += 1
        else:
            high_missing_counts["other"] += 1

    checks = {
        "macro_f1_ge_0_78": class_metrics["macro_f1"] >= 0.78,
        "erosion_recall_ge_0_82": class_metrics["erosion_recall"] >= 0.82,
        "stable_recall_ge_0_65": class_metrics["stable_recall"] >= 0.65,
        "not_all_erosion": not all_erosion_cheat and predicted_erosion_count < n_holdout,
        "disagreement_omission_zero": len(omitted) == 0,
        "disagreement_ratio_le_0_30": disagreement_ratio <= 0.30 + 1e-12,
        "top_half_error_coverage_ge_0_75": ranking_coverage_for_check >= 0.75 - 1e-12,
        "top_half_all_error_coverage_diagnostic_ge_0_75": top_error_coverage_all >= 0.75 - 1e-12,
        "top_half_count_ratio_le_0_15": top_half_ratio <= 0.15 + 1e-12,
        "attribution_consistency_ge_0_70": attribution_consistency is None or attribution_consistency >= 0.70 - 1e-12,
        "high_missing_has_both_cause_families": high_missing_counts["missing_dominant"] > 0 and high_missing_counts["observed_dominant"] > 0,
    }
    core_passes = all([
        checks["macro_f1_ge_0_78"],
        checks["erosion_recall_ge_0_82"],
        checks["stable_recall_ge_0_65"],
        checks["not_all_erosion"],
        checks["disagreement_omission_zero"],
        checks["disagreement_ratio_le_0_30"],
        checks["top_half_error_coverage_ge_0_75"],
        checks["top_half_count_ratio_le_0_15"],
    ])
    if attribution_consistency is not None:
        core_passes = core_passes and checks["attribution_consistency_ge_0_70"]
    # The both-family rule is only meaningful when high-missing disagreements exist.
    high_missing_total = sum(high_missing_counts.values())
    if high_missing_total:
        core_passes = core_passes and checks["high_missing_has_both_cause_families"]

    return {
        "passes": bool(core_passes),
        "checks": checks,
        "thresholds": {
            "macro_f1": 0.78,
            "erosion_recall": 0.82,
            "stable_recall": 0.65,
            "disagreement_ratio_max": 0.30,
            "top_half_error_coverage_min": 0.75,
            "top_half_count_ratio_max": 0.15,
            "attribution_consistency_min": 0.70,
            "high_missing_ratio_threshold": 0.20,
        },
        "holdout_segments": n_holdout,
        "classification": class_metrics,
        "disagreement": {
            "raw_model_disagreement_count": len(raw_disagreement),
            "listed_count": len(listed_set),
            "omitted_ids": omitted,
            "extra_listed_ids": extra_listed,
            "ratio": disagreement_ratio,
        },
        "ranking": {
            "list_count": d_count,
            "top_count_ceil_half": top_count_ceil,
            "top_count_floor_half": top_count_floor,
            "top_half_ratio_ceil": top_half_ratio,
            "top_half_ratio_floor": floor_top_ratio,
            "all_error_count": len(errors_all),
            "error_in_disagreement_count": len(error_in_disagreement),
            "top_error_coverage_all_errors_ceil": top_error_coverage_all,
            "top_error_coverage_all_errors_floor": floor_coverage_all,
            "top_error_coverage_in_disagreement": top_error_coverage_in_d,
            "top_ids": top_ids,
        },
        "attribution": {
            "scored_error_count": cause_total,
            "matched_count": cause_matches,
            "consistency": attribution_consistency,
            "records": scored_cause_records[:200],
            "high_missing_cause_counts": high_missing_counts,
        },
    }


def evaluate_output_dir(input_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    from .io_utils import load_input_bundle

    bundle = load_input_bundle(input_dir)
    output = Path(output_dir)
    predictions = pd.read_csv(output / "segment_predictions.csv")
    disagreements = pd.read_csv(output / "disagreement_list.csv")
    attribution_path = output / "attribution.csv"
    attributions = pd.read_csv(attribution_path) if attribution_path.exists() else pd.DataFrame()
    class_order = list(predictions.get("class_order", pd.Series(dtype=str)).dropna().unique())
    if not class_order:
        class_order = sorted(set(predictions["fusion_code"].dropna()))
    return evaluate_results(predictions, disagreements, attributions, bundle, class_order)
