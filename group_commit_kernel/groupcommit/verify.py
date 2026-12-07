"""Acceptance checks: coverage, ack-after-fsync, baseline set equality."""

from . import model


def verify_run(result, baseline):
    """Return (checks, passed). Each check: (name, ok, detail)."""
    checks = []
    durable_ids = {r.txn_id for r in result.requests if r.durable}
    acked = [tid for tid, f in result.finals.items()
             if f["status"] == model.ST_ACKED]
    abandoned = {tid for tid, f in result.finals.items()
                 if f["status"] == model.ST_ABANDONED}
    acked_set = set(acked)

    # 1. No duplicate confirmations.
    checks.append(("no_duplicate_acks", len(acked) == len(acked_set),
                   f"acked={len(acked)} distinct={len(acked_set)}"))

    # 2. Batch coverage: every durable txn is acked or abandoned exactly once,
    #    nothing missing, nothing extra.
    covered = acked_set | abandoned
    ok = (covered == durable_ids) and not (acked_set & abandoned)
    checks.append(("coverage_no_omit_no_overlap", ok,
                   f"durable={len(durable_ids)} acked={len(acked_set)} "
                   f"abandoned={len(abandoned)} "
                   f"missing={sorted(durable_ids - covered)} "
                   f"extra={sorted(covered - durable_ids)}"))

    # 3. Batch membership consistency: no duplicate txn inside one batch, and
    #    only requeued txns may appear in more than one batch.
    membership = {}
    dup_in_batch = False
    for b in result.batches:
        if len(b.txn_ids) != len(set(b.txn_ids)):
            dup_in_batch = True
        for tid in b.txn_ids:
            membership[tid] = membership.get(tid, 0) + 1
    requeued = {ev.txn_id for ev in result.failure_events}
    multi = {t for t in membership if membership[t] > 1}
    ok = (not dup_in_batch) and multi <= requeued
    checks.append(("batch_membership_consistent", ok,
                   f"dup_in_batch={dup_in_batch} "
                   f"multi_batch_txns={sorted(multi)} "
                   f"requeued={sorted(requeued)}"))

    # 4. Ack time never earlier than the batch fsync completion.
    fsync_end = {b.batch_no: b.fsync_end for b in result.batches}
    violations = [tid for tid in acked
                  if result.finals[tid]["ack_time"]
                  < fsync_end[result.finals[tid]["batch_no"]]]
    checks.append(("ack_not_before_fsync_end", not violations,
                   f"violations={violations}"))

    # 5. Persistent-set equality with the per-txn baseline (req. 5).
    base_persistent = {tid for tid, a in baseline["acks"].items()
                       if a["status"] == model.ST_ACKED}
    diff_group_only = sorted(acked_set - base_persistent)
    diff_base_only = sorted(base_persistent - acked_set)
    abandoned_note = sorted(diff_base_only) == sorted(abandoned)
    ok = not diff_group_only and (not diff_base_only or abandoned_note)
    checks.append(("persistent_set_matches_baseline", ok,
                   f"group_only={diff_group_only} "
                   f"baseline_only={diff_base_only} "
                   f"baseline_only_equals_abandoned={abandoned_note}"))

    # 6. Confirmed txns were never rolled back: no failure event targets a txn
    #    in or after the batch that confirmed it.
    revoked = []
    for ev in result.failure_events:
        f = result.finals.get(ev.txn_id)
        if f and f["status"] == model.ST_ACKED and f["batch_no"] <= ev.batch_no:
            revoked.append(ev.txn_id)
    checks.append(("acked_never_revoked", not revoked,
                   f"revoked_after_ack={sorted(revoked)}"))

    passed = all(ok for _, ok, _ in checks)
    return checks, passed
