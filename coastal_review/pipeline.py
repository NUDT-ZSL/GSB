"""End-to-end deterministic coastal review pipeline."""

from __future__ import annotations

import hashlib
import json
import math
import resource
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from . import CLASS_ZH, RANDOM_SEED, __version__
from .attribution import AttributionEngine
from .evaluation import evaluate_results
from .features import FeatureBundle, build_features
from .io_utils import load_input_bundle
from .models import (
    MODEL_NAMES,
    choose_fusion_policy,
    fit_error_risk_model,
    fit_models,
    fused_probability,
    build_models,
    manual_oof_probabilities,
    predict_error_risk,
    predict_probabilities,
    decide_labels,
)
from .storage import ReviewStore, utc_now


def file_fingerprint(input_dir: str | Path) -> str:
    root = Path(input_dir)
    digest = hashlib.sha256()
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson", ".xlsx", ".xls"}]
    for path in sorted(files, key=lambda p: str(p).lower()):
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(str(path.stat().st_size).encode())
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()


def rarity_level(count: int, total: int) -> tuple[str, str]:
    proportion = count / total if total else 0.0
    if count < 10 or proportion < 0.02:
        return "very_rare", f"样本数{count}，占比{proportion:.2%}，极稀少"
    if count < 30 or proportion < 0.08:
        return "rare", f"样本数{count}，占比{proportion:.2%}，稀少"
    if proportion < 0.18:
        return "uncommon", f"样本数{count}，占比{proportion:.2%}，偏少"
    return "common", f"样本数{count}，占比{proportion:.2%}，常见"


