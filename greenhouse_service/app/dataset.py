"""确定性试验数据集生成：跨种植区组的产量与含水率记录。"""

import csv
import random
import sqlite3
from pathlib import Path

SEED = 42
BLOCKS = ["BLK-01", "BLK-02", "BLK-03", "BLK-04"]
VARIETIES = ["VAR-A", "VAR-B", "VAR-C", "VAR-D", "VAR-E"]
REPLICATES = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS trial_records (
    id INTEGER PRIMARY KEY,
    block_id TEXT NOT NULL,
    variety TEXT NOT NULL,
    replicate INTEGER NOT NULL,
    yield_kg REAL NOT NULL,
    moisture_pct REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS staging_results (
    stmt_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    payload TEXT NOT NULL
);
"""


def generate_rows():
    rng = random.Random(SEED)
    rows = []
    rid = 0
    for block in BLOCKS:
        for variety in VARIETIES:
            base_yield = rng.uniform(18.0, 32.0)
            base_moisture = rng.uniform(11.0, 24.0)
            for rep in range(1, REPLICATES + 1):
                rid += 1
                rows.append(
                    {
                        "id": rid,
                        "block_id": block,
                        "variety": variety,
                        "replicate": rep,
                        "yield_kg": round(base_yield + rng.uniform(-3.0, 3.0), 2),
                        "moisture_pct": round(base_moisture + rng.uniform(-2.5, 2.5), 2),
                    }
                )
    return rows


def write_csv(rows, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["id", "block_id", "variety", "replicate", "yield_kg", "moisture_pct"],
        )
        writer.writeheader()
        writer.writerows(rows)


def init_db(rows, db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT INTO trial_records VALUES (:id, :block_id, :variety, :replicate, :yield_kg, :moisture_pct)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
