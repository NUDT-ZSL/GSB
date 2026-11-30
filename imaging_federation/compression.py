from __future__ import annotations

import hashlib
import math
from collections import OrderedDict
from dataclasses import dataclass
from typing import Mapping

import numpy as np

from .assets import ShardSegment
from .errors import ConfigurationError
from .model import PARAMETER_ORDER


@dataclass
class CompressedRound:
    report: dict[str, object]
    dequantized_gradients: OrderedDict[str, np.ndarray]


def validate_compression_configuration(bitwidth: int, sparsity_rate: float) -> None:
    if isinstance(bitwidth, bool) or not isinstance(bitwidth, int):
        raise ConfigurationError("bitwidth must be an integer")
    if not 2 <= bitwidth <= 16:
        raise ConfigurationError(
            "bitwidth must be between 2 and 16 for signed symmetric quantization",
            details={"bitwidth": bitwidth},
        )
    if isinstance(sparsity_rate, bool) or not isinstance(sparsity_rate, (int, float)):
        raise ConfigurationError("sparsity_rate must be a number")
    sparsity = float(sparsity_rate)
    if not math.isfinite(sparsity) or not 0.0 <= sparsity <= 1.0:
        raise ConfigurationError(
            "sparsity_rate must be between 0 and 1 inclusive",
            details={"sparsity_rate": sparsity_rate},
        )


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return float(numerator) / float(denominator)


def _relative_error(original: np.ndarray, reconstructed: np.ndarray) -> float:
    error = reconstructed - original
    denominator = float(np.dot(original, original))
    if denominator == 0.0:
        return 0.0 if float(np.dot(error, error)) == 0.0 else None
    return float(math.sqrt(float(np.dot(error, error)) / denominator))


def _error_summary(original: np.ndarray, reconstructed: np.ndarray) -> dict[str, object]:
    error = reconstructed - original
    squared = error * error
    count = int(original.size)
    return {
        "element_count": count,
        "mse": 0.0 if count == 0 else float(np.mean(squared)),
        "max_abs_error": 0.0 if count == 0 else float(np.max(np.abs(error))),
        "relative_error": _relative_error(original, reconstructed),
    }


def _byte_count(retained_elements: int, bitwidth: int) -> int:
    return (retained_elements * bitwidth + 7) // 8


