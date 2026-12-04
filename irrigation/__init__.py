"""Irrigation root-zone state estimation and scheduling support."""

from .config import DEFAULT_CONFIG, build_default_config
from .generator import generate_dataset, dataset_to_json_bytes
from .preprocessing import preprocess_dataset
from .hmm import fit_hmm, forward_backward, initialize_parameters
from .reference import reference_forward_backward
from .decision import decide_zone, demand_level_for_state
from .transitions import detect_transitions
from .scheduling import build_schedule
from .pipeline import run_pipeline, verify_results

__all__ = [
    "DEFAULT_CONFIG",
    "build_default_config",
    "generate_dataset",
    "dataset_to_json_bytes",
    "preprocess_dataset",
    "initialize_parameters",
    "forward_backward",
    "fit_hmm",
    "reference_forward_backward",
    "decide_zone",
    "demand_level_for_state",
    "detect_transitions",
    "build_schedule",
    "run_pipeline",
    "verify_results",
]
