"""Group-commit adjudication engine (reqs. 1-4)."""

from bisect import insort
from dataclasses import replace

from . import model
from .model import BatchRecord, FailureEvent


def build_commit_queue(requests):
    """Stable sort by (commit_time, arrival seq); assign queue position and
    cumulative written bytes. Identical input always yields identical positions."""
    ordered = sorted(requests, key=lambda r: (r.commit_time, r.seq))
    entries = []
    cumulative = 0
    for pos, r in enumerate(ordered, start=1):
        cumulative += r.wal_bytes
        entries.append({
            "txn_id": r.txn_id,
            "position": pos,
            "commit_time": r.commit_time,
            "wal_bytes": r.wal_bytes,
            "cumulative_bytes": cumulative,
            "durable": r.durable,
        })
    return entries


class EngineResult:
    def __init__(self):
        self.codes = []
        self.queue_entries = []
        self.batches = []
        self.finals = {}          # txn_id -> final record dict
        self.failure_events = []
        self.fsync_attempts = 0
        self.requests = []

    def add_code(self, code):
        if code not in self.codes:
            self.codes.append(code)


def run_group_commit(requests, window, max_batch, max_retries,
                     batch_duration_fn, fail_plan):
    """Simulate group commit over the request stream.

    window:       group-commit wait window (integer time steps)
    max_batch:    max transactions per batch
    max_retries:  per-transaction retry limit before ABANDONED
    fail_plan:    {fsync_attempt_no: num_failed_txns}
    """
    res = EngineResult()
    res.requests = list(requests)

    # --- config validation: never silently drop the stream (req. 8) ---
    if window < 0 or max_batch < 1 or max_retries < 0:
        res.add_code(model.INVALID_CONFIG)
        return res
    if window == 0:
        res.add_code(model.WINDOW_ZERO)
    if max_batch == 1:
        res.add_code(model.CAP_ONE)

    res.queue_entries = build_commit_queue(requests)

    durable = [replace(r, enqueue_time=r.commit_time) for r in requests if r.durable]
    non_durable = [r for r in requests if not r.durable]
    if durable and non_durable:
        res.add_code(model.MIXED_DURABILITY)

    # Non-durable txns need no fsync: confirmed at their commit time.
    for r in non_durable:
        res.finals[r.txn_id] = {
            "txn_id": r.txn_id, "status": model.ST_ACKED_NON_DURABLE,
            "ack_time": r.commit_time, "commit_time": r.commit_time,
            "latency": 0, "retry_count": 0, "batch_no": None,
        }

    pending = sorted(durable, key=lambda r: (r.enqueue_time, r.seq))
    fsync_free_at = 0
    attempt = 0
    event_id = 0

    while pending:
        first = pending[0]
        w_start = first.enqueue_time
        w_end = w_start + window

        i = 1
        while (i < len(pending) and i < max_batch
               and pending[i].enqueue_time <= w_end):
            i += 1
        batch = pending[:i]
        del pending[:i]

        if len(batch) >= max_batch:
            reason = model.REASON_SIZE_CAP
            close_time = batch[-1].enqueue_time
        else:
            reason = model.REASON_WINDOW_EXPIRY
            close_time = w_end

        fsync_start = max(close_time, fsync_free_at)
        duration = batch_duration_fn(sum(t.wal_bytes for t in batch))
        fsync_end = fsync_start + duration
        attempt += 1

        fail_m = min(fail_plan.get(attempt, 0), len(batch))
        acked = batch[:len(batch) - fail_m]
        failed = batch[len(batch) - fail_m:]
        if fail_m == 0:
            status = "SUCCESS"
        elif fail_m == len(batch):
            status = "FAILED"
        else:
            status = "PARTIAL"

        merge_basis = (f"window=[{w_start},{w_end}] size={len(batch)}/{max_batch} "
                       f"closed_by={reason}")
        res.batches.append(BatchRecord(
            batch_no=attempt,
            txn_ids=[t.txn_id for t in batch],
            reason=reason,
            merge_basis=merge_basis,
            window_start=w_start,
            window_end=w_end,
            close_time=close_time,
            fsync_start=fsync_start,
            fsync_end=fsync_end,
            status=status,
            failed_txn_ids=[t.txn_id for t in failed],
        ))

        # Confirmed only after this batch's fsync completed (req. 3).
        for t in acked:
            res.finals[t.txn_id] = {
                "txn_id": t.txn_id, "status": model.ST_ACKED,
                "ack_time": fsync_end, "commit_time": t.commit_time,
                "latency": fsync_end - t.commit_time,
                "retry_count": t.retry_count, "batch_no": attempt,
            }

        # Roll back only unconfirmed txns of the hit batch; confirmed ones
        # are never revoked (req. 4).
        for t in failed:
            t.retry_count += 1
            event_id += 1
            if t.retry_count > max_retries:
                res.finals[t.txn_id] = {
                    "txn_id": t.txn_id, "status": model.ST_ABANDONED,
                    "ack_time": None, "commit_time": t.commit_time,
                    "latency": None, "retry_count": t.retry_count,
                    "batch_no": attempt,
                }
                res.failure_events.append(FailureEvent(
                    event_id=event_id, attempt=attempt, batch_no=attempt,
                    txn_id=t.txn_id, retry_count_after=t.retry_count,
                    outcome="ABANDONED", requeued_at=-1,
                ))
                res.add_code(model.RETRY_EXHAUSTED)
            else:
                t.enqueue_time = fsync_end
                insort(pending, t, key=lambda r: (r.enqueue_time, r.seq))
                res.failure_events.append(FailureEvent(
                    event_id=event_id, attempt=attempt, batch_no=attempt,
                    txn_id=t.txn_id, retry_count_after=t.retry_count,
                    outcome="REQUEUED", requeued_at=fsync_end,
                ))

        fsync_free_at = fsync_end

    res.fsync_attempts = attempt
    if not res.codes:
        res.add_code(model.OK)
    return res
