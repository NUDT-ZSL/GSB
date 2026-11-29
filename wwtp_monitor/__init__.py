"""Local write-through cache for wastewater monitoring instruments.

The package intentionally depends only on the Python standard library.  The
public entry point used by the demo and tests is :class:`MonitoringCacheService`.
"""

from .cache import CacheEntry, CacheQueryResult, TimePartitionedCache
from .clock import LogicalClock
from .models import CompositeKey, Measurement, QueryResult, QuerySpec
from .primary import PrimaryStore, PrimaryUnavailableError
from .service import (
    IngestResult,
    MonitoringCacheService,
    QueryOutcome,
    ReconcileReport,
    ReplayReport,
)

__all__ = [
    "CacheEntry",
    "CacheQueryResult",
    "CompositeKey",
    "IngestResult",
    "LogicalClock",
    "Measurement",
    "MonitoringCacheService",
    "PrimaryStore",
    "PrimaryUnavailableError",
    "QueryOutcome",
    "QueryResult",
    "QuerySpec",
    "ReconcileReport",
    "ReplayReport",
    "TimePartitionedCache",
]

