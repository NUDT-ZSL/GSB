"""Deterministic rolling-update adjudication kernel for rack topology domains."""

from .engine import compare_events, run_from_input
from .kernel import (
    apply_events,
    compare_plans,
    plan_batch,
    simulate_remaining,
    verify_state,
)
from .ledger import audit_ledger, init_db
from .model import normalize_input, snapshot_state
from .sample import generate_sample

__all__ = [
    "apply_events",
    "audit_ledger",
    "compare_events",
    "compare_plans",
    "generate_sample",
    "init_db",
    "normalize_input",
    "plan_batch",
    "run_from_input",
    "simulate_remaining",
    "snapshot_state",
    "verify_state",
]
