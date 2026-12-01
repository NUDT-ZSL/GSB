"""End-to-end DPO alignment pipeline."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence, TextIO

import numpy as np

from .config import TrainingConfig
from .data import PreferenceSample, load_preferences, split_preferences
from .dpo import (
    DPOTerms,
    EvaluatedPair,
    compute_dpo_terms,
    dpo_gradient_for_pair,
    evaluate_preferences,
)
from .errors import BusinessError, input_file_not_found, invalid_input
from .metrics import margin_values, preference_accuracy, reward_margin_summary
from .model import BigramLanguageModel, load_checkpoint, save_checkpoint
from .reference_dpo import check_pairs


@dataclass(frozen=True)
class TrainingRunResult:
    status: str
    exit_code: int
    report_path: Path
    checkpoint_path: Path
    report: dict[str, Any]
    error_message: str | None = None


class _NumericalTermination(Exception):
    def __init__(self, message: str, stage: str) -> None:
        super().__init__(message)
        self.message = message
        self.stage = stage


def _ensure_input_file(field: str, path: Path) -> None:
    if not path.is_file():
        raise input_file_not_found(field, path)


def _load_model(field: str, path: Path) -> BigramLanguageModel:
    try:
        return BigramLanguageModel.load(path)
    except ValueError as exc:
        raise invalid_input(field, str(exc)) from None


def _finite_or_text(value: float) -> float | str:
    return float(value) if math.isfinite(float(value)) else str(float(value))


def _norm_without_warning(array: np.ndarray) -> float:
    with np.errstate(over="ignore", invalid="ignore"):
        return float(np.linalg.norm(array))


def _terms_are_finite(terms: DPOTerms) -> bool:
    return all(
        math.isfinite(value)
        for value in (
            terms.policy_chosen_logp,
            terms.policy_rejected_logp,
            terms.reference_chosen_logp,
            terms.reference_rejected_logp,
            terms.chosen_raw_log_ratio,
            terms.rejected_raw_log_ratio,
            terms.chosen_reward,
            terms.rejected_reward,
            terms.reward_margin,
            terms.loss,
        )
    )


def _write_json_line(handle: TextIO, record: dict[str, Any]) -> None:
    handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    handle.write("\n")


def _pair_training_record(
    *,
    epoch: int,
    batch_index: int,
    sample_index: int,
    sample: PreferenceSample,
    terms: DPOTerms,
) -> dict[str, Any]:
    return {
        "record_type": "pair",
        "split": "train",
        "epoch": epoch,
        "batch_index": batch_index,
        "sample_index": sample_index,
        "sample_id": sample.sample_id,
        "context_id": sample.context_id,
        "chosen_text": sample.chosen_text,
        "rejected_text": sample.rejected_text,
        "chosen_tokens": list(sample.chosen_tokens),
        "rejected_tokens": list(sample.rejected_tokens),
        "policy_chosen_logp": terms.policy_chosen_logp,
        "policy_rejected_logp": terms.policy_rejected_logp,
        "reference_chosen_logp": terms.reference_chosen_logp,
        "reference_rejected_logp": terms.reference_rejected_logp,
        "chosen_raw_log_ratio": terms.chosen_raw_log_ratio,
        "rejected_raw_log_ratio": terms.rejected_raw_log_ratio,
        "chosen_reward": terms.chosen_reward,
        "rejected_reward": terms.rejected_reward,
        "reward_margin": terms.reward_margin,
        "loss": terms.loss,
    }


def _evaluation_records(pairs: Sequence[EvaluatedPair]) -> list[dict[str, Any]]:
    return [pair.as_record() for pair in pairs]


def _split_statistics(
    pre_pairs: Sequence[EvaluatedPair], post_pairs: Sequence[EvaluatedPair]
) -> dict[str, Any]:
    pre_accuracy = preference_accuracy(pre_pairs)
    post_accuracy = preference_accuracy(post_pairs)
    holdout_pairs = post_pairs
    return {
        "num_samples": len(post_pairs),
        "sample_ids": [pair.sample.sample_id for pair in post_pairs],
        "pre_alignment_accuracy": pre_accuracy,
        "post_alignment_accuracy": post_accuracy,
        "accuracy_improvement": post_accuracy - pre_accuracy,
        "pre_alignment_reward_margin_summary": reward_margin_summary(
            margin_values(pre_pairs)
        ),
        "post_alignment_reward_margin_summary": reward_margin_summary(
            margin_values(post_pairs)
        ),
        "pre_alignment_samples": _evaluation_records(pre_pairs),
        "post_alignment_samples": _evaluation_records(holdout_pairs),
    }


def _holdout_reward_margins(pairs: Sequence[EvaluatedPair]) -> list[dict[str, Any]]:
    return [
        {
            "sample_id": pair.sample.sample_id,
            "context_id": pair.sample.context_id,
            "chosen_reward": pair.terms.chosen_reward,
            "rejected_reward": pair.terms.rejected_reward,
            "reward_margin": pair.terms.reward_margin,
            "preferred": pair.preferred,
        }
        for pair in pairs
    ]


def _write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def run_training(config: TrainingConfig) -> TrainingRunResult:
    """Run the complete DPO workflow for a validated configuration."""

    _ensure_input_file("preference_data_path", config.preference_data_path)
    _ensure_input_file("policy_model_path", config.policy_model_path)
    _ensure_input_file("reference_model_path", config.reference_model_path)

    reference_model = _load_model("reference_model_path", config.reference_model_path)
    policy_model = _load_model("policy_model_path", config.policy_model_path)
    if policy_model.vocab != reference_model.vocab:
        raise invalid_input(
            "policy/reference models",
            "policy and reference models must have identical ordered vocabularies",
        )
    if policy_model.weights.shape != reference_model.weights.shape:
        raise invalid_input(
            "policy/reference models",
            "policy and reference model weight matrices must have identical shapes",
        )

    try:
        samples = load_preferences(config.preference_data_path, policy_model)
    except ValueError as exc:
        raise invalid_input("preference_data_path", str(exc)) from None
    train_samples, holdout_samples = split_preferences(
        samples, config.seed, config.holdout_ratio
    )

    try:
        config.output_dir.mkdir(parents=True, exist_ok=True)
        config.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        config.report_path.parent.mkdir(parents=True, exist_ok=True)
        config.training_records_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BusinessError("E2002", 202, f"cannot create output directory: {exc}") from None

    initial_policy = policy_model.copy()
    reference_checksum_before = reference_model.checksum()
    policy_checksum_before = policy_model.checksum()

    pre_train_pairs = evaluate_preferences(
        initial_policy, reference_model, train_samples, config.temperature
    )
    pre_holdout_pairs = evaluate_preferences(
        initial_policy, reference_model, holdout_samples, config.temperature
    )

    initial_checkpoint_path = (config.output_dir / "checkpoint_initial.npz").resolve()
    last_valid_checkpoint_path = (config.output_dir / "checkpoint_last_valid.npz").resolve()
    save_checkpoint(
        initial_checkpoint_path,
        initial_policy,
        epochs=config.epochs,
        completed_epochs=0,
        learning_rate=config.learning_rate,
        temperature=config.temperature,
        seed=config.seed,
        status="initial",
    )
    save_checkpoint(
        last_valid_checkpoint_path,
        policy_model,
        epochs=config.epochs,
        completed_epochs=0,
        learning_rate=config.learning_rate,
        temperature=config.temperature,
        seed=config.seed,
        status="last_valid",
    )

    epoch_history: list[dict[str, Any]] = []
    completed_epochs = 0
    last_valid_weights = policy_model.weights.copy()
    termination_stage: str | None = None
    termination_message: str | None = None
    rng = np.random.default_rng(config.seed)

    try:
        with config.training_records_path.open("w", encoding="utf-8") as records_file:
            for epoch in range(1, config.epochs + 1):
                order = np.arange(len(train_samples), dtype=np.int64)
                rng.shuffle(order)
                epoch_pair_losses: list[float] = []
                epoch_reward_margins: list[float] = []
                epoch_batch_grad_norms: list[float] = []
                batch_count = 0

                for batch_start in range(0, len(order), config.batch_size):
                    batch_index = batch_start // config.batch_size
                    batch_indexes = order[batch_start : batch_start + config.batch_size]
                    batch_gradient = np.zeros_like(policy_model.weights)
                    batch_losses: list[float] = []
                    batch_reward_margins: list[float] = []

                    for position, raw_index in enumerate(batch_indexes):
                        sample = train_samples[int(raw_index)]
                        policy_chosen = policy_model.sequence_logprob(sample.chosen_tokens)
                        policy_rejected = policy_model.sequence_logprob(sample.rejected_tokens)
                        reference_chosen = reference_model.sequence_logprob(sample.chosen_tokens)
                        reference_rejected = reference_model.sequence_logprob(
                            sample.rejected_tokens
                        )
                        try:
                            terms = compute_dpo_terms(
                                policy_chosen,
                                policy_rejected,
                                reference_chosen,
                                reference_rejected,
                                config.temperature,
                            )
                        except ValueError as exc:
                            _write_json_line(
                                records_file,
                                {
                                    "record_type": "training_failure",
                                    "stage": "dpo_terms",
                                    "epoch": epoch,
                                    "batch_index": batch_index,
                                    "sample_id": sample.sample_id,
                                    "policy_chosen_logp": _finite_or_text(policy_chosen),
                                    "policy_rejected_logp": _finite_or_text(policy_rejected),
                                    "reference_chosen_logp": _finite_or_text(reference_chosen),
                                    "reference_rejected_logp": _finite_or_text(reference_rejected),
                                    "message": str(exc),
                                },
                            )
                            raise _NumericalTermination(str(exc), "dpo_terms") from None
                        if not _terms_are_finite(terms):
                            _write_json_line(
                                records_file,
                                {
                                    "record_type": "training_failure",
                                    "stage": "dpo_terms",
                                    "epoch": epoch,
                                    "batch_index": batch_index,
                                    "sample_id": sample.sample_id,
                                    "policy_chosen_logp": _finite_or_text(policy_chosen),
                                    "policy_rejected_logp": _finite_or_text(policy_rejected),
                                    "reference_chosen_logp": _finite_or_text(reference_chosen),
                                    "reference_rejected_logp": _finite_or_text(reference_rejected),
                                    "message": "non-finite value detected while computing DPO terms",
                                },
                            )
                            raise _NumericalTermination(
                                "non-finite DPO loss term", "dpo_terms"
                            )
                        _write_json_line(
                            records_file,
                            _pair_training_record(
                                epoch=epoch,
                                batch_index=batch_index,
                                sample_index=position,
                                sample=sample,
                                terms=terms,
                            ),
                        )
                        pair_gradient = dpo_gradient_for_pair(
                            policy_model, sample, terms, config.temperature
                        )
                        if not np.all(np.isfinite(pair_gradient)):
                            _write_json_line(
                                records_file,
                                {
                                    "record_type": "training_failure",
                                    "stage": "gradient",
                                    "epoch": epoch,
                                    "batch_index": batch_index,
                                    "sample_id": sample.sample_id,
                                    "message": "non-finite policy gradient detected",
                                },
                            )
                            raise _NumericalTermination(
                                "non-finite policy gradient", "gradient"
                            )
                        batch_gradient += pair_gradient
                        batch_losses.append(terms.loss)
                        batch_reward_margins.append(terms.reward_margin)
                        epoch_pair_losses.append(terms.loss)
                        epoch_reward_margins.append(terms.reward_margin)

                    batch_gradient /= float(len(batch_indexes))
                    gradient_norm = _norm_without_warning(batch_gradient)
                    if not math.isfinite(gradient_norm):
                        _write_json_line(
                            records_file,
                            {
                                "record_type": "training_failure",
                                "stage": "gradient_norm",
                                "epoch": epoch,
                                "batch_index": batch_index,
                                "message": "non-finite batch gradient norm detected",
                            },
                        )
                        raise _NumericalTermination(
                            "non-finite batch gradient norm", "gradient_norm"
                        )

                    with np.errstate(over="ignore", invalid="ignore"):
                        policy_model.weights -= config.learning_rate * batch_gradient
                    if not np.all(np.isfinite(policy_model.weights)):
                        _write_json_line(
                            records_file,
                            {
                                "record_type": "training_failure",
                                "stage": "policy_update",
                                "epoch": epoch,
                                "batch_index": batch_index,
                                "message": "policy parameters became non-finite after update",
                            },
                        )
                        raise _NumericalTermination(
                            "policy parameters became non-finite after update",
                            "policy_update",
                        )

                    average_batch_loss = float(np.mean(np.asarray(batch_losses)))
                    average_batch_margin = float(
                        np.mean(np.asarray(batch_reward_margins))
                    )
                    if not math.isfinite(average_batch_loss):
                        _write_json_line(
                            records_file,
                            {
                                "record_type": "training_failure",
                                "stage": "batch_average_loss",
                                "epoch": epoch,
                                "batch_index": batch_index,
                                "message": _finite_or_text(average_batch_loss),
                            },
                        )
                        raise _NumericalTermination(
                            "non-finite batch average loss", "batch_average_loss"
                        )
                    if not math.isfinite(average_batch_margin):
                        _write_json_line(
                            records_file,
                            {
                                "record_type": "training_failure",
                                "stage": "batch_average_reward_margin",
                                "epoch": epoch,
                                "batch_index": batch_index,
                                "message": _finite_or_text(average_batch_margin),
                            },
                        )
                        raise _NumericalTermination(
                            "non-finite batch average reward margin",
                            "batch_average_reward_margin",
                        )
                    epoch_batch_grad_norms.append(gradient_norm)
                    batch_count += 1
                    _write_json_line(
                        records_file,
                        {
                            "record_type": "batch",
                            "split": "train",
                            "epoch": epoch,
                            "batch_index": batch_index,
                            "batch_size": int(len(batch_indexes)),
                            "average_loss": average_batch_loss,
                            "average_reward_margin": average_batch_margin,
                            "gradient_norm": gradient_norm,
                            "learning_rate": config.learning_rate,
                        },
                    )

                average_epoch_loss = float(np.mean(np.asarray(epoch_pair_losses)))
                average_epoch_margin = float(
                    np.mean(np.asarray(epoch_reward_margins))
                )
                if not math.isfinite(average_epoch_loss):
                    _write_json_line(
                        records_file,
                        {
                            "record_type": "training_failure",
                            "stage": "epoch_average_loss",
                            "epoch": epoch,
                            "average_loss": _finite_or_text(average_epoch_loss),
                            "message": "epoch average loss is non-finite; training stopped",
                        },
                    )
                    raise _NumericalTermination(
                        "epoch average loss is non-finite", "epoch_average_loss"
                    )
                if not math.isfinite(average_epoch_margin):
                    _write_json_line(
                        records_file,
                        {
                            "record_type": "training_failure",
                            "stage": "epoch_average_reward_margin",
                            "epoch": epoch,
                            "average_reward_margin": _finite_or_text(
                                average_epoch_margin
                            ),
                            "message": "epoch average reward margin is non-finite",
                        },
                    )
                    raise _NumericalTermination(
                        "epoch average reward margin is non-finite",
                        "epoch_average_reward_margin",
                    )
                if not epoch_batch_grad_norms:
                    raise _NumericalTermination("no batches were processed", "empty_epoch")

                gradient_norm_mean = float(np.mean(np.asarray(epoch_batch_grad_norms)))
                gradient_norm_max = float(np.max(np.asarray(epoch_batch_grad_norms)))
                if not (
                    math.isfinite(gradient_norm_mean) and math.isfinite(gradient_norm_max)
                ):
                    raise _NumericalTermination(
                        "epoch gradient norm is non-finite", "epoch_gradient_norm"
                    )
                weight_norm = _norm_without_warning(policy_model.weights)
                if not math.isfinite(weight_norm):
                    _write_json_line(
                        records_file,
                        {
                            "record_type": "training_failure",
                            "stage": "weight_norm",
                            "epoch": epoch,
                            "message": "non-finite policy weight norm detected",
                        },
                    )
                    raise _NumericalTermination(
                        "non-finite policy weight norm", "weight_norm"
                    )
                epoch_record = {
                    "record_type": "epoch",
                    "split": "train",
                    "epoch": epoch,
                    "epochs_configured": config.epochs,
                    "completed_epochs": epoch,
                    "num_pairs": int(len(epoch_pair_losses)),
                    "num_batches": int(batch_count),
                    "average_loss": average_epoch_loss,
                    "average_reward_margin": average_epoch_margin,
                    "min_reward_margin": float(np.min(np.asarray(epoch_reward_margins))),
                    "max_reward_margin": float(np.max(np.asarray(epoch_reward_margins))),
                    "gradient_norm": gradient_norm_mean,
                    "gradient_norm_max": gradient_norm_max,
                    "weight_norm": weight_norm,
                    "learning_rate": config.learning_rate,
                }
                _write_json_line(records_file, epoch_record)
                epoch_history.append(epoch_record)
                completed_epochs = epoch
                last_valid_weights = policy_model.weights.copy()
                save_checkpoint(
                    last_valid_checkpoint_path,
                    policy_model,
                    epochs=config.epochs,
                    completed_epochs=completed_epochs,
                    learning_rate=config.learning_rate,
                    temperature=config.temperature,
                    seed=config.seed,
                    status="last_valid",
                )
    except _NumericalTermination as exc:
        termination_stage = exc.stage
        termination_message = exc.message
        policy_model.weights = last_valid_weights.copy()

    status = "completed" if termination_stage is None else "terminated_non_finite"
    if termination_stage is None and completed_epochs != config.epochs:
        status = "terminated_incomplete"
        termination_stage = "incomplete"
        termination_message = "training ended before all configured epochs completed"

    reference_checksum_after = reference_model.checksum()
    reference_frozen = reference_checksum_after == reference_checksum_before

    post_train_pairs = evaluate_preferences(
        policy_model, reference_model, train_samples, config.temperature
    )
    post_holdout_pairs = evaluate_preferences(
        policy_model, reference_model, holdout_samples, config.temperature
    )

    train_statistics = _split_statistics(pre_train_pairs, post_train_pairs)
    holdout_statistics = _split_statistics(pre_holdout_pairs, post_holdout_pairs)
    holdout_accuracy = holdout_statistics["post_alignment_accuracy"]
    alignment_insufficient = bool(holdout_accuracy < config.accuracy_threshold)
    accuracy_minus_threshold = float(holdout_accuracy - config.accuracy_threshold)

    all_post_pairs = list(post_train_pairs) + list(post_holdout_pairs)
    all_margin_summary = reward_margin_summary(margin_values(all_post_pairs))

    reference_records = [
        pair.as_record() for pair in post_train_pairs
    ] + [pair.as_record() for pair in post_holdout_pairs]
    try:
        reference_validation = check_pairs(
            reference_records, config.temperature, config.numerical_tolerance
        )
    except (KeyError, TypeError, ValueError) as exc:
        reference_validation = {
            "numerically_consistent": False,
            "mismatched_sample_ids": ["<reference-check-error>"],
            "error": str(exc),
        }

    policy_checksum_after = policy_model.checksum()
    if alignment_insufficient:
        holdout_statistics["alignment_insufficient"] = True
        holdout_statistics["accuracy_minus_threshold"] = accuracy_minus_threshold
        holdout_statistics["threshold_minus_accuracy"] = (
            config.accuracy_threshold - holdout_accuracy
        )
    else:
        holdout_statistics["alignment_insufficient"] = False
        holdout_statistics["accuracy_minus_threshold"] = accuracy_minus_threshold
        holdout_statistics["threshold_minus_accuracy"] = (
            config.accuracy_threshold - holdout_accuracy
        )
    holdout_statistics["policy_reward_margins"] = _holdout_reward_margins(
        post_holdout_pairs
    )

    extra_checkpoint_metadata = {
        "holdout_accuracy": float(holdout_accuracy),
        "alignment_threshold": float(config.accuracy_threshold),
        "alignment_insufficient": int(alignment_insufficient),
        "final_training_average_loss": (
            float(epoch_history[-1]["average_loss"]) if epoch_history else None
        ),
    }
    checkpoint_status = status
    if termination_stage is not None:
        checkpoint_status = f"{status}:{termination_stage}"
    final_checkpoint_path = save_checkpoint(
        config.checkpoint_path,
        policy_model,
        epochs=config.epochs,
        completed_epochs=completed_epochs,
        learning_rate=config.learning_rate,
        temperature=config.temperature,
        seed=config.seed,
        status=checkpoint_status,
        extra_metadata=extra_checkpoint_metadata,
    )
    try:
        reloaded_model, reloaded_metadata = load_checkpoint(final_checkpoint_path)
        checkpoint_reload_verified = reloaded_model.checksum() == policy_checksum_after
    except ValueError as exc:
        reloaded_metadata = {"error": str(exc)}
        checkpoint_reload_verified = False

    error_message = termination_message if termination_stage is not None else None
    business_error = None
    if termination_stage is not None:
        business_error = {
            "code": "E2001",
            "exit_code": 201,
            "message": termination_message,
            "stage": termination_stage,
        }

    report: dict[str, Any] = {
        "schema_version": 1,
        "status": status,
        "business_error": business_error,
        "config": config.as_public_dict(),
        "dataset": {
            "total_pairs": len(samples),
            "seed": config.seed,
            "holdout_ratio": config.holdout_ratio,
            "train_samples": len(train_samples),
            "holdout_samples": len(holdout_samples),
            "train_sample_ids": [sample.sample_id for sample in train_samples],
            "holdout_sample_ids": [sample.sample_id for sample in holdout_samples],
        },
        "model": {
            "type": "bigram",
            "vocab_size": policy_model.vocab_size,
            "vocabulary": list(policy_model.vocab),
            "policy_checksum_before": policy_checksum_before,
            "policy_checksum_after": policy_checksum_after,
            "reference_checksum_before": reference_checksum_before,
            "reference_checksum_after": reference_checksum_after,
            "reference_frozen": reference_frozen,
        },
        "training": {
            "epochs_configured": config.epochs,
            "epochs_completed": completed_epochs,
            "learning_rate": config.learning_rate,
            "batch_size": config.batch_size,
            "temperature": config.temperature,
            "seed": config.seed,
            "records_path": str(config.training_records_path),
            "epoch_history": epoch_history,
            "average_loss_history": [
                float(epoch["average_loss"]) for epoch in epoch_history
            ],
            "gradient_norm_history": [
                float(epoch["gradient_norm"]) for epoch in epoch_history
            ],
            "average_reward_margin_history": [
                float(epoch["average_reward_margin"]) for epoch in epoch_history
            ],
            "terminated": termination_stage is not None,
            "termination_stage": termination_stage,
            "termination_message": termination_message,
        },
        "alignment": {
            "temperature": config.temperature,
            "accuracy_threshold": config.accuracy_threshold,
            "holdout_accuracy_before": holdout_statistics["pre_alignment_accuracy"],
            "holdout_accuracy_after": holdout_accuracy,
            "holdout_accuracy_improvement": holdout_statistics["accuracy_improvement"],
            "accuracy_minus_threshold": accuracy_minus_threshold,
            "threshold_minus_accuracy": -accuracy_minus_threshold,
            "alignment_insufficient": alignment_insufficient,
            "reward_interval_summary": all_margin_summary,
            "reward_margin_summary": all_margin_summary,
            "split_statistics": {
                "train": train_statistics,
                "holdout": holdout_statistics,
            },
        },
        "reference_check": reference_validation,
        "checkpoint": {
            "path": str(final_checkpoint_path),
            "last_valid_path": str(last_valid_checkpoint_path),
            "initial_path": str(initial_checkpoint_path),
            "reload_verified": checkpoint_reload_verified,
            "metadata": reloaded_metadata,
            "saved_despite_insufficient_alignment": True,
        },
    }
    _write_report(config.report_path, report)

    exit_code = 0
    if termination_stage is not None:
        exit_code = 201

    return TrainingRunResult(
        status=status,
        exit_code=exit_code,
        report_path=config.report_path,
        checkpoint_path=final_checkpoint_path,
        report=report,
        error_message=error_message,
    )
