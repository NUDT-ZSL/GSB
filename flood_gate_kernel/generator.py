"""Deterministic sample generator using one fixed integer seed."""

from __future__ import annotations
import argparse
import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .predicate import SHANGHAI_TZ
from .storage import (
    OPENING_COLUMNS,
    TELEMETRY_COLUMNS,
    discover_partitions,
    write_json,
)

DEFAULT_SEED = 20260715

STATIONS = [f"S{index:02d}" for index in range(1, 19)]

STATION_GROUPS: dict[str, list[str]] = {
    "north": STATIONS[0:6],
    "south": STATIONS[6:12],
    "east": STATIONS[12:18],
    "flood_key": ["S02", "S05", "S08", "S11", "S14", "S17"],
    "core_slots": ["S01", "S03", "S07", "S09", "S13", "S15"],
    "north_south": STATIONS[0:12],
    "all": list(STATIONS),
}

ALARM_CODES = ["A00", "A01", "A02", "A03", "A04"]


class FixedRng:
    """Small deterministic LCG; no randomness or third-party package."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next_u32(self) -> int:
        self.state = (self.state * 1664525 + 1013904223) & 0xFFFFFFFF
        return self.state

    def randint(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("empty random range")
        return low + self.next_u32() % (high - low + 1)

    def choice(self, values: list[str]) -> str:
        return values[self.next_u32() % len(values)]


def _dt(day_offset: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    day = date(2026, 7, 15) + timedelta(days=day_offset)
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=SHANGHAI_TZ)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _time_clause(field: str, start: str, end: str) -> dict[str, Any]:
    return {"field": field, "op": "between", "value": [start, end]}


def _station_clause(stations: list[str]) -> dict[str, Any]:
    return {"field": "station_id", "op": "in", "value": list(stations)}


def _alarm_clause(codes: list[str]) -> dict[str, Any]:
    return {"field": "alarm_code", "op": "in", "value": list(codes)}


def build_query_definitions() -> list[dict[str, Any]]:
    """Build 14 queries with overlapping time, station and alarm predicates."""
    t = _iso(_dt(0, 0))
    day1_end = _iso(_dt(1, 0))
    day2_end = _iso(_dt(2, 0))
    day3_noon = _iso(_dt(2, 12))

    raw_queries = [
        ("Q01", "夜间北站水位与告警", "W_Q01_0715_0000_0600", _iso(_dt(0, 0)), _iso(_dt(0, 6)), "north", None),
        ("Q02", "上午北站水位与告警", "W_Q02_0715_0700_1200", _iso(_dt(0, 7)), _iso(_dt(0, 12)), "north", None),
        ("Q03", "午间北站高告警", "W_Q03_0715_1200_1800", _iso(_dt(0, 12)), _iso(_dt(0, 18)), "north", ["A01", "A02"]),
        ("Q04", "晚间北站全量", "W_Q04_0715_1800_2400", _iso(_dt(0, 18)), day1_end, "north", None),
        ("Q05", "夜间南站全量", "W_Q05_0715_0000_0800", _iso(_dt(0, 0)), _iso(_dt(0, 8)), "south", None),
        ("Q06", "白天南站闸位告警", "W_Q06_0715_0800_1600", _iso(_dt(0, 8)), _iso(_dt(0, 16)), "south", ["A02"]),
        ("Q07", "晚间南站全量", "W_Q07_0715_1600_2400", _iso(_dt(0, 16)), day1_end, "south", None),
        ("Q08", "次日上午东站全量", "W_Q08_0716_0000_1200", day1_end, _iso(_dt(1, 12)), "east", None),
        ("Q09", "次日下午东站雨情", "W_Q09_0716_1200_2400", _iso(_dt(1, 12)), day2_end, "east", ["A03"]),
        ("Q10", "首日全部闸站", "W_Q10_0715_ALL", t, day1_end, "all", None),
        ("Q11", "次日防洪重点站", "W_Q11_0716_FLOOD", day1_end, day2_end, "flood_key", None),
        ("Q12", "第三日核心槽位站", "W_Q12_0717_CORE", day2_end, day3_noon, "core_slots", None),
        ("Q13", "跨夜防洪相交组", "W_Q13_0715_18_0716_06", _iso(_dt(0, 18)), _iso(_dt(1, 6)), "flood_key", ["A01", "A03"]),
        ("Q14", "次日南北连片闸组", "W_Q14_0716_0600_1800", _iso(_dt(1, 6)), _iso(_dt(1, 18)), "north_south", ["A02"]),
    ]

    queries: list[dict[str, Any]] = []
    for query_id, title, window_id, start, end, group_name, alarm_codes in raw_queries:
        stations = STATION_GROUPS[group_name]
        telemetry_clauses = [
            _time_clause("observed_at", start, end),
            _station_clause(stations),
            {"field": "quality_flag", "op": "eq", "value": "OK"},
        ]
        if alarm_codes:
            telemetry_clauses.append(_alarm_clause(alarm_codes))
        opening_clauses = [
            _time_clause("confirmed_at", start, end),
            _station_clause(stations),
            {"field": "confirm_status", "op": "eq", "value": "CONFIRMED"},
        ]
        queries.append(
            {
                "query_id": query_id,
                "title": title,
                "window": {
                    "window_id": window_id,
                    "start": start,
                    "end": end,
                    "label": f"{start[5:16].replace('T', ' ')} ~ {end[5:16].replace('T', ' ')}",
                },
                "station_group": group_name,
                "station_ids": stations,
                "alarm_codes": alarm_codes,
                "telemetry_predicate": {"all": telemetry_clauses},
                "opening_predicate": {"all": opening_clauses},
                "telemetry_projection": [
                    "record_id",
                    "station_id",
                    "observed_at",
                    "water_level_m",
                    "gate_position_m",
                    "alarm_code",
                    "quality_flag",
                ],
                "opening_projection": [
                    "confirm_id",
                    "station_id",
                    "confirmed_at",
                    "open_degree_m",
                    "operator_id",
                    "confirm_status",
                ],
                "group_by": ["station_id", "window_id"],
                "aggregations": [
                    {"name": "water_level_mean", "source": "telemetry", "function": "avg", "field": "water_level_m"},
                    {
                        "name": "alarm_count",
                        "source": "telemetry",
                        "function": "count_alarm",
                        "field": "alarm_code",
                        "codes": alarm_codes or ["A01", "A02", "A03"],
                    },
                    {"name": "opening_count", "source": "opening", "function": "count", "field": "confirm_id"},
                ],
            }
        )
    return queries


def _write_csv(path: Path, columns: list[str], rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def _alarm_code(rng: FixedRng) -> str:
    roll = rng.randint(1, 100)
    if roll <= 76:
        return "A00"
    if roll <= 84:
        return "A01"
    if roll <= 91:
        return "A02"
    if roll <= 97:
        return "A03"
    return "A04"


def _water_level(rng: FixedRng, station_index: int, moment: datetime, jitter_index: int) -> float:
    base = 7.80 + station_index * 0.18
    wave = 0.32 * (
        ((moment.hour * 3 + moment.day * 5 + jitter_index) % 7) - 3
    ) / 3.0
    noise = (rng.next_u32() % 1000) / 1000.0 - 0.5
    return round(max(2.0, base + wave + noise), 3)


def generate_dataset(root: str | Path, seed: int = DEFAULT_SEED, corrupt: bool = False) -> dict[str, Any]:
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    rng = FixedRng(seed)
    telemetry_seq = 0
    opening_seq = 0

    station_rows = [
        [station_id, group_name, f"{7.80 + index * 0.18:.3f}"]
        for index, (station_id, group_name) in enumerate(
            (station_id, next(name for name, values in STATION_GROUPS.items() if station_id in values and name != "all"))
            for station_id in STATIONS
        )
    ]
    _write_csv(root_path / "stations.csv", ["station_id", "station_group", "base_water_level_m"], station_rows)

    queries = build_query_definitions()
    batch = {
        "batch_id": "flood-gate-20260715-fixed",
        "seed": seed,
        "timezone": "Asia/Shanghai",
        "slots": 4,
        "retry_limit": 2,
        "partition_naming": {
            "telemetry": "telemetry/dt=YYYY-MM-DD/hour=HH/telemetry-{shard:03d}.csv",
            "opening": "opening/dt=YYYY-MM-DD/hour=HH/opening-{shard:03d}.csv",
        },
        "telemetry_columns": TELEMETRY_COLUMNS,
        "opening_columns": OPENING_COLUMNS,
        "queries": queries,
    }
    write_json(root_path / "queries.json", batch)

    skew_partition = ("2026-07-16", "14")
    for day_offset in range(3):
        day = date(2026, 7, 15) + timedelta(days=day_offset)
        dt_text = day.isoformat()
        max_hour = 12 if day_offset == 2 else 24
        for hour in range(max_hour):
            hour_text = f"{hour:02d}"
            tele_dir = root_path / "telemetry" / f"dt={dt_text}" / f"hour={hour_text}"
            open_dir = root_path / "opening" / f"dt={dt_text}" / f"hour={hour_text}"

            if (dt_text, hour_text) == skew_partition:
                skew_station_cycle = STATION_GROUPS["flood_key"] * 4 + STATIONS
                skew_row_index = 0
                for shard in range(4):
                    rows: list[list[Any]] = []
                    for _ in range(800):
                        telemetry_seq += 1
                        station_id = skew_station_cycle[skew_row_index % len(skew_station_cycle)]
                        skew_row_index += 1
                        station_index = STATIONS.index(station_id)
                        moment = _dt(day_offset, hour, rng.randint(0, 59), rng.randint(0, 59))
                        water = _water_level(rng, station_index, moment, telemetry_seq)
                        gate = round((rng.next_u32() % 3200) / 1000.0, 2)
                        alarm = _alarm_code(rng)
                        quality = "OK" if rng.randint(1, 100) <= 97 else "CHECK"
                        rows.append(
                            [
                                f"T{telemetry_seq:08d}",
                                station_id,
                                _iso(moment),
                                f"{water:.3f}",
                                f"{gate:.2f}",
                                alarm,
                                quality,
                            ]
                        )
                    _write_csv(tele_dir / f"telemetry-{shard:03d}.csv", TELEMETRY_COLUMNS, rows)

                opening_rows: list[list[Any]] = []
                for _ in range(360):
                    opening_seq += 1
                    station_id = rng.choice(STATION_GROUPS["flood_key"])
                    moment = _dt(day_offset, hour, rng.randint(0, 59), rng.randint(0, 59))
                    degree = round(0.20 + (rng.next_u32() % 250) / 100.0, 2)
                    status = "CONFIRMED" if rng.randint(1, 100) <= 92 else "CANCELLED"
                    opening_rows.append(
                        [
                            f"O{opening_seq:08d}",
                            station_id,
                            _iso(moment),
                            f"{degree:.2f}",
                            f"OP{rng.randint(1, 8):02d}",
                            status,
                        ]
                    )
                _write_csv(open_dir / "opening-000.csv", OPENING_COLUMNS, opening_rows)
                continue

            tele_rows: list[list[Any]] = []
            for station_index, station_id in enumerate(STATIONS):
                observations = 2 + rng.randint(0, 3)
                for jitter in range(observations):
                    telemetry_seq += 1
                    moment = _dt(day_offset, hour, rng.randint(0, 59), rng.randint(0, 59))
                    water = _water_level(rng, station_index, moment, jitter + hour)
                    gate = round((rng.next_u32() % 3200) / 1000.0, 2)
                    alarm = _alarm_code(rng)
                    quality = "OK" if rng.randint(1, 100) <= 97 else "CHECK"
                    tele_rows.append(
                        [
                            f"T{telemetry_seq:08d}",
                            station_id,
                            _iso(moment),
                            f"{water:.3f}",
                            f"{gate:.2f}",
                            alarm,
                            quality,
                        ]
                    )
            _write_csv(tele_dir / "telemetry-000.csv", TELEMETRY_COLUMNS, tele_rows)

            opening_rows = []
            for station_id in STATIONS:
                events = rng.randint(0, 2)
                for _ in range(events):
                    opening_seq += 1
                    moment = _dt(day_offset, hour, rng.randint(0, 59), rng.randint(0, 59))
                    degree = round(0.20 + (rng.next_u32() % 250) / 100.0, 2)
                    status = "CONFIRMED" if rng.randint(1, 100) <= 92 else "CANCELLED"
                    opening_rows.append(
                        [
                            f"O{opening_seq:08d}",
                            station_id,
                            _iso(moment),
                            f"{degree:.2f}",
                            f"OP{rng.randint(1, 8):02d}",
                            status,
                        ]
                    )
            _write_csv(open_dir / "opening-000.csv", OPENING_COLUMNS, opening_rows)

    incidents: list[dict[str, Any]] = []
    if corrupt:
        bad_gate_dir = root_path / "telemetry" / "dt=2026-07-15" / "hour=03"
        _write_csv(
            bad_gate_dir / "telemetry-bad-gate.csv",
            TELEMETRY_COLUMNS,
            [["T90000001", "S02", "2026-07-15T03:17:25+08:00", "9.420", "NOT_A_NUMBER", "A01", "OK"]],
        )
        incidents.append({"type": "non_numeric_gate", "path": str(bad_gate_dir / "telemetry-bad-gate.csv")})

        bad_time_dir = root_path / "telemetry" / "dt=2026-07-16" / "hour=11"
        _write_csv(
            bad_time_dir / "telemetry-bad-time.csv",
            TELEMETRY_COLUMNS,
            [["T90000002", "S14", "2026/07/16 11:42:00", "10.110", "1.25", "A03", "OK"]],
        )
        incidents.append({"type": "illegal_timestamp", "path": str(bad_time_dir / "telemetry-bad-time.csv")})

        missing_dir = root_path / "telemetry" / "dt=2026-07-17" / "hour=09"
        missing_columns = ["record_id", "station_id", "observed_at", "water_level_m", "alarm_code", "quality_flag"]
        _write_csv(
            missing_dir / "telemetry-missing-gate.csv",
            missing_columns,
            [["T90000003", "S01", "2026-07-17T09:05:00+08:00", "8.880", "A00", "OK"]],
        )
        incidents.append({"type": "missing_column", "path": str(missing_dir / "telemetry-missing-gate.csv")})

    catalog = {
        "batch_id": batch["batch_id"],
        "seed": seed,
        "corrupt": corrupt,
        "incident_seeds": incidents,
        "sources": {},
    }
    for source in ("telemetry", "opening"):
        partitions = discover_partitions(root_path, source)
        catalog["sources"][source] = {
            "partition_count": len(partitions),
            "total_rows": sum(partition.row_count for partition in partitions),
            "partitions": [partition.to_dict() for partition in partitions],
        }
    write_json(root_path / "partition_index.json", catalog)
    write_json(
        root_path / "manifest.json",
        {
            "batch_id": batch["batch_id"],
            "seed": seed,
            "corrupt": corrupt,
            "queries_file": "queries.json",
            "partition_index": "partition_index.json",
            "column_order": {source: spec_columns for source, spec_columns in (("telemetry", TELEMETRY_COLUMNS), ("opening", OPENING_COLUMNS))},
            "incidents": incidents,
        },
    )
    return catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic flood gate sample batch")
    parser.add_argument("--root", default="samples/flood_batch", help="sample directory")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--corrupt", action="store_true", help="add three parse-anomaly partitions")
    args = parser.parse_args(argv)
    catalog = generate_dataset(args.root, args.seed, args.corrupt)
    print(
        f"generated {args.root}: telemetry={catalog['sources']['telemetry']['total_rows']} rows "
        f"in {catalog['sources']['telemetry']['partition_count']} partitions; "
        f"opening={catalog['sources']['opening']['total_rows']} rows"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
