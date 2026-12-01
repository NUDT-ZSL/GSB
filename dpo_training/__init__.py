"""Small, CPU-only DPO training pipeline used by the equipment-instruction task."""

from .config import TrainingConfig, load_config
from .data import PreferenceSample, load_preferences, split_preferences
from .dpo import DPOTerms, compute_dpo_terms, evaluate_preferences
from .model import BigramLanguageModel
from .pipeline import TrainingRunResult, run_training
from .reference_dpo import ReferenceDPOResult, recompute_dpo

__all__ = [
    "BigramLanguageModel",
    "DPOTerms",
    "PreferenceSample",
    "ReferenceDPOResult",
    "TrainingConfig",
    "TrainingRunResult",
    "compute_dpo_terms",
    "evaluate_preferences",
    "load_config",
    "load_preferences",
    "recompute_dpo",
    "run_training",
    "split_preferences",
]
