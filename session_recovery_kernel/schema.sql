PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    last_ack_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_ack_seq >= 0),
    last_ingested_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_ingested_seq >= 0),
    connected INTEGER NOT NULL DEFAULT 1 CHECK (connected IN (0, 1)),
    frozen_ack_seq INTEGER,
    frozen_stream_index INTEGER,
    frozen_at TEXT,
    skipped_while_frozen INTEGER NOT NULL DEFAULT 0,
    reconnect_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- No unique constraint on (session_id, event_seq) is intentional. The normal
-- write path is idempotent, while a dedicated fault injector can persist a
-- duplicate/out-of-order queue so reconnect repair can be exercised.
CREATE TABLE IF NOT EXISTS unacked_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    event_seq INTEGER NOT NULL CHECK (event_seq > 0),
    stream_index INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    command_json TEXT NOT NULL,
    ack_requested INTEGER NOT NULL DEFAULT 0 CHECK (ack_requested IN (0, 1)),
    position INTEGER NOT NULL,
    replay_state INTEGER NOT NULL DEFAULT 0 CHECK (replay_state IN (0, 1)),
    inserted_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_unacked_session_seq
    ON unacked_events(session_id, event_seq, id);
CREATE INDEX IF NOT EXISTS idx_unacked_session_position
    ON unacked_events(session_id, position, id);

CREATE TABLE IF NOT EXISTS event_catalog (
    stream_index INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    command_json TEXT NOT NULL,
    ack_requested INTEGER NOT NULL DEFAULT 0 CHECK (ack_requested IN (0, 1)),
    cataloged_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_event_catalog_session_stream
    ON event_catalog(session_id, stream_index, event_seq);

CREATE TABLE IF NOT EXISTS session_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    frozen_ack_seq INTEGER NOT NULL,
    frozen_stream_index INTEGER,
    frozen_at TEXT NOT NULL,
    skipped_after_freeze INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_session
    ON session_snapshots(session_id, snapshot_id);

CREATE TABLE IF NOT EXISTS recovery_episodes (
    episode_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    attempt_no INTEGER NOT NULL,
    recovery_point INTEGER NOT NULL,
    frozen_point INTEGER NOT NULL,
    replay_sequence_json TEXT NOT NULL,
    replay_count INTEGER NOT NULL,
    deduplicated_count INTEGER NOT NULL,
    order_check TEXT NOT NULL,
    anomalies_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (session_id, attempt_no)
);

CREATE INDEX IF NOT EXISTS idx_recovery_episodes_session
    ON recovery_episodes(session_id, attempt_no);

CREATE TABLE IF NOT EXISTS recovery_anomalies (
    anomaly_id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id INTEGER NOT NULL REFERENCES recovery_episodes(episode_id)
        ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    anomaly_type TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_anomalies_episode
    ON recovery_anomalies(episode_id, anomaly_id);

CREATE TABLE IF NOT EXISTS applied_operations (
    operation_key TEXT PRIMARY KEY,
    stream_index INTEGER NOT NULL,
    action TEXT NOT NULL,
    session_id TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnostic_operations (
    diagnostic_id INTEGER PRIMARY KEY AUTOINCREMENT,
    after_stream_index INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('disconnect', 'reconnect')),
    session_id TEXT NOT NULL,
    source TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

INSERT OR REPLACE INTO schema_metadata(key, value)
VALUES ('schema_version', '2');
