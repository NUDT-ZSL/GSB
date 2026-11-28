from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import KernelError
from .util import read_json, sha256_json, write_json


SCHEMA: dict[str, dict[str, Any]] = {
    "fonds": {
        "primary_key": "fonds_no",
        "columns": ("fonds_no", "fonds_name", "category", "established_year"),
    },
    "cases": {
        "primary_key": "case_id",
        "columns": (
            "case_id",
            "fonds_no",
            "case_no",
            "title",
            "year",
            "retention_period",
        ),
        "foreign_keys": (("fonds_no", "fonds", "fonds_no"),),
    },
    "files": {
        "primary_key": "file_id",
        "columns": ("file_id", "case_id", "file_no", "pages", "media_type"),
        "foreign_keys": (("case_id", "cases", "case_id"),),
    },
}

BATCH_TABLE_ALIASES = {
    "case_files": "cases",
    "archives": "cases",
    "documents": "files",
}


@dataclass
class Catalog:
    tables: dict[str, list[dict[str, Any]]]
    version: int = 0
    applied_batches: list[str] = field(default_factory=list)

    def clone(self) -> "Catalog":
        return Catalog(
            tables={name: [dict(row) for row in rows] for name, rows in self.tables.items()},
            version=self.version,
            applied_batches=list(self.applied_batches),
        )

    def table(self, name: str, *, query: str | None = None) -> list[dict[str, Any]]:
        if name not in self.tables:
            raise KernelError(
                "E_SPEC_TABLE",
                f"unknown table '{name}'",
                query=query,
                field=name,
            )
        return self.tables[name]

    def row_count(self, name: str) -> int:
        return len(self.tables.get(name, ()))

    def table_digest(self, name: str) -> str:
        return sha256_json(self.tables.get(name, []))

    def validate(self, *, batch_id: str | None = None) -> None:
        query = f"batch:{batch_id}" if batch_id else None
        for table_name, schema in SCHEMA.items():
            rows = self.tables.get(table_name)
            if rows is None:
                raise KernelError(
                    "E_DATA_SCHEMA",
                    f"required table '{table_name}' is missing",
                    query=query,
                    field=table_name,
                )
            seen: set[Any] = set()
            primary_key = schema["primary_key"]
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    raise KernelError(
                        "E_DATA_SCHEMA",
                        f"row {index} of '{table_name}' is not an object",
                        query=query,
                        field=f"{table_name}[{index}]",
                    )
                missing = [column for column in schema["columns"] if column not in row]
                if missing:
                    raise KernelError(
                        "E_DATA_SCHEMA",
                        f"row {index} of '{table_name}' is missing column '{missing[0]}'",
                        query=query,
                        field=f"{table_name}[{index}].{missing[0]}",
                    )
                key = row[primary_key]
                if key in seen:
                    raise KernelError(
                        "E_DATA_DUPLICATE",
                        f"duplicate {table_name}.{primary_key} value '{key}'",
                        query=query,
                        field=f"{table_name}.{primary_key}",
                    )
                seen.add(key)

        fonds = {row["fonds_no"] for row in self.tables["fonds"]}
        case_ids = {row["case_id"] for row in self.tables["cases"]}
        for index, row in enumerate(self.tables["cases"]):
            if row["fonds_no"] not in fonds:
                code = "E_BATCH_FONDS" if batch_id else "E_DATA_FK"
                raise KernelError(
                    code,
                    f"case '{row['case_id']}' references unknown fonds '{row['fonds_no']}'",
                    query=query,
                    field=f"cases[{index}].fonds_no",
                    details={"case_id": row["case_id"], "fonds_no": row["fonds_no"]},
                )
        for index, row in enumerate(self.tables["files"]):
            if row["case_id"] not in case_ids:
                code = "E_BATCH_CASE" if batch_id else "E_DATA_FK"
                raise KernelError(
                    code,
                    f"file '{row['file_id']}' references unknown case '{row['case_id']}'",
                    query=query,
                    field=f"files[{index}].case_id",
                    details={"file_id": row["file_id"], "case_id": row["case_id"]},
                )

    def append_batch(self, batch: dict[str, Any], *, source: str | None = None) -> None:
        batch_id = str(batch.get("batch_id") or source or f"version-{self.version + 1}")
        if not isinstance(batch, dict):
            raise KernelError(
                "E_BATCH_JSON",
                "batch must be a JSON object",
                query=f"batch:{batch_id}",
                field="batch",
            )

        additions: dict[str, list[dict[str, Any]]] = {name: [] for name in SCHEMA}
        raw_tables: dict[str, Any] = {}
        for source_key, value in batch.items():
            normalized = BATCH_TABLE_ALIASES.get(source_key, source_key)
            if normalized in SCHEMA and isinstance(value, list):
                raw_tables[normalized] = value
        nested = batch.get("tables")
        if isinstance(nested, dict):
            for source_key, value in nested.items():
                normalized = BATCH_TABLE_ALIASES.get(source_key, source_key)
                if normalized in SCHEMA and isinstance(value, list):
                    raw_tables[normalized] = value

        for table_name, rows in raw_tables.items():
            if not isinstance(rows, list):
                raise KernelError(
                    "E_BATCH_JSON",
                    f"batch table '{table_name}' must be a list",
                    query=f"batch:{batch_id}",
                    field=f"batch.{table_name}",
                )
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    raise KernelError(
                        "E_BATCH_JSON",
                        f"row {index} of batch table '{table_name}' is not an object",
                        query=f"batch:{batch_id}",
                        field=f"batch.{table_name}[{index}]",
                    )
                additions[table_name].append(dict(row))

        candidate = self.clone()
        for table_name, rows in additions.items():
            candidate.tables[table_name].extend(copy.deepcopy(rows))
        candidate.validate(batch_id=batch_id)

        self.tables = candidate.tables
        self.version += 1
        self.applied_batches.append(batch_id)

    def manifest(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "applied_batches": list(self.applied_batches),
            "row_counts": {name: len(rows) for name, rows in self.tables.items()},
            "table_sha256": {name: self.table_digest(name) for name in SCHEMA},
        }


