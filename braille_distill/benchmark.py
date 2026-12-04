"""Parameter footprint, compression ratio and repeatable inference timing."""

from __future__ import annotations

import time

import numpy as np

from .model import count_adapter_parameters
from .quantize import quantized_storage_bytes
from .vocab import DOMAINS

FLOAT32_BYTES = 4


def teacher_footprint(adapters: dict, base) -> dict:
    """Count LoRA parameters and float32 deployment bytes for three teachers.

    The deployment comparison follows the editorial scenario: the frozen base
    model is shared once, while each separately deployed adapter carries its own
    LoRA parameters, so the three-way deployment occupies three adapter sets.
    """
    per_domain = {}
    total_parameters = 0
    for domain in DOMAINS:
        adapter = adapters[domain]
        count = count_adapter_parameters(adapter)
        total_parameters += count
        per_domain[domain] = {
            "adapter_id": adapter["adapter_id"],
            "rank": adapter["rank"],
            "alpha": adapter["alpha"],
            "target_modules": adapter["target_modules"],
            "lora_parameters": count,
            "float32_bytes": count * FLOAT32_BYTES,
        }
    base_parameters = base.num_parameters()
    return {
        "per_domain": per_domain,
        "adapter_parameter_total": total_parameters,
        "adapter_float32_bytes": total_parameters * FLOAT32_BYTES,
        "shared_base_parameters": base_parameters,
        "shared_base_float32_bytes": base_parameters * FLOAT32_BYTES,
        "three_teacher_deployment_bytes": (
            base_parameters * FLOAT32_BYTES + total_parameters * FLOAT32_BYTES
        ),
    }


def student_footprint(student, quantized_bundle: dict) -> dict:
    """Count student LoRA parameters in float and quantized storage forms."""
    parameter_count = student.num_trainable_parameters()
    quant_bytes = quantized_storage_bytes(quantized_bundle["quantized"], student)
    per_tensor = {}
    for name in student.PARAM_NAMES:
        item = quantized_bundle["quantized"][name]
        per_tensor[name] = {
            "shape": list(item["shape"]),
            "numel": int(item["codes"].size),
            "int8_code_bytes": int(item["codes"].size),
            "scale_bytes": int(item["scales"].size * FLOAT32_BYTES),
        }
    return {
        "student_lora_parameters": parameter_count,
        "student_float32_bytes": parameter_count * FLOAT32_BYTES,
        "student_quantized_bytes": quant_bytes,
        "per_tensor": per_tensor,
        "inference_note": (
            "Quantized int8 codes and float32 scales are dequantized to float64 "
            "before every forward pass; inference therefore uses dequantized "
            "floating-point weights and is bitwise reproducible in one process."
        ),
    }


def compression_report(adapters: dict, base, student, quantized_bundle: dict) -> dict:
    """Compute parameter and storage compression ratios versus three teachers."""
    teachers = teacher_footprint(adapters, base)
    student_info = student_footprint(student, quantized_bundle)
    adapter_bytes = teachers["adapter_float32_bytes"]
    deployment_bytes = teachers["three_teacher_deployment_bytes"]
    quant_bytes = student_info["student_quantized_bytes"]
    return {
        "teachers": teachers,
        "student": student_info,
        "compression_ratio_vs_adapter_float_bytes": float(adapter_bytes / quant_bytes),
        "compression_ratio_vs_three_teacher_deployment": float(
            deployment_bytes / (base.num_parameters() * FLOAT32_BYTES + quant_bytes)
        ),
        "primary_compression_ratio": float(adapter_bytes / quant_bytes),
    }


def _forward_with_dequantized_weights(
    contexts: np.ndarray,
    student,
    dequant_state: dict,
    domain_ids: np.ndarray | None = None,
):
    """Run one student forward pass using dequantized floating-point weights."""
    return student.forward(
        contexts, params=dequant_state, domain_ids=domain_ids
    )


def time_inference(
    contexts: np.ndarray,
    student,
    dequant_state: dict,
    domain_ids: np.ndarray | None = None,
    repeats: int = 51,
    warmup: int = 5,
) -> dict:
    """Measure repeated same-process forward passes on one fixed batch.

    Timing includes dequantized-weight lookup and the full student forward path.
    The median is reported as the stable statistic alongside mean and standard
    deviation, so transient scheduling noise does not drive the decision.
    """
    if repeats <= warmup:
        raise ValueError("repeats must exceed warmup")
    for _ in range(warmup):
        _forward_with_dequantized_weights(
            contexts, student, dequant_state, domain_ids
        )

    durations_ms = []
    for _ in range(repeats):
        start = time.perf_counter()
        logits, _ = _forward_with_dequantized_weights(
            contexts, student, dequant_state, domain_ids
        )
        end = time.perf_counter()
        durations_ms.append((end - start) * 1000.0)
    durations = np.asarray(durations_ms, dtype=np.float64)
    return {
        "batch_size": int(contexts.shape[0]),
        "repeats": int(repeats),
        "warmup": int(warmup),
        "timer": "time.perf_counter",
        "unit": "milliseconds",
        "mean_ms": float(np.mean(durations)),
        "median_ms": float(np.median(durations)),
        "std_ms": float(np.std(durations, ddof=1)),
        "min_ms": float(np.min(durations)),
        "max_ms": float(np.max(durations)),
        "stable_statistic": "median_ms",
        "logits_shape": list(logits.shape),
        "inference_note": (
            "All repeats use the same fixed batch and dequantized floating-point "
            "student weights; no randomness occurs on the inference path."
        ),
    }


__all__ = [
    "teacher_footprint",
    "student_footprint",
    "compression_report",
    "time_inference",
]
