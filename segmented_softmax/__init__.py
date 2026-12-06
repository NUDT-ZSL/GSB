"""Numerically stable segmented softmax audit kernel."""

from .config import load_config, validate_config
from .kernel import run_segmented_softmax, segment_ranges
from .reference import reference_softmax_fp32
from .synth import generate_sample

__all__ = [
    "generate_sample",
    "load_config",
    "reference_softmax_fp32",
    "run_segmented_softmax",
    "segment_ranges",
    "validate_config",
]
