PRAGMA foreign_keys = ON;

CREATE TABLE handover_head (
    handover_id   TEXT PRIMARY KEY,
    batch_no      TEXT NOT NULL,
    status        TEXT NOT NULL,
    row_version   INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    updated_step  TEXT NOT NULL
);

CREATE TABLE temperature_sample (
    sample_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    handover_id   TEXT NOT NULL,
    probe_no      TEXT NOT NULL,
    temperature_c REAL NOT NULL,
    confirmed     INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
    row_version   INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    UNIQUE (handover_id, probe_no),
    FOREIGN KEY (handover_id) REFERENCES handover_head(handover_id)
);

CREATE INDEX idx_temperature_sample_handover
    ON temperature_sample(handover_id, sample_id);

CREATE TABLE probe_link (
    handover_id   TEXT NOT NULL,
    box_no        TEXT NOT NULL,
    probe_no      TEXT NOT NULL,
    row_version   INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    PRIMARY KEY (handover_id, box_no),
    UNIQUE (handover_id, probe_no),
    FOREIGN KEY (handover_id) REFERENCES handover_head(handover_id)
);

CREATE INDEX idx_probe_link_probe
    ON probe_link(handover_id, probe_no);

CREATE TABLE handover_signoff (
    handover_id   TEXT PRIMARY KEY,
    signed_by     TEXT NOT NULL,
    sign_result   TEXT NOT NULL,
    row_version   INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    FOREIGN KEY (handover_id) REFERENCES handover_head(handover_id)
);
