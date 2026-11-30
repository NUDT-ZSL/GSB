"""Deterministic local audit kernel for document-event chains."""

from .canonical import (
    ALGORITHM,
    EVENT_FIELDS,
    GENESIS_HASH,
    canonical_json,
    compute_chain_hash,
)

__all__ = [
    "ALGORITHM",
    "EVENT_FIELDS",
    "GENESIS_HASH",
    "canonical_json",
    "compute_chain_hash",
]

__version__ = "1.0.0"
