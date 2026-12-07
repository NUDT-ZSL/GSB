"""Deterministic seeded generators: request stream, fsync cost, failure plan (req. 7)."""

import random

from .model import TxnRequest


class StreamGenerator:
    """Produces a reproducible concurrent commit-request stream."""

    def __init__(self, seed):
        self.seed = seed
        self.rng = random.Random(seed)

    def requests(self, n, base_txn_id=1000, durable_ratio=0.9, burst=False):
        reqs = []
        t = 0
        for i in range(n):
            if burst:
                gap = self.rng.choice([0, 0, 0, 0, 1, 1, 2])
            else:
                gap = self.rng.choice([0, 0, 0, 1, 1, 2, 3, 5, 8])
            t += gap
            reqs.append(TxnRequest(
                txn_id=base_txn_id + i,
                terminal_id=self.rng.randint(1, 8),
                commit_time=t,
                wal_records=self.rng.randint(1, 6),
                wal_bytes=self.rng.randint(64, 2048),
                durable=self.rng.random() < durable_ratio,
                seq=i,
            ))
        return reqs


class FsyncModel:
    """Deterministic simulated fsync latency (integer time steps, no real disk I/O)."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def batch_duration(self, total_bytes):
        # One shared flush for the whole batch: fixed cost amortized.
        return 3 + total_bytes // 1024 + self.rng.randint(0, 2)

    def txn_duration(self, nbytes):
        # Baseline: every transaction pays the fixed flush cost alone.
        return 3 + nbytes // 1024 + self.rng.randint(0, 2)


def failure_plan(entries):
    """Build a failure-injection plan: {fsync_attempt_no: num_failed_txns_in_batch}.

    num_failed >= batch size means a full-batch flush failure; a smaller value
    means a partial failure hitting the last txns of the batch (their WAL tail
    was not yet durable), which are rolled back and requeued.
    """
    return {attempt: count for attempt, count in entries}
