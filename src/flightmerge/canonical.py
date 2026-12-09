"""Deterministic de-duplication and arrival-partition planning."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Iterable

import numpy as np

from .types import (
    CanonicalBatch,
    InputError,
    PartitionPlan,
    SegmentRecord,
    SegmentTransaction,
    WindowAssignment,
    WindowInfo,
)


def payload_digest(transaction: SegmentTransaction) -> str:
    digest = hashlib.sha256()
    digest.update(transaction.task_card_id.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(transaction.label).encode("ascii"))
    digest.update(b"\x00")
    for step in transaction.steps:
        digest.update(step.payload_bytes())
        digest.update(b"\xff")
    return digest.hexdigest()


def canonicalize_transactions(
    transactions: Iterable[SegmentTransaction],
    *,
    high_missing_threshold: float = 0.80,
) -> CanonicalBatch:
    transactions = list(transactions)
    by_segment: dict[str, list[SegmentTransaction]] = defaultdict(list)
    for transaction in transactions:
        by_segment[transaction.segment_id].append(transaction)

    records: list[SegmentRecord] = []
    batch_rejections: list[dict[str, object]] = []
    duplicate_transaction_count = 0
    duplicate_segment_count = 0

    for segment_id, group in by_segment.items():
        ordered = sorted(group, key=lambda txn: (txn.report_seq, txn.transaction_id))
        retained = ordered[0]
        digests = [payload_digest(txn) for txn in group]
        conflicts = len(set(digests)) != 1

        transaction_ids = [txn.transaction_id for txn in sorted(group, key=lambda txn: (txn.arrival_seq, txn.transaction_id))]
        duplicate_count = len(group) - 1
        duplicate_transaction_count += duplicate_count
        if duplicate_count:
            duplicate_segment_count += 1

        valid_step_count = retained.valid_step_count
        valid_entry_count = retained.valid_entry_count
        entry_count = retained.entry_count
        missing_ratio = retained.missing_ratio

        tags: list[str] = []
        rejection_reason: str | None = None
        if conflicts:
            rejection_reason = "CONFLICTING_DUPLICATE_PAYLOAD"
            tags.append("rejected_conflicting_duplicates")
        else:
            if duplicate_count:
                tags.append("duplicate_deduplicated")
            if valid_step_count == 0:
                tags.append("all_masked")
                tags.append("accepted_zero_signature")
            if valid_step_count == 1:
                tags.append("single_valid_step")
            if missing_ratio > high_missing_threshold:
                tags.append("high_missing_masked")
            if retained.step_count == 0:
                tags.append("empty_sparse_payload")
            tags.append("training_eligible")

        record = SegmentRecord(
            segment_id=segment_id,
            task_card_id=retained.task_card_id,
            report_seq=retained.report_seq,
            label=retained.label,
            steps=retained.steps,
            retained_transaction_id=retained.transaction_id,
            transaction_ids=transaction_ids,
            payload_digest=digests[0],
            duplicate_count=duplicate_count,
            valid_step_count=valid_step_count,
            valid_entry_count=valid_entry_count,
            entry_count=entry_count,
            missing_ratio=missing_ratio,
            rejection_reason=rejection_reason,
            disposition_tags=tags,
        )
        records.append(record)
        if rejection_reason:
            batch_rejections.append(
                {
                    "segment_id": segment_id,
                    "task_card_id": retained.task_card_id,
                    "reason": rejection_reason,
                    "transaction_ids": transaction_ids,
                }
            )

    records.sort(key=lambda record: (record.report_seq, record.segment_id))
    all_records = list(records)
    trainable = [record for record in records if record.trainable]

    fingerprint = hashlib.sha256()
    fingerprint.update(b"flightmerge.canonical.v1\x00")
    for record in records:
        fingerprint.update(record.segment_id.encode("utf-8"))
        fingerprint.update(b"\x00")
        fingerprint.update(record.payload_digest.encode("ascii"))
        fingerprint.update(b"\x00")
        fingerprint.update((record.rejection_reason or "ACCEPTED").encode("ascii"))
        fingerprint.update(b"\xff")

    if not transactions:
        batch_rejections.append({"segment_id": None, "reason": "EMPTY_TRANSACTION_SET"})
    elif not trainable:
        batch_rejections.append({"segment_id": None, "reason": "NO_TRAINABLE_SEGMENT"})

    return CanonicalBatch(
        records=trainable,
        all_records=all_records,
        batch_rejections=batch_rejections,
        batch_fingerprint=fingerprint.hexdigest(),
        unique_segment_count=len(records),
        trainable_segment_count=len(trainable),
        duplicate_transaction_count=duplicate_transaction_count,
        duplicate_segment_count=duplicate_segment_count,
    )


def plan_partitions(
    transactions: Iterable[SegmentTransaction],
    *,
    partitions: int,
    window_length: int,
    unique_trainable_segment_count: int | None = None,
) -> PartitionPlan:
    """Assign transactions to contiguous arrival partitions and windows.

    Empty partitions are legal (more partitions than transactions) and are
    represented explicitly by having no windows.
    """

    if partitions <= 0:
        raise InputError("partitions must be positive")
    if window_length <= 0:
        raise InputError("window_length must be positive")

    transactions = list(transactions)
    ordered = sorted(transactions, key=lambda txn: (txn.arrival_seq, txn.transaction_id))
    assignment: dict[str, WindowAssignment] = {}
    windows: list[WindowInfo] = []
    partial_tail_ids: list[str] = []
    total = len(ordered)

    partition_edges = [int(np.floor(index * total / partitions)) for index in range(partitions + 1)]
    for partition_id in range(partitions):
        start = partition_edges[partition_id]
        stop = partition_edges[partition_id + 1]
        partition_transactions = ordered[start:stop]
        for local_start in range(0, len(partition_transactions), window_length):
            local_stop = min(local_start + window_length, len(partition_transactions))
            window_transactions = partition_transactions[local_start:local_stop]
            window_index = local_start // window_length
            window_id = f"p{partition_id}/w{window_index}"
            is_partial = len(window_transactions) < window_length
            if is_partial:
                partial_tail_ids.append(window_id)
            windows.append(
                WindowInfo(
                    window_id=window_id,
                    partition_id=partition_id,
                    window_index=window_index,
                    transaction_ids=tuple(txn.transaction_id for txn in window_transactions),
                    arrival_start=start + local_start,
                    arrival_stop_exclusive=start + local_stop,
                    is_partial_tail=is_partial,
                )
            )
            for local_index, transaction in enumerate(window_transactions):
                assignment[transaction.transaction_id] = WindowAssignment(
                    transaction_id=transaction.transaction_id,
                    partition_id=partition_id,
                    window_index=window_index,
                    window_id=window_id,
                    is_partial_tail=is_partial,
                    arrival_ordinal=start + local_start + local_index,
                )

    unique_count = unique_trainable_segment_count
    if unique_count is None:
        unique_count = len({txn.segment_id for txn in transactions})
    tail_segments: set[str] = {
        txn.segment_id
        for txn in ordered
        if assignment[txn.transaction_id].is_partial_tail
    }
    report_order_ids = sorted(
        transactions,
        key=lambda txn: (txn.report_seq, txn.segment_id, txn.transaction_id),
    )
    arrival_ids = [txn.transaction_id for txn in ordered]
    report_ids = [txn.transaction_id for txn in report_order_ids]
    out_of_report_order = sum(
        1 for arrival_id, report_id in zip(arrival_ids, report_ids) if arrival_id != report_id
    )
    return PartitionPlan(
        assignments=assignment,
        windows=windows,
        partial_tail_windows=partial_tail_ids,
        ordered_transaction_ids=[txn.transaction_id for txn in ordered],
        batch_shorter_than_window=unique_count < window_length,
        tail_segment_count=len(tail_segments),
        arrival_order_matches_report=out_of_report_order == 0,
        out_of_report_order_transaction_count=out_of_report_order,
    )


def attach_window_provenance(
    batch: CanonicalBatch,
    plan: PartitionPlan,
) -> None:
    for record in batch.all_records:
        record.window_ids = []
        record.partitions = []
        record.primary_window_id = ""
        record.primary_partition = -1
        assignments = []
        for transaction_id in record.transaction_ids:
            window = plan.assignments.get(transaction_id)
            if window is None:
                raise InputError(f"transaction {transaction_id!r} has no merge-window assignment")
            assignments.append(window)
            record.window_ids.append(window.window_id)
            if window.partition_id not in record.partitions:
                record.partitions.append(window.partition_id)
        assignments.sort(key=lambda item: item.arrival_ordinal)
        if assignments:
            record.window_ids = [item.window_id for item in assignments]
            record.partitions = sorted({item.partition_id for item in assignments})
            retained = next(
                (item for item in assignments if item.transaction_id == record.retained_transaction_id),
                assignments[0],
            )
            record.primary_window_id = retained.window_id
            record.primary_partition = retained.partition_id
            if any(item.is_partial_tail for item in assignments) and "partial_tail_window" not in record.disposition_tags:
                record.disposition_tags.append("partial_tail_window")
            if plan.batch_shorter_than_window and "batch_shorter_than_window" not in record.disposition_tags:
                record.disposition_tags.append("batch_shorter_than_window")
