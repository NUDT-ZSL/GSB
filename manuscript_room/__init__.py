"""Deterministic, offline manuscript-room interest and recommendation kernel."""

from .loader import load_dataset
from .engine import evaluate_dataset
from .incremental import incremental_append
from .storage import SnapshotStore

__all__ = [
    "load_dataset",
    "evaluate_dataset",
    "incremental_append",
    "SnapshotStore",
]
