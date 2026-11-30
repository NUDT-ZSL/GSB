#!/usr/bin/env python3
"""Deterministic, incremental dead-letter replay planner.

The implementation intentionally uses only the Python standard library.  All
state is kept in SQLite; no broker or external service is required.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys


CATEGORY_LABELS = {
    "temporary": "临时失败",
    "format": "格式错误",
    "business_rejected": "业务拒绝",
}

ACTIVE_ITEM_STATES = ("pending", "approved")


class UserError(Exception):
    """An error that should be reported as a readable JSON business error."""


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise UserError(message)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Timestamp handling
#
# Dates are parsed and rendered without relying on locale or host timezone.
# The stored canonical form is UTC with exactly six fractional digits.
# ---------------------------------------------------------------------------


def _days_from_civil(year, month, day):
    year -= 1 if month <= 2 else 0
    era = (year if year >= 0 else year - 399) // 400
    year_of_era = year - era * 400
    month_prime = month + (-3 if month > 2 else 9)
    day_of_year = (153 * month_prime + 2) // 5 + day - 1
    day_of_era = (
        year_of_era * 365
        + year_of_era // 4
        - year_of_era // 100
        + day_of_year
    )
    return era * 146097 + day_of_era - 719468


def _civil_from_days(days):
    days += 719468
    era = (days if days >= 0 else days - 146096) // 146097
    day_of_era = days - era * 146097
    year_of_era = (
        day_of_era
        - day_of_era // 1460
        + day_of_era // 36524
        - day_of_era // 146096
    ) // 365
    year = year_of_era + era * 400
    day_of_year = day_of_era - (
        365 * year_of_era + year_of_era // 4 - year_of_era // 100
    )
    month_prime = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * month_prime + 2) // 5 + 1
    month = month_prime + (3 if month_prime < 10 else -9)
    year += 1 if month <= 2 else 0
    return year, month, day


def _valid_date(year, month, day):
    if not 1 <= month <= 12:
        return False
    month_days = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    maximum = month_days[month - 1]
    if month == 2 and (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)):
        maximum = 29
    return 1 <= day <= maximum


def parse_timestamp(value):
    """Return (epoch microseconds, canonical UTC timestamp)."""
    if not isinstance(value, str):
        raise ValueError("时间必须是 ISO-8601 字符串")
    text = value.strip()
    if len(text) < 19 or text[4] != "-" or text[7] != "-":
        raise ValueError("时间格式应为 YYYY-MM-DDTHH:MM:SS[.ffffff]Z")
    if text[10] not in ("T", "t", " "):
        raise ValueError("日期与时间之间缺少 T 分隔符")
    try:
        year = int(text[0:4])
        month = int(text[5:7])
        day = int(text[8:10])
        hour = int(text[11:13])
        minute = int(text[14:16])
        second = int(text[17:19])
    except (TypeError, ValueError):
        raise ValueError("时间包含非数字字段") from None
    if not _valid_date(year, month, day):
        raise ValueError("日期不存在")
    if not 0 <= hour <= 23 or not 0 <= minute <= 59 or not 0 <= second <= 59:
        raise ValueError("时间字段超出范围")

    position = 19
    microsecond = 0
    if position < len(text) and text[position] == ".":
        position += 1
        start = position
        while position < len(text) and text[position].isdigit():
            position += 1
        digits = text[start:position]
        if not digits or len(digits) > 6:
            raise ValueError("小数秒应为 1 到 6 位")
        microsecond = int(digits.ljust(6, "0"))

    suffix = text[position:]
    if suffix in ("", "Z", "z"):
        offset_minutes = 0
    elif len(suffix) == 6 and suffix[0] in ("+", "-") and suffix[3] == ":":
        try:
            offset_hour = int(suffix[1:3])
            offset_minute = int(suffix[4:6])
        except ValueError:
            raise ValueError("时区偏移无效") from None
        if offset_hour > 23 or offset_minute > 59:
            raise ValueError("时区偏移超出范围")
        offset_minutes = offset_hour * 60 + offset_minute
        if suffix[0] == "-":
            offset_minutes = -offset_minutes
    else:
        raise ValueError("仅支持 Z 或 ±HH:MM 时区")

    seconds = (
        _days_from_civil(year, month, day) * 86400
        + hour * 3600
        + minute * 60
        + second
        - offset_minutes * 60
    )
    epoch_microseconds = seconds * 1_000_000 + microsecond
    return epoch_microseconds, format_timestamp(epoch_microseconds)


def format_timestamp(epoch_microseconds):
    seconds, microsecond = divmod(epoch_microseconds, 1_000_000)
    days, second_of_day = divmod(seconds, 86400)
    year, month, day = _civil_from_days(days)
    hour, remainder = divmod(second_of_day, 3600)
    minute, second = divmod(remainder, 60)
    return (
        f"{year:04d}-{month:02d}-{day:02d}T"
        f"{hour:02d}:{minute:02d}:{second:02d}.{microsecond:06d}Z"
    )


def canonical_timestamp(value):
    return parse_timestamp(value)[1]


def timestamp_epoch(value):
    if value is None:
        return None
    return parse_timestamp(value)[0]


def operation_time(conn, override=None):
    if override is not None:
        return canonical_timestamp(override)
    row = conn.execute("SELECT strftime('%Y-%m-%dT%H:%M:%fZ', 'now')").fetchone()
    return canonical_timestamp(row[0])


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def require_object(value, description):
    if not isinstance(value, dict):
        raise UserError(f"{description}必须是 JSON 对象")
    return value


def as_nonempty_string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串")
    return value.strip()


def as_integer(value, field, minimum=None):
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str):
        try:
            result = int(value.strip(), 10)
        except ValueError:
            raise ValueError(f"{field} 必须是整数") from None
    else:
        raise ValueError(f"{field} 必须是整数")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field} 不能小于 {minimum}")
    return result


def partition_key(value):
    if isinstance(value, bool):
        raise ValueError("partition 不能是布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            return int(text, 10)
        except ValueError:
            return text
    raise ValueError("partition 必须是非空字符串或整数")


def partition_sort_key(value):
    if isinstance(value, int):
        return (0, value, "")
    return (1, 0, str(value))


def ledger_uid(entity_id):
    return f"DL-{entity_id:06d}"


def item_uid(entity_id):
    return f"RI-{entity_id:06d}"


def batch_uid(entity_id):
    return f"B-{entity_id:04d}"


def unique_preserving_order(values):
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def find_input_file(directory, stems):
    for stem in stems:
        path = directory / stem
        if path.is_file():
            return path
    raise UserError(
        f"样本目录 {directory} 中未找到文件；可接受文件名：{', '.join(stems)}"
    )


def read_records(path):
    """Read JSON array or JSONL records.

    Per-line syntax errors become poison records.  A malformed top-level JSON
    document is a readable input error rather than a traceback.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise UserError(f"无法读取 {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise UserError(f"{path} 不是 UTF-8 文本: {exc}") from exc

    records = []
    if path.suffix.lower() in (".jsonl", ".ndjson"):
        for line_number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            reference = f"{path.name}:{line_number}"
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                records.append(
                    {
                        "value": None,
                        "reference": reference,
                        "error": f"JSON 解析失败（第 {exc.colno} 列）：{exc.msg}",
                        "raw": line,
                    }
                )
                continue
            records.append(
                {"value": value, "reference": reference, "error": None, "raw": line}
            )
        return records

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UserError(
            f"{path.name} JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
        ) from exc
    if isinstance(parsed, list):
        values = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
        values = parsed["records"]
    else:
        values = [parsed]
    for index, value in enumerate(values):
        records.append(
            {
                "value": value,
                "reference": f"{path.name}:[{index}]",
                "error": None,
                "raw": dumps(value),
            }
        )
    return records


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def load_rules(path):
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise UserError(f"无法读取规则文件 {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise UserError(
            f"规则文件 {path.name} 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）："
            f"{exc.msg}"
        ) from exc
    rules = require_object(raw, "规则文件")

    window = as_integer(
        rules.get("business_time_window_seconds", 300),
        "business_time_window_seconds",
        1,
    )

    priorities_raw = rules.get("severity_priority")
    if not isinstance(priorities_raw, dict) or not priorities_raw:
        raise UserError("规则文件缺少非空 severity_priority 对象")
    priorities = {}
    for severity, rank in priorities_raw.items():
        if not isinstance(severity, str) or not severity.strip():
            raise UserError("severity_priority 中的等级名必须是非空字符串")
        priorities[severity] = as_integer(rank, f"severity_priority.{severity}")

    codes_raw = rules.get("failure_codes")
    if not isinstance(codes_raw, dict) or not codes_raw:
        raise UserError("规则文件缺少非空 failure_codes 对象")
    failure_codes = {}
    for code, policy_raw in codes_raw.items():
        code = as_nonempty_string(code, "failure_codes 键")
        if isinstance(policy_raw, str):
            policy = {"category": policy_raw}
        elif isinstance(policy_raw, dict):
            policy = dict(policy_raw)
        else:
            raise UserError(f"failure_codes.{code} 必须是字符串或对象")
        category = policy.get("category")
        if category not in CATEGORY_LABELS:
            raise UserError(
                f"failure_codes.{code}.category 必须是 temporary、format 或 "
                "business_rejected"
            )
        policy["category"] = category
        policy["reason"] = str(
            policy.get("reason") or f"失败码 {code} 归类为 {CATEGORY_LABELS[category]}"
        )
        failure_codes[code] = policy

    retry_raw = rules.get("retry_policy", {})
    if not isinstance(retry_raw, dict):
        raise UserError("retry_policy 必须是对象")
    retry_policy = {
        "max_retries": as_integer(
            retry_raw.get("max_retries", 5), "retry_policy.max_retries", 0
        ),
        "exhausted_category": retry_raw.get("exhausted_category", "temporary"),
        "exhausted_still_replayable": bool(
            retry_raw.get("exhausted_still_replayable", True)
        ),
    }
    if retry_policy["exhausted_category"] not in CATEGORY_LABELS:
        raise UserError(
            "retry_policy.exhausted_category 必须是 temporary、format 或 "
            "business_rejected"
        )

    business_raw = rules.get("business_rejection", {})
    if not isinstance(business_raw, dict):
        raise UserError("business_rejection 必须是对象")
    allowed_codes = business_raw.get("allowed_codes", [])
    if not isinstance(allowed_codes, list) or not all(
        isinstance(code, str) and code for code in allowed_codes
    ):
        raise UserError("business_rejection.allowed_codes 必须是字符串数组")

    rules["business_time_window_seconds"] = window
    rules["severity_priority"] = priorities
    rules["failure_codes"] = failure_codes
    rules["retry_policy"] = retry_policy
    rules["business_rejection"] = {
        "allowed_codes": set(allowed_codes),
        "approval_required": bool(business_raw.get("approval_required", True)),
    }
    return rules


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS dead_letter_samples (
    message_key TEXT PRIMARY KEY,
    partition_value TEXT,
    severity TEXT,
    event_time TEXT,
    payload_json TEXT,
    sample_status TEXT NOT NULL,
    sample_error TEXT,
    source_ref TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence (
    evidence_id TEXT PRIMARY KEY,
    message_key TEXT NOT NULL,
    source TEXT NOT NULL,
    source_ref TEXT,
    failure_id TEXT,
    partition_value TEXT,
    severity TEXT,
    event_time TEXT,
    failed_at TEXT,
    failure_code TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    original_offset INTEGER NOT NULL DEFAULT 0,
    classification TEXT,
    classification_reason TEXT,
    candidate INTEGER NOT NULL DEFAULT 0,
    review_required INTEGER NOT NULL DEFAULT 0,
    raw_json TEXT,
    payload_json TEXT,
    is_poison INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    entry_id INTEGER,
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(entry_id) REFERENCES dead_letter_entries(id)
);

CREATE INDEX IF NOT EXISTS idx_evidence_key_active
    ON evidence(message_key, active);
CREATE INDEX IF NOT EXISTS idx_evidence_entry
    ON evidence(entry_id);

CREATE TABLE IF NOT EXISTS dead_letter_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_key TEXT NOT NULL,
    failure_type TEXT NOT NULL,
    first_failed_at TEXT,
    last_failed_at TEXT,
    evidence_count INTEGER NOT NULL DEFAULT 0,
    failure_codes_json TEXT NOT NULL DEFAULT '[]',
    classification_reason TEXT,
    ledger_status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(message_key, failure_type)
);

CREATE TABLE IF NOT EXISTS evidence_exclusions (
    evidence_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(evidence_id) REFERENCES evidence(evidence_id)
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_key TEXT NOT NULL UNIQUE,
    severity TEXT NOT NULL,
    severity_rank INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    revision INTEGER NOT NULL DEFAULT 0,
    approved_at TEXT,
    decided_by TEXT,
    decision_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replay_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_key TEXT NOT NULL,
    primary_entry_id INTEGER NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    partition_value TEXT NOT NULL,
    severity TEXT NOT NULL,
    severity_rank INTEGER NOT NULL,
    event_time TEXT NOT NULL,
    first_failed_at TEXT NOT NULL,
    latest_failed_at TEXT NOT NULL,
    latest_evidence_id TEXT NOT NULL,
    order_offset INTEGER NOT NULL DEFAULT 0,
    reference_chain_json TEXT NOT NULL,
    reason_category TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    business_rejection_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    batch_id INTEGER,
    position INTEGER,
    partition_position INTEGER,
    revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(message_key, window_start),
    FOREIGN KEY(primary_entry_id) REFERENCES dead_letter_entries(id),
    FOREIGN KEY(batch_id) REFERENCES batches(id)
);

CREATE INDEX IF NOT EXISTS idx_replay_items_key
    ON replay_items(message_key, status);
CREATE INDEX IF NOT EXISTS idx_replay_items_batch
    ON replay_items(batch_id, status);

CREATE TABLE IF NOT EXISTS batch_items (
    batch_id INTEGER NOT NULL,
    replay_item_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    partition_position INTEGER NOT NULL,
    PRIMARY KEY(batch_id, replay_item_id),
    UNIQUE(batch_id, position),
    FOREIGN KEY(batch_id) REFERENCES batches(id),
    FOREIGN KEY(replay_item_id) REFERENCES replay_items(id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT,
    actor TEXT,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_audit_entity
    ON audit_log(entity_type, entity_id, id);

CREATE TABLE IF NOT EXISTS runtime_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def open_database(path, create=True):
    path = pathlib.Path(path)
    if not create and not path.exists():
        raise UserError(f"数据库 {path} 不存在，请先运行 plan")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path), timeout=30)
    except sqlite3.Error as exc:
        raise UserError(f"无法打开 SQLite 数据库 {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if create:
        conn.executescript(SCHEMA)
    return conn


def begin(conn):
    conn.execute("BEGIN IMMEDIATE")


def commit(conn):
    conn.execute("COMMIT")


def rollback(conn):
    try:
        conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def add_audit(
    conn,
    at,
    action,
    entity_type,
    entity_id,
    from_state=None,
    to_state=None,
    actor=None,
    details=None,
):
    conn.execute(
        """
        INSERT INTO audit_log(
            occurred_at, action, entity_type, entity_id, from_state, to_state,
            actor, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            at,
            action,
            entity_type,
            str(entity_id),
            from_state,
            to_state,
            actor,
            dumps(details or {}),
        ),
    )


# ---------------------------------------------------------------------------
# Ingestion and classification
# ---------------------------------------------------------------------------


def _timestamp_or_none(value):
    if value is None or value == "":
        return None
    try:
        return canonical_timestamp(value)
    except ValueError:
        return None


def _payload_state(record):
    if not isinstance(record, dict):
        return 0, None, "死信样本不是 JSON 对象"
    if record.get("poison") is True:
        return 0, None, "样本显式标记为毒消息"
    if "payload" in record:
        payload = record["payload"]
        if isinstance(payload, (dict, list)):
            return 1, dumps(payload), None
        return 0, dumps(payload), "payload 必须是 JSON 对象或数组"
    if "raw_payload" in record:
        raw_payload = record["raw_payload"]
        if not isinstance(raw_payload, str):
            return 0, dumps(raw_payload), "raw_payload 必须是字符串"
        try:
            parsed = json.loads(raw_payload)
        except json.JSONDecodeError as exc:
            return 0, raw_payload, f"raw_payload 不是合法 JSON：{exc.msg}"
        if not isinstance(parsed, (dict, list)):
            return 0, raw_payload, "raw_payload 解析后必须是对象或数组"
        return 1, raw_payload, None
    return 0, None, "缺少 payload 或 raw_payload"


def ingest_samples(conn, path, at):
    records = read_records(path)
    impacted = set()
    seen = set()
    valid_keys = set()
    old_active = {
        row["message_key"]: row["active"]
        for row in conn.execute(
            "SELECT message_key, active FROM dead_letter_samples WHERE active = 1"
        )
    }

    for ordinal, record in enumerate(records, 1):
        value = record["value"]
        key = None
        if isinstance(value, dict):
            candidate_key = value.get("message_key")
            if isinstance(candidate_key, str) and candidate_key.strip():
                key = candidate_key.strip()
        if key is None:
            key = f"__poison__/samples/{record['reference']}"

        existing = conn.execute(
            "SELECT * FROM dead_letter_samples WHERE message_key = ?", (key,)
        ).fetchone()
        errors = []
        if record["error"]:
            errors.append(record["error"])
        if not isinstance(value, dict):
            errors.append("样本不是 JSON 对象")
        partition_value = None
        severity = None
        event_time = None
        payload_ok = 0
        payload_json = None
        if isinstance(value, dict):
            try:
                partition_value = str(partition_key(value.get("partition")))
            except ValueError as exc:
                errors.append(str(exc))
            try:
                severity = as_nonempty_string(value.get("severity"), "severity")
            except ValueError as exc:
                errors.append(str(exc))
            try:
                event_time = canonical_timestamp(value.get("event_time"))
            except ValueError as exc:
                errors.append(f"event_time：{exc}")
            payload_ok, payload_json, payload_error = _payload_state(value)
            if payload_error:
                errors.append(payload_error)
        else:
            errors.append("无法读取 partition、severity 和 event_time")

        status = "invalid" if errors else "valid"
        error_text = "；".join(unique_preserving_order(errors)) if errors else None
        if status == "valid":
            valid_keys.add(key)

        new_values = (
            partition_value,
            severity,
            event_time,
            payload_json,
            status,
            error_text,
            record["reference"],
            1,
        )
        if existing is None:
            conn.execute(
                """
                INSERT INTO dead_letter_samples(
                    message_key, partition_value, severity, event_time, payload_json,
                    sample_status, sample_error, source_ref, active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (key,) + new_values + (at,),
            )
            impacted.add(key)
        else:
            old_values = (
                existing["partition_value"],
                existing["severity"],
                existing["event_time"],
                existing["payload_json"],
                existing["sample_status"],
                existing["sample_error"],
                existing["source_ref"],
                existing["active"],
            )
            if old_values != new_values:
                conn.execute(
                    """
                    UPDATE dead_letter_samples
                    SET partition_value = ?, severity = ?, event_time = ?,
                        payload_json = ?, sample_status = ?, sample_error = ?,
                        source_ref = ?, active = ?, updated_at = ?
                    WHERE message_key = ?
                    """,
                    new_values + (at, key),
                )
                impacted.add(key)
        seen.add(key)
        _ = ordinal

    for key in old_active:
        if key not in seen:
            conn.execute(
                """
                UPDATE dead_letter_samples
                SET active = 0, updated_at = ?
                WHERE message_key = ?
                """,
                (at, key),
            )
            impacted.add(key)
    return impacted, valid_keys


def _record_sample_key(value):
    if isinstance(value, dict):
        key = value.get("message_key")
        if isinstance(key, str) and key.strip():
            return key.strip()
    return None


def _upsert_evidence(conn, values, at):
    evidence_id = values["evidence_id"]
    existing = conn.execute(
        "SELECT * FROM evidence WHERE evidence_id = ?", (evidence_id,)
    ).fetchone()
    comparison_fields = (
        "message_key",
        "source",
        "source_ref",
        "failure_id",
        "partition_value",
        "severity",
        "event_time",
        "failed_at",
        "failure_code",
        "retry_count",
        "original_offset",
        "raw_json",
        "payload_json",
        "is_poison",
        "active",
    )
    if existing is None:
        conn.execute(
            """
            INSERT INTO evidence(
                evidence_id, message_key, source, source_ref, failure_id,
                partition_value, severity, event_time, failed_at, failure_code,
                retry_count, original_offset, classification,
                classification_reason, candidate, review_required, raw_json,
                payload_json, is_poison, active, entry_id, added_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence_id,
                values["message_key"],
                values["source"],
                values.get("source_ref"),
                values.get("failure_id"),
                values.get("partition_value"),
                values.get("severity"),
                values.get("event_time"),
                values.get("failed_at"),
                values.get("failure_code"),
                values.get("retry_count", 0),
                values.get("original_offset", 0),
                values.get("classification"),
                values.get("classification_reason"),
                values.get("candidate", 0),
                values.get("review_required", 0),
                values.get("raw_json"),
                values.get("payload_json"),
                values.get("is_poison", 0),
                values.get("active", 1),
                None,
                at,
                at,
            ),
        )
        return True, values["message_key"]

    changed = any(existing[field] != values.get(field) for field in comparison_fields)
    if changed:
        conn.execute(
            """
            UPDATE evidence
            SET message_key = ?, source = ?, source_ref = ?, failure_id = ?,
                partition_value = ?, severity = ?, event_time = ?, failed_at = ?,
                failure_code = ?, retry_count = ?, original_offset = ?,
                raw_json = ?, payload_json = ?, is_poison = ?, active = ?,
                updated_at = ?
            WHERE evidence_id = ?
            """,
            (
                values["message_key"],
                values["source"],
                values.get("source_ref"),
                values.get("failure_id"),
                values.get("partition_value"),
                values.get("severity"),
                values.get("event_time"),
                values.get("failed_at"),
                values.get("failure_code"),
                values.get("retry_count", 0),
                values.get("original_offset", 0),
                values.get("raw_json"),
                values.get("payload_json"),
                values.get("is_poison", 0),
                values.get("active", 1),
                at,
                evidence_id,
            ),
        )
    old_key = existing["message_key"]
    return changed, old_key


def ingest_failures(conn, path, at, samples):
    records = read_records(path)
    impacted = set()
    seen_evidence = set()
    old_failure_rows = {
        row["evidence_id"]: row["message_key"]
        for row in conn.execute(
            "SELECT evidence_id, message_key FROM evidence "
            "WHERE source = 'failure' AND active = 1"
        )
    }

    for index, record in enumerate(records, 1):
        value = record["value"]
        key = _record_sample_key(value)
        errors = []
        if record["error"]:
            errors.append(record["error"])
        if not isinstance(value, dict):
            errors.append("消费失败记录不是 JSON 对象")
            value = {}
        if key is None:
            key = f"__poison__/failures/{record['reference']}"
            errors.append("缺少 message_key")

        failure_id = value.get("failure_id")
        if not isinstance(failure_id, str) or not failure_id.strip():
            failure_id = None
            evidence_id = f"failure:{record['reference']}"
        else:
            failure_id = failure_id.strip()
            evidence_id = f"failure:{failure_id}"

        partition_value = None
        try:
            partition_value = str(partition_key(value.get("partition")))
        except ValueError as exc:
            errors.append(str(exc))
        severity = None
        try:
            severity = as_nonempty_string(value.get("severity"), "severity")
        except ValueError as exc:
            errors.append(str(exc))
        event_time = None
        try:
            event_time = canonical_timestamp(value.get("event_time"))
        except ValueError as exc:
            errors.append(f"event_time：{exc}")
        failed_at = None
        try:
            failed_at = canonical_timestamp(value.get("failed_at"))
        except ValueError as exc:
            errors.append(f"failed_at：{exc}")
        failure_code = value.get("failure_code")
        if not isinstance(failure_code, str) or not failure_code.strip():
            errors.append("failure_code 必须是非空字符串")
            failure_code = "INVALID_FAILURE_RECORD"
        else:
            failure_code = failure_code.strip()
        try:
            retry_count = as_integer(value.get("retry_count"), "retry_count", 0)
        except ValueError as exc:
            errors.append(str(exc))
            retry_count = 0
        try:
            original_offset = as_integer(
                value.get("original_offset", index), "original_offset", 0
            )
        except ValueError as exc:
            errors.append(str(exc))
            original_offset = index

        sample = samples.get(key)
        if sample is None:
            errors.append("缺少对应的死信样本")
        elif sample["sample_status"] != "valid":
            errors.append(f"死信样本不可用：{sample['sample_error'] or '格式错误'}")
        else:
            if partition_value != sample["partition_value"]:
                errors.append("失败记录 partition 与死信样本不一致")
            if severity != sample["severity"]:
                errors.append("失败记录 severity 与死信样本不一致")

        error_text = "；".join(unique_preserving_order(errors))
        values = {
            "evidence_id": evidence_id,
            "message_key": key,
            "source": "failure",
            "source_ref": record["reference"],
            "failure_id": failure_id,
            "partition_value": partition_value,
            "severity": severity,
            "event_time": event_time,
            "failed_at": failed_at,
            "failure_code": failure_code,
            "retry_count": retry_count,
            "original_offset": original_offset,
            "classification": "format" if errors else None,
            "classification_reason": error_text if errors else None,
            "candidate": 0,
            "review_required": 1 if errors else 0,
            "raw_json": record["raw"],
            "payload_json": sample["payload_json"] if sample else None,
            "is_poison": 1 if errors else 0,
            "active": 1,
        }
        changed, old_key = _upsert_evidence(conn, values, at)
        if changed:
            impacted.add(old_key)
            impacted.add(key)
        seen_evidence.add(evidence_id)

    for evidence_id, key in old_failure_rows.items():
        if evidence_id not in seen_evidence:
            conn.execute(
                """
                UPDATE evidence
                SET active = 0, updated_at = ?
                WHERE evidence_id = ?
                """,
                (at, evidence_id),
            )
            impacted.add(key)
    return impacted


def reconcile_sample_evidence(conn, at):
    """Create correction-only evidence for unusable/incomplete samples."""
    impacted = set()
    samples = {
        row["message_key"]: row
        for row in conn.execute("SELECT * FROM dead_letter_samples WHERE active = 1")
    }
    for key, sample in samples.items():
        poison_id = f"sample:{key}"
        orphan_id = f"orphan:{key}"
        failure_count = conn.execute(
            """
            SELECT COUNT(*) AS n FROM evidence
            WHERE message_key = ? AND source = 'failure' AND active = 1
            """,
            (key,),
        ).fetchone()["n"]

        if sample["sample_status"] != "valid":
            desired_id = poison_id
            values = {
                "evidence_id": poison_id,
                "message_key": key,
                "source": "sample",
                "source_ref": sample["source_ref"],
                "failure_id": None,
                "partition_value": sample["partition_value"],
                "severity": sample["severity"],
                "event_time": sample["event_time"],
                "failed_at": sample["event_time"],
                "failure_code": "POISON_SAMPLE",
                "retry_count": 0,
                "original_offset": 0,
                "classification": "format",
                "classification_reason": (
                    f"毒消息/样本格式错误：{sample['sample_error'] or '无法读取'}"
                ),
                "candidate": 0,
                "review_required": 1,
                "raw_json": sample["payload_json"],
                "payload_json": sample["payload_json"],
                "is_poison": 1,
                "active": 1,
            }
            changed, _ = _upsert_evidence(conn, values, at)
            if changed:
                impacted.add(key)
            conn.execute(
                "UPDATE evidence SET active = 0, updated_at = ? WHERE evidence_id = ?",
                (at, orphan_id),
            )
        elif failure_count == 0:
            desired_id = orphan_id
            values = {
                "evidence_id": orphan_id,
                "message_key": key,
                "source": "sample",
                "source_ref": sample["source_ref"],
                "failure_id": None,
                "partition_value": sample["partition_value"],
                "severity": sample["severity"],
                "event_time": sample["event_time"],
                "failed_at": sample["event_time"],
                "failure_code": "MISSING_FAILURE_EVIDENCE",
                "retry_count": 0,
                "original_offset": 0,
                "classification": "format",
                "classification_reason": "死信样本缺少消费失败证据，进入修正清单",
                "candidate": 0,
                "review_required": 1,
                "raw_json": sample["payload_json"],
                "payload_json": sample["payload_json"],
                "is_poison": 1,
                "active": 1,
            }
            changed, _ = _upsert_evidence(conn, values, at)
            if changed:
                impacted.add(key)
            conn.execute(
                "UPDATE evidence SET active = 0, updated_at = ? WHERE evidence_id = ?",
                (at, poison_id),
            )
        else:
            for evidence_id in (poison_id, orphan_id):
                row = conn.execute(
                    "SELECT active FROM evidence WHERE evidence_id = ?", (evidence_id,)
                ).fetchone()
                if row is not None and row["active"]:
                    conn.execute(
                        """
                        UPDATE evidence
                        SET active = 0, updated_at = ?
                        WHERE evidence_id = ?
                        """,
                        (at, evidence_id),
                    )
                    impacted.add(key)
            desired_id = None
        _ = desired_id
    active_keys = set(samples)
    for row in conn.execute(
        """
        SELECT evidence_id, message_key FROM evidence
        WHERE source = 'sample' AND active = 1
        """
    ):
        if row["message_key"] not in active_keys:
            conn.execute(
                "UPDATE evidence SET active = 0, updated_at = ? WHERE evidence_id = ?",
                (at, row["evidence_id"]),
            )
            impacted.add(row["message_key"])
    return impacted


def classify_evidence(row, rules, sample):
    if row["is_poison"]:
        return {
            "classification": "format",
            "classification_reason": row["classification_reason"]
            or "毒消息/记录校验失败，已隔离",
            "candidate": 0,
            "review_required": 1,
        }
    if sample is None:
        return {
            "classification": "format",
            "classification_reason": "缺少死信样本，无法重放",
            "candidate": 0,
            "review_required": 1,
        }
    if sample["sample_status"] != "valid":
        return {
            "classification": "format",
            "classification_reason": f"死信样本不可用：{sample['sample_error']}",
            "candidate": 0,
            "review_required": 1,
        }
    if row["severity"] not in rules["severity_priority"]:
        return {
            "classification": "format",
            "classification_reason": f"安全等级 {row['severity']} 未在规则中配置",
            "candidate": 0,
            "review_required": 1,
        }

    code_policy = rules["failure_codes"].get(row["failure_code"])
    if code_policy is None:
        return {
            "classification": "format",
            "classification_reason": f"未知失败码 {row['failure_code']}，按毒消息隔离",
            "candidate": 0,
            "review_required": 1,
        }

    category = code_policy["category"]
    reasons = [code_policy["reason"]]
    review_required = 0
    candidate = category in ("temporary", "business_rejected")

    retry_policy = rules["retry_policy"]
    if row["retry_count"] > retry_policy["max_retries"]:
        exhausted_category = retry_policy["exhausted_category"]
        reasons.append(
            f"重试次数 {row['retry_count']} 超过上限 "
            f"{retry_policy['max_retries']}"
        )
        if exhausted_category != category:
            category = exhausted_category
            candidate = category in ("temporary", "business_rejected")
        if category == "temporary":
            review_required = 1
        if not retry_policy["exhausted_still_replayable"]:
            candidate = False
            reasons.append("规则规定重试耗尽后不再自动重放")

    if category == "business_rejected":
        allowed = (
            row["failure_code"] in rules["business_rejection"]["allowed_codes"]
            or bool(code_policy.get("replay_allowed", False))
        )
        if allowed:
            candidate = True
            review_required = 1
            reasons.append("审批规则允许在人工审批后重放")
        else:
            candidate = False
            reasons.append("审批规则未允许重放")
    elif category == "format":
        candidate = False
        review_required = 1
    elif category == "temporary" and candidate:
        reasons.append("具备自动重放条件")

    if row["source"] == "correction":
        reasons.insert(0, "人工修正证据")
    elif row["source"] == "supplement":
        reasons.insert(0, "人工补充证据")

    return {
        "classification": category,
        "classification_reason": "；".join(unique_preserving_order(reasons)),
        "candidate": 1 if candidate else 0,
        "review_required": 1 if review_required else 0,
    }


def fetch_samples(conn):
    return {
        row["message_key"]: row
        for row in conn.execute("SELECT * FROM dead_letter_samples")
    }


def rebuild_entries(conn, key, at, actor=None):
    evidence_rows = list(
        conn.execute(
            """
            SELECT * FROM evidence
            WHERE message_key = ? AND active = 1
            ORDER BY failed_at, original_offset, evidence_id
            """,
            (key,),
        )
    )
    groups = {}
    for row in evidence_rows:
        groups.setdefault(row["classification"], []).append(row)

    existing_entries = list(
        conn.execute(
            "SELECT * FROM dead_letter_entries WHERE message_key = ? ORDER BY id",
            (key,),
        )
    )
    by_type = {row["failure_type"]: row for row in existing_entries}
    unmatched = [row for row in existing_entries if row["failure_type"] not in groups]
    used_unmatched = set()
    kept_ids = set()

    for failure_type in sorted(groups):
        rows = groups[failure_type]
        failed_times = [row["failed_at"] for row in rows if row["failed_at"]]
        event_times = [row["event_time"] for row in rows if row["event_time"]]
        first_failed = min(failed_times or event_times or [None])
        last_failed = max(failed_times or event_times or [None])
        codes = sorted(
            {
                row["failure_code"]
                for row in rows
                if row["failure_code"] is not None
            }
        )
        reasons = unique_preserving_order(
            [
                row["classification_reason"]
                for row in rows
                if row["classification_reason"]
            ]
        )
        entry = by_type.get(failure_type)
        if entry is None and unmatched:
            for candidate in unmatched:
                if candidate["id"] not in used_unmatched:
                    entry = candidate
                    used_unmatched.add(candidate["id"])
                    break
        if entry is None:
            cursor = conn.execute(
                """
                INSERT INTO dead_letter_entries(
                    message_key, failure_type, first_failed_at, last_failed_at,
                    evidence_count, failure_codes_json, classification_reason,
                    ledger_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                """,
                (
                    key,
                    failure_type,
                    first_failed,
                    last_failed,
                    len(rows),
                    dumps(codes),
                    "；".join(reasons),
                    at,
                    at,
                ),
            )
            entry_id = cursor.lastrowid
            add_audit(
                conn,
                at,
                "classify",
                "entry",
                ledger_uid(entry_id),
                None,
                "open",
                actor,
                {"message_key": key, "failure_type": failure_type},
            )
        else:
            entry_id = entry["id"]
            changed = (
                entry["failure_type"] != failure_type
                or entry["first_failed_at"] != first_failed
                or entry["last_failed_at"] != last_failed
                or entry["evidence_count"] != len(rows)
                or entry["failure_codes_json"] != dumps(codes)
                or entry["classification_reason"] != "；".join(reasons)
                or entry["ledger_status"] == "superseded"
            )
            if changed:
                conn.execute(
                    """
                    UPDATE dead_letter_entries
                    SET failure_type = ?, first_failed_at = ?, last_failed_at = ?,
                        evidence_count = ?, failure_codes_json = ?,
                        classification_reason = ?, ledger_status = 'open',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        failure_type,
                        first_failed,
                        last_failed,
                        len(rows),
                        dumps(codes),
                        "；".join(reasons),
                        at,
                        entry_id,
                    ),
                )
                add_audit(
                    conn,
                    at,
                    "reclassify",
                    "entry",
                    ledger_uid(entry_id),
                    entry["ledger_status"],
                    "open",
                    actor,
                    {"failure_type": failure_type, "evidence_count": len(rows)},
                )
        kept_ids.add(entry_id)
        conn.execute(
            "UPDATE evidence SET entry_id = ?, updated_at = ? WHERE message_key = ? "
            "AND active = 1 AND classification = ?",
            (entry_id, at, key, failure_type),
        )
        add_audit(
            conn,
            at,
            "collect",
            "entry",
            ledger_uid(entry_id),
            None,
            "classified",
            actor,
            {
                "message_key": key,
                "failure_type": failure_type,
                "evidence_ids": [row["evidence_id"] for row in rows],
                "first_failed_at": first_failed,
                "last_failed_at": last_failed,
            },
        )

    for entry in existing_entries:
        if entry["id"] in kept_ids:
            continue
        if entry["ledger_status"] != "superseded":
            conn.execute(
                """
                UPDATE dead_letter_entries
                SET ledger_status = 'superseded', updated_at = ?
                WHERE id = ?
                """,
                (at, entry["id"]),
            )
            add_audit(
                conn,
                at,
                "supersede",
                "entry",
                ledger_uid(entry["id"]),
                entry["ledger_status"],
                "superseded",
                actor,
                {"message_key": key},
            )
    return groups


def reclassify_key(conn, key, rules, at, actor=None):
    samples = fetch_samples(conn)
    sample = samples.get(key)
    evidence_rows = list(
        conn.execute(
            """
            SELECT * FROM evidence
            WHERE message_key = ? AND active = 1
            ORDER BY evidence_id
            """,
            (key,),
        )
    )
    for row in evidence_rows:
        result = classify_evidence(row, rules, sample)
        if (
            row["classification"] != result["classification"]
            or row["classification_reason"] != result["classification_reason"]
            or row["candidate"] != result["candidate"]
            or row["review_required"] != result["review_required"]
        ):
            conn.execute(
                """
                UPDATE evidence
                SET classification = ?, classification_reason = ?,
                    candidate = ?, review_required = ?, updated_at = ?
                WHERE evidence_id = ?
                """,
                (
                    result["classification"],
                    result["classification_reason"],
                    result["candidate"],
                    result["review_required"],
                    at,
                    row["evidence_id"],
                ),
            )
    return rebuild_entries(conn, key, at, actor)


# ---------------------------------------------------------------------------
# Deduplication and incremental batch construction
# ---------------------------------------------------------------------------


def _item_natural_key(row):
    return (row["message_key"], row["window_start"])


def _material_item_values(row):
    return (
        row["partition_value"],
        row["severity"],
        row["severity_rank"],
        row["event_time"],
        row["first_failed_at"],
        row["latest_failed_at"],
        row["latest_evidence_id"],
        row["order_offset"],
        row["reference_chain_json"],
        row["reason_category"],
        row["reason_text"],
        row["business_rejection_json"],
    )


def rebuild_replay_items(conn, key, rules, at, actor=None):
    old_items = list(
        conn.execute("SELECT * FROM replay_items WHERE message_key = ?", (key,))
    )
    affected_batch_ids = {
        row["batch_id"] for row in old_items if row["batch_id"] is not None
    }

    candidates = list(
        conn.execute(
            """
            SELECT e.*
            FROM evidence e
            LEFT JOIN evidence_exclusions x ON x.evidence_id = e.evidence_id
            WHERE e.message_key = ? AND e.active = 1 AND e.candidate = 1
              AND x.evidence_id IS NULL
              AND e.event_time IS NOT NULL AND e.failed_at IS NOT NULL
            ORDER BY e.event_time, e.original_offset, e.failed_at, e.evidence_id
            """,
            (key,),
        )
    )
    candidates.sort(
        key=lambda row: (
            timestamp_epoch(row["event_time"]),
            row["original_offset"],
            timestamp_epoch(row["failed_at"]),
            row["evidence_id"],
        )
    )

    window_seconds = rules["business_time_window_seconds"]
    window_microseconds = window_seconds * 1_000_000
    incidents = []
    current = []
    window_start_epoch = None
    for row in candidates:
        event_epoch = timestamp_epoch(row["event_time"])
        if (
            window_start_epoch is None
            or event_epoch - window_start_epoch > window_microseconds
        ):
            if current:
                incidents.append(current)
            current = [row]
            window_start_epoch = event_epoch
        else:
            current.append(row)
    if current:
        incidents.append(current)

    desired = {}
    for incident in incidents:
        incident_sorted = sorted(
            incident,
            key=lambda row: (
                timestamp_epoch(row["failed_at"]),
                row["original_offset"],
                row["evidence_id"],
            ),
        )
        latest = incident_sorted[-1]
        event_epochs = [timestamp_epoch(row["event_time"]) for row in incident]
        start_epoch = min(event_epochs)
        end_epoch = max(event_epochs)
        window_start = format_timestamp(start_epoch)
        window_end = format_timestamp(end_epoch + window_microseconds)
        severities = [row["severity"] for row in incident]
        severity = max(
            severities,
            key=lambda value: (rules["severity_priority"].get(value, -1), value),
        )
        reason_categories = unique_preserving_order(
            [row["classification"] for row in incident_sorted]
        )
        primary_category = latest["classification"]
        reasons = unique_preserving_order(
            [
                row["classification_reason"]
                for row in incident_sorted
                if row["classification_reason"]
            ]
        )
        business_rejections = [
            {
                "evidence_id": row["evidence_id"],
                "failure_code": row["failure_code"],
                "reason": row["classification_reason"],
            }
            for row in incident_sorted
            if row["classification"] == "business_rejected"
        ]
        chain = [
            {
                "evidence_id": row["evidence_id"],
                "ledger_id": (
                    ledger_uid(row["entry_id"]) if row["entry_id"] is not None else None
                ),
                "failure_id": row["failure_id"],
                "source_ref": row["source_ref"],
                "failure_code": row["failure_code"],
                "retry_count": row["retry_count"],
                "event_time": row["event_time"],
                "failed_at": row["failed_at"],
                "original_offset": row["original_offset"],
                "classification": row["classification"],
                "classification_reason": row["classification_reason"],
                "is_latest": row["evidence_id"] == latest["evidence_id"],
            }
            for row in incident_sorted
        ]
        desired[(key, window_start)] = {
            "message_key": key,
            "primary_entry_id": latest["entry_id"],
            "window_start": window_start,
            "window_end": window_end,
            "partition_value": latest["partition_value"],
            "severity": severity,
            "severity_rank": rules["severity_priority"].get(severity, -1),
            "event_time": format_timestamp(start_epoch),
            "first_failed_at": min(
                (row["failed_at"] for row in incident), key=timestamp_epoch
            ),
            "latest_failed_at": latest["failed_at"],
            "latest_evidence_id": latest["evidence_id"],
            "order_offset": latest["original_offset"],
            "reference_chain_json": dumps(chain),
            "reason_category": primary_category,
            "reason_text": "；".join(reasons),
            "business_rejection_json": dumps(business_rejections),
            "reason_categories": reason_categories,
        }

    existing_by_key = {_item_natural_key(row): row for row in old_items}
    unmatched = [
        row for row in sorted(old_items, key=lambda value: value["id"])
        if _item_natural_key(row) not in desired
    ]
    used_existing = set()
    active_ids = set()

    for natural_key in sorted(desired, key=lambda value: (value[1], value[0])):
        values = desired[natural_key]
        existing = existing_by_key.get(natural_key)
        if existing is None and unmatched:
            for candidate in unmatched:
                if candidate["id"] not in used_existing:
                    existing = candidate
                    used_existing.add(candidate["id"])
                    break
        if existing is None:
            cursor = conn.execute(
                """
                INSERT INTO replay_items(
                    message_key, primary_entry_id, window_start, window_end,
                    partition_value, severity, severity_rank, event_time,
                    first_failed_at, latest_failed_at, latest_evidence_id,
                    order_offset, reference_chain_json, reason_category,
                    reason_text, business_rejection_json, status, batch_id,
                    position, partition_position, revision, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          'pending', NULL, NULL, NULL, 0, ?, ?)
                """,
                (
                    values["message_key"],
                    values["primary_entry_id"],
                    values["window_start"],
                    values["window_end"],
                    values["partition_value"],
                    values["severity"],
                    values["severity_rank"],
                    values["event_time"],
                    values["first_failed_at"],
                    values["latest_failed_at"],
                    values["latest_evidence_id"],
                    values["order_offset"],
                    values["reference_chain_json"],
                    values["reason_category"],
                    values["reason_text"],
                    values["business_rejection_json"],
                    at,
                    at,
                ),
            )
            item_id = cursor.lastrowid
            add_audit(
                conn,
                at,
                "deduplicate",
                "replay_item",
                item_uid(item_id),
                None,
                "pending",
                actor,
                {
                    "message_key": key,
                    "window_start": values["window_start"],
                    "reference_chain": json.loads(values["reference_chain_json"]),
                },
            )
        else:
            item_id = existing["id"]
            old_material = _material_item_values(existing)
            new_material = (
                values["partition_value"],
                values["severity"],
                values["severity_rank"],
                values["event_time"],
                values["first_failed_at"],
                values["latest_failed_at"],
                values["latest_evidence_id"],
                values["order_offset"],
                values["reference_chain_json"],
                values["reason_category"],
                values["reason_text"],
                values["business_rejection_json"],
            )
            material_changed = old_material != new_material
            new_status = existing["status"]
            if new_status in ("superseded", "rejected"):
                new_status = "pending"
            if material_changed and new_status == "approved":
                new_status = "pending"
            conn.execute(
                """
                UPDATE replay_items
                SET message_key = ?, primary_entry_id = ?, window_start = ?,
                    window_end = ?, partition_value = ?, severity = ?,
                    severity_rank = ?, event_time = ?, first_failed_at = ?,
                    latest_failed_at = ?, latest_evidence_id = ?,
                    order_offset = ?, reference_chain_json = ?,
                    reason_category = ?, reason_text = ?,
                    business_rejection_json = ?, status = ?,
                    revision = revision + ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    values["message_key"],
                    values["primary_entry_id"],
                    values["window_start"],
                    values["window_end"],
                    values["partition_value"],
                    values["severity"],
                    values["severity_rank"],
                    values["event_time"],
                    values["first_failed_at"],
                    values["latest_failed_at"],
                    values["latest_evidence_id"],
                    values["order_offset"],
                    values["reference_chain_json"],
                    values["reason_category"],
                    values["reason_text"],
                    values["business_rejection_json"],
                    new_status,
                    1 if material_changed else 0,
                    at,
                    item_id,
                ),
            )
            if material_changed:
                add_audit(
                    conn,
                    at,
                    "deduplicate_update",
                    "replay_item",
                    item_uid(item_id),
                    existing["status"],
                    new_status,
                    actor,
                    {
                        "message_key": key,
                        "window_start": values["window_start"],
                        "latest_evidence_id": values["latest_evidence_id"],
                    },
                )
        active_ids.add(item_id)

    for item in old_items:
        if item["id"] not in active_ids and item["status"] != "superseded":
            conn.execute(
                """
                UPDATE replay_items
                SET status = 'superseded', batch_id = NULL, position = NULL,
                    partition_position = NULL, updated_at = ?
                WHERE id = ?
                """,
                (at, item["id"]),
            )
            add_audit(
                conn,
                at,
                "supersede",
                "replay_item",
                item_uid(item["id"]),
                item["status"],
                "superseded",
                actor,
                {"message_key": key},
            )
    return affected_batch_ids, len(incidents)


def ensure_batch(conn, severity, rank, at):
    row = conn.execute(
        "SELECT * FROM batches WHERE batch_key = ?", (f"severity:{severity}",)
    ).fetchone()
    if row is not None:
        return row["id"]
    cursor = conn.execute(
        """
        INSERT INTO batches(
            batch_key, severity, severity_rank, status, revision,
            created_at, updated_at
        ) VALUES (?, ?, ?, 'pending', 0, ?, ?)
        """,
        (f"severity:{severity}", severity, rank, at, at),
    )
    batch_id = cursor.lastrowid
    add_audit(
        conn,
        at,
        "batch_create",
        "batch",
        batch_uid(batch_id),
        None,
        "pending",
        None,
        {"severity": severity, "severity_rank": rank},
    )
    return batch_id


def _item_sort_value(row):
    chain = json.loads(row["reference_chain_json"])
    latest_offset = row["order_offset"]
    failure_codes = "|".join(
        sorted({entry["failure_code"] for entry in chain if entry["failure_code"]})
    )
    return (
        timestamp_epoch(row["event_time"]),
        latest_offset,
        failure_codes,
        row["id"],
    )


def _merge_partition_lanes(items):
    lanes = {}
    for item in items:
        lanes.setdefault(str(item["partition_value"]), []).append(item)
    for lane in lanes.values():
        lane.sort(key=_item_sort_value)
    lane_names = sorted(lanes, key=partition_sort_key)
    lane_offsets = {name: 0 for name in lane_names}
    ordered = []
    while True:
        heads = []
        for name in lane_names:
            index = lane_offsets[name]
            if index < len(lanes[name]):
                head = lanes[name][index]
                heads.append(
                    (
                        timestamp_epoch(head["first_failed_at"]),
                        timestamp_epoch(head["event_time"]),
                        partition_sort_key(head["partition_value"]),
                        head["order_offset"],
                        head["id"],
                        name,
                    )
                )
        if not heads:
            break
        chosen_name = min(heads)[-1]
        ordered.append(lanes[chosen_name][lane_offsets[chosen_name]])
        lane_offsets[chosen_name] += 1
    return ordered, lane_names


def rebuild_batch(conn, batch_id, at, actor=None, reopen=False):
    batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        return
    items = list(
        conn.execute(
            """
            SELECT * FROM replay_items
            WHERE batch_id = ? AND status IN ('pending', 'approved')
            ORDER BY id
            """,
            (batch_id,),
        )
    )
    if not items:
        if batch["status"] in ("pending", "approved") and reopen:
            conn.execute(
                """
                UPDATE batches
                SET status = 'empty', revision = revision + 1, updated_at = ?
                WHERE id = ?
                """,
                (at, batch_id),
            )
            add_audit(
                conn,
                at,
                "approval_sort",
                "batch",
                batch_uid(batch_id),
                batch["status"],
                "empty",
                actor,
                {"ordered_items": [], "reason": "no active replay items remain"},
            )
        return

    ordered, lane_names = _merge_partition_lanes(items)
    conn.execute("DELETE FROM batch_items WHERE batch_id = ?", (batch_id,))
    partition_positions = {name: 0 for name in lane_names}
    for position, item in enumerate(ordered, 1):
        partition_name = str(item["partition_value"])
        partition_positions[partition_name] += 1
        partition_position = partition_positions[partition_name]
        conn.execute(
            """
            INSERT INTO batch_items(
                batch_id, replay_item_id, position, partition_position
            ) VALUES (?, ?, ?, ?)
            """,
            (batch_id, item["id"], position, partition_position),
        )
        conn.execute(
            """
            UPDATE replay_items
            SET position = ?, partition_position = ?, updated_at = ?
            WHERE id = ?
            """,
            (position, partition_position, at, item["id"]),
        )

    previous_status = batch["status"]
    previous_revision = batch["revision"]
    new_status = previous_status
    if previous_status in ("rejected", "empty") and reopen:
        new_status = "pending"
    elif previous_status == "approved":
        conn.execute(
            """
            UPDATE batches
            SET status = 'pending', approved_at = NULL, decided_by = NULL,
                decision_reason = '计划内容变化，需重新审批', revision = revision + 1,
                updated_at = ?
            WHERE id = ?
            """,
            (at, batch_id),
        )
        add_audit(
            conn,
            at,
            "reopen_for_approval",
            "batch",
            batch_uid(batch_id),
            previous_status,
            "pending",
            actor,
            {"reason": "affected batch was recalculated"},
        )
    else:
        conn.execute(
            """
            UPDATE batches
            SET status = ?, revision = revision + 1, updated_at = ?
            WHERE id = ?
            """,
            (new_status, at, batch_id),
        )
    updated = conn.execute(
        "SELECT revision FROM batches WHERE id = ?", (batch_id,)
    ).fetchone()
    if updated["revision"] != previous_revision:
        add_audit(
            conn,
            at,
            "approval_sort",
            "batch",
            batch_uid(batch_id),
            previous_status,
            new_status,
            actor,
            {
                "ordered_items": [item_uid(item["id"]) for item in ordered],
                "partition_lanes": lane_names,
            },
        )


def update_entry_statuses(conn, keys, at, actor=None):
    for key in sorted(keys):
        entries = list(
            conn.execute(
                """
                SELECT * FROM dead_letter_entries
                WHERE message_key = ? AND ledger_status != 'superseded'
                """,
                (key,),
            )
        )
        for entry in entries:
            items = list(
                conn.execute(
                    """
                    SELECT * FROM replay_items
                    WHERE primary_entry_id = ? AND status != 'superseded'
                    """,
                    (entry["id"],),
                )
            )
            excluded_count = conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM evidence e
                JOIN evidence_exclusions x ON x.evidence_id = e.evidence_id
                WHERE e.entry_id = ?
                """,
                (entry["id"],),
            ).fetchone()["n"]
            if entry["failure_type"] == "format":
                new_status = "correction_required"
            elif any(item["status"] == "pending" for item in items):
                new_status = "candidate_pending"
            elif items and all(item["status"] == "approved" for item in items):
                new_status = "approved"
            elif items and any(item["status"] == "rejected" for item in items):
                new_status = "rejected"
            elif excluded_count:
                new_status = "rejected"
            elif entry["failure_type"] == "business_rejected":
                new_status = "business_blocked"
            else:
                new_status = "blocked"
            if entry["ledger_status"] != new_status:
                conn.execute(
                    """
                    UPDATE dead_letter_entries
                    SET ledger_status = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_status, at, entry["id"]),
                )
                add_audit(
                    conn,
                    at,
                    "ledger_status",
                    "entry",
                    ledger_uid(entry["id"]),
                    entry["ledger_status"],
                    new_status,
                    actor,
                    {"message_key": key},
                )


def recalculate_keys(conn, keys, rules, at, actor=None):
    affected_batches = set()
    for key in sorted(keys):
        reclassify_key(conn, key, rules, at, actor)
        old_batch_ids, _ = rebuild_replay_items(conn, key, rules, at, actor)
        affected_batches.update(old_batch_ids)

    candidate_rows = list(
        conn.execute(
            """
            SELECT * FROM replay_items
            WHERE status IN ('pending', 'approved')
            ORDER BY message_key, window_start
            """
        )
    )
    batch_by_severity = {}
    for severity in sorted(
        {row["severity"] for row in candidate_rows},
        key=lambda value: (rules["severity_priority"].get(value, -1), value),
        reverse=True,
    ):
        rank = rules["severity_priority"].get(severity, -1)
        batch_by_severity[severity] = ensure_batch(conn, severity, rank, at)

    for row in candidate_rows:
        new_batch_id = batch_by_severity[row["severity"]]
        if row["batch_id"] != new_batch_id:
            if row["batch_id"] is not None:
                affected_batches.add(row["batch_id"])
            conn.execute(
                "UPDATE replay_items SET batch_id = ?, updated_at = ? WHERE id = ?",
                (new_batch_id, at, row["id"]),
            )
            affected_batches.add(new_batch_id)
    for batch_id in sorted(affected_batches):
        rebuild_batch(conn, batch_id, at, actor, reopen=True)
    update_entry_statuses(conn, keys, at, actor)


# ---------------------------------------------------------------------------
# Manual evidence operations
# ---------------------------------------------------------------------------


def read_manual_evidence(path, key, source, default_code=None):
    records = read_records(path)
    result = []
    for index, record in enumerate(records, 1):
        value = record["value"]
        errors = []
        if record["error"]:
            errors.append(record["error"])
        if not isinstance(value, dict):
            errors.append("人工证据不是 JSON 对象")
            value = {}
        record_key = value.get("message_key", key)
        if not isinstance(record_key, str) or not record_key.strip():
            errors.append("message_key 必须是非空字符串")
            record_key = key
        elif record_key.strip() != key:
            errors.append(f"证据消息键 {record_key} 与指定键 {key} 不一致")
            record_key = key

        partition_value = None
        try:
            partition_value = str(partition_key(value.get("partition")))
        except ValueError as exc:
            errors.append(str(exc))
        severity = None
        try:
            severity = as_nonempty_string(value.get("severity"), "severity")
        except ValueError as exc:
            errors.append(str(exc))
        event_time = None
        try:
            event_time = canonical_timestamp(value.get("event_time"))
        except ValueError as exc:
            errors.append(f"event_time：{exc}")
        failed_at = None
        try:
            failed_at = canonical_timestamp(value.get("failed_at"))
        except ValueError as exc:
            errors.append(f"failed_at：{exc}")
        failure_code = value.get("failure_code", default_code)
        if not isinstance(failure_code, str) or not failure_code.strip():
            errors.append("failure_code 必须是非空字符串")
            failure_code = "INVALID_MANUAL_EVIDENCE"
        else:
            failure_code = failure_code.strip()
        try:
            retry_count = as_integer(value.get("retry_count", 0), "retry_count", 0)
        except ValueError as exc:
            errors.append(str(exc))
            retry_count = 0
        try:
            original_offset = as_integer(
                value.get("original_offset", index), "original_offset", 0
            )
        except ValueError as exc:
            errors.append(str(exc))
            original_offset = index

        failure_id = value.get("failure_id")
        if not isinstance(failure_id, str) or not failure_id.strip():
            failure_id = None
            evidence_id = f"{source}:{record['reference']}"
        else:
            evidence_id = f"{source}:{failure_id.strip()}"
        error_text = "；".join(unique_preserving_order(errors))
        result.append(
            {
                "evidence_id": evidence_id,
                "message_key": record_key,
                "source": source,
                "source_ref": record["reference"],
                "failure_id": failure_id,
                "partition_value": partition_value,
                "severity": severity,
                "event_time": event_time,
                "failed_at": failed_at,
                "failure_code": failure_code,
                "retry_count": retry_count,
                "original_offset": original_offset,
                "classification": "format" if errors else None,
                "classification_reason": error_text if errors else None,
                "candidate": 0,
                "review_required": 1 if errors else 0,
                "raw_json": record["raw"],
                "payload_json": None,
                "is_poison": 1 if errors else 0,
                "active": 1,
            }
        )
    if not result:
        raise UserError(f"人工证据文件 {path} 中没有记录")
    return result


# ---------------------------------------------------------------------------
# Read models
# ---------------------------------------------------------------------------


def _entry_summary(row, item_count=0):
    return {
        "ledger_id": ledger_uid(row["id"]),
        "message_key": row["message_key"],
        "failure_type": row["failure_type"],
        "failure_type_label": CATEGORY_LABELS.get(row["failure_type"]),
        "first_failed_at": row["first_failed_at"],
        "last_failed_at": row["last_failed_at"],
        "evidence_count": row["evidence_count"],
        "failure_codes": json.loads(row["failure_codes_json"]),
        "classification_reason": row["classification_reason"],
        "ledger_status": row["ledger_status"],
        "dedup_incident_count": item_count,
    }


def _batch_summary(conn, batch):
    items = list(
        conn.execute(
            """
            SELECT ri.*, bi.position AS batch_position,
                   bi.partition_position AS batch_partition_position
            FROM batch_items bi
            JOIN replay_items ri ON ri.id = bi.replay_item_id
            WHERE bi.batch_id = ?
            ORDER BY bi.position
            """,
            (batch["id"],),
        )
    )
    approval_order = []
    for item in items:
        entry = conn.execute(
            "SELECT * FROM dead_letter_entries WHERE id = ?",
            (item["primary_entry_id"],),
        ).fetchone()
        chain = json.loads(item["reference_chain_json"])
        chain_ledger_ids = unique_preserving_order(
            [
                reference["ledger_id"]
                for reference in chain
                if reference.get("ledger_id")
            ]
        )
        approval_order.append(
            {
                "position": item["batch_position"],
                "partition_position": item["batch_partition_position"],
                "item_id": item_uid(item["id"]),
                "ledger_id": ledger_uid(item["primary_entry_id"]),
                "ledger_ids": chain_ledger_ids,
                "message_key": item["message_key"],
                "partition": item["partition_value"],
                "severity": item["severity"],
                "severity_rank": item["severity_rank"],
                "event_time": item["event_time"],
                "first_failed_at": item["first_failed_at"],
                "latest_failed_at": item["latest_failed_at"],
                "latest_evidence_id": item["latest_evidence_id"],
                "reason_category": item["reason_category"],
                "reason_category_label": CATEGORY_LABELS.get(
                    item["reason_category"]
                ),
                "reason": item["reason_text"],
                "business_rejection_basis": json.loads(
                    item["business_rejection_json"]
                ),
                "dedup_reference_chain": chain,
                "ledger_failure_type": entry["failure_type"] if entry else None,
                "item_state": item["status"],
                "item_revision": item["revision"],
            }
        )
    lanes = []
    seen = set()
    for item in items:
        partition = str(item["partition_value"])
        if partition not in seen:
            seen.add(partition)
            lanes.append(item["partition_value"])
    return {
        "batch_id": batch_uid(batch["id"]),
        "batch_key": batch["batch_key"],
        "severity": batch["severity"],
        "severity_rank": batch["severity_rank"],
        "status": batch["status"],
        "revision": batch["revision"],
        "item_count": len(items),
        "parallel_partitions": lanes,
        "decision": {
            "status": batch["status"],
            "approved_at": batch["approved_at"],
            "decided_by": batch["decided_by"],
            "reason": batch["decision_reason"],
        },
        "approval_order": approval_order,
    }


def build_report(conn, command, extra=None):
    entries = list(
        conn.execute(
            """
            SELECT * FROM dead_letter_entries
            WHERE ledger_status != 'superseded'
            ORDER BY id
            """
        )
    )
    entry_rows = []
    for entry in entries:
        item_count = conn.execute(
            """
            SELECT COUNT(*) AS n FROM replay_items
            WHERE primary_entry_id = ? AND status != 'superseded'
            """,
            (entry["id"],),
        ).fetchone()["n"]
        entry_rows.append(_entry_summary(entry, item_count))

    batches = list(
        conn.execute(
            """
            SELECT * FROM batches
            WHERE status != 'empty'
            ORDER BY severity_rank DESC, id
            """
        )
    )
    batch_rows = [_batch_summary(conn, batch) for batch in batches]

    by_type = {category: 0 for category in CATEGORY_LABELS}
    for row in entry_rows:
        by_type[row["failure_type"]] = by_type.get(row["failure_type"], 0) + 1

    correction_list = [
        {
            "ledger_id": row["ledger_id"],
            "message_key": row["message_key"],
            "failure_codes": row["failure_codes"],
            "reason": row["classification_reason"],
            "ledger_status": row["ledger_status"],
        }
        for row in entry_rows
        if row["failure_type"] == "format"
    ]
    business_list = [
        {
            "ledger_id": row["ledger_id"],
            "message_key": row["message_key"],
            "failure_codes": row["failure_codes"],
            "reason": row["classification_reason"],
            "ledger_status": row["ledger_status"],
        }
        for row in entry_rows
        if row["failure_type"] == "business_rejected"
    ]
    dedup_chains = []
    for batch in batch_rows:
        for item in batch["approval_order"]:
            dedup_chains.append(
                {
                    "message_key": item["message_key"],
                    "window_item_id": item["item_id"],
                    "ledger_id": item["ledger_id"],
                    "latest_evidence_id": item["latest_evidence_id"],
                    "reference_chain": item["dedup_reference_chain"],
                }
            )

    audit_rows = list(
        conn.execute(
            """
            SELECT * FROM audit_log ORDER BY id DESC LIMIT 30
            """
        )
    )
    audit = [
        {
            "id": row["id"],
            "at": row["occurred_at"],
            "action": row["action"],
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"],
            "from": row["from_state"],
            "to": row["to_state"],
            "actor": row["actor"],
            "details": json.loads(row["details_json"]),
        }
        for row in reversed(audit_rows)
    ]
    evidence_counts = {
        row["classification"] or "unknown": row["n"]
        for row in conn.execute(
            """
            SELECT classification, COUNT(*) AS n FROM evidence
            WHERE active = 1 GROUP BY classification
            """
        )
    }
    poison_count = conn.execute(
        "SELECT COUNT(*) AS n FROM evidence WHERE active = 1 AND is_poison = 1"
    ).fetchone()["n"]
    result = {
        "ok": True,
        "command": command,
        "ledger_summary": {
            "total_entries": len(entry_rows),
            "by_failure_type": by_type,
            "active_evidence_by_classification": evidence_counts,
            "poison_evidence_count": poison_count,
            "correction_list": correction_list,
            "business_rejection_list": business_list,
            "entries": entry_rows,
            "dedup_reference_chains": dedup_chains,
        },
        "batches": batch_rows,
        "audit_tail": audit,
    }
    if extra:
        result.update(extra)
    return result


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------


def parse_batch_identifier(value):
    text = value.strip().upper()
    if not text.startswith("B-"):
        raise UserError("批次编号应形如 B-0001")
    try:
        return int(text[2:], 10)
    except ValueError:
        raise UserError("批次编号应形如 B-0001") from None


def parse_item_identifier(value):
    text = value.strip().upper()
    if not text.startswith("RI-"):
        raise UserError("条目编号应形如 RI-000001")
    try:
        return int(text[3:], 10)
    except ValueError:
        raise UserError("条目编号应形如 RI-000001") from None


def command_plan(conn, samples_dir, rules_path, at_override, actor):
    if not samples_dir.is_dir():
        raise UserError(f"样本目录不存在：{samples_dir}")
    rules = load_rules(rules_path)
    dead_letters_path = find_input_file(
        samples_dir, ("dead_letters.jsonl", "dead_letters.ndjson", "dead_letters.json")
    )
    failures_path = find_input_file(
        samples_dir, ("failures.jsonl", "failures.ndjson", "failures.json")
    )
    at = operation_time(conn, at_override)

    begin(conn)
    try:
        impacted = set()
        rules_signature = json.dumps(
            {
                "window_seconds": rules["business_time_window_seconds"],
                "severity_priority": rules["severity_priority"],
                "failure_codes": rules["failure_codes"],
                "retry_policy": rules["retry_policy"],
                "business_rejection": {
                    "allowed_codes": sorted(
                        rules["business_rejection"]["allowed_codes"]
                    ),
                    "approval_required": rules["business_rejection"][
                        "approval_required"
                    ],
                },
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        previous_rules = conn.execute(
            "SELECT value FROM runtime_meta WHERE key = 'rules_signature'"
        ).fetchone()
        rules_changed = (
            previous_rules is None or previous_rules["value"] != rules_signature
        )
        sample_impacted, _ = ingest_samples(conn, dead_letters_path, at)
        impacted.update(sample_impacted)
        samples = fetch_samples(conn)
        failure_impacted = ingest_failures(conn, failures_path, at, samples)
        impacted.update(failure_impacted)
        impacted.update(reconcile_sample_evidence(conn, at))

        if rules_changed:
            impacted.update(
                row["message_key"]
                for row in conn.execute(
                    "SELECT DISTINCT message_key FROM evidence WHERE active = 1"
                )
            )
            conn.execute(
                """
                INSERT INTO runtime_meta(key, value, updated_at)
                VALUES ('rules_signature', ?, ?)
                ON CONFLICT(key) DO UPDATE
                SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (rules_signature, at),
            )
        recalculate_keys(conn, impacted, rules, at, actor)
        commit(conn)
    except Exception:
        rollback(conn)
        raise
    report = build_report(conn, "plan")
    report["processed"] = {
        "samples_file": str(dead_letters_path),
        "failures_file": str(failures_path),
        "affected_message_keys": sorted(impacted),
        "operation_time": at,
    }
    return report


def command_status(conn, rules_path):
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'batches'"
    ).fetchone():
        raise UserError("数据库中尚无重放计划，请先运行 plan")
    report = build_report(conn, "status")
    if rules_path.exists():
        try:
            rules = load_rules(rules_path)
            report["rules_fingerprint"] = {
                "window_seconds": rules["business_time_window_seconds"],
                "severity_priority": rules["severity_priority"],
                "failure_categories": {
                    code: policy["category"]
                    for code, policy in rules["failure_codes"].items()
                },
            }
        except UserError:
            pass
    return report


def command_approve(conn, batch_text, actor, at_override, reason):
    batch_id = parse_batch_identifier(batch_text)
    at = operation_time(conn, at_override)
    begin(conn)
    try:
        batch = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if batch is None:
            raise UserError(f"批次 {batch_text.upper()} 不存在")
        if batch["status"] != "pending":
            raise UserError(
                f"批次 {batch_text.upper()} 当前状态为 {batch['status']}，不能审批通过"
            )
        item_count = conn.execute(
            "SELECT COUNT(*) AS n FROM batch_items WHERE batch_id = ?", (batch_id,)
        ).fetchone()["n"]
        if item_count == 0:
            raise UserError(f"批次 {batch_text.upper()} 没有可审批条目")
        conn.execute(
            """
            UPDATE batches
            SET status = 'approved', approved_at = ?, decided_by = ?,
                decision_reason = ?, revision = revision + 1, updated_at = ?
            WHERE id = ?
            """,
            (at, actor, reason, at, batch_id),
        )
        conn.execute(
            "UPDATE replay_items SET status = 'approved', updated_at = ? "
            "WHERE batch_id = ? AND status = 'pending'",
            (at, batch_id),
        )
        keys = [
            row["message_key"]
            for row in conn.execute(
                """
                SELECT DISTINCT ri.message_key
                FROM replay_items ri JOIN batch_items bi ON bi.replay_item_id = ri.id
                WHERE bi.batch_id = ?
                """,
                (batch_id,),
            )
        ]
        update_entry_statuses(conn, keys, at, actor)
        add_audit(
            conn,
            at,
            "approve",
            "batch",
            batch_uid(batch_id),
            "pending",
            "approved",
            actor,
            {"reason": reason, "item_count": item_count},
        )
        commit(conn)
    except Exception:
        rollback(conn)
        raise
    report = build_report(conn, "approve")
    report["approval_conclusion"] = next(
        (
            batch
            for batch in report["batches"]
            if batch["batch_id"] == batch_uid(batch_id)
        ),
        None,
    )
    return report


def _exclude_item_chain(conn, item, reason, at):
    chain = json.loads(item["reference_chain_json"])
    for reference in chain:
        conn.execute(
            """
            INSERT INTO evidence_exclusions(evidence_id, reason, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(evidence_id) DO UPDATE SET reason = excluded.reason
            """,
            (reference["evidence_id"], reason, at),
        )


def command_reject(conn, batch_text, item_text, reason, actor, at_override, rules_path):
    if bool(batch_text) == bool(item_text):
        raise UserError("reject 必须且只能指定 --batch 或 --item")
    at = operation_time(conn, at_override)
    report_command = "reject"
    rules = load_rules(rules_path)
    begin(conn)
    try:
        if batch_text:
            batch_id = parse_batch_identifier(batch_text)
            batch = conn.execute(
                "SELECT * FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if batch is None:
                raise UserError(f"批次 {batch_text.upper()} 不存在")
            if batch["status"] != "pending":
                raise UserError(
                    f"批次 {batch_text.upper()} 当前状态为 {batch['status']}，不能驳回"
                )
            items = list(
                conn.execute(
                    "SELECT * FROM replay_items WHERE batch_id = ? "
                    "AND status IN ('pending', 'approved')",
                    (batch_id,),
                )
            )
            if not items:
                raise UserError(f"批次 {batch_text.upper()} 没有可驳回条目")
            for item in items:
                _exclude_item_chain(conn, item, reason, at)
                conn.execute(
                    """
                    UPDATE replay_items
                    SET status = 'rejected', updated_at = ?
                    WHERE id = ?
                    """,
                    (at, item["id"]),
                )
            conn.execute(
                """
                UPDATE batches
                SET status = 'rejected', approved_at = NULL, decided_by = ?,
                    decision_reason = ?, revision = revision + 1, updated_at = ?
                WHERE id = ?
                """,
                (actor, reason, at, batch_id),
            )
            keys = sorted({item["message_key"] for item in items})
            update_entry_statuses(conn, keys, at, actor)
            add_audit(
                conn,
                at,
                "reject",
                "batch",
                batch_uid(batch_id),
                "pending",
                "rejected",
                actor,
                {
                    "reason": reason,
                    "item_ids": [item_uid(item["id"]) for item in items],
                },
            )
        else:
            item_id = parse_item_identifier(item_text)
            item = conn.execute(
                "SELECT * FROM replay_items WHERE id = ?", (item_id,)
            ).fetchone()
            if item is None:
                raise UserError(f"重放条目 {item_text.upper()} 不存在")
            if item["status"] not in ("pending", "approved"):
                raise UserError(
                    f"重放条目 {item_text.upper()} 当前状态为 {item['status']}，不能驳回"
                )
            batch_id = item["batch_id"]
            _exclude_item_chain(conn, item, reason, at)
            conn.execute(
                """
                UPDATE replay_items
                SET status = 'rejected', updated_at = ?
                WHERE id = ?
                """,
                (at, item_id),
            )
            add_audit(
                conn,
                at,
                "reject_item",
                "replay_item",
                item_uid(item_id),
                item["status"],
                "rejected",
                actor,
                {"reason": reason, "batch_id": batch_uid(batch_id) if batch_id else None},
            )
            if batch_id is not None:
                conn.execute(
                    """
                    UPDATE batches
                    SET status = 'pending', approved_at = NULL,
                        decision_reason = '部分条目被驳回，批次需重新审批',
                        updated_at = ?
                    WHERE id = ? AND status IN ('pending', 'approved')
                    """,
                    (at, batch_id),
                )
            recalculate_keys(conn, {item["message_key"]}, rules, at, actor)
        commit(conn)
    except Exception:
        try:
            rollback(conn)
        except sqlite3.Error:
            pass
        raise
    report = build_report(conn, report_command)
    report["rejection"] = {
        "batch": batch_text.upper() if batch_text else None,
        "item": item_text.upper() if item_text else None,
        "reason": reason,
        "at": at,
    }
    return report


def command_manual_evidence(
    conn, key, evidence_path, source, default_code, reason, actor, at_override, rules_path
):
    rules = load_rules(rules_path)
    at = operation_time(conn, at_override)
    values_list = read_manual_evidence(evidence_path, key, source, default_code)
    begin(conn)
    try:
        accepted = []
        rejected = []
        for values in values_list:
            values["updated_at"] = at
            sample = conn.execute(
                "SELECT * FROM dead_letter_samples WHERE message_key = ?", (key,)
            ).fetchone()
            if sample is not None:
                values["payload_json"] = sample["payload_json"]
            changed, old_key = _upsert_evidence(conn, values, at)
            item = {
                "evidence_id": values["evidence_id"],
                "source_ref": values["source_ref"],
                "changed": changed,
            }
            if values["is_poison"]:
                item["business_rejection_reason"] = values["classification_reason"]
                rejected.append(item)
            else:
                accepted.append(item)
            if changed:
                impacted = {old_key, key}
                recalculate_keys(conn, impacted, rules, at, actor)
        if reason:
            add_audit(
                conn,
                at,
                source,
                "message_key",
                key,
                None,
                "evidence_updated",
                actor,
                {"reason": reason, "records": len(values_list)},
            )
        commit(conn)
    except Exception:
        rollback(conn)
        raise
    report = build_report(conn, source)
    report["evidence_operation"] = {
        "message_key": key,
        "source": source,
        "reason": reason,
        "accepted": accepted,
        "rejected_with_readable_reason": rejected,
        "operation_time": at,
    }
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser():
    parser = JsonArgumentParser(
        description="矿山告警死信归集、幂等去重、分区保序与增量重放审批"
    )
    common = JsonArgumentParser(add_help=False)
    for target, suppress in ((parser, False), (common, True)):
        default = argparse.SUPPRESS if suppress else None
        target.add_argument(
            "--samples",
            default=default if suppress else "samples",
            help="样本目录（默认：samples）",
        )
        target.add_argument(
            "--rules",
            default=default if suppress else "samples/replay_rules.json",
            help="重放审批规则文件（默认：samples/replay_rules.json）",
        )
        target.add_argument(
            "--db",
            default=default if suppress else "var/deadletter_replay.sqlite3",
            help="SQLite 数据库路径（默认：var/deadletter_replay.sqlite3）",
        )
        target.add_argument(
            "--actor",
            default=default if suppress else "local-operator",
            help="操作人标识（默认：local-operator）",
        )
        target.add_argument(
            "--at",
            default=default,
            help="可选的确定性操作时点（ISO-8601 UTC）",
        )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "plan", parents=[common], help="读取样本并执行增量归集、去重和排批"
    )
    subparsers.add_parser(
        "status", parents=[common], help="读取持久化账本和审批状态"
    )

    approve = subparsers.add_parser(
        "approve", parents=[common], help="审批通过整个批次"
    )
    approve.add_argument("--batch", required=True, help="批次编号，如 B-0001")
    approve.add_argument("--reason", default="审批通过")

    reject = subparsers.add_parser(
        "reject", parents=[common], help="驳回整个批次或单个重放条目"
    )
    reject.add_argument("--batch", help="批次编号，如 B-0001")
    reject.add_argument("--item", help="重放条目编号，如 RI-000001")
    reject.add_argument("--reason", required=True, help="可追溯的驳回原因")

    supplement = subparsers.add_parser(
        "supplement", parents=[common], help="为消息键补充失败证据"
    )
    supplement.add_argument("--message-key", required=True)
    supplement.add_argument("--evidence", required=True, help="JSON 或 JSONL 证据文件")
    supplement.add_argument("--reason", default="人工补充证据")

    correct = subparsers.add_parser(
        "correct", parents=[common], help="写入人工修正后的证据并重算"
    )
    correct.add_argument("--message-key", required=True)
    correct.add_argument("--evidence", required=True, help="JSON 或 JSONL 证据文件")
    correct.add_argument("--failure-code", help="覆盖证据中的失败码")
    correct.add_argument("--reason", default="人工修正后重新纳入")
    return parser


def write_output(value):
    sys.stdout.write(pretty(value))
    sys.stdout.write("\n")


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        samples_dir = pathlib.Path(args.samples)
        rules_path = pathlib.Path(args.rules)
        db_path = pathlib.Path(args.db)
        actor = args.actor

        if args.command in ("plan",):
            conn = open_database(db_path, create=True)
        else:
            conn = open_database(db_path, create=False)
        try:
            if args.command == "plan":
                report = command_plan(
                    conn, samples_dir, rules_path, args.at, actor
                )
            elif args.command == "status":
                report = command_status(conn, rules_path)
            elif args.command == "approve":
                report = command_approve(
                    conn, args.batch, actor, args.at, args.reason
                )
            elif args.command == "reject":
                report = command_reject(
                    conn,
                    args.batch,
                    args.item,
                    args.reason,
                    actor,
                    args.at,
                    rules_path,
                )
            elif args.command == "supplement":
                report = command_manual_evidence(
                    conn,
                    args.message_key,
                    pathlib.Path(args.evidence),
                    "supplement",
                    None,
                    args.reason,
                    actor,
                    args.at,
                    rules_path,
                )
            elif args.command == "correct":
                report = command_manual_evidence(
                    conn,
                    args.message_key,
                    pathlib.Path(args.evidence),
                    "correction",
                    args.failure_code,
                    args.reason,
                    actor,
                    args.at,
                    rules_path,
                )
            else:
                raise UserError(f"未知命令：{args.command}")
        finally:
            conn.close()
        write_output(report)
        return 0
    except UserError as exc:
        write_output({"ok": False, "error": str(exc), "error_type": "business_rejection"})
        return 2
    except (sqlite3.Error, OSError, ValueError) as exc:
        write_output(
            {
                "ok": False,
                "error": f"处理失败：{exc}",
                "error_type": "input_or_state_error",
            }
        )
        return 2
    except KeyboardInterrupt:
        write_output(
            {"ok": False, "error": "操作被中断，已持久化状态可恢复", "error_type": "interrupted"}
        )
        return 130
    except Exception as exc:
        write_output(
            {
                "ok": False,
                "error": f"未预期错误：{type(exc).__name__}: {exc}",
                "error_type": "internal_error",
            }
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
