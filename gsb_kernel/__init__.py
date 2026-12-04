"""GSB satellite ground-station aggregation kernel.

Standard-library-only (sqlite3 + json + stdlib). The package implements
deterministic five-tuple hashing with weighted interval assignment,
validation/loading, SQLite ledger bookkeeping, utilization/skew metrics,
minimum migration search, fault remapping with recovery hold, and
priority token-bucket shaping.
"""

__version__ = "1.0.0"
HASH_ALGORITHM = "fnv1a64-gsb-v1"
