"""Motion biomechanics constant-folding analysis core."""

from .data import generate_dataset, load_dataset
from .engine import run_analysis
from .errors import (
    AnalysisError,
    DataError,
    ExprError,
    FoldError,
    QueryError,
    RuntimeEvalError,
)

__all__ = [
    "AnalysisError",
    "DataError",
    "ExprError",
    "FoldError",
    "QueryError",
    "RuntimeEvalError",
    "generate_dataset",
    "load_dataset",
    "run_analysis",
]
