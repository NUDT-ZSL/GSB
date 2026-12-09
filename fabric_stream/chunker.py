"""Compatibility facade for deterministic chunk schemes."""

from .schemes import (
    SCHEME_LABELS,
    SCHEME_NAMES,
    iter_scheme_chunks,
    scheme_chunks,
    split_positions,
)

__all__ = [
    "SCHEME_LABELS",
    "SCHEME_NAMES",
    "iter_scheme_chunks",
    "scheme_chunks",
    "split_positions",
]
