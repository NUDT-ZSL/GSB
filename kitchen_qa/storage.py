"""解析结果落库与按问句编号检索（本地 SQLite）。"""

import json
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    source_file TEXT,
    success_count INTEGER NOT NULL,
    failure_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    run_id TEXT NOT NULL,
    qid TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    raw_text TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    question_type TEXT,
    expected_answer_types TEXT,
    answer_type_candidates TEXT,
    answer_conflict INTEGER NOT NULL DEFAULT 0,
    predicate_json TEXT,
    type_evidences_json TEXT,
    type_conflict INTEGER NOT NULL DEFAULT 0,
    missing_slots_json TEXT,
    candidate_steps_json TEXT,
    no_match_reason TEXT,
    PRIMARY KEY (run_id, qid, segment_index)
);
CREATE TABLE IF NOT EXISTS tokens (
    run_id TEXT NOT NULL,
    qid TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    token_id INTEGER NOT NULL,
    form TEXT NOT NULL,
    pos TEXT NOT NULL,
    category TEXT NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    head INTEGER NOT NULL,
    relation TEXT NOT NULL,
    PRIMARY KEY (run_id, qid, segment_index, token_id)
);
CREATE TABLE IF NOT EXISTS focus_paths (
    run_id TEXT NOT NULL,
    qid TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    path_index INTEGER NOT NULL,
    focus_token_id INTEGER NOT NULL,
    focus_form TEXT NOT NULL,
    focus_kind TEXT NOT NULL,
    arcs_json TEXT NOT NULL,
    PRIMARY KEY (run_id, qid, segment_index, path_index)
);
"""


def connect(db_path):
    connection = sqlite3.connect(db_path)
    connection.executescript(SCHEMA)
    connection.commit()
    return connection


def save_run(connection, run_id, created_at, source_file, records, success_count,
             failure_count):
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
        (run_id, created_at, source_file, success_count, failure_count),
    )
    for record in records:
        connection.execute(
            """
            INSERT INTO results VALUES (
                :run_id, :qid, :segment_index, :raw_text, :status,
                :error_code, :error_message, :question_type,
                :expected_answer_types, :answer_type_candidates,
                :answer_conflict, :predicate_json, :type_evidences_json,
                :type_conflict, :missing_slots_json,
                :candidate_steps_json, :no_match_reason
            )
            """,
            {
                "run_id": run_id,
                "qid": record["qid"],
                "segment_index": record["segment_index"],
                "raw_text": record["raw_text"],
                "status": record["status"],
                "error_code": record.get("error_code"),
                "error_message": record.get("error_message"),
                "question_type": record.get("question_type"),
                "expected_answer_types": json.dumps(
                    record.get("expected_answer_types", []),
                    ensure_ascii=False,
                ),
                "answer_type_candidates": json.dumps(
                    record.get("answer_type_candidates", []),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "answer_conflict": int(record.get("answer_conflict", False)),
                "predicate_json": json.dumps(
                    record.get("predicate_args"),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "type_evidences_json": json.dumps(
                    record.get("type_evidences", []),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "type_conflict": int(record.get("type_conflict", False)),
                "missing_slots_json": json.dumps(
                    record.get("missing_slots", []),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "candidate_steps_json": json.dumps(
                    record.get("candidate_steps", []),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "no_match_reason": record.get("no_match_reason", ""),
            },
        )
        for token in record.get("tokens", []):
            connection.execute(
                """
                INSERT INTO tokens VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    record["qid"],
                    record["segment_index"],
                    token["id"],
                    token["form"],
                    token["pos"],
                    token["category"],
                    token["start"],
                    token["end"],
                    token["head"],
                    token["relation"],
                ),
            )
        for path_index, path in enumerate(record.get("focus_paths", [])):
            connection.execute(
                """
                INSERT INTO focus_paths VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    record["qid"],
                    record["segment_index"],
                    path_index,
                    path["focus_token_id"],
                    path["focus_form"],
                    path["focus_kind"],
                    json.dumps(path["arcs"], ensure_ascii=False, sort_keys=True),
                ),
            )
    connection.commit()


def latest_run_id(connection):
    row = connection.execute(
        "SELECT run_id FROM runs ORDER BY created_at DESC, run_id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def fetch_chain(connection, run_id, qid):
    """组装某问句编号的完整判定链路。"""
    rows = connection.execute(
        "SELECT * FROM results WHERE run_id = ? AND qid = ? ORDER BY segment_index",
        (run_id, qid),
    ).fetchall()
    columns = [item[0] for item in connection.execute(
        "SELECT * FROM results LIMIT 1"
    ).description]
    chains = []
    for row in rows:
        result = dict(zip(columns, row))
        token_rows = connection.execute(
            """
            SELECT token_id, form, pos, category, start_offset, end_offset,
                   head, relation
            FROM tokens
            WHERE run_id = ? AND qid = ? AND segment_index = ?
            ORDER BY token_id
            """,
            (run_id, qid, result["segment_index"]),
        ).fetchall()
        path_rows = connection.execute(
            """
            SELECT path_index, focus_token_id, focus_form, focus_kind, arcs_json
            FROM focus_paths
            WHERE run_id = ? AND qid = ? AND segment_index = ?
            ORDER BY path_index
            """,
            (run_id, qid, result["segment_index"]),
        ).fetchall()
        chains.append(
            {
                "result": _decode_result(result),
                "tokens": [
                    {
                        "token_id": item[0],
                        "form": item[1],
                        "pos": item[2],
                        "category": item[3],
                        "start": item[4],
                        "end": item[5],
                        "head": item[6],
                        "relation": item[7],
                    }
                    for item in token_rows
                ],
                "focus_paths": [
                    {
                        "path_index": item[0],
                        "focus_token_id": item[1],
                        "focus_form": item[2],
                        "focus_kind": item[3],
                        "arcs": json.loads(item[4]),
                    }
                    for item in path_rows
                ],
            }
        )
    return chains


def _decode_result(result):
    json_fields = [
        "expected_answer_types",
        "answer_type_candidates",
        "predicate_json",
        "type_evidences_json",
        "missing_slots_json",
        "candidate_steps_json",
    ]
    decoded = dict(result)
    for field in json_fields:
        decoded[field] = json.loads(decoded[field]) if decoded[field] else []
    decoded["answer_conflict"] = bool(decoded["answer_conflict"])
    decoded["type_conflict"] = bool(decoded["type_conflict"])
    return decoded
