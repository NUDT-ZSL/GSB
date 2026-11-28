"""Deterministic placement and transfer accounting kernel for government inference services."""

from .errors import BusinessError
from .generator import write_inputs
from .graph import ShardGraph, build_graph
from .loaders import load_devices, load_project, parse_device_ledger, parse_project
from .placement import place_shards
from .reference import reference_verify
from .replan import compare_incremental_full, incremental_replan
from .transfer import compute_transfers

__all__ = [
    "BusinessError",
    "ShardGraph",
    "build_graph",
    "compare_incremental_full",
    "compute_transfers",
    "incremental_replan",
    "load_devices",
    "load_project",
    "parse_device_ledger",
    "parse_project",
    "place_shards",
    "reference_verify",
    "write_inputs",
]
__version__ = "1.0.0"
