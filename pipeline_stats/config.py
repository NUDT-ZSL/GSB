from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


class ConfigError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_error(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message}
        error.update(self.detail)
        return error


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[dict[str, Any], ...]
    collect_columns: tuple[str, ...]
    sample_limit: int
    bucket_count: int
    indexes: tuple[dict[str, Any], ...] = ()
    create_sql: str | None = None

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(column["name"] for column in self.columns)


@dataclass(frozen=True)
class QuerySpec:
    id: str
    table: str
    sql: str
    params: tuple[Any, ...] = ()
    predicates: tuple[dict[str, Any], ...] = ()
    description: str = ""


@dataclass(frozen=True)
class KernelConfig:
    schema_version: int
    sample_seed: int
    change_rate_threshold: float
    stale_threshold: float
    low_cardinality_threshold: int
    default_sample_limit: int
    default_bucket_count: int
    tables: tuple[TableSpec, ...]
    queries: tuple[QuerySpec, ...]
    source_path: str
    raw: Mapping[str, Any] = field(default_factory=dict)

    @property
    def table_map(self) -> dict[str, TableSpec]:
        return {table.name: table for table in self.tables}


def _read_json(path: str | Path, code: str) -> Any:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(code, f"JSON file not found: {source}", path=str(source)) from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(
            code,
            f"Invalid JSON in {source}: {exc.msg}",
            path=str(source),
            line=exc.lineno,
            column=exc.colno,
        ) from exc
    except OSError as exc:
        raise ConfigError(code, f"Unable to read {source}: {exc}", path=str(source)) from exc


def _non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(
            "E_INVALID_CONFIG",
            f"{field_name} must be a non-negative integer",
            field=field_name,
        )
    return value


