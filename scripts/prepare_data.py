#!/usr/bin/env python3
"""Build the deterministic SQLite sample used by the runtime-filter demo."""

from __future__ import annotations

import json
import random
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DIM_DIR = DATA / "dim"
FACT_DIR = DATA / "fact"
MANIFEST_DIR = DATA / "manifest"

REGIONS = ["华东", "华南", "华北", "西南"]
CATEGORIES = ["零售", "餐饮", "住宿", "娱乐"]
ERROR_CODES = ["E_TIMEOUT", "E_AMOUNT", "E_DUPLICATE", "E_LATE_SETTLE"]


def main() -> None:
    for directory in (DIM_DIR, FACT_DIR, MANIFEST_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    _build_dim()
    manifest = _build_fact_partitions()
    _write_json(MANIFEST_DIR / "fact_partitions.json", {"partitions": manifest})
    print(f"prepared {len(manifest)} fact partitions under {DATA}")


def _build_dim() -> None:
    path = DIM_DIR / "dim_merchant.sqlite"
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            """
            CREATE TABLE dim_merchant (
                merchant_id INTEGER PRIMARY KEY,
                merchant_code TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                region TEXT NOT NULL,
                merchant_category TEXT NOT NULL,
                settlement_batch INTEGER,
                risk_grade TEXT NOT NULL,
                active INTEGER NOT NULL
            )
            """
        )
        rows = []
        for index in range(640):
            merchant_id = 100000 + index
            code = f"M{index:07d}"
            bucket = index % 4
            region = REGIONS[(index // 4) % 4]
            category = CATEGORIES[(index // 16) % 4]
            settlement_batch = None if index % 17 == 0 else 1 + ((index // 13) % 4)
            rows.append(
                (
                    merchant_id,
                    code,
                    f"商户{index:04d}",
                    region,
                    category,
                    settlement_batch,
                    "A" if index % 5 else "B",
                    1 if index % 19 else 0,
                )
            )
        conn.executemany(
            "INSERT INTO dim_merchant VALUES (?,?,?,?,?,?,?,?)", rows
        )
        conn.commit()
    finally:
        conn.close()


def _build_fact_partitions() -> list[dict[str, Any]]:
    rng = random.Random(20261130)
    base_rows = _dim_rows()
    by_bucket = {
        bucket: [
            row
            for row in base_rows
            if int(row["merchant_id"]) % 4 == bucket
        ]
        for bucket in range(4)
    }
    manifest: list[dict[str, Any]] = []
    txn_seq = 0

    plans = [
        ("2026-11-29", 0, 2500, "normal"),
        ("2026-11-29", 1, 2500, "normal"),
        ("2026-11-29", 2, 2500, "normal"),
        ("2026-11-29", 3, 2500, "normal"),
        ("2026-11-30", 0, 1200, "hot"),
        ("2026-11-30", 1, 2500, "missing_stats"),
        ("2026-11-30", 2, 0, "corrupt"),
        ("2026-11-30", 3, 2500, "normal"),
    ]
    for date_text, bucket, row_count, mode in plans:
        date_tag = date_text.replace("-", "")
        partition_id = f"{date_tag}_b{bucket}"
        filename = f"fact_{date_tag}_b{bucket}.sqlite"
        path = FACT_DIR / filename
        if path.exists():
            path.unlink()
        manifest.append(
            {
                "partition_id": partition_id,
                "path": f"fact/{filename}",
                "table": "fact_txn",
                "clearing_date": date_text,
                "merchant_bucket": bucket,
            }
        )
        if mode == "corrupt":
            path.write_bytes(b"not a sqlite database\n")
            continue
        fact_rows = []
        if mode == "hot":
            hot_merchants = [
                row
                for row in by_bucket[bucket]
                if row["region"] == "华东"
                and row["merchant_category"] in {"零售", "餐饮", "住宿"}
            ]
            source = hot_merchants
        else:
            source = by_bucket[bucket]
        for seq in range(row_count):
            merchant = source[rng.randrange(len(source))]
            if merchant["settlement_batch"] is None or rng.random() < 0.08:
                batch_no = rng.choice([0, 5])
            else:
                batch_no = int(merchant["settlement_batch"])
            status, error_code = _status(rng)
            amount = rng.randrange(100, 120000)
            fee = rng.randrange(1, 900)
            txn_seq += 1
            fact_rows.append(
                (
                    txn_seq,
                    date_text,
                    int(merchant["merchant_id"]),
                    str(merchant["merchant_code"]),
                    int(merchant["merchant_id"]) % 4,
                    batch_no,
                    amount,
                    fee,
                    amount - fee,
                    status,
                    error_code,
                )
            )
        _write_partition(path, fact_rows, mode)
    return manifest


def _write_partition(
    path: Path, fact_rows: list[tuple[Any, ...]], mode: str
) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            """
            CREATE TABLE fact_txn (
                txn_id INTEGER PRIMARY KEY,
                clearing_date TEXT NOT NULL,
                merchant_id INTEGER NOT NULL,
                merchant_code TEXT NOT NULL,
                merchant_bucket INTEGER NOT NULL,
                batch_no INTEGER,
                txn_amount_cents INTEGER NOT NULL,
                fee_amount_cents INTEGER NOT NULL,
                profit_amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                error_code TEXT
            )
            """
        )
        conn.executemany(
            "INSERT INTO fact_txn VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            fact_rows,
        )
        if mode == "missing_stats":
            conn.execute(
                """
                CREATE TABLE partition_stats (
                    column_name TEXT PRIMARY KEY,
                    row_count INTEGER
                )
                """
            )
        else:
            conn.execute(
                """
                CREATE TABLE partition_stats (
                    column_name TEXT PRIMARY KEY,
                    row_count INTEGER NOT NULL,
                    null_count INTEGER NOT NULL,
                    distinct_count INTEGER NOT NULL,
                    min_value TEXT,
                    max_value TEXT,
                    histogram_json TEXT NOT NULL
                )
                """
            )
            for column in ("merchant_id", "merchant_code", "batch_no"):
                conn.execute(
                    "INSERT INTO partition_stats VALUES (?,?,?,?,?,?,?)",
                    _stats_row(column, fact_rows),
                )
        conn.commit()
    finally:
        conn.close()


def _stats_row(column: str, fact_rows: list[tuple[Any, ...]]) -> tuple[Any, ...]:
    index = {
        "merchant_id": 2,
        "merchant_code": 3,
        "batch_no": 5,
    }[column]
    values = [row[index] for row in fact_rows]
    non_null = [value for value in values if value is not None]
    counts = Counter(non_null)
    distinct_values = sorted(counts)
    histogram = _histogram(counts, distinct_values, buckets=8)
    min_value = distinct_values[0] if distinct_values else None
    max_value = distinct_values[-1] if distinct_values else None
    return (
        column,
        len(values),
        len(values) - len(non_null),
        len(distinct_values),
        str(min_value) if min_value is not None else None,
        str(max_value) if max_value is not None else None,
        json.dumps(histogram, ensure_ascii=False, sort_keys=True),
    )


def _histogram(
    counts: Counter, distinct_values: list[Any], *, buckets: int
) -> list[dict[str, Any]]:
    if not distinct_values:
        return []
    bucket_count = min(buckets, len(distinct_values))
    result: list[dict[str, Any]] = []
    for bucket_index in range(bucket_count):
        start = round(bucket_index * len(distinct_values) / bucket_count)
        end = round((bucket_index + 1) * len(distinct_values) / bucket_count)
        if start >= end:
            continue
        subset = distinct_values[start:end]
        result.append(
            {
                "lo": subset[0],
                "hi": subset[-1],
                "rows": sum(counts[value] for value in subset),
                "distinct": len(subset),
                "values": subset[:64],
            }
        )
    return result


def _dim_rows() -> list[dict[str, Any]]:
    path = DIM_DIR / "dim_merchant.sqlite"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM dim_merchant")]
    finally:
        conn.close()


def _status(rng: random.Random) -> tuple[str, str | None]:
    value = rng.random()
    if value < 0.78:
        return "SUCCESS", None
    if value < 0.91:
        return "ERROR", rng.choice(ERROR_CODES)
    return "PENDING", "E_PENDING_CONFIRM"


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


if __name__ == "__main__":
    main()
