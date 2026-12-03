"""Deterministic plankton candidate filtering with vectorized NMS."""

from .analysis import (
    CategoryDeviation,
    build_comparison_report,
    compare_reports,
    compute_count_deviations,
)
from .config import ConfigError, RunConfig, build_run_config
from .iou import IoUMatrix, pairwise_iou_matrix, pairwise_iou_scalar
from .operators import (
    NMSResult,
    Decision,
    SuppressionEntry,
    serial_nms,
    vectorized_nms,
)
from .persistence import query_candidate, query_category, write_run_to_sqlite
from .synthesis import CandidateBatch, load_batch, save_batch, synthesize_candidates

__all__ = [
    "CandidateBatch",
    "CategoryDeviation",
    "ConfigError",
    "Decision",
    "IoUMatrix",
    "NMSResult",
    "RunConfig",
    "SuppressionEntry",
    "build_run_config",
    "build_comparison_report",
    "compare_reports",
    "compute_count_deviations",
    "load_batch",
    "pairwise_iou_matrix",
    "pairwise_iou_scalar",
    "save_batch",
    "serial_nms",
    "synthesize_candidates",
    "vectorized_nms",
    "query_candidate",
    "query_category",
    "write_run_to_sqlite",
]