def _digest_arrays(original: np.ndarray, reconstructed: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(np.asarray(original, dtype="<f8").tobytes())
    digest.update(np.asarray(reconstructed, dtype="<f8").tobytes())
    return digest.hexdigest()


def _block_report(
    *,
    parameter: str,
    block_index: int,
    block_start: int,
    original: np.ndarray,
    segments: tuple[ShardSegment, ...],
    bitwidth: int,
    sparsity_rate: float,
    float_bytes: int,
    include_values: bool,
) -> tuple[dict[str, object], np.ndarray, np.ndarray]:
    validate_compression_configuration(bitwidth, sparsity_rate)
    levels = (1 << (bitwidth - 1)) - 1
    block_size = int(original.size)
    absolute = np.abs(original)

    masked_target = int(math.floor(block_size * float(sparsity_rate) + 1e-12))
    target_keep = block_size - masked_target
    if target_keep <= 0:
        threshold: float | None = None
        keep_mask = np.zeros(block_size, dtype=bool)
    elif target_keep >= block_size:
        threshold = float(np.max(absolute)) if block_size else 0.0
        keep_mask = np.ones(block_size, dtype=bool)
    else:
        kth_index = block_size - target_keep
        threshold = float(np.partition(absolute, kth_index)[kth_index])
        if threshold > 0.0:
            keep_mask = absolute >= threshold
        else:
            keep_mask = absolute > 0.0

    retained_count = int(np.count_nonzero(keep_mask))
    retained = original[keep_mask]
    retained_max = float(np.max(np.abs(retained))) if retained_count else 0.0
    step = retained_max / float(levels) if retained_max > 0.0 else 0.0

    quantized = np.zeros(block_size, dtype=np.int64)
    if retained_count and step > 0.0:
        quantized[keep_mask] = np.clip(
            np.rint(retained / step), -levels, levels
        ).astype(np.int64)
    reconstructed = quantized.astype(np.float64) * step

    block_end = block_start + block_size
    node_contributions: list[dict[str, object]] = []
    transmitted_bytes = 0
    for segment in segments:
        local_start = max(segment.start, block_start) - block_start
        local_end = min(segment.end, block_end) - block_start
        if local_end <= local_start:
            continue
        retained_in_node = int(np.count_nonzero(keep_mask[local_start:local_end]))
        node_bytes = _byte_count(retained_in_node, bitwidth)
        transmitted_bytes += node_bytes
        node_contributions.append(
            {
                "node_id": segment.node_id,
                "intersection_start": block_start + local_start,
                "intersection_end": block_start + local_end,
                "element_count": local_end - local_start,
                "retained_elements": retained_in_node,
                "transmitted_bits": retained_in_node * bitwidth,
                "transmitted_bytes": node_bytes,
            }
        )

    transmitted_bits = retained_count * bitwidth
    error_summary = _error_summary(original, reconstructed)
    report: dict[str, object] = {
        "parameter": parameter,
        "block_index": block_index,
        "flat_start": block_start,
        "flat_end": block_end,
        "element_count": block_size,
        "quantization": {
            "scheme": "signed_symmetric_linear",
            "bitwidth": bitwidth,
            "signed_levels": levels,
            "rounding": "nearest_even",
            "step": step,
        },
        "sparsification": {
            "requested_rate": float(sparsity_rate),
            "target_retained_elements": max(0, target_keep),
            "threshold": threshold,
            "threshold_rule": "keep abs(value) >= threshold; when the target k-th "
            "largest magnitude is zero and sparsity is requested, exact zeros are "
            "omitted",
            "retained_elements": retained_count,
            "zeroed_elements": block_size - retained_count,
            "actual_sparsity_rate": (
                float(block_size - retained_count) / float(block_size)
                if block_size
                else 0.0
            ),
        },
        "retained_max_abs": retained_max,
        "transmitted_elements": retained_count,
        "transmitted_bits": transmitted_bits,
        "transmitted_bytes": transmitted_bytes,
        "byte_padding_bits": transmitted_bytes * 8 - transmitted_bits,
        "uncompressed_bytes": block_size * float_bytes,
        "compression_ratio": _ratio(
            block_size * float_bytes, transmitted_bytes
        ),
        "node_contributions": node_contributions,
        "error": {
            **error_summary,
            "zeroed_elements": block_size - retained_count,
        },
        "value_digest_sha256": _digest_arrays(original, reconstructed),
    }
    if include_values:
        report["values"] = {
            "original": [float(value) for value in original],
            "quantized_codes": [int(value) for value in quantized],
            "keep_mask": [bool(value) for value in keep_mask],
            "decompressed": [float(value) for value in reconstructed],
        }
    return report, original, reconstructed


def _partition_segments(
    segments: tuple[ShardSegment, ...],
    parameter: str,
) -> tuple[ShardSegment, ...]:
    ordered = tuple(sorted(segments, key=lambda segment: segment.start))
    if not ordered:
        raise ConfigurationError(f"parameter '{parameter}' has no shard segments")
    return ordered


def compress_round(
    gradients: Mapping[str, np.ndarray],
    segments_by_parameter: Mapping[str, tuple[ShardSegment, ...]],
    *,
    bitwidth: int,
    sparsity_rate: float,
    block_size: int,
    float_bytes: int,
    include_block_values: bool = True,
) -> CompressedRound:
    validate_compression_configuration(bitwidth, sparsity_rate)
    if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size <= 0:
        raise ConfigurationError("block_size must be a positive integer")

    blocks: list[dict[str, object]] = []
    parameter_reports: OrderedDict[str, dict[str, object]] = OrderedDict()
    node_parameter_totals: dict[str, dict[str, dict[str, int]]] = {}
    dequantized: OrderedDict[str, np.ndarray] = OrderedDict()

    round_original_chunks: list[np.ndarray] = []
    round_reconstructed_chunks: list[np.ndarray] = []

    for parameter in PARAMETER_ORDER:
        original_full = np.asarray(gradients[parameter], dtype=np.float64).reshape(-1)
        shape = np.asarray(gradients[parameter]).shape
        segments = _partition_segments(segments_by_parameter[parameter], parameter)
        reconstructed_full = np.empty_like(original_full)
        parameter_blocks: list[dict[str, object]] = []
        parameter_original_chunks: list[np.ndarray] = []
        parameter_reconstructed_chunks: list[np.ndarray] = []

        for block_index, block_start in enumerate(
            range(0, original_full.size, block_size)
        ):
            block_end = min(block_start + block_size, original_full.size)
            original_block = original_full[block_start:block_end]
            block_report, original_values, reconstructed_values = _block_report(
                parameter=parameter,
                block_index=block_index,
                block_start=block_start,
                original=original_block,
                segments=segments,
                bitwidth=bitwidth,
                sparsity_rate=sparsity_rate,
                float_bytes=float_bytes,
                include_values=include_block_values,
            )
            parameter_blocks.append(block_report)
            reconstructed_full[block_start:block_end] = reconstructed_values
            parameter_original_chunks.append(original_values)
            parameter_reconstructed_chunks.append(reconstructed_values)

            for contribution in block_report["node_contributions"]:
                node_id = str(contribution["node_id"])
                node_parameters = node_parameter_totals.setdefault(node_id, {})
                account = node_parameters.setdefault(
                    parameter,
                    {
                        "intersected_elements": 0,
                        "retained_elements": 0,
                        "transmitted_bits": 0,
                        "transmitted_bytes": 0,
                        "uncompressed_bytes": 0,
                        "block_count": 0,
                    },
                )
                account["intersected_elements"] += int(contribution["element_count"])
                account["retained_elements"] += int(contribution["retained_elements"])
                account["transmitted_bits"] += int(contribution["transmitted_bits"])
                account["transmitted_bytes"] += int(contribution["transmitted_bytes"])
                account["uncompressed_bytes"] += (
                    int(contribution["element_count"]) * float_bytes
                )
                account["block_count"] += 1

        dequantized[parameter] = reconstructed_full.reshape(shape)
        original_parameter = np.concatenate(parameter_original_chunks)
        reconstructed_parameter = np.concatenate(parameter_reconstructed_chunks)
        error = _error_summary(original_parameter, reconstructed_parameter)
        transmitted_bits = sum(
            int(block["transmitted_bits"]) for block in parameter_blocks
        )
        transmitted_bytes = sum(
            int(block["transmitted_bytes"]) for block in parameter_blocks
        )
        retained_elements = sum(
            int(block["transmitted_elements"]) for block in parameter_blocks
        )
        zeroed_elements = sum(
            int(block["sparsification"]["zeroed_elements"])
            for block in parameter_blocks
        )
        uncompressed_bytes = int(original_parameter.size) * float_bytes
        parameter_node_accounts = {
            node_id: accounts[parameter]
            for node_id, accounts in node_parameter_totals.items()
            if parameter in accounts
        }
        parameter_reports[parameter] = {
            "shape": list(shape),
            "element_count": int(original_parameter.size),
            "block_count": len(parameter_blocks),
            "retained_elements": retained_elements,
            "zeroed_elements": zeroed_elements,
            "transmitted_bits": transmitted_bits,
            "transmitted_bytes": transmitted_bytes,
            "uncompressed_bytes": uncompressed_bytes,
            "compression_ratio": _ratio(uncompressed_bytes, transmitted_bytes),
            "error": error,
            "node_accounts": parameter_node_accounts,
            "blocks": parameter_blocks,
        }
        round_original_chunks.append(original_parameter)
        round_reconstructed_chunks.append(reconstructed_parameter)
        blocks.extend(parameter_blocks)

    round_original = np.concatenate(round_original_chunks)
    round_reconstructed = np.concatenate(round_reconstructed_chunks)
    round_error = _error_summary(round_original, round_reconstructed)
    uncompressed_bytes = sum(
        int(report["uncompressed_bytes"]) for report in parameter_reports.values()
    )
    transmitted_bits = sum(
        int(report["transmitted_bits"]) for report in parameter_reports.values()
    )
    transmitted_bytes = sum(
        int(report["transmitted_bytes"]) for report in parameter_reports.values()
    )
    retained_elements = sum(
        int(report["retained_elements"]) for report in parameter_reports.values()
    )
    zeroed_elements = sum(
        int(report["zeroed_elements"]) for report in parameter_reports.values()
    )

    node_accounts: dict[str, dict[str, object]] = {}
    for node_id in sorted(node_parameter_totals):
        parameters: dict[str, object] = {}
        node_uncompressed = 0
        node_bytes = 0
        node_bits = 0
        node_retained = 0
        node_intersected = 0
        node_blocks = 0
        for parameter, account in node_parameter_totals[node_id].items():
            node_uncompressed += account["uncompressed_bytes"]
            node_bytes += account["transmitted_bytes"]
            node_bits += account["transmitted_bits"]
            node_retained += account["retained_elements"]
            node_intersected += account["intersected_elements"]
            node_blocks += account["block_count"]
            parameters[parameter] = {
                **account,
                "compression_ratio": _ratio(
                    account["uncompressed_bytes"], account["transmitted_bytes"]
                ),
            }
        node_accounts[node_id] = {
            "parameters": parameters,
            "totals": {
                "intersected_elements": node_intersected,
                "retained_elements": node_retained,
                "transmitted_bits": node_bits,
                "transmitted_bytes": node_bytes,
                "uncompressed_bytes": node_uncompressed,
                "compression_ratio": _ratio(node_uncompressed, node_bytes),
                "block_count": node_blocks,
            },
        }

    report: dict[str, object] = {
        "bitwidth": bitwidth,
        "sparsity_rate": float(sparsity_rate),
        "block_size": block_size,
        "quantization": {
            "scheme": "signed_symmetric_linear",
            "signed_levels": (1 << (bitwidth - 1)) - 1,
            "step_rule": "max(abs(retained block elements)) / signed_levels",
            "zero_rule": "masked elements decompress to zero",
        },
        "byte_accounting": {
            "unit": "bytes",
            "uncompressed_float_bytes": float_bytes,
            "payload_rule": "ceil(retained_elements * bitwidth / 8) per node-block "
            "intersection, then summed",
            "metadata_counted": False,
        },
        "parameters": parameter_reports,
        "node_accounts": node_accounts,
        "totals": {
            "element_count": int(round_original.size),
            "block_count": len(blocks),
            "retained_elements": retained_elements,
            "zeroed_elements": zeroed_elements,
            "transmitted_bits": transmitted_bits,
            "transmitted_bytes": transmitted_bytes,
            "uncompressed_bytes": uncompressed_bytes,
            "compression_ratio": _ratio(uncompressed_bytes, transmitted_bytes),
            "error": round_error,
        },
    }
    return CompressedRound(report=report, dequantized_gradients=dequantized)
