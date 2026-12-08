"""Deterministic, data-parallel elevator risk-alignment verification."""

import os

# A data-parallel run deliberately provides its parallelism through processes,
# not through per-worker BLAS/OpenMP teams.  Setting these before Torch/NumPy
# import keeps CPU work accounting and wall-time measurements stable.
for _thread_variable in (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ.setdefault(_thread_variable, "1")

from .config import DatasetSpec, PROFILE_STRESS, PROFILE_STANDARD, get_profile
from .data import ElevatorDataset, generate_dataset

__all__ = [
    "DatasetSpec",
    "ElevatorDataset",
    "PROFILE_STANDARD",
    "PROFILE_STRESS",
    "generate_dataset",
    "get_profile",
]
