"""End-to-end deterministic reference/compressed training comparison."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import (
    ExperimentConfig,
    load_compression_levels,
    load_config,
)
from .errors import BusinessError
from .model import batch_arrays, initialize_parameters
from .reporting import (
    build_error_ledger,
    build_level_comparison,
    build_loss_curve_report,
    choose_recommendation,
    validate_output_directory,
    write_artifacts,
)
from .samples import (
    LoadResult,
    build_batch_plan,
    load_sample_directory,
)
from .training import TrainingRun, train
from .utils import write_json


@dataclass(frozen=True)
class PipelineResult:
    output_dir: Path
    sample_validation: dict[str, Any]
    reference: TrainingRun
    compressed_runs: dict[str, TrainingRun]
    report: dict[str, Any]
    validation_check: dict[str, Any]


def _sample_validation_payload(
    train: LoadResult, validation: LoadResult
) -> dict[str, Any]:
    rejected = [item.canonical() for item in train.rejected] + [
        item.canonical() for item in validation.rejected
    ]
    accepted = {
        "train": len(train.accepted),
        "validation": len(validation.accepted),
        "total": len(train.accepted) + len(validation.accepted),
    }
    return {
        "code": "E_SAMPLE" if rejected else "OK",
        "accepted": accepted,
        "rejected": rejected,
        "warnings": [dict(item) for item in train.warnings]
        + [dict(item) for item in validation.warnings],
        "train_digest": train.digest,
        "validation_digest": validation.digest,
        "train_source_files": list(train.source_files),
        "validation_source_files": list(validation.source_files),
        "rules": [
            "missing omission label -> E_SAMPLE",
            "non-positive step number -> E_SAMPLE",
        ],
    }


def _validation_arrays(
    config: ExperimentConfig,
    validation: LoadResult,
) -> tuple[Any, Any]:
    if not validation.accepted:
        raise BusinessError("E_SAMPLE", "验证样本目录没有可用样本")
    indices = tuple(range(len(validation.accepted)))
    return batch_arrays(validation.accepted, indices, config.model.input_dim)


def run_pipeline(
    *,
    config_path: Path,
    output_dir: Path,
    train_dir: Path | None = None,
    validation_dir: Path | None = None,
    validate: bool = True,
) -> PipelineResult:
    config = load_config(config_path)
    if train_dir is not None:
        train_path = train_dir.resolve()
    else:
        train_path = config.train_dir
    if validation_dir is not None:
        validation_path = validation_dir.resolve()
    else:
        validation_path = config.validation_dir

    train_samples = load_sample_directory(train_path, "train")
    validation_samples = load_sample_directory(validation_path, "validation")
    sample_validation = _sample_validation_payload(
        train_samples, validation_samples
    )
    if not train_samples.accepted:
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "sample_validation.json", sample_validation)
        business_error = BusinessError(
            "E_SAMPLE", "训练样本目录没有可用样本", sample_validation
        )
        raise business_error

    batch_plan = build_batch_plan(
        train_samples.accepted,
        seed=config.seed,
        batch_size=config.batch_size,
        epochs=config.epochs,
        drop_last=config.drop_last,
    )
    if not validation_samples.accepted:
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json(output_dir / "sample_validation.json", sample_validation)
        raise BusinessError("E_SAMPLE", "验证样本目录没有可用样本")
    validation_features, validation_labels = _validation_arrays(
        config, validation_samples
    )
    levels, invalid_levels = load_compression_levels(config.quantization)

    initial_parameters, layout, initial_hash = initialize_parameters(
        config.model, config.seed
    )
    reference = train(
        config=config,
        layout=layout,
        initial_parameters=initial_parameters,
        samples=train_samples.accepted,
        batch_plan=batch_plan,
        validation_features=validation_features,
        validation_labels=validation_labels,
        level=None,
    )
    compressed_runs: dict[str, TrainingRun] = {}
    for level in levels:
        compressed_runs[level.level_id] = train(
            config=config,
            layout=layout,
            initial_parameters=initial_parameters,
            samples=train_samples.accepted,
            batch_plan=batch_plan,
            validation_features=validation_features,
            validation_labels=validation_labels,
            level=level,
        )

    ledger = build_error_ledger(
        config=config,
        reference=reference,
        compressed_runs=compressed_runs,
        levels=levels,
    )
    comparison = build_level_comparison(
        config=config,
        layout=layout,
        ledger=ledger,
        levels=levels,
        invalid_levels=invalid_levels,
    )
    recommendation = choose_recommendation(comparison)
    recommended_run = (
        compressed_runs[recommendation["recommended_level"]["level_id"]]
        if recommendation["recommended_level"]
        else None
    )
    loss_curves = build_loss_curve_report(
        config=config,
        reference=reference,
        compressed=recommended_run,
        recommendation=recommendation,
    )

    report = write_artifacts(
        output_dir=output_dir,
        config=config,
        layout=layout,
        initial_hash=initial_hash,
        train_digest=train_samples.digest,
        validation_digest=validation_samples.digest,
        batch_plan=batch_plan,
        sample_validation=sample_validation,
        reference=reference,
        compressed_runs=compressed_runs,
        levels=levels,
        invalid_levels=invalid_levels,
        ledger=ledger,
        comparison=comparison,
        recommendation=recommendation,
        loss_curves=loss_curves,
    )
    validation_check = (
        validate_output_directory(output_dir)
        if validate
        else {"code": "SKIPPED", "validated_files": []}
    )
    return PipelineResult(
        output_dir=output_dir,
        sample_validation=sample_validation,
        reference=reference,
        compressed_runs=compressed_runs,
        report=report,
        validation_check=validation_check,
    )
