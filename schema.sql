PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS instructions (
    instruction_id      TEXT PRIMARY KEY,
    event_seq           INTEGER NOT NULL UNIQUE CHECK (event_seq > 0),
    pipeline_section    TEXT NOT NULL,
    station_code        TEXT NOT NULL,
    action_type         TEXT NOT NULL,
    target_flow_m3h     INTEGER NOT NULL CHECK (target_flow_m3h > 0),
    effective_at        TEXT NOT NULL,
    operator            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox_events (
    position            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_seq           INTEGER NOT NULL UNIQUE CHECK (event_seq > 0),
    instruction_id      TEXT NOT NULL UNIQUE,
    payload             TEXT NOT NULL,
    send_status         TEXT NOT NULL DEFAULT '未发送'
                        CHECK (send_status IN ('未发送', '已发送')),
    FOREIGN KEY (instruction_id) REFERENCES instructions (instruction_id)
);

CREATE INDEX IF NOT EXISTS idx_outbox_pending
    ON outbox_events (send_status, position);

CREATE TABLE IF NOT EXISTS publisher_state (
    singleton_id        INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    last_sent_position  INTEGER NOT NULL DEFAULT 0 CHECK (last_sent_position >= 0)
);

INSERT OR IGNORE INTO publisher_state (singleton_id, last_sent_position)
VALUES (1, 0);

CREATE TABLE IF NOT EXISTS publish_attempts (
    attempt_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    outbox_position     INTEGER NOT NULL,
    event_seq           INTEGER NOT NULL,
    instruction_id      TEXT NOT NULL,
    attempt_no          INTEGER NOT NULL CHECK (attempt_no > 0),
    result              TEXT NOT NULL CHECK (result IN ('成功', '失败')),
    detail              TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (outbox_position) REFERENCES outbox_events (position)
);

CREATE INDEX IF NOT EXISTS idx_publish_attempts_position
    ON publish_attempts (outbox_position, attempt_no);

CREATE TABLE IF NOT EXISTS station_receipts (
    receipt_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    instruction_id      TEXT NOT NULL,
    event_seq           INTEGER NOT NULL,
    station_code        TEXT NOT NULL,
    exec_result         TEXT NOT NULL,
    received_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_station_receipts_key
    ON station_receipts (instruction_id, event_seq);
