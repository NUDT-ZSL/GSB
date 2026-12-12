from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .config import COMMON_FEATURES, LABEL_CODE


META_COLUMNS = {
    "row_id",
    "id",
    "sample_id",
    "station_id",
    "station",
    "site_id",
    "split",
    "data_split",
    "role",
    "label",
    "label_cn",
    "label_code",
    "grade",
    "grade_code",
    "observed_at",
    "timestamp",
    "event_time",
    "sample_seq",
}


@dataclass
class TableData:
    station_id: str
    split: str
    X: np.ndarray
    columns: list[str]
    y: np.ndarray | None = None
    row_ids: np.ndarray | None = None

    def __post_init__(self) -> None:
        if self.X.ndim != 2 or self.X.shape[1] != len(self.columns):
            raise ValueError(f"Invalid table shape for {self.station_id}/{self.split}")


@dataclass
class LoadedDataset:
    data_dir: Path
    columns: list[str]
    manifest: dict[str, Any] = field(default_factory=dict)
    source: dict[str, dict[str, TableData]] = field(default_factory=dict)
    target_labeled: dict[str, dict[str, TableData]] = field(default_factory=dict)
    target_unlabeled: dict[str, TableData] = field(default_factory=dict)
    source_all_train: TableData | None = None
    source_all_holdout: TableData | None = None

    def target_ids(self) -> list[str]:
        return sorted(set(self.target_labeled) | set(self.target_unlabeled))

    def station_feature_columns(self, station_id: str) -> list[str]:
        available: set[str] = set()
        for split_table in self.target_labeled.get(station_id, {}).values():
            for column_index, name in enumerate(split_table.columns):
                if np.isfinite(split_table.X[:, column_index]).any():
                    available.add(name)
        unlabeled = self.target_unlabeled.get(station_id)
        if unlabeled is not None:
            for column_index, name in enumerate(unlabeled.columns):
                if np.isfinite(unlabeled.X[:, column_index]).any():
                    available.add(name)
        common = [name for name in COMMON_FEATURES if name in available]
        extras = [name for name in self.columns if name not in COMMON_FEATURES and name in available]
        return [*common, *extras]


def _read_sqlite_table(
    conn: sqlite3.Connection,
    table: str,
    columns: list[str],
    labeled: bool,
) -> list[TableData]:
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    if not exists:
        return []
    quoted_columns = ", ".join(f'"{name}"' for name in columns)
    label_select = "label_code" if labeled else "0 AS label_code"
    query = f'SELECT row_id, station_id, split, {label_select}, {quoted_columns} FROM "{table}" ORDER BY row_id'
    rows = conn.execute(query).fetchall()
    if not rows:
        return []

    row_ids = np.asarray([row[0] for row in rows], dtype=np.int64)
    stations = np.asarray([str(row[1]) for row in rows])
    splits = np.asarray([str(row[2]) for row in rows])
    labels = np.asarray([int(row[3]) for row in rows], dtype=np.int64) if labeled else None
    X = np.empty((len(rows), len(columns)), dtype=np.float64)
    for column_index, _ in enumerate(columns):
        offset = 4 + column_index
        X[:, column_index] = np.asarray([row[offset] for row in rows], dtype=np.float64)

    grouped: list[TableData] = []
    for station_id in sorted(set(stations)):
        for split in sorted(set(splits[stations == station_id])):
            mask = (stations == station_id) & (splits == split)
            grouped.append(
                TableData(
                    station_id=station_id,
                    split=split,
                    X=np.ascontiguousarray(X[mask]),
                    columns=list(columns),
                    y=None if labels is None else np.ascontiguousarray(labels[mask]),
                    row_ids=np.ascontiguousarray(row_ids[mask]),
                )
            )
    return grouped


def _columns_from_sqlite(conn: sqlite3.Connection, table: str, manifest_columns: list[str] | None) -> list[str]:
    if manifest_columns:
        info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        actual = {row[1] for row in info}
        return [name for name in manifest_columns if name in actual]
    info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [row[1] for row in info if row[1] not in META_COLUMNS]


def load_sqlite_dataset(data_dir: Path) -> LoadedDataset | None:
    db_path = data_dir / "air_monitoring.sqlite3"
    if not db_path.exists():
        candidates = sorted(data_dir.glob("*.sqlite3")) + sorted(data_dir.glob("*.db"))
        if not candidates:
            return None
        db_path = candidates[0]

    manifest_path = data_dir / "manifest.json"
    manifest: dict[str, Any] = {}
    manifest_columns: list[str] | None = None
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_columns = list(manifest.get("columns", {}).get("all", [])) or None

    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    try:
        probe = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        table_names = {str(row[0]) for row in probe}
        source_table = "source_labeled" if "source_labeled" in table_names else next((t for t in table_names if "source" in t.lower()), None)
        target_labeled_table = "target_labeled" if "target_labeled" in table_names else next((t for t in table_names if "target" in t.lower() and "unlabel" not in t.lower()), None)
        target_unlabeled_table = "target_unlabeled" if "target_unlabeled" in table_names else next((t for t in table_names if "unlabel" in t.lower()), None)
        if not source_table or not target_labeled_table:
            return None

        columns = _columns_from_sqlite(conn, source_table, manifest_columns)
        dataset = LoadedDataset(data_dir=data_dir, columns=columns, manifest=manifest)
        for table_data in _read_sqlite_table(conn, source_table, columns, True):
            dataset.source.setdefault(table_data.station_id, {})[table_data.split] = table_data
        for table_data in _read_sqlite_table(conn, target_labeled_table, columns, True):
            dataset.target_labeled.setdefault(table_data.station_id, {})[table_data.split] = table_data
        if target_unlabeled_table:
            for table_data in _read_sqlite_table(conn, target_unlabeled_table, columns, False):
                dataset.target_unlabeled[table_data.station_id] = table_data
    finally:
        conn.close()

    dataset.source_all_train = _concatenate_tables(list(dataset.source.values()), "train")
    dataset.source_all_holdout = _concatenate_tables(list(dataset.source.values()), "holdout")
    return dataset


