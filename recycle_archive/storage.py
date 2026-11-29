"""SQLite 持久化层：建表、连接与读取跟踪。

仅使用标准库。所有切片与索引写入同一个本机 SQLite 文件，进程重启后
可直接打开沿用，无需重新切分。
"""

import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_vouchers (
    package_id   TEXT NOT NULL,
    version_no   INTEGER NOT NULL,
    category     TEXT NOT NULL,
    gross_g      INTEGER NOT NULL,
    tare_g       INTEGER NOT NULL,
    scale_no     TEXT NOT NULL,
    impurity_pm  INTEGER NOT NULL,
    moisture_pm  INTEGER NOT NULL,
    inspector    TEXT NOT NULL,
    inspect_ts   TEXT NOT NULL,
    photo_blob_id INTEGER NOT NULL,
    PRIMARY KEY (package_id, version_no)
);

CREATE TABLE IF NOT EXISTS raw_photo_blobs (
    blob_id INTEGER PRIMARY KEY,
    content BLOB NOT NULL,
    sha256  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY,
    event_type TEXT NOT NULL,
    package_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    payload    TEXT NOT NULL,
    event_ts   TEXT NOT NULL,
    applied    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS header_slices (
    package_id   TEXT NOT NULL,
    version_no   INTEGER NOT NULL,
    slice_no     INTEGER NOT NULL,
    content      BLOB NOT NULL,
    length       INTEGER NOT NULL,
    digest       TEXT NOT NULL,
    packed_digest TEXT NOT NULL,
    PRIMARY KEY (package_id, version_no, slice_no)
);

CREATE TABLE IF NOT EXISTS data_slices (
    digest     TEXT PRIMARY KEY,
    content    BLOB NOT NULL,
    length     INTEGER NOT NULL,
    refcount   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS slice_manifest (
    package_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    slice_no   INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    digest     TEXT NOT NULL,
    length     INTEGER NOT NULL,
    PRIMARY KEY (package_id, version_no, slice_no)
);

CREATE TABLE IF NOT EXISTS voucher_versions (
    package_id        TEXT NOT NULL,
    version_no        INTEGER NOT NULL,
    parent_version    INTEGER,
    voucher_digest    TEXT NOT NULL,
    header_digest     TEXT NOT NULL,
    photo_digest      TEXT NOT NULL,
    created_ts        TEXT NOT NULL,
    inspector         TEXT NOT NULL,
    status            TEXT NOT NULL,
    data_reclaimed    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (package_id, version_no)
);

CREATE TABLE IF NOT EXISTS field_digests (
    package_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    field_name TEXT NOT NULL,
    digest     TEXT NOT NULL,
    reused_from_version INTEGER,
    PRIMARY KEY (package_id, version_no, field_name)
);

CREATE TABLE IF NOT EXISTS gc_runs (
    run_ts       TEXT PRIMARY KEY,
    retention_days INTEGER NOT NULL,
    keep_last    INTEGER NOT NULL,
    released_bytes INTEGER NOT NULL,
    released_slices INTEGER NOT NULL,
    reclaimed_versions TEXT NOT NULL
);
"""


class TrackingConn:
    """带读取跟踪的 sqlite 连接包装器。

    每次调阅使用一个独立的 read_log，记录实际读到的切片，用于出具
    "只取头部字段时未读取任何数据切片" 的证明。
    """

    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.read_log = []

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def executescript(self, script):
        return self.conn.executescript(script)

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()

    def reset_read_log(self):
        self.read_log = []

    def log_read(self, kind, package_id, version_no, slice_no, digest, length):
        self.read_log.append(
            {
                "kind": kind,
                "slice_key": [package_id, version_no, slice_no],
                "digest": digest,
                "length": length,
            }
        )

    def data_slice_reads(self):
        return [item for item in self.read_log if item["kind"] == "data"]


def connect(path):
    conn = TrackingConn(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize(path):
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def reset_database(path):
    import os

    if os.path.exists(path):
        os.remove(path)
    initialize(path)
