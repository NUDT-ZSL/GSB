"""Per-transaction independent-fsync baseline (req. 5)."""

from .model import ST_ACKED, ST_ACKED_NON_DURABLE


def run_baseline(requests, txn_duration_fn):
    """Every durable transaction pays its own fsync, serialized on one flusher."""
    durable = sorted((r for r in requests if r.durable),
                     key=lambda r: (r.commit_time, r.seq))
    acks = {}
    fsync_free_at = 0
    for r in durable:
        start = max(r.commit_time, fsync_free_at)
        end = start + txn_duration_fn(r.wal_bytes)
        acks[r.txn_id] = {
            "txn_id": r.txn_id, "status": ST_ACKED,
            "ack_time": end, "commit_time": r.commit_time,
            "latency": end - r.commit_time,
        }
        fsync_free_at = end
    for r in requests:
        if not r.durable:
            acks[r.txn_id] = {
                "txn_id": r.txn_id, "status": ST_ACKED_NON_DURABLE,
                "ack_time": r.commit_time, "commit_time": r.commit_time,
                "latency": 0,
            }
    return {"acks": acks, "fsync_count": len(durable)}
