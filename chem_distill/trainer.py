"""Deterministic single-process training and evaluation."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .data import DatasetBundle
from .losses import (
    distillation_loss,
    soft_target_entropy,
)
from .model import StudentModel, tokenize_instructions


TASKS = ("phenomenon", "procedure")


def _safe_float(value: float) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise FloatingPointError(f"training produced a non-finite metric: {result}")
    return result


@dataclass
class PreparedSplit:
    tokens: np.ndarray
    labels: np.ndarray
    soft_labels: np.ndarray
    task_names: np.ndarray
    sample_ids: list[str]

    def __len__(self) -> int:
        return int(self.tokens.shape[0])

    def indices_for(self, tasks: Sequence[str]) -> np.ndarray:
        return np.flatnonzero(np.isin(self.task_names, list(tasks)))

    def subset(self, indices: np.ndarray) -> "PreparedSplit":
        return PreparedSplit(
            tokens=self.tokens[indices],
            labels=self.labels[indices],
            soft_labels=self.soft_labels[indices],
            task_names=self.task_names[indices],
            sample_ids=[self.sample_ids[int(index)] for index in indices],
        )

    def task_indices(self, task: str) -> np.ndarray:
        return np.flatnonzero(self.task_names == task)

    def order_sha256(self, indices: np.ndarray | None = None) -> str:
        order = range(len(self)) if indices is None else indices
        digest = hashlib.sha256()
        for index in order:
            digest.update(str(self.sample_ids[int(index)]).encode("utf-8"))
            digest.update(b"\n")
        return digest.hexdigest()


def prepare_split(bundle: DatasetBundle, split: str) -> PreparedSplit:
    if split not in ("train", "heldout"):
        raise ValueError("split must be 'train' or 'heldout'")
    source = bundle.train if split == "train" else bundle.heldout
    tokens_parts: list[np.ndarray] = []
    labels_parts: list[np.ndarray] = []
    soft_parts: list[np.ndarray] = []
    task_parts: list[np.ndarray] = []
    sample_ids: list[str] = []
    width = max(
        int(bundle.tasks[task]["num_classes"]) for task in TASKS if source[task]
    )
    for task in TASKS:
        samples = source[task]
        if not samples:
            continue
        tokens_parts.append(
            tokenize_instructions(
                [sample["instruction"] for sample in samples],
                bundle.vocabulary,
                bundle.max_len,
            )
        )
        labels_parts.append(
            np.asarray([int(sample["hard_label"]) for sample in samples], dtype=np.int64)
        )
        task_soft = np.asarray(
            [sample["teacher_soft_label"] for sample in samples], dtype=np.float64
        )
        padded_soft = np.zeros((len(samples), width), dtype=np.float64)
        padded_soft[:, : task_soft.shape[1]] = task_soft
        soft_parts.append(padded_soft)
        task_parts.append(np.full(len(samples), task, dtype=object))
        sample_ids.extend(str(sample["sample_id"]) for sample in samples)

    if not tokens_parts:
        raise ValueError(f"{split} split contains no samples")
    return PreparedSplit(
        tokens=np.concatenate(tokens_parts, axis=0),
        labels=np.concatenate(labels_parts, axis=0),
        soft_labels=np.concatenate(soft_parts, axis=0),
        task_names=np.concatenate(task_parts, axis=0),
        sample_ids=sample_ids,
    )


@dataclass
class TrainingConfig:
    temperature: float = 2.0
    phenomenon_weight: float = 1.0
    procedure_weight: float = 1.0
    soft_weight: float = 1.0
    epochs: int = 100
    batch_size: int = 24
    learning_rate: float = 0.005
    max_grad_norm: float = 5.0
    seed: int = 20261207
    checkpoint_interval: int = 10
    embedding_dim: int = 16
    hidden_dim: int = 16
    active_tasks: tuple[str, ...] = TASKS
    evaluation_every_epoch: bool = True

    def validate(self) -> None:
        if not np.isfinite(self.temperature) or self.temperature <= 0.0:
            raise ValueError("temperature must be finite and positive")
        if not np.isfinite(self.soft_weight) or self.soft_weight < 0.0:
            raise ValueError("soft_weight must be finite and non-negative")
        if self.epochs <= 0 or self.batch_size <= 0:
            raise ValueError("epochs and batch_size must be positive")
        if not np.isfinite(self.learning_rate) or self.learning_rate <= 0.0:
            raise ValueError("learning_rate must be finite and positive")
        if self.checkpoint_interval <= 0:
            raise ValueError("checkpoint_interval must be positive")
        if not self.active_tasks:
            raise ValueError("at least one active task is required")
        if any(task not in TASKS for task in self.active_tasks):
            raise ValueError(f"active_tasks must be among {TASKS}")
        if len(set(self.active_tasks)) != len(self.active_tasks):
            raise ValueError("active_tasks must not contain duplicates")
        for task in TASKS:
            weight = self.task_weight(task)
            if not np.isfinite(weight) or weight < 0.0:
                raise ValueError(f"{task} task weight must be finite and non-negative")
        if all(self.task_weight(task) == 0.0 for task in self.active_tasks):
            raise ValueError("at least one active task weight must be positive")

    def task_weight(self, task: str) -> float:
        if task == "phenomenon":
            return float(self.phenomenon_weight)
        if task == "procedure":
            return float(self.procedure_weight)
        raise ValueError(f"unknown task {task!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "temperature": float(self.temperature),
            "phenomenon_weight": float(self.phenomenon_weight),
            "procedure_weight": float(self.procedure_weight),
            "soft_weight": float(self.soft_weight),
            "epochs": int(self.epochs),
            "batch_size": int(self.batch_size),
            "learning_rate": float(self.learning_rate),
            "max_grad_norm": float(self.max_grad_norm),
            "seed": int(self.seed),
            "checkpoint_interval": int(self.checkpoint_interval),
            "embedding_dim": int(self.embedding_dim),
            "hidden_dim": int(self.hidden_dim),
            "active_tasks": list(self.active_tasks),
            "evaluation_every_epoch": bool(self.evaluation_every_epoch),
        }


class AdamOptimizer:
    """Small deterministic Adam optimizer with global-norm clipping."""

    def __init__(
        self,
        params: Mapping[str, np.ndarray],
        learning_rate: float,
        *,
        beta1: float = 0.9,
        beta2: float = 0.999,
        epsilon: float = 1.0e-8,
    ):
        self.learning_rate = float(learning_rate)
        self.beta1 = float(beta1)
        self.beta2 = float(beta2)
        self.epsilon = float(epsilon)
        self.step_count = 0
        self.first_moment = {name: np.zeros_like(value) for name, value in params.items()}
        self.second_moment = {name: np.zeros_like(value) for name, value in params.items()}

    def step(
        self,
        params: Mapping[str, np.ndarray],
        grads: Mapping[str, np.ndarray],
        max_grad_norm: float,
    ) -> dict[str, float]:
        squared_norm = 0.0
        for name in params:
            gradient = np.asarray(grads[name], dtype=np.float64)
            if not np.all(np.isfinite(gradient)):
                raise FloatingPointError(f"non-finite gradient in {name}")
            squared_norm += float(np.sum(gradient * gradient))
        raw_norm = math.sqrt(max(squared_norm, 0.0))
        clip_scale = 1.0
        if max_grad_norm > 0.0 and raw_norm > max_grad_norm:
            clip_scale = float(max_grad_norm) / raw_norm

        self.step_count += 1
        correction1 = 1.0 - self.beta1**self.step_count
        correction2 = 1.0 - self.beta2**self.step_count
        for name, parameter in params.items():
            gradient = np.asarray(grads[name], dtype=np.float64) * clip_scale
            self.first_moment[name] = (
                self.beta1 * self.first_moment[name] + (1.0 - self.beta1) * gradient
            )
            self.second_moment[name] = (
                self.beta2 * self.second_moment[name]
                + (1.0 - self.beta2) * gradient * gradient
            )
            first_hat = self.first_moment[name] / correction1
            second_hat = self.second_moment[name] / correction2
            parameter -= self.learning_rate * first_hat / (
                np.sqrt(second_hat) + self.epsilon
            )
        return {
            "raw_grad_norm": raw_norm,
            "clip_scale": clip_scale,
            "clipped_grad_norm": raw_norm * clip_scale,
        }

    def state_arrays(self, *, prefix: str = "adam_") -> dict[str, np.ndarray]:
        state = {f"{prefix}step_count": np.asarray(self.step_count, dtype=np.int64)}
        state.update(
            {
                f"{prefix}first_{name}": value.copy()
                for name, value in self.first_moment.items()
            }
        )
        state.update(
            {
                f"{prefix}second_{name}": value.copy()
                for name, value in self.second_moment.items()
            }
        )
        return state

    def load_state_arrays(
        self,
        arrays: Mapping[str, np.ndarray],
        params: Mapping[str, np.ndarray],
        *,
        prefix: str = "adam_",
    ) -> None:
        key = f"{prefix}step_count"
        if key not in arrays:
            raise ValueError(f"checkpoint is missing optimizer state {key!r}")
        self.step_count = int(np.asarray(arrays[key]).item())
        for name in params:
            first_key = f"{prefix}first_{name}"
            second_key = f"{prefix}second_{name}"
            if first_key not in arrays or second_key not in arrays:
                raise ValueError(f"checkpoint is missing optimizer state for {name!r}")
            self.first_moment[name] = np.asarray(arrays[first_key], dtype=np.float64).copy()
            self.second_moment[name] = np.asarray(arrays[second_key], dtype=np.float64).copy()


def _epoch_indices(size: int, seed: int, epoch: int) -> np.ndarray:
    rng = np.random.default_rng(np.random.SeedSequence([int(seed), int(epoch), 17]))
    return rng.permutation(size)


def _gradient_norm(grads: Mapping[str, np.ndarray]) -> float:
    total = 0.0
    for gradient in grads.values():
        total += float(np.sum(np.asarray(gradient, dtype=np.float64) ** 2))
    return math.sqrt(max(total, 0.0))


def evaluate_model(
    model: StudentModel,
    split: PreparedSplit,
    *,
    tasks: Sequence[str] = TASKS,
    batch_size: int = 128,
    class_names: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Held-out accuracy, confusion matrix, and CE per task."""
    results: dict[str, dict[str, Any]] = {}
    for task in tasks:
        indices = split.task_indices(task)
        if indices.size == 0:
            continue
        num_classes = model.num_classes[task]
        predictions = np.empty(indices.size, dtype=np.int64)
        hard_losses = np.empty(indices.size, dtype=np.float64)
        for start in range(0, indices.size, max(1, batch_size)):
            batch_indices = indices[start : start + max(1, batch_size)]
            tokens = split.tokens[batch_indices]
            labels = split.labels[batch_indices]
            logits, _ = model.forward(tokens)
            task_logits = logits[task]
            predictions[start : start + batch_indices.size] = np.argmax(task_logits, axis=1)
            shifted = task_logits - np.max(task_logits, axis=1, keepdims=True)
            log_probabilities = shifted - np.log(
                np.sum(np.exp(shifted), axis=1, keepdims=True)
            )
            hard_losses[start : start + batch_indices.size] = -log_probabilities[
                np.arange(batch_indices.size), labels
            ]
        correct = predictions == split.labels[indices]
        confusion = np.zeros((num_classes, num_classes), dtype=np.int64)
        for true_label, prediction in zip(split.labels[indices], predictions):
            confusion[int(true_label), int(prediction)] += 1
        per_class_accuracy: dict[str, float | None] = {}
        names = (
            list(class_names[task])
            if class_names is not None and task in class_names
            else [str(index) for index in range(num_classes)]
        )
        for class_index, class_name in enumerate(names):
            mask = split.labels[indices] == class_index
            per_class_accuracy[class_name] = (
                float(np.mean(predictions[mask] == class_index)) if np.any(mask) else None
            )
        results[task] = {
            "accuracy": _safe_float(np.mean(correct)),
            "correct": int(np.sum(correct)),
            "sample_count": int(indices.size),
            "hard_loss": _safe_float(np.mean(hard_losses)),
            "per_class_accuracy": per_class_accuracy,
            "confusion_matrix": confusion.tolist(),
            "confusion_matrix_order": "rows=true_class, columns=prediction",
        }
    return results


