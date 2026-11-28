from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from .aggregation import normalize_group_value, numeric_value
from .accounting import ExchangeLedger
from .errors import KernelError
from .model import Catalog
from .partitioning import PartitionManager, join_node
from .planner import AnalysisPlan, QueryPlan
from .spec import AggregateSpec, ColumnRef, GroupSpec, QuerySpec
from .util import canonical_json, group_token, row_bytes, sha256_json


Partials = dict[int, dict[str, dict[str, Any]]]


@dataclass
class QueryExecution:
    query_id: str
    partials: Partials
    result: list[dict[str, Any]]

    def partial_digests(self) -> dict[str, str]:
        return {
            str(node): sha256_json(self.partials.get(node, {}))
            for node in sorted(self.partials)
        }


@dataclass
class IncrementalQueryExecution:
    query_id: str
    partials: Partials
    result: list[dict[str, Any]]
    derived_affected: list[int]
    recomputed_nodes: list[int]
    reused_nodes: list[int]
    affected_match: bool
    affected_details: list[dict[str, Any]]
    reused_partial_digests: dict[str, str]

    def to_audit(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "derived_affected": self.derived_affected,
            "recomputed_nodes": self.recomputed_nodes,
            "reused_nodes": self.reused_nodes,
            "affected_set_match": self.affected_match,
            "affected_details": self.affected_details,
            "reused_partial_digests": self.reused_partial_digests,
        }


def _column_value(row: dict[str, Any], ref: ColumnRef) -> Any:
    return row.get(ref.column)


def _row_id(table: str, row: dict[str, Any]) -> str:
    if table == "fonds":
        return str(row["fonds_no"])
    if table == "cases":
        return str(row["case_id"])
    if table == "files":
        return str(row["file_id"])
    return str(canonical_json(row))


def _initial_partitions(
    manager: PartitionManager,
    table: str,
    rows: list[dict[str, Any]],
    *,
    query_id: str,
) -> dict[int, list[dict[str, Any]]]:
    partitions: dict[int, list[dict[str, Any]]] = {
        node: [] for node in range(manager.nodes)
    }
    for row in rows:
        node = manager.initial_node(table, row, query=query_id)
        partitions[node].append(row)
    return partitions


def _join_key(
    row: dict[str, Any],
    refs: tuple[ColumnRef, ...],
) -> str:
    return canonical_json([_column_value(row, ref) for ref in refs])


def _build_index(
    rows: Iterable[dict[str, Any]],
    refs: tuple[ColumnRef, ...],
) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        index[_join_key(row, refs)].append(row)
    return index


def _local_join(
    left_rows: Iterable[dict[str, Any]],
    right_rows: Iterable[dict[str, Any]],
    query: QuerySpec,
) -> list[dict[str, dict[str, Any]]]:
    ordered_conditions = _ordered_conditions(query)
    index = _build_index(
        right_rows,
        tuple(pair[1] for pair in ordered_conditions),
    )
    joined: list[dict[str, dict[str, Any]]] = []
    for left_row in left_rows:
        key = canonical_json(
            [
                _column_value(left_row, pair[0])
                for pair in ordered_conditions
            ]
        )
        for right_row in index.get(key, ()):
            joined.append(
                {
                    query.from_alias: left_row,
                    query.join.alias: right_row,
                }
            )
    return joined


def _ordered_conditions(query: QuerySpec) -> tuple[tuple[ColumnRef, ColumnRef], ...]:
    ordered: list[tuple[ColumnRef, ColumnRef]] = []
    for first, second in query.join.conditions:
        if first.alias == query.from_alias and second.alias == query.join.alias:
            ordered.append((first, second))
        else:
            ordered.append((second, first))
    return tuple(ordered)


def _group_values(
    joined_row: dict[str, dict[str, Any]],
    groups: tuple[GroupSpec, ...],
) -> tuple[list[Any], dict[str, Any]]:
    values: list[Any] = []
    output: dict[str, Any] = {}
    for group in groups:
        raw = joined_row[group.column.alias][group.column.column]
        value = normalize_group_value(group.normalize, raw)
        values.append(value)
        output[group.name] = value
    return values, output