def _concatenate_tables(station_maps: Iterable[dict[str, TableData]], split: str) -> TableData | None:
    tables = [station_map[split] for station_map in station_maps if split in station_map]
    if not tables:
        return None
    X = np.concatenate([table.X for table in tables], axis=0)
    y_parts = [table.y for table in tables if table.y is not None]
    y = np.concatenate(y_parts) if y_parts else None
    ids = np.concatenate([table.row_ids if table.row_ids is not None else np.arange(len(table.X)) for table in tables])
    station_ids = np.concatenate([np.full(len(table.X), table.station_id) for table in tables])
    return TableData(
        station_id="ALL_SOURCE",
        split=split,
        X=X,
        columns=list(tables[0].columns),
        y=y,
        row_ids=ids,
    )


def _parse_label(value: str) -> int | None:
    text = str(value).strip().lower()
    if text in LABEL_CODE:
        return LABEL_CODE[text]
    chinese = {"优良": 0, "良好": 0, "good": 0, "轻度": 1, "轻度污染": 1, "light": 1, "中度": 1, "重度": 2, "重度污染": 2, "heavy": 2, "严重": 2}
    if text in chinese:
        return chinese[text]
    try:
        code = int(float(text))
        if code in (0, 1, 2):
            return code
    except ValueError:
        return None
    return None


def load_csv_dataset(data_dir: Path) -> LoadedDataset | None:
    csv_files = sorted(data_dir.glob("*.csv"))
    if not csv_files:
        return None
    source_path = next((p for p in csv_files if "source" in p.name.lower()), None)
    target_labeled_path = next((p for p in csv_files if "target" in p.name.lower() and ("label" in p.name.lower() or "annot" in p.name.lower() or "train" in p.name.lower())), None)
    target_unlabeled_path = next((p for p in csv_files if "unlabel" in p.name.lower() or "feature" in p.name.lower()), None)
    if not source_path or not target_labeled_path:
        return None

    def read_csv_table(path: Path, labeled: bool) -> list[TableData]:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = list(reader.fieldnames or [])
            feature_names = [name for name in headers if name not in META_COLUMNS and not name.lower().endswith("_cn")]
            rows = list(reader)
        if not rows:
            return []
        X = np.full((len(rows), len(feature_names)), np.nan, dtype=np.float64)
        y = np.full(len(rows), -1, dtype=np.int64) if labeled else None
        stations: list[str] = []
        splits: list[str] = []
        for row_index, row in enumerate(rows):
            stations.append(str(row.get("station_id") or row.get("station") or row.get("site_id") or path.stem))
            splits.append(str(row.get("split") or row.get("data_split") or ("holdout" if "holdout" in path.name.lower() or "val" in path.name.lower() else "train")))
            if labeled:
                label_value = row.get("label_code") or row.get("label") or row.get("grade") or row.get("grade_code") or ""
                parsed = _parse_label(label_value)
                y[row_index] = parsed if parsed is not None else 0
            for column_index, name in enumerate(feature_names):
                raw = row.get(name, "")
                try:
                    X[row_index, column_index] = float(raw) if raw not in ("", None, "NA", "NaN", "null") else np.nan
                except (TypeError, ValueError):
                    X[row_index, column_index] = np.nan
        result: list[TableData] = []
        station_arr = np.asarray(stations)
        split_arr = np.asarray(splits)
        for station_id in sorted(set(stations)):
            for split in sorted(set(split_arr[station_arr == station_id])):
                mask = (station_arr == station_id) & (split_arr == split)
                result.append(
                    TableData(
                        station_id=station_id,
                        split=split,
                        X=np.ascontiguousarray(X[mask]),
                        columns=feature_names,
                        y=None if y is None else np.ascontiguousarray(y[mask]),
                    )
                )
        return result

    columns: list[str] = []
    for path in [source_path, target_labeled_path, target_unlabeled_path]:
        if path and not columns:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                headers = list(csv.DictReader(handle).fieldnames or [])
            columns = [name for name in headers if name not in META_COLUMNS and not name.lower().endswith("_cn")]
    dataset = LoadedDataset(data_dir=data_dir, columns=columns, manifest={"loader": "csv"})
    for table in read_csv_table(source_path, True):
        dataset.source.setdefault(table.station_id, {})[table.split] = table
    for table in read_csv_table(target_labeled_path, True):
        dataset.target_labeled.setdefault(table.station_id, {})[table.split] = table
    if target_unlabeled_path:
        for table in read_csv_table(target_unlabeled_path, False):
            dataset.target_unlabeled[table.station_id] = table
    dataset.source_all_train = _concatenate_tables(list(dataset.source.values()), "train")
    dataset.source_all_holdout = _concatenate_tables(list(dataset.source.values()), "holdout")
    return dataset


def load_dataset(data_dir: Path | str) -> LoadedDataset:
    path = Path(data_dir)
    loaded = load_sqlite_dataset(path)
    if loaded is not None:
        return loaded
    loaded_csv = load_csv_dataset(path)
    if loaded_csv is not None:
        return loaded_csv
    raise FileNotFoundError(f"No supported SQLite/CSV monitoring dataset found in {path}")
