"""Partitioned CSV storage, fixed column contracts and deterministic catalog."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterator

from .predicate import parse_datetime


TELEMETRY_COLUMNS = [
    "record_id",
    "station_id",
    "observed_at",
    "water_level_m",
    "gate_position_m",
    "alarm_code",
    "quality_flag",
]

OPENING_COLUMNS = [
    "confirm_id",
    "station_id",
    "confirmed_at",
    "open_degree_m",
    "operator_id",
    "confirm_status",
]

SOURCE_SPECS: dict[str, dict[str, Any]] = {
    "telemetry": {
        "directory": "telemetry",
        "columns": TELEMETRY_COLUMNS,
        "time_field": "observed_at",
        "numeric_columns": {"water_level_m": float, "gate_position_m": float},
        "timestamp_columns": ["observed_at"],
        "partition_prefix": "T",
        "label": "闸位遥测",
    },
    "opening": {
        "directory": "opening",
        "columns": OPENING_COLUMNS,
        "time_field": "confirmed_at",
        "numeric_columns": {"open_degree_m": float},
        "timestamp_columns": ["confirmed_at"],
        "partition_prefix": "O",
        "label": "开闸确认",
    },
}


class PartitionParseError(Exception):
    """One or more rows/files in a partition violate the storage contract."""

    def __init__(
        self,
        source: str,
        partition_id: str,
        path: str,
        issues: list[dict[str, Any]],
        missing_columns: list[str] | None = None,
    ) -> None:
        self.source = source
        self.partition_id = partition_id
        self.path = path
        self.issues = issues
        self.missing_columns = missing_columns or []
        detail = "; ".join(
            f"row={item.get('row_number')} field={item.get('field')} reason={item.get('reason')}"
            for item in issues[:5]
        )
        if missing_columns:
            detail = f"missing columns {missing_columns}; {detail}"
        super().__init__(f"{source}/{partition_id}: {detail}")


@dataclass
class SplitInfo:
    split_id: str
    path: Path
    row_count: int = 0
    station_ids: list[str] = field(default_factory=list)
    byte_size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "split_id": self.split_id,
            "path": str(self.path),
            "row_count": self.row_count,
            "station_ids": sorted(set(self.station_ids)),
            "byte_size": self.byte_size,
        }


@dataclass
class PartitionInfo:
    source: str
    partition_id: str
    dt: str
    hour: str
    directory: Path
    splits: list[SplitInfo]
    row_count: int
    station_cardinality: int
    station_ids: list[str]
    station_counts: dict[str, int]
    start_time: str
    end_time: str

    @property
    def partition_ref(self) -> str:
        return f"{self.source}:dt={self.dt}/hour={self.hour}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "partition_id": self.partition_id,
            "partition_ref": self.partition_ref,
            "dt": self.dt,
            "hour": self.hour,
            "directory": str(self.directory),
            "row_count": self.row_count,
            "station_cardinality": self.station_cardinality,
            "station_ids": self.station_ids,
            "station_counts": self.station_counts,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "splits": [split.to_dict() for split in self.splits],
        }


def partition_id_for(source: str, dt: str, hour: str) -> str:
    spec = SOURCE_SPECS[source]
    return f"{spec['partition_prefix']}_{dt.replace('-', '')}H{hour}"


def _partition_parts(path: Path, source: str) -> tuple[str, str]:
    dt = hour = ""
    for part in path.parts:
        if part.startswith("dt="):
            dt = part.split("=", 1)[1]
        elif part.startswith("hour="):
            hour = part.split("=", 1)[1]
    if not dt or not hour:
        raise ValueError(f"partition path must contain dt= and hour=: {path}")
    return dt, hour


def discover_partitions(root: str | Path, source: str) -> list[PartitionInfo]:
    root_path = Path(root)
    spec = SOURCE_SPECS[source]
    source_dir = root_path / spec["directory"]
    if not source_dir.exists():
        raise FileNotFoundError(f"missing source directory: {source_dir}")

    by_partition: dict[tuple[str, str], list[Path]] = {}
    for csv_path in sorted(source_dir.rglob("*.csv")):
        dt, hour = _partition_parts(csv_path, source)
        by_partition.setdefault((dt, hour), []).append(csv_path)

    partitions: list[PartitionInfo] = []
    for (dt, hour), files in sorted(by_partition.items()):
        pid = partition_id_for(source, dt, hour)
        splits: list[SplitInfo] = []
        total_rows = 0
        for csv_path in files:
            split_id = csv_path.stem
            row_count, station_ids = count_csv_rows(csv_path)
            split = SplitInfo(
                split_id=split_id,
                path=csv_path,
                row_count=row_count,
                station_ids=sorted(set(station_ids)),
                byte_size=csv_path.stat().st_size,
            )
            splits.append(split)
            total_rows += row_count

        # Re-count station frequencies directly for load skew explanation.
        station_counts = count_station_frequencies(files, source)
        all_stations = sorted(station_counts)
        start = parse_datetime(f"{dt}T{hour}:00:00+08:00")
        end = start + timedelta(hours=1)
        partitions.append(
            PartitionInfo(
                source=source,
                partition_id=pid,
                dt=dt,
                hour=hour,
                directory=files[0].parent,
                splits=splits,
                row_count=total_rows,
                station_cardinality=len(all_stations),
                station_ids=all_stations,
                station_counts=station_counts,
                start_time=start.isoformat(),
                end_time=end.isoformat(),
            )
        )
    return partitions


def count_csv_rows(path: Path) -> tuple[int, list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        station_index = None
        if reader.fieldnames:
            station_index = reader.fieldnames.index("station_id") if "station_id" in reader.fieldnames else None
        stations: set[str] = set()
        count = 0
        for row in reader:
            count += 1
            if station_index is not None and row.get("station_id"):
                stations.add(str(row["station_id"]))
    return count, sorted(stations)


def count_station_frequencies(files: list[Path], source: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in files:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if "station_id" not in (reader.fieldnames or []):
                continue
            for row in reader:
                station_id = row.get("station_id")
                if station_id:
                    counts[str(station_id)] = counts.get(str(station_id), 0) + 1
    return dict(sorted(counts.items()))


def load_partition_index(root: str | Path) -> dict[str, Any] | None:
    index_path = Path(root) / "partition_index.json"
    if not index_path.exists():
        return None
    with index_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_csv_records(
    path: str | Path,
    source: str,
    partition_id: str,
    *,
    validate: bool = True,
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[str]]:
    """Read and validate one CSV split.

    Returns records, parse issues and missing columns. A validation failure is
    represented by issues; callers decide whether to quarantine the partition.
    """
    spec = SOURCE_SPECS[source]
    path = Path(path)
    issues: list[dict[str, Any]] = []
    records: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        missing = [column for column in spec["columns"] if column not in columns]
        if missing and validate:
            raise PartitionParseError(source, partition_id, str(path), [], missing)
        row_number = 1
        for raw in reader:
            row_number += 1
            row = {column: (raw.get(column) if raw.get(column) is not None else "") for column in columns}
            if validate:
                for field_name, caster in spec["numeric_columns"].items():
                    value = row.get(field_name, "")
                    if value == "":
                        issues.append(
                            {
                                "row_number": row_number,
                                "field": field_name,
                                "value": value,
                                "reason": "empty numeric value",
                            }
                        )
                    else:
                        try:
                            caster(value)
                        except (TypeError, ValueError):
                            issues.append(
                                {
                                    "row_number": row_number,
                                    "field": field_name,
                                    "value": value,
                                    "reason": "value is not numeric",
                                }
                            )
                for time_field in spec["timestamp_columns"]:
                    value = row.get(time_field, "")
                    try:
                        parse_datetime(value)
                    except Exception:
                        issues.append(
                            {
                                "row_number": row_number,
                                "field": time_field,
                                "value": value,
                                "reason": "timestamp format is illegal",
                            }
                        )
            records.append(row)
    return records, issues, [c for c in spec["columns"] if c not in columns]


def iter_all_partition_files(root: str | Path, source: str) -> Iterator[tuple[PartitionInfo, SplitInfo]]:
    for partition in discover_partitions(root, source):
        for split in partition.splits:
            yield partition, split


def write_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
