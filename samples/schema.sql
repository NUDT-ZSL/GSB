-- 集装箱码头闸口放行内核：表定义 + 三个会话可见视图
-- 仅依赖 SQLite（Python 标准库 sqlite3）。
PRAGMA foreign_keys = ON;

-- 拖车档案（拖车视图的主数据）
CREATE TABLE truck (
    truck_plate    TEXT PRIMARY KEY,              -- 车牌（资源键之一）
    carrier        TEXT NOT NULL,                 -- 承运车队
    driver_name    TEXT NOT NULL,                 -- 司机姓名
    driver_license TEXT NOT NULL,                 -- 驾驶证号
    cert_doc_no    TEXT NOT NULL,                 -- 道路运输证号
    cert_expiry    TEXT NOT NULL,                 -- 运输证有效期 YYYY-MM-DD
    axle_count     INTEGER NOT NULL CHECK (axle_count >= 2),
    max_gross_kg   INTEGER NOT NULL CHECK (max_gross_kg > 0),
    row_version    INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    last_sp        TEXT NOT NULL DEFAULT 'seed'   -- 最近修改的保存点标识
);

-- 换班批次头（外层保存点承载的整批事务数据）
CREATE TABLE shift_batch (
    batch_id       TEXT PRIMARY KEY,
    shift_date     TEXT NOT NULL,
    shift_window   TEXT NOT NULL,
    team_count     INTEGER NOT NULL,
    status         TEXT NOT NULL,                 -- OPEN / RELEASED_PARTIAL / COMMITTED / ROLLED_BACK
    verified_teams TEXT NOT NULL DEFAULT '',
    failed_teams   TEXT NOT NULL DEFAULT '',
    row_version    INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    last_sp        TEXT NOT NULL DEFAULT 'seed'
);

-- 外拖车预约主表（闸口放行事务的核心行）
CREATE TABLE appointment (
    appointment_id      TEXT PRIMARY KEY,         -- 预约号
    team_id             TEXT NOT NULL,              -- 所属班组 TEAM_A/B/C
    truck_plate         TEXT NOT NULL REFERENCES truck(truck_plate),
    container_no        TEXT NOT NULL,             -- 箱号
    container_type      TEXT NOT NULL,             -- 箱型 20GP/40HQ/45GOH
    gross_weight_kg     INTEGER NOT NULL CHECK (gross_weight_kg > 0),
    seal_no             TEXT,                      -- 封条号
    gate_lane           TEXT,                      -- 分配闸口车道
    cert_status         TEXT NOT NULL,            -- PENDING / VALID / INVALID
    appointment_status  TEXT NOT NULL,             -- BOOKED / CHECKED_IN / READY_RELEASE / RELEASED
    yard_block          TEXT,                      -- 堆场贝位区
    bay_slot            TEXT,                     -- 堆场贝位
    row_version         INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    last_sp             TEXT NOT NULL DEFAULT 'seed'
);
CREATE INDEX idx_appointment_team ON appointment(team_id);
CREATE INDEX idx_appointment_plate ON appointment(truck_plate);
CREATE INDEX idx_appointment_lane ON appointment(gate_lane);

-- 闸口证件核验记录
CREATE TABLE gate_check (
    check_id       TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointment(appointment_id),
    team_id        TEXT NOT NULL,
    cert_doc_no    TEXT NOT NULL,
    cert_result    TEXT NOT NULL,                  -- PENDING / PASS / FAIL
    check_note     TEXT,
    row_version    INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    last_sp        TEXT NOT NULL DEFAULT 'seed'
);
CREATE INDEX idx_gate_check_appt ON gate_check(appointment_id);

-- 堆场作业指令
CREATE TABLE yard_move (
    move_id        TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointment(appointment_id),
    container_no   TEXT NOT NULL,
    yard_block     TEXT NOT NULL,
    bay_slot       TEXT NOT NULL,
    move_status    TEXT NOT NULL,                  -- PLANNED / IN_PROGRESS / DONE
    row_version    INTEGER NOT NULL DEFAULT 1 CHECK (row_version >= 1),
    last_sp        TEXT NOT NULL DEFAULT 'seed'
);
CREATE INDEX idx_yard_move_appt ON yard_move(appointment_id);

-- 会话视图 1：闸口视图（车道、证件、放行状态）
CREATE VIEW v_gate_view AS
SELECT a.appointment_id            AS appointment_id,
       a.team_id                   AS team_id,
       a.truck_plate               AS truck_plate,
       a.gate_lane                 AS gate_lane,
       a.appointment_status        AS appointment_status,
       a.cert_status               AS cert_status,
       g.check_id                  AS check_id,
       g.cert_doc_no               AS cert_doc_no,
       g.cert_result               AS cert_result,
       g.check_note                AS check_note,
       a.row_version               AS row_version,
       a.last_sp                   AS last_sp
FROM appointment a
LEFT JOIN gate_check g ON g.appointment_id = a.appointment_id;

-- 会话视图 2：堆场视图（箱位与作业状态）
CREATE VIEW v_yard_view AS
SELECT a.appointment_id            AS appointment_id,
       a.team_id                   AS team_id,
       a.container_no              AS container_no,
       a.container_type            AS container_type,
       a.yard_block                AS yard_block,
       a.bay_slot                  AS bay_slot,
       m.move_id                   AS move_id,
       m.move_status               AS move_status,
       a.appointment_status        AS appointment_status,
       a.row_version               AS row_version,
       a.last_sp                   AS last_sp
FROM appointment a
LEFT JOIN yard_move m ON m.appointment_id = a.appointment_id;

-- 会话视图 3：拖车视图（拖车档案 + 预约 + 证件有效期）
CREATE VIEW v_truck_view AS
SELECT a.appointment_id            AS appointment_id,
       a.team_id                   AS team_id,
       a.truck_plate               AS truck_plate,
       t.carrier                   AS carrier,
       t.driver_name               AS driver_name,
       t.driver_license            AS driver_license,
       t.cert_doc_no               AS truck_cert_doc_no,
       t.cert_expiry               AS cert_expiry,
       t.axle_count                AS axle_count,
       t.max_gross_kg              AS max_gross_kg,
       a.container_no              AS container_no,
       a.cert_status               AS cert_status,
       a.appointment_status        AS appointment_status,
       a.row_version               AS row_version,
       a.last_sp                   AS last_sp
FROM appointment a
JOIN truck t ON t.truck_plate = a.truck_plate;
