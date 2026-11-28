from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .aggregation import NORMALIZATION_RULES
from .errors import KernelError
from .model import SCHEMA
from .util import read_json


@dataclass(frozen=True)
class ColumnRef:
    raw: str
    alias: str
    table: str
    column: str


@dataclass(frozen=True)
class JoinSpec:
    identifier: str
    table: str
    alias: str
    join_type: str
    conditions: tuple[tuple[ColumnRef, ColumnRef], ...]


@dataclass(frozen=True)
class GroupSpec:
    column: ColumnRef
    name: str
    normalize: str | None


@dataclass(frozen=True)
class AggregateSpec:
    function: str
    column: ColumnRef | None
    name: str


@dataclass(frozen=True)
class QuerySpec:
    identifier: str
    description: str
    from_table: str
    from_alias: str
    join: JoinSpec
    group_by: tuple[GroupSpec, ...]
    aggregates: tuple[AggregateSpec, ...]
    order_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class AnalysisSpec:
    path: str
    name: str
    nodes: int
    seed: int | None
    partitioning: dict[str, dict[str, Any]]
    queries: tuple[QuerySpec, ...]
    raw: dict[str, Any] = field(repr=False)


def _query_error(query_id: str | None, field_name: str, message: str, code: str = "E_SPEC_QUERY") -> KernelError:
    return KernelError(code, message, query=query_id, field=field_name)


def _resolve_alias(alias: str, aliases: dict[str, str], query_id: str, field_name: str) -> str:
    if alias not in aliases:
        raise _query_error(
            query_id,
            field_name,
            f"unknown table alias '{alias}'",
            code="E_SPEC_ALIAS",
        )
    return aliases[alias]


def parse_column_ref(
    raw: Any,
    aliases: dict[str, str],
    query_id: str,
    field_name: str,
) -> ColumnRef:
    if not isinstance(raw, str) or raw.count(".") != 1:
        raise _query_error(
            query_id,
            field_name,
            f"column reference must look like 'alias.column', got {raw!r}",
            code="E_SPEC_COLUMN",
        )
    alias, column = raw.split(".", 1)
    table = _resolve_alias(alias, aliases, query_id, field_name)
    if table not in SCHEMA:
        raise _query_error(
            query_id,
            field_name,
            f"unknown table '{table}' referenced through alias '{alias}'",
            code="E_SPEC_TABLE",
        )
    if column not in SCHEMA[table]["columns"]:
        raise _query_error(
            query_id,
            field_name,
            f"unknown column '{column}' in table '{table}' (alias '{alias}')",
            code="E_SPEC_COLUMN",
        )
    return ColumnRef(raw=raw, alias=alias, table=table, column=column)


def _parse_from(raw: Any, query_id: str) -> tuple[str, str]:
    if isinstance(raw, str):
        pieces = raw.split()
        if len(pieces) == 1:
            table, alias = pieces[0], pieces[0]
        elif len(pieces) == 2:
            table, alias = pieces
        else:
            raise _query_error(query_id, "from", f"invalid from clause {raw!r}")
    elif isinstance(raw, dict):
        table = raw.get("table")
        alias = raw.get("alias", table)
    else:
        raise _query_error(query_id, "from", "from must be a table object or string")
    if not isinstance(table, str) or not table:
        raise _query_error(query_id, "from.table", "from.table is required", code="E_SPEC_TABLE")
    if table not in SCHEMA:
        raise _query_error(
            query_id,
            "from.table",
            f"unknown table '{table}'",
            code="E_SPEC_TABLE",
        )
    if not isinstance(alias, str) or not alias:
        raise _query_error(query_id, "from.alias", "from.alias must be a non-empty string")
    return table, alias


def _parse_condition(
    raw: Any,
    aliases: dict[str, str],
    query_id: str,
    field_name: str,
) -> tuple[ColumnRef, ColumnRef]:
    if isinstance(raw, str):
        if "=" not in raw:
            raise _query_error(
                query_id,
                field_name,
                "join condition string must contain '='",
                code="E_SPEC_JOIN",
            )
        left, right = raw.split("=", 1)
        return (
            parse_column_ref(left.strip(), aliases, query_id, f"{field_name}.left"),
            parse_column_ref(right.strip(), aliases, query_id, f"{field_name}.right"),
        )
    if not isinstance(raw, dict):
        raise _query_error(
            query_id,
            field_name,
            "join condition must be an object with left/right",
            code="E_SPEC_JOIN",
        )
    return (
        parse_column_ref(raw.get("left"), aliases, query_id, f"{field_name}.left"),
        parse_column_ref(raw.get("right"), aliases, query_id, f"{field_name}.right"),
    )


