"""统一归档模型构建与分区统计摘要。"""

import glob
import json
import os

from . import config
from .db import connect, create_schema
from .io_utils import write_csv, write_json
from .partition import adjudicate_duplicates, assign_partitions, cell_bounds
from .schemas import all_field_mappings, convert_record


def _load_sample(sample_dir):
    files = sorted(glob.glob(os.path.join(sample_dir, "season_*.json")))
    seasons = []
    for path in files:
        with open(path, encoding="utf-8") as handle:
            seasons.append(json.load(handle))
    with open(os.path.join(sample_dir, "queries.json"), encoding="utf-8") as handle:
        queries = json.load(handle)["queries"]
    return seasons, queries


def compute_stats(conn, partition_ids):
    """按分区逐条重算统计摘要（独立基准口径，只统计保留记录）。"""
    stats = {}
    for part_id in partition_ids:
        rows = conn.execute(
            """
            SELECT o.exposure AS exposure, o.filter AS filter,
                   o.detector_config AS detector_config, o.season AS season
            FROM observation_partitions op
            JOIN observations o ON o.record_id = op.record_id
            WHERE op.partition_id = ? AND op.is_primary = 1 AND o.is_retained = 1
            """,
            (part_id,),
        ).fetchall()
        exposures = [row["exposure"] for row in rows]
        stats[part_id] = {
            "record_count": len(rows),
            "exposure_min": min(exposures) if exposures else 0.0,
            "exposure_max": max(exposures) if exposures else 0.0,
            "distinct_filters": len({row["filter"] for row in rows}),
            "distinct_detectors": len({row["detector_config"] for row in rows}),
            "distinct_seasons": len({row["season"] for row in rows}),
        }
    return stats


def upsert_partition_zone_maps(conn, partition_ids):
    """依据分区内保留记录重算区域图（滤光片集合、曝光极值）。"""
    stats = compute_stats(conn, partition_ids)
    for part_id in partition_ids:
        rows = conn.execute(
            """
            SELECT DISTINCT o.filter AS filter
            FROM observation_partitions op
            JOIN observations o ON o.record_id = op.record_id
            WHERE op.partition_id = ? AND op.is_primary = 1 AND o.is_retained = 1
            ORDER BY o.filter
            """,
            (part_id,),
        ).fetchall()
        filters = ",".join(row["filter"] for row in rows)
        item = stats[part_id]
        conn.execute(
            """
            UPDATE partitions
            SET filters = ?, exposure_min = ?, exposure_max = ?
            WHERE partition_id = ?
            """,
            (filters, item["exposure_min"], item["exposure_max"], part_id),
        )
    conn.commit()
    return stats


