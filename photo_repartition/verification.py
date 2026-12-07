"""副本唯一归属、迁移变化与守恒核对（业务要求 5、6）。"""

from __future__ import annotations

from .models import ReplicaMove, ReplicaRecord, SubPartition


def verify_unique_assignment(
    records: tuple[ReplicaRecord, ...], final_node_by_replica: dict[str, str]
) -> dict[str, object]:
    """检查每个副本恰好出现一次，能够检出缺失与重复。"""

    expected_ids = [record.replica_id for record in records]
    assigned_ids = list(final_node_by_replica.keys())
    expected_set = set(expected_ids)
    assigned_set = set(assigned_ids)

    seen: set[str] = set()
    duplicates: list[str] = []
    for replica_id in assigned_ids:
        if replica_id in seen:
            duplicates.append(replica_id)
        seen.add(replica_id)

    missing = sorted(expected_set - assigned_set)
    unexpected = sorted(assigned_set - expected_set)
    return {
        "expected_count": len(expected_ids),
        "assigned_count": len(assigned_ids),
        "unique_assigned_count": len(assigned_set),
        "missing_replica_ids": tuple(missing),
        "unexpected_replica_ids": tuple(unexpected),
        "duplicate_replica_ids": tuple(sorted(set(duplicates))),
        "exactly_once": not missing and not unexpected and not duplicates
        and len(assigned_ids) == len(expected_ids),
    }


def build_change_set(
    records: tuple[ReplicaRecord, ...],
    initial_node_by_replica: dict[str, str],
    final_node_by_replica: dict[str, str],
) -> dict[str, object]:
    """生成迁移清单，并确认未迁移副本归属保持不变。"""

    moves: list[ReplicaMove] = []
    unchanged_ids: list[str] = []
    for record in sorted(records, key=lambda item: item.replica_id):
        old_node = initial_node_by_replica[record.replica_id]
        new_node = final_node_by_replica[record.replica_id]
        if old_node == new_node:
            unchanged_ids.append(record.replica_id)
        else:
            moves.append(
                ReplicaMove(
                    replica_id=record.replica_id,
                    file_path=record.file_path,
                    directory_label=record.directory_label,
                    old_node=old_node,
                    new_node=new_node,
                )
            )
    return {
        "moves": tuple(moves),
        "unchanged_replica_ids": tuple(unchanged_ids),
        "move_count": len(moves),
        "unchanged_count": len(unchanged_ids),
    }


def verify_split_conservation(
    records: tuple[ReplicaRecord, ...], split_plan: dict[str, tuple[SubPartition, ...]]
) -> dict[str, object]:
    """核对被拆分目录的副本在子分区间不重不漏且字节守恒。"""

    details: dict[str, dict[str, object]] = {}
    all_conserved = True
    for label, subpartitions in sorted(split_plan.items()):
        source_ids = {
            record.replica_id
            for record in records
            if record.directory_label == label
        }
        split_ids = [
            replica_id
            for subpartition in subpartitions
            for replica_id in subpartition.replica_ids
        ]
        split_id_set = set(split_ids)
        source_bytes = sum(
            record.size_bytes
            for record in records
            if record.directory_label == label
        )
        split_bytes = sum(subpartition.total_bytes for subpartition in subpartitions)
        no_duplicates = len(split_ids) == len(split_id_set)
        no_missing = split_id_set == source_ids
        bytes_conserved = source_bytes == split_bytes
        conserved = no_duplicates and no_missing and bytes_conserved
        all_conserved = all_conserved and conserved
        details[label] = {
            "source_replica_count": len(source_ids),
            "split_replica_count": len(split_ids),
            "source_bytes": source_bytes,
            "split_bytes": split_bytes,
            "no_duplicates": no_duplicates,
            "no_missing": no_missing,
            "bytes_conserved": bytes_conserved,
            "conserved": conserved,
        }
    return {"all_conserved": all_conserved, "details": details}


def verify_byte_conservation(
    initial_load: dict[str, int], final_load: dict[str, int]
) -> dict[str, object]:
    """核对重分区前后所有节点总字节一致。"""

    before_total = sum(initial_load.values())
    after_total = sum(final_load.values())
    return {
        "before_total_bytes": before_total,
        "after_total_bytes": after_total,
        "conserved": before_total == after_total,
    }