def _parse_query(raw: Any, index: int) -> QuerySpec:
    if not isinstance(raw, dict):
        raise _query_error(
            f"queries[{index}]",
            f"queries[{index}]",
            "query must be an object",
        )
    query_id = raw.get("id")
    if not isinstance(query_id, str) or not query_id:
        raise _query_error(
            f"queries[{index}]",
            f"queries[{index}].id",
            "query id must be a non-empty string",
        )
    description = str(raw.get("description", ""))
    from_table, from_alias = _parse_from(raw.get("from"), query_id)
    aliases = {from_alias: from_table}

    raw_joins = raw.get("joins")
    if not isinstance(raw_joins, list) or not raw_joins:
        raise _query_error(
            query_id,
            "joins",
            "at least one join is required",
            code="E_SPEC_JOIN",
        )
    if len(raw_joins) != 1:
        raise _query_error(
            query_id,
            "joins",
            "this kernel version supports exactly one equi-join per query",
            code="E_SPEC_JOIN",
        )

    join_raw = raw_joins[0]
    if not isinstance(join_raw, dict):
        raise _query_error(query_id, "joins[0]", "join must be an object", code="E_SPEC_JOIN")
    join_table = join_raw.get("table")
    join_alias = join_raw.get("alias", join_table)
    if not isinstance(join_table, str) or not join_table:
        raise _query_error(
            query_id,
            "joins[0].table",
            "join table is required",
            code="E_SPEC_TABLE",
        )
    if join_table not in SCHEMA:
        raise _query_error(
            query_id,
            "joins[0].table",
            f"unknown table '{join_table}'",
            code="E_SPEC_TABLE",
        )
    if not isinstance(join_alias, str) or not join_alias:
        raise _query_error(
            query_id,
            "joins[0].alias",
            "join alias must be a non-empty string",
            code="E_SPEC_ALIAS",
        )
    if join_alias in aliases:
        raise _query_error(
            query_id,
            "joins[0].alias",
            f"duplicate table alias '{join_alias}'",
            code="E_SPEC_ALIAS",
        )
    aliases[join_alias] = join_table
    join_type = str(join_raw.get("type", "inner")).lower()
    if join_type != "inner":
        raise _query_error(
            query_id,
            "joins[0].type",
            "only inner joins are supported",
            code="E_SPEC_JOIN",
        )

    raw_conditions = join_raw.get("on")
    if isinstance(raw_conditions, (dict, str)):
        raw_conditions = [raw_conditions]
    if not isinstance(raw_conditions, list) or not raw_conditions:
        raise _query_error(
            query_id,
            "joins[0].on",
            "join requires at least one equality condition",
            code="E_SPEC_JOIN",
        )
    conditions = tuple(
        _parse_condition(item, aliases, query_id, f"joins[0].on[{position}]")
        for position, item in enumerate(raw_conditions)
    )
    for left, right in conditions:
        if left.table == right.table and left.alias == right.alias:
            raise _query_error(
                query_id,
                "joins[0].on",
                "join both sides reference the same table alias",
                code="E_SPEC_JOIN",
            )

    raw_groups = raw.get("group_by")
    if not isinstance(raw_groups, list) or not raw_groups:
        raise _query_error(
            query_id,
            "group_by",
            "at least one grouping expression is required",
            code="E_SPEC_GROUP",
        )
    groups: list[GroupSpec] = []
    group_names: set[str] = set()
    for position, item in enumerate(raw_groups):
        field_name = f"group_by[{position}]"
        if isinstance(item, str):
            expression = item
            name = item.split(".", 1)[-1]
            normalize = None
        elif isinstance(item, dict):
            expression = item.get("expr")
            name = item.get("as", expression.split(".", 1)[-1] if isinstance(expression, str) else "")
            normalize = item.get("normalize")
        else:
            raise _query_error(
                query_id,
                field_name,
                "grouping expression must be a string or object",
                code="E_SPEC_GROUP",
            )
        if normalize is not None and normalize not in NORMALIZATION_RULES:
            raise _query_error(
                query_id,
                f"{field_name}.normalize",
                f"unknown normalization rule '{normalize}'",
                code="E_SPEC_GROUP",
            )
        if not isinstance(name, str) or not name:
            raise _query_error(
                query_id,
                f"{field_name}.as",
                "group name must be a non-empty string",
                code="E_SPEC_GROUP",
            )
        if name in group_names:
            raise _query_error(
                query_id,
                f"{field_name}.as",
                f"duplicate group output name '{name}'",
                code="E_SPEC_GROUP",
            )
        group_names.add(name)
        groups.append(
            GroupSpec(
                column=parse_column_ref(expression, aliases, query_id, f"{field_name}.expr"),
                name=name,
                normalize=normalize,
            )
        )

    raw_aggregates = raw.get("aggregates")
    if not isinstance(raw_aggregates, list) or not raw_aggregates:
        raise _query_error(
            query_id,
            "aggregates",
            "at least one aggregate is required",
            code="E_SPEC_AGGREGATE",
        )
    aggregates: list[AggregateSpec] = []
    aggregate_names: set[str] = set()
    for position, item in enumerate(raw_aggregates):
        field_name = f"aggregates[{position}]"
        if not isinstance(item, dict):
            raise _query_error(
                query_id,
                field_name,
                "aggregate must be an object",
                code="E_SPEC_AGGREGATE",
            )
        function = str(item.get("function", "")).lower()
        if function not in ("count", "sum"):
            raise _query_error(
                query_id,
                f"{field_name}.function",
                f"unsupported aggregate function '{function}'",
                code="E_SPEC_AGGREGATE",
            )
        expression = item.get("expr")
        column: ColumnRef | None
        if function == "count" and expression == "*":
            column = None
        else:
            column = parse_column_ref(expression, aliases, query_id, f"{field_name}.expr")
        name = item.get("as")
        if not isinstance(name, str) or not name:
            raise _query_error(
                query_id,
                f"{field_name}.as",
                "aggregate output name must be a non-empty string",
                code="E_SPEC_AGGREGATE",
            )
        if name in aggregate_names or name in group_names:
            raise _query_error(
                query_id,
                f"{field_name}.as",
                f"duplicate output name '{name}'",
                code="E_SPEC_AGGREGATE",
            )
        aggregate_names.add(name)
        aggregates.append(AggregateSpec(function=function, column=column, name=name))

    raw_order = raw.get("order_by", [group.name for group in groups])
    if isinstance(raw_order, str):
        raw_order = [raw_order]
    if not isinstance(raw_order, list) or not all(isinstance(item, str) for item in raw_order):
        raise _query_error(
            query_id,
            "order_by",
            "order_by must be a list of output names",
            code="E_SPEC_ORDER",
        )
    unknown_order = set(raw_order) - group_names - aggregate_names
    if unknown_order:
        raise _query_error(
            query_id,
            "order_by",
            f"unknown output name '{sorted(unknown_order)[0]}'",
            code="E_SPEC_ORDER",
        )

    return QuerySpec(
        identifier=query_id,
        description=description,
        from_table=from_table,
        from_alias=from_alias,
        join=JoinSpec(
            identifier=str(join_raw.get("id", "j0")),
            table=join_table,
            alias=join_alias,
            join_type=join_type,
            conditions=conditions,
        ),
        group_by=tuple(groups),
        aggregates=tuple(aggregates),
        order_by=tuple(raw_order),
    )


