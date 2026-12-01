from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from firmware_guard.checkpoint import find_checkpoint_from_version, load_checkpoint
from firmware_guard.data import build_dataset
from firmware_guard.model import (
    ModelParams,
    expand_to_total_classes,
    params_hash,
    predict,
)


def _per_mode_accuracy(
    predictions: np.ndarray,
    labels: np.ndarray,
    mode_names: list[str],
    label_offset: int = 0,
) -> dict[str, float]:
    result: dict[str, float] = {}
    for mode_index, mode_name in enumerate(mode_names):
        class_mask = labels == mode_index
        result[mode_name] = float(
            np.mean(predictions[class_mask] == mode_index + label_offset)
        )
    return result


def _compare(
    mismatches: list[dict[str, Any]],
    mode: str | None,
    metric: str,
    reported: Any,
    recomputed: Any,
    tolerance: float,
) -> None:
    if isinstance(reported, bool) or isinstance(recomputed, bool):
        if bool(reported) != bool(recomputed):
            mismatches.append(
                {
                    "mode": mode,
                    "metric": metric,
                    "reported": reported,
                    "recomputed": recomputed,
                    "difference": None,
                }
            )
        return
    if isinstance(reported, (int, float)) and isinstance(recomputed, (int, float)):
        difference = abs(float(reported) - float(recomputed))
        if difference > tolerance:
            mismatches.append(
                {
                    "mode": mode,
                    "metric": metric,
                    "reported": float(reported),
                    "recomputed": float(recomputed),
                    "difference": float(difference),
                }
            )
        return
    if reported != recomputed:
        mismatches.append(
            {
                "mode": mode,
                "metric": metric,
                "reported": reported,
                "recomputed": recomputed,
                "difference": None,
            }
        )


def _resolve_report(checkpoint_path: Path, checkpoint_report: dict[str, Any]) -> dict[str, Any]:
    report_path = checkpoint_path.parent / "report.json"
    if report_path.exists():
        return json.loads(report_path.read_text(encoding="utf-8"))
    return checkpoint_report


