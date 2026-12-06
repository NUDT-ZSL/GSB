"""Deterministic telemetry partition sample generator."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path


DEFAULT_START = date(2026, 10, 1)
DEFAULT_END = date(2026, 11, 30)
DEFAULT_STATIONS = ("PS001", "PS002", "PS003", "PS004", "PS005", "PS006")


def _iter_days(start: date, end: date) -> list[date]:
    result: list[date] = []
    current = start
    while current <= end:
        result.append(current)
        current += timedelta(days=1)
    return result


def _telemetry_row(
    station_id: str,
    station_index: int,
    day: date,
    day_index: int,
    minute_of_day: int,
    sample_end: date,
) -> dict[str, object]:
    base_level = 1.05 + station_index * 0.13
    phase = (day_index * 17 + minute_of_day) * 0.017
    level = base_level + 0.20 * math.sin(phase) + 0.08 * math.cos(phase * 0.53)

    hour = minute_of_day // 60
    if day == sample_end and hour >= 20:
        level += 0.55
    if day == sample_end - timedelta(days=1) and hour >= 22:
        level += 0.22
    if station_id == "PS002" and day == sample_end and hour >= 21:
        level += 0.28
    if station_id == "PS005" and day == sample_end and hour >= 22:
        level += 0.32

    level = round(max(0.45, level), 3)
    flow = round(
        max(0.05, 0.72 + 0.47 * (level - 1.0) + 0.08 * math.sin(phase * 1.7)),
        3,
    )
    if level >= 2.05:
        status = "alarm"
    elif (day_index + station_index + minute_of_day // 60) % 29 == 0:
        status = "maintenance"
    elif (day_index + station_index * 3 + minute_of_day // 15) % 211 == 0:
        status = "offline"
    else:
        status = "normal"
    return {
        "station_id": station_id,
        "collected_at": datetime.combine(
            day, time.min
        ) + timedelta(minutes=minute_of_day),
        "level_m": level,
        "flow_m3s": flow,
        "device_status": status,
    }


def generate_sample(
    partitions_dir: str | Path,
    inspections_dir: str | Path,
    *,
    start: date = DEFAULT_START,
    end: date = DEFAULT_END,
    stations: tuple[str, ...] = DEFAULT_STATIONS,
    interval_minutes: int = 15,
    force: bool = False,
) -> dict[str, object]:
    if interval_minutes <= 0 or interval_minutes > 1440:
        raise ValueError("interval_minutes 必须在 1~1440 之间")
    if end < start:
        raise ValueError("end 不能早于 start")

    partitions_root = Path(partitions_dir)
    inspections_root = Path(inspections_dir)
    existing_files = list(partitions_root.rglob("*.sqlite")) if partitions_root.exists() else []
    existing_inspections = (
        list(inspections_root.glob("*.sqlite")) if inspections_root.exists() else []
    )
    if (existing_files or existing_inspections) and not force:
        raise FileExistsError(
            "样本目录已存在 SQLite 文件；使用 --force 覆盖固定样本。"
        )

    for path in existing_files + existing_inspections:
        path.unlink()
    partitions_root.mkdir(parents=True, exist_ok=True)
    inspections_root.mkdir(parents=True, exist_ok=True)

    days = _iter_days(start, end)
    minutes = list(range(0, 1440, interval_minutes))
    inspection_rows: dict[str, list[tuple[object, ...]]] = {
        station: [] for station in stations
    }
    partition_row_count = 0

    for station_index, station_id in enumerate(stations):
        station_dir = partitions_root / station_id
        station_dir.mkdir(parents=True, exist_ok=True)
        for day_index, day in enumerate(days):
            rows = [
                _telemetry_row(
                    station_id,
                    station_index,
                    day,
                    day_index,
                    minute,
                    end,
                )
                for minute in minutes
            ]
            path = station_dir / f"{day.isoformat()}.sqlite"
            connection = sqlite3.connect(path)
            try:
                with connection:
                    connection.execute(
                        """
                        CREATE TABLE telemetry (
                            station_id TEXT NOT NULL,
                            collected_at TEXT NOT NULL,
                            level_m REAL NOT NULL,
                            flow_m3s REAL NOT NULL,
                            device_status TEXT NOT NULL
                        )
                        """
                    )
                    connection.execute(
                        "CREATE INDEX telemetry_station_time "
                        "ON telemetry (station_id, collected_at)"
                    )
                    connection.executemany(
                        "INSERT INTO telemetry "
                        "(station_id, collected_at, level_m, flow_m3s, device_status) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [
                            (
                                row["station_id"],
                                row["collected_at"].strftime("%Y-%m-%d %H:%M:%S"),
                                row["level_m"],
                                row["flow_m3s"],
                                row["device_status"],
                            )
                            for row in rows
                        ],
                    )
                    connection.execute(
                        "CREATE TABLE partition_meta "
                        "(station_id TEXT, partition_date TEXT, row_count INTEGER)"
                    )
                    connection.execute(
                        "INSERT INTO partition_meta VALUES (?, ?, ?)",
                        (station_id, day.isoformat(), len(rows)),
                    )
            finally:
                connection.close()
            partition_row_count += len(rows)

            for row in rows:
                collected_at: datetime = row["collected_at"]
                if collected_at.minute == 30 and collected_at.hour % 2 == 0:
                    anomalous = (
                        row["device_status"] == "alarm"
                        or (
                            day == end
                            and collected_at.hour >= 20
                            and station_id in {"PS001", "PS002", "PS004", "PS005"}
                        )
                    )
                    inspection_rows[station_id].append(
                        (
                            station_id,
                            collected_at.strftime("%Y-%m-%d %H:%M:%S"),
                            1 if anomalous else 0,
                            "暴雨巡检重点时段" if anomalous else "例行巡检",
                        )
                    )

    inspection_count = 0
    for station_id, records in inspection_rows.items():
        path = inspections_root / f"{station_id}.sqlite"
        connection = sqlite3.connect(path)
        try:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE inspection_records (
                        station_id TEXT NOT NULL,
                        inspected_at TEXT NOT NULL,
                        anomaly_flag INTEGER NOT NULL,
                        note TEXT
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX inspection_station_time "
                    "ON inspection_records (station_id, inspected_at)"
                )
                connection.executemany(
                    "INSERT INTO inspection_records "
                    "(station_id, inspected_at, anomaly_flag, note) VALUES (?, ?, ?, ?)",
                    records,
                )
        finally:
            connection.close()
        inspection_count += len(records)

    manifest = {
        "layout": "partitions/<station_id>/<YYYY-MM-DD>.sqlite",
        "inspection_layout": "inspections/<station_id>.sqlite",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "stations": list(stations),
        "interval_minutes": interval_minutes,
        "day_count": len(days),
        "partition_count": len(days) * len(stations),
        "telemetry_row_count": partition_row_count,
        "inspection_record_count": inspection_count,
        "deterministic": True,
    }
    manifest_path = partitions_root.parent / "sample_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def build_parser() -> argparse.ArgumentParser:
    repository = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="生成固定的站点/日期 SQLite 遥测分区样本"
    )
    parser.add_argument(
        "--partitions",
        default=str(repository / "data" / "partitions"),
        help="分区输出目录",
    )
    parser.add_argument(
        "--inspections",
        default=str(repository / "data" / "inspections"),
        help="巡检记录输出目录",
    )
    parser.add_argument("--start", default=DEFAULT_START.isoformat())
    parser.add_argument("--end", default=DEFAULT_END.isoformat())
    parser.add_argument(
        "--stations",
        default=",".join(DEFAULT_STATIONS),
        help="逗号分隔的站点编号",
    )
    parser.add_argument(
        "--interval-minutes",
        type=int,
        default=15,
        help="遥测采样间隔，默认 15 分钟",
    )
    parser.add_argument("--force", action="store_true", help="覆盖已有样本")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    stations = tuple(
        value.strip() for value in args.stations.split(",") if value.strip()
    )
    manifest = generate_sample(
        args.partitions,
        args.inspections,
        start=date.fromisoformat(args.start),
        end=date.fromisoformat(args.end),
        stations=stations,
        interval_minutes=args.interval_minutes,
        force=args.force,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

