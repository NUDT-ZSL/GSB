"""加盐子分区拆分方案（业务要求 4）。"""

from __future__ import annotations

import hashlib

from .config import MAX_SUBPARTITIONS
from .models import DirectoryEstimate, OverloadDecision, ReplicaRecord, SubPartition


def salted_bucket(replica_id: str, directory_label: str, salt: str, bucket_count: int) -> int:
    """以 目录盐 + 副本标识 的稳定哈希决定子分区桶号。"""

    payload = f"{salt}|{directory_label}|{replica_id}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return int(digest, 16) % bucket_count


def choose_subpartition_count(effective_bytes: int, average_bytes: float) -> int:
    """按相对平均负载的倍数确定子分区数量，结果确定且有上下界。"""

    if average_bytes <= 0:
        return 1
    target = round(effective_bytes / average_bytes)
    return max(1, min(MAX_SUBPARTITIONS, target))


def identify_overloaded(
    estimates: dict[str, DirectoryEstimate],
    true_average_bytes: float,
    threshold: float,
) -> tuple[OverloadDecision, ...]:
    """基于估算（低置信目录已覆盖为真值）识别过载目录。"""

    decisions: list[OverloadDecision] = []
    for label in sorted(estimates):
        estimate = estimates[label]
        ratio = estimate.effective_bytes / true_average_bytes
        if ratio >= threshold:
            decisions.append(
                OverloadDecision(
                    directory_label=label,
                    true_bytes=estimate.true_bytes,
                    effective_bytes=estimate.effective_bytes,
                    low_confidence=estimate.low_confidence,
                    ratio_to_average=ratio,
                    subpartition_count=choose_subpartition_count(
                        estimate.effective_bytes, true_average_bytes
                    ),
                )
            )
    return tuple(decisions)


def build_split_plan(
    records: tuple[ReplicaRecord, ...],
    decisions: tuple[OverloadDecision, ...],
    salt: str,
) -> dict[str, tuple[SubPartition, ...]]:
    """为每个过载目录生成确定的子分区集合。"""

    decisions_by_directory = {decision.directory_label: decision for decision in decisions}
    buckets: dict[str, dict[int, list[ReplicaRecord]]] = {
        label: {index: [] for index in range(decision.subpartition_count)}
        for label, decision in decisions_by_directory.items()
    }
    for record in records:
        label = record.directory_label
        if label not in buckets:
            continue
        bucket_count = decisions_by_directory[label].subpartition_count
        bucket_index = salted_bucket(record.replica_id, label, salt, bucket_count)
        buckets[label][bucket_index].append(record)

    plan: dict[str, tuple[SubPartition, ...]] = {}
    for label in sorted(buckets):
        subpartitions: list[SubPartition] = []
        for bucket_index, bucket_records in sorted(buckets[label].items()):
            ordered = sorted(bucket_records, key=lambda item: item.replica_id)
            total_bytes = sum(item.size_bytes for item in ordered)
            subpartition_id = f"{label}#sp{bucket_index:02d}"
            subpartitions.append(
                SubPartition(
                    subpartition_id=subpartition_id,
                    directory_label=label,
                    bucket_index=bucket_index,
                    replica_ids=tuple(item.replica_id for item in ordered),
                    replica_count=len(ordered),
                    total_bytes=total_bytes,
                )
            )
        plan[label] = tuple(subpartitions)
    return plan


def partition_level_balance(
    records: tuple[ReplicaRecord, ...],
    split_plan: dict[str, tuple[SubPartition, ...]],
) -> dict[str, float]:
    """对比拆分前的目录分区与拆分后的全部分区的最大/平均字节比。"""

    before_bytes: dict[str, int] = {}
    for record in records:
        before_bytes[record.directory_label] = (
            before_bytes.get(record.directory_label, 0) + record.size_bytes
        )
    after_bytes: dict[str, int] = {}
    for label, subpartitions in split_plan.items():
        for subpartition in subpartitions:
            after_bytes[subpartition.subpartition_id] = subpartition.total_bytes
    for label, total in before_bytes.items():
        if label not in split_plan:
            after_bytes[label] = total

    before_ratio = max(before_bytes.values()) / (sum(before_bytes.values()) / len(before_bytes))
    after_ratio = max(after_bytes.values()) / (sum(after_bytes.values()) / len(after_bytes))
    return {
        "before_partition_count": float(len(before_bytes)),
        "after_partition_count": float(len(after_bytes)),
        "before_max_avg_ratio": before_ratio,
        "after_max_avg_ratio": after_ratio,
        "strictly_improved": after_ratio < before_ratio,
    }