def _aggregate_values(
    joined_row: dict[str, dict[str, Any]],
    aggregates: tuple[AggregateSpec, ...],
    *,
    query_id: str,
) -> dict[str, int | float]:
    metrics: dict[str, int | float] = {}
    for aggregate in aggregates:
        if aggregate.function == "count":
            if aggregate.column is None:
                metrics[aggregate.name] = 1
            else:
                value = joined_row[aggregate.column.alias][aggregate.column.column]
                metrics[aggregate.name] = 0 if value is None else 1
        elif aggregate.function == "sum":
            assert aggregate.column is not None
            value = joined_row[aggregate.column.alias][aggregate.column.column]
            metrics[aggregate.name] = numeric_value(
                value,
                query=query_id,
                field=aggregate.column.raw,
            )
        else:
            raise KernelError(
                "E_SPEC_AGGREGATE",
                f"unsupported aggregate function '{aggregate.function}'",
                query=query_id,
                field="aggregates",
            )
    return metrics


def aggregate_joined_rows(
    joined_rows: Iterable[dict[str, dict[str, Any]]],
    query: QuerySpec,
) -> dict[str, dict[str, Any]]:
    partial: dict[str, dict[str, Any]] = {}
    for joined_row in joined_rows:
        values, group_output = _group_values(joined_row, query.group_by)
        token = group_token(values)
        entry = partial.get(token)
        if entry is None:
            entry = {
                "group": group_output,
                "metrics": {aggregate.name: 0 for aggregate in query.aggregates},
            }
            partial[token] = entry
        metrics = _aggregate_values(
            joined_row,
            query.aggregates,
            query_id=query.identifier,
        )
        for name, value in metrics.items():
            entry["metrics"][name] += value
    return partial


