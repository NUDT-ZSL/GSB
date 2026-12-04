"""两级分区建立：流入省份（一级） × 统计月份 YYYYMM（二级）。

SQLite 没有原生分区表，本内核以“每个叶子分区一张物理表 + 分区描述登记表”
实现两级分区：
- 叶子表 `rec_p<province_code>_<yyyymm>` 只存放该分区的登记行；
- `partition_registry` 持久化分区键、分区路径、物理表名、行数、人数合计与
  年龄段人数分布 JSON，并记录一级/二级分区归属；
- `partition_age_summary` 持久化分区 × 年龄段明细，供验收时手工推算命中分区
  与扫描行数。

建立过程中会把叶子表聚合结果与原始 `flow_records` 切片双向核对，保证摘要可信。
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from .accounting import now_text
from .config import GeneratorConfig

_TABLE_NAME_RE = re.compile(r"^rec_p\d{2}_\d{6}$")


def partition_id_for(province_code: str, stat_month: int) -> str:
    return f"P_{province_code}_{stat_month}"


def table_name_for(province_code: str, stat_month: int) -> str:
    return f"rec_p{province_code}_{stat_month}"


def quote_ident(name: str) -> str:
    if not _TABLE_NAME_RE.match(name):
        raise ValueError(f"非法分区表名: {name!r}")
    return f'"{name}"'


def load_registry(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM partition_registry ORDER BY level1_province_code, level2_stat_month"
    ).fetchall()
    registry: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["age_dist"] = json.loads(row["age_dist_json"])
        registry.append(item)
    return registry


def _drop_existing_partition_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'rec_p%'"
    ).fetchall()
    dropped = [row["name"] for row in rows]
    for name in dropped:
        if _TABLE_NAME_RE.match(name):
            conn.execute(f'DROP TABLE IF EXISTS "{name}"')
    return dropped


def build_partitions(conn: sqlite3.Connection, cfg: GeneratorConfig) -> dict[str, Any]:
    """从 flow_records 建立全部两级分区并持久化摘要，返回建立报告。"""
    record_count = conn.execute("SELECT COUNT(*) AS n FROM flow_records").fetchone()["n"]
    if record_count == 0:
        raise RuntimeError("flow_records 为空，请先执行 generate 生成登记记录")

    province_names = {p.code: p.name for p in cfg.provinces}
    band_order = {b.key: index for index, b in enumerate(cfg.age_bands)}
    band_keys = [b.key for b in cfg.age_bands]
    built_at = now_text()

    with conn:
        dropped = _drop_existing_partition_tables(conn)
        conn.execute("DELETE FROM partition_age_summary")
        conn.execute("DELETE FROM partition_registry")

        keys = conn.execute(
            "SELECT DISTINCT province_code, stat_month FROM flow_records "
            "ORDER BY province_code, stat_month"
        ).fetchall()

        summaries: list[dict[str, Any]] = []
        total_rows = 0
        total_people = 0

        for key_row in keys:
            province_code = key_row["province_code"]
            stat_month = int(key_row["stat_month"])
            partition_id = partition_id_for(province_code, stat_month)
            table_name = table_name_for(province_code, stat_month)
            if not _TABLE_NAME_RE.match(table_name):
                raise RuntimeError(f"分区表名不符合安全口径: {table_name}")
            province_name = province_names.get(province_code, province_code)

            conn.execute(
                f"""
                CREATE TABLE {quote_ident(table_name)} (
                    id INTEGER PRIMARY KEY,
                    province_code TEXT NOT NULL,
                    stat_month INTEGER NOT NULL,
                    age INTEGER NOT NULL,
                    age_band TEXT NOT NULL,
                    person_count INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                f"""
                INSERT INTO {quote_ident(table_name)}
                    (id, province_code, stat_month, age, age_band, person_count)
                SELECT id, province_code, stat_month, age, age_band, person_count
                FROM flow_records
                WHERE province_code = ? AND stat_month = ?
                """,
                (province_code, stat_month),
            )

            table_stats = conn.execute(
                f"SELECT COUNT(*) AS row_count, "
                f"COALESCE(SUM(person_count), 0) AS person_total "
                f"FROM {quote_ident(table_name)}"
            ).fetchone()
            source_stats = conn.execute(
                "SELECT COUNT(*) AS row_count, "
                "COALESCE(SUM(person_count), 0) AS person_total "
                "FROM flow_records WHERE province_code = ? AND stat_month = ?",
                (province_code, stat_month),
            ).fetchone()
            if (table_stats["row_count"], table_stats["person_total"]) != (
                source_stats["row_count"],
                source_stats["person_total"],
            ):
                raise RuntimeError(
                    f"分区 {partition_id} 叶子表与原始记录切片摘要不一致，拒绝建立摘要"
                )

            band_rows = conn.execute(
                f"SELECT age_band, SUM(person_count) AS people, COUNT(*) AS rows "
                f"FROM {quote_ident(table_name)} GROUP BY age_band"
            ).fetchall()
            age_dist = {key: 0 for key in band_keys}
            band_row_counts: dict[str, int] = {}
            for band in band_rows:
                age_dist[band["age_band"]] = int(band["people"])
                band_row_counts[band["age_band"]] = int(band["rows"])

            row_count = int(table_stats["row_count"])
            person_total = int(table_stats["person_total"])
            total_rows += row_count
            total_people += person_total

            conn.execute(
                """
                INSERT INTO partition_registry
                (partition_id, level1_province_code, level1_province_name,
                 level2_stat_month, partition_path, table_name, row_count,
                 person_total, age_dist_json, built_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    partition_id,
                    province_code,
                    province_name,
                    stat_month,
                    f"province={province_code}/stat_month={stat_month}",
                    table_name,
                    row_count,
                    person_total,
                    json.dumps(age_dist, ensure_ascii=False, sort_keys=True),
                    built_at,
                ),
            )
            for band_key in band_keys:
                conn.execute(
                    "INSERT INTO partition_age_summary "
                    "(partition_id, age_band, band_order, person_count, row_count) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        partition_id,
                        band_key,
                        band_order[band_key],
                        age_dist[band_key],
                        band_row_counts.get(band_key, 0),
                    ),
                )

            summaries.append(
                {
                    "partition_id": partition_id,
                    "province_code": province_code,
                    "province_name": province_name,
                    "stat_month": stat_month,
                    "table_name": table_name,
                    "row_count": row_count,
                    "person_total": person_total,
                    "age_dist": age_dist,
                }
            )

    return {
        "partition_count": len(summaries),
        "total_rows": total_rows,
        "total_people": total_people,
        "dropped_tables": dropped,
        "built_at": built_at,
        "summaries": summaries,
    }


def registry_totals(conn: sqlite3.Connection) -> dict[str, int]:
    row = conn.execute(
        "SELECT COUNT(*) AS partition_count, "
        "COALESCE(SUM(row_count), 0) AS total_rows, "
        "COALESCE(SUM(person_total), 0) AS total_people "
        "FROM partition_registry"
    ).fetchone()
    return {
        "partition_count": int(row["partition_count"]),
        "total_rows": int(row["total_rows"]),
        "total_people": int(row["total_people"]),
    }
