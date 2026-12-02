"""森林冠层多站点事务日志裁决内核。

仅依赖 Python 标准库。公开入口包括日志/基线解析、裁决引擎、确定性生成器与 CLI。
"""

from .errors import CanopyReconcileError
from .generator import DEFAULT_SEED, generate_samples
from .kernel import ReconciliationEngine, reconcile_dataset
from .parser import BaselineRecord, LogEntry, load_baseline, load_log_entries
from .vectors import compare_vectors, merge_vectors, normalize_version_vector

__version__ = "1.0.0"

__all__ = [
    "CanopyReconcileError",
    "DEFAULT_SEED",
    "ReconciliationEngine",
    "BaselineRecord",
    "LogEntry",
    "compare_vectors",
    "generate_samples",
    "load_baseline",
    "load_log_entries",
    "merge_vectors",
    "normalize_version_vector",
    "reconcile_dataset",
]
