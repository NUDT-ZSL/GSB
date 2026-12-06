"""Milk detection-curve segmented reduction library."""

from .config import Markers, PipelineConfig, load_config
from .dataio import DetectionBatch, Segment, load_batch
from .decision import build_recheck_decision
from .errors import ERROR_CODES, MilkQcError
from .generator import generate_sample_batch
from .pipeline import OUTPUT_FILES, run_pipeline, write_json
from .reduction import (
    NeumaierAccumulator,
    build_error_report,
    build_invalid_segment_report,
    compact_reduce,
    compare_reductions,
    reference_reduce,
)

__all__ = [
    "DetectionBatch",
    "ERROR_CODES",
    "Markers",
    "MilkQcError",
    "NeumaierAccumulator",
    "OUTPUT_FILES",
    "PipelineConfig",
    "Segment",
    "build_error_report",
    "build_invalid_segment_report",
    "build_recheck_decision",
    "compact_reduce",
    "compare_reductions",
    "generate_sample_batch",
    "load_batch",
    "load_config",
    "reference_reduce",
    "run_pipeline",
    "write_json",
]
