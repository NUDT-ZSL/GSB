"""Domain accuracy evaluation and distillation/quantization loss attribution."""

from __future__ import annotations

import numpy as np

from .data import source_boundary_mask, structural_mask
from .model import forward_logits
from .student import LowRankStudent
from .vocab import BOUNDARY_ID, DOMAINS, NON_BOUNDARY_ID, SEGMENT_IDS, TOKEN_TO_ID

# Per-domain valid "boundary-class" predictions at source SP positions.  In
# pinyin, an absorbed boundary is emitted as the contraction marker CTR; in
# science it is emitted as NB; current always keeps SP.
BOUNDARY_CLASS_IDS = {
    "current": (BOUNDARY_ID, NON_BOUNDARY_ID),
    "pinyin": (BOUNDARY_ID, NON_BOUNDARY_ID, TOKEN_TO_ID["CTR"]),
    "science": (BOUNDARY_ID, NON_BOUNDARY_ID),
}


def predictions_from_logits(logits: np.ndarray) -> np.ndarray:
    """Return argmax next-token predictions."""
    return np.argmax(logits, axis=-1)


def _accuracy(mask: np.ndarray, predictions: np.ndarray, labels: np.ndarray) -> float | None:
    if not np.any(mask):
        return None
    return float(np.mean(predictions[mask] == labels[mask]))


def evaluate_predictions(
    domain: str,
    predictions: np.ndarray,
    labels: np.ndarray,
    records: list[dict],
    record_index: np.ndarray,
) -> dict:
    """Compute next-token, segment-symbol and word-boundary accuracy."""
    predictions = np.asarray(predictions)
    labels = np.asarray(labels)
    next_token = float(np.mean(predictions == labels))
    segment_mask = structural_mask(labels, tuple(SEGMENT_IDS[domain]))
    segment_acc = _accuracy(segment_mask, predictions, labels)

    boundary_mask = source_boundary_mask(records, record_index)
    boundary_predictions = predictions[boundary_mask]
    boundary_labels = labels[boundary_mask]
    # A word boundary is correct when the prediction both belongs to the
    # domain's boundary class and matches the rule-generated hard label.
    valid_boundary_ids = np.array(BOUNDARY_CLASS_IDS[domain], dtype=np.int64)
    boundary_correct = np.isin(boundary_predictions, valid_boundary_ids) & (
        boundary_predictions == boundary_labels
    )
    boundary_acc = float(np.mean(boundary_correct)) if boundary_correct.size else None

    return {
        "domain": domain,
        "positions": int(labels.size),
        "next_token_accuracy": next_token,
        "segment_symbol_accuracy": segment_acc,
        "word_boundary_accuracy": boundary_acc,
        "segment_positions": int(np.sum(segment_mask)),
        "boundary_positions": int(np.sum(boundary_mask)),
    }


def evaluate_adapter(domain: str, adapter: dict, base, val_bundle: dict) -> dict:
    """Evaluate one teacher adapter on one domain validation split."""
    contexts = val_bundle["contexts"]
    labels = val_bundle["labels"]
    domain_ids = val_bundle["domain_ids"]
    logits, _ = forward_logits(
        contexts, base, adapter=adapter, domain_ids=domain_ids
    )
    predictions = predictions_from_logits(logits)
    metrics = evaluate_predictions(
        domain,
        predictions,
        labels,
        val_bundle["records"],
        val_bundle["record_index"],
    )
    metrics["model"] = f"teacher:{adapter['adapter_id']}"
    return metrics


def evaluate_student(
    domain: str,
    student: LowRankStudent,
    val_bundle: dict,
    params: dict | None = None,
    model_name: str = "student",
) -> dict:
    """Evaluate a student state (float or dequantized) on one domain."""
    contexts = val_bundle["contexts"]
    labels = val_bundle["labels"]
    logits, _ = student.forward(
        contexts, params=params, domain_ids=val_bundle["domain_ids"]
    )
    predictions = predictions_from_logits(logits)
    metrics = evaluate_predictions(
        domain,
        predictions,
        labels,
        val_bundle["records"],
        val_bundle["record_index"],
    )
    metrics["model"] = model_name
    return metrics


def evaluate_all(adapters: dict, base, student: LowRankStudent,
                 validation: dict, dequant_state: dict) -> dict:
    """Evaluate teachers, float student and dequantized student on one val set."""
    teacher_metrics = {}
    float_student_metrics = {}
    quantized_student_metrics = {}
    for domain in DOMAINS:
        bundle = validation[domain]
        teacher_metrics[domain] = evaluate_adapter(domain, adapters[domain], base, bundle)
        float_student_metrics[domain] = evaluate_student(
            domain, student, bundle, params=None, model_name="student_float"
        )
        quantized_student_metrics[domain] = evaluate_student(
            domain,
            student,
            bundle,
            params=dequant_state,
            model_name="student_quantized_dequantized",
        )
    return {
        "teachers": teacher_metrics,
        "student_float": float_student_metrics,
        "student_quantized": quantized_student_metrics,
    }


def _loss(student_value: float | None, teacher_value: float | None) -> float | None:
    if student_value is None or teacher_value is None:
        return None
    return float(max(0.0, teacher_value - student_value))


def accuracy_loss_table(evaluation: dict) -> dict:
    """Attribute total, quantization-only and distillation-ensemble-only loss."""
    table = {}
    metric_names = (
        "next_token_accuracy",
        "segment_symbol_accuracy",
        "word_boundary_accuracy",
    )
    for domain in DOMAINS:
        teacher = evaluation["teachers"][domain]
        float_student = evaluation["student_float"][domain]
        quant_student = evaluation["student_quantized"][domain]
        rows = {}
        for metric in metric_names:
            teacher_value = teacher[metric]
            float_value = float_student[metric]
            quant_value = quant_student[metric]
            total_loss = _loss(quant_value, teacher_value)
            distillation_loss = _loss(float_value, teacher_value)
            quantization_loss = _loss(quant_value, float_value)
            rows[metric] = {
                "teacher": teacher_value,
                "student_float": float_value,
                "student_quantized": quant_value,
                "total_loss_vs_teacher": total_loss,
                "distillation_ensemble_loss": distillation_loss,
                "quantization_only_loss": quantization_loss,
            }
        table[domain] = rows
    return table


__all__ = [
    "evaluate_adapter",
    "evaluate_student",
    "evaluate_all",
    "accuracy_loss_table",
    "predictions_from_logits",
]
