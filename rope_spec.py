"""Shared rotary-position-encoding configuration and deterministic helpers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np


SCHEMA_VERSION = "1.0.0"
EXPECTED_DTYPE = np.dtype("float32")


@dataclass(frozen=True)
class RopeConfig:
    """Input, block-schedule, and rotary-table configuration."""

    seed: int
    batch_size: int
    num_heads: int
    sequence_length: int
    head_dim: int
    block_positions: int
    theta_base: float = 10_000.0
    position_offset: float = 0.0
    input_layout: str = "F"

    def __post_init__(self) -> None:
        integer_fields = {
            "seed": self.seed,
            "batch_size": self.batch_size,
            "num_heads": self.num_heads,
            "sequence_length": self.sequence_length,
            "head_dim": self.head_dim,
            "block_positions": self.block_positions,
        }
        for name, value in integer_fields.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an int")
        if self.seed < 0:
            raise ValueError("seed must be non-negative")
        if self.batch_size < 1 or self.num_heads < 1:
            raise ValueError("batch_size and num_heads must be positive")
        if self.sequence_length < 1 or self.block_positions < 1:
            raise ValueError("sequence_length and block_positions must be positive")
        if self.head_dim < 2 or self.head_dim % 2:
            raise ValueError("head_dim must be an even integer >= 2")
        if self.theta_base <= 0.0:
            raise ValueError("theta_base must be positive")
        if not np.isfinite(self.position_offset):
            raise ValueError("position_offset must be finite")
        if self.input_layout not in {"C", "F"}:
            raise ValueError("input_layout must be 'C' or 'F'")

    @property
    def shape(self) -> tuple[int, int, int, int]:
        return (
            self.batch_size,
            self.num_heads,
            self.sequence_length,
            self.head_dim,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inverse_frequencies(config: RopeConfig) -> np.ndarray:
    """Return theta^(-2i/d) for adjacent dimension pairs as float64."""

    pair_indices = np.arange(0, config.head_dim, 2, dtype=np.float64)
    return np.power(float(config.theta_base), -pair_indices / float(config.head_dim))


def array_fingerprint(array: np.ndarray) -> str:
    """Hash logical values plus shape, dtype, and memory order."""

    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(json.dumps(list(contiguous.shape), separators=(",", ":")).encode("ascii"))
    digest.update(b"C" if contiguous.flags.c_contiguous else b"X")
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def layout_description(array: np.ndarray) -> dict[str, Any]:
    """Describe shape, strides, and contiguity in a JSON-friendly form."""

    return {
        "shape": [int(value) for value in array.shape],
        "dtype": array.dtype.name,
        "itemsize_bytes": int(array.dtype.itemsize),
        "strides_elements": [int(value // array.dtype.itemsize) for value in array.strides],
        "strides_bytes": [int(value) for value in array.strides],
        "c_contiguous": bool(array.flags.c_contiguous),
        "f_contiguous": bool(array.flags.f_contiguous),
        "buffer_nbytes": int(array.nbytes),
    }


def canonical_json_dumps(payload: Any) -> str:
    """Produce stable UTF-8 JSON used by the deterministic reports."""

    return (
        json.dumps(
            payload,
            ensure_ascii=True,
            allow_nan=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def write_json(path: str | Path, payload: Any) -> None:
    Path(path).write_text(canonical_json_dumps(payload), encoding="utf-8")


def json_fingerprint(payload: Any) -> str:
    return hashlib.sha256(canonical_json_dumps(payload).encode("utf-8")).hexdigest()