def refresh_stats_table(conn, partition_ids, source):
    stats = compute_stats(conn, partition_ids)
    conn.execute("DELETE FROM partition_stats")
    for part_id in sorted(partition_ids):
        item = stats[part_id]
        conn.execute(
            """
            INSERT INTO partition_stats (
                partition_id, record_count, exposure_min, exposure_max,
                distinct_filters, distinct_detectors, distinct_seasons, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                part_id,
                item["record_count"],
                item["exposure_min"],
                item["exposure_max"],
                item["distinct_filters"],
                item["distinct_detectors"],
                item["distinct_seasons"],
                source,
            ),
        )
    conn.commit()
    return stats


def build_archive(out_dir):
    sample_dir = os.path.join(out_dir, "sample")
    seasons, queries = _load_sample(sample_dir)
    db_path = os.path.join(out_dir, "astro_archive.sqlite3")
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = connect(db_path)
    create_schema(conn)

    mapping_rows = all_field_mappings()
    write_csv(
        os.path.join(out_dir, "field_mapping.csv"),
        ["schema_version", "source_field", "target_field", "status", "note"],
        mapping_rows,
    )
    write_json(os.path.join(out_dir, "field_mapping.json"), {"mappings": mapping_rows})

    converted = []
    raw_count = 0
    for season_block in seasons:
        season = season_block["season"]
        version = season_block["schema_version"]
        for record in season_block["records"]:
            raw_count += 1
            core, _unmapped = convert_record(record["payload"], version)
            converted.append(
                {
                    "record_id": record["record_id"],
                    "season": season,
                    "schema_version": version,
                    "duplicate_of": record.get("duplicate_of"),
                    "payload_json": json.dumps(record["payload"], ensure_ascii=False, sort_keys=True),
                    **core,
                }
            )

    decisions, retained = adjudicate_duplicates(converted)
    assignments = assign_partitions(converted)
    assignment_by_id = {item["record_id"]: item for item in assignments}
    superseded_by = {item["superseded_record_id"]: item["retained_record_id"] for item in decisions}

    for row in converted:
        conn.execute(
            """
            INSERT INTO raw_observations (record_id, season, schema_version, duplicate_of, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                row["record_id"],
                row["season"],
                row["schema_version"],
                row["duplicate_of"],
                row["payload_json"],
            ),
        )
        conn.execute(
            """
            INSERT INTO observations (
                record_id, season, schema_version, ra, dec, filter, exposure,
                detector_config, obs_ts, is_retained, superseded_by, duplicate_of
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["record_id"],
                row["season"],
                row["schema_version"],
                row["ra"],
                row["dec"],
                row["filter"],
                row["exposure"],
                row["detector_config"],
                row["obs_ts"],
                1 if row["record_id"] in retained else 0,
                superseded_by.get(row["record_id"]),
                row["duplicate_of"],
            ),
        )

    known_partitions = {}
    for item in assignments:
        conn.execute(
            """
            INSERT INTO partition_assignment (
                record_id, season, ra, dec, primary_partition, n_candidates, candidates_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["record_id"],
                item["season"],
                item["ra"],
                item["dec"],
                item["primary_partition"],
                item["n_candidates"],
                json.dumps(item["candidates"], ensure_ascii=False, sort_keys=True),
            ),
        )
        for cand in item["candidates"]:
            part_id = cand["partition_id"]
            if part_id not in known_partitions:
                ra_lo, ra_hi, dec_lo, dec_hi = cell_bounds(cand["ra_idx"], cand["dec_idx"])
                known_partitions[part_id] = {
                    "partition_id": part_id,
                    "season": item["season"],
                    "ra_idx": cand["ra_idx"],
                    "dec_idx": cand["dec_idx"],
                    "ra_lo": ra_lo,
                    "ra_hi": ra_hi,
                    "dec_lo": dec_lo,
                    "dec_hi": dec_hi,
                }
            conn.execute(
                """
                INSERT INTO observation_partitions (record_id, partition_id, is_primary, distance_deg)
                VALUES (?, ?, ?, ?)
                """,
                (
                    item["record_id"],
                    part_id,
                    1 if cand["is_primary"] else 0,
                    cand["distance_deg"],
                ),
            )

    for part_id, item in sorted(known_partitions.items()):
        conn.execute(
            """
            INSERT INTO partitions (
                partition_id, season, ra_idx, dec_idx, ra_lo, ra_hi, dec_lo, dec_hi,
                filters, exposure_min, exposure_max, status, generation
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', NULL, NULL, 'active', 0)
            """,
            (
                part_id,
                item["season"],
                item["ra_idx"],
                item["dec_idx"],
                item["ra_lo"],
                item["ra_hi"],
                item["dec_lo"],
                item["dec_hi"],
            ),
        )
    conn.commit()

    partition_ids = sorted(known_partitions)
    initial_stats = upsert_partition_zone_maps(conn, partition_ids)
    refresh_stats_table(conn, partition_ids, "row_level_recompute")

    assignment_rows = []
    for item in assignments:
        assignment_rows.append(
            {
                "record_id": item["record_id"],
                "season": item["season"],
                "ra": item["ra"],
                "dec": item["dec"],
                "primary_partition": item["primary_partition"],
                "n_candidates": item["n_candidates"],
                "candidate_partitions": ";".join(cand["partition_id"] for cand in item["candidates"]),
            }
        )
    write_csv(
        os.path.join(out_dir, "partition_assignment.csv"),
        [
            "record_id",
            "season",
            "ra",
            "dec",
            "primary_partition",
            "n_candidates",
            "candidate_partitions",
        ],
        assignment_rows,
    )
    write_csv(
        os.path.join(out_dir, "duplicate_decisions.csv"),
        [
            "dedup_key",
            "retained_record_id",
            "retained_season",
            "retained_obs_ts",
            "superseded_record_id",
            "superseded_season",
            "superseded_obs_ts",
            "reason",
        ],
        decisions,
    )
    write_json(
        os.path.join(out_dir, "build_summary.json"),
        {
            "db_path": db_path,
            "raw_record_count": raw_count,
            "retained_record_count": len(retained),
            "superseded_record_count": len(decisions),
            "partition_count": len(partition_ids),
            "multi_candidate_record_count": sum(1 for item in assignments if item["n_candidates"] > 1),
            "schema_versions": config.SCHEMA_VERSIONS,
            "grid": {
                "ra_bin_width": config.RA_BIN_WIDTH,
                "dec_bin_width": config.DEC_BIN_WIDTH,
                "overlap_margin_deg": config.OVERLAP_MARGIN,
            },
        },
    )
    write_json(
        os.path.join(out_dir, "initial_stats.json"),
        {"stats": {part_id: initial_stats[part_id] for part_id in partition_ids}},
    )
    conn.close()
    return {
        "db_path": db_path,
        "queries": queries,
        "raw_record_count": raw_count,
        "partition_count": len(partition_ids),
        "duplicate_count": len(decisions),
    }

