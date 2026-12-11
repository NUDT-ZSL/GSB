"""Model evaluation helpers for the three buoy tasks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Sequence

import numpy as np

from .data import Sample, TASKS, TaskData, encode_text
from .model_np import ModelConfig, TinyBuoyModel, softmax


@dataclass
class TaskPrediction:
    task: str
    sample_ids: list[str]
    pred: np.ndarray
    prob: np.ndarray

    def index(self) -> Dict[str, int]:
        return {sample_id: i for i, sample_id in enumerate(self.sample_ids)}

    def map(self) -> Dict[str, tuple[int, float]]:
        return {
            sample_id: (int(self.pred[i]), float(self.prob[i].max()))
            for i, sample_id in enumerate(self.sample_ids)
        }


def encode_batch(
    samples: Sequence[Sample],
    vocab: Mapping[str, int],
    max_length: int = 128,
) -> tuple[np.ndarray, np.ndarray]:
    ids = []
    masks = []
    for sample in samples:
        token_ids, mask = encode_text(sample.text, vocab, max_length)
        ids.append(token_ids)
        masks.append(mask)
    return np.stack(ids), np.stack(masks)


def predict_all(
    weights: Mapping[str, np.ndarray],
    config: ModelConfig,
    samples: Sequence[Sample],
    vocab: Mapping[str, int],
    max_length: int = 128,
    batch_size: int = 64,
) -> Dict[str, TaskPrediction]:
    model = TinyBuoyModel(config, weights)
    input_ids, attention_mask = encode_batch(samples, vocab, max_length)
    sample_ids = [sample.sample_id for sample in samples]
    logits_by_task: Dict[str, list[np.ndarray]] = {task: [] for task in TASKS}
    for start in range(0, len(sample_ids), batch_size):
        ids = input_ids[start : start + batch_size]
        mask = attention_mask[start : start + batch_size]
        pooled = model.forward_hidden(ids, mask)
        for task in TASKS:
            logits_by_task[task].append(model.logits(pooled, task))
    result: Dict[str, TaskPrediction] = {}
    for task in TASKS:
        logits = np.concatenate(logits_by_task[task], axis=0)
        result[task] = TaskPrediction(
            task=task,
            sample_ids=list(sample_ids),
            pred=np.argmax(logits, axis=-1).astype(np.int64),
            prob=softmax(logits).astype(np.float32),
        )
    return result


def accuracy_for_task(prediction: TaskPrediction, task_data: TaskData) -> dict:
    index = prediction.index()
    correct = 0
    total = 0
    for sample_id, label in zip(task_data.sample_ids, task_data.labels):
        pos = index.get(sample_id)
        if pos is None:
            continue
        total += 1
        correct += int(prediction.pred[pos] == int(label))
    return {
        "accuracy": (correct / total) if total else None,
        "correct": correct,
        "n": total,
    }


def evaluate_tasks(
    predictions: Mapping[str, TaskPrediction],
    task_data: Mapping[str, TaskData],
) -> dict:
    return {
        task: accuracy_for_task(predictions[task], task_data[task])
        for task in TASKS
    }


def raw_single_adapter_weights(
    base: Mapping[str, np.ndarray],
    adapter,
) -> Dict[str, np.ndarray]:
    """Base + one adapter at its exported amplitude (no merge normalisation)."""

    result = {name: np.asarray(value, dtype=np.float32).copy() for name, value in base.items()}
    for module in adapter.target_modules:
        result[module] = (
            result[module].astype(np.float64) + adapter.delta(module).astype(np.float64)
        ).astype(np.float32)
    return result


def tensor_max_abs_diff(
    left: Mapping[str, np.ndarray],
    right: Mapping[str, np.ndarray],
) -> float:
    if set(left) != set(right):
        return float("inf")
    return max(
        float(np.max(np.abs(np.asarray(left[key], dtype=np.float64) - np.asarray(right[key], dtype=np.float64))))
        for key in left
    )


def predictions_equal(
    left: Mapping[str, TaskPrediction],
    right: Mapping[str, TaskPrediction],
) -> bool:
    for task in TASKS:
        if left[task].sample_ids != right[task].sample_ids:
            return False
        if not np.array_equal(left[task].pred, right[task].pred):
            return False
    return True

