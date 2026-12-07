"""目录与节点负载统计、倾斜度评估（业务要求 2）。"""

from __future__ import annotations

from .models import DirectoryStat, NodeStat, ReplicaRecord


def directory_statistics(records: tuple[ReplicaRecord, ...]) -> dict[str, DirectoryStat]:
    counts: dict[str, int] = {}
    bytes_by_directory: dict[str, int] = {}
    for record in records:
        counts[record.directory_label] = counts.get(record.directory_label, 0) + 1
        bytes_by_directory[record.directory_label] = (
            bytes_by_directory.get(record.directory_label, 0) + record.size_bytes
        )
    return {
        label: DirectoryStat(
            directory_label=label,
            replica_count=counts[label],
            total_bytes=bytes_by_directory[label],
        )
        for label in sorted(counts)
    }


def node_statistics(
    records: tuple[ReplicaRecord, ...], node_by_replica: dict[str, str]
) -> dict[str, NodeStat]:
    counts: dict[str, int] = {}
    bytes_by_node: dict[str, int] = {}
    ids_by_node: dict[str, list[str]] = {}
    for record in records:
        node = node_by_replica[record.replica_id]
        counts[node] = counts.get(node, 0) + 1
        bytes_by_node[node] = bytes_by_node.get(node, 0) + record.size_bytes
        ids_by_node.setdefault(node, []).append(record.replica_id)
    return {
        node: NodeStat(
            node=node,
            replica_count=counts[node],
            replica_ids=tuple(sorted(ids_by_node[node])),
            total_bytes=bytes_by_node[node],
        )
        for node in sorted(counts)
    }


def max_average_ratio(values: dict[str, int]) -> tuple[float, str, float]:
    """返回 最大/平均 负载比、最大负载对象、平均负载。"""

    if not values:
        raise ValueError("空集合无法计算负载比")
    total = sum(values.values())
    average = total / len(values)
    heaviest = max(values, key=lambda key: (values[key], key))
    ratio = values[heaviest] / average if average > 0 else 0.0
    return ratio, heaviest, average


def evaluate_skew(directory_stats: dict[str, DirectoryStat]) -> dict[str, object]:
    """同时评估字节与记录数两个维度的分区倾斜度。"""

    bytes_by_directory = {label: stat.total_bytes for label, stat in directory_stats.items()}
    counts_by_directory = {
        label: stat.replica_count for label, stat in directory_stats.items()
    }
    byte_ratio, byte_heaviest, byte_average = max_average_ratio(bytes_by_directory)
    count_ratio, count_heaviest, count_average = max_average_ratio(counts_by_directory)

    aligned = byte_heaviest == count_heaviest
    if aligned:
        dominant_dimension = "一致"
    else:
        dominant_dimension = "字节倾斜" if byte_ratio >= count_ratio else "条数倾斜"

    return {
        "partition_count": len(directory_stats),
        "total_bytes": sum(bytes_by_directory.values()),
        "total_replicas": sum(counts_by_directory.values()),
        "byte_skew_ratio": byte_ratio,
        "byte_heaviest_directory": byte_heaviest,
        "byte_average": byte_average,
        "count_skew_ratio": count_ratio,
        "count_heaviest_directory": count_heaviest,
        "count_average": count_average,
        "dimensions_aligned": aligned,
        "dominant_dimension": dominant_dimension,
    }
