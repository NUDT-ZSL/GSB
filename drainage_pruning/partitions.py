"""Partition discovery, naming rules, and SQLite readers."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterable

from .timeutil import normalize_timestamp


TELEMETRY_COLUMNS = (
    "station_id",
    "collected_at",
    "level_m",
    "flow_m3s",
    "device_status",
)


@dataclass(frozen=True)
class Partition:
    station_id: str
    partition_date: date
    path: Path
    exists: bool = True

    @property
    def partition_id(self) -> str:
        return f"{self.station_id}/{self.partition_date.isoformat()}"


def canonical_partition_path(root: Path, station_id: str, partition_date: date) -> Path:
    return root / station_id / f"{partition_date.isoformat()}.sqlite"


def _partition_from_path(root: Path, path: Path) -> Partition | None:
    relative = path.relative_to(root)
    parts = relative.parts
    filename = parts[-1]
    if not filename.lower().endswith(".sqlite"):
        return None

    stem = Path(filename).stem
    try:
        parsed_date = date.fromisoformat(stem)
    except ValueError:
        parsed_date = None

    if parsed_date is not None:
        if len(parts) == 2:
            station_id = parts[0]
        elif len(parts) >= 3:
            parent = path.parent
            station_id = parent.name
            if station_id.startswith("station="):
                station_id = station_id.split("=", 1)[1]
            elif station_id.startswith("date=") and len(parts) >= 4:
                station_part = parts[-3]
                station_id = (
                    station_part.split("=", 1)[1]
                    if station_part.startswith("station=")
                    else station_part
                )
        else:
            station_id = stem
        return Partition(station_id=station_id, partition_date=parsed_date, path=path)

    if len(parts) == 3 and parts[-1].lower() in {"telemetry.sqlite", "data.sqlite"}:
        station_part = parts[0]
        date_part = parts[1]
        station_id = station_part.split("=", 1)[1] if "=" in station_part else station_part
        date_text = date_part.split("=", 1)[1] if "=" in date_part else date_part
        try:
            parsed_date = date.fromisoformat(date_text)
        except ValueError:
            return None
        return Partition(station_id=station_id, partition_date=parsed_date, path=path)

    # Fallback for a flat naming rule: <station>_<YYYY-MM-DD>.sqlite.
    if len(parts) == 1:
        marker = filename.lower().rfind("_")
        if marker > 0:
            station_id = filename[:marker]
            date_text = filename[marker + 1 : -len(".sqlite")]
            try:
                parsed_date = date.fromisoformat(date_text)
            except ValueError:
                return None
            return Partition(station_id=station_id, partition_date=parsed_date, path=path)
    return None


def discover_partitions(root: str | Path) -> dict[str, Partition]:
    root_path = Path(root)
    if not root_path.exists():
        raise FileNotFoundError(f"分区目录不存在: {root_path}")
    if not root_path.is_dir():
        raise NotADirectoryError(f"分区路径不是目录: {root_path}")

    result: dict[str, Partition] = {}
    for path in sorted(root_path.rglob("*.sqlite")):
        if not path.is_file():
            continue
        partition = _partition_from_path(root_path, path)
        if partition is None:
            continue
        if partition.partition_id in result:
            raise ValueError(
                f"分区编号重复: {partition.partition_id} "
                f"({result[partition.partition_id].path}, {path})"
            )
        result[partition.partition_id] = partition
    return result


def make_missing_partition(
    root: str | Path, station_id: str, partition_date: date
) -> Partition:
    return Partition(
        station_id=station_id,
        partition_date=partition_date,
        path=canonical_partition_path(Path(root), station_id, partition_date),
        exists=False,
    )


def _read_only_connection(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def read_telemetry(path: str | Path) -> list[dict[str, object]]:
    path_obj = Path(path)
    if not path_obj.exists():
        return []
    connection = _read_only_connection(path_obj)
    try:
        cursor = connection.execute(
            "SELECT station_id, collected_at, level_m, flow_m3s, device_status "
            "FROM telemetry"
        )
        return [
            {
                "station_id": str(row["station_id"]),
                "collected_at": normalize_timestamp(str(row["collected_at"])),
                "level_m": row["level_m"],
                "flow_m3s": row["flow_m3s"],
                "device_status": row["device_status"],
            }
            for row in cursor
        ]
    finally:
        connection.close()


def count_telemetry(path: str | Path) -> int:
    path_obj = Path(path)
    if not path_obj.exists():
        return 0
    connection = _read_only_connection(path_obj)
    try:
        row = connection.execute("SELECT COUNT(*) AS n FROM telemetry").fetchone()
        return int(row["n"])
    finally:
        connection.close()


def inspection_db_path(root: str | Path, station_id: str) -> Path:
    return Path(root) / f"{station_id}.sqlite"


def read_inspection_records(
    root: str | Path, station_ids: Iterable[str]
) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for station_id in station_ids:
        path = inspection_db_path(root, station_id)
        if not path.exists():
            continue
        connection = _read_only_connection(path)
        try:
            cursor = connection.execute(
                "SELECT station_id, inspected_at, anomaly_flag, note "
                "FROM inspection_records ORDER BY inspected_at"
            )
            for row in cursor:
                records.append(
                    {
                        "station_id": str(row["station_id"]),
                        "inspected_at": normalize_timestamp(str(row["inspected_at"])),
                        "anomaly_flag": row["anomaly_flag"],
                        "note": row["note"],
                    }
                )
        finally:
            connection.close()
    return records

