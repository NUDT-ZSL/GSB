"""Puppet elbow-joint skinning diagnostic package."""

from .generator import make_sample, verify_rigid_cases
from .hierarchy import build_skinning_palette, compute_inverse_bind_matrices, validate_hierarchy
from .metrics import (
    classify_collapse,
    compare_with_dqs,
    compute_collapse_metrics,
    compute_ring_ratios,
)
from .model import Bone, FramePose, PuppetSample, Ring, RigidCase
from .pipeline import AnalysisPipeline, FrameAnalysis
from .skinning import dual_quaternion_skin, linear_blend_skin
from .weights import normalize_weight_table, strict_degenerate_exclusion

__all__ = [
    "AnalysisPipeline",
    "Bone",
    "FrameAnalysis",
    "FramePose",
    "PuppetSample",
    "Ring",
    "RigidCase",
    "build_skinning_palette",
    "classify_collapse",
    "compare_with_dqs",
    "compute_collapse_metrics",
    "compute_inverse_bind_matrices",
    "compute_ring_ratios",
    "dual_quaternion_skin",
    "linear_blend_skin",
    "make_sample",
    "normalize_weight_table",
    "strict_degenerate_exclusion",
    "validate_hierarchy",
    "verify_rigid_cases",
]

