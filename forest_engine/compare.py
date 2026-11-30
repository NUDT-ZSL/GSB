"""Batch/group/node comparison between compiled and interpreted executions."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from .result import ExecutionResult, canonical_key, make_group_label


def _same_value(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def _group_map(groups: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {canonical_key(group["group_key"]): group for group in groups}


def _difference(
    *,
    batch_index: Any,
    group_key: Any,
    group_label: Any,
    node_id: str,
    field: str,
    left_value: Any,
    right_value: Any,
    row: Any = None,
    occurrence: Any = None,
) -> Dict[str, Any]:
    result = {
        "batch_index": batch_index,
        "group_key": group_key,
        "group_label": group_label,
        "node_id": node_id,
        "field": field,
        "compiled_value": left_value,
        "interpreted_value": right_value,
    }
    if row is not None:
        result["row_index"] = row
    if occurrence is not None:
        result["occurrence"] = occurrence
    return result


def _compare_group_payloads(
    differences: List[Dict[str, Any]],
    *,
    batch_index: Any,
    left_groups: List[Dict[str, Any]],
    right_groups: List[Dict[str, Any]],
    aggregate_ids: List[str],
) -> int:
    left_map = _group_map(left_groups)
    right_map = _group_map(right_groups)
    compared = 0
    for key in sorted(set(left_map) | set(right_map)):
        compared += 1
        left_group = left_map.get(key)
        right_group = right_map.get(key)
        group_key = (
            left_group["group_key"] if left_group is not None else right_group["group_key"]
        )
        group_label = (
            left_group.get("group_label")
            if left_group is not None
            else right_group.get("group_label")
        )
        default_node = aggregate_ids[0] if aggregate_ids else "group_by"
        if left_group is None or right_group is None:
            differences.append(
                _difference(
                    batch_index=batch_index,
                    group_key=group_key,
                    group_label=group_label,
                    node_id=default_node,
                    field="group_presence",
                    left_value=left_group,
                    right_value=right_group,
                )
            )
            continue

        for aggregate_id in aggregate_ids:
            left_inc = left_group.get("increments", {}).get(aggregate_id)
            right_inc = right_group.get("increments", {}).get(aggregate_id)
            if left_inc is None or right_inc is None:
                differences.append(
                    _difference(
                        batch_index=batch_index,
                        group_key=group_key,
                        group_label=group_label,
                        node_id=aggregate_id,
                        field=f"increments.{aggregate_id}",
                        left_value=left_inc,
                        right_value=right_inc,
                    )
                )
                continue
            for field in ("rows_seen", "non_null", "null_count", "sum", "value"):
                if not _same_value(left_inc.get(field), right_inc.get(field)):
                    differences.append(
                        _difference(
                            batch_index=batch_index,
                            group_key=group_key,
                            group_label=group_label,
                            node_id=aggregate_id,
                            field=f"increments.{aggregate_id}.{field}",
                            left_value=left_inc.get(field),
                            right_value=right_inc.get(field),
                        )
                    )
            if not _same_value(
                left_group.get("cumulative", {}).get(aggregate_id),
                right_group.get("cumulative", {}).get(aggregate_id),
            ):
                differences.append(
                    _difference(
                        batch_index=batch_index,
                        group_key=group_key,
                        group_label=group_label,
                        node_id=aggregate_id,
                        field=f"cumulative.{aggregate_id}",
                        left_value=left_group.get("cumulative", {}).get(aggregate_id),
                        right_value=right_group.get("cumulative", {}).get(aggregate_id),
                    )
                )
    return compared


def _trace_key_index(traces: List[Dict[str, Any]]):
    grouped: Dict[Any, List[Any]] = {}
    for entry in traces:
        key = (entry.get("row"), entry.get("node_id"))
        grouped.setdefault(key, []).append(entry.get("value"))
    return grouped


def _group_for_row(
    execution: ExecutionResult, batch_offset: int, row: Any
) -> Optional[List[Any]]:
    if batch_offset >= len(execution.row_groups):
        return None
    return execution.row_groups[batch_offset].get(row)


def _compare_traces(
    differences: List[Dict[str, Any]],
    *,
    batch_index: int,
    batch_offset: int,
    left: ExecutionResult,
    right: ExecutionResult,
) -> None:
    if batch_offset >= len(left.batch_traces) or batch_offset >= len(right.batch_traces):
        return
    left_traces = left.batch_traces[batch_offset]
    right_traces = right.batch_traces[batch_offset]
    left_index = _trace_key_index(left_traces)
    right_index = _trace_key_index(right_traces)
    for key in sorted(
        set(left_index) | set(right_index),
        key=lambda item: (
            item[0] is None,
            item[0] if item[0] is not None else -1,
            str(item[1]),
        ),
    ):
        row_index, node_id = key
        group_key = _group_for_row(left, batch_offset, row_index)
        if group_key is None:
            group_key = _group_for_row(right, batch_offset, row_index)
        left_values = left_index.get(key, [])
        right_values = right_index.get(key, [])
        if len(left_values) != len(right_values):
            differences.append(
                _difference(
                    batch_index=batch_index,
                    group_key=group_key,
                    group_label=None,
                    node_id=str(node_id),
                    field="trace_evaluation_count",
                    left_value=len(left_values),
                    right_value=len(right_values),
                    row=row_index,
                )
            )
        for occurrence, (left_value, right_value) in enumerate(
            zip(left_values, right_values)
        ):
            if not _same_value(left_value, right_value):
                differences.append(
                    _difference(
                        batch_index=batch_index,
                        group_key=group_key,
                        group_label=None,
                        node_id=str(node_id),
                        field="trace_value",
                        left_value=left_value,
                        right_value=right_value,
                        row=row_index,
                        occurrence=occurrence,
                    )
                )


def _compare_counts(
    differences: List[Dict[str, Any]],
    *,
    batch_index: int,
    batch_offset: int,
    left: ExecutionResult,
    right: ExecutionResult,
    node_ids: List[str],
) -> None:
    left_counts = (
        left.batch_counts[batch_offset]
        if batch_offset < len(left.batch_counts)
        else {}
    )
    right_counts = (
        right.batch_counts[batch_offset]
        if batch_offset < len(right.batch_counts)
        else {}
    )
    for node_id in node_ids:
        left_value = int(left_counts.get(node_id, 0))
        right_value = int(right_counts.get(node_id, 0))
        if left_value != right_value:
            differences.append(
                _difference(
                    batch_index=batch_index,
                    group_key=None,
                    group_label=None,
                    node_id=node_id,
                    field="batch_evaluation_count",
                    left_value=left_value,
                    right_value=right_value,
                )
            )


def _compare_final_groups(
    differences: List[Dict[str, Any]],
    *,
    left_groups: List[Dict[str, Any]],
    right_groups: List[Dict[str, Any]],
    aggregate_ids: List[str],
) -> int:
    if not aggregate_ids:
        return 0
    left_map = _group_map(left_groups)
    right_map = _group_map(right_groups)
    compared = 0
    for key in sorted(set(left_map) | set(right_map)):
        compared += 1
        left_group = left_map.get(key)
        right_group = right_map.get(key)
        group_key = (
            left_group["group_key"] if left_group is not None else right_group["group_key"]
        )
        group_label = (
            left_group.get("group_label")
            if left_group is not None
            else right_group.get("group_label")
        )
        default_node = aggregate_ids[0] if aggregate_ids else "result"
        if left_group is None or right_group is None:
            differences.append(
                _difference(
                    batch_index="final",
                    group_key=group_key,
                    group_label=group_label,
                    node_id=default_node,
                    field="final_group_presence",
                    left_value=left_group,
                    right_value=right_group,
                )
            )
            continue
        left_node_values = left_group.get("node_values", {})
        right_node_values = right_group.get("node_values", {})
        for aggregate_id in aggregate_ids:
            if not _same_value(
                left_node_values.get(aggregate_id),
                right_node_values.get(aggregate_id),
            ):
                differences.append(
                    _difference(
                        batch_index="final",
                        group_key=group_key,
                        group_label=group_label,
                        node_id=aggregate_id,
                        field=f"result.node_values.{aggregate_id}",
                        left_value=left_node_values.get(aggregate_id),
                        right_value=right_node_values.get(aggregate_id),
                    )
                )
        left_values = left_group.get("values", {})
        right_values = right_group.get("values", {})
        for name in sorted(set(left_values) | set(right_values)):
            if not _same_value(left_values.get(name), right_values.get(name)):
                differences.append(
                    _difference(
                        batch_index="final",
                        group_key=group_key,
                        group_label=group_label,
                        node_id=default_node,
                        field=f"result.values.{name}",
                        left_value=left_values.get(name),
                        right_value=right_values.get(name),
                    )
                )
    return compared


def _node_ids(payload: Dict[str, Any], fallback: List[str]) -> List[str]:
    values = payload.get("node_evaluations", {})
    if values:
        return sorted(values)
    return list(fallback)


def compare_executions(
    compiled: ExecutionResult,
    interpreted: ExecutionResult,
    *,
    left_label: str = "compiled",
    right_label: str = "interpreted",
) -> Dict[str, Any]:
    left_payload = compiled.to_dict()
    right_payload = interpreted.to_dict()
    differences: List[Dict[str, Any]] = []
    left_nodes = _node_ids(left_payload, [])
    right_nodes = _node_ids(right_payload, [])
    node_ids = sorted(set(left_nodes) | set(right_nodes))
    aggregate_ids = sorted(
        set(left_payload.get("aggregate_ids", []))
        | set(right_payload.get("aggregate_ids", []))
    )
    left_batches = left_payload.get("batches", [])
    right_batches = right_payload.get("batches", [])
    batches_compared = max(len(left_batches), len(right_batches))
    groups_compared = 0

    if len(left_batches) != len(right_batches):
        differences.append(
            _difference(
                batch_index="batch_count",
                group_key=None,
                group_label=None,
                node_id="batch_count",
                field="batch_count",
                left_value=len(left_batches),
                right_value=len(right_batches),
            )
        )

    for batch_offset in range(batches_compared):
        left_batch = left_batches[batch_offset] if batch_offset < len(left_batches) else None
        right_batch = right_batches[batch_offset] if batch_offset < len(right_batches) else None
        batch_index = (
            left_batch["batch_index"]
            if left_batch is not None
            else right_batch["batch_index"]
        )
        if left_batch is None or right_batch is None:
            differences.append(
                _difference(
                    batch_index=batch_index,
                    group_key=None,
                    group_label=None,
                    node_id="batch",
                    field="batch_presence",
                    left_value=left_batch,
                    right_value=right_batch,
                )
            )
            continue
        for field in ("batch_rows", "filtered_rows", "is_tail"):
            if not _same_value(left_batch.get(field), right_batch.get(field)):
                differences.append(
                    _difference(
                        batch_index=batch_index,
                        group_key=None,
                        group_label=None,
                        node_id="batch",
                        field=field,
                        left_value=left_batch.get(field),
                        right_value=right_batch.get(field),
                    )
                )
        groups_compared += _compare_group_payloads(
            differences,
            batch_index=batch_index,
            left_groups=left_batch.get("groups", []),
            right_groups=right_batch.get("groups", []),
            aggregate_ids=aggregate_ids,
        )
        _compare_traces(
            differences,
            batch_index=batch_index,
            batch_offset=batch_offset,
            left=compiled,
            right=interpreted,
        )
        _compare_counts(
            differences,
            batch_index=batch_index,
            batch_offset=batch_offset,
            left=compiled,
            right=interpreted,
            node_ids=node_ids,
        )

    final_groups_compared = _compare_final_groups(
        differences,
        left_groups=left_payload.get("result", []),
        right_groups=right_payload.get("result", []),
        aggregate_ids=aggregate_ids,
    ) if isinstance(left_payload.get("result"), list) and isinstance(right_payload.get("result"), list) else 0
    groups_compared += final_groups_compared

    for node_id in node_ids:
        left_value = int(left_payload.get("node_evaluations", {}).get(node_id, 0))
        right_value = int(right_payload.get("node_evaluations", {}).get(node_id, 0))
        if left_value != right_value:
            differences.append(
                _difference(
                    batch_index="total",
                    group_key=None,
                    group_label=None,
                    node_id=node_id,
                    field="total_evaluation_count",
                    left_value=left_value,
                    right_value=right_value,
                )
            )

    return {
        "ok": not differences,
        "code": "OK" if not differences else "E_MISMATCH",
        "left_path": compiled.path,
        "right_path": interpreted.path,
        "left_label": left_label,
        "right_label": right_label,
        "batches_compared": batches_compared,
        "groups_compared": groups_compared,
        "nodes_compared": len(node_ids),
        "node_ids": node_ids,
        "aggregate_ids": aggregate_ids,
        "differences": differences,
    }
