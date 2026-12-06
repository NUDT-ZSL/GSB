"""Input model and strict validation for segmented detection curves."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import fail


@dataclass(frozen=True)
class Segment:
    segment_id: str
    values: np.ndarray
    valid_mask: np.ndarray
    order: int

    @property
    def length(self) -> int:
        return int(self.values.size)

    def compact_values(self) -> np.ndarray:
        """Return a contiguous view containing valid readings only."""

        return np.ascontiguousarray(self.values[self.valid_mask])


@dataclass(frozen=True)
class DetectionBatch:
    batch_id: str
    seed: int | None
    source_path: Path
    source_sha256: str
    segments: tuple[Segment, ...]


def _first_present(mapping: dict[str, Any], keys: tuple[str, ...]) -> tuple[str | None, Any]:
    for key in keys:
        if key in mapping:
            return key, mapping[key]
    return None, None


def _segment_id(raw: dict[str, Any], index: int) -> str:
    candidate = raw.get("id", raw.get("segment_id"))
    if candidate is None:
        return f"segment_{index + 1:03d}"
    if not isinstance(candidate, str) or not candidate.strip():
        fail(
            "MILK-QA-1006",
            "segment id must be a non-empty string",
            index=index,
            field_name="id",
        )
    return candidate


def _validate_values(raw: dict[str, Any], segment_id: str, index: int) -> np.ndarray:
    values_key, raw_values = _first_present(raw, ("values", "readings"))
    if values_key is None:
        fail(
            "MILK-QA-1005",
            "segment is missing the values/readings array",
            segment_id=segment_id,
            field_name="values",
            index=index,
        )
    if not isinstance(raw_values, list):
        fail(
            "MILK-QA-1006",
            "segment values/readings must be an array",
            segment_id=segment_id,
            field_name=values_key,
            index=index,
        )

    values = np.empty(len(raw_values), dtype=np.float64)
    for value_index, value in enumerate(raw_values):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            fail(
                "MILK-QA-1004",
                "reading must be a finite number",
                segment_id=segment_id,
                field_name=values_key,
                index=value_index,
                details={"value": repr(value)},
            )
        try:
            number = float(value)
        except (OverflowError, ValueError):
            number = math.nan
        if not math.isfinite(number):
            fail(
                "MILK-QA-1004",
                "reading is not finite",
                segment_id=segment_id,
                field_name=values_key,
                index=value_index,
                details={"value": repr(value)},
            )
        values[value_index] = number
    values.setflags(write=False)
    return values


def _validate_mask(
    raw: dict[str, Any], segment_id: str, index: int, expected_length: int
) -> np.ndarray:
    mask_key, raw_mask = _first_present(raw, ("valid_mask", "mask", "valid"))
    if mask_key is None:
        fail(
            "MILK-QA-1001",
            "segment is missing valid_mask bits",
            segment_id=segment_id,
            field_name="valid_mask",
            index=index,
            details={"expected_bits": expected_length},
        )
    if not isinstance(raw_mask, list):
        fail(
            "MILK-QA-1006",
            "valid mask must be an array",
            segment_id=segment_id,
            field_name=mask_key,
            index=index,
        )
    if len(raw_mask) != expected_length:
        fail(
            "MILK-QA-1002",
            "valid mask length must equal the readings length",
            segment_id=segment_id,
            field_name=mask_key,
            index=index,
            details={
                "expected_bits": expected_length,
                "actual_bits": len(raw_mask),
                "missing_bits": max(0, expected_length - len(raw_mask)),
                "extra_bits": max(0, len(raw_mask) - expected_length),
            },
        )

    mask = np.empty(expected_length, dtype=np.bool_)
    for mask_index, bit in enumerate(raw_mask):
        if isinstance(bit, bool):
            mask[mask_index] = bit
        elif isinstance(bit, int) and bit in (0, 1):
            mask[mask_index] = bool(bit)
        else:
            fail(
                "MILK-QA-1003",
                "valid mask bits must be booleans or 0/1 integers",
                segment_id=segment_id,
                field_name=mask_key,
                index=mask_index,
                details={"value": repr(bit)},
            )
    mask.setflags(write=False)
    return mask


def load_batch(path: str | Path) -> DetectionBatch:
    input_path = Path(path).expanduser().resolve()
    try:
        payload = input_path.read_bytes()
    except FileNotFoundError:
        fail(
            "MILK-QA-2001",
            f"input batch file not found: {input_path}",
            field_name="input_path",
        )
    except OSError as exc:
        fail(
            "MILK-QA-2001",
            f"cannot read input batch file: {exc}",
            field_name="input_path",
        )

    try:
        raw = json.loads(payload.decode("utf-8"))
    except UnicodeDecodeError as exc:
        fail(
            "MILK-QA-1006",
            f"input batch is not UTF-8 JSON: {exc}",
            field_name="input_path",
        )
    except json.JSONDecodeError as exc:
        fail(
            "MILK-QA-1006",
            f"input batch is not valid JSON: {exc}",
            field_name="input_path",
        )

    if isinstance(raw, list):
        root: dict[str, Any] = {"segments": raw}
    elif isinstance(raw, dict):
        root = raw
    else:
        fail(
            "MILK-QA-1006",
            "input batch root must be an object with a segments array",
            field_name="root",
        )

    raw_segments = root.get("segments")
    if not isinstance(raw_segments, list):
        fail(
            "MILK-QA-1006",
            "input batch field 'segments' must be an array",
            field_name="segments",
        )

    batch_id = root.get("batch_id")
    if batch_id is None:
        batch_id = input_path.stem
    if not isinstance(batch_id, str) or not batch_id.strip():
        fail(
            "MILK-QA-1006",
            "batch_id must be a non-empty string",
            field_name="batch_id",
        )

    seed = root.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        fail(
            "MILK-QA-1006",
            "batch seed must be an integer when provided",
            field_name="seed",
        )

    segments: list[Segment] = []
    seen_ids: set[str] = set()
    for index, raw_segment in enumerate(raw_segments):
        if not isinstance(raw_segment, dict):
            fail(
                "MILK-QA-1006",
                "each segment must be an object",
                index=index,
            )
        segment_id = _segment_id(raw_segment, index)
        if segment_id in seen_ids:
            fail(
                "MILK-QA-1007",
                "segment ids must be unique",
                segment_id=segment_id,
                index=index,
            )
        seen_ids.add(segment_id)

        values = _validate_values(raw_segment, segment_id, index)
        valid_mask = _validate_mask(raw_segment, segment_id, index, values.size)
        segments.append(
            Segment(
                segment_id=segment_id,
                values=values,
                valid_mask=valid_mask,
                order=index,
            )
        )

    return DetectionBatch(
        batch_id=batch_id,
        seed=seed,
        source_path=input_path,
        source_sha256=hashlib.sha256(payload).hexdigest(),
        segments=tuple(segments),
    )


__all__ = ["DetectionBatch", "Segment", "load_batch"]
