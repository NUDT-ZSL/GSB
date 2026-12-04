"""Deterministic acceptance checks runnable fully offline."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .adapters import load_adapter_library
from .benchmark import compression_report
from .cli import default_config, strict_config
from .data import build_all_splits, combined_training_arrays, validation_arrays
from .errors import RunIdMissingError, RunNotFoundError
from .evaluate import accuracy_loss_table, evaluate_all
from .model import build_base_model
from .pipeline import read_run, run_pipeline
from .quantize import quant_config_from_json, quantize_student
from .student import build_student
from .teachers import build_ensemble_training_targets
from .verdict import build_verdict
from .vocab import DOMAINS


def _train_student(config: dict, splits: dict, base, adapters: dict):
    arrays = combined_training_arrays(splits)
    ensemble = build_ensemble_training_targets(
        arrays,
        base,
        adapters,
        config["distillation"]["routing_weights"],
        float(config["distillation"]["temperature"]),
    )
    student = build_student(base, config)
    student.train(
        contexts=arrays["contexts"],
        hard_labels=arrays["labels"],
        soft_labels=ensemble["soft_labels"],
        domain_idx=arrays["domain_idx"],
        config=config,
    )
    return student


def run_acceptance(workspace: Path) -> dict:
    """Run the complete acceptance suite and return structured check results."""
    workspace = Path(workspace)
    checks = []

    def record(name: str, passed: bool, details: dict) -> None:
        checks.append({"check": name, "passed": bool(passed), "details": details})

    config = default_config()
    splits = build_all_splits(config)
    base = build_base_model(
        hidden_dim=config["base_model"]["hidden_dim"],
        embed_dim=config["base_model"]["embed_dim"],
        seed=config["base_model"]["seed"],
    )

    # A first full run persists adapters, samples, logs, errors and verdict.
    default_run_id = "acceptance-default"
    default_result = run_pipeline(config, default_run_id, workspace)
    strict = strict_config()
    strict_run_id = "acceptance-strict"
    strict_result = run_pipeline(strict, strict_run_id, workspace)

    adapters = load_adapter_library(workspace / "adapters")
    validation = validation_arrays(splits)

    # 1. Adapter baseline values are present and in valid accuracy ranges.
    baseline = read_run(default_run_id, workspace)["records"]["baseline"]
    baseline_ok = True
    baseline_details = {}
    for domain in DOMAINS:
        metrics = baseline[domain]["metrics"]
        valid = (
            0.0 <= metrics["next_token_accuracy"] <= 1.0
            and metrics["segment_symbol_accuracy"] is not None
            and metrics["word_boundary_accuracy"] is not None
            and baseline[domain]["validation_set_id"] == f"val-{domain}"
        )
        baseline_ok &= valid
        baseline_details[domain] = {
            "next_token": metrics["next_token_accuracy"],
            "segment": metrics["segment_symbol_accuracy"],
            "boundary": metrics["word_boundary_accuracy"],
        }
    record("adapter_baseline_records", baseline_ok, baseline_details)

    # 2. Entropy is non-decreasing across the configured temperatures.
    entropy = read_run(default_run_id, workspace)["records"]["entropy_check"]
    record(
        "soft_label_entropy_monotone",
        entropy["monotone_non_decreasing"],
        {"rows": entropy["rows"]},
    )

    # 3. Fixed seed and sample order reproduce identical loss sequences.
    student_a = _train_student(config, splits, base, adapters)
    student_b = _train_student(config, splits, base, adapters)
    log_a = read_run(default_run_id, workspace)["records"]["training_log"]["logs"]
    reproducible = True
    max_param_diff = 0.0
    for name in student_a.PARAM_NAMES:
        diff = float(np.max(np.abs(student_a.params[name] - student_b.params[name])))
        max_param_diff = max(max_param_diff, diff)
        reproducible &= diff == 0.0
    record(
        "reproducible_loss_sequence",
        reproducible and len(log_a) == config["training"]["epochs"],
        {"max_parameter_difference": max_param_diff, "epochs": len(log_a)},
    )

    # 4. Quantization reports include per-block, global and degenerate fields.
    qcfg = quant_config_from_json(config)
    quant_bundle = quantize_student(student_a, qcfg)
    quant_ok = all(
        "global_max_absolute_error" in report and "blocks" in report
        for report in quant_bundle["reports"]
    )
    error_summary = {
        report["parameter"]: {
            "global_max_absolute_error": report["global_max_absolute_error"],
            "global_relative_l2_error": report["global_relative_l2_error"],
            "num_blocks": report["num_blocks"],
            "degenerate_blocks": len(report["degenerate_blocks"]),
        }
        for report in quant_bundle["reports"]
    }
    record("block_quantization_error_table", quant_ok, error_summary)

    # 5. Accuracy loss attribution covers distillation-only and quantization-only.
    evaluation = evaluate_all(
        adapters, base, student_a, validation, quant_bundle["dequant_state"]
    )
    loss_table = accuracy_loss_table(evaluation)
    attribution_ok = True
    for domain in DOMAINS:
        for metric in (
            "next_token_accuracy",
            "segment_symbol_accuracy",
            "word_boundary_accuracy",
        ):
            row = loss_table[domain][metric]
            attribution_ok &= all(
                key in row
                for key in (
                    "total_loss_vs_teacher",
                    "distillation_ensemble_loss",
                    "quantization_only_loss",
                )
            )
    record("accuracy_loss_attribution", attribution_ok, loss_table)

    # 6. Compression ratio and timing statistics are present and plausible.
    compression = compression_report(adapters, base, student_a, quant_bundle)
    timing = read_run(default_run_id, workspace)["records"]["size_and_inference"][
        "inference_timing"
    ]
    ratio_ok = compression["primary_compression_ratio"] >= 1.0
    timing_ok = (
        timing["repeats"] == config["benchmark"]["repeats"]
        and timing["median_ms"] >= 0.0
    )
    record(
        "compression_and_inference",
        ratio_ok and timing_ok,
        {
            "primary_compression_ratio": compression["primary_compression_ratio"],
            "teacher_adapter_bytes": compression["teachers"]["adapter_float32_bytes"],
            "student_quantized_bytes": compression["student"][
                "student_quantized_bytes"
            ],
            "median_ms": timing["median_ms"],
        },
    )

    # 7. Verdict changes consistently when thresholds become stricter.
    default_verdict = default_result["verdict"]
    strict_verdict = strict_result["verdict"]
    threshold_consistency = (
        default_verdict["accepted"] or not strict_verdict["accepted"]
    )
    record(
        "verdict_threshold_consistency",
        threshold_consistency,
        {
            "default_conclusion": default_verdict["final_conclusion"],
            "strict_conclusion": strict_verdict["final_conclusion"],
            "strict_triggered": strict_verdict["triggered_thresholds"],
        },
    )

    # 8. Business error codes reject missing run id and unknown run id.
    missing_id_ok = False
    try:
        read_run(None, workspace)
    except RunIdMissingError as error:
        missing_id_ok = error.code == "BD-102"
    unknown_id_ok = False
    try:
        read_run("does-not-exist", workspace)
    except RunNotFoundError as error:
        unknown_id_ok = error.code == "BD-101"
    record(
        "business_error_codes",
        missing_id_ok and unknown_id_ok,
        {"missing_run_id": "BD-102", "unknown_run_id": "BD-101"},
    )

    # 9. Independent re-verdict from persisted metrics matches stored verdict.
    persisted = read_run(default_run_id, workspace)["records"]
    recomputed = build_verdict(
        config,
        persisted["accuracy_comparison"]["loss_table"],
        persisted["size_and_inference"]["compression"],
    )
    record(
        "persisted_verdict_recomputable",
        recomputed["final_conclusion"] == default_verdict["final_conclusion"],
        {"stored": default_verdict["final_conclusion"], "recomputed": recomputed["final_conclusion"]},
    )

    all_passed = all(item["passed"] for item in checks)
    return {
        "ok": all_passed,
        "workspace": str(workspace),
        "run_ids": [default_run_id, strict_run_id],
        "checks": checks,
    }


__all__ = ["run_acceptance"]