def _threshold(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(
            "E_INVALID_CONFIG",
            f"{field_name} must be a number between 0 and 1",
            field=field_name,
        )
    converted = float(value)
    if not 0 <= converted <= 1:
        raise ConfigError(
            "E_INVALID_CONFIG",
            f"{field_name} must be between 0 and 1",
            field=field_name,
        )
    return converted


def load_config(path: str | Path) -> KernelConfig:
    raw = _read_json(path, "E_CONFIG_FILE")
    if not isinstance(raw, dict):
        raise ConfigError("E_INVALID_CONFIG", "configuration root must be an object")

    tables_raw = raw.get("tables")
    if not isinstance(tables_raw, list) or not tables_raw:
        raise ConfigError("E_INVALID_CONFIG", "tables must be a non-empty array")

    default_sample_limit = _non_negative_int(raw.get("default_sample_limit", 1000), "default_sample_limit")
    default_bucket_count = _non_negative_int(raw.get("default_bucket_count", 10), "default_bucket_count")
    low_cardinality_threshold = _non_negative_int(
        raw.get("low_cardinality_threshold", 32),
        "low_cardinality_threshold",
    )
    sample_seed = _non_negative_int(raw.get("sample_seed", 1), "sample_seed")
    schema_version = _non_negative_int(raw.get("schema_version", 1), "schema_version")
    change_rate_threshold = _threshold(raw.get("change_rate_threshold", 0.2), "change_rate_threshold")
    stale_threshold = _threshold(raw.get("stale_threshold", 0.15), "stale_threshold")

    tables: list[TableSpec] = []
    table_names: set[str] = set()
    for table_raw in tables_raw:
        if not isinstance(table_raw, dict):
            raise ConfigError("E_INVALID_CONFIG", "each table definition must be an object")
        name = table_raw.get("name")
        if not isinstance(name, str) or not name:
            raise ConfigError("E_INVALID_CONFIG", "table name must be a non-empty string")
        if name in table_names:
            raise ConfigError("E_INVALID_CONFIG", f"duplicate table definition: {name}", table=name)
        table_names.add(name)

        columns_raw = table_raw.get("columns", [])
        if not isinstance(columns_raw, list) or not columns_raw:
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"table {name} must define at least one column",
                table=name,
            )
        columns: list[dict[str, Any]] = []
        column_names: set[str] = set()
        column_order: list[str] = []
        for column_raw in columns_raw:
            if isinstance(column_raw, str):
                column = {"name": column_raw, "type": "TEXT"}
            elif isinstance(column_raw, dict):
                column = dict(column_raw)
            else:
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"table {name} has an invalid column definition",
                    table=name,
                )
            column_name = column.get("name")
            if not isinstance(column_name, str) or not column_name:
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"table {name} has a column without a name",
                    table=name,
                )
            if column_name in column_names:
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"duplicate column {name}.{column_name}",
                    table=name,
                    column=column_name,
                )
            column_names.add(column_name)
            column_order.append(column_name)
            column["type"] = str(column.get("type", "TEXT"))
            columns.append(column)

        collect_columns_raw = table_raw.get("collect_columns", column_order)
        if not isinstance(collect_columns_raw, list) or any(
            not isinstance(column, str) for column in collect_columns_raw
        ):
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"table {name} collect_columns must be an array of strings",
                table=name,
            )

        sample_limit = _non_negative_int(
            table_raw.get(
                "sample_limit",
                table_raw.get("sample_budget", default_sample_limit),
            ),
            f"{name}.sample_limit",
        )
        bucket_count = _non_negative_int(
            table_raw.get("bucket_count", default_bucket_count),
            f"{name}.bucket_count",
        )

        indexes_raw = table_raw.get("indexes", [])
        if not isinstance(indexes_raw, list):
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"table {name} indexes must be an array",
                table=name,
            )
        indexes: list[dict[str, Any]] = []
        for index_raw in indexes_raw:
            if not isinstance(index_raw, dict):
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"table {name} contains an invalid index definition",
                    table=name,
                )
            index_name = index_raw.get("name")
            index_columns = index_raw.get("columns")
            if not isinstance(index_name, str) or not index_name:
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"table {name} has an index without a name",
                    table=name,
                )
            if not isinstance(index_columns, list) or not index_columns or any(
                not isinstance(column, str) for column in index_columns
            ):
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"index {index_name} columns must be a non-empty string array",
                    table=name,
                )
            indexes.append(
                {
                    "name": index_name,
                    "columns": tuple(index_columns),
                    "unique": bool(index_raw.get("unique", False)),
                }
            )

        create_sql = table_raw.get("create_sql")
        if create_sql is not None and not isinstance(create_sql, str):
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"table {name} create_sql must be a string",
                table=name,
            )

        tables.append(
            TableSpec(
                name=name,
                columns=tuple(columns),
                collect_columns=tuple(collect_columns_raw),
                sample_limit=sample_limit,
                bucket_count=bucket_count,
                indexes=tuple(indexes),
                create_sql=create_sql,
            )
        )

    queries_raw = raw.get("queries", [])
    if not isinstance(queries_raw, list):
        raise ConfigError("E_INVALID_CONFIG", "queries must be an array")
    queries: list[QuerySpec] = []
    query_ids: set[str] = set()
    for query_raw in queries_raw:
        if not isinstance(query_raw, dict):
            raise ConfigError("E_INVALID_CONFIG", "each query must be an object")
        query_id = query_raw.get("id")
        table_name = query_raw.get("table")
        sql = query_raw.get("sql")
        if not isinstance(query_id, str) or not query_id:
            raise ConfigError("E_INVALID_CONFIG", "query id must be a non-empty string")
        if query_id in query_ids:
            raise ConfigError("E_INVALID_CONFIG", f"duplicate query id: {query_id}", query=query_id)
        query_ids.add(query_id)
        if not isinstance(table_name, str) or not table_name:
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"query {query_id} must name a table",
                query=query_id,
            )
        if not isinstance(sql, str) or not sql.strip():
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"query {query_id} must contain SQL",
                query=query_id,
            )
        if not sql.lstrip().lower().startswith(("select", "with")):
            raise ConfigError(
                "E_INVALID_QUERY",
                f"query {query_id} must be a read-only SELECT or WITH statement",
                query=query_id,
            )
        params_raw = query_raw.get("params", [])
        predicates_raw = query_raw.get("predicates", [])
        if not isinstance(params_raw, list):
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"query {query_id} params must be an array",
                query=query_id,
            )
        if not isinstance(predicates_raw, list) or any(
            not isinstance(predicate, dict) for predicate in predicates_raw
        ):
            raise ConfigError(
                "E_INVALID_CONFIG",
                f"query {query_id} predicates must be an array of objects",
                query=query_id,
            )
        for predicate in predicates_raw:
            if not isinstance(predicate.get("column"), str) or not isinstance(predicate.get("op"), str):
                raise ConfigError(
                    "E_INVALID_CONFIG",
                    f"query {query_id} predicates need column and op",
                    query=query_id,
                )
        queries.append(
            QuerySpec(
                id=query_id,
                table=table_name,
                sql=sql,
                params=tuple(params_raw),
                predicates=tuple(dict(predicate) for predicate in predicates_raw),
                description=str(query_raw.get("description", "")),
            )
        )

    return KernelConfig(
        schema_version=schema_version,
        sample_seed=sample_seed,
        change_rate_threshold=change_rate_threshold,
        stale_threshold=stale_threshold,
        low_cardinality_threshold=low_cardinality_threshold,
        default_sample_limit=default_sample_limit,
        default_bucket_count=default_bucket_count,
        tables=tuple(tables),
        queries=tuple(queries),
        source_path=str(Path(path)),
        raw=raw,
    )


def load_changes(path: str | Path) -> dict[str, Any]:
    raw = _read_json(path, "E_CHANGES_FILE")
    if not isinstance(raw, dict):
        raise ConfigError("E_INVALID_CHANGES", "change-count file root must be an object")
    tables = raw.get("tables", raw)
    if not isinstance(tables, dict):
        raise ConfigError("E_INVALID_CHANGES", "tables in change-count file must be an object")
    return {
        "tables": tables,
        "raw": raw,
        "path": str(Path(path)),
    }
