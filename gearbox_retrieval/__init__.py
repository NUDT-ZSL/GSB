"""Offline reducer end-cover retrieval service."""

from .data import (
    load_catalog,
    load_relevance_samples,
    load_snapshot,
    load_work_orders,
    snapshot_fingerprint,
)
from .diagnostics import diagnose_coverage
from .errors import BusinessError, QueryError, SchemaError
from .query import QueryConditions, parse_query, try_parse_query
from .ranking import rank_candidates
from .recall import (
    adaptive_recall_limit,
    appearance_recall,
    merge_recalls,
    text_recall,
)
from .service import process_batch, process_work_order, save_batch_results
from .validation import validate_candidate

__all__ = [
    "BusinessError",
    "QueryConditions",
    "QueryError",
    "SchemaError",
    "adaptive_recall_limit",
    "appearance_recall",
    "diagnose_coverage",
    "load_catalog",
    "load_relevance_samples",
    "load_snapshot",
    "load_work_orders",
    "merge_recalls",
    "parse_query",
    "process_batch",
    "process_work_order",
    "rank_candidates",
    "save_batch_results",
    "snapshot_fingerprint",
    "text_recall",
    "try_parse_query",
    "validate_candidate",
]
