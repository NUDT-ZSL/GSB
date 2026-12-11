"""Deterministic, auditable resource arbitration for observatory workloads."""

from .arbiter import ArbitrationResult, Arbiter
from .api import arbitrate, arbitrate_bundle, arbitrate_files, run_batch
from .loader import (
    InputError,
    load_bundle,
    load_events,
    load_jsonl,
    load_namespace_config,
    load_records,
    load_workloads,
)
from .models import Amount, Loan, NamespaceSpec, PlatformSpec, Request, Workload

__all__ = [
    "Amount",
    "Arbiter",
    "ArbitrationResult",
    "InputError",
    "Loan",
    "NamespaceSpec",
    "PlatformSpec",
    "Request",
    "Workload",
    "load_bundle",
    "load_events",
    "load_jsonl",
    "load_namespace_config",
    "load_records",
    "load_workloads",
    "arbitrate",
    "arbitrate_bundle",
    "arbitrate_files",
    "run_batch",
]

__version__ = "1.0.0"
