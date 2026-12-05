"""Packed bitmap helpers for selection vectors and unified null masks.

Bit layout follows ``numpy.packbits``: rows are packed in row order, most
significant bit first inside each byte.  Every mask of length ``n`` occupies
exactly ``ceil(n / 8)`` bytes, which is also the byte bookkeeping unit used
for selection-vector accounting.
"""

from __future__ import annotations

import numpy as np


def vector_bytes(n_rows: int) -> int:
    """Number of bytes occupied by a packed bitmap covering ``n_rows``."""
    return (int(n_rows) + 7) // 8


def pack(mask: np.ndarray) -> bytes:
    """Pack a boolean array into a compact big-endian-per-byte bitmap."""
    arr = np.asarray(mask, dtype=bool)
    if arr.ndim != 1:
        raise ValueError("only 1-D boolean masks can be packed")
    if arr.size == 0:
        return b""
    return np.packbits(arr).tobytes()


def unpack(data: bytes, n_rows: int) -> np.ndarray:
    """Inverse of :func:`pack`, trimming padding bits back to ``n_rows``."""
    n_rows = int(n_rows)
    if n_rows == 0:
        return np.zeros(0, dtype=bool)
    if len(data) != vector_bytes(n_rows):
        raise ValueError(
            f"bitmap has {len(data)} bytes, expected {vector_bytes(n_rows)}"
        )
    flat = np.unpackbits(np.frombuffer(data, dtype=np.uint8))
    return flat[:n_rows].astype(bool)


def selected_indices(data: bytes, n_rows: int) -> np.ndarray:
    """Return the row indices whose bit is set in ``data``."""
    return np.flatnonzero(unpack(data, n_rows)).astype(np.int64)


def pack_indices(indices: np.ndarray, n_rows: int) -> bytes:
    """Build a packed bitmap from selected row indices."""
    mask = np.zeros(n_rows, dtype=bool)
    if n_rows:
        mask[np.asarray(indices, dtype=np.int64)] = True
    return pack(mask)
