"""Physical schema metadata used by parsing and the cost model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

PAGE_SIZE_BYTES = 4096


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    width_bytes: int


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[ColumnSpec, ...]

    @property
    def row_width_bytes(self) -> int:
        return sum(column.width_bytes for column in self.columns)

    def column(self, name: str) -> ColumnSpec | None:
        lowered = name.lower()
        for column in self.columns:
            if column.name.lower() == lowered:
                return column
        return None

    def column_names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)


@dataclass(frozen=True)
class Schema:
    tables: tuple[TableSpec, ...]

    def __post_init__(self) -> None:
        names = {table.name.lower() for table in self.tables}
        if len(names) != len(self.tables):
            raise ValueError("duplicate table names in schema")

    def table(self, name: str) -> TableSpec | None:
        lowered = name.lower()
        for table in self.tables:
            if table.name.lower() == lowered:
                return table
        return None

    def require_table(self, name: str) -> TableSpec:
        table = self.table(name)
        if table is None:
            raise KeyError(name)
        return table

    def column_width(self, table_name: str, column_name: str) -> int:
        table = self.require_table(table_name)
        column = table.column(column_name)
        if column is None:
            raise KeyError(column_name)
        return column.width_bytes

    def width_for_columns(self, table_name: str, columns: Iterable[str]) -> int:
        table = self.require_table(table_name)
        seen: set[str] = set()
        total = 0
        for name in columns:
            if name == "*":
                return table.row_width_bytes
            lowered = name.lower()
            if lowered in seen:
                continue
            column = table.column(name)
            if column is None:
                raise KeyError(name)
            seen.add(lowered)
            total += column.width_bytes
        return total


SCHEMA = Schema(
    tables=(
        TableSpec(
            name="components",
            columns=(
                ColumnSpec("component_id", 8),
                ColumnSpec("bridge_id", 24),
                ColumnSpec("component_type", 16),
                ColumnSpec("span_m", 8),
                ColumnSpec("material", 16),
                ColumnSpec("commission_year", 8),
                ColumnSpec("load_rating", 8),
                ColumnSpec("inspection_note", 48),
            ),
        ),
        TableSpec(
            name="measurement_points",
            columns=(
                ColumnSpec("point_id", 8),
                ColumnSpec("component_id", 8),
                ColumnSpec("sensor_code", 24),
                ColumnSpec("sensor_type", 16),
                ColumnSpec("channel_no", 8),
                ColumnSpec("install_date", 16),
                ColumnSpec("active", 8),
                ColumnSpec("description", 48),
            ),
        ),
        TableSpec(
            name="sensor_events",
            columns=(
                ColumnSpec("event_id", 8),
                ColumnSpec("point_id", 8),
                ColumnSpec("event_hour", 16),
                ColumnSpec("value", 8),
                ColumnSpec("quality", 8),
                ColumnSpec("observed_at", 24),
                ColumnSpec("raw_payload", 128),
            ),
        ),
    )
)
