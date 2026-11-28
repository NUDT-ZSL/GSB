"""Schema parsing, foreign-key metadata, and dependency graphing."""

from __future__ import annotations

import heapq
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


ACTIONS = {"CASCADE", "SET NULL", "RESTRICT", "NO ACTION"}
TIMINGS = {"IMMEDIATE", "DEFERRED"}
_TYPE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_(), ]*$")


class SchemaError(ValueError):
    """Raised when the supplied schema cannot be executed safely."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_action(value: Any, *, fk_id: str) -> str:
    action = str(value or "NO ACTION").strip().upper().replace("_", " ")
    action = " ".join(action.split())
    aliases = {
        "SETNULL": "SET NULL",
        "SET-NULL": "SET NULL",
        "NOACTION": "NO ACTION",
        "NO-ACTION": "NO ACTION",
    }
    action = aliases.get(action, action)
    if action not in ACTIONS:
        raise SchemaError(f"{fk_id}: unsupported foreign-key action {value!r}")
    return action


def normalize_timing(value: Any, *, deferrable: bool, initially_deferred: bool) -> str:
    if value is not None:
        timing = str(value).strip().upper().replace("_", " ")
        if timing not in TIMINGS:
            raise SchemaError(f"unsupported foreign-key timing {value!r}")
        return timing
    if deferrable and initially_deferred:
        return "DEFERRED"
    return "IMMEDIATE"


@dataclass(frozen=True)
class Column:
    name: str
    type: str = "TEXT"
    primary_key: bool = False
    not_null: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "primary_key": self.primary_key,
            "not_null": self.not_null,
        }


@dataclass
class Table:
    name: str
    columns: list[Column]
    declaration_index: int = 0

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    @property
    def primary_key(self) -> list[str]:
        return [column.name for column in self.columns if column.primary_key]

    @property
    def by_name(self) -> dict[str, Column]:
        return {column.name: column for column in self.columns}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "columns": [column.to_dict() for column in self.columns],
            "primary_key": self.primary_key,
        }


@dataclass
class ForeignKey:
    id: str
    from_table: str
    from_columns: list[str]
    to_table: str
    to_columns: list[str]
    on_delete: str
    on_update: str
    timing: str
    deferrable: bool
    initially_deferred: bool
    declaration_index: int = 0

    def timing_for(self, operation: str) -> str:
        if operation.lower() in {"delete", "on_delete"}:
            action = self.on_delete
        elif operation.lower() in {"update", "on_update"}:
            action = self.on_update
        else:
            raise SchemaError(f"{self.id}: unknown FK operation {operation!r}")
        # RESTRICT cannot be deferred by SQL semantics.
        if action == "RESTRICT":
            return "IMMEDIATE"
        return self.timing

    def is_immediate_for(self, operation: str) -> bool:
        return self.timing_for(operation) == "IMMEDIATE"

    @property
    def effective_timing(self) -> str:
        return self.timing

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from_table": self.from_table,
            "from_columns": list(self.from_columns),
            "to_table": self.to_table,
            "to_columns": list(self.to_columns),
            "on_delete": self.on_delete,
            "on_update": self.on_update,
            "deferrable": self.deferrable,
            "initially_deferred": self.initially_deferred,
            "declared_timing": self.timing,
            "effective_timing": self.effective_timing,
            "on_delete_timing": self.timing_for("delete"),
            "on_update_timing": self.timing_for("update"),
        }


@dataclass
class DependencyGraph:
    edge_direction: str
    edges: list[dict[str, Any]]
    topological_order: list[str]
    reverse_topological_order: list[str]
    components: list[list[str]]
    cycle_groups: list[dict[str, Any]]
    self_references: list[dict[str, Any]]
    notes: list[str]
    table_rank: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_direction": self.edge_direction,
            "edges": self.edges,
            "topological_order": self.topological_order,
            "reverse_topological_order": self.reverse_topological_order,
            "components": self.components,
            "cycle_groups": self.cycle_groups,
            "self_references": self.self_references,
            "notes": self.notes,
        }


@dataclass
class Schema:
    tables: dict[str, Table]
    foreign_keys: list[ForeignKey]
    graph: DependencyGraph
    warnings: list[str]

    @property
    def table_names(self) -> list[str]:
        return list(self.tables)

    def table(self, name: str) -> Table:
        try:
            return self.tables[name]
        except KeyError as exc:
            raise SchemaError(f"unknown table {name!r}") from exc

    @property
    def incoming_fks(self) -> dict[str, list[ForeignKey]]:
        grouped: dict[str, list[ForeignKey]] = defaultdict(list)
        for fk in self.foreign_keys:
            grouped[fk.to_table].append(fk)
        return dict(grouped)

    @property
    def outgoing_fks(self) -> dict[str, list[ForeignKey]]:
        grouped: dict[str, list[ForeignKey]] = defaultdict(list)
        for fk in self.foreign_keys:
            grouped[fk.from_table].append(fk)
        return dict(grouped)

    def key_from_row(self, table: str, row: dict[str, Any]) -> tuple[Any, ...]:
        return tuple(row[column] for column in self.table(table).primary_key)

    def key_dict(self, table: str, key: Iterable[Any] | tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(self.table(table).primary_key, key))

    def key_tuple(self, table: str, key: dict[str, Any]) -> tuple[Any, ...]:
        table_def = self.table(table)
        missing = [name for name in table_def.primary_key if name not in key]
        if missing:
            raise SchemaError(f"{table}: primary-key fields missing: {missing}")
        return tuple(key[name] for name in table_def.primary_key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tables": [table.to_dict() for table in self.tables.values()],
            "foreign_keys": [fk.to_dict() for fk in self.foreign_keys],
            "warnings": list(self.warnings),
        }


def _parse_column(raw: Any, *, table_name: str, index: int) -> Column:
    if not isinstance(raw, dict):
        raise SchemaError(f"{table_name}: column #{index + 1} must be an object")
    name = str(raw.get("name", "")).strip()
    if not name:
        raise SchemaError(f"{table_name}: column #{index + 1} has no name")
    if name.startswith("_"):
        raise SchemaError(f"{table_name}.{name}: leading underscore is reserved")
    column_type = str(raw.get("type", "TEXT")).strip().upper() or "TEXT"
    if not _TYPE_RE.match(column_type):
        raise SchemaError(f"{table_name}.{name}: unsafe SQL type {column_type!r}")
    return Column(
        name=name,
        type=column_type,
        primary_key=bool(raw.get("primary_key", False) or raw.get("primaryKey", False)),
        not_null=bool(raw.get("not_null", raw.get("notNull", False))),
    )


def _parse_table(raw: Any, *, declaration_index: int) -> Table:
    if not isinstance(raw, dict):
        raise SchemaError(f"table #{declaration_index + 1} must be an object")
    name = str(raw.get("name", "")).strip()
    if not name:
        raise SchemaError(f"table #{declaration_index + 1} has no name")
    raw_columns = raw.get("columns")
    if not isinstance(raw_columns, list) or not raw_columns:
        raise SchemaError(f"{name}: columns must be a non-empty array")
    columns = [
        _parse_column(column, table_name=name, index=index)
        for index, column in enumerate(raw_columns)
    ]
    if len({column.name for column in columns}) != len(columns):
        raise SchemaError(f"{name}: duplicate column names")
    primary_keys = [column for column in columns if column.primary_key]
    if not primary_keys:
        raw_pk = raw.get("primary_key", raw.get("primaryKey"))
        if isinstance(raw_pk, str):
            raw_pk = [raw_pk]
        if isinstance(raw_pk, list) and raw_pk:
            wanted = set(map(str, raw_pk))
            missing = wanted - {column.name for column in columns}
            if missing:
                raise SchemaError(f"{name}: primary-key columns not found: {sorted(missing)}")
            columns = [
                Column(column.name, column.type, column.name in wanted, column.not_null or column.name in wanted)
                for column in columns
            ]
            primary_keys = [column for column in columns if column.primary_key]
    if not primary_keys:
        raise SchemaError(f"{name}: a primary key is required")
    return Table(name=name, columns=columns, declaration_index=declaration_index)


def _parse_foreign_key(raw: Any, *, declaration_index: int, tables: dict[str, Table]) -> ForeignKey:
    if not isinstance(raw, dict):
        raise SchemaError(f"foreign key #{declaration_index + 1} must be an object")
    fk_id = str(raw.get("id", f"fk_{declaration_index + 1:03d}")).strip()
    if not fk_id:
        raise SchemaError(f"foreign key #{declaration_index + 1} has an empty id")
    from_table = str(raw.get("from_table", raw.get("fromTable", ""))).strip()
    to_table = str(raw.get("to_table", raw.get("toTable", ""))).strip()
    from_columns = raw.get("from_columns", raw.get("fromColumns"))
    to_columns = raw.get("to_columns", raw.get("toColumns"))
    if isinstance(from_columns, str):
        from_columns = [from_columns]
    if isinstance(to_columns, str):
        to_columns = [to_columns]
    if from_table not in tables:
        raise SchemaError(f"{fk_id}: unknown from_table {from_table!r}")
    if to_table not in tables:
        raise SchemaError(f"{fk_id}: unknown to_table {to_table!r}")
    if not isinstance(from_columns, list) or not from_columns:
        raise SchemaError(f"{fk_id}: from_columns must be a non-empty array")
    if not isinstance(to_columns, list) or not to_columns:
        raise SchemaError(f"{fk_id}: to_columns must be a non-empty array")
    if len(from_columns) != len(to_columns):
        raise SchemaError(f"{fk_id}: from/to column counts differ")
    from_columns = [str(column) for column in from_columns]
    to_columns = [str(column) for column in to_columns]
    unknown_from = set(from_columns) - set(tables[from_table].column_names)
    unknown_to = set(to_columns) - set(tables[to_table].column_names)
    if unknown_from:
        raise SchemaError(f"{fk_id}: unknown child columns {sorted(unknown_from)}")
    if unknown_to:
        raise SchemaError(f"{fk_id}: unknown parent columns {sorted(unknown_to)}")
    if tuple(to_columns) != tuple(tables[to_table].primary_key):
        raise SchemaError(
            f"{fk_id}: referenced columns must be the full primary key of {to_table}"
        )

    on_delete = normalize_action(raw.get("on_delete", raw.get("onDelete", "NO ACTION")), fk_id=fk_id)
    on_update = normalize_action(raw.get("on_update", raw.get("onUpdate", "NO ACTION")), fk_id=fk_id)
    deferrable = bool(raw.get("deferrable", True))
    initially_deferred = bool(raw.get("initially_deferred", raw.get("initiallyDeferred", False)))
    timing = normalize_timing(
        raw.get("timing"),
        deferrable=deferrable,
        initially_deferred=initially_deferred,
    )
    if timing == "DEFERRED":
        deferrable = True
        initially_deferred = True
    if timing == "IMMEDIATE":
        initially_deferred = False
    return ForeignKey(
        id=fk_id,
        from_table=from_table,
        from_columns=from_columns,
        to_table=to_table,
        to_columns=to_columns,
        on_delete=on_delete,
        on_update=on_update,
        timing=timing,
        deferrable=deferrable,
        initially_deferred=initially_deferred,
        declaration_index=declaration_index,
    )


def _tarjan_components(
    nodes: list[str], graph: dict[str, set[str]]
) -> list[list[str]]:
    index = 0
    indexes: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index
        indexes[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for target in sorted(graph[node]):
            if target not in indexes:
                strongconnect(target)
                lowlinks[node] = min(lowlinks[node], lowlinks[target])
            elif target in on_stack:
                lowlinks[node] = min(lowlinks[node], indexes[target])
        if lowlinks[node] == indexes[node]:
            component: list[str] = []
            while True:
                item = stack.pop()
                on_stack.remove(item)
                component.append(item)
                if item == node:
                    break
            components.append(component)

    for node in nodes:
        if node not in indexes:
            strongconnect(node)
    return components


def build_dependency_graph(tables: dict[str, Table], foreign_keys: list[ForeignKey]) -> DependencyGraph:
    table_names = list(tables)
    table_index = {name: index for index, name in enumerate(table_names)}
    graph: dict[str, set[str]] = {name: set() for name in table_names}
    edges: list[dict[str, Any]] = []
    for fk in foreign_keys:
        graph[fk.from_table].add(fk.to_table)
        edges.append(
            {
                "from_table": fk.from_table,
                "from_columns": list(fk.from_columns),
                "to_table": fk.to_table,
                "to_columns": list(fk.to_columns),
                "fk_id": fk.id,
                "on_delete": fk.on_delete,
                "on_update": fk.on_update,
                "effective_timing": fk.effective_timing,
                "on_delete_timing": fk.timing_for("delete"),
                "on_update_timing": fk.timing_for("update"),
            }
        )

    raw_components = _tarjan_components(table_names, graph)
    component_of: dict[str, int] = {}
    for component_index, component in enumerate(raw_components):
        for table_name in component:
            component_of[table_name] = component_index

    component_graph: dict[int, set[int]] = defaultdict(set)
    component_indegree: dict[int, int] = defaultdict(int)
    for source in table_names:
        for target in graph[source]:
            source_component = component_of[source]
            target_component = component_of[target]
            if source_component == target_component:
                continue
            if target_component not in component_graph[source_component]:
                component_graph[source_component].add(target_component)
                component_indegree[target_component] += 1

    component_priority = {
        component_index: min(table_index[name] for name in component)
        for component_index, component in enumerate(raw_components)
    }
    ready = [
        component_index
        for component_index in range(len(raw_components))
        if component_indegree[component_index] == 0
    ]
    heapq.heapify(ready)
    ordered_components: list[list[str]] = []
    while ready:
        component_index = heapq.heappop(ready)
        ordered_components.append(raw_components[component_index])
        for target_component in sorted(
            component_graph[component_index],
            key=lambda item: component_priority[item],
        ):
            component_indegree[target_component] -= 1
            if component_indegree[target_component] == 0:
                heapq.heappush(ready, target_component)

    if len(ordered_components) != len(raw_components):
        raise SchemaError("failed to condense foreign-key dependency graph")

    topological_order: list[str] = []
    normalized_components: list[list[str]] = []
    for component in ordered_components:
        normalized = sorted(component, key=lambda name: table_index[name])
        normalized_components.append(normalized)
        topological_order.extend(normalized)
    table_rank = {name: index for index, name in enumerate(topological_order)}

    self_references: list[dict[str, Any]] = []
    cycle_groups: list[dict[str, Any]] = []
    for fk in foreign_keys:
        if fk.from_table == fk.to_table:
            self_references.append(
                {
                    "fk_id": fk.id,
                    "table": fk.from_table,
                    "columns": list(fk.from_columns),
                    "referenced_columns": list(fk.to_columns),
                    "on_delete": fk.on_delete,
                    "on_update": fk.on_update,
                    "effective_timing": fk.effective_timing,
                    "on_delete_timing": fk.timing_for("delete"),
                    "on_update_timing": fk.timing_for("update"),
                }
            )

    for component in normalized_components:
        members = set(component)
        internal_fks = [
            fk
            for fk in foreign_keys
            if fk.from_table in members and fk.to_table in members
        ]
        is_cycle = len(component) > 1 or any(
            fk.from_table == fk.to_table for fk in internal_fks
        )
        if not is_cycle:
            continue
        cycle_groups.append(
            {
                "component_id": f"cycle-{len(cycle_groups) + 1}",
                "tables": list(component),
                "fk_ids": [fk.id for fk in internal_fks],
                "kind": "self-reference" if len(component) == 1 else "mutual-cycle",
                "handling": (
                    "Insert/update parent and child rows under deferred timing; "
                    "expand cascades inside the component with a visited-set guard; "
                    "for deletion, delete referencing rows before referenced rows when "
                    "the action is RESTRICT or NO ACTION, otherwise rely on the declared "
                    "CASCADE/SET NULL action. Intra-component order is schema declaration order."
                ),
            }
        )

    reverse_topological_order = list(reversed(topological_order))
    notes = [
        "Edges point from the referencing (child) table to the referenced (parent) table.",
        "topological_order is delete-safe: dependent rows are encountered before protected parents.",
        "reverse_topological_order is insert-safe: parents are available before children.",
        "Cascade expansion uses a transaction-local visited set to avoid repeated writes.",
    ]
    if cycle_groups:
        notes.append(
            "Cycle groups are condensed before ordering; deferred constraints plus the "
            "visited guard define the deterministic in-group execution order."
        )
    return DependencyGraph(
        edge_direction="referencing_table -> referenced_table (child -> parent)",
        edges=edges,
        topological_order=topological_order,
        reverse_topological_order=reverse_topological_order,
        components=normalized_components,
        cycle_groups=cycle_groups,
        self_references=self_references,
        notes=notes,
        table_rank=table_rank,
    )


def build_schema(document: dict[str, Any], foreign_key_document: dict[str, Any] | None = None) -> Schema:
    if not isinstance(document, dict):
        raise SchemaError("schema document must be a JSON object")
    raw_tables = document.get("tables")
    if not isinstance(raw_tables, list) or not raw_tables:
        raise SchemaError("schema.tables must be a non-empty array")
    tables: dict[str, Table] = {}
    for index, raw_table in enumerate(raw_tables):
        table = _parse_table(raw_table, declaration_index=index)
        if table.name in tables:
            raise SchemaError(f"duplicate table {table.name!r}")
        tables[table.name] = table

    if foreign_key_document is not None:
        raw_fks = foreign_key_document.get("foreign_keys", foreign_key_document)
    else:
        raw_fks = document.get("foreign_keys", [])
    if not isinstance(raw_fks, list):
        raise SchemaError("foreign_keys must be an array")

    foreign_keys = [
        _parse_foreign_key(raw_fk, declaration_index=index, tables=tables)
        for index, raw_fk in enumerate(raw_fks)
    ]
    if len({fk.id for fk in foreign_keys}) != len(foreign_keys):
        raise SchemaError("duplicate foreign-key ids")

    warnings: list[str] = []
    for fk in foreign_keys:
        if fk.timing == "DEFERRED" and (
            fk.on_delete == "RESTRICT" or fk.on_update == "RESTRICT"
        ):
            warnings.append(
                f"{fk.id}: RESTRICT is treated as immediate; SQL does not allow deferring RESTRICT."
            )
    graph = build_dependency_graph(tables, foreign_keys)
    return Schema(tables=tables, foreign_keys=foreign_keys, graph=graph, warnings=warnings)


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise SchemaError(f"{path}: top-level JSON value must be an object")
    return data


def load_schema(
    schema_path: str | Path | None = None,
    tables_path: str | Path | None = None,
    foreign_keys_path: str | Path | None = None,
) -> Schema:
    if schema_path is None and tables_path is None:
        raise SchemaError("provide --schema or --tables")
    base_document = load_json(schema_path if schema_path is not None else tables_path)
    fk_document = load_json(foreign_keys_path) if foreign_keys_path is not None else None
    return build_schema(base_document, fk_document)


def describe_action_matrix(foreign_keys: Iterable[ForeignKey]) -> dict[str, Any]:
    matrix: list[dict[str, Any]] = []
    for fk in foreign_keys:
        matrix.append(
            {
                "fk_id": fk.id,
                "on_delete": fk.on_delete,
                "on_update": fk.on_update,
                "effective_timing": fk.effective_timing,
                "on_delete_timing": fk.timing_for("delete"),
                "on_update_timing": fk.timing_for("update"),
                "relationship": (
                    f"{fk.from_table}({','.join(fk.from_columns)}) -> "
                    f"{fk.to_table}({','.join(fk.to_columns)})"
                ),
            }
        )
    return {
        "actions_present": sorted({fk.on_delete for fk in foreign_keys} | {fk.on_update for fk in foreign_keys}),
        "timings_present": sorted(
            {
                fk.timing_for("delete")
                for fk in foreign_keys
            }
            | {
                fk.timing_for("update")
                for fk in foreign_keys
            }
        ),
        "matrix": matrix,
    }