def merge_partials(
    partials_by_node: dict[int, dict[str, dict[str, Any]]],
    query: QuerySpec,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    merged: dict[str, dict[str, Any]] = {}
    for node in sorted(partials_by_node):
        for token, entry in partials_by_node[node].items():
            target = merged.get(token)
            if target is None:
                target = {
                    "group": dict(entry["group"]),
                    "metrics": dict(entry["metrics"]),
                }
                merged[token] = target
            else:
                for name, value in entry["metrics"].items():
                    target["metrics"][name] += value

    def sort_key(item: tuple[str, dict[str, Any]]) -> str:
        _token, entry = item
        combined = dict(entry["group"])
        combined.update(entry["metrics"])
        return canonical_json(
            [combined.get(name) for name in query.order_by]
        )

    results: list[dict[str, Any]] = []
    for _token, entry in sorted(merged.items(), key=sort_key):
        row = dict(entry["group"])
        row.update(entry["metrics"])
        results.append(row)
    return results, merged


def _execute_full_query(
    plan: QueryPlan,
    catalog: Catalog,
    ledger: ExchangeLedger,
    version: str,
) -> QueryExecution:
    query = plan.query
    manager = plan.partition_manager
    partials: Partials = {}

    if plan.strategy == "broadcast":
        if plan.broadcast_side == "left":
            large_table = query.join.table
            small_table = query.from_table
            large_alias = query.join.alias
            small_alias = query.from_alias
            large_partitions = _initial_partitions(
                manager,
                large_table,
                catalog.table(large_table),
                query_id=query.identifier,
            )
            small_rows = catalog.table(small_table)
            for node in range(manager.nodes):
                for row in small_rows:
                    source_node = manager.initial_node(
                        small_table,
                        row,
                        query=query.identifier,
                    )
                    ledger.add(
                        version=version,
                        query_id=query.identifier,
                        join_id=query.join.identifier,
                        stage=f"broadcast:{small_alias}",
                        mode="broadcast",
                        table=small_table,
                        source_node=source_node,
                        target_node=node,
                        row_id=_row_id(small_table, row),
                        payload=row,
                    )
                large_rows = large_partitions[node]
                joined = (
                    _local_join(large_rows, small_rows, query)
                    if large_alias == query.from_alias
                    else _local_join(small_rows, large_rows, query)
                )
                partials[node] = aggregate_joined_rows(joined, query)
        else:
            large_table = query.from_table
            small_table = query.join.table
            large_alias = query.from_alias
            small_alias = query.join.alias
            large_partitions = _initial_partitions(
                manager,
                large_table,
                catalog.table(large_table),
                query_id=query.identifier,
            )
            small_rows = catalog.table(small_table)
            for node in range(manager.nodes):
                for row in small_rows:
                    source_node = manager.initial_node(
                        small_table,
                        row,
                        query=query.identifier,
                    )
                    ledger.add(
                        version=version,
                        query_id=query.identifier,
                        join_id=query.join.identifier,
                        stage=f"broadcast:{small_alias}",
                        mode="broadcast",
                        table=small_table,
                        source_node=source_node,
                        target_node=node,
                        row_id=_row_id(small_table, row),
                        payload=row,
                    )
                joined = (
                    _local_join(large_partitions[node], small_rows, query)
                    if large_alias == query.from_alias
                    else _local_join(small_rows, large_partitions[node], query)
                )
                partials[node] = aggregate_joined_rows(joined, query)
    else:
        left_rows = catalog.table(query.from_table)
        right_rows = catalog.table(query.join.table)
        left_targets: dict[int, list[tuple[dict[str, Any], int]]] = {
            node: [] for node in range(manager.nodes)
        }
        right_targets: dict[int, list[tuple[dict[str, Any], int]]] = {
            node: [] for node in range(manager.nodes)
        }
        for row in left_rows:
            source = manager.initial_node(
                query.from_table,
                row,
                query=query.identifier,
            )
            target = join_node(
                list(plan.join_columns),
                [_column_value(row, ref) for ref in plan.left_refs],
                manager.nodes,
            )
            left_targets[target].append((row, source))
        for row in right_rows:
            source = manager.initial_node(
                query.join.table,
                row,
                query=query.identifier,
            )
            target = join_node(
                list(plan.join_columns),
                [_column_value(row, ref) for ref in plan.right_refs],
                manager.nodes,
            )
            right_targets[target].append((row, source))
        for node in range(manager.nodes):
            for row, source in left_targets[node]:
                ledger.add(
                    version=version,
                    query_id=query.identifier,
                    join_id=query.join.identifier,
                    stage=f"hash:{query.from_alias}",
                    mode="hash_repartition",
                    table=query.from_table,
                    source_node=source,
                    target_node=node,
                    row_id=_row_id(query.from_table, row),
                    payload=row,
                )
            for row, source in right_targets[node]:
                ledger.add(
                    version=version,
                    query_id=query.identifier,
                    join_id=query.join.identifier,
                    stage=f"hash:{query.join.alias}",
                    mode="hash_repartition",
                    table=query.join.table,
                    source_node=source,
                    target_node=node,
                    row_id=_row_id(query.join.table, row),
                    payload=row,
                )
            joined = _local_join(
                [row for row, _source in left_targets[node]],
                [row for row, _source in right_targets[node]],
                query,
            )
            partials[node] = aggregate_joined_rows(joined, query)

    result, _merged = merge_partials(partials, query)
    return QueryExecution(query_id=query.identifier, partials=partials, result=result)


def execute_full(
    analysis_plan: AnalysisPlan,
    catalog: Catalog,
    ledger: ExchangeLedger,
    version: str,
) -> dict[str, QueryExecution]:
    return {
        query_id: _execute_full_query(plan, catalog, ledger, version)
        for query_id, plan in analysis_plan.queries.items()
    }


def _batch_rows(batch: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for key, value in batch.items():
        if key in ("cases", "case_files", "archives") and isinstance(value, list):
            result["cases"] = value
        elif key in ("files", "documents") and isinstance(value, list):
            result["files"] = value
        elif key == "fonds" and isinstance(value, list):
            result["fonds"] = value
    nested = batch.get("tables")
    if isinstance(nested, dict):
        for key, value in nested.items():
            if key in ("cases", "case_files", "archives") and isinstance(value, list):
                result["cases"] = value
            elif key in ("files", "documents") and isinstance(value, list):
                result["files"] = value
            elif key == "fonds" and isinstance(value, list):
                result["fonds"] = value
    return result


def derive_affected_nodes(
    plan: QueryPlan,
    batch: dict[str, Any],
) -> tuple[set[int], list[dict[str, Any]], str]:
    query = plan.query
    manager = plan.partition_manager
    rows_by_table = _batch_rows(batch)
    affected: set[int] = set()
    details: list[dict[str, Any]] = []

    if plan.strategy == "hash_repartition":
        sides = (
            (query.from_table, query.from_alias, plan.left_refs),
            (query.join.table, query.join.alias, plan.right_refs),
        )
        for table, alias, refs in sides:
            for row in rows_by_table.get(table, []):
                values = [_column_value(row, ref) for ref in refs]
                node = join_node(list(plan.join_columns), values, manager.nodes)
                affected.add(node)
                details.append(
                    {
                        "table": table,
                        "alias": alias,
                        "row_id": _row_id(table, row),
                        "join_key": values,
                        "partition_function": plan.join_namespace,
                        "node": node,
                    }
                )
        rule = (
            "hash(join key) for every appended row of both joined tables; "
            "only those target partitions are replaced"
        )
    else:
        if plan.broadcast_side == "left":
            broadcast_table = query.from_table
            broadcast_alias = query.from_alias
            large_table = query.join.table
            large_alias = query.join.alias
        else:
            broadcast_table = query.join.table
            broadcast_alias = query.join.alias
            large_table = query.from_table
            large_alias = query.from_alias
        for row in rows_by_table.get(broadcast_table, []):
            source = manager.initial_node(
                broadcast_table,
                row,
                query=query.identifier,
            )
            for node in range(manager.nodes):
                affected.add(node)
                details.append(
                    {
                        "table": broadcast_table,
                        "alias": broadcast_alias,
                        "row_id": _row_id(broadcast_table, row),
                        "partition_function": "broadcast",
                        "source_node": source,
                        "node": node,
                    }
                )
        for row in rows_by_table.get(large_table, []):
            node = manager.initial_node(large_table, row, query=query.identifier)
            affected.add(node)
            details.append(
                {
                    "table": large_table,
                    "alias": large_alias,
                    "row_id": _row_id(large_table, row),
                    "partition_function": manager.config(large_table).namespace,
                    "node": node,
                }
            )
        rule = (
            "appended rows in the broadcast side touch every node; appended rows "
            "in the partitioned side touch their initial partition node"
        )
    return affected, details, rule


def _execute_incremental_nodes(
    plan: QueryPlan,
    catalog: Catalog,
    ledger: ExchangeLedger,
    version: str,
    affected_nodes: set[int],
) -> dict[int, dict[str, dict[str, Any]]]:
    query = plan.query
    manager = plan.partition_manager
    partials: dict[int, dict[str, dict[str, Any]]] = {}

    if plan.strategy == "broadcast":
        if plan.broadcast_side == "left":
            large_table = query.join.table
            small_table = query.from_table
            large_alias = query.join.alias
            large_partitions = _initial_partitions(
                manager,
                large_table,
                catalog.table(large_table),
                query_id=query.identifier,
            )
            small_rows = catalog.table(small_table)
        else:
            large_table = query.from_table
            small_table = query.join.table
            large_alias = query.from_alias
            large_partitions = _initial_partitions(
                manager,
                large_table,
                catalog.table(large_table),
                query_id=query.identifier,
            )
            small_rows = catalog.table(small_table)
        small_alias = (
            query.from_alias if small_table == query.from_table else query.join.alias
        )
        for node in sorted(affected_nodes):
            for row in small_rows:
                source_node = manager.initial_node(
                    small_table,
                    row,
                    query=query.identifier,
                )
                ledger.add(
                    version=version,
                    query_id=query.identifier,
                    join_id=query.join.identifier,
                    stage=f"broadcast:{small_alias}",
                    mode="broadcast",
                    table=small_table,
                    source_node=source_node,
                    target_node=node,
                    row_id=_row_id(small_table, row),
                    payload=row,
                )
            joined = (
                _local_join(large_partitions[node], small_rows, query)
                if large_alias == query.from_alias
                else _local_join(small_rows, large_partitions[node], query)
            )
            partials[node] = aggregate_joined_rows(joined, query)
    else:
        left_targets: dict[int, list[tuple[dict[str, Any], int]]] = {
            node: [] for node in range(manager.nodes)
        }
        right_targets: dict[int, list[tuple[dict[str, Any], int]]] = {
            node: [] for node in range(manager.nodes)
        }
        for row in catalog.table(query.from_table):
            source = manager.initial_node(
                query.from_table,
                row,
                query=query.identifier,
            )
            target = join_node(
                list(plan.join_columns),
                [_column_value(row, ref) for ref in plan.left_refs],
                manager.nodes,
            )
            left_targets[target].append((row, source))
        for row in catalog.table(query.join.table):
            source = manager.initial_node(
                query.join.table,
                row,
                query=query.identifier,
            )
            target = join_node(
                list(plan.join_columns),
                [_column_value(row, ref) for ref in plan.right_refs],
                manager.nodes,
            )
            right_targets[target].append((row, source))
        for node in sorted(affected_nodes):
            for row, source in left_targets[node]:
                ledger.add(
                    version=version,
                    query_id=query.identifier,
                    join_id=query.join.identifier,
                    stage=f"hash:{query.from_alias}",
                    mode="hash_repartition",
                    table=query.from_table,
                    source_node=source,
                    target_node=node,
                    row_id=_row_id(query.from_table, row),
                    payload=row,
                )
            for row, source in right_targets[node]:
                ledger.add(
                    version=version,
                    query_id=query.identifier,
                    join_id=query.join.identifier,
                    stage=f"hash:{query.join.alias}",
                    mode="hash_repartition",
                    table=query.join.table,
                    source_node=source,
                    target_node=node,
                    row_id=_row_id(query.join.table, row),
                    payload=row,
                )
            joined = _local_join(
                [row for row, _source in left_targets[node]],
                [row for row, _source in right_targets[node]],
                query,
            )
            partials[node] = aggregate_joined_rows(joined, query)
    return partials


def execute_incremental_query(
    plan: QueryPlan,
    catalog: Catalog,
    ledger: ExchangeLedger,
    version: str,
    previous_partials: Partials,
    batch: dict[str, Any],
) -> IncrementalQueryExecution:
    affected, details, _rule = derive_affected_nodes(plan, batch)
    recomputed = _execute_incremental_nodes(
        plan,
        catalog,
        ledger,
        version,
        affected,
    )
    all_nodes = set(range(plan.partition_manager.nodes))
    missing_previous = all_nodes - set(previous_partials)
    if missing_previous:
        raise KernelError(
            "E_INCREMENTAL_STATE",
            "previous materialization is missing virtual nodes",
            query=plan.query.identifier,
            field="materialized_partials",
            details={"missing_nodes": sorted(missing_previous)},
        )
    merged_partials: Partials = {}
    reused_digests: dict[str, str] = {}
    for node in range(plan.partition_manager.nodes):
        if node in affected:
            merged_partials[node] = recomputed[node]
        else:
            merged_partials[node] = previous_partials[node]
            reused_digests[str(node)] = sha256_json(previous_partials[node])
    recomputed_nodes = sorted(recomputed)
    derived_nodes = sorted(affected)
    result, _merged = merge_partials(merged_partials, plan.query)
    return IncrementalQueryExecution(
        query_id=plan.query.identifier,
        partials=merged_partials,
        result=result,
        derived_affected=derived_nodes,
        recomputed_nodes=recomputed_nodes,
        reused_nodes=sorted(all_nodes - set(recomputed_nodes)),
        affected_match=derived_nodes == recomputed_nodes,
        affected_details=details,
        reused_partial_digests=reused_digests,
    )


def execute_incremental(
    analysis_plan: AnalysisPlan,
    catalog: Catalog,
    ledger: ExchangeLedger,
    version: str,
    previous: dict[str, QueryExecution | IncrementalQueryExecution],
    batch: dict[str, Any],
) -> dict[str, IncrementalQueryExecution]:
    executions: dict[str, IncrementalQueryExecution] = {}
    for query_id, plan in analysis_plan.queries.items():
        executions[query_id] = execute_incremental_query(
            plan,
            catalog,
            ledger,
            version,
            previous[query_id].partials,
            batch,
        )
    return executions


def oracle_execute(
    catalog: Catalog,
    query: QuerySpec,
) -> list[dict[str, Any]]:
    left_rows = catalog.table(query.from_table)
    right_rows = catalog.table(query.join.table)
    joined = _local_join(left_rows, right_rows, query)
    partial = aggregate_joined_rows(joined, query)
    result, _merged = merge_partials({0: partial}, query)
    return result


def compare_results(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    query: QuerySpec,
) -> list[dict[str, Any]]:
    group_names = [group.name for group in query.group_by]
    metric_names = [aggregate.name for aggregate in query.aggregates]

    def keyed(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {
            canonical_json([row.get(name) for name in group_names]): row
            for row in rows
        }

    left_map = keyed(left)
    right_map = keyed(right)
    differences: list[dict[str, Any]] = []
    for token in sorted(set(left_map) | set(right_map)):
        left_row = left_map.get(token)
        right_row = right_map.get(token)
        if left_row == right_row:
            continue
        group = {
            name: (left_row or right_row or {}).get(name)
            for name in group_names
        }
        differences.append(
            {
                "group": group,
                "left": (
                    {name: left_row.get(name) for name in metric_names}
                    if left_row is not None
                    else None
                ),
                "right": (
                    {name: right_row.get(name) for name in metric_names}
                    if right_row is not None
                    else None
                ),
            }
        )
    return differences


def validate_distributed_against_oracle(
    catalog: Catalog,
    analysis_plan: AnalysisPlan,
    executions: dict[str, QueryExecution],
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    for query_id, plan in analysis_plan.queries.items():
        oracle = oracle_execute(catalog, plan.query)
        distributed = executions[query_id].result
        differences = compare_results(distributed, oracle, plan.query)
        checks[query_id] = {
            "matches": not differences,
            "distributed_rows": len(distributed),
            "oracle_rows": len(oracle),
            "differences": differences,
        }
    return checks
