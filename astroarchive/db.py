"""SQLite 连接、建表与低层访问，仅使用标准库 sqlite3。"""

import sqlite3


def connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_schema(conn):
    conn.executescript(
        """
        DROP TABLE IF EXISTS partition_stats;
        DROP TABLE IF EXISTS partition_assignment;
        DROP TABLE IF EXISTS observation_partitions;
        DROP TABLE IF EXISTS partitions;
        DROP TABLE IF EXISTS observations;
        DROP TABLE IF EXISTS raw_observations;

        CREATE TABLE raw_observations (
            record_id TEXT PRIMARY KEY,
            season INTEGER NOT NULL,
            schema_version TEXT NOT NULL,
            duplicate_of TEXT,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE observations (
            record_id TEXT PRIMARY KEY,
            season INTEGER NOT NULL,
            schema_version TEXT NOT NULL,
            ra REAL NOT NULL,
            dec REAL NOT NULL,
            filter TEXT NOT NULL,
            exposure REAL NOT NULL,
            detector_config TEXT NOT NULL,
            obs_ts TEXT NOT NULL,
            is_retained INTEGER NOT NULL,
            superseded_by TEXT,
            duplicate_of TEXT
        );

        CREATE TABLE partitions (
            partition_id TEXT PRIMARY KEY,
            season INTEGER NOT NULL,
            ra_idx INTEGER NOT NULL,
            dec_idx INTEGER NOT NULL,
            ra_lo REAL NOT NULL,
            ra_hi REAL NOT NULL,
            dec_lo REAL NOT NULL,
            dec_hi REAL NOT NULL,
            filters TEXT NOT NULL,
            exposure_min REAL,
            exposure_max REAL,
            status TEXT NOT NULL,
            generation INTEGER NOT NULL DEFAULT 0,
            merged_seasons TEXT,
            source_partitions TEXT,
            merged_order TEXT
        );

        CREATE TABLE observation_partitions (
            record_id TEXT NOT NULL,
            partition_id TEXT NOT NULL,
            is_primary INTEGER NOT NULL,
            distance_deg REAL NOT NULL,
            PRIMARY KEY (record_id, partition_id)
        );

        CREATE TABLE partition_assignment (
            record_id TEXT PRIMARY KEY,
            season INTEGER NOT NULL,
            ra REAL NOT NULL,
            dec REAL NOT NULL,
            primary_partition TEXT NOT NULL,
            n_candidates INTEGER NOT NULL,
            candidates_json TEXT NOT NULL
        );

        CREATE TABLE partition_stats (
            partition_id TEXT PRIMARY KEY,
            record_count INTEGER NOT NULL,
            exposure_min REAL NOT NULL,
            exposure_max REAL NOT NULL,
            distinct_filters INTEGER NOT NULL,
            distinct_detectors INTEGER NOT NULL,
            distinct_seasons INTEGER NOT NULL,
            source TEXT NOT NULL
        );

        CREATE INDEX idx_obs_retained ON observations(is_retained);
        CREATE INDEX idx_obs_filter ON observations(filter);
        CREATE INDEX idx_obs_exposure ON observations(exposure);
        CREATE INDEX idx_op_partition ON observation_partitions(partition_id);
        CREATE INDEX idx_parts_status ON partitions(status);
        """
    )
    conn.commit()


def table_count(conn, table):
    return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]

