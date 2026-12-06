"""Local grouped sparse similarity kernel for artwork alias matching."""

from .comparison import compare_strategies, recommend_strategy
from .executor import (
    benchmark_plan,
    benchmark_strategy,
    execute_plan,
    execute_strategy,
)
from .generator import (
    DEFAULT_DATASET_CONFIG,
    generate_dataset,
    load_dataset_bundle,
    save_dataset_bundle,
)
from .ledger import Ledger, SchemeVersionConflict
from .models import (
    Dataset,
    DatasetConfig,
    GroupPlan,
    GroupSpec,
    ScheduleConfig,
    SparseCSR,
)
from .planner import (
    ALL_STRATEGIES,
    INTER_GROUP_MERGE,
    INTRA_GROUP_BLOCK,
    STRATEGY_LABELS,
    WHOLE_GROUP_PAD,
    plan_groups,
)
from .report import build_run_report, export_report_tables, save_report
from .validation import ValidationReport, validate_dataset
from .verification import (
    VerificationResult,
    dense_reference,
    verify_against_dense,
)

__all__ = [
    "Dataset",
    "DatasetConfig",
    "GroupPlan",
    "GroupSpec",
    "ScheduleConfig",
    "SparseCSR",
    "ValidationReport",
    "VerificationResult",
    "ALL_STRATEGIES",
    "INTER_GROUP_MERGE",
    "INTRA_GROUP_BLOCK",
    "STRATEGY_LABELS",
    "WHOLE_GROUP_PAD",
    "Ledger",
    "SchemeVersionConflict",
    "DEFAULT_DATASET_CONFIG",
    "benchmark_plan",
    "benchmark_strategy",
    "build_run_report",
    "compare_strategies",
    "dense_reference",
    "execute_plan",
    "execute_strategy",
    "export_report_tables",
    "generate_dataset",
    "load_dataset_bundle",
    "plan_groups",
    "recommend_strategy",
    "save_dataset_bundle",
    "save_report",
    "validate_dataset",
    "verify_against_dense",
]