def evaluate_checkpoint(
    checkpoint_path: Path,
    tolerance_override: float | None,
    config_override: Path | None,
) -> dict[str, Any]:
    checkpoint = load_checkpoint(checkpoint_path)
    checkpoint_config = checkpoint["config"]
    report = _resolve_report(checkpoint_path, checkpoint["report"])
    config = checkpoint_config
    if config_override is not None:
        config = json.loads(config_override.read_text(encoding="utf-8"))
    tolerance = (
        float(tolerance_override)
        if tolerance_override is not None
        else float(checkpoint_config["evaluation"]["tolerance"])
    )

    dataset = build_dataset(config)
    mismatches: list[dict[str, Any]] = []
    _compare(
        mismatches,
        None,
        "dataset.fingerprint",
        checkpoint["fingerprint"],
        dataset.fingerprint,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "report.dataset.fingerprint",
        report["dataset"]["fingerprint"],
        dataset.fingerprint,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "checkpoint_report.dataset.fingerprint",
        checkpoint["report"]["dataset"]["fingerprint"],
        dataset.fingerprint,
        tolerance,
    )
    if dataset.fingerprint != checkpoint["fingerprint"]:
        checks = {
            "consistent": False,
            "tolerance": tolerance,
            "mismatch_count": len(mismatches),
            "mismatches": mismatches,
            "inconsistent_modes": [],
            "reason": "dataset fingerprint differs from checkpoint",
        }
        return checks

    scaler_mean = checkpoint["scaler_mean"]
    scaler_std = checkpoint["scaler_std"]
    x_old_eval = (dataset.x_old_eval - scaler_mean[None, :]) / scaler_std[None, :]
    x_new_eval = (dataset.x_new_eval - scaler_mean[None, :]) / scaler_std[None, :]
    old_params: ModelParams = checkpoint["old_params"]
    updated_params: ModelParams = checkpoint["updated_params"]
    baseline_params: ModelParams = checkpoint["baseline_params"]
    old_modes = checkpoint["old_mode_names"]
    new_modes = checkpoint["new_mode_names"]
    old_class_count = len(old_modes)

    before_predictions = predict(old_params, x_old_eval)
    updated_predictions = predict(updated_params, x_old_eval)
    baseline_predictions = predict(baseline_params, x_old_eval)
    before_accuracy = _per_mode_accuracy(before_predictions, dataset.y_old_eval, old_modes)
    updated_accuracy = _per_mode_accuracy(updated_predictions, dataset.y_old_eval, old_modes)
    baseline_accuracy = _per_mode_accuracy(baseline_predictions, dataset.y_old_eval, old_modes)
    reported_old = report["old_knowledge_evaluation"]

    for mode_name in old_modes:
        reported_mode = reported_old["per_mode"][mode_name]
        recomputed_forgetting = float(before_accuracy[mode_name] - updated_accuracy[mode_name])
        recomputed_retention = (
            float(updated_accuracy[mode_name] / before_accuracy[mode_name])
            if before_accuracy[mode_name] > 0.0
            else 0.0
        )
        recomputed_degraded = bool(
            recomputed_forgetting > float(reported_old["forgetting_threshold"])
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.sample_count",
            reported_mode["sample_count"],
            int(np.sum(dataset.y_old_eval == old_modes.index(mode_name))),
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.before_accuracy",
            reported_mode["before_accuracy"],
            before_accuracy[mode_name],
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.updated_accuracy",
            reported_mode["updated_accuracy"],
            updated_accuracy[mode_name],
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.baseline_accuracy",
            reported_mode["baseline_accuracy"],
            baseline_accuracy[mode_name],
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.forgetting_rate",
            reported_mode["forgetting_rate"],
            recomputed_forgetting,
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.retention_rate",
            reported_mode["retention_rate"],
            recomputed_retention,
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.baseline_forgetting_rate",
            reported_mode["baseline_forgetting_rate"],
            float(before_accuracy[mode_name] - baseline_accuracy[mode_name]),
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "old_per_mode.capability_degraded",
            reported_mode["capability_degraded"],
            recomputed_degraded,
            tolerance,
        )

    before_overall = float(np.mean(before_predictions == dataset.y_old_eval))
    updated_overall = float(np.mean(updated_predictions == dataset.y_old_eval))
    baseline_overall = float(np.mean(baseline_predictions == dataset.y_old_eval))
    recomputed_overall_retention = (
        float(updated_overall / before_overall) if before_overall > 0.0 else 0.0
    )
    recomputed_mean_forgetting = float(
        np.mean(
            [
                before_accuracy[mode_name] - updated_accuracy[mode_name]
                for mode_name in old_modes
            ]
        )
    )
    recomputed_mean_baseline_forgetting = float(
        np.mean(
            [
                before_accuracy[mode_name] - baseline_accuracy[mode_name]
                for mode_name in old_modes
            ]
        )
    )
    _compare(
        mismatches,
        None,
        "old.overall_before_accuracy",
        reported_old["overall_before_accuracy"],
        before_overall,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "old.overall_updated_accuracy",
        reported_old["overall_updated_accuracy"],
        updated_overall,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "old.overall_baseline_accuracy",
        reported_old["overall_baseline_accuracy"],
        baseline_overall,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "old.overall_retention_rate",
        reported_old["overall_retention_rate"],
        recomputed_overall_retention,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "old.mean_forgetting_rate",
        reported_old["mean_forgetting_rate"],
        recomputed_mean_forgetting,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "old.mean_baseline_forgetting_rate",
        reported_old["mean_baseline_forgetting_rate"],
        recomputed_mean_baseline_forgetting,
        tolerance,
    )

    new_updated_predictions = predict(updated_params, x_new_eval)
    new_baseline_predictions = predict(baseline_params, x_new_eval)
    new_labels_global = dataset.y_new_eval + old_class_count
    new_updated_accuracy = _per_mode_accuracy(
        new_updated_predictions, dataset.y_new_eval, new_modes, old_class_count
    )
    new_baseline_accuracy = _per_mode_accuracy(
        new_baseline_predictions, dataset.y_new_eval, new_modes, old_class_count
    )
    reported_new = report["new_mode_validation"]
    for mode_name in new_modes:
        reported_mode = reported_new["per_mode"][mode_name]
        _compare(
            mismatches,
            mode_name,
            "new_per_mode.sample_count",
            reported_mode["sample_count"],
            int(np.sum(dataset.y_new_eval == new_modes.index(mode_name))),
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "new_per_mode.updated_accuracy",
            reported_mode["updated_accuracy"],
            new_updated_accuracy[mode_name],
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "new_per_mode.baseline_accuracy",
            reported_mode["baseline_accuracy"],
            new_baseline_accuracy[mode_name],
            tolerance,
        )
        _compare(
            mismatches,
            mode_name,
            "new_per_mode.accuracy_improvement",
            reported_mode["accuracy_improvement"],
            float(new_updated_accuracy[mode_name] - new_baseline_accuracy[mode_name]),
            tolerance,
        )

    new_updated_overall = float(np.mean(new_updated_predictions == new_labels_global))
    new_baseline_overall = float(np.mean(new_baseline_predictions == new_labels_global))
    recomputed_improvement = float(new_updated_overall - new_baseline_overall)
    _compare(
        mismatches,
        None,
        "new.overall_updated_accuracy",
        reported_new["overall_updated_accuracy"],
        new_updated_overall,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "new.overall_baseline_accuracy",
        reported_new["overall_baseline_accuracy"],
        new_baseline_overall,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "new.overall_accuracy_improvement",
        reported_new["overall_accuracy_improvement"],
        recomputed_improvement,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "new.updated_beats_baseline",
        reported_new["updated_beats_baseline"],
        bool(new_updated_overall > new_baseline_overall),
        tolerance,
    )

    updated_ewc = [
        float(record["ewc_penalty"])
        for record in checkpoint["histories"]["updated"]
    ]
    reported_ewc = [
        float(value) for value in report["training"]["ewc_penalty_series"]
    ]
    if len(updated_ewc) != len(reported_ewc):
        mismatches.append(
            {
                "mode": None,
                "metric": "training.ewc_penalty_series.length",
                "reported": len(reported_ewc),
                "recomputed": len(updated_ewc),
                "difference": None,
            }
        )
    else:
        for index, (reported_value, recomputed_value) in enumerate(
            zip(reported_ewc, updated_ewc), start=1
        ):
            _compare(
                mismatches,
                None,
                f"training.ewc_penalty_series.epoch_{index}",
                reported_value,
                recomputed_value,
                tolerance,
            )
    recomputed_ewc_monotonic = all(
        updated_ewc[index] >= updated_ewc[index + 1] - tolerance
        for index in range(len(updated_ewc) - 1)
    )
    _compare(
        mismatches,
        None,
        "training.ewc_penalty_monotonic_non_increasing",
        report["training"]["ewc_penalty_monotonic_non_increasing"],
        recomputed_ewc_monotonic,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "model.updated_params_hash",
        report["model"]["updated_params_hash"],
        params_hash(updated_params),
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "model.baseline_params_hash",
        report["model"]["baseline_params_hash"],
        params_hash(baseline_params),
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "model.old_params_hash",
        report["model"]["old_params_hash"],
        params_hash(old_params),
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "training.identical_start_params",
        report["training"]["baseline_metadata"]["start_params_hash"],
        report["training"]["updated_metadata"]["start_params_hash"],
        tolerance,
    )
    expanded_old_hash = params_hash(expand_to_total_classes(old_params, len(old_modes) + len(new_modes)))
    _compare(
        mismatches,
        None,
        "training.baseline_start_matches_expanded_old_model",
        report["training"]["baseline_metadata"]["start_params_hash"],
        expanded_old_hash,
        tolerance,
    )
    _compare(
        mismatches,
        None,
        "training.updated_start_matches_expanded_old_model",
        report["training"]["updated_metadata"]["start_params_hash"],
        expanded_old_hash,
        tolerance,
    )

    recomputed_degraded_modes = [
        mode_name
        for mode_name in old_modes
        if before_accuracy[mode_name] - updated_accuracy[mode_name]
        > float(reported_old["forgetting_threshold"])
    ]
    _compare(
        mismatches,
        None,
        "old.degraded_modes",
        reported_old["degraded_modes"],
        recomputed_degraded_modes,
        tolerance,
    )

    inconsistent_modes = sorted(
        {
            str(mismatch["mode"])
            for mismatch in mismatches
            if mismatch["mode"] is not None
        }
    )
    inconsistent_metrics = sorted(
        {str(mismatch["metric"]) for mismatch in mismatches}
    )
    acceptance_ok = bool(new_updated_overall > new_baseline_overall)
    if not acceptance_ok:
        mismatches.append(
            {
                "mode": None,
                "metric": "acceptance.updated_new_mode_accuracy_exceeds_baseline",
                "reported": True,
                "recomputed": False,
                "difference": None,
            }
        )
    checks = {
        "consistent": bool(len(mismatches) == 0),
        "tolerance": tolerance,
        "checkpoint_path": str(checkpoint_path),
        "data_fingerprint": dataset.fingerprint,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "inconsistent_modes": inconsistent_modes,
        "inconsistent_metrics": inconsistent_metrics,
        "recomputed": {
            "old_knowledge_evaluation": {
                "per_mode": {
                    mode_name: {
                        "before_accuracy": before_accuracy[mode_name],
                        "updated_accuracy": updated_accuracy[mode_name],
                        "baseline_accuracy": baseline_accuracy[mode_name],
                        "forgetting_rate": float(
                            before_accuracy[mode_name] - updated_accuracy[mode_name]
                        ),
                        "baseline_forgetting_rate": float(
                            before_accuracy[mode_name] - baseline_accuracy[mode_name]
                        ),
                        "capability_degraded": bool(
                            before_accuracy[mode_name] - updated_accuracy[mode_name]
                            > float(reported_old["forgetting_threshold"])
                        ),
                    }
                    for mode_name in old_modes
                },
                "overall_before_accuracy": before_overall,
                "overall_updated_accuracy": updated_overall,
                "overall_baseline_accuracy": baseline_overall,
                "overall_retention_rate": recomputed_overall_retention,
                "mean_forgetting_rate": recomputed_mean_forgetting,
                "mean_baseline_forgetting_rate": recomputed_mean_baseline_forgetting,
                "degraded_modes": recomputed_degraded_modes,
            },
            "new_mode_validation": {
                "per_mode": {
                    mode_name: {
                        "updated_accuracy": new_updated_accuracy[mode_name],
                        "baseline_accuracy": new_baseline_accuracy[mode_name],
                        "accuracy_improvement": float(
                            new_updated_accuracy[mode_name] - new_baseline_accuracy[mode_name]
                        ),
                    }
                    for mode_name in new_modes
                },
                "overall_updated_accuracy": new_updated_overall,
                "overall_baseline_accuracy": new_baseline_overall,
                "overall_accuracy_improvement": recomputed_improvement,
                "updated_beats_baseline": acceptance_ok,
            },
            "ewc_penalty_monotonic_non_increasing": recomputed_ewc_monotonic,
        },
    }
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Independently regenerate deterministic logs and verify checkpoint metrics."
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Path to checkpoint.npz. Overrides --version and --base-dir.",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Checkpoint version. Defaults to artifacts/checkpoints/latest.json.",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path("artifacts/checkpoints"),
        help="Checkpoint base directory.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional external config override. Fingerprint must still match.",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=None,
        help="Absolute numeric tolerance. Defaults to evaluation.tolerance from the checkpoint config.",
    )
    args = parser.parse_args()

    if args.checkpoint is None:
        checkpoint_path, _ = find_checkpoint_from_version(args.base_dir, args.version)
    else:
        checkpoint_path = args.checkpoint
    checks = evaluate_checkpoint(checkpoint_path, args.tolerance, args.config)
    result_path = checkpoint_path.parent / "evaluation_check.json"
    result_path.write_text(
        json.dumps(checks, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"consistent={checks['consistent']} tolerance={checks['tolerance']} "
        f"mismatches={checks['mismatch_count']} "
        f"inconsistent_modes={json.dumps(checks['inconsistent_modes'], ensure_ascii=False)} "
        f"inconsistent_metrics={json.dumps(checks['inconsistent_metrics'], ensure_ascii=False)}"
    )
    if checks["consistent"]:
        print(
            "old_retention="
            f"{checks['recomputed']['old_knowledge_evaluation']['overall_retention_rate']:.6f} "
            "new_updated_accuracy="
            f"{checks['recomputed']['new_mode_validation']['overall_updated_accuracy']:.6f} "
            "new_baseline_accuracy="
            f"{checks['recomputed']['new_mode_validation']['overall_baseline_accuracy']:.6f}"
        )
        return 0
    for mismatch in checks["mismatches"]:
        print(
            f"MISMATCH mode={mismatch['mode']} metric={mismatch['metric']} "
            f"reported={mismatch['reported']} recomputed={mismatch['recomputed']} "
            f"difference={mismatch['difference']}"
        )
    print(f"evaluation_check={result_path}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
