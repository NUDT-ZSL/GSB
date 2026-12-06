from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import PruneConfig
from .data import write_samples_jsonl
from .evaluate import compare_predictions, measure_efficiency, predict_samples
from .model import build_base_model
from .persistence import export_weights_npz, persist_run
from .pruning import build_pruned_model, build_pruning_plan, calibrate_scales, scales_as_rows
from .report import build_acceptance_checks, build_verdict, make_run_id, utc_now_iso
from .stats import collect_importance, sample_contribution_records


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return output_path


def run_pipeline(config: PruneConfig) -> dict[str, Any]:
    config.validate()
    run_id = config.run_id or make_run_id(config.seed)
    created_at = utc_now_iso()

    from .data import generate_dataset

    dataset = generate_dataset(config)
    samples_path = write_samples_jsonl(config.samples_path, dataset.all_samples)

    base_model = build_base_model(config, dataset.vocab)
    importance_by_layer = collect_importance(
        base_model, dataset.calibration, batch_size=min(config.batch_size, 24)
    )
    sample_contributions = sample_contribution_records(importance_by_layer, dataset.calibration)

    plan = build_pruning_plan(config, importance_by_layer)
    pruned_model = build_pruned_model(base_model, plan)
    calibration_info = calibrate_scales(
        pruned_model,
        dataset.calibration,
        importance_by_layer,
        plan,
        batch_size=min(config.batch_size, 24),
    )
    calibration_rows = scales_as_rows(calibration_info)

    label_order = [label["label_id"] for label in dataset.labels]
    label_names = {label["label_id"]: label["name"] for label in dataset.labels}
    base_predictions = predict_samples(base_model, dataset.validation, label_order, config.batch_size)
    pruned_predictions = predict_samples(pruned_model, dataset.validation, label_order, config.batch_size)
    evaluation = compare_predictions(
        base_predictions, pruned_predictions, dataset.validation, label_order, label_names
    )

    efficiency = measure_efficiency(base_model, pruned_model, dataset.validation, config)
    efficiency["channel_sparsity_by_layer"] = {
        layer_name: layer_plan.actual_ratio for layer_name, layer_plan in plan.layers.items()
    }
    total_channels = sum(layer.channel_count for layer in plan.layers.values())
    pruned_channels = sum(layer.pruned_channels.size for layer in plan.layers.values())
    efficiency["weighted_channel_sparsity"] = pruned_channels / max(total_channels, 1)
    acceptance_checks = build_acceptance_checks(
        config, dataset, plan, importance_by_layer, evaluation
    )
    verdict = build_verdict(config, evaluation, efficiency, acceptance_checks, plan)

    report_path = Path(config.report_path)
    run_report_path = Path(config.run_report_dir) / f"{run_id}.json"
    weights_path = export_weights_npz(config.weights_path, pruned_model)

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": run_id,
        "created_at": created_at,
        "task": "emergency_supply_channel_pruning",
        "seed": config.seed,
        "config": config.to_dict(),
        "labels": dataset.labels,
        "counts": {
            "calibration_samples": len(dataset.calibration),
            "validation_samples": len(dataset.validation),
            "all_samples": len(dataset.all_samples),
            "vocab_size": len(dataset.vocab),
        },
        "sample_generation": {
            "generator_seed": config.seed,
            "tokenizer": "domain_phrase_greedy_match_with_character_fallback",
            "dependency_profiles": ["standard", "narrow", "uniform"],
            "calibration_per_label": config.calibration_per_label,
        },
        "importance": {
            layer_name: {
                "channel_rows": layer.channel_rows(),
                "ranking_descending": [int(channel) for channel in layer.ranking],
            }
            for layer_name, layer in importance_by_layer.items()
        },
        "sample_contributions": sample_contributions,
        "pruning_plan": plan.to_dict(),
        "calibration": calibration_info,
        "evaluation": evaluation,
        "efficiency": efficiency,
        "acceptance_checks": acceptance_checks,
        "verdict": verdict,
        "artifacts": {
            "samples_jsonl": str(samples_path.resolve()),
            "pruned_weights_npz": str(weights_path.resolve()),
            "report_json": str(report_path.resolve()),
            "run_report_json": str(run_report_path.resolve()),
            "sqlite": str(Path(config.db_path).resolve()),
        },
    }

    write_json(report_path, report)
    write_json(run_report_path, report)
    persist_run(
        db_path=config.db_path,
        run_id=run_id,
        created_at=created_at,
        config=config,
        report=report,
        dataset=dataset,
        importance_by_layer=importance_by_layer,
        plan=plan,
        calibration_rows=calibration_rows,
        pruned_model=pruned_model,
        artifact_paths={
            "samples_jsonl": str(samples_path),
            "pruned_weights_npz": str(weights_path),
            "report_json": str(report_path),
            "run_report_json": str(run_report_path),
        },
    )
    return report
