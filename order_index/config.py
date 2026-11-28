from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SUPPORTED_COLLATIONS = {"BINARY", "NOCASE", "RTRIM"}
SUPPORTED_ORDERS = {"ASC", "DESC"}


class ConfigurationError(ValueError):
    pass


def quote_identifier(value: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise ConfigurationError(f"unsafe SQL identifier: {value!r}")
    return '"' + value.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class KeyColumn:
    name: str
    collation: str = "BINARY"
    order: str = "ASC"

    def __post_init__(self) -> None:
        if not IDENTIFIER_RE.fullmatch(self.name):
            raise ConfigurationError(f"invalid key column: {self.name!r}")
        if self.collation.upper() not in SUPPORTED_COLLATIONS:
            raise ConfigurationError(f"unsupported collation: {self.collation!r}")
        if self.order.upper() not in SUPPORTED_ORDERS:
            raise ConfigurationError(f"unsupported sort order: {self.order!r}")
        object.__setattr__(self, "collation", self.collation.upper())
        object.__setattr__(self, "order", self.order.upper())


@dataclass(frozen=True)
class IndexDefinition:
    id: str
    table: str
    row_id_column: str
    key_columns: tuple[KeyColumn, ...]
    unique: bool
    partition_count: int
    description: str = ""

    def __post_init__(self) -> None:
        for identifier in (self.id, self.table, self.row_id_column):
            if not IDENTIFIER_RE.fullmatch(identifier):
                raise ConfigurationError(f"invalid identifier: {identifier!r}")
        if not self.key_columns:
            raise ConfigurationError(f"index {self.id!r} has no key columns")
        if self.partition_count < 1:
            raise ConfigurationError(f"index {self.id!r} has invalid partition_count")

    @property
    def index_table(self) -> str:
        return f"_oidx_{self.id}"

    @property
    def baseline_table(self) -> str:
        return f"_baseidx_{self.id}"

    @property
    def lookup_index(self) -> str:
        return f"_oidx_lookup_{self.id}"

    @property
    def unique_index(self) -> str:
        return f"_oidx_unique_{self.id}"

    @property
    def key_names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.key_columns)

    def key_from_row(self, row: dict[str, Any]) -> tuple[Any, ...]:
        return tuple(row[column.name] for column in self.key_columns)


@dataclass(frozen=True)
class QueryPredicate:
    column: str
    value: Any


@dataclass(frozen=True)
class QueryDefinition:
    id: str
    index_id: str
    table: str
    row_id_column: str
    predicates: tuple[QueryPredicate, ...]


@dataclass(frozen=True)
class Configuration:
    seed: int
    scan_chunk_size: int
    indexes: tuple[IndexDefinition, ...]
    queries: tuple[QueryDefinition, ...]

    def index_by_id(self, index_id: str) -> IndexDefinition:
        for definition in self.indexes:
            if definition.id == index_id:
                return definition
        raise ConfigurationError(f"unknown index: {index_id!r}")

    def indexes_for_table(self, table: str) -> tuple[IndexDefinition, ...]:
        return tuple(definition for definition in self.indexes if definition.table == table)


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{label} must be an object")
    return value


def load_configuration(path: str | Path) -> Configuration:
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigurationError(f"configuration not found: {source}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"invalid configuration JSON: {exc}") from exc

    root = _require_dict(raw, "configuration")
    indexes_raw = root.get("indexes")
    queries_raw = root.get("queries")
    if not isinstance(indexes_raw, list) or not indexes_raw:
        raise ConfigurationError("configuration.indexes must be a non-empty array")
    if not isinstance(queries_raw, list) or not queries_raw:
        raise ConfigurationError("configuration.queries must be a non-empty array")

    indexes: list[IndexDefinition] = []
    seen_ids: set[str] = set()
    for item in indexes_raw:
        data = _require_dict(item, "index definition")
        index_id = str(data.get("id", ""))
        if index_id in seen_ids:
            raise ConfigurationError(f"duplicate index id: {index_id!r}")
        seen_ids.add(index_id)
        key_columns: list[KeyColumn] = []
        keys_raw = data.get("key_columns")
        if not isinstance(keys_raw, list):
            raise ConfigurationError(f"index {index_id!r} key_columns must be an array")
        for key_raw in keys_raw:
            key = _require_dict(key_raw, f"index {index_id!r} key column")
            key_columns.append(
                KeyColumn(
                    name=str(key.get("name", "")),
                    collation=str(key.get("collation", "BINARY")),
                    order=str(key.get("order", "ASC")),
                )
            )
        indexes.append(
            IndexDefinition(
                id=index_id,
                table=str(data.get("table", "")),
                row_id_column=str(data.get("row_id_column", "")),
                key_columns=tuple(key_columns),
                unique=bool(data.get("unique", False)),
                partition_count=int(data.get("partition_count", 8)),
                description=str(data.get("description", "")),
            )
        )

    query_ids: set[str] = set()
    queries: list[QueryDefinition] = []
    for item in queries_raw:
        data = _require_dict(item, "query definition")
        query_id = str(data.get("id", ""))
        if query_id in query_ids:
            raise ConfigurationError(f"duplicate query id: {query_id!r}")
        query_ids.add(query_id)
        predicates_raw = data.get("predicates")
        if not isinstance(predicates_raw, list) or not predicates_raw:
            raise ConfigurationError(f"query {query_id!r} predicates must be a non-empty array")
        predicates = []
        for predicate_raw in predicates_raw:
            predicate = _require_dict(predicate_raw, f"query {query_id!r} predicate")
            predicates.append(
                QueryPredicate(
                    column=str(predicate.get("column", "")),
                    value=predicate.get("value"),
                )
            )
        queries.append(
            QueryDefinition(
                id=query_id,
                index_id=str(data.get("index_id", "")),
                table=str(data.get("table", "")),
                row_id_column=str(data.get("row_id_column", "")),
                predicates=tuple(predicates),
            )
        )

    return Configuration(
        seed=int(root.get("seed", 20261129)),
        scan_chunk_size=int(root.get("scan_chunk_size", 8)),
        indexes=tuple(indexes),
        queries=tuple(queries),
    )


def definition_to_dict(definition: IndexDefinition) -> dict[str, Any]:
    return {
        "id": definition.id,
        "table": definition.table,
        "row_id_column": definition.row_id_column,
        "key_columns": [
            {"name": key.name, "collation": key.collation, "order": key.order}
            for key in definition.key_columns
        ],
        "unique": definition.unique,
        "partition_count": definition.partition_count,
        "description": definition.description,
    }
