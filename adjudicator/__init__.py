"""Deterministic multi-channel aggregation adjudication kernel."""

from .config import (
    AggregationSpec,
    DetectionConfig,
    load_aggregation_spec,
    load_detection_config,
    load_generator_seed,
)
from .generator import GenerationResult, generate_dataset
from .pipeline import compare_distributions, replay, run_analysis

__all__ = [
    "AggregationSpec",
    "DetectionConfig",
    "GenerationResult",
    "compare_distributions",
    "generate_dataset",
    "load_aggregation_spec",
    "load_detection_config",
    "load_generator_seed",
    "replay",
    "run_analysis",
]
