"""Facility-service streaming tool-call incremental render kernel."""

from .events import (
    CancelCategory,
    CancelEvent,
    FragmentEvent,
    Stage,
    event_from_dict,
    event_to_dict,
    normalize_payload,
)
from .generator import (
    CAPACITY_SEED,
    DEFAULT_SEED,
    Scenario,
    build_canonical_scenario,
    build_capacity_scenario,
    iter_benchmark_events,
)
from .kernel import (
    AdmissionRecord,
    CancelRecord,
    CapacityPoint,
    CallAccount,
    CollectingSink,
    ReleaseRecord,
    RenderStep,
    StreamingRenderKernel,
)

__version__ = "1.0.0"

__all__ = [
    "CancelCategory",
    "CancelEvent",
    "FragmentEvent",
    "Stage",
    "event_from_dict",
    "event_to_dict",
    "normalize_payload",
    "CAPACITY_SEED",
    "DEFAULT_SEED",
    "Scenario",
    "build_canonical_scenario",
    "build_capacity_scenario",
    "iter_benchmark_events",
    "AdmissionRecord",
    "CancelRecord",
    "CapacityPoint",
    "CallAccount",
    "CollectingSink",
    "ReleaseRecord",
    "RenderStep",
    "StreamingRenderKernel",
    "__version__",
]
