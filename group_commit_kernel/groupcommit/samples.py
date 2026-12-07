"""Built-in deterministic samples: main stream, boundary cases, edge configs (reqs. 7-8)."""

from .generator import StreamGenerator, failure_plan
from .model import TxnRequest

FULL = 10 ** 9  # fail count >= any batch size => full-batch flush failure


def handcrafted(commit_times, base_txn_id=7000, durable=True, wal_bytes=256):
    reqs = []
    for i, t in enumerate(commit_times):
        reqs.append(TxnRequest(
            txn_id=base_txn_id + i, terminal_id=1 + (i % 4),
            commit_time=t, wal_records=2, wal_bytes=wal_bytes,
            durable=durable, seq=i))
    return reqs


def main_sample():
    gen = StreamGenerator(seed=42)
    return {
        "name": "main",
        "requests": gen.requests(60, durable_ratio=0.9),
        "window": 8, "max_batch": 6, "max_retries": 3,
        "seed": 42,
        # attempt 4: full-batch flush failure; attempt 7: partial (2 txns lost)
        "fail_plan": failure_plan([(4, FULL), (7, 2)]),
        "note": "seeded concurrent replay stream with full+partial flush failures",
    }


def window_exact_sample():
    """Boundary: arrivals exactly at the window edge (inclusive boundary)."""
    return {
        "name": "window_exact",
        "requests": handcrafted([0, 4, 10, 11, 21, 25, 31, 42]),
        "window": 10, "max_batch": 8, "max_retries": 2,
        "seed": 101,
        "fail_plan": {},
        "note": "txn at t=10 and t=21 lands exactly on window end -> window closes exactly",
    }


def cap_exact_sample():
    """Boundary: batch size cap reached exactly -> immediate close."""
    return {
        "name": "cap_exact",
        "requests": handcrafted([0, 0, 1, 1, 2, 2, 3, 3, 4]),
        "window": 10, "max_batch": 4, "max_retries": 2,
        "seed": 102,
        "fail_plan": {},
        "note": "bursts of 4 arrivals hit SIZE_CAP exactly; 5th txn opens a new batch",
    }


def partial_failure_sample():
    """Boundary: partial in-batch flush failure; tail txns rolled back and rebatched."""
    return {
        "name": "partial_failure",
        "requests": handcrafted([0, 1, 2, 3, 4, 30, 31]),
        "window": 6, "max_batch": 8, "max_retries": 2,
        "seed": 103,
        "fail_plan": failure_plan([(1, 2)]),
        "note": "batch 1 loses its last 2 txns; they are requeued and confirmed later",
    }


ALL_SAMPLES = [main_sample, window_exact_sample, cap_exact_sample,
               partial_failure_sample]


def edge_cases():
    """Abnormal configurations -> explicit business codes and conclusions (req. 8)."""
    return [
        {
            "name": "window_zero",
            "requests": handcrafted([0, 1, 1, 5], base_txn_id=8000),
            "window": 0, "max_batch": 4, "max_retries": 2, "seed": 201,
            "fail_plan": {},
            "expect": "WINDOW_ZERO_DEGENERATE",
            "conclusion": "window=0: each batch closes immediately at the first "
                          "enqueued txn; stream still fully processed",
        },
        {
            "name": "cap_one",
            "requests": handcrafted([0, 0, 1, 2], base_txn_id=8100),
            "window": 6, "max_batch": 1, "max_retries": 2, "seed": 202,
            "fail_plan": {},
            "expect": "CAP_ONE_DEGENERATE",
            "conclusion": "cap=1: degenerates to per-transaction fsync, one txn per batch",
        },
        {
            "name": "mixed_durability",
            "requests": StreamGenerator(seed=203).requests(10, base_txn_id=8200,
                                                           durable_ratio=0.5),
            "window": 5, "max_batch": 4, "max_retries": 2, "seed": 203,
            "fail_plan": {},
            "expect": "MIXED_DURABILITY_SPLIT",
            "conclusion": "non-durable txns bypass fsync (acked at commit time); "
                          "durable txns still batched",
        },
        {
            "name": "retry_exhausted",
            "requests": handcrafted([0, 1, 2, 3, 20], base_txn_id=8300),
            "window": 5, "max_batch": 5, "max_retries": 2, "seed": 204,
            # attempt 1 (t=0..3 batch) succeeds; every later attempt fails fully,
            # so the t=20 txn retries until the limit and is abandoned.
            "fail_plan": failure_plan([(a, FULL) for a in range(2, 20)]),
            "expect": "RETRY_EXHAUSTED_ABANDONED",
            "conclusion": "txn exhausting retries is ABANDONED and listed separately; "
                          "already-acked txns are never revoked",
        },
        {
            "name": "invalid_config",
            "requests": handcrafted([0, 1, 2], base_txn_id=8400),
            "window": -1, "max_batch": 4, "max_retries": 2, "seed": 205,
            "fail_plan": {},
            "expect": "INVALID_CONFIG_REJECTED",
            "conclusion": "negative window rejected up front; nothing processed, "
                          "nothing silently dropped",
        },
    ]
