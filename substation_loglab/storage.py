"""把全部结论持久化到本地 SQLite，并支持按序列/事件编号回看依据。"""

import json
import sqlite3


SCHEMA = """
CREATE TABLE run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE devices (
    device_id TEXT PRIMARY KEY,
    model TEXT, firmware TEXT, layout TEXT,
    hex_alias TEXT, seg_alias TEXT, role TEXT
);
CREATE TABLE parse_errors (
    line_no INTEGER PRIMARY KEY,
    raw_line TEXT, field TEXT, position INTEGER,
    raw_value TEXT, error TEXT
);
CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    line_no INTEGER, ts_ms INTEGER, ts_raw TEXT,
    device_id TEXT, device_alias TEXT, model TEXT, firmware TEXT,
    layout TEXT, severity INTEGER, level_raw TEXT, message TEXT,
    template_id TEXT, concept_id TEXT, signature TEXT
);
CREATE TABLE templates (
    template_id TEXT PRIMARY KEY,
    concept_id TEXT, signature TEXT, first_event_id TEXT,
    member_event_ids TEXT, device_ids TEXT, sample_messages TEXT
);
CREATE TABLE merge_evidence (
    event_id TEXT PRIMARY KEY,
    template_id TEXT, decision TEXT, jaccard REAL, lcp INTEGER,
    matched_tokens TEXT, concept_id TEXT, concept_hit_groups TEXT,
    signature TEXT, replacements TEXT, reason TEXT
);
CREATE TABLE split_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT, template_id TEXT, event_concept TEXT,
    template_concept TEXT, jaccard REAL, lcp INTEGER, reason TEXT
);
CREATE TABLE bucket_stats (
    template_id TEXT, bucket_index INTEGER,
    bucket_start_ms INTEGER, count INTEGER, delta_vs_previous INTEGER,
    PRIMARY KEY (template_id, bucket_index)
);
CREATE TABLE template_stats (
    template_id TEXT PRIMARY KEY,
    concept_id TEXT, total_count INTEGER,
    by_device TEXT, by_severity TEXT, bucket_ms INTEGER
);
CREATE TABLE bursts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id TEXT, concept_id TEXT, bucket_index INTEGER,
    bucket_start_ms INTEGER, count INTEGER, historical_mean REAL,
    multiplier REAL, criterion TEXT
);
CREATE TABLE sequences (
    sequence_id TEXT PRIMARY KEY,
    burst_template_id TEXT, concept_id TEXT, anchor_event_id TEXT,
    bucket_index INTEGER, bucket_start_ms INTEGER,
    window_start_ms INTEGER, window_end_ms INTEGER,
    window_ms INTEGER, max_event_gap_ms INTEGER, max_topo_distance INTEGER,
    event_ids TEXT, involved_devices TEXT, burst_criterion TEXT,
    score REAL, excluded_inspections TEXT
);
CREATE TABLE sequence_events (
    sequence_id TEXT, event_id TEXT, ordinal INTEGER,
    delta_ms_from_anchor INTEGER, topo_distance INTEGER,
    severity INTEGER, severity_weight REAL, chain_reason TEXT,
    PRIMARY KEY (sequence_id, event_id)
);
CREATE TABLE event_evidence (
    event_id TEXT PRIMARY KEY,
    template_id TEXT, merge_reason TEXT,
    bucket_index INTEGER, sequence_ids TEXT
);
"""


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def persist(db_path, bundle):
    """覆盖式写入，保证同参数复跑后库内内容确定。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        cur = conn.cursor()
        for key, value in sorted(bundle["meta"].items()):
            cur.execute("INSERT INTO run_meta VALUES (?, ?)", (key, str(value)))

        for dev in bundle["devices"]:
            cur.execute(
                "INSERT INTO devices VALUES (?,?,?,?,?,?,?)",
                (dev["id"], dev["model"], dev["firmware"], dev["layout"],
                 dev["hex"], dev["seg"], dev["role"]),
            )

        for err in bundle["errors"]:
            cur.execute(
                "INSERT INTO parse_errors VALUES (?,?,?,?,?,?)",
                (err["line_no"], err["raw_line"], err["field"], err["position"],
                 err["raw_value"], err["error"]),
            )

        for event in bundle["events"]:
            cur.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (event["event_id"], event["line_no"], event["ts_ms"], event["ts_raw"],
                 event["device_id"], event["device_alias"], event["model"],
                 event["firmware"], event["layout"], event["severity"],
                 event["level_raw"], event["message"], event.get("template_id"),
                 event.get("concept_id"), _dump(event.get("signature", []))),
            )

        for template in bundle["templates"]:
            cur.execute(
                "INSERT INTO templates VALUES (?,?,?,?,?,?,?)",
                (template["template_id"], template["concept_id"],
                 _dump(template["signature"]), template["first_event_id"],
                 _dump(template["member_event_ids"]),
                 _dump(template["device_ids"]), _dump(template["sample_messages"])),
            )

        for evidence in bundle["merge_evidence"]:
            cur.execute(
                "INSERT INTO merge_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (evidence["event_id"], evidence["template_id"], evidence["decision"],
                 evidence["jaccard"], evidence["lcp"], _dump(evidence["matched_tokens"]),
                 evidence["concept_id"], _dump(evidence["concept_hit_groups"]),
                 _dump(evidence["signature"]), _dump(evidence["replacements"]),
                 evidence["reason"]),
            )

        for split in bundle["split_records"]:
            cur.execute(
                "INSERT INTO split_records (event_id, template_id, event_concept,"
                " template_concept, jaccard, lcp, reason) VALUES (?,?,?,?,?,?,?)",
                (split["event_id"], split["template_id"], split["event_concept"],
                 split["template_concept"], split["jaccard"], split["lcp"],
                 split["reason"]),
            )

        for stat in bundle["stats"]:
            cur.execute(
                "INSERT INTO template_stats VALUES (?,?,?,?,?,?)",
                (stat["template_id"], stat["concept_id"], stat["total_count"],
                 _dump(stat["by_device"]), _dump(stat["by_severity"]),
                 stat["bucket_ms"]),
            )
            for entry in stat["bucket_series"]:
                cur.execute(
                    "INSERT INTO bucket_stats VALUES (?,?,?,?,?)",
                    (stat["template_id"], entry["bucket_index"],
                     entry["bucket_start_ms"], entry["count"],
                     entry["delta_vs_previous"]),
                )

        for burst in bundle["bursts"]:
            cur.execute(
                "INSERT INTO bursts (template_id, concept_id, bucket_index,"
                " bucket_start_ms, count, historical_mean, multiplier, criterion)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (burst["template_id"], burst["concept_id"], burst["bucket_index"],
                 burst["bucket_start_ms"], burst["count"], burst["historical_mean"],
                 burst["multiplier"], burst["criterion"]),
            )

        for sequence in bundle["sequences"]:
            cur.execute(
                "INSERT INTO sequences VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sequence["sequence_id"], sequence["burst_template_id"],
                 sequence["concept_id"], sequence["anchor_event_id"],
                 sequence["bucket_index"], sequence["bucket_start_ms"],
                 sequence["window_start_ms"], sequence["window_end_ms"],
                 sequence["window_ms"], sequence["max_event_gap_ms"],
                 sequence["max_topo_distance"], _dump(sequence["event_ids"]),
                 _dump(sequence["involved_devices"]), sequence["burst_criterion"],
                 sequence["score"], _dump(sequence["excluded_inspections"])),
            )
            for ordinal, detail in enumerate(sequence["events"], start=1):
                cur.execute(
                    "INSERT INTO sequence_events VALUES (?,?,?,?,?,?,?,?)",
                    (sequence["sequence_id"], detail["event_id"], ordinal,
                     detail["delta_ms_from_anchor"], detail["topo_distance"],
                     detail["severity"], detail["severity_weight"],
                     detail["chain_reason"]),
                )

        event_to_sequences = {}
        for sequence in bundle["sequences"]:
            for event_id in sequence["event_ids"]:
                event_to_sequences.setdefault(event_id, []).append(
                    sequence["sequence_id"])
        merge_by_event = {item["event_id"]: item for item in bundle["merge_evidence"]}
        for event in bundle["events"]:
            evidence = merge_by_event.get(event["event_id"])
            cur.execute(
                "INSERT INTO event_evidence VALUES (?,?,?,?,?)",
                (event["event_id"], event.get("template_id"),
                 evidence["reason"] if evidence else None,
                 event["ts_ms"] // bundle["bucket_ms"],
                 _dump(sorted(event_to_sequences.get(event["event_id"], [])))),
            )
        conn.commit()
    finally:
        conn.close()


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def query_sequence(db_path, sequence_id):
    """按序列编号回看模板、时间桶与逐步串接过程。"""
    conn = sqlite3.connect(db_path)
    try:
        sequence = _rows(conn, "SELECT * FROM sequences WHERE sequence_id=?",
                         (sequence_id,))
        if not sequence:
            return None
        members = _rows(
            conn,
            "SELECT se.*, e.message, e.device_id, e.ts_ms, e.severity "
            "FROM sequence_events se JOIN events e ON e.event_id=se.event_id "
            "WHERE se.sequence_id=? ORDER BY se.ordinal",
            (sequence_id,),
        )
        buckets = _rows(
            conn,
            "SELECT * FROM bucket_stats WHERE template_id=? ORDER BY bucket_index",
            (sequence[0]["burst_template_id"],),
        )
        template = _rows(conn, "SELECT * FROM templates WHERE template_id=?",
                         (sequence[0]["burst_template_id"],))
        return {
            "sequence": sequence[0],
            "template": template[0] if template else None,
            "members": members,
            "bucket_stats": buckets,
        }
    finally:
        conn.close()


def query_event(db_path, event_id):
    """按事件编号回看其模板依据、时间桶与所属序列。"""
    conn = sqlite3.connect(db_path)
    try:
        event = _rows(conn, "SELECT * FROM events WHERE event_id=?", (event_id,))
        if not event:
            return None
        evidence = _rows(conn, "SELECT * FROM merge_evidence WHERE event_id=?",
                         (event_id,))
        linked = _rows(
            conn,
            "SELECT s.sequence_id, se.chain_reason, se.topo_distance,"
            " se.delta_ms_from_anchor FROM sequence_events se"
            " JOIN sequences s ON s.sequence_id=se.sequence_id"
            " WHERE se.event_id=? ORDER BY s.sequence_id",
            (event_id,),
        )
        buckets = _rows(
            conn,
            "SELECT * FROM bucket_stats WHERE template_id=? ORDER BY bucket_index",
            (event[0]["template_id"],),
        )
        return {
            "event": event[0],
            "merge_evidence": evidence[0] if evidence else None,
            "sequences": linked,
            "bucket_stats": buckets,
        }
    finally:
        conn.close()
