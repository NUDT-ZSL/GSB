"""Deterministic weaving-floor event-bus kernel.

The package contains a streaming event normalizer, a bounded-memory external
sorter, a downtime/task/occupancy state machine, durable handover storage and
an independent acceptance harness.
"""

from .engine import RunConfig, RunResult, run_pipeline

__all__ = ["RunConfig", "RunResult", "run_pipeline"]
__version__ = "1.0.0"
