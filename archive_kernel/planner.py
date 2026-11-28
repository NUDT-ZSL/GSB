from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .aggregation import NORMALIZATION_RULES
from .errors import KernelError
from .model import Catalog
from .partitioning import PartitionManager, join_namespace
from .spec import AnalysisSpec, ColumnRef, QuerySpec
from .util import row_bytes, sha256_json


@dataclass
class QueryPlan:
    query: QuerySpec
    partition_manager: PartitionManager
    strategy: str
    broadcast_side: str | None
    left_refs: tuple[ColumnRef, ...]
    right_refs: tuple[ColumnRef, ...]
    left_stats: dict[str, Any]
    right_stats: dict[str, Any]
    distributions: dict[str, dict[str, Any]]
    join_columns: tuple[str, ...]

    @property
    def join_namespace(self) -> str:
        return join_namespace(list(self.join_columns))

    def join_node_for_values(self, values: list[Any]) -> int:
        return _join_node(
            self.partition_manager.nodes,
            list(self.join_columns),
            values,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query.identifier,
            "description": self.query.description,
            "nodes": self.partition_manager.nodes,
            "strategy": self.strategy,
            "broadcast_side": self.broadcast_side,
            "join": {
                "id": self.query.join.identifier,
                "tables": [
                    {"table": self.query.from_table, "alias": self.query.from_alias},
                    {"table": self.query.join.table, "alias": self.query.join.alias},
                ],
                "key": [
                    {
                        "left": left.raw,
                        "right": right.raw,
                        "normalized_columns": [left.column, right.column],
                    }
                    for left, right in zip(self.left_refs, self.right_refs)
                ],
                "hash_namespace": self.join_namespace,
                "hash_formula": (
                    "int.from_bytes(sha256(canonical_json([namespace,join_key_values]))[:8],"
                    "'big') % nodes"
                ),
            },
            "decision": {
                "rule": (
                    "broadcast when the smaller side has <=32 rows or <=10% of the "
                    "larger side's row count; otherwise hash repartition"
                ),
                "left_rows": self.left_stats["rows"],
                "left_bytes": self.left_stats["bytes"],
                "right_rows": self.right_stats["rows"],
                "right_bytes": self.right_stats["bytes"],
            },
            "initial_distribution": self.distributions,
            "group_by": [
                {
                    "expr": group.column.raw,
                    "as": group.name,
                    "normalize": group.normalize,
                    "normalization_rule": (
                        NORMALIZATION_RULES[group.normalize]
                        if group.normalize is not None
                        else None
                    ),
                }
                for group in self.query.group_by
            ],
            "aggregates": [
                {
                    "function": aggregate.function,
                    "expr": aggregate.column.raw if aggregate.column else "*",
                    "as": aggregate.name,
                }
                for aggregate in self.query.aggregates
            ],
        }


@dataclass
class AnalysisPlan:
    spec: AnalysisSpec
    partition_manager: PartitionManager
    queries: dict[str, QueryPlan]

    def to_dict(self) -> dict[str, Any]:
        return {
            "spec_name": self.spec.name,
            "spec_path": self.spec.path,
            "nodes": self.spec.nodes,
            "partitioning": {
                table: {
                    "key": config.key,
                    "function": config.function,
                    "namespace": config.namespace,
                    "offset": config.offset,
                    "digest_bytes": config.digest_bytes,
                }
                for table, config in self.partition_manager.configs.items()
            },
            "queries": {
                identifier: plan.to_dict()
                for identifier, plan in self.queries.items()
            },
            "plan_sha256": sha256_json(
                {identifier: plan.to_dict() for identifier, plan in self.queries.items()}
            ),
        }


def _table_stats(catalog: Catalog, table_name: str) -> dict[str, Any]:
    rows = catalog.table(table_name)
    return {
        "table": table_name,
        "rows": len(rows),
        "bytes": sum(row_bytes(row) for row in rows),
    }


def _join_node(nodes: int, columns: list[str], values: list[Any]) -> int:
    from .partitioning import join_node

    return join_node(columns, values, nodes)


def build_plan(catalog: Catalog, spec: AnalysisSpec) -> AnalysisPlan:
    manager = PartitionManager(spec.nodes, spec.partitioning)
    plans: dict[str, QueryPlan] = {}
    for query in spec.queries:
        from_alias = query.from_alias
        join_alias = query.join.alias
        left_refs: list[ColumnRef] = []
        right_refs: list[ColumnRef] = []
        for position, (first, second) in enumerate(query.join.conditions):
            if first.alias == from_alias and second.alias == join_alias:
                left, right = first, second
            elif second.alias == from_alias and first.alias == join_alias:
                left, right = second, first
            else:
                raise KernelError(
                    "E_SPEC_JOIN",
                    (
                        "each join condition must connect the from table alias and "
                        "the joined table alias"
                    ),
                    query=query.identifier,
                    field=f"joins[0].on[{position}]",
                )
            left_refs.append(left)
            right_refs.append(right)

        left_stats = _table_stats(catalog, query.from_table)
        right_stats = _table_stats(catalog, query.join.table)
        left_size = (left_stats["rows"], left_stats["bytes"])
        right_size = (right_stats["rows"], right_stats["bytes"])
        small_is_left = left_size <= right_size
        small_rows = left_stats["rows"] if small_is_left else right_stats["rows"]
        large_rows = right_stats["rows"] if small_is_left else left_stats["rows"]
        ratio = (small_rows / large_rows) if large_rows else 0.0
        strategy = "broadcast" if small_rows <= 32 or ratio <= 0.10 else "hash_repartition"
        broadcast_side = None
        if strategy == "broadcast":
            broadcast_side = "left" if small_is_left else "right"

        distributions: dict[str, dict[str, Any]] = {}
        for table_name in (query.from_table, query.join.table):
            if table_name in distributions:
                continue
            distributions[table_name] = manager.distribution(
                table_name,
                catalog.table(table_name),
                query=query.identifier,
            )

        join_columns = tuple(
            sorted({ref.column for ref in [*left_refs, *right_refs]})
        )
        plans[query.identifier] = QueryPlan(
            query=query,
            partition_manager=manager,
            strategy=strategy,
            broadcast_side=broadcast_side,
            left_refs=tuple(left_refs),
            right_refs=tuple(right_refs),
            left_stats=left_stats,
            right_stats=right_stats,
            distributions=distributions,
            join_columns=join_columns,
        )
    return AnalysisPlan(spec=spec, partition_manager=manager, queries=plans)
