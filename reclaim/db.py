"""SQLite 模式与基础工具。所有状态持久化于单一数据库文件，可反复运行。"""

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes(
  volume_id TEXT PRIMARY KEY,
  logical_blocks INTEGER NOT NULL,
  block_size INTEGER NOT NULL,
  metadata_reserved INTEGER NOT NULL DEFAULT 0,
  declared_mapped_blocks INTEGER,
  reclaimed_total INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS physical_blocks(
  volume_id TEXT NOT NULL,
  phys_addr INTEGER NOT NULL,
  content BLOB NOT NULL,
  state TEXT NOT NULL DEFAULT 'allocated' CHECK(state IN ('allocated','reclaimed')),
  PRIMARY KEY(volume_id, phys_addr)
);
CREATE TABLE IF NOT EXISTS block_map(
  volume_id TEXT NOT NULL,
  logical_addr INTEGER NOT NULL,
  phys_addr INTEGER NOT NULL,
  PRIMARY KEY(volume_id, logical_addr)
);
CREATE TABLE IF NOT EXISTS snapshots(
  snapshot_id TEXT PRIMARY KEY,
  volume_id TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshot_refs(
  snapshot_id TEXT NOT NULL,
  logical_addr INTEGER NOT NULL,
  phys_addr INTEGER NOT NULL,
  PRIMARY KEY(snapshot_id, logical_addr)
);
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS diagnostic(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  volume_id TEXT,
  severity TEXT NOT NULL,
  code TEXT NOT NULL,
  detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batches(
  batch_id INTEGER PRIMARY KEY AUTOINCREMENT,
  volume_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN ('planned','executing','done')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batch_blocks(
  batch_id INTEGER NOT NULL,
  phys_addr INTEGER NOT NULL,
  PRIMARY KEY(batch_id, phys_addr)
);
CREATE TABLE IF NOT EXISTS reclaim_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  volume_id TEXT NOT NULL,
  phys_addr INTEGER NOT NULL,
  digest TEXT NOT NULL,
  applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_digests(
  volume_id TEXT NOT NULL,
  phys_addr INTEGER NOT NULL,
  digest TEXT NOT NULL,
  PRIMARY KEY(volume_id, phys_addr)
);
CREATE TABLE IF NOT EXISTS snapshot_digests(
  snapshot_id TEXT NOT NULL,
  logical_addr INTEGER NOT NULL,
  phys_addr INTEGER NOT NULL,
  digest TEXT NOT NULL,
  PRIMARY KEY(snapshot_id, logical_addr)
);
CREATE TABLE IF NOT EXISTS verify_report(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category TEXT NOT NULL,
  item TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_inputs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  payload TEXT NOT NULL
);
"""

DEFAULT_CONFIG = {
    "reclaim_threshold_ratio": "0.20",
    "batch_limit": "8",
}


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA)
    for key, value in DEFAULT_CONFIG.items():
        conn.execute("INSERT OR IGNORE INTO config(key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def get_config(conn, key):
    row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError(f"missing config key: {key}")
    return row["value"]


def set_config(conn, key, value):
    conn.execute(
        "INSERT INTO config(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def tick(conn):
    row = conn.execute("SELECT value FROM config WHERE key = 'tick'").fetchone()
    value = int(row["value"]) + 1 if row else 1
    set_config(conn, "tick", value)
    return value


def timestamp(conn):
    """确定性逻辑时间戳（T+000001 ...），保证本地反复运行输出可复算。"""
    return f"T+{tick(conn):06d}"
