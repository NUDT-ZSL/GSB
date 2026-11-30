"""Deterministic, fused neighborhood aggregation for molecular graphs."""

from .kernel import (
    aggregation_fingerprint,
    aggregate_with_plan,
    build_bucket_plan,
    naive_reference,
)
from .schema import (
    AggregationSettings,
    BucketDefinition,
    Catalog,
    GraphRecord,
    PrecisionSettings,
    load_catalog,
)

__all__ = [
    "AggregationSettings",
    "BucketDefinition",
    "Catalog",
    "GraphRecord",
    "PrecisionSettings",
    "aggregate_with_plan",
    "aggregation_fingerprint",
    "build_bucket_plan",
    "load_catalog",
    "naive_reference",
]
