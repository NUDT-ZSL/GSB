"""Block-wise symmetric 8-bit quantization and dequantization error reporting.

Quantized tensors are represented by signed 8-bit integer codes and one
float32 scale per block.  Inference deliberately dequantizes back to float and
runs the normal NumPy float path, making results exactly reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

QMIN = -127
QMAX = 127


@dataclass
class QuantizationConfig:
    """Block size, quantization axis and degenerate-block policy."""

    block_size: int
    axis: str
    zero_block_policy: str
    out_of_range_policy: str


def quant_config_from_json(config: dict) -> QuantizationConfig:
    """Read the quantization section of the run configuration."""
    qcfg = config["quantization"]
    return QuantizationConfig(
        block_size=int(qcfg["block_size"]),
        axis=str(qcfg.get("axis", "flat")),
        zero_block_policy=str(qcfg.get("zero_block_policy", "zero_scale_passthrough")),
        out_of_range_policy=str(
            qcfg.get("out_of_range_policy", "clamp_and_flag")
        ),
    )


def _blocks_for_shape(shape: tuple[int, ...], block_size: int, axis: str):
    """Yield slicing tuples for contiguous blocks along the chosen axis."""
    if axis not in {"flat", "row"}:
        raise ValueError("quantization axis must be 'flat' or 'row'")
    if axis == "row":
        if len(shape) != 2:
            raise ValueError("row axis quantization requires a rank-2 tensor")
        for row in range(shape[0]):
            for start in range(0, shape[1], block_size):
                end = min(shape[1], start + block_size)
                yield (row, slice(start, end)), (row, start, end)
        return
    total = int(np.prod(shape))
    for start in range(0, total, block_size):
        end = min(total, start + block_size)
        yield slice(start, end), (start, end)


def quantize_tensor(name: str, values: np.ndarray, qcfg: QuantizationConfig) -> dict:
    """Quantize one parameter and immediately dequantize it for error checks."""
    original = np.asarray(values, dtype=np.float64)
    shape = original.shape
    codes = np.zeros(original.size, dtype=np.int8)
    scales = []
    block_reports = []
    dequant_flat = np.zeros(original.size, dtype=np.float64)

    for block_slice, block_id in _blocks_for_shape(shape, qcfg.block_size, qcfg.axis):
        if qcfg.axis == "row":
            row, start, end = block_id
            block = original[row, start:end]
            flat_offset = row * shape[1] + start
            block_len = block.size
        else:
            start, end = block_id
            block = original.reshape(-1)[start:end]
            flat_offset = start
            block_len = block.size

        max_abs = float(np.max(np.abs(block)))
        is_zero_block = max_abs == 0.0
        out_of_range = bool(np.any(np.abs(block) > QMAX))
        if is_zero_block:
            if qcfg.zero_block_policy != "zero_scale_passthrough":
                raise ValueError(
                    f"unsupported zero block policy {qcfg.zero_block_policy!r}"
                )
            scale = 0.0
            q = np.zeros(block_len, dtype=np.int8)
            dequant = np.zeros(block_len, dtype=np.float64)
            note = "all_zero_block"
        else:
            scale = max_abs / QMAX
            q_float = np.round(block / scale)
            if np.any(np.abs(q_float) > QMAX):
                if qcfg.out_of_range_policy != "clamp_and_flag":
                    raise ValueError(
                        f"unsupported out-of-range policy {qcfg.out_of_range_policy!r}"
                    )
                q_float = np.clip(q_float, QMIN, QMAX)
            q = q_float.astype(np.int8)
            dequant = q.astype(np.float64) * scale
            note = "out_of_range_clamped" if out_of_range else "normal"

        codes[flat_offset:flat_offset + block_len] = q
        scales.append(float(scale))
        dequant_flat[flat_offset:flat_offset + block_len] = dequant

        denominator = np.linalg.norm(block)
        absolute_error = np.abs(dequant - block)
        relative_error = (
            float(np.linalg.norm(dequant - block) / denominator)
            if denominator > 0.0
            else 0.0
        )
        block_reports.append(
            {
                "block_id": (
                    list(block_id) if isinstance(block_id, tuple) else [int(block_id[0]), int(block_id[1])]
                ),
                "numel": int(block_len),
                "scale": float(scale),
                "max_abs_input": max_abs,
                "relative_l2_error": relative_error,
                "max_absolute_error": float(np.max(absolute_error)),
                "all_zero": bool(is_zero_block),
                "out_of_symmetric_range": bool(out_of_range),
                "degenerate": bool(is_zero_block or out_of_range),
                "note": note,
            }
        )

    dequantized = dequant_flat.reshape(shape)
    global_abs = np.abs(dequantized - original)
    global_denom = np.linalg.norm(original)
    tensor_report = {
        "parameter": name,
        "shape": list(shape),
        "axis": qcfg.axis,
        "block_size": qcfg.block_size,
        "num_blocks": len(block_reports),
        "degenerate_blocks": [
            item for item in block_reports if item["degenerate"]
        ],
        "blocks": block_reports,
        "global_max_absolute_error": float(np.max(global_abs)),
        "global_relative_l2_error": (
            float(np.linalg.norm(dequantized - original) / global_denom)
            if global_denom > 0.0
            else 0.0
        ),
    }
    return {
        "name": name,
        "shape": tuple(shape),
        "codes": codes.reshape(shape),
        "scales": np.asarray(scales, dtype=np.float32),
        "dequantized": dequantized,
        "report": tensor_report,
    }


def quantize_student(student, qcfg: QuantizationConfig) -> dict:
    """Quantize all trainable student LoRA parameters."""
    quantized = {}
    reports = []
    dequant_state = {}
    for name in student.PARAM_NAMES:
        result = quantize_tensor(name, student.params[name], qcfg)
        quantized[name] = result
        reports.append(result["report"])
        dequant_state[name] = result["dequantized"]
    return {
        "quantized": quantized,
        "reports": reports,
        "dequant_state": dequant_state,
        "config": {
            "block_size": qcfg.block_size,
            "axis": qcfg.axis,
            "zero_block_policy": qcfg.zero_block_policy,
            "out_of_range_policy": qcfg.out_of_range_policy,
            "qmin": QMIN,
            "qmax": QMAX,
        },
    }


def quantized_storage_bytes(quantized: dict, student) -> int:
    """Storage occupied by int8 codes plus one float32 scale per block."""
    total = 0
    for name in student.PARAM_NAMES:
        item = quantized[name]
        total += int(item["codes"].size)  # int8: one byte each
        total += int(item["scales"].size * 4)  # float32 scales
    return total


__all__ = [
    "QMIN",
    "QMAX",
    "QuantizationConfig",
    "quant_config_from_json",
    "quantize_tensor",
    "quantize_student",
    "quantized_storage_bytes",
]
