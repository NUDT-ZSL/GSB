"""Offline multi-task distillation diagnostics for synthetic chemistry instructions."""

from .data import (
    DatasetBundle,
    DatasetValidationError,
    ValidationIssue,
    generate_dataset,
    load_dataset,
    validate_dataset_package,
)
from .losses import (
    cross_entropy,
    distillation_loss,
    kl_divergence,
    log_softmax,
    softmax,
    temper_soft_targets,
)
from .model import StudentModel
from .trainer import TrainingConfig, train_model

__all__ = [
    "DatasetBundle",
    "DatasetValidationError",
    "StudentModel",
    "TrainingConfig",
    "ValidationIssue",
    "cross_entropy",
    "distillation_loss",
    "generate_dataset",
    "kl_divergence",
    "load_dataset",
    "log_softmax",
    "softmax",
    "temper_soft_targets",
    "train_model",
    "validate_dataset_package",
]
