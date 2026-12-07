"""Dependency graph construction and NumPy-backed matrix statistics."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

import numpy as np

from .model import Operation, Schedule
from .versions import build_version_chains, visible_version_at_timestamp


DEPENDENCY_LABELS = {
    "WR": "write-read",
    "RW": "read-write",
    "WW": "write-write",
}


def _operation_payload(
    operation: Operation | None,
    *,
    role: str = "from",
) -> dict[str, Any] | None:
    if operation is None:
        return None
    return {
        role: {
            "schedule_index": operation.schedule_index,
            "tx_op_index": operation.tx_op_index,
            "tx_id": operation.tx_id,
            "type": operation.op_type,
            "object_key": operation.object_key,
            "timestamp": operation.timestamp,
        }
    }


def _edge_key(edge: dict[str, Any]) -> tuple[Any, ...]:
    return (
        edge["from_tx"],
        edge["to_tx"],
        edge["dependency_type"],
        edge["object_key"],
        edge["from_op_index"],
        edge["to_op_index"],
        edge["direct"],
        tuple(edge["intermediate_versions"]),
    )


def _make_edge(
    *,
    from_tx: str,
    to_tx: str,
    dependency_type: str,
    object_key: str,
    from_operation: Operation,
    to_operation: Operation,
    direct: bool,
    intermediate_versions: Iterable[int] = (),
    explanation: str,
) -> dict[str, Any]:
    intermediate = tuple(intermediate_versions)
    return {
        "from_tx": from_tx,
        "to_tx": to_tx,
        "dependency_type": dependency_type,
        "dependency_label": DEPENDENCY_LABELS[dependency_type],
        "object_key": object_key,
        "from_op_index": from_operation.tx_op_index,
        "to_op_index": to_operation.tx_op_index,
        "direct": direct,
        "indirect": not direct,
        "intermediate_versions": list(intermediate),
        "from_operation": _operation_payload(from_operation, role="from")["from"],
        "to_operation": _operation_payload(to_operation, role="to")["to"],
        "explanation": explanation,
    }


def build_dependencies(
    schedule: Schedule,
    active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    active = set(active_tx_ids) if active_tx_ids is not None else set(schedule.tx_by_id)
    chain_data = build_version_chains(schedule, active)
    chains = chain_data["version_chains"]
    read_bindings = chain_data["read_bindings"]
    tx_by_id = schedule.tx_by_id

    operations_by_tx_op: dict[tuple[str, int], Operation] = {
        (operation.tx_id, operation.tx_op_index): operation
        for operation in schedule.operation_order
    }
    edges: list[dict[str, Any]] = []

    for (tx_id, object_key), binding in sorted(read_bindings.items()):
        if binding["version_no"] == 0:
            continue
        writer_tx = binding["writer_tx"]
        if writer_tx != tx_id and writer_tx in active:
            chain = chains[object_key]
            version = chain["versions"][binding["version_no"] - 1]
            writer_op = operations_by_tx_op[(writer_tx, version["first_write_tx_op_index"])]
            reader_op = operations_by_tx_op[(tx_id, binding["first_read_tx_op_index"])]
            edges.append(
                _make_edge(
                    from_tx=writer_tx,
                    to_tx=tx_id,
                    dependency_type="WR",
                    object_key=object_key,
                    from_operation=writer_op,
                    to_operation=reader_op,
                    direct=True,
                    explanation=(
                        f"{tx_id} 的读操作 {binding['first_read_tx_op_index']} 读取了 "
                        f"{writer_tx} 的版本 v{binding['version_no']}。"
                    ),
                )
            )

    for object_key, chain in sorted(chains.items()):
        versions = chain["versions"]
        for left_index, left in enumerate(versions):
            for right_index in range(left_index + 1, len(versions)):
                right = versions[right_index]
                if left["writer_tx"] == right["writer_tx"]:
                    continue
                left_op = operations_by_tx_op[(left["writer_tx"], left["first_write_tx_op_index"])]
                right_op = operations_by_tx_op[(right["writer_tx"], right["first_write_tx_op_index"])]
                intermediate = [
                    version["version_no"] for version in versions[left_index + 1 : right_index]
                ]
                direct = right_index == left_index + 1
                edges.append(
                    _make_edge(
                        from_tx=left["writer_tx"],
                        to_tx=right["writer_tx"],
                        dependency_type="WW",
                        object_key=object_key,
                        from_operation=left_op,
                        to_operation=right_op,
                        direct=direct,
                        intermediate_versions=intermediate,
                        explanation=(
                            f"{left['writer_tx']} 的 v{left['version_no']} 后续被 "
                            f"{right['writer_tx']} 的 v{right['version_no']} 覆盖"
                            + ("（直接覆盖）。" if direct else f"，中间跨越版本 {intermediate}。")
                        ),
                    )
                )

    for (tx_id, object_key), binding in sorted(read_bindings.items()):
        if binding["version_no"] == 0:
            continue
        chain = chains[object_key]
        versions = chain["versions"]
        base_index = binding["version_no"] - 1
        reader_op = operations_by_tx_op[(tx_id, binding["first_read_tx_op_index"])]
        for later_index in range(base_index + 1, len(versions)):
            later = versions[later_index]
            if later["writer_tx"] == tx_id or later["writer_tx"] not in active:
                continue
            later_op = operations_by_tx_op[(later["writer_tx"], later["first_write_tx_op_index"])]
            intermediate = [
                version["version_no"] for version in versions[base_index + 1 : later_index]
            ]
            direct = later_index == base_index + 1
            edges.append(
                _make_edge(
                    from_tx=tx_id,
                    to_tx=later["writer_tx"],
                    dependency_type="RW",
                    object_key=object_key,
                    from_operation=reader_op,
                    to_operation=later_op,
                    direct=direct,
                    intermediate_versions=intermediate,
                    explanation=(
                        f"{tx_id} 在调度位置 {reader_op.schedule_index} 读取 v{binding['version_no']}，"
                        f"{later['writer_tx']} 随后写入 v{later['version_no']}"
                        + ("（紧邻下一版本）。" if direct else f"，中间存在版本 {intermediate}。")
                    ),
                )
            )

    unique_edges: dict[tuple[Any, ...], dict[str, Any]] = {}
    for edge in edges:
        unique_edges.setdefault(_edge_key(edge), edge)
    sorted_edges = sorted(
        unique_edges.values(),
        key=lambda edge: (
            edge["from_tx"],
            edge["to_tx"],
            edge["dependency_type"],
            edge["object_key"],
            edge["from_op_index"],
            edge["to_op_index"],
            not edge["direct"],
            edge["intermediate_versions"],
        ),
    )
    for index, edge in enumerate(sorted_edges, start=1):
        edge["edge_id"] = f"E{index:04d}"

    summary = {
        "edge_count": len(sorted_edges),
        "by_type": dict(sorted(Counter(edge["dependency_type"] for edge in sorted_edges).items())),
        "direct_count": sum(edge["direct"] for edge in sorted_edges),
        "indirect_count": sum(edge["indirect"] for edge in sorted_edges),
        "object_count": len(chains),
        "read_binding_count": len(read_bindings),
    }
    return {
        **chain_data,
        "edges": sorted_edges,
        "dependency_summary": summary,
        "timestamp_version_lookup": {
            object_key: {
                str(operation.timestamp): visible_version_at_timestamp(chain, operation.timestamp)
                for operation in sorted(schedule.transactions, key=lambda tx: (tx.timestamp, tx.tx_id))
            }
            for object_key, chain in sorted(chains.items())
        },
    }


def matrix_statistics(
    schedule: Schedule,
    edges: list[dict[str, Any]],
    active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    active = set(active_tx_ids) if active_tx_ids is not None else set(schedule.tx_by_id)
    transactions = sorted(
        (tx for tx in schedule.transactions if tx.tx_id in active),
        key=lambda tx: (tx.timestamp, tx.tx_id),
    )
    tx_ids = [tx.tx_id for tx in transactions]
    index = {tx_id: position for position, tx_id in enumerate(tx_ids)}
    objects = sorted(
        {
            operation.object_key
            for tx in transactions
            for operation in tx.operations
        }
    )
    object_index = {object_key: position for position, object_key in enumerate(objects)}

    incidence = np.zeros((len(tx_ids), len(objects) or 1), dtype=np.int8)
    for tx in transactions:
        for operation in tx.operations:
            column = object_index[operation.object_key]
            if operation.op_type == "READ":
                incidence[index[tx.tx_id], column] |= 1
            else:
                incidence[index[tx.tx_id], column] |= 2

    all_edges = np.zeros((len(tx_ids) or 1, len(tx_ids) or 1), dtype=np.int16)
    type_matrices = {
        dependency_type: np.zeros_like(all_edges)
        for dependency_type in ("WR", "RW", "WW")
    }
    for edge in edges:
        if edge["from_tx"] not in index or edge["to_tx"] not in index:
            continue
        source = index[edge["from_tx"]]
        target = index[edge["to_tx"]]
        all_edges[source, target] += 1
        type_matrices[edge["dependency_type"]][source, target] += 1

    adjacency = (all_edges > 0).astype(np.int8)
    reachability = adjacency.copy()
    for _ in range(max(0, len(tx_ids) - 1)):
        closure = (reachability @ adjacency > 0).astype(np.int8)
        updated = reachability | closure
        if np.array_equal(updated, reachability):
            break
        reachability = updated

    if tx_ids:
        weak_adjacency = (adjacency | adjacency.T) > 0
        seen = np.zeros(len(tx_ids), dtype=bool)
        components: list[list[str]] = []
        for start in range(len(tx_ids)):
            if seen[start]:
                continue
            stack = [start]
            seen[start] = True
            component: list[str] = []
            while stack:
                node = stack.pop()
                component.append(tx_ids[node])
                neighbours = np.flatnonzero(weak_adjacency[node])
                for neighbour in neighbours:
                    if not seen[neighbour]:
                        seen[neighbour] = True
                        stack.append(int(neighbour))
            components.append(sorted(component))
        weak_components = sorted(components, key=lambda component: (tx_ids.index(component[0]), component))
    else:
        weak_components = []

    return {
        "transaction_order": tx_ids,
        "object_order": objects,
        "read_write_incidence": {
            "rows": tx_ids,
            "columns": objects,
            "values": incidence[:, : len(objects)].tolist() if objects else [],
            "legend": {"0": "none", "1": "read", "2": "write", "3": "read+write"},
        },
        "dependency_matrix": all_edges[: len(tx_ids), : len(tx_ids)].tolist(),
        "dependency_type_matrices": {
            key: value[: len(tx_ids), : len(tx_ids)].tolist()
            for key, value in type_matrices.items()
        },
        "reachability_matrix": reachability[: len(tx_ids), : len(tx_ids)].tolist(),
        "weak_components": weak_components,
        "statistics": {
            "transaction_count": len(tx_ids),
            "object_count": len(objects),
            "read_count": sum(op.op_type == "READ" for tx in transactions for op in tx.operations),
            "write_count": sum(op.op_type == "WRITE" for tx in transactions for op in tx.operations),
            "merged_read_entries": sum(len(tx.read_set) for tx in transactions),
            "merged_write_entries": sum(len(tx.write_set) for tx in transactions),
            "max_fan_out": int(all_edges.max()) if all_edges.size else 0,
        },
    }


def build_schedule_report(
    schedule: Schedule,
    active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    active = set(active_tx_ids) if active_tx_ids is not None else set(schedule.tx_by_id)
    dependency_data = build_dependencies(schedule, active)
    return {
        "schedule_id": schedule.schedule_id,
        "seed": schedule.seed,
        "scenario": schedule.scenario,
        "notes": list(schedule.notes),
        "application_ids": sorted({tx.application_id for tx in schedule.transactions}),
        "active_tx_ids": sorted(active),
        "transactions": [
            tx.to_normalized_dict()
            for tx in sorted(schedule.transactions, key=lambda tx: (tx.timestamp, tx.tx_id))
        ],
        "operation_order": [operation.to_dict() for operation in schedule.operation_order],
        "version_chains": dependency_data["version_chains"],
        "visibility_table": dependency_data["visibility_table"],
        "timestamp_version_lookup": dependency_data["timestamp_version_lookup"],
        "dependencies": dependency_data["edges"],
        "dependency_summary": dependency_data["dependency_summary"],
        "matrix_statistics": matrix_statistics(schedule, dependency_data["edges"], active),
    }
