"""Sample file loading and per-sample validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ErrorRecord, error
from .models import SampleRecord


def _sample_label(raw: Any, source_index: int) -> str:
    if isinstance(raw, dict):
        value = raw.get("sample_id")
        if isinstance(value, str) and value:
            return value
    return f"<source_index:{source_index}>"


def _reject_sample(
    errors: list[ErrorRecord],
    code: str,
    message: str,
    *,
    sample_id: str,
    source_index: int,
    field: str,
    **details: Any,
) -> None:
    errors.append(
        error(
            code,
            message,
            sample_id=sample_id,
            source_index=source_index,
            field=field,
            **details,
        )
    )


def load_samples(path: str | Path) -> tuple[list[SampleRecord], list[ErrorRecord], dict[str, Any]]:
    samples: list[SampleRecord] = []
    errors: list[ErrorRecord] = []
    metadata: dict[str, Any] = {}
    sample_path = Path(path)

    try:
        with sample_path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return [], [
            error(
                "SAMPLE_FILE_NOT_FOUND",
                "Sample file does not exist.",
                field=str(sample_path),
            )
        ], metadata
    except json.JSONDecodeError as exc:
        return [], [
            error(
                "SAMPLE_JSON_INVALID",
                "Sample file is not valid JSON.",
                field=str(sample_path),
                line=exc.lineno,
                column=exc.colno,
            )
        ], metadata
    except OSError as exc:
        return [], [
            error(
                "SAMPLE_READ_ERROR",
                "Sample file could not be read.",
                field=str(sample_path),
                reason=str(exc),
            )
        ], metadata

    if isinstance(raw, dict):
        metadata = {key: value for key, value in raw.items() if key != "samples"}
        raw_samples = raw.get("samples")
    elif isinstance(raw, list):
        raw_samples = raw
    else:
        return [], [
            error(
                "SAMPLE_ROOT_INVALID",
                "Sample root must be a JSON object with a samples list or a JSON list.",
                field="$",
            )
        ], metadata

    if not isinstance(raw_samples, list):
        return [], [
            error(
                "SAMPLES_NOT_ARRAY",
                "samples must be a JSON array.",
                field="samples",
            )
        ], metadata

    metadata["_source_count"] = len(raw_samples)

    accepted_ids: set[str] = set()
    for source_index, item in enumerate(raw_samples):
        sample_id = _sample_label(item, source_index)
        if not isinstance(item, dict):
            _reject_sample(
                errors,
                "SAMPLE_NOT_OBJECT",
                "Sample must be a JSON object.",
                sample_id=sample_id,
                source_index=source_index,
                field=f"samples[{source_index}]",
            )
            continue

        if not isinstance(item.get("sample_id"), str) or not item.get("sample_id"):
            _reject_sample(
                errors,
                "SAMPLE_ID_INVALID",
                "sample_id must be a non-empty string.",
                sample_id=sample_id,
                source_index=source_index,
                field=f"samples[{source_index}].sample_id",
            )
            continue

        sample_id = item["sample_id"]
        if sample_id in accepted_ids:
            _reject_sample(
                errors,
                "DUPLICATE_SAMPLE_ID",
                "sample_id must be unique within the sample file.",
                sample_id=sample_id,
                source_index=source_index,
                field="sample_id",
            )
            continue

        length = item.get("length")
        if not isinstance(length, int) or isinstance(length, bool) or length < 0:
            _reject_sample(
                errors,
                "LENGTH_INVALID",
                "length must be a non-negative integer.",
                sample_id=sample_id,
                source_index=source_index,
                field="length",
                value=length,
            )
            continue

        raw_counts = item.get("counts")
        if not isinstance(raw_counts, list):
            _reject_sample(
                errors,
                "COUNTS_INVALID",
                "counts must be a JSON array of non-negative finite numbers.",
                sample_id=sample_id,
                source_index=source_index,
                field="counts",
            )
            continue

        if len(raw_counts) != length:
            _reject_sample(
                errors,
                "LENGTH_MISMATCH",
                "length field does not match the actual counts array length.",
                sample_id=sample_id,
                source_index=source_index,
                field="length",
                expected=length,
                actual=len(raw_counts),
            )
            continue

        count_error = False
        for value_index, value in enumerate(raw_counts):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                _reject_sample(
                    errors,
                    "COUNT_NOT_NUMERIC",
                    "Every count must be a JSON number and not a boolean.",
                    sample_id=sample_id,
                    source_index=source_index,
                    field=f"counts[{value_index}]",
                    value_type=type(value).__name__,
                )
                count_error = True
                break
            try:
                finite = math.isfinite(float(value))
            except OverflowError:
                finite = False
            if not finite:
                _reject_sample(
                    errors,
                    "COUNT_NOT_FINITE",
                    "Count must be finite.",
                    sample_id=sample_id,
                    source_index=source_index,
                    field=f"counts[{value_index}]",
                    value=str(value),
                )
                count_error = True
                break
            if value < 0:
                _reject_sample(
                    errors,
                    "NEGATIVE_COUNT",
                    "Count must be non-negative.",
                    sample_id=sample_id,
                    source_index=source_index,
                    field=f"counts[{value_index}]",
                    value=value,
                )
                count_error = True
                break
        if count_error:
            continue

        raw_mask = item.get("valid_mask")
        if not isinstance(raw_mask, list):
            _reject_sample(
                errors,
                "MASK_INVALID",
                "valid_mask must be a JSON array of 0/1 values or booleans.",
                sample_id=sample_id,
                source_index=source_index,
                field="valid_mask",
            )
            continue
        if len(raw_mask) != length:
            _reject_sample(
                errors,
                "MASK_LENGTH_MISMATCH",
                "Mask length does not match the counts array length.",
                sample_id=sample_id,
                source_index=source_index,
                field="valid_mask",
                expected=length,
                actual=len(raw_mask),
            )
            continue

        mask_error = False
        for value_index, value in enumerate(raw_mask):
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value in (0, 1):
                continue
            _reject_sample(
                errors,
                "INVALID_MASK_VALUE",
                "Mask values must be boolean or exactly 0 or 1.",
                sample_id=sample_id,
                source_index=source_index,
                field=f"valid_mask[{value_index}]",
                value=value,
            )
            mask_error = True
            break
        if mask_error:
            continue

        try:
            counts = np.asarray(raw_counts, dtype=np.float64)
            valid = np.asarray(raw_mask, dtype=np.bool_)
        except (OverflowError, ValueError, TypeError) as exc:
            _reject_sample(
                errors,
                "COUNT_CONVERSION_ERROR",
                "Counts or mask could not be represented as NumPy arrays.",
                sample_id=sample_id,
                source_index=source_index,
                field="counts",
                reason=str(exc),
            )
            continue
        if not np.all(np.isfinite(counts)):
            _reject_sample(
                errors,
                "COUNT_NOT_FINITE",
                "Counts are not finite after conversion to float64.",
                sample_id=sample_id,
                source_index=source_index,
                field="counts",
            )
            continue

        accepted_ids.add(sample_id)
        array_key = f"s{len(samples):02d}"
        samples.append(
            SampleRecord(
                sample_id=sample_id,
                length=length,
                counts=counts,
                valid=valid,
                source_index=source_index,
                array_key=array_key,
            )
        )

    return samples, errors, metadata