@dataclass
class TrainingResult:
    model: StudentModel
    optimizer: AdamOptimizer
    config: TrainingConfig
    history: list[dict[str, Any]]
    initial_accuracy: dict[str, float]
    final_accuracy: dict[str, float]
    final_evaluation: dict[str, dict[str, Any]]
    best_accuracy: dict[str, float]
    best_epoch: dict[str, int]
    best_params: dict[str, dict[str, np.ndarray]]
    target_entropy: dict[str, float]
    final_parameter_checksum: str
    optimizer_state: dict[str, np.ndarray]
    first_epoch: int
    last_epoch: int
    resumed: bool = False

    def summary(self) -> dict[str, Any]:
        return {
            "config": self.config.as_dict(),
            "initial_accuracy": self.initial_accuracy,
            "final_accuracy": self.final_accuracy,
            "best_accuracy": self.best_accuracy,
            "best_epoch": self.best_epoch,
            "target_entropy": self.target_entropy,
            "final_parameter_checksum": self.final_parameter_checksum,
            "first_epoch": self.first_epoch,
            "last_epoch": self.last_epoch,
            "resumed": self.resumed,
            "history_epoch_count": len(self.history),
        }


CheckpointCallback = Callable[
    [int, StudentModel, AdamOptimizer, dict[str, Any]], None
]


