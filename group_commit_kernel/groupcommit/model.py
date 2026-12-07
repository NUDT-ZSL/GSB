"""Core data model and business codes for the group-commit kernel."""

from dataclasses import dataclass, field

# Business codes (req. 8). Every run reports the codes that applied.
OK = "OK"
WINDOW_ZERO = "WINDOW_ZERO_DEGENERATE"       # wait window == 0: close immediately per arrival
CAP_ONE = "CAP_ONE_DEGENERATE"               # batch cap == 1: degenerates to per-txn fsync
MIXED_DURABILITY = "MIXED_DURABILITY_SPLIT"  # durable / non-durable mixed stream
RETRY_EXHAUSTED = "RETRY_EXHAUSTED_ABANDONED"  # some txn exceeded retry limit
INVALID_CONFIG = "INVALID_CONFIG_REJECTED"   # negative window / cap < 1 / retries < 0

# Batch close constraint types (req. 2).
REASON_SIZE_CAP = "SIZE_CAP"
REASON_WINDOW_EXPIRY = "WINDOW_EXPIRY"

# Final transaction states.
ST_ACKED = "ACKED"                      # durable txn confirmed after batch fsync
ST_ACKED_NON_DURABLE = "ACKED_NON_DURABLE"  # non-durable txn, no fsync needed
ST_ABANDONED = "ABANDONED"              # retry limit exhausted


@dataclass
class TxnRequest:
    txn_id: int
    terminal_id: int
    commit_time: int   # logical commit timestamp (integer time steps)
    wal_records: int
    wal_bytes: int
    durable: bool
    seq: int           # arrival index, tie-breaker for stable ordering
    enqueue_time: int = 0  # logical time the txn (re-)entered the commit queue
    retry_count: int = 0


@dataclass
class BatchRecord:
    batch_no: int
    txn_ids: list
    reason: str          # SIZE_CAP | WINDOW_EXPIRY
    merge_basis: str     # human-readable merge basis (req. 2)
    window_start: int
    window_end: int
    close_time: int
    fsync_start: int
    fsync_end: int
    status: str          # SUCCESS | PARTIAL | FAILED
    failed_txn_ids: list = field(default_factory=list)


@dataclass
class FailureEvent:
    event_id: int
    attempt: int
    batch_no: int
    txn_id: int
    retry_count_after: int
    outcome: str         # REQUEUED | ABANDONED
    requeued_at: int
