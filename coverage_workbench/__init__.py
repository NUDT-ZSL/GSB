"""Offline scaffold/property coverage workbench."""

from .definitions import (
    BackboneDefinition,
    CoverageConfig,
    DefinitionError,
    IntervalDefinition,
    LayerDefinitions,
    ReferenceCell,
    load_definitions,
)
from .evaluation import EvaluationResult, evaluate_batch
from .samples import ConformerSample, load_samples

__all__ = [
    "BackboneDefinition",
    "ConformerSample",
    "CoverageConfig",
    "DefinitionError",
    "EvaluationResult",
    "IntervalDefinition",
    "LayerDefinitions",
    "ReferenceCell",
    "evaluate_batch",
    "load_definitions",
    "load_samples",
]

__version__ = "1.0.0"
