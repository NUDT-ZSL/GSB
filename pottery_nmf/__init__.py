"""Deterministic pottery morphology NMF analysis toolkit."""

from .analysis import (
    adjusted_rand_index,
    build_component_rankings,
    cross_compare,
    normalized_mutual_info,
)
from .clustering import cluster_coefficients
from .generator import GeneratorConfig, generate_dataset
from .joint_matrix import JointMatrixConfig, build_joint_matrix
from .nmf import NMFConfig, NMFResult, solve_nmf, solve_rank_sequence
from .pipeline import PipelineConfig, run_pipeline
from .preprocessing import PreprocessConfig, preprocess_measurements

__all__ = [
    "GeneratorConfig",
    "JointMatrixConfig",
    "NMFConfig",
    "NMFResult",
    "PipelineConfig",
    "PreprocessConfig",
    "adjusted_rand_index",
    "build_component_rankings",
    "build_joint_matrix",
    "cluster_coefficients",
    "cross_compare",
    "generate_dataset",
    "normalized_mutual_info",
    "preprocess_measurements",
    "run_pipeline",
    "solve_nmf",
    "solve_rank_sequence",
]
