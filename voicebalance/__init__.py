"""Voice-balance analysis for multi-part archival recordings.

The package implements a deterministic score/PCM generator, per-bar loudness
and masking measurement, peak-aware gain solving, residual level-jump
detection, incremental recomputation, and snapshot/version bookkeeping.
"""

from .config import Config, load_config
from .pipeline import analyze_config, analyze_generated, generate_sample
from .incremental import Adjustment, run_incremental
from .verify import run_acceptance_checks

__all__ = [
    "Config",
    "load_config",
    "generate_sample",
    "analyze_generated",
    "analyze_config",
    "Adjustment",
    "run_incremental",
    "run_acceptance_checks",
]

__version__ = "1.0.0"