def _jsonable(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _conflict_score(sid: str, model_pred_df: pd.DataFrame, prob_all: dict[str, pd.DataFrame], class_order: list[str]) -> float:
    labels = [str(model_pred_df.loc[sid, name]) for name in MODEL_NAMES if sid in model_pred_df.index]
    if len(labels) < 2:
        return 0.0
    counts = Counter(labels)
    total = len(labels)
    entropy = -sum((count / total) * np.log(count / total) for count in counts.values()) / np.log(max(len(counts), 2))
    stack = np.vstack([prob_all[name].loc[sid, class_order].to_numpy(dtype=float) for name in MODEL_NAMES])
    spread = float(np.mean(np.std(stack, axis=0)))
    return float(np.clip(0.65 * entropy + 0.35 * min(spread * 5.0, 1.0), 0.0, 1.0))


def run_pipeline(
    input_dir: str | Path,
    output_dir: str | Path,
    db_path: str | Path | None = None,
    explicit_holdout_file: str | Path | None = None,
    seed: int = RANDOM_SEED,
    write_db: bool = True,
) -> dict[str, Any]:
    started_perf = time.perf_counter()
    started_at = utc_now()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    run_id = f"run-{datetime_stamp()}-{uuid.uuid4().hex[:8]}"

    store: ReviewStore | None = None
    if write_db:
        database_path = Path(db_path) if db_path else output / "coastal_review.db"
        store = ReviewStore(database_path)
    existing_reviews = store.all_current_reviews() if store is not None else {}

    if explicit_holdout_file is None:
        for candidate_name in (
            "holdout_ids.txt", "holdout_ids.csv", "test_ids.txt", "holdout.csv",
            "test_holdout_ids.txt", "留出岸段清单.txt", "留出岸段编号.csv",
        ):
            candidate_path = Path(input_dir) / candidate_name
            if candidate_path.exists():
                explicit_holdout_file = candidate_path
                break

    bundle = load_input_bundle(input_dir, holdout_ids_file=explicit_holdout_file)
    feature_bundle = build_features(bundle)

    feature_bundle.quarter_ledger.to_csv(output / "feature_missing_by_quarter.csv", index=False, encoding="utf-8-sig")
    feature_bundle.segment_ledger.reset_index().to_csv(output / "segment_missing_ledger.csv", index=False, encoding="utf-8-sig")

    labels_df = bundle.labels
    label_map: dict[str, str] = {}
    split_map = dict(bundle.split_by_segment)
    if labels_df is not None and not labels_df.empty:
        label_map = {
            str(row.segment_id): str(row.label_code)
            for row in labels_df.itertuples()
            if pd.notna(row.label_code)
        }
        if "split" in labels_df.columns:
            for row in labels_df.itertuples():
                if pd.notna(getattr(row, "split", None)):
                    split_map[str(row.segment_id)] = str(row.split)

    all_ids = list(feature_bundle.segment_ids)
    labeled_ids = [sid for sid in all_ids if sid in label_map and label_map[sid] not in {"", "None"}]

    explicit_holdout = set(bundle.holdout_ids)
    if explicit_holdout:
        holdout_ids = sorted(sid for sid in labeled_ids if sid in explicit_holdout) or sorted(explicit_holdout)
        holdout_set = set(holdout_ids)
        train_ids = [sid for sid in labeled_ids if sid not in holdout_set]
    else:
        train_split_ids = [sid for sid in labeled_ids if split_map.get(sid) == "train"]
        holdout_split_ids = [sid for sid in labeled_ids if split_map.get(sid) == "holdout"]
        if holdout_split_ids:
            holdout_set = set(holdout_split_ids)
            holdout_ids = sorted(holdout_split_ids)
            train_ids = train_split_ids or [sid for sid in labeled_ids if sid not in holdout_set]
        elif len(labeled_ids) >= 8 and len(set(label_map[sid] for sid in labeled_ids)) >= 2:
            y_labeled = pd.Series([label_map[sid] for sid in labeled_ids], index=labeled_ids, dtype=str)
            try:
                train_part, holdout_part = train_test_split(
                    labeled_ids, test_size=0.25, random_state=seed, stratify=y_labeled
                )
            except ValueError:
                train_part, holdout_part = train_test_split(labeled_ids, test_size=0.25, random_state=seed)
            train_ids = list(train_part)
            holdout_ids = sorted(holdout_part)
            holdout_set = set(holdout_ids)
            for sid in holdout_ids:
                split_map[sid] = "holdout"
            for sid in train_ids:
                split_map[sid] = "train"
        else:
            train_ids = labeled_ids
            holdout_ids = []
            holdout_set = set()

    all_label_codes = sorted(set(label_map.values()))
    from .contracts import canonical_class_order

    class_order = canonical_class_order(all_label_codes)
    if not class_order:
        class_order = list(CLASS_ZH)

    model_frame = feature_bundle.model_frame()
    train_frame = model_frame.loc[train_ids]
    y_train = pd.Series([label_map[sid] for sid in train_ids], index=train_ids, dtype=str)

    models = build_models(feature_bundle.numeric_cols, feature_bundle.categorical_cols, seed)
    oof_probabilities = manual_oof_probabilities(models, train_frame, y_train, class_order, seed)
    policy = choose_fusion_policy(oof_probabilities, y_train, class_order)
    fit_models(models, train_frame, y_train)

    probability_all = predict_probabilities(models, model_frame, class_order)
    fused_all = fused_probability(probability_all, policy["weights"], class_order)
    fusion_labels = decide_labels(fused_all, class_order, policy["boosts"])
    fusion_confidence = fused_all.max(axis=1)

    oof_fused = fused_probability(oof_probabilities, policy["weights"], class_order)
    oof_prediction = decide_labels(oof_fused, class_order, policy["boosts"])
    risk_feature_frame = feature_bundle.numeric.join(
        feature_bundle.segment_ledger[["missing_cell_ratio", "missing_feature_count", "key_feature_missing_ratio", "high_missing"]],
        how="left",
    )
    error_model = fit_error_risk_model(
        risk_feature_frame.loc[train_ids], oof_fused.loc[train_ids], y_train, oof_prediction.loc[train_ids], seed
    )
    error_risk = predict_error_risk(error_model, risk_feature_frame, fused_all)

    model_pred_df = pd.DataFrame({
        name: probability_all[name].idxmax(axis=1).astype(str)
        for name in MODEL_NAMES
    }, index=all_ids)

    engine = AttributionEngine(feature_bundle, class_order, models["rf"])
    engine.bind_observations(bundle.observations)

    urgency_rows: dict[str, dict[str, float]] = {}
    for sid in all_ids:
        conflict = _conflict_score(sid, model_pred_df, probability_all, class_order)
        retreat_z = engine.zscore(
            feature_bundle.numeric.loc[sid].get("shoreline_retreat_m__slope"),
            "shoreline_retreat_m__slope",
        ) if sid in feature_bundle.numeric.index else 0.0
        area_z = engine.zscore(
            feature_bundle.numeric.loc[sid].get("profile_area_change_m2__slope"),
            "profile_area_change_m2__slope",
        ) if sid in feature_bundle.numeric.index else 0.0
        physical_erosion = float(np.clip(0.5 * (retreat_z - area_z) / 2.5, 0.0, 1.0))
        erosion_prob = float(fused_all.loc[sid, "erosion"]) if "erosion" in fused_all.columns else 0.0
        uncertainty = float(1.0 - fusion_confidence.loc[sid])
        risk = float(error_risk.loc[sid]) if sid in error_risk.index else 0.0
        score = (
            0.62 * risk
            + 0.14 * erosion_prob
            + 0.10 * conflict
            + 0.06 * uncertainty
            + 0.08 * physical_erosion
        )
        urgency_rows[sid] = {
            "error_risk": risk,
            "erosion_probability": erosion_prob,
            "conflict_score": conflict,
            "uncertainty": uncertainty,
            "physical_erosion": physical_erosion,
            "urgency_score": float(np.clip(score, 0.0, 1.0)),
        }
    urgency_df = pd.DataFrame.from_dict(urgency_rows, orient="index")

    disagreement_all_ids = [
        sid for sid in all_ids
        if len({str(model_pred_df.loc[sid, name]) for name in MODEL_NAMES}) >= 2
    ]
    attrs_by_sid: dict[str, dict[str, Any]] = {}
    for sid in disagreement_all_ids:
        segment_row = feature_bundle.numeric.loc[sid] if sid in feature_bundle.numeric.index else pd.Series(dtype=float)
        ledger_row = feature_bundle.segment_ledger.loc[sid] if sid in feature_bundle.segment_ledger.index else pd.Series(dtype=object)
        model_labels = {name: str(model_pred_df.loc[sid, name]) for name in MODEL_NAMES}
        attrs_by_sid[sid] = engine.attribute(
            sid, segment_row, ledger_row, probability_all, model_labels, str(fusion_labels.loc[sid])
        )

    holdout_disagreement_ids = [sid for sid in holdout_ids if sid in set(disagreement_all_ids)]
    holdout_disagreement_ids = sorted(
        holdout_disagreement_ids,
        key=lambda sid: (-urgency_df.loc[sid, "urgency_score"], sid),
    )
    half_count = max(1, math_ceil_half(len(holdout_disagreement_ids))) if holdout_disagreement_ids else 0
    holdout_rank_map = {sid: rank for rank, sid in enumerate(holdout_disagreement_ids, start=1)}
    top_half_set = set(holdout_disagreement_ids[:half_count])

    all_disagreement_ordered = sorted(
        disagreement_all_ids,
        key=lambda sid: (-urgency_df.loc[sid, "urgency_score"], sid),
    )
    all_rank_map = {sid: rank for rank, sid in enumerate(all_disagreement_ordered, start=1)}

    prediction_rows: list[dict[str, Any]] = []
    probability_rows: list[dict[str, Any]] = []
    store_result_rows: list[dict[str, Any]] = []
    for sid in all_ids:
        true_code = label_map.get(sid)
        review = existing_reviews.get(sid)
        row: dict[str, Any] = {
            "segment_id": sid,
            "true_code": true_code or "",
            "true_label_zh": CLASS_ZH.get(true_code, true_code or ""),
            "split": split_map.get(sid, ""),
            "in_holdout": sid in holdout_set,
            "missing_cell_ratio": float(feature_bundle.segment_ledger.loc[sid, "missing_cell_ratio"]) if sid in feature_bundle.segment_ledger.index else 0.0,
        }
        for name in MODEL_NAMES:
            row[f"model_pred_{name}"] = str(model_pred_df.loc[sid, name])
            for code in class_order:
                probability = float(probability_all[name].loc[sid, code])
                row[f"model_prob_{name}_{code}"] = round(probability, 12)
                probability_rows.append({
                    "run_id": run_id,
                    "segment_id": sid,
                    "model_name": name,
                    "class_code": code,
                    "probability": probability,
                    "predicted_label": str(model_pred_df.loc[sid, name]),
                })
        for code in class_order:
            row[f"fusion_prob_{code}"] = round(float(fused_all.loc[sid, code]), 12)
        fusion_code = str(fusion_labels.loc[sid])
        row.update({
            "fusion_code": fusion_code,
            "fusion_label_zh": CLASS_ZH.get(fusion_code, fusion_code),
            "fusion_confidence": round(float(fusion_confidence.loc[sid]), 12),
            "urgency_score": round(float(urgency_df.loc[sid, "urgency_score"]), 12),
            "is_disagreement": sid in set(disagreement_all_ids),
            "holdout_review_rank": holdout_rank_map.get(sid),
            "top_half": sid in top_half_set,
        })
        if review:
            row["review_conclusion_code"] = review.get("conclusion_code", "")
            row["review_conclusion_zh"] = review.get("conclusion_zh", "")
            row["reviewer"] = review.get("reviewer", "")
            row["review_note"] = review.get("note", "")
            row["effective_conclusion_code"] = review.get("conclusion_code", "")
            row["effective_conclusion_zh"] = review.get("conclusion_zh", "")
        else:
            row["review_conclusion_code"] = ""
            row["review_conclusion_zh"] = ""
            row["reviewer"] = ""
            row["review_note"] = ""
            row["effective_conclusion_code"] = fusion_code
            row["effective_conclusion_zh"] = CLASS_ZH.get(fusion_code, fusion_code)
        prediction_rows.append(row)
        is_error = bool(true_code and true_code != fusion_code)
        store_result_rows.append({
            "run_id": run_id,
            "segment_id": sid,
            "fusion_code": fusion_code,
            "fusion_label_zh": CLASS_ZH.get(fusion_code, fusion_code),
            "fusion_confidence": float(fusion_confidence.loc[sid]),
            "in_holdout": int(sid in holdout_set),
            "is_disagreement": int(sid in set(disagreement_all_ids)),
            "urgency_score": float(urgency_df.loc[sid, "urgency_score"]),
            "review_rank": holdout_rank_map.get(sid),
            "top_half": int(sid in top_half_set),
            "true_code": true_code,
            "is_fusion_error": int(is_error),
        })

    predictions = pd.DataFrame(prediction_rows)
    predictions.to_csv(output / "segment_predictions.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(probability_rows).to_csv(output / "model_probabilities.csv", index=False, encoding="utf-8-sig")

    holdout_list_records: list[dict[str, Any]] = []
    holdout_attr_rows: list[dict[str, Any]] = []
    for sid in holdout_disagreement_ids:
        attr = dict(attrs_by_sid[sid])
        rank = holdout_rank_map[sid]
        attr.update({
            "review_rank": rank,
            "urgency_score": round(float(urgency_df.loc[sid, "urgency_score"]), 12),
            "top_half": rank <= half_count,
        })
        holdout_attr_rows.append(attr)
        model_labels_json = json.dumps({name: str(model_pred_df.loc[sid, name]) for name in MODEL_NAMES}, ensure_ascii=False, sort_keys=True)
        holdout_list_records.append({
            "segment_id": sid,
            "review_rank": rank,
            "top_half": rank <= half_count,
            "urgency_score": round(float(urgency_df.loc[sid, "urgency_score"]), 12),
            "competing_class_pair": attr["competing_class_pair"],
            "cause_code": attr["cause_code"],
            "cause_label": attr["cause_label"],
            "cause_family": attr["cause_family"],
            "missing_cell_ratio": attr["missing_cell_ratio"],
            "missing_feature_items": attr["missing_feature_items"],
            "dominant_features": ";".join(attr["dominant_features"]),
            "dominant_feature_summary": attr["dominant_feature_summary"],
            "evidence_summary": attr["evidence_summary"],
            "model_pred_hgb": str(model_pred_df.loc[sid, "hgb"]),
            "model_pred_logreg": str(model_pred_df.loc[sid, "logreg"]),
            "model_pred_rf": str(model_pred_df.loc[sid, "rf"]),
            "model_labels_json": model_labels_json,
            "attribution_json": json.dumps(_jsonable(attr), ensure_ascii=False, sort_keys=True, allow_nan=False),
        })
    disagreement_list = pd.DataFrame(holdout_list_records)
    if not disagreement_list.empty:
        disagreement_list.to_csv(output / "disagreement_list.csv", index=False, encoding="utf-8-sig")
        disagreement_list.to_csv(output / "review_queue.csv", index=False, encoding="utf-8-sig")
        disagreement_list[disagreement_list["top_half"].astype(bool)].to_csv(
            output / "priority_top_half.csv", index=False, encoding="utf-8-sig"
        )
    else:
        pd.DataFrame(columns=["segment_id", "review_rank"]).to_csv(output / "disagreement_list.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(columns=["segment_id", "review_rank"]).to_csv(output / "review_queue.csv", index=False, encoding="utf-8-sig")

    attributions_holdout = pd.DataFrame(holdout_attr_rows)
    if not attributions_holdout.empty:
        attributions_holdout = attributions_holdout.sort_values("review_rank", kind="stable")
        attributions_holdout.to_csv(output / "attribution.csv", index=False, encoding="utf-8-sig")
    all_attr_rows = []
    all_list_records = []
    for sid in all_disagreement_ordered:
        attr = dict(attrs_by_sid[sid])
        attr["all_rank"] = all_rank_map[sid]
        all_attr_rows.append(attr)
        all_list_records.append({
            "segment_id": sid,
            "all_rank": all_rank_map[sid],
            "urgency_score": round(float(urgency_df.loc[sid, "urgency_score"]), 12),
            "competing_class_pair": attr["competing_class_pair"],
            "cause_code": attr["cause_code"],
            "cause_label": attr["cause_label"],
            "cause_family": attr["cause_family"],
            "attribution_json": json.dumps(_jsonable(attr), ensure_ascii=False, sort_keys=True, allow_nan=False),
        })
    pd.DataFrame(all_attr_rows).to_csv(output / "attributions_all.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(all_list_records).to_csv(output / "all_disagreements.csv", index=False, encoding="utf-8-sig")
    with (output / "attributions_all.jsonl").open("w", encoding="utf-8") as handle:
        for attr in all_attr_rows:
            handle.write(json.dumps(_jsonable(attr), ensure_ascii=False, sort_keys=True) + "\n")

    category_distribution = _write_category_distribution(labels_df, feature_bundle, output, class_order)
    metrics = evaluate_results(predictions, disagreement_list, attributions_holdout, bundle, class_order)

    elapsed = time.perf_counter() - started_perf
    max_rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    resource_usage = {
        "elapsed_seconds": round(elapsed, 3),
        "peak_rss_mib_self": round(max_rss_mib, 2),
        "segments": len(all_ids),
        "quarter_rows": int(len(feature_bundle.quarter_ledger)),
        "models": list(MODEL_NAMES),
    }
    metrics["pipeline"] = {
        "version": __version__,
        "run_id": run_id,
        "seed": seed,
        "policy": _jsonable(policy),
        "resource": resource_usage,
        "input_fingerprint": file_fingerprint(input_dir),
        "input_files": bundle.input_files,
        "warnings": bundle.warnings,
        "category_distribution": category_distribution,
    }
    (output / "metrics.json").write_text(json.dumps(_jsonable(metrics), ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "resource.json").write_text(json.dumps(resource_usage, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_summary_markdown(output / "summary.md", metrics)

    if store is not None:
        store.save_run_meta(
            run_id=run_id,
            started_at=started_at,
            input_dir=str(input_dir),
            output_dir=str(output),
            seed=seed,
            config={"class_order": class_order, "policy": policy, "seed": seed},
            metrics=metrics,
            resource=resource_usage,
        )
        store_disagreement_rows = []
        for record in all_list_records:
            sid = record["segment_id"]
            attr = attrs_by_sid[sid]
            store_disagreement_rows.append({
                "run_id": run_id,
                "segment_id": sid,
                "review_rank": all_rank_map[sid],
                "urgency_score": record["urgency_score"],
                "competing_pair": record["competing_class_pair"],
                "cause_code": record["cause_code"],
            "attribution_json": record["attribution_json"],
                "model_labels_json": json.dumps({name: str(model_pred_df.loc[sid, name]) for name in MODEL_NAMES}, ensure_ascii=False, sort_keys=True),
                "fusion_code": str(fusion_labels.loc[sid]),
            })
        store.save_predictions(
            run_id,
            probability_rows,
            store_result_rows,
            store_disagreement_rows,
            append_history=True,
        )
        store.close()

    return {
        "run_id": run_id,
        "output_dir": str(output),
        "metrics": metrics,
        "resource": resource_usage,
        "predictions": predictions,
        "disagreement_list": disagreement_list,
        "attributions": attributions_holdout,
    }


def datetime_stamp() -> str:
    return time.strftime("%Y%m%d%H%M%S")


def math_ceil_half(count: int) -> int:
    return (count + 1) // 2


def _write_category_distribution(labels_df: pd.DataFrame | None, feature_bundle: FeatureBundle, output: Path, class_order: list[str]) -> list[dict[str, Any]]:
    if labels_df is None or labels_df.empty:
        return []
    total = int(len(labels_df))
    rows = []
    rarity_by_code: dict[str, tuple[str, str]] = {}
    for code in class_order + sorted(set(labels_df["label_code"].dropna().astype(str)) - set(class_order)):
        subset = labels_df[labels_df["label_code"].astype(str) == code]
        count = int(len(subset))
        train_count = int((subset["split"] == "train").sum()) if "split" in subset.columns else 0
        holdout_count = int((subset["split"] == "holdout").sum()) if "split" in subset.columns else 0
        rarity, reason = rarity_level(count, total)
        rarity_by_code[code] = (rarity, reason)
        quarter_count = 0
        if "n_quarters" in feature_bundle.segment_ledger.columns:
            ids = set(subset["segment_id"].astype(str))
            quarter_count = int(pd.to_numeric(feature_bundle.segment_ledger.loc[feature_bundle.segment_ledger.index.intersection(ids), "n_quarters"], errors="coerce").sum())
        rows.append({
            "label_code": code,
            "label_zh": CLASS_ZH.get(code, code),
            "segment_count": count,
            "train_count": train_count,
            "holdout_count": holdout_count,
            "proportion": round(count / total, 6) if total else 0.0,
            "quarter_observation_count": quarter_count,
            "rarity_level": rarity,
            "rarity_reason": reason,
        })
    distribution = pd.DataFrame(rows)
    distribution.to_csv(output / "category_distribution.csv", index=False, encoding="utf-8-sig")

    ledger = feature_bundle.segment_ledger.reset_index()
    category_map = labels_df[["segment_id", "label_code"]].copy()
    category_map["label_zh"] = category_map["label_code"].map(lambda code: CLASS_ZH.get(str(code), str(code)))
    category_map["category_count"] = category_map["label_code"].map(lambda code: int((labels_df["label_code"].astype(str) == str(code)).sum()))
    category_map["category_proportion"] = category_map["category_count"] / total if total else 0.0
    category_map["rarity_level"] = category_map["label_code"].map(lambda code: rarity_by_code.get(str(code), ("unknown", ""))[0])
    category_map["rarity_reason"] = category_map["label_code"].map(lambda code: rarity_by_code.get(str(code), ("unknown", ""))[1])
    segment_rarity = ledger.merge(category_map, on="segment_id", how="left")
    segment_rarity.to_csv(output / "segment_category_rarity_ledger.csv", index=False, encoding="utf-8-sig")
    return rows


def _write_summary_markdown(path: Path, metrics: dict[str, Any]) -> None:
    classification = metrics.get("classification", {})
    disagreement = metrics.get("disagreement", {})
    ranking = metrics.get("ranking", {})
    attribution = metrics.get("attribution", {})
    checks = metrics.get("checks", {})
    lines = [
        "# 海岸剖面多模型分歧复核结果",
        "",
        f"- 验收结论：**{'通过' if metrics.get('passes') else '未通过'}**",
        f"- 留出岸段数：{metrics.get('holdout_segments')}",
        f"- 宏平均 F1：{classification.get('macro_f1', 0):.4f}（阈值 0.78）",
        f"- 侵蚀召回：{classification.get('erosion_recall', 0):.4f}（阈值 0.82）",
        f"- 稳定召回：{classification.get('stable_recall', 0):.4f}（阈值 0.65）",
        f"- 分歧清单：{disagreement.get('listed_count')} / {metrics.get('holdout_segments')}，"
        f"占比 {disagreement.get('ratio', 0):.2%}（上限 30%），漏列 {len(disagreement.get('omitted_ids', []))}",
        f"- 前半清单错误覆盖：{ranking.get('top_error_coverage_all_errors_ceil', 0):.2%}（阈值 75%），"
        f"前半占总数 {ranking.get('top_half_ratio_ceil', 0):.2%}（上限 15%）",
        f"- 归因一致：{attribution.get('consistency') if attribution.get('consistency') is not None else '无真值'} "
        f"（{attribution.get('matched_count', 0)}/{attribution.get('scored_error_count', 0)}，阈值 70%）",
        f"- 高缺测归因计数：{attribution.get('high_missing_cause_counts', {})}",
        "",
        "## 硬性检查",
    ]
    for name, passed in checks.items():
        lines.append(f"- {'✅' if passed else '❌'} `{name}`")
    resource = metrics.get("pipeline", {}).get("resource", {})
    if resource:
        lines.extend(["", "## 资源", f"- 耗时：{resource.get('elapsed_seconds')} 秒", f"- 进程峰值 RSS：{resource.get('peak_rss_mib_self')} MiB"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_review_summary(db_path: str | Path, output_csv: str | Path) -> Path:
    store = ReviewStore(db_path)
    try:
        run_id = store.latest_run_id()
        if not run_id:
            raise RuntimeError("SQLite 中还没有运行记录")
        rows = store.conn.execute(
            """
            SELECT r.segment_id, r.fusion_code, r.fusion_label_zh, r.fusion_confidence,
                   r.in_holdout, r.review_rank, r.top_half,
                   c.conclusion_code AS review_code, c.conclusion_zh AS review_zh,
                   c.reviewer, c.note AS review_note, c.updated_at AS review_updated_at
            FROM segment_result r
            LEFT JOIN current_review c ON c.segment_id = r.segment_id
            WHERE r.run_id = ?
            ORDER BY r.review_rank IS NULL, r.review_rank, r.segment_id
            """,
            (run_id,),
        ).fetchall()
        frame = pd.DataFrame([dict(row) for row in rows])
        frame["effective_code"] = frame["review_code"].fillna(frame["fusion_code"])
        frame["effective_label_zh"] = frame["review_zh"].fillna(frame["fusion_label_zh"])
        output = Path(output_csv)
        output.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output, index=False, encoding="utf-8-sig")
        return output
    finally:
        store.close()
