from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from .checkpoint import (
    BUCKET_SNAPSHOT_VERSION,
    config_hash,
    load_checkpoint,
    make_bucket_snapshot,
    model_hash,
    save_checkpoint,
)
from .config import DEFAULT_CONFIG, FEATURE_NAMES, PipelineConfig, RoundConfig
from .difficulty import (
    assign_buckets,
    calculate_difficulty_scores,
    derive_bucket_boundaries,
    validate_difficulty_against_truth,
)
from .errors import BusinessError
from .generator import generate_samples, generator_provenance
from .model import SoftmaxClassifier, balanced_class_weights
from .records import SampleRecord, validate_sample_rows
from .reference import run_reference_check
from .reporting import (
    build_hard_review_list,
    build_hard_subset_comparison,
    export_learning_curves,
    write_hard_review_csv,
)
from .sampling import CurriculumSampler, FixedOrderSampler
from .storage import (
    connect,
    fetch_samples,
    write_boundaries,
    write_config_metadata,
    write_round,
    write_samples,
    write_validation_issues,
)
from .trainer import RoundRecord, TrainingTrace, run_training


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_samples_csv(path: Path, samples: Sequence[SampleRecord]) -> None:
    fieldnames = [
        "sample_id",
        *FEATURE_NAMES,
        "label",
        "initial_loss",
        "confidence",
        "analytic_difficulty",
        "difficulty_score",
        "difficulty_rank",
        "bucket",
        "truth_bucket",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            row = sample.to_dict()
            row["difficulty_rank"] = sample.rank
            writer.writerow({name: row[name] for name in fieldnames})


def _trace_comparison(
    full_trace: TrainingTrace,
    resumed_trace: TrainingTrace,
    *,
    checkpoint_round: int,
    strategy_id: str,
    snapshot_hash: str,
) -> dict[str, Any]:
    full_by_round = {record.round_no: record for record in full_trace.rounds}
    first_mismatch = None
    checks_by_round = []
    for resumed in resumed_trace.rounds:
        uninterrupted = full_by_round.get(resumed.round_no)
        if uninterrupted is None:
            first_mismatch = {
                "round_no": resumed.round_no,
                "kind": "missing_uninterrupted_round",
            }
            break
        full_steps = [
            (step.step, step.sample_ids, step.batch_loss)
            for step in uninterrupted.step_records
        ]
        resumed_steps = [
            (step.step, step.sample_ids, step.batch_loss)
            for step in resumed.step_records
        ]
        checks = {
            "step_sample_sequence": [
                (step, sample_ids) for step, sample_ids, _ in full_steps
            ]
            == [(step, sample_ids) for step, sample_ids, _ in resumed_steps],
            "step_batch_loss": all(
                abs(full[2] - resumed_step[2]) <= 1e-12
                for full, resumed_step in zip(full_steps, resumed_steps, strict=True)
            ),
            "train_loss": abs(uninterrupted.train_loss - resumed.train_loss) <= 1e-12,
            "eval_loss": abs(uninterrupted.eval_loss - resumed.eval_loss) <= 1e-12,
            "accuracy": abs(uninterrupted.accuracy - resumed.accuracy) <= 1e-12,
            "recalls": all(
                abs(uninterrupted.recalls[name] - resumed.recalls[name]) <= 1e-12
                for name in uninterrupted.recalls
            ),
        }
        checks_by_round.append({"round_no": resumed.round_no, "checks": checks})
        if not all(checks.values()):
            first_mismatch = {
                "round_no": resumed.round_no,
                "kind": "resumed_learning_sequence_mismatch",
                "checks": checks,
                "input_basis": {
                    "checkpoint_round": checkpoint_round,
                    "strategy_id": strategy_id,
                    "bucket_snapshot_hash": snapshot_hash,
                    "uninterrupted_step_sample_ids": [
                        sample_ids for _, sample_ids, _ in full_steps
                    ],
                    "resumed_step_sample_ids": [
                        sample_ids for _, sample_ids, _ in resumed_steps
                    ],
                },
                "uninterrupted": uninterrupted.to_dict(),
                "resumed": resumed.to_dict(),
            }
            break
    return {
        "status": "PASS" if first_mismatch is None else "FAIL",
        "checkpoint_round": checkpoint_round,
        "rounds_compared": len(resumed_trace.rounds),
        "first_mismatch_round": first_mismatch,
        "round_checks": checks_by_round,
        "basis": (
            "The probe checkpoint contains model tensors and the exact PCG64 state "
            "after the checkpoint round. Continuation compares step sample IDs, "
            "batch losses, aggregated loss, evaluation loss, accuracy and recalls "
            "with the uninterrupted prefix."
        ),
    }


def _run_curriculum(
    connection: Any,
    samples: Sequence[SampleRecord],
    config: PipelineConfig,
    *,
    initial_model: SoftmaxClassifier,
    class_weights: dict[str, float],
    snapshot: dict[str, Any],
    output_dir: Path,
) -> tuple[SoftmaxClassifier, TrainingTrace, CurriculumSampler, dict[str, Any]]:
    sampler = CurriculumSampler(samples, config.rounds, seed=config.rounds.seed)
    probe_metadata: dict[str, Any] = {}

    def on_round(record: RoundRecord, model: SoftmaxClassifier, active_sampler: Any) -> None:
        write_round(connection, "curriculum", record)
        if record.round_no == config.rounds.resume_probe_round:
            probe_metadata.update(
                save_checkpoint(
                    output_dir / "checkpoints" / "curriculum_resume_probe.npz",
                    model=model,
                    round_no=record.round_no,
                    strategy_name="curriculum",
                    strategy_id=active_sampler.strategy_id,
                    config=config,
                    bucket_snapshot=snapshot,
                    class_weights=class_weights,
                    sampling_rng_state=active_sampler.rng_state(),
                    sampler_state=active_sampler.selection_state(),
                    sample_count=len(samples),
                    connection=connection,
                )
            )

    model, trace, sampler = run_training(
        samples,
        config.rounds,
        strategy="curriculum",
        model=initial_model,
        class_weights=class_weights,
        curriculum_sampler=sampler,
        on_round=on_round,
    )
    return model, trace, sampler, probe_metadata


def _run_control(
    connection: Any,
    samples: Sequence[SampleRecord],
    config: PipelineConfig,
    *,
    initial_model: SoftmaxClassifier,
    class_weights: dict[str, float],
) -> tuple[SoftmaxClassifier, TrainingTrace, FixedOrderSampler]:
    sampler = FixedOrderSampler(samples, config.rounds)

    def on_round(record: RoundRecord, model: SoftmaxClassifier, active_sampler: Any) -> None:
        write_round(connection, "control", record)

    model, trace, sampler = run_training(
        samples,
        config.rounds,
        strategy="control",
        model=initial_model,
        class_weights=class_weights,
        fixed_sampler=sampler,
        on_round=on_round,
    )
    return model, trace, sampler


def _resume_audit(
    samples: Sequence[SampleRecord],
    config: PipelineConfig,
    full_trace: TrainingTrace,
    class_weights: dict[str, float],
    snapshot: dict[str, Any],
    output_dir: Path,
) -> tuple[dict[str, Any], TrainingTrace | None]:
    probe_path = output_dir / "checkpoints" / "curriculum_resume_probe.npz"
    try:
        loaded = load_checkpoint(
            probe_path,
            expected_strategy_name="curriculum",
            expected_strategy_id="curriculum_bucket_v1",
            expected_snapshot_version=BUCKET_SNAPSHOT_VERSION,
            expected_snapshot_hash=snapshot["hash"],
            expected_data_seed=config.rounds.seed,
            expected_sample_count=len(samples),
        )
    except BusinessError as issue:
        return (
            {
                "status": "FAIL",
                "business_code": issue.code,
                "field": issue.field,
                "message": str(issue),
                "first_mismatch_round": None,
            },
            None,
        )
    if loaded.class_weights != class_weights:
        return (
            {
                "status": "FAIL",
                "business_code": "E_CHECKPOINT_CLASS_WEIGHT_MISMATCH",
                "field": "class_weights",
                "message": "checkpoint class weights differ from the current run",
                "first_mismatch_round": None,
                "input_basis": {
                    "checkpoint_class_weights": loaded.class_weights,
                    "current_class_weights": class_weights,
                },
            },
            None,
        )
    sampler = CurriculumSampler(
        samples,
        config.rounds,
        seed=config.rounds.seed,
    )
    if loaded.sampler_state is not None:
        sampler.set_selection_state(loaded.sampler_state)
    elif loaded.sampling_rng_state is not None:
        sampler.set_rng_state(loaded.sampling_rng_state)
    resumed_model, resumed_trace, _ = run_training(
        samples,
        config.rounds,
        strategy="curriculum",
        model=loaded.model,
        class_weights=class_weights,
        curriculum_sampler=sampler,
        start_round=loaded.round_no + 1,
    )
    comparison = _trace_comparison(
        full_trace,
        resumed_trace,
        checkpoint_round=loaded.round_no,
        strategy_id=loaded.strategy_id,
        snapshot_hash=loaded.metadata["bucket_snapshot_hash"],
    )
    comparison["probe_checkpoint"] = str(probe_path)
    comparison["resumed_final_model_hash"] = model_hash(resumed_model)
    return comparison, resumed_trace


def _write_resumed_curves(
    path: Path, resumed_trace: TrainingTrace, config: PipelineConfig
) -> None:
    payload = {
        "schema_version": "learning_curves_resumed_v1",
        "strategy_id": resumed_trace.strategy_id,
        "resume_from_round": resumed_trace.rounds[0].round_no - 1
        if resumed_trace.rounds
        else config.rounds.total_rounds,
        "series": resumed_trace.to_dict(),
    }
    _write_json(path, payload)


def run_pipeline(
    output_dir: Path | str = Path("artifacts"),
    *,
    config: PipelineConfig = DEFAULT_CONFIG,
    sample_rows: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    config.validate()
    if sample_rows is None:
        generated = generate_samples(
            seed=config.rounds.seed, sample_count=config.rounds.sample_count
        )
        rows = [
            {
                "sample_id": sample.sample_id,
                "label": sample.label,
                "initial_loss": sample.initial_loss,
                "confidence": sample.confidence,
                "analytic_difficulty": sample.analytic_difficulty,
                **{
                    name: value
                    for name, value in zip(
                        FEATURE_NAMES, sample.features, strict=True
                    )
                },
            }
            for sample in generated
        ]
    else:
        rows = list(sample_rows)

    validation = validate_sample_rows(rows)
    if not validation.valid_samples:
        raise BusinessError(
            "E_SAMPLE_EMPTY_BATCH",
            "samples",
            "all generated or supplied samples were rejected during loading",
            details=validation.to_dict(),
        )

    scored = calculate_difficulty_scores(validation.valid_samples, config.difficulty)
    boundaries = derive_bucket_boundaries(scored, config.difficulty)
    samples = assign_buckets(scored, boundaries)
    difficulty_check = validate_difficulty_against_truth(samples)
    snapshot = make_bucket_snapshot(boundaries, samples)

    database_path = output_dir / "weld_training.sqlite3"
    if database_path.exists():
        database_path.unlink()
    connection = connect(database_path)
    try:
        write_config_metadata(
            connection,
            config,
            seed=config.rounds.seed,
            sample_count=config.rounds.sample_count,
        )
        write_samples(connection, samples)
        write_boundaries(connection, boundaries, snapshot["version"])
        write_validation_issues(connection, validation.issues)

        _write_samples_csv(output_dir / "weld_samples.csv", samples)
        _write_json(
            output_dir / "generator_provenance.json",
            generator_provenance(config.rounds.seed, config.rounds.sample_count),
        )
        round_config_payload = config.rounds.to_dict()
        round_config_payload["difficulty"] = asdict(config.difficulty)
        round_config_payload["difficulty"]["formula"] = config.difficulty.formula
        _write_json(output_dir / "round_config.json", round_config_payload)
        _write_json(
            output_dir / "bucket_boundaries.json",
            {
                **boundaries.to_dict(),
                "snapshot_version": snapshot["version"],
                "snapshot_hash": snapshot["hash"],
            },
        )
        _write_json(
            output_dir / "difficulty_validation.json",
            {
                "status": "PASS"
                if difficulty_check.score_order_matches_truth
                and difficulty_check.assigned_bucket_matches_truth
                and difficulty_check.hard_subset_matches
                else "FAIL",
                **difficulty_check.to_dict(),
                "formula": config.difficulty.formula,
                "boundaries": boundaries.to_dict(),
                "validation_issues": validation.to_dict(),
            },
        )

        initial_model = SoftmaxClassifier.initialize(
            len(FEATURE_NAMES), config.rounds.seed
        )
        class_weights = balanced_class_weights(samples)
        _write_json(output_dir / "class_weights.json", class_weights)
        initial_model_digest = model_hash(initial_model)
        _write_json(
            output_dir / "run_identity.json",
            {
                "seed": config.rounds.seed,
                "actual_sample_count": len(samples),
                "initial_model_hash": initial_model_digest,
                "class_weights": class_weights,
                "config_hash": config_hash(config),
                "bucket_snapshot_version": snapshot["version"],
                "bucket_snapshot_hash": snapshot["hash"],
                "strategies": {
                    "curriculum": "curriculum_bucket_v1",
                    "control": "fixed_order_v1",
                },
            },
        )

        curriculum_model, curriculum_trace, curriculum_sampler, probe_metadata = (
            _run_curriculum(
                connection,
                samples,
                config,
                initial_model=initial_model.clone(),
                class_weights=class_weights,
                snapshot=snapshot,
                output_dir=output_dir,
            )
        )
        control_model, control_trace, control_sampler = _run_control(
            connection,
            samples,
            config,
            initial_model=initial_model.clone(),
            class_weights=class_weights,
        )

        curriculum_checkpoint = save_checkpoint(
            output_dir / "checkpoints" / "curriculum_checkpoint.npz",
            model=curriculum_model,
            round_no=config.rounds.total_rounds,
            strategy_name="curriculum",
            strategy_id=curriculum_sampler.strategy_id,
            config=config,
            bucket_snapshot=snapshot,
            class_weights=class_weights,
            sampling_rng_state=curriculum_sampler.rng_state(),
            sampler_state=curriculum_sampler.selection_state(),
            sample_count=len(samples),
            connection=connection,
        )
        control_checkpoint = save_checkpoint(
            output_dir / "checkpoints" / "control_checkpoint.npz",
            model=control_model,
            round_no=config.rounds.total_rounds,
            strategy_name="control",
            strategy_id=control_sampler.strategy_id,
            config=config,
            bucket_snapshot=snapshot,
            class_weights=class_weights,
            cursors=control_sampler.cursor_state(),
            sample_count=len(samples),
            connection=connection,
        )

        resumed_audit, resumed_trace = _resume_audit(
            samples,
            config,
            curriculum_trace,
            class_weights,
            snapshot,
            output_dir,
        )
        _write_json(output_dir / "resume_audit.json", resumed_audit)
        if resumed_trace is not None:
            _write_resumed_curves(
                output_dir / "learning_curves_resumed.json", resumed_trace, config
            )

        curves = export_learning_curves(
            output_dir / "learning_curves.json", connection
        )
        db_samples = fetch_samples(connection)
        hard_items, hard_summary = build_hard_review_list(
            connection, db_samples, config.rounds
        )
        _write_json(
            output_dir / "hard_review_list.json",
            {"summary": hard_summary, "items": hard_items},
        )
        write_hard_review_csv(output_dir / "hard_review_list.csv", hard_items)
        comparison = build_hard_subset_comparison(connection, db_samples)
        _write_json(
            output_dir / "hard_subset_comparison.json", comparison
        )

        reference_report = run_reference_check(output_dir)
        _write_json(output_dir / "reference_check.json", reference_report)

        final_round_curr = curriculum_trace.rounds[-1]
        final_round_ctrl = control_trace.rounds[-1]
        summary = {
            "status": "PASS"
            if difficulty_check.score_order_matches_truth
            and difficulty_check.assigned_bucket_matches_truth
            and difficulty_check.hard_subset_matches
            and resumed_audit.get("status") == "PASS"
            and reference_report.get("status") == "PASS"
            and hard_summary["inconsistent_count"] == 0
            else "WARN"
            ,
            "seed": config.rounds.seed,
            "sample_count": len(samples),
            "initial_model_hash": initial_model_digest,
            "rejected_sample_count": validation.rejected_count,
            "difficulty": {
                "formula": config.difficulty.formula,
                "boundaries": boundaries.to_dict(),
                "rank_matches_analytic_truth": difficulty_check.score_order_matches_truth,
                "bucket_matches_analytic_truth": difficulty_check.assigned_bucket_matches_truth,
                "hard_subset_matches_analytic_truth": difficulty_check.hard_subset_matches,
                "max_absolute_error": difficulty_check.max_absolute_error,
            },
            "curriculum": {
                "final_round": final_round_curr.round_no,
                "final_eval_loss": final_round_curr.eval_loss,
                "final_recalls": final_round_curr.recalls,
                "final_bucket_distribution": final_round_curr.bucket_distribution,
            },
            "control": {
                "final_round": final_round_ctrl.round_no,
                "final_eval_loss": final_round_ctrl.eval_loss,
                "final_recalls": final_round_ctrl.recalls,
                "final_bucket_distribution": final_round_ctrl.bucket_distribution,
            },
            "hard_subset_comparison": comparison,
            "hard_review": hard_summary,
            "resume_audit": {
                "status": resumed_audit.get("status"),
                "first_mismatch_round": resumed_audit.get("first_mismatch_round"),
            },
            "reference_check": {
                "status": reference_report.get("status"),
                "first_difficulty_mismatch": reference_report.get("difficulty", {}).get(
                    "first_mismatch_sample"
                ),
                "first_curriculum_round_mismatch": reference_report.get(
                    "training", {}
                ).get("curriculum", {}).get("first_mismatch_round"),
                "first_control_round_mismatch": reference_report.get(
                    "training", {}
                ).get("control", {}).get("first_mismatch_round"),
                "resume_status": reference_report.get("resume", {}).get("status"),
            },
            "checkpoints": {
                "curriculum": {
                    "path": str(output_dir / "checkpoints" / "curriculum_checkpoint.npz"),
                    "round_no": curriculum_checkpoint["round_no"],
                    "strategy_id": curriculum_checkpoint["strategy_id"],
                    "bucket_snapshot_version": curriculum_checkpoint[
                        "bucket_snapshot_version"
                    ],
                    "bucket_snapshot_hash": curriculum_checkpoint[
                        "bucket_snapshot_hash"
                    ],
                },
                "control": {
                    "path": str(output_dir / "checkpoints" / "control_checkpoint.npz"),
                    "round_no": control_checkpoint["round_no"],
                    "strategy_id": control_checkpoint["strategy_id"],
                    "bucket_snapshot_version": control_checkpoint[
                        "bucket_snapshot_version"
                    ],
                    "bucket_snapshot_hash": control_checkpoint[
                        "bucket_snapshot_hash"
                    ],
                },
                "resume_probe": {
                    "path": str(
                        output_dir / "checkpoints" / "curriculum_resume_probe.npz"
                    ),
                    "round_no": probe_metadata.get("round_no"),
                },
            },
            "artifacts": {
                "sqlite": str(database_path),
                "samples_csv": str(output_dir / "weld_samples.csv"),
                "learning_curves_json": str(output_dir / "learning_curves.json"),
                "hard_review_list_json": str(
                    output_dir / "hard_review_list.json"
                ),
                "hard_review_list_csv": str(
                    output_dir / "hard_review_list.csv"
                ),
                "reference_check_json": str(output_dir / "reference_check.json"),
            },
            "curve_points": {
                "curriculum": len(curves["series"]["curriculum"]["rounds"]),
                "control": len(curves["series"]["control"]["rounds"]),
            },
        }
        _write_json(output_dir / "summary.json", summary)
        return summary
    finally:
        connection.close()
