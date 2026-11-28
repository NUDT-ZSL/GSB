from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .baseline import build_baseline
from .database import get_state, state_consistency
from .generator import generate_events, generate_snapshot, plan_batches
from .normalize import normalize_source_rows
from .schema import build_schema_mapping, mapping_markdown
from .verify import compare_targets


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                + "\n"
            )


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def export_plan(root: Path, snapshot_rows: list[dict[str, Any]]) -> dict[str, Any]:
    mapping = build_schema_mapping()
    batches = plan_batches(snapshot_rows)
    write_json(root / "reports" / "schema_mapping.json", mapping)
    write_text(root / "reports" / "schema_mapping.md", mapping_markdown(mapping))
    write_json(
        root / "reports" / "batch_plan.json",
        {
            "source_table": "legacy_orders",
            "target_tables": ["orders", "order_items"],
            "batch_count": len(batches),
            "batches": batches,
            "global_gap_guard": (
                "所有批次的切换点均为 SQLite 事务 COMMIT 边界；数据、事件、视图 DDL 与位点同事务，"
                "写锁保证切换期间到达的点单在提交后按新视图路由。"
            ),
        },
    )
    return {"mapping": mapping, "batches": batches}


def export_dispositions(
    root: Path,
    conn,
    schema_mapping: dict[str, Any],
    snapshot_rows: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    normalized = normalize_source_rows(snapshot_rows)
    column_rows: list[dict[str, Any]] = []
    for item in schema_mapping["unmigratable_columns"]:
        column = item["column"]
        count = sum(
            1
            for row in snapshot_rows
            if row.get("source_version") == item["version"]
            and row.get(column) not in (None, "")
        )
        column_rows.append(
            {
                "scope_type": "column",
                "version": item["version"],
                "table": item["table"],
                "column": column,
                "conflict_type": item["reason_code"],
                "affected_rows_or_range": f"{count} 行非空",
                "resolution": item["disposition"],
                "reason": item["reason"],
            }
        )

    row_conflicts: list[dict[str, Any]] = []
    for conflict in normalized["conflicts"]:
        row_conflicts.append(
            {
                "scope_type": conflict["scope_type"],
                "order_id": conflict["order_id"],
                "source_version": conflict["source_version"],
                "source_row_id": conflict["source_row_id"],
                "line_no": conflict["line_no"],
                "item_id": conflict["item_id"],
                "field": conflict["field"],
                "conflict_type": conflict["conflict_type"],
                "source_values": conflict["source_values"],
                "resolution": conflict["resolution"],
                "reason": conflict["reason"],
            }
        )

    event_side_lines = [
        {
            "scope_type": "event",
            "event_seq": row["event_seq"],
            "column": row["source_column"],
            "raw_value": row["raw_value"],
            "conflict_type": row["reason_code"],
            "resolution": row["action"],
            "reason": row["reason"],
        }
        for row in conn.execute(
            "SELECT * FROM sidelined_writes ORDER BY event_seq, source_column"
        )
    ]
    rejected_events = [
        {
            "scope_type": "event",
            "event_seq": row["event_seq"],
            "order_id": None,
            "conflict_type": row["reason_code"],
            "resolution": "REJECTED",
            "reason": row["reason"],
        }
        for row in conn.execute("SELECT * FROM rejected_writes ORDER BY event_seq")
    ]

    half_migrated_rows = conn.execute(
        """
        SELECT l.row_id, l.order_id
        FROM legacy_orders l
        WHERE l.migrated_batch IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM order_items i WHERE i.provenance_row_id = l.row_id
          )
          AND NOT EXISTS (
              SELECT 1 FROM quarantine_items q WHERE q.source_row_id = l.row_id
          )
        ORDER BY l.row_id
        """
    ).fetchall()
    target_quarantine = [
        dict(row)
        for row in conn.execute(
            """
            SELECT quarantine_key, source_version, source_row_id, order_id, line_no,
                   item_id, reason_code, reason
            FROM quarantine_items ORDER BY quarantine_key
            """
        )
    ]
    payload = {
        "column_dispositions": column_rows,
        "row_conflicts": row_conflicts,
        "event_side_lines": event_side_lines,
        "rejected_events": rejected_events,
        "target_quarantine_rows": target_quarantine,
        "half_migrated_source_rows": [dict(row) for row in half_migrated_rows],
        "summary": {
            "unmigratable_or_converted_columns": len(column_rows),
            "source_conflicts": len(row_conflicts),
            "sidelined_event_values": len(event_side_lines),
            "rejected_events": len(rejected_events),
            "quarantine_rows": len(target_quarantine),
            "half_migrated_rows": len(half_migrated_rows),
        },
    }
    write_json(root / "reports" / "dispositions.json", payload)
    lines = [
        "# 不可迁移列与冲突行处置",
        "",
        "| 范围 | 类型 | 订单/明细 | 冲突类型 | 处置 | 原因 |",
        "|---|---|---|---|---|---|",
    ]
    for row in column_rows:
        lines.append(
            f"| {row['version']}.{row['table']}.{row['column']} | column | - | "
            f"{row['conflict_type']} | {row['resolution']} | {row['reason']} |"
        )
    for row in row_conflicts:
        scope = f"{row['order_id'] or '-'}:{row['source_row_id'] or '-'}"
        lines.append(
            f"| {scope} | {row['scope_type']} | {row['field'] or '-'} | "
            f"{row['conflict_type']} | {row['resolution']} | {row['reason']} |"
        )
    for row in event_side_lines:
        lines.append(
            f"| event#{row['event_seq']} | event | {row['column']} | "
            f"{row['conflict_type']} | {row['resolution']} | {row['reason']} |"
        )
    for row in rejected_events:
        lines.append(
            f"| event#{row['event_seq']} | event | - | {row['conflict_type']} | "
            f"REJECTED | {row['reason']} |"
        )
    lines.extend(
        [
            "",
            f"半迁移源行：{len(half_migrated_rows)}。目标模式仅在订单头与至少一条有效明细"
            "同时形成时写入；坏行整行进入 quarantine_items。",
            "",
        ]
    )
    write_text(root / "reports" / "dispositions.md", "\n".join(lines))
    return payload


def export_write_attribution(root: Path, conn) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in conn.execute("SELECT * FROM write_attribution ORDER BY event_seq"):
        item = dict(row)
        target_keys = json.loads(item.pop("target_keys_json") or "{}")
        payload = json.loads(item.pop("payload_json") or "{}")
        semantics = item.pop("semantics")
        deferred = conn.execute(
            """
            SELECT migrated_batch FROM legacy_orders
            WHERE _event_seq = ? ORDER BY row_id LIMIT 1
            """,
            (item["event_seq"],),
        ).fetchone()
        rows.append(
            {
                **item,
                "target_keys": target_keys,
                "payload": payload,
                "deferred_source_batch": deferred["migrated_batch"] if deferred else None,
                "semantic_retention": semantics,
            }
        )
    write_jsonl(root / "reports" / "write_attribution.jsonl", rows)
    return rows


def export_rollback_resume(
    root: Path,
    conn,
    total_batches: int,
) -> dict[str, Any]:
    payload = {
        "control_log": [
            dict(row)
            for row in conn.execute("SELECT * FROM control_log ORDER BY log_id")
        ],
        "batch_attempts": [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM batch_attempts ORDER BY attempt_id"
            )
        ],
        "rollback_log": [
            dict(row)
            for row in conn.execute("SELECT * FROM rollback_log ORDER BY rollback_id")
        ],
        "final_state": get_state(conn),
        "state_consistency": state_consistency(conn, total_batches),
        "summary": {
            "injected_failures": conn.execute(
                "SELECT COUNT(*) FROM control_log WHERE kind = 'FAILED'"
            ).fetchone()[0],
            "injected_interruptions": conn.execute(
                "SELECT COUNT(*) FROM control_log WHERE kind LIKE 'INTERRUPTED%'"
            ).fetchone()[0],
            "rolled_back_batches": conn.execute(
                "SELECT COUNT(*) FROM rollback_log"
            ).fetchone()[0],
            "resumed_committed_attempts": conn.execute(
                "SELECT COUNT(*) FROM batch_attempts WHERE status = 'COMMITTED'"
            ).fetchone()[0],
        },
    }
    write_json(root / "reports" / "rollback_resume.json", payload)
    return payload


