"""重分区计划执行与确定性节点分配（业务要求 5）。"""

from __future__ import annotations

from .models import AssignmentStep, ReplicaRecord, SubPartition


def _choose_lightest_node(load_by_node: dict[str, int]) -> str:
    return min(load_by_node, key=lambda node: (load_by_node[node], node))


def execute_repartition(
    records: tuple[ReplicaRecord, ...],
    initial_node_by_replica: dict[str, str],
    nodes: tuple[str, ...],
    split_plan: dict[str, tuple[SubPartition, ...]],
) -> dict[str, object]:
    """保留未拆分目录原节点，新子分区按最小负载差补到空闲节点。"""

    split_directories = set(split_plan)
    new_subpartitions = [
        subpartition
        for subpartitions in split_plan.values()
        for subpartition in subpartitions
    ]
    new_subpartitions.sort(
        key=lambda item: (-item.total_bytes, item.directory_label, item.bucket_index)
    )

    load_by_node = {node: 0 for node in nodes}
    node_by_subpartition: dict[str, str] = {}
    steps: list[AssignmentStep] = []

    for record in records:
        if record.directory_label not in split_directories:
            node = initial_node_by_replica[record.replica_id]
            load_by_node[node] += record.size_bytes

    for subpartition in new_subpartitions:
        chosen_node = _choose_lightest_node(load_by_node)
        before = load_by_node[chosen_node]
        load_by_node[chosen_node] += subpartition.total_bytes
        after = load_by_node[chosen_node]
        node_by_subpartition[subpartition.subpartition_id] = chosen_node
        steps.append(
            AssignmentStep(
                subpartition_id=subpartition.subpartition_id,
                directory_label=subpartition.directory_label,
                total_bytes=subpartition.total_bytes,
                chosen_node=chosen_node,
                node_load_before=before,
                node_load_after=after,
            )
        )

    subpartition_by_replica: dict[str, str] = {}
    final_node_by_replica: dict[str, str] = {}
    for record in records:
        label = record.directory_label
        if label in split_directories:
            matched = [
                subpartition
                for subpartition in split_plan[label]
                if record.replica_id in subpartition.replica_ids
            ]
            if len(matched) != 1:
                raise RuntimeError(
                    f"副本 {record.replica_id} 命中子分区数量为 {len(matched)}，违反不重不漏"
                )
            subpartition = matched[0]
            subpartition_by_replica[record.replica_id] = subpartition.subpartition_id
            final_node_by_replica[record.replica_id] = node_by_subpartition[
                subpartition.subpartition_id
            ]
        else:
            subpartition_by_replica[record.replica_id] = label
            final_node_by_replica[record.replica_id] = initial_node_by_replica[
                record.replica_id
            ]

    return {
        "nodes": tuple(nodes),
        "node_by_subpartition": node_by_subpartition,
        "subpartition_by_replica": subpartition_by_replica,
        "final_node_by_replica": final_node_by_replica,
        "assignment_steps": tuple(steps),
        "final_load_by_node": load_by_node,
    }
