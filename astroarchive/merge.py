"""冷分区合并压缩计划与按时间戳归并。"""

import os

from . import config
from .archive import refresh_stats_table, upsert_partition_zone_maps
from .io_utils import write_json


def cold_runs(n_seasons=config.N_SEASONS, hot_seasons=config.HOT_SEASONS):
    cold = [season for season in range(1, n_seasons + 1) if config.is_cold_season(season, n_seasons, hot_seasons)]
    runs = []
    current = []
    for season in cold:
        if current and season != current[-1] + 1:
            runs.append(current)
            current = []
        current.append(season)
    if current:
        runs.append(current)
    return runs


def build_merge_plan(conn, out_dir):
    runs = cold_runs()
    plan_groups = []
    eligible_partition_count = 0
    for run in runs:
        rows = conn.execute(
            f"""
            SELECT ra_idx, dec_idx, COUNT(*) AS n,
                   GROUP_CONCAT(partition_id) AS partition_ids,
                   GROUP_CONCAT(season) AS seasons
            FROM partitions
            WHERE status = 'active' AND season IN ({','.join('?' for _ in run)})
            GROUP BY ra_idx, dec_idx
            HAVING COUNT(*) >= 2
            ORDER BY ra_idx, dec_idx
            """,
            run,
        ).fetchall()
        groups = []
        for row in rows:
            source_ids = sorted(row["partition_ids"].split(","))
            groups.append(
                {
                    "ra_idx": row["ra_idx"],
                    "dec_idx": row["dec_idx"],
                    "source_partition_ids": source_ids,
                    "source_seasons": [int(item) for item in row["seasons"].split(",")],
                    "merged_partition_id": (
                        f"g{config.MERGE_GENERATION}-"
                        f"s{run[0]:02d}-{run[-1]:02d}-r{row['ra_idx']:02d}d{row['dec_idx']:02d}"
                    ),
                }
            )
            eligible_partition_count += len(source_ids)
        plan_groups.append(
            {
                "cold_seasons": run,
                "reason": (
                    f"季{run[0]}-{run[-1]}距当前边界超过热度窗口{hot_window_label()}，"
                    f"且已超过保存期限观察期{config.SAVE_TERM_SEASONS}季，属相邻冷观测季"
                ),
                "merge_groups": groups,
            }
        )

    before_partition_count = conn.execute(
        "SELECT COUNT(*) AS n FROM partitions WHERE status = 'active'"
    ).fetchone()["n"]
    after_estimate = before_partition_count - sum(
        len(group["source_partition_ids"]) - 1
        for block in plan_groups
        for group in block["merge_groups"]
    )
    membership_rows_removed = 0
    for block in plan_groups:
        for group in block["merge_groups"]:
            for source_id in group["source_partition_ids"]:
                membership_rows_removed += conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM observation_partitions
                    WHERE partition_id = ? AND is_primary = 0
                    """,
                    (source_id,),
                ).fetchone()["n"]
    estimated_reclaim = (
        (before_partition_count - after_estimate) * config.PARTITION_OVERHEAD_BYTES
        + membership_rows_removed * config.MEMBERSHIP_ROW_BYTES
    )
    plan = {
        "hot_seasons": config.HOT_SEASONS,
        "save_term_seasons": config.SAVE_TERM_SEASONS,
        "cold_runs": runs,
        "blocks": plan_groups,
        "before_partition_count": before_partition_count,
        "estimated_after_partition_count": after_estimate,
        "partition_count_delta": after_estimate - before_partition_count,
        "superseded_membership_rows_removed": membership_rows_removed,
        "estimated_reclaimed_bytes": estimated_reclaim,
        "reclaim_formula": (
            "回收量 = 减少分区数 * 4096 字节/分区 "
            "+ 删除的非主归属行 * 96 字节/行；VACUUM 后另报实际文件差值"
        ),
    }
    write_json(os.path.join(out_dir, "merge_plan.json"), plan)
    return plan


def hot_window_label():
    return f"{config.HOT_SEASONS}季"


def execute_merge(conn, plan, out_dir):
    db_size_before = os.path.getsize(os.path.join(out_dir, "astro_archive.sqlite3"))
    merged_orders = []
    target_partition_ids = []

    for block in plan["blocks"]:
        for group in block["merge_groups"]:
            target_id = group["merged_partition_id"]
            source_ids = group["source_partition_ids"]
            target_partition_ids.append(target_id)
            first = conn.execute(
                "SELECT * FROM partitions WHERE partition_id = ?", (source_ids[0],)
            ).fetchone()
            seasons = sorted(group["source_seasons"])
            conn.execute(
                """
                INSERT INTO partitions (
                    partition_id, season, ra_idx, dec_idx, ra_lo, ra_hi, dec_lo, dec_hi,
                    filters, exposure_min, exposure_max, status, generation,
                    merged_seasons, source_partitions, merged_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', NULL, NULL, 'active', ?, ?, ?, '')
                """,
                (
                    target_id,
                    seasons[0],
                    first["ra_idx"],
                    first["dec_idx"],
                    first["ra_lo"],
                    first["ra_hi"],
                    first["dec_lo"],
                    first["dec_hi"],
                    config.MERGE_GENERATION,
                    ",".join(str(season) for season in seasons),
                    ",".join(source_ids),
                ),
            )

            ordered_rows = conn.execute(
                f"""
                SELECT op.record_id AS record_id, op.partition_id AS source_partition_id,
                       op.distance_deg AS distance_deg, o.obs_ts AS obs_ts
                FROM observation_partitions op
                JOIN observations o ON o.record_id = op.record_id
                WHERE op.partition_id IN ({','.join('?' for _ in source_ids)})
                  AND op.is_primary = 1
                ORDER BY o.obs_ts, o.record_id, op.partition_id
                """,
                source_ids,
            ).fetchall()
            merge_sequence = []
            for seq, row in enumerate(ordered_rows):
                merge_sequence.append(
                    {
                        "seq": seq,
                        "record_id": row["record_id"],
                        "source_partition_id": row["source_partition_id"],
                        "obs_ts": row["obs_ts"],
                        "is_primary": 1,
                    }
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO observation_partitions
                        (record_id, partition_id, is_primary, distance_deg)
                    VALUES (?, ?, 1, ?)
                    """,
                    (row["record_id"], target_id, row["distance_deg"]),
                )
            conn.execute(
                f"""
                DELETE FROM observation_partitions
                WHERE partition_id IN ({','.join('?' for _ in source_ids)})
                """,
                source_ids,
            )
            conn.execute(
                f"""
                UPDATE partitions SET status = 'merged_away'
                WHERE partition_id IN ({','.join('?' for _ in source_ids)})
                """,
                source_ids,
            )
            conn.execute(
                "UPDATE partitions SET merged_order = ? WHERE partition_id = ?",
                (";".join(item["record_id"] for item in merge_sequence), target_id),
            )
            merged_orders.append({"partition_id": target_id, "order": merge_sequence})
    conn.commit()

    active_ids = [
        row["partition_id"]
        for row in conn.execute(
            "SELECT partition_id FROM partitions WHERE status = 'active' ORDER BY partition_id"
        ).fetchall()
    ]
    stats = upsert_partition_zone_maps(conn, active_ids)
    refresh_stats_table(conn, active_ids, "post_merge_row_level_recompute")
    conn.commit()
    conn.execute("VACUUM")
    db_size_after = os.path.getsize(os.path.join(out_dir, "astro_archive.sqlite3"))

    result = {
        "db_size_before_bytes": db_size_before,
        "db_size_after_bytes": db_size_after,
        "actual_file_reclaimed_bytes": db_size_before - db_size_after,
        "active_partition_count_after": len(active_ids),
        "merged_partition_count": len(target_partition_ids),
        "merge_orders": merged_orders,
        "post_merge_stats": {part_id: stats[part_id] for part_id in active_ids},
    }
    write_json(os.path.join(out_dir, "merge_execution.json"), result)
    return result

