"""Load the fixed-seed buoy readings CSV into per-buoy minute grids."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .codes import Code, Reporter

REQUIRED_COLUMNS = ["buoy_id", "sensor_id", "timestamp", "minute_index", "value"]


class DataSchemaError(ValueError):
    pass


@dataclass
class BuoyData:
    buoy_id: str
    sensor_ids: list[str]
    minute_count: int
    # Y shape (minute_count, n_sensors); NaN marks a missing reading.
    values: np.ndarray
    timestamps: dict[int, str] = field(default_factory=dict)


@dataclass
class Dataset:
    csv_path: Path
    buoys: dict[str, BuoyData]
    row_count: int

    def buoy_ids(self) -> list[str]:
        return sorted(self.buoys)


def load_readings(csv_path: str | Path, reporter: Reporter | None = None) -> Dataset:
    path = Path(csv_path)
    if not path.is_file():
        if reporter is not None:
            reporter.error(Code.E_DATA_FILE_MISSING, "读数数据文件不存在", path=str(path))
        raise FileNotFoundError(f"读数数据文件不存在: {path}")

    sensor_order: dict[str, list[str]] = {}
    # records[buoy][sensor] = {minute_index: value_or_None}
    records: dict[str, dict[str, dict[int, float | None]]] = {}
    timestamps: dict[str, dict[int, str]] = {}
    row_count = 0

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or any(col not in reader.fieldnames for col in REQUIRED_COLUMNS):
            message = f"CSV 缺少必需列，需要 {REQUIRED_COLUMNS}，实际 {reader.fieldnames}"
            if reporter is not None:
                reporter.error(Code.E_DATA_SCHEMA_ERROR, message, path=str(path))
            raise DataSchemaError(message)
        for row in reader:
            row_count += 1
            buoy_id = (row["buoy_id"] or "").strip()
            sensor_id = (row["sensor_id"] or "").strip()
            minute_text = (row["minute_index"] or "").strip()
            value_text = (row["value"] or "").strip()
            if not buoy_id or not sensor_id or minute_text == "":
                raise DataSchemaError(f"第 {row_count} 行存在空 buoy/sensor/minute 字段: {row}")
            try:
                minute_index = int(minute_text)
            except ValueError as exc:
                raise DataSchemaError(f"minute_index 非整数: {minute_text!r}") from exc
            value: float | None
            if value_text == "" or value_text.lower() in ("nan", "na", "null", "none"):
                value = None
            else:
                try:
                    value = float(value_text)
                except ValueError as exc:
                    raise DataSchemaError(f"value 无法解析为浮点数: {value_text!r}") from exc
            if buoy_id not in records:
                records[buoy_id] = {}
                sensor_order[buoy_id] = []
                timestamps[buoy_id] = {}
            if sensor_id not in records[buoy_id]:
                records[buoy_id][sensor_id] = {}
                sensor_order[buoy_id].append(sensor_id)
            bucket = records[buoy_id][sensor_id]
            if minute_index in bucket and bucket[minute_index] != value:
                raise DataSchemaError(
                    f"浮标 {buoy_id} 传感器 {sensor_id} 分钟 {minute_index} 存在冲突读数"
                )
            bucket[minute_index] = value
            ts = (row["timestamp"] or "").strip()
            if ts:
                timestamps[buoy_id].setdefault(minute_index, ts)

    buoys: dict[str, BuoyData] = {}
    for buoy_id in sorted(records):
        sensor_ids = sensor_order[buoy_id]
        max_minute = max(
            minute
            for sensor_bucket in records[buoy_id].values()
            for minute in sensor_bucket
        )
        minute_count = max_minute + 1
        values = np.full((minute_count, len(sensor_ids)), np.nan, dtype=float)
        for col, sensor_id in enumerate(sensor_ids):
            for minute_index, value in records[buoy_id][sensor_id].items():
                if value is not None:
                    values[minute_index, col] = value
        ts_map = {minute: ts for minute, ts in timestamps[buoy_id].items() if minute < minute_count}
        buoys[buoy_id] = BuoyData(
            buoy_id=buoy_id,
            sensor_ids=sensor_ids,
            minute_count=minute_count,
            values=values,
            timestamps=ts_map,
        )

    dataset = Dataset(csv_path=path.resolve(), buoys=buoys, row_count=row_count)
    if reporter is not None:
        reporter.info(
            Code.E_DATA_READ,
            "读数文件装载完成",
            path=str(path),
            rows=row_count,
            buoys={bid: {"sensors": b.sensor_ids, "minutes": b.minute_count} for bid, b in buoys.items()},
        )
    return dataset
