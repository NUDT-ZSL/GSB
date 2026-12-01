"""End-to-end analysis, reporting, evaluation, and deterministic batch IDs."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from . import __version__
from .config import AnalysisConfig
from .dataset import Dataset
from .errors import (
    E_INSUFFICIENT_USAGE,
    E_INVALID_PROBABILITY,
    E_INVALID_READING,
    E_MISSING_CHARACTER,
    E_MISSING_USAGE,
    E_MODEL_ERROR,
    OK,
)
from .features import extract_feature_records, save_feature_table
from .gp import (
    SharedKernelGPClassifier,
    category_entropy,
    credible_category_interval,
    credible_category_set,
    reading_summary,
    validate_probability_vector,
)
from .regression import WaterUsageGP, interval_diagnostics
from .store import ResultStore


_STATUS_LABELS = {
    "normal": "正常",
    "suspicious_leak": "可疑漏水",
    "suspected_meter_fault": "疑似计量故障",
}


class _ReadingError(Exception):
    pass


@dataclass
class AnalysisRun:
    batch_id: str
    dataset_id: str
    report: dict[str, Any]
    report_path: Path
    features_path: Path
    comparison: dict[str, Any]


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _batch_id(dataset_id: str, config: AnalysisConfig) -> str:
    payload = {
        "dataset_id": dataset_id,
        "config": config.to_dict(),
        "model_version": __version__,
        "schema_version": "1.0",
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()[:20]


def _config_id(config: AnalysisConfig) -> str:
    return hashlib.sha256(
        _canonical_json(config.to_dict()).encode("utf-8")
    ).hexdigest()[:16]


def _reading_value(digits: str) -> int:
    return int(digits) if digits else 0


def _error(meter_id: str, code: str, message: str) -> dict[str, str]:
    return {"meter_id": meter_id, "error_code": code, "message": message}


def extract_features(
    dataset: Dataset | str | Path,
    *,
    config: AnalysisConfig | None = None,
    output_path: str | Path | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]], Path | None]:
    cfg = config or AnalysisConfig()
    data = dataset if isinstance(dataset, Dataset) else Dataset.load(dataset)
    features, rows = extract_feature_records(data, cfg.hog)
    saved = (
        save_feature_table(output_path, features, rows)
        if output_path is not None
        else None
    )
    return features, rows, saved


def _meter_character_report(
    *,
    meter_id: str,
    records: list[dict[str, Any]],
    probabilities: np.ndarray,
    classes: np.ndarray,
    config: AnalysisConfig,
) -> list[dict[str, Any]]:
    characters: list[dict[str, Any]] = []
    max_entropy = math.log(10.0)
    for position, (record, row_probability) in enumerate(zip(records, probabilities)):
        valid, reason = validate_probability_vector(row_probability, n_classes=10)
        if not valid:
            raise ValueError(f"{meter_id} position {position}: {reason}")
        full_probabilities = {str(digit): 0.0 for digit in range(10)}
        for class_value, probability in zip(classes, row_probability):
            full_probabilities[str(int(class_value))] = float(probability)
        ordered = np.asarray(
            [full_probabilities[str(digit)] for digit in range(10)], dtype=np.float64
        )
        predicted = int(np.argmax(ordered))
        maximum = float(ordered[predicted])
        entropy = category_entropy(ordered)
        interval = credible_category_interval(
            ordered, coverage=config.confidence_mass
        )
        credible_set = credible_category_set(
            ordered, coverage=config.confidence_mass
        )
        low_confidence = (
            maximum < config.low_confidence_threshold
            or entropy > config.low_confidence_entropy_ratio * max_entropy
        )
        characters.append(
            {
                "position": int(position),
                "sample_id": record["sample_id"],
                "bbox": [int(value) for value in record["bbox"]],
                "probabilities": full_probabilities,
                "predicted_class": predicted,
                "max_probability": maximum,
                "entropy": entropy,
                "credible_interval": {
                    "lower": int(interval["lower"]),
                    "upper": int(interval["upper"]),
                    "mass": float(interval["mass"]),
                    "coverage": config.confidence_mass,
                },
                "credible_set": {
                    "classes": [int(value) for value in credible_set["classes"]],
                    "mass": float(credible_set["mass"]),
                    "coverage": config.confidence_mass,
                },
                "low_confidence": bool(low_confidence),
            }
        )
    return characters


def _meter_credibility(
    characters: list[dict[str, Any]],
    readout: dict[str, Any],
    n_digits: int,
) -> tuple[float, dict[str, float]]:
    character_confidence = float(
        np.mean([item["max_probability"] for item in characters])
    )
    total_span = max(10**n_digits - 1, 1)
    uncertainty_ratio = min(1.0, float(readout["std"]) / (0.25 * total_span))
    low_character_ratio = float(
        np.mean([1.0 if item["low_confidence"] else 0.0 for item in characters])
    )
    credibility = character_confidence * (1.0 - uncertainty_ratio)
    credibility *= 1.0 - 0.25 * low_character_ratio
    credibility = float(np.clip(credibility, 0.0, 1.0))
    return credibility, {
        "character_confidence": character_confidence,
        "readout_uncertainty_ratio": uncertainty_ratio,
        "low_character_ratio": low_character_ratio,
        "whole_readout_span": float(total_span),
    }


def _usage_report(
    meter_id: str,
    values: np.ndarray,
    config: AnalysisConfig,
) -> dict[str, Any]:
    n_hours = int(values.size)
    train_end = min(
        max(config.training_hours, n_hours - config.evaluation_hours),
        n_hours,
    )
    if train_end < 12 or train_end >= n_hours:
        raise ValueError("not enough usage history for fit and evaluation")
    eval_end = min(n_hours, train_end + config.evaluation_hours)
    train_time = np.arange(train_end, dtype=np.float64)
    eval_time = np.arange(train_end, eval_end, dtype=np.float64)
    observed = values[train_end:eval_end]
    regressor = WaterUsageGP(interval_level=config.prediction_interval_level)
    regressor.fit(train_time, values[:train_end])
    prediction = regressor.predict(eval_time)
    diagnostics = interval_diagnostics(
        observed,
        prediction["mean"],
        prediction["lower"],
        prediction["upper"],
    )
    forecast_time = np.arange(
        n_hours, n_hours + config.forecast_horizon, dtype=np.float64
    )
    forecast_prediction = regressor.predict(forecast_time)
    forecast = [
        {
            "hour_index": int(forecast_time[index]),
            "mean": float(forecast_prediction["mean"][index]),
            "std": float(forecast_prediction["std"][index]),
            "lower": float(forecast_prediction["lower"][index]),
            "upper": float(forecast_prediction["upper"][index]),
        }
        for index in range(forecast_time.size)
    ]
    metadata = regressor.metadata()
    return {
        "fit_range_hours": [0, int(train_end)],
        "evaluation_range_hours": [int(train_end), int(eval_end)],
        "forecast_start_hour": int(n_hours),
        "forecast_horizon": int(config.forecast_horizon),
        "interval_level": float(config.prediction_interval_level),
        "kernel_params": metadata["kernel_params"],
        "mean_coefficients": metadata["mean_coefficients"],
        "residual_scale": metadata["residual_scale"],
        "marginal_log_likelihood": metadata["marginal_log_likelihood"],
        "optimization_trace": metadata["optimization_trace"],
        "interval_diagnostics": diagnostics,
        "forecast": forecast,
    }


def _classify_status(
    *,
    flow_score: float,
    credibility: float,
    config: AnalysisConfig,
) -> tuple[str, float, float, str]:
    integrity_risk = 1.0 - credibility
    anomaly_score = float(
        np.clip(0.65 * flow_score + 0.35 * integrity_risk, 0.0, 1.0)
    )
    if anomaly_score < config.review_threshold:
        status = "normal"
    elif (
        flow_score >= config.leak_flow_threshold
        and credibility >= config.reliable_credit_threshold
    ):
        status = "suspicious_leak"
    elif credibility < config.fault_credit_threshold:
        status = "suspected_meter_fault"
    elif flow_score >= config.leak_flow_threshold:
        status = "suspected_meter_fault"
    else:
        status = "normal"
    if status == "normal":
        trigger = (
            "异常评分未达到复核阈值"
            if anomaly_score < config.review_threshold
            else "异常评分达到阈值，但流量与可信度组合未满足漏水或计量故障规则"
        )
    elif status == "suspicious_leak":
        trigger = "评估窗越界比例较高且表计可信度可接受，优先怀疑持续漏水"
    else:
        trigger = "表计可信度偏低或流量证据与可靠度组合不足，优先怀疑计量故障"
    return status, anomaly_score, integrity_risk, trigger


def _evaluate(
    meters: list[dict[str, Any]],
    errors: list[dict[str, str]],
    ground_truth: dict[str, Any] | None,
    config: AnalysisConfig,
) -> dict[str, Any]:
    if not ground_truth:
        return {"available": False}
    by_id = {meter["meter_id"]: meter for meter in meters}
    labels = ground_truth.get("character_labels", {})
    char_correct = 0
    char_total = 0
    true_class_mass: list[float] = []
    reading_hits = 0
    reading_total = 0
    for meter_id, meter in by_id.items():
        truth_digits = str(labels.get(meter_id, ""))
        if len(truth_digits) != meter["n_digits"]:
            continue
        for digit_char, character in zip(truth_digits, meter["characters"]):
            truth = int(digit_char)
            char_total += 1
            char_correct += int(character["predicted_class"] == truth)
            true_class_mass.append(
                float(character["probabilities"].get(str(truth), 0.0))
            )
        reading_total += 1
        truth_reading = _reading_value(truth_digits)
        reading_hits += int(
            meter["readout"]["interval_lower"]
            <= truth_reading
            <= meter["readout"]["interval_upper"]
        )

    leak_events = ground_truth.get("leak_events", [])
    leak_ids = [str(event["meter_id"]) for event in leak_events]
    fault_ids = [str(value) for value in ground_truth.get("fault_meter_ids", [])]
    normal_ids = [str(value) for value in ground_truth.get("normal_meter_ids", [])]

    def recall(ids: Sequence[str], expected_status: str) -> float:
        present = [meter_id for meter_id in ids if meter_id in by_id]
        if not present:
            return 0.0
        return float(
            np.mean(
                [
                    by_id[meter_id]["status"] == expected_status
                    for meter_id in present
                ]
            )
        )

    leak_outside = [
        by_id[meter_id]["usage"]["interval_diagnostics"]["outside_ratio"]
        for meter_id in leak_ids
        if meter_id in by_id
    ]
    normal_outside = [
        by_id[meter_id]["usage"]["interval_diagnostics"]["outside_ratio"]
        for meter_id in normal_ids
        if meter_id in by_id
    ]
    reviewed = [
        meter for meter in meters if meter["status"] != "normal"
    ]
    inject_ids = [meter_id for meter_id in leak_ids + fault_ids if meter_id in by_id]
    review_hits = [
        by_id[meter_id]["status"] != "normal" for meter_id in inject_ids
    ]
    status_truth = {
        **{meter_id: "suspicious_leak" for meter_id in leak_ids},
        **{meter_id: "suspected_meter_fault" for meter_id in fault_ids},
        **{meter_id: "normal" for meter_id in normal_ids},
    }
    status_correct = [
        by_id[meter_id]["status"] == expected
        for meter_id, expected in status_truth.items()
        if meter_id in by_id
    ]
    return {
        "available": True,
        "character_accuracy": float(char_correct / char_total) if char_total else 0.0,
        "character_true_class_mean_probability": (
            float(np.mean(true_class_mass)) if true_class_mass else 0.0
        ),
        "character_count": int(char_total),
        "reading_interval_coverage": (
            float(reading_hits / reading_total) if reading_total else 0.0
        ),
        "reading_count": int(reading_total),
        "leak_recall": recall(leak_ids, "suspicious_leak"),
        "fault_recall": recall(fault_ids, "suspected_meter_fault"),
        "normal_specificity": recall(normal_ids, "normal"),
        "overall_status_accuracy": (
            float(np.mean(status_correct)) if status_correct else 0.0
        ),
        "injected_anomaly_review_recall": (
            float(np.mean(review_hits)) if review_hits else 0.0
        ),
        "reviewed_meter_count": len(reviewed),
        "leak_interval_outside_ratio_mean": (
            float(np.mean(leak_outside)) if leak_outside else 0.0
        ),
        "normal_interval_outside_ratio_mean": (
            float(np.mean(normal_outside)) if normal_outside else 0.0
        ),
        "leak_interval_outside_ratio_lift": (
            float(np.mean(leak_outside) - np.mean(normal_outside))
            if leak_outside and normal_outside
            else 0.0
        ),
        "injected_leak_meter_ids": leak_ids,
        "injected_fault_meter_ids": fault_ids,
        "skipped_meter_ids": [error["meter_id"] for error in errors],
        "thresholds": {
            "review_threshold": config.review_threshold,
            "leak_flow_threshold": config.leak_flow_threshold,
            "reliable_credit_threshold": config.reliable_credit_threshold,
            "fault_credit_threshold": config.fault_credit_threshold,
        },
    }


def analyze_dataset(
    data_dir: str | Path,
    *,
    results_dir: str | Path = "results",
    config: AnalysisConfig | None = None,
) -> AnalysisRun:
    cfg = config or AnalysisConfig()
    dataset = Dataset.load(data_dir)
    store = ResultStore(results_dir)
    features, feature_rows, features_path = extract_features(
        dataset,
        config=cfg,
        output_path=store.feature_root / f"{dataset.dataset_id}.csv",
    )
    assert features_path is not None

    train_rows = [
        (index, row) for index, row in enumerate(feature_rows) if row["split"] == "train"
    ]
    if not train_rows:
        raise ValueError("no training character annotations")
    train_indices = np.asarray([index for index, _ in train_rows], dtype=np.int64)
    train_labels = np.asarray(
        [int(row["label"]) for _, row in train_rows], dtype=np.int64
    )
    if train_labels.size != dataset.train_labels.size:
        raise ValueError("training annotation count does not match training labels")
    classifier = SharedKernelGPClassifier(
        max_per_class=cfg.gp_max_per_class,
        length_multipliers=cfg.gp_grid_multipliers,
        signal_variances=cfg.gp_signal_variances,
        seed=cfg.seed,
    )
    classifier.fit(features[train_indices], train_labels)
    if classifier.classes_ is None or list(classifier.classes_) != list(range(10)):
        raise ValueError("classifier did not learn all ten digit classes")

    features_by_sample = {
        str(row["sample_id"]): index for index, row in enumerate(feature_rows)
    }
    meters: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for ledger_row in dataset.ledger:
        meter_id = str(ledger_row["meter_id"])
        n_digits = int(ledger_row["n_digits"])
        records = dataset.meter_annotations(meter_id)
        try:
            if len(records) != n_digits:
                raise LookupError(
                    f"expected {n_digits} character annotations, found {len(records)}"
                )
            missing = [
                record["sample_id"]
                for record in records
                if record["sample_id"] not in features_by_sample
            ]
            if missing:
                raise LookupError("missing HOG features for " + ", ".join(missing))
            sample_indices = [
                features_by_sample[record["sample_id"]] for record in records
            ]
            probability = classifier.predict_proba(features[sample_indices])
            for index, vector in enumerate(probability):
                valid, reason = validate_probability_vector(vector, n_classes=10)
                if not valid:
                    raise ArithmeticError(
                        f"position {index} probability vector invalid: {reason}"
                    )
            characters = _meter_character_report(
                meter_id=meter_id,
                records=records,
                probabilities=probability,
                classes=classifier.classes_,
                config=cfg,
            )
            probability_matrix = np.asarray(
                [
                    [character["probabilities"][str(digit)] for digit in range(10)]
                    for character in characters
                ],
                dtype=np.float64,
            )
            try:
                readout = reading_summary(
                    probability_matrix,
                    n_digits,
                    coverage=cfg.prediction_interval_level,
                )
            except Exception as exc:
                raise _ReadingError(str(exc)) from exc
            credibility, credibility_components = _meter_credibility(
                characters, readout, n_digits
            )
            values = dataset.usage.get(meter_id)
            if values is None:
                raise FileNotFoundError("usage series is missing")
            usage_report = _usage_report(meter_id, values, cfg)
            flow_score = float(
                usage_report["interval_diagnostics"]["flow_score"]
            )
            status, anomaly_score, integrity_risk, trigger = _classify_status(
                flow_score=flow_score,
                credibility=credibility,
                config=cfg,
            )
            review_priority = float(
                np.clip(
                    0.6 * anomaly_score + 0.4 * integrity_risk,
                    0.0,
                    1.0,
                )
            )
            threshold_evaluation = {
                "review_threshold": cfg.review_threshold,
                "anomaly_score": anomaly_score,
                "anomaly_at_or_above_review_threshold": bool(
                    anomaly_score >= cfg.review_threshold
                ),
                "leak_flow_threshold": cfg.leak_flow_threshold,
                "flow_score": flow_score,
                "flow_at_or_above_leak_threshold": bool(
                    flow_score >= cfg.leak_flow_threshold
                ),
                "reliable_credit_threshold": cfg.reliable_credit_threshold,
                "meter_credibility": credibility,
                "credibility_at_or_above_reliable_threshold": bool(
                    credibility >= cfg.reliable_credit_threshold
                ),
                "fault_credit_threshold": cfg.fault_credit_threshold,
                "credibility_below_fault_threshold": bool(
                    credibility < cfg.fault_credit_threshold
                ),
            }
            meters.append(
                {
                    "meter_id": meter_id,
                    "model": ledger_row["model"],
                    "installation_location": ledger_row["installation_location"],
                    "n_digits": n_digits,
                    "resolution_l": int(ledger_row["resolution_l"]),
                    "characters": characters,
                    "readout": readout,
                    "meter_credibility": credibility,
                    "credibility_components": credibility_components,
                    "usage": usage_report,
                    "flow_score": flow_score,
                    "integrity_risk": integrity_risk,
                    "anomaly_score": anomaly_score,
                    "review_priority": review_priority,
                    "status": status,
                    "status_label": _STATUS_LABELS[status],
                    "needs_review": status != "normal",
                    "main_trigger": trigger,
                    "threshold_evaluation": threshold_evaluation,
                    "trigger_evidence": {
                        "outside_ratio": usage_report["interval_diagnostics"][
                            "outside_ratio"
                        ],
                        "flow_score": flow_score,
                        "meter_credibility": credibility,
                        "low_confidence_character_positions": [
                            character["position"]
                            for character in characters
                            if character["low_confidence"]
                        ],
                        "reading_interval_width": (
                            readout["interval_upper"] - readout["interval_lower"]
                        ),
                    },
                    "error_code": OK,
                }
            )
        except LookupError as exc:
            errors.append(_error(meter_id, E_MISSING_CHARACTER, str(exc)))
        except ArithmeticError as exc:
            errors.append(_error(meter_id, E_INVALID_PROBABILITY, str(exc)))
        except _ReadingError as exc:
            errors.append(_error(meter_id, E_INVALID_READING, str(exc)))
        except FileNotFoundError as exc:
            message = str(exc)
            code = E_MISSING_USAGE if "missing" in message.lower() else E_MODEL_ERROR
            errors.append(_error(meter_id, code, message))
        except ValueError as exc:
            message = str(exc)
            code = (
                E_INSUFFICIENT_USAGE
                if "usage" in message.lower() or "history" in message.lower()
                else E_MODEL_ERROR
            )
            errors.append(_error(meter_id, code, message))
        except Exception as exc:
            errors.append(_error(meter_id, E_MODEL_ERROR, str(exc)))

    meters.sort(
        key=lambda item: (
            -float(item["review_priority"]),
            -float(item["anomaly_score"]),
            -float(item["usage"]["interval_diagnostics"]["outside_ratio"]),
            item["meter_id"],
        )
    )
    for rank, meter in enumerate(meters, start=1):
        meter["review_rank"] = rank

    review_queue = [
        {
            "review_rank": meter["review_rank"],
            "meter_id": meter["meter_id"],
            "model": meter["model"],
            "installation_location": meter["installation_location"],
            "status": meter["status"],
            "status_label": meter["status_label"],
            "needs_review": meter["needs_review"],
            "anomaly_score": meter["anomaly_score"],
            "meter_credibility": meter["meter_credibility"],
            "outside_ratio": meter["usage"]["interval_diagnostics"]["outside_ratio"],
            "review_priority": meter["review_priority"],
            "main_trigger": meter["main_trigger"],
        }
        for meter in meters
        if meter["needs_review"]
    ]
    evaluation = _evaluate(meters, errors, dataset.ground_truth, cfg)
    batch_id = _batch_id(dataset.dataset_id, cfg)
    report = {
        "schema_version": "1.0",
        "model_version": __version__,
        "batch_id": batch_id,
        "dataset_id": dataset.dataset_id,
        "analysis_config_id": _config_id(cfg),
        "seed": dataset.metadata["seed"],
        "config": cfg.to_dict(),
        "data_splits": {
            "character": {
                "training_records": int(train_labels.size),
                "inference_meters": len(dataset.ledger),
                "inference_characters": len(dataset.ledger) * 5,
                "split_rule": "records with split=train fit the classifier; split=inference is scored",
                "training_sample_prefix": "TRAIN-",
                "inference_meter_ids": dataset.meter_ids,
            },
            "usage": {
                "training_hours": cfg.training_hours,
                "evaluation_hours": cfg.evaluation_hours,
                "forecast_horizon": cfg.forecast_horizon,
                "split_rule": "hours [0,training_hours) fit; following evaluation_hours are scored; forecast starts after the full series",
            },
        },
        "feature_table": {
            "path": f"features/{dataset.dataset_id}.csv",
            "rows": int(features.shape[0]),
            "dimensions": int(features.shape[1]),
            "resize": [cfg.hog.image_height, cfg.hog.image_width],
            "cell_size": cfg.hog.cell_size,
            "block_size": cfg.hog.block_size,
            "normalization": "per-crop mean removal + L2-Hys block normalization",
        },
        "classifier": classifier.diagnostics,
        "meters": meters,
        "review_queue": review_queue,
        "meter_ranking": [meter["meter_id"] for meter in meters],
        "errors": errors,
        "evaluation": evaluation,
        "summary": {
            "processed_meters": len(meters),
            "skipped_meters": len(errors),
            "normal": sum(meter["status"] == "normal" for meter in meters),
            "suspicious_leak": sum(
                meter["status"] == "suspicious_leak" for meter in meters
            ),
            "suspected_meter_fault": sum(
                meter["status"] == "suspected_meter_fault" for meter in meters
            ),
            "needs_review": sum(meter["needs_review"] for meter in meters),
        },
    }
    same_batch_path = store.batch_dir(batch_id) / "report.json"
    if same_batch_path.exists():
        existing = json.loads(same_batch_path.read_text(encoding="utf-8"))
        comparison = store.compare_reports(existing, report)
        comparison["status"] = (
            "identical_rerun" if existing == report else "rerun_changed"
        )
        comparison["comparison_target"] = "same_batch"
    else:
        previous = store.find_previous_report(
            batch_id, cfg.seed, _config_id(cfg)
        )
        comparison = store.compare_reports(previous, report)
        comparison["comparison_target"] = (
            "previous_batch" if previous is not None else "none"
        )
    paths = store.save_batch(report, comparison=comparison)
    return AnalysisRun(
        batch_id=batch_id,
        dataset_id=dataset.dataset_id,
        report=report,
        report_path=paths["report"],
        features_path=features_path,
        comparison=comparison,
    )
