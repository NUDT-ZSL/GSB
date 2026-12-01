"""Adaptive compression kernel for seedbed monitoring data.

The package intentionally depends only on the Python standard library.
"""

from .executor import execute_compressed, execute_reference
from .generator import generate_dataset
from .incremental import run_incremental
from .kernel import run_kernel
from .models import Dataset, KernelConfig, MonitoringRecord, QueryRequest

__all__ = [
    "Dataset",
    "KernelConfig",
    "MonitoringRecord",
    "QueryRequest",
    "execute_compressed",
    "execute_reference",
    "generate_dataset",
    "run_incremental",
    "run_kernel",
]

__version__ = "1.0.0"
