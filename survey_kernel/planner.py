from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .errors import PlanStructureError
from .model import (
    AggregateNode,
    AggregateSpec,
    PlanInfo,
    PartitionPredicate,
    ScanNode,
    canonical_group_key,
    token,
)
from .util import stable_hash


SCAN_OPERATOR_TOKENS = {
    "scan",
    "tablescan",
    "seqscan",
    "sequentialscan",
    "indexscan",
    "indexonlyscan",
    "partitionscan",
    "partitiontablescan",
    "tablereader",
    "partitionreader",
}
AGGREGATE_OPERATOR_TOKENS = {
    "aggregate",
    "hashaggregate",
    "streamingaggregate",
    "groupaggregate",
    "bucketaggregate",
    "partitionaggregate",
    "groupby",
    "hashagg",
    "bucketagg",
    "groupagg",
}


def load_plan(path: str | Path) -> PlanInfo:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            document = json.load(handle)
    except FileNotFoundError as exc:
        raise PlanStructureError(
            f"plan file not found: {source}",
            "$",
            {"source_path": str(source)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise PlanStructureError(
            f"plan file is not valid JSON: {exc.msg}",
            "$",
            {"line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(document, dict):
        raise PlanStructureError("plan root must be a JSON object", "$")
    return parse_plan(document, source_path=str(source))


def parse_plan(document: dict[str, Any], source_path: str = "<memory>") -> PlanInfo:
    root = document.get("root")
    if root is None:
        root = document.get("physical_plan")
    if root is None:
        root = document.get("plan")
    if root is None:
        root = document
    if not isinstance(root, dict):
        raise PlanStructureError("plan must contain an object physical plan root", "$")

    declared = _parse_declared_tables(document, root)
    scans: list[ScanNode] = []
    aggregates: list[AggregateNode] = []
    active_aggregate_paths: list[str] = []
    visited: set[int] = set()

    def visit(node: dict[str, Any], path: str) -> list[ScanNode]:
        if id(node) in visited:
            raise PlanStructureError("plan contains a cyclic reference", path)
        visited.add(id(node))
        op = _operator(node, path)
        op_token = token(op)
        descendants: list[ScanNode] = []

        if op_token in AGGREGATE_OPERATOR_TOKENS:
            active_aggregate_paths.append(path)

        for child, child_path in _iter_children(node, path):
            descendants.extend(visit(child, child_path))

        if op_token in AGGREGATE_OPERATOR_TOKENS:
            active_aggregate_paths.pop()
        elif op_token in SCAN_OPERATOR_TOKENS:
            scan = _parse_scan(node, path, declared)
            scans.append(scan)
            descendants = [scan]
        elif not descendants:
            raise PlanStructureError(
                f"unsupported leaf node operator {op!r}",
                path,
            )

        if op_token in AGGREGATE_OPERATOR_TOKENS:
            if len(descendants) != 1:
                raise PlanStructureError(
                    "a materializable bucket aggregate must have exactly one "
                    f"base scan in its subtree, found {len(descendants)}",
                    path,
                    {"descendant_scan_count": len(descendants)},
                )
            if active_aggregate_paths:
                raise PlanStructureError(
                    "nested aggregate subtrees are not supported",
                    path,
                    {"outer_aggregate_nodes": active_aggregate_paths},
                )
            aggregate = _parse_aggregate(node, path, descendants[0])
            aggregates.append(aggregate)
        return descendants

    visit(plan_root(root), "$")
    if not scans:
        raise PlanStructureError("plan contains no scan node", "$")
    if not aggregates:
        raise PlanStructureError("plan contains no bucket aggregate node", "$")

    duplicate_paths = _find_duplicate_paths(scans, aggregates)
    if duplicate_paths:
        raise PlanStructureError(
            "duplicate node paths detected after plan normalization",
            "$",
            {"paths": sorted(duplicate_paths)},
        )

    return PlanInfo(
        source_path=source_path,
        declared_tables=tuple(sorted(declared)),
        scans=tuple(scans),
        aggregates=tuple(aggregates),
        raw=document,
    )


def plan_root(root: dict[str, Any]) -> dict[str, Any]:
    return root


def _find_duplicate_paths(
    scans: Iterable[ScanNode], aggregates: Iterable[AggregateNode]
) -> set[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for item in list(scans) + list(aggregates):
        if item.path in seen:
            duplicates.add(item.path)
        seen.add(item.path)
    return duplicates


def _parse_declared_tables(document: dict[str, Any], root: dict[str, Any]) -> set[str]:
    value = document.get("declared_tables")
    if value is None:
        value = document.get("catalog")
    if value is None:
        value = document.get("tables")
    if value is None:
        value = document.get("table_catalog")
    if value is None:
        value = root.get("declared_tables")
    if value is None:
        return {"survey"}
    if not isinstance(value, (list, tuple, dict)):
        raise PlanStructureError(
            "declared_tables must be a list or mapping of table names",
            "$.declared_tables",
        )
    if isinstance(value, dict):
        value = value.get("tables", list(value.keys()))
    names: set[str] = set()
    for index, item in enumerate(value):
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("name") or item.get("table") or item.get("table_name")
        else:
            name = None
        if not isinstance(name, str) or not name.strip():
            raise PlanStructureError(
                "declared table entry is missing a table name",
                f"$.declared_tables[{index}]",
            )
        names.add(name.strip())
    if not names:
        raise PlanStructureError("declared_tables is empty", "$.declared_tables")
    return names


def _operator(node: dict[str, Any], path: str) -> str:
    for key in ("op", "operator", "node_type", "type", "kind"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise PlanStructureError("plan node is missing an operator/type", path)


def _iter_children(node: dict[str, Any], path: str) -> list[tuple[dict[str, Any], str]]:
    result: list[tuple[dict[str, Any], str]] = []
    container_keys = ("children", "inputs", "nodes")
    singular_keys = (
        "input",
        "child",
        "source",
        "source_node",
        "subplan",
        "scan",
        "left",
        "right",
    )

    for key in container_keys:
        value = node.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            result.append((value, f"{path}.{key}"))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if not isinstance(item, dict):
                    raise PlanStructureError(
                        f"{key}[{index}] must be a plan node object",
                        f"{path}.{key}[{index}]",
                    )
                result.append((item, f"{path}.{key}[{index}]"))
        else:
            raise PlanStructureError(
                f"{key} must be a plan node or list of plan nodes",
                f"{path}.{key}",
            )

    for key in singular_keys:
        value = node.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            raise PlanStructureError(f"{key} must be a plan node object", f"{path}.{key}")
        result.append((value, f"{path}.{key}"))
    return result


def _parse_scan(node: dict[str, Any], path: str, declared: set[str]) -> ScanNode:
    table = node.get("table") or node.get("table_name") or node.get("relation")
    if not isinstance(table, str) or not table.strip():
        raise PlanStructureError("scan node is missing a table name", path)
    table = table.strip()
    if table not in declared:
        raise PlanStructureError(
            f"scan references undeclared table {table!r}",
            path,
            {"table": table, "declared_tables": sorted(declared)},
        )

    predicate_value = (
        node.get("partition_predicate")
        or node.get("predicate")
        or node.get("partitions")
        or node.get("partition")
    )
    if not isinstance(predicate_value, dict):
        raise PlanStructureError(
            "scan node is missing a partition predicate object",
            path,
            {"predicate_field": "partition_predicate"},
        )
    predicate = _parse_predicate(predicate_value, f"{path}.partition_predicate")
    output_columns = _parse_columns(node.get("output_columns") or node.get("columns"), path)
    return ScanNode(
        path=path,
        table=table,
        predicate=predicate,
        output_columns=output_columns,
    )


def _parse_predicate(value: dict[str, Any], path: str) -> PartitionPredicate:
    nested = value.get("partition_predicate")
    if nested is None:
        nested = value.get("partition")
    if isinstance(nested, dict):
        value = nested

    community_value = None
    for key in (
        "community_ids",
        "communities",
        "community_in",
        "community_set",
        "community",
        "community_values",
    ):
        if key in value:
            community_value = value[key]
            break
    if community_value is None:
        raise PlanStructureError(
            "partition predicate is missing a community id set",
            path,
            {"required_field": "community_ids"},
        )
    if not isinstance(community_value, (list, tuple, set)):
        community_value = [community_value]
    communities: list[int] = []
    for index, item in enumerate(community_value):
        try:
            parsed = int(item)
        except (TypeError, ValueError) as exc:
            raise PlanStructureError(
                f"community id must be an integer, got {item!r}",
                f"{path}.community_ids[{index}]",
            ) from exc
        communities.append(parsed)
    if not communities:
        raise PlanStructureError(
            "community id set must not be empty",
            f"{path}.community_ids",
        )

    range_value = None
    for key in (
        "time_range",
        "submit_time_range",
        "submission_time_range",
        "time_slot_range",
        "range",
    ):
        if key in value:
            range_value = value[key]
            break
    if range_value is None:
        range_value = value
    if not isinstance(range_value, dict):
        raise PlanStructureError(
            "partition predicate is missing a submit-time interval",
            f"{path}.time_range",
        )

    start = _first_present(range_value, ("start", "lower", "from", "min", "begin"))
    end = _first_present(range_value, ("end", "upper", "to", "max", "exclusive_end"))
    if start is None:
        raise PlanStructureError(
            "submit-time interval is missing its lower bound",
            f"{path}.time_range.start",
        )
    if end is None:
        raise PlanStructureError(
            "submit-time interval is missing its upper bound",
            f"{path}.time_range.end",
        )
    if not isinstance(start, (str, int)) or not isinstance(end, (str, int)):
        raise PlanStructureError(
            "submit-time interval bounds must be strings or integers",
            f"{path}.time_range",
        )
    start_text = str(start).strip()
    end_text = str(end).strip()
    if not start_text or not end_text:
        raise PlanStructureError(
            "submit-time interval bounds must not be empty",
            f"{path}.time_range",
        )
    if start_text > end_text:
        raise PlanStructureError(
            "partition predicate interval bounds are inverted",
            f"{path}.time_range",
            {"start": start_text, "end": end_text},
        )
    if start_text == end_text:
        raise PlanStructureError(
            "partition predicate interval is empty",
            f"{path}.time_range",
            {"start": start_text, "end": end_text},
        )
    return PartitionPredicate(
        communities=tuple(sorted(set(communities))),
        time_start=start_text,
        time_end=end_text,
    )


def _first_present(value: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in value:
            return value[key]
    return None


def _parse_columns(value: Any, path: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, dict):
        value = list(value.keys())
    if not isinstance(value, (list, tuple)):
        raise PlanStructureError("output_columns must be a list", f"{path}.output_columns")
    columns: list[str] = []
    for index, item in enumerate(value):
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("name") or item.get("alias") or item.get("column")
        else:
            name = None
        if not isinstance(name, str) or not name.strip():
            raise PlanStructureError(
                "output column entry is missing a name",
                f"{path}.output_columns[{index}]",
            )
        columns.append(name.strip())
    return tuple(columns)


def _parse_aggregate(
    node: dict[str, Any], path: str, scan: ScanNode
) -> AggregateNode:
    materializable = node.get("materializable", True)
    if isinstance(materializable, str):
        materializable = materializable.strip().lower() not in {"false", "0", "no"}
    if not isinstance(materializable, bool):
        raise PlanStructureError(
            "materializable must be a boolean",
            f"{path}.materializable",
        )

    agg_keys_value = (
        node.get("aggregate_keys")
        or node.get("group_keys")
        or node.get("group_by")
        or node.get("grouping_keys")
    )
    if not isinstance(agg_keys_value, (list, tuple)) or not agg_keys_value:
        raise PlanStructureError(
            "bucket aggregate node is missing its aggregate key sequence",
            path,
            {"required_field": "aggregate_keys"},
        )
    aggregate_keys: list[str] = []
    for index, item in enumerate(agg_keys_value):
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("name") or item.get("column") or item.get("alias")
        else:
            name = None
        if not isinstance(name, str) or not name.strip():
            raise PlanStructureError(
                "aggregate key entry is missing a name",
                f"{path}.aggregate_keys[{index}]",
            )
        aggregate_keys.append(name.strip())
    canonical_keys = tuple(canonical_group_key(item) for item in aggregate_keys)
    supported_keys = {"community", "age_group", "submit_batch"}
    unsupported_keys = [key for key in canonical_keys if key not in supported_keys]
    if unsupported_keys:
        raise PlanStructureError(
            "aggregate key is not a supported survey grouping dimension",
            path,
            {
                "aggregate_keys": aggregate_keys,
                "unsupported_keys": unsupported_keys,
                "supported_keys": sorted(supported_keys),
            },
        )

    output_columns = _parse_columns(
        node.get("output_columns")
        or node.get("outputs")
        or node.get("projection")
        or node.get("columns"),
        path,
    )
    aggregates = _parse_aggregate_specs(node, path, output_columns)
    if not output_columns:
        output_columns = tuple(aggregate_keys) + tuple(item.alias for item in aggregates)

    canonical_outputs = [canonical_group_key(item) for item in output_columns]
    positions: list[int] = []
    for key in canonical_keys:
        try:
            positions.append(canonical_outputs.index(key))
        except ValueError as exc:
            raise PlanStructureError(
                f"aggregate key {key!r} is missing from output columns",
                path,
                {"aggregate_key": key, "output_columns": list(output_columns)},
            ) from exc
    if positions != sorted(positions):
        raise PlanStructureError(
            "aggregate key sequence does not match the relative order of output columns",
            path,
            {
                "aggregate_keys": aggregate_keys,
                "output_columns": list(output_columns),
            },
        )
    if len(set(canonical_keys)) != len(canonical_keys):
        raise PlanStructureError(
            "aggregate key sequence contains duplicate keys",
            path,
            {"aggregate_keys": aggregate_keys},
        )
    for aggregate in aggregates:
        if aggregate.alias not in output_columns:
            raise PlanStructureError(
                f"aggregate alias {aggregate.alias!r} is missing from output columns",
                path,
                {"alias": aggregate.alias, "output_columns": list(output_columns)},
            )

    if scan.output_columns:
        scan_columns = set(scan.output_columns)
        for aggregate in aggregates:
            if aggregate.column == "*":
                continue
            if aggregate.column not in scan_columns:
                raise PlanStructureError(
                    f"aggregate input column {aggregate.column!r} is not emitted by the scan",
                    path,
                    {"column": aggregate.column, "scan_columns": list(scan.output_columns)},
                )

    return AggregateNode(
        path=path,
        scan_path=scan.path,
        table=scan.table,
        predicate=scan.predicate,
        aggregate_keys=tuple(aggregate_keys),
        canonical_aggregate_keys=canonical_keys,
        aggregates=tuple(aggregates),
        output_columns=output_columns,
        materializable=materializable,
    )


def _parse_aggregate_specs(
    node: dict[str, Any], path: str, output_columns: tuple[str, ...]
) -> list[AggregateSpec]:
    value = node.get("aggregates") or node.get("aggregate_expressions") or node.get("measures")
    specs: list[AggregateSpec] = []
    if value is None:
        count_alias = next(
            (name for name in output_columns if token(name) in {"samplecount", "count", "n"}),
            "sample_count",
        )
        mean_alias = next(
            (
                name
                for name in output_columns
                if token(name) in {"meanscore", "avgscore", "mean", "average", "avg"}
            ),
            "mean_score",
        )
        return [
            AggregateSpec("count", "*", count_alias),
            AggregateSpec("mean", "score", mean_alias),
        ]
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise PlanStructureError(
            "aggregates must be a list of aggregate expressions",
            f"{path}.aggregates",
        )
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise PlanStructureError(
                "aggregate expression must be an object",
                f"{path}.aggregates[{index}]",
            )
        function = item.get("function") or item.get("agg") or item.get("op")
        column = item.get("column", item.get("field", "*"))
        alias = item.get("alias") or item.get("output") or item.get("name")
        if not isinstance(function, str) or not function.strip():
            raise PlanStructureError(
                "aggregate expression is missing a function",
                f"{path}.aggregates[{index}]",
            )
        function = token(function)
        if function in {"avg", "average"}:
            function = "mean"
        if function not in {"count", "mean", "sum", "min", "max"}:
            raise PlanStructureError(
                f"unsupported aggregate function {function!r}",
                f"{path}.aggregates[{index}]",
            )
        if not isinstance(column, str) or not column.strip():
            raise PlanStructureError(
                "aggregate expression is missing an input column",
                f"{path}.aggregates[{index}]",
            )
        if function == "count":
            column = "*" if column == "*" else column.strip()
        else:
            column = column.strip()
        if not isinstance(alias, str) or not alias.strip():
            raise PlanStructureError(
                "aggregate expression is missing an output alias",
                f"{path}.aggregates[{index}]",
            )
        specs.append(AggregateSpec(function=function, column=column, alias=alias.strip()))
    return specs


def fingerprint_for_aggregate(node: AggregateNode) -> str:
    """Stable lookup identity independent of the runtime version vector."""

    return stable_hash(
        {
            "node_path": node.path,
            "table": node.table,
            "aggregate_keys": list(node.aggregate_keys),
            "canonical_aggregate_keys": list(node.canonical_aggregate_keys),
            "aggregates": [item.as_dict() for item in node.aggregates],
            "output_columns": list(node.output_columns),
        }
    )