def _copy_param_state(params: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {name: value.copy() for name, value in params.items()}


def train_model(
    bundle: DatasetBundle,
    config: TrainingConfig,
    *,
    model: StudentModel | None = None,
    optimizer: AdamOptimizer | None = None,
    checkpoint_callback: CheckpointCallback | None = None,
    start_epoch: int = 1,
) -> TrainingResult:
    """Train one model on a fixed seeded data order and return full trace."""
    config.validate()
    if start_epoch < 1 or start_epoch > config.epochs:
        raise ValueError("start_epoch must lie in [1, config.epochs]")
    train_split = prepare_split(bundle, "train")
    heldout_split = prepare_split(bundle, "heldout")

    if len(config.active_tasks) == 1:
        active_indices = train_split.indices_for(config.active_tasks)
        if active_indices.size == 0:
            raise ValueError(f"no training samples for active task {config.active_tasks[0]!r}")
        train_split = train_split.subset(active_indices)

    num_classes = {task: bundle.tasks[task]["num_classes"] for task in TASKS}
    if model is None:
        model = StudentModel(
            len(bundle.vocabulary),
            num_classes,
            max_len=bundle.max_len,
            embedding_dim=config.embedding_dim,
            hidden_dim=config.hidden_dim,
            seed=config.seed,
        )
    if optimizer is None:
        optimizer = AdamOptimizer(model.params, config.learning_rate)
    if start_epoch != 1 and train_split.tokens.shape[0] == 0:
        raise ValueError("cannot resume without training samples")

    target_entropy: dict[str, float] = {}
    for task in config.active_tasks:
        indices = train_split.task_indices(task)
        if indices.size:
            target_entropy[task] = _safe_float(
                soft_target_entropy(
                    train_split.soft_labels[indices][
                        :, : model.num_classes[task]
                    ],
                    config.temperature,
                )
            )

    initial_eval = evaluate_model(model, heldout_split, tasks=config.active_tasks)
    initial_accuracy = {
        task: float(initial_eval[task]["accuracy"])
        for task in config.active_tasks
        if task in initial_eval
    }
    best_accuracy = dict(initial_accuracy)
    best_epoch = {task: 0 for task in initial_accuracy}
    best_params = {
        task: _copy_param_state(model.params) for task in config.active_tasks
    }

    history: list[dict[str, Any]] = []
    final_eval = initial_eval
    for epoch in range(start_epoch, config.epochs + 1):
        order = _epoch_indices(len(train_split), config.seed, epoch)
        task_stats: dict[str, dict[str, float]] = {
            task: {
                "hard_loss_sum": 0.0,
                "soft_loss_sum": 0.0,
                "kl_sum": 0.0,
                "loss_sum": 0.0,
                "weighted_loss_sum": 0.0,
                "grad_norm_sum": 0.0,
                "batch_count": 0.0,
                "correct": 0.0,
                "samples": 0.0,
            }
            for task in config.active_tasks
        }
        epoch_total_loss = 0.0
        epoch_total_steps = 0
        epoch_raw_grad_norms: list[float] = []

        for start in range(0, len(order), config.batch_size):
            batch_indices = order[start : start + config.batch_size]
            if batch_indices.size == 0:
                continue
            tokens = train_split.tokens[batch_indices]
            logits, cache = model.forward(tokens)
            task_head_gradients: dict[str, np.ndarray] = {}
            total_loss = 0.0
            for task in config.active_tasks:
                local_positions = np.flatnonzero(train_split.task_names[batch_indices] == task)
                if local_positions.size == 0:
                    continue
                task_logits = logits[task][local_positions]
                task_labels = train_split.labels[batch_indices[local_positions]]
                task_soft = train_split.soft_labels[batch_indices[local_positions]][
                    :, : model.num_classes[task]
                ]
                loss_parts = distillation_loss(
                    task_logits,
                    task_labels,
                    task_soft,
                    config.temperature,
                    soft_weight=config.soft_weight,
                )
                task_weight = config.task_weight(task)
                sample_share = float(local_positions.size / batch_indices.size)
                weighted_loss = task_weight * float(loss_parts["loss"])
                logit_gradient = np.zeros_like(logits[task])
                logit_gradient[local_positions] = task_weight * np.asarray(
                    loss_parts["gradient"], dtype=np.float64
                )
                task_head_gradients[task] = logit_gradient
                total_loss += weighted_loss

                predictions = np.argmax(task_logits, axis=1)
                correct = int(np.sum(predictions == task_labels))
                count = int(local_positions.size)
                stats = task_stats[task]
                stats["hard_loss_sum"] += float(loss_parts["hard_loss"]) * count
                stats["soft_loss_sum"] += float(loss_parts["soft_loss"]) * count
                stats["kl_sum"] += float(loss_parts["kl"]) * count
                stats["loss_sum"] += float(loss_parts["loss"]) * count
                stats["weighted_loss_sum"] += weighted_loss * count
                stats["correct"] += correct
                stats["samples"] += count

            task_gradients = {}
            for task in config.active_tasks:
                if task not in task_head_gradients:
                    continue
                task_gradients[task] = model.backward(
                    cache, {task: task_head_gradients[task]}
                )
                task_norm = _gradient_norm(task_gradients[task])
                task_stats[task]["grad_norm_sum"] += task_norm
                task_stats[task]["batch_count"] += 1.0

            total_gradients = {
                name: np.zeros_like(parameter) for name, parameter in model.params.items()
            }
            for task_gradient in task_gradients.values():
                for name in total_gradients:
                    total_gradients[name] += task_gradient[name]
            update_stats = optimizer.step(
                model.params, total_gradients, config.max_grad_norm
            )
            epoch_raw_grad_norms.append(update_stats["raw_grad_norm"])
            epoch_total_loss += total_loss
            epoch_total_steps += 1

        epoch_eval = (
            evaluate_model(
                model,
                heldout_split,
                tasks=config.active_tasks,
                class_names={
                    task: bundle.tasks[task]["label_names"] for task in config.active_tasks
                },
            )
            if config.evaluation_every_epoch
            else None
        )
        if epoch_eval is not None:
            final_eval = epoch_eval
        epoch_tasks: dict[str, dict[str, Any]] = {}
        epoch_total_samples = sum(
            int(task_stats[task]["samples"]) for task in config.active_tasks
        )
        for task in config.active_tasks:
            stats = task_stats[task]
            samples = stats["samples"]
            if samples <= 0:
                epoch_tasks[task] = {
                    "hard_loss": None,
                    "soft_loss": None,
                    "kl": None,
                    "loss": None,
                    "grad_norm": None,
                    "train_accuracy": None,
                    "heldout_accuracy": None,
                    "samples_seen": 0,
                    "steps": 0,
                }
                continue
            heldout_accuracy = None
            if epoch_eval is not None:
                heldout_accuracy = _safe_float(epoch_eval[task]["accuracy"])
                if heldout_accuracy >= best_accuracy[task]:
                    best_accuracy[task] = heldout_accuracy
                    best_epoch[task] = epoch
                    best_params[task] = _copy_param_state(model.params)
            epoch_tasks[task] = {
                "hard_loss": _safe_float(stats["hard_loss_sum"] / samples),
                "soft_loss": _safe_float(stats["soft_loss_sum"] / samples),
                "kl": _safe_float(stats["kl_sum"] / samples),
                "loss": _safe_float(stats["loss_sum"] / samples),
                "grad_norm": _safe_float(stats["grad_norm_sum"] / stats["batch_count"]),
                "train_accuracy": _safe_float(stats["correct"] / samples),
                "heldout_accuracy": heldout_accuracy,
                "samples_seen": int(samples),
                "steps": int(stats["batch_count"]),
                "target_entropy": target_entropy[task],
                "temperature_scale": float(config.temperature) ** 2,
                "task_weight": config.task_weight(task),
                "sample_share": (
                    _safe_float(stats["samples"] / epoch_total_samples)
                    if epoch_total_samples
                    else 0.0
                ),
                "weighted_loss": _safe_float(stats["weighted_loss_sum"] / samples),
            }

        if not config.evaluation_every_epoch:
            final_eval = evaluate_model(model, heldout_split, tasks=config.active_tasks)
            for task in config.active_tasks:
                epoch_tasks[task]["heldout_accuracy"] = _safe_float(
                    final_eval[task]["accuracy"]
                )

        history_entry = {
            "epoch": int(epoch),
            "order_sha256": train_split.order_sha256(order),
            "steps": int(epoch_total_steps),
            "total_loss": _safe_float(epoch_total_loss / max(epoch_total_steps, 1)),
            "mean_raw_grad_norm": _safe_float(
                float(np.mean(epoch_raw_grad_norms)) if epoch_raw_grad_norms else 0.0
            ),
            "tasks": epoch_tasks,
        }
        history.append(history_entry)
        if checkpoint_callback is not None and (
            epoch % config.checkpoint_interval == 0 or epoch == config.epochs
        ):
            checkpoint_callback(epoch, model, optimizer, history_entry)

    if not config.evaluation_every_epoch:
        final_eval = evaluate_model(model, heldout_split, tasks=config.active_tasks)
    final_accuracy = {
        task: _safe_float(final_eval[task]["accuracy"])
        for task in config.active_tasks
        if task in final_eval
    }
    return TrainingResult(
        model=model,
        optimizer=optimizer,
        config=config,
        history=history,
        initial_accuracy=initial_accuracy,
        final_accuracy=final_accuracy,
        final_evaluation=final_eval,
        best_accuracy=best_accuracy,
        best_epoch=best_epoch,
        best_params=best_params,
        target_entropy=target_entropy,
        final_parameter_checksum=model.parameter_checksum(),
        optimizer_state=optimizer.state_arrays(),
        first_epoch=int(start_epoch),
        last_epoch=int(config.epochs),
        resumed=bool(start_epoch != 1),
    )