def load_spec(path: str | Path, *, nodes_override: int | None = None) -> AnalysisSpec:
    spec_path = Path(path)
    try:
        raw = read_json(spec_path)
    except (OSError, ValueError) as exc:
        raise KernelError(
            "E_SPEC_JSON",
            f"cannot read query specification: {exc}",
            field="spec",
        ) from exc
    if not isinstance(raw, dict):
        raise KernelError("E_SPEC_JSON", "query specification must be a JSON object", field="spec")
    version = raw.get("spec_version", 1)
    if version != 1:
        raise KernelError(
            "E_SPEC_VERSION",
            f"unsupported spec_version {version!r}",
            field="spec_version",
        )
    nodes = nodes_override if nodes_override is not None else raw.get("nodes")
    if not isinstance(nodes, int) or isinstance(nodes, bool) or nodes <= 0:
        raise KernelError(
            "E_SPEC_PARTITION",
            f"nodes must be a positive integer, got {nodes!r}",
            field="nodes",
        )
    partitioning = raw.get("partitioning", {})
    if not isinstance(partitioning, dict):
        raise KernelError(
            "E_SPEC_PARTITION",
            "partitioning must be an object",
            field="partitioning",
        )
    raw_queries = raw.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        raise KernelError(
            "E_SPEC_QUERY",
            "queries must be a non-empty list",
            query=None,
            field="queries",
        )
    queries = tuple(_parse_query(item, index) for index, item in enumerate(raw_queries))
    identifiers = [query.identifier for query in queries]
    if len(set(identifiers)) != len(identifiers):
        raise KernelError(
            "E_SPEC_QUERY",
            "query ids must be unique",
            field="queries[*].id",
        )
    seed = raw.get("seed")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
        raise KernelError(
            "E_SPEC_SEED",
            "seed must be an integer when present",
            field="seed",
        )
    return AnalysisSpec(
        path=str(spec_path),
        name=str(raw.get("name", spec_path.stem)),
        nodes=nodes,
        seed=seed,
        partitioning=partitioning,
        queries=queries,
        raw=raw,
    )
