PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS timetable_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_request_id TEXT NOT NULL,
    instance_id TEXT,
    request_seq INTEGER,
    station_code TEXT,
    train_no TEXT,
    service_date TEXT,
    stress_batch TEXT,
    stress_id TEXT,
    is_stress INTEGER NOT NULL DEFAULT 0,
    source_service TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_timetable_entries_stress_id
    ON timetable_entries(stress_id)
    WHERE stress_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_timetable_entries_instance_id
    ON timetable_entries(instance_id)
    WHERE instance_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_timetable_entries_business_request_id
    ON timetable_entries(business_request_id);

CREATE TABLE IF NOT EXISTS maintenance_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_request_id TEXT NOT NULL,
    instance_id TEXT,
    request_seq INTEGER,
    plan_id TEXT,
    station_code TEXT,
    work_order TEXT,
    maintenance_window TEXT,
    stress_batch TEXT,
    stress_id TEXT,
    is_stress INTEGER NOT NULL DEFAULT 0,
    source_service TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_maintenance_plans_stress_id
    ON maintenance_plans(stress_id)
    WHERE stress_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_maintenance_plans_instance_id
    ON maintenance_plans(instance_id)
    WHERE instance_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_maintenance_plans_business_request_id
    ON maintenance_plans(business_request_id);

CREATE TABLE IF NOT EXISTS dispatch_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_request_id TEXT NOT NULL,
    instance_id TEXT,
    request_seq INTEGER,
    record_id TEXT,
    station_code TEXT,
    event_code TEXT,
    detail TEXT,
    stress_batch TEXT,
    stress_id TEXT,
    is_stress INTEGER NOT NULL DEFAULT 0,
    source_service TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_dispatch_records_stress_id
    ON dispatch_records(stress_id)
    WHERE stress_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_dispatch_records_instance_id
    ON dispatch_records(instance_id)
    WHERE instance_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_dispatch_records_business_request_id
    ON dispatch_records(business_request_id);