def export_clean_verification(
    root: Path,
    baseline_path: Path,
    clean_db_path: Path,
    snapshot_rows: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    stats = build_baseline(baseline_path, snapshot_rows, events)
    from .database import connect

    baseline_conn = connect(baseline_path)
    clean_conn = connect(clean_db_path)
    try:
        verification = compare_targets(
            baseline_conn,
            clean_conn,
            expected_label="independent_full_rebuild",
            actual_label="clean_full_migration",
        )
    finally:
        baseline_conn.close()
        clean_conn.close()
    verification["baseline_stats"] = stats
    write_json(root / "reports" / "verification_clean.json", verification)
    return verification


def export_resumed_verification(
    root: Path,
    baseline_path: Path,
    resumed_db_path: Path,
) -> dict[str, Any]:
    from .database import connect

    baseline_conn = connect(baseline_path)
    resumed_conn = connect(resumed_db_path)
    try:
        verification = compare_targets(
            baseline_conn,
            resumed_conn,
            expected_label="independent_full_rebuild",
            actual_label="rollback_then_resume",
        )
    finally:
        baseline_conn.close()
        resumed_conn.close()
    write_json(root / "reports" / "verification_resumed.json", verification)
    return verification


def export_clean_vs_resumed(
    root: Path,
    clean_db_path: Path,
    resumed_db_path: Path,
) -> dict[str, Any]:
    from .database import connect

    clean_conn = connect(clean_db_path)
    resumed_conn = connect(resumed_db_path)
    try:
        comparison = compare_targets(
            clean_conn,
            resumed_conn,
            expected_label="clean_full_migration",
            actual_label="rollback_then_resume",
        )
    finally:
        clean_conn.close()
        resumed_conn.close()
    write_json(root / "reports" / "clean_vs_resumed.json", comparison)
    return comparison


def export_summary(root: Path, payload: dict[str, Any]) -> None:
    write_json(root / "reports" / "run_summary.json", payload)
    lines = [
        "# 迁移实验运行摘要",
        "",
        f"- 全量基准比对：{'通过' if payload['checks']['clean_baseline_passed'] else '失败'}",
        f"- 回滚续算后基准比对：{'通过' if payload['checks']['resumed_baseline_passed'] else '失败'}",
        f"- 回滚续算 vs 全量迁移：{'通过' if payload['checks']['clean_vs_resumed_passed'] else '失败'}",
        f"- 视图/位点一致性：{'通过' if payload['checks']['state_consistency_passed'] else '失败'}",
        f"- 订单数：{payload['counts']['orders']}，明细数：{payload['counts']['items']}，"
        f"旁置行：{payload['counts']['quarantine']}",
        f"- 状态哈希：`{payload['hashes']['resumed_actual_state_hash']}`",
        "",
        "详细结果见 `reports/verification_clean.json`、`reports/verification_resumed.json`、"
        "`reports/clean_vs_resumed.json`、`reports/rollback_resume.json` 与 "
        "`reports/write_attribution.jsonl`。",
        "",
    ]
    write_text(root / "reports" / "run_summary.md", "\n".join(lines))


def snapshot_and_events() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return generate_snapshot(), generate_events()

