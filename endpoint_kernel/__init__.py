"""Endpoint visibility reconciliation kernel.

The package intentionally depends only on the Python standard library.
"""

from .canonical import CanonicalResult, canonicalize_events
from .engine import EndpointKernel, KernelError, replay_agent_view
from .generator import GeneratorConfig, generate_dataset, write_dataset
from .input import InputError, Bundle, load_bundle
from .storage import FileStore, StorageError

__all__ = [
    "Bundle",
    "CanonicalResult",
    "EndpointKernel",
    "FileStore",
    "GeneratorConfig",
    "InputError",
    "KernelError",
    "StorageError",
    "canonicalize_events",
    "generate_dataset",
    "load_bundle",
    "replay_agent_view",
    "write_dataset",
]