def load_catalog(
    directory: str | Path,
    *,
    version: int | None = None,
    batch_files: Iterable[str | Path] | None = None,
) -> tuple[Catalog, list[dict[str, Any]], dict[str, Any]]:
    root = Path(directory)
    tables: dict[str, list[dict[str, Any]]] = {}
    for table_name in SCHEMA:
        path = root / f"{table_name}.json"
        if not path.exists():
            raise KernelError(
                "E_DATA_SCHEMA",
                f"data file '{path.name}' is missing",
                field=path.name,
            )
        try:
            data = read_json(path)
        except (OSError, ValueError) as exc:
            raise KernelError(
                "E_DATA_JSON",
                f"cannot read data file '{path.name}': {exc}",
                field=path.name,
            ) from exc
        if not isinstance(data, list):
            raise KernelError(
                "E_DATA_SCHEMA",
                f"data file '{path.name}' must contain a JSON array",
                field=path.name,
            )
        tables[table_name] = data

    catalog = Catalog(tables)
    catalog.validate()

    manifest_path = root / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = read_json(manifest_path)
        except (OSError, ValueError) as exc:
            raise KernelError(
                "E_DATA_JSON",
                f"cannot read data manifest: {exc}",
                field="manifest.json",
            ) from exc
    else:
        manifest = {}
    declared_batches = manifest.get("batches", [])
    selected_batches: list[dict[str, Any]] = []

    if batch_files is not None:
        for file_name in batch_files:
            path = Path(file_name)
            if not path.is_absolute():
                path = root / path
            try:
                batch = read_json(path)
            except (OSError, ValueError) as exc:
                raise KernelError(
                    "E_BATCH_JSON",
                    f"cannot read batch '{path.name}': {exc}",
                    query=f"batch:{path.stem}",
                    field="batch",
                ) from exc
            selected_batches.append(batch)
    else:
        limit = len(declared_batches) if version is None else max(0, version)
        for entry in declared_batches[:limit]:
            file_name = entry["file"] if isinstance(entry, dict) else str(entry)
            path = root / file_name
            try:
                selected_batches.append(read_json(path))
            except (OSError, ValueError) as exc:
                raise KernelError(
                    "E_BATCH_JSON",
                    f"cannot read batch '{path.name}': {exc}",
                    query=f"batch:{path.stem}",
                    field="batch",
                ) from exc

    for batch in selected_batches:
        catalog.append_batch(batch)
    return catalog, selected_batches, manifest


def write_catalog_tables(directory: str | Path, catalog: Catalog) -> None:
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    for table_name, schema in SCHEMA.items():
        rows = catalog.tables.get(table_name, [])
        write_json(root / f"{table_name}.json", rows)
