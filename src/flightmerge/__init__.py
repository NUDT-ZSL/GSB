"""Deterministic, auditable flight-segment partition merge kernel."""

from .canonical import canonicalize_transactions, plan_partitions
from .features import aggregate_segment, build_feature_set
from .io import load_transactions, save_transactions_npz
from .model import FlightSegmentClassifier, initialize_model
from .report import build_admission, compare_results, read_admission, write_result_bundle
from .synthetic import GeneratorConfig, generate_to_npz, generate_transactions, remix_arrivals
from .training import run_batch_reference, run_partition_merge
from .types import (
    ALLOWED_PARTITIONS,
    ALLOWED_WINDOWS,
    FEATURE_DIM,
    MergeConfig,
    SegmentTransaction,
    SparseStep,
    relative_error,
)

__all__ = [
    "ALLOWED_PARTITIONS",
    "ALLOWED_WINDOWS",
    "FEATURE_DIM",
    "FlightSegmentClassifier",
    "GeneratorConfig",
    "MergeConfig",
    "SegmentTransaction",
    "SparseStep",
    "aggregate_segment",
    "build_admission",
    "build_feature_set",
    "canonicalize_transactions",
    "compare_results",
    "generate_to_npz",
    "generate_transactions",
    "initialize_model",
    "load_transactions",
    "plan_partitions",
    "read_admission",
    "relative_error",
    "remix_arrivals",
    "run_batch_reference",
    "run_partition_merge",
    "save_transactions_npz",
    "write_result_bundle",
]

