"""提交前统一引用完整性校验：孤儿悬空外键、循环引用组、唯一冲突。"""

from __future__ import annotations

from typing import Any

from .canonical import content_hash
from .graph import detect_row_cycles
from .schema_loader import primary_key, table_map


def _table_rows(snapshot: dict[str, Any], table_name: str) -> list[dict[str, Any]]:
    return snapshot["tables"][table_name]["rows"]


def validate_deferred(
    schema: dict[str, Any],
    snapshot: dict[str, Any],
    origins: dict[tuple[str, Any], dict[str, Any]] | None = None,
    seed: int | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    origins = origins or {}
    tables = table_map(schema)

    # 目标主键索引（所有表的主键均为单列）。
    pk_index: dict[str, set[Any]] = {}
    row_index: dict[tuple[str, Any], dict[str, Any]] = {}
    for table_name, table in tables.items():
        pk = primary_key(table)
        keys: set[Any] = set()
        for row in _table_rows(snapshot, table_name):
            keys.add(row[pk])
            row_index[(table_name, row[pk])] = row
        pk_index[table_name] = keys

    # ---- 1. 孤儿部件 / 悬空外键（仅延迟外键；立即外键已在语句后拦截） ----
    orphans: list[dict[str, Any]] = []
    for table_name, table in tables.items():
        for fk in table.get("foreign_keys", []):
            if fk.get("timing") != "DEFERRED":
                continue
            source_col = fk["columns"][0]
            target_table = fk["references"]["table"]
            target_col = fk["references"]["columns"][0]
            source_pk = primary_key(table)
            field_path = f"{table_name}.{source_col} -> {target_table}.{target_col}"
            for row in _table_rows(snapshot, table_name):
                value = row.get(source_col)
                if value is None:
                    continue
                if value in pk_index[target_table]:
                    continue
                origin = origins.get((table_name, row[source_pk]), {})
                orphans.append(
                    {
                        "finding_type": "dangling_fk_orphan",
                        "part_id": str(value),
                        "missing_key": value,
                        "field_path": field_path,
                        "constraint": fk["name"],
                        "source_table": table_name,
                        "source_record_id": row[source_pk],
                        "source_family_id": row.get("family_id"),
                        "stmt_seq": origin.get("stmt_seq"),
                        "event_id": origin.get("event_id"),
                        "event_type": origin.get("event_type"),
                    }
                )

    orphans.sort(
        key=lambda item: (
            item["field_path"],
            item["source_table"],
            str(item["source_record_id"]),
            str(item["missing_key"]),
        )
    )
    for index, item in enumerate(orphans, start=1):
        item["orphan_id"] = f"ORP-{index:03d}"

    # ---- 2. 循环引用组（行级 SCC + 代表环） ----
    cycle_groups = detect_row_cycles(snapshot, schema)

    # ---- 3. 延迟唯一约束冲突（含冲突键值与发生序号） ----
    unique_conflicts: list[dict[str, Any]] = []
    for table_name, table in tables.items():
        for uc in table.get("unique_constraints", []):
            if uc.get("timing") != "DEFERRED":
                continue
            columns = uc["columns"]
            pk = primary_key(table)
            field_path = f"{table_name}.({'+'.join(columns)})"
            groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
            for row in _table_rows(snapshot, table_name):
                key_values = tuple(row.get(col) for col in columns)
                groups.setdefault(key_values, []).append(row)
            for key_values, rows in groups.items():
                if len(rows) <= 1:
                    continue
                occurrences = []
                for row in rows:
                    origin = origins.get((table_name, row[pk]), {})
                    occurrences.append(
                        {
                            "table": table_name,
                            "record_id": row[pk],
                            "stmt_seq": origin.get("stmt_seq"),
                            "event_id": origin.get("event_id"),
                            "event_type": origin.get("event_type"),
                        }
                    )
                occurrences.sort(key=lambda item: (item["stmt_seq"] is None, item["stmt_seq"] or 0, str(item["record_id"])))
                unique_conflicts.append(
                    {
                        "finding_type": "unique_violation",
                        "constraint": uc["name"],
                        "field_path": field_path,
                        "key_columns": columns,
                        "key_values": list(key_values),
                        "record_count": len(rows),
                        "records": occurrences,
                        "occurrence_seqs": [item["stmt_seq"] for item in occurrences if item["stmt_seq"] is not None],
                        "occurrence_event_ids": [item["event_id"] for item in occurrences if item["event_id"]],
                    }
                )

    unique_conflicts.sort(
        key=lambda item: (
            item["field_path"],
            [str(value) for value in item["key_values"]],
        )
    )
    for index, item in enumerate(unique_conflicts, start=1):
        item["conflict_id"] = f"UQ-{index:03d}"

    hard_cycles = [group for group in cycle_groups if group["is_conflict"]]
    deferred_key_count = _count_pending_deferred_keys(schema, snapshot)

    report = {
        "batch_id": batch_id,
        "seed": seed,
        "stage": "before_commit_unified_validation",
        "sort_rule": "orphans / cycle_groups / unique_conflicts 均以 field_path 为主键稳定排序，同级使用记录标识与序号兜底。",
        "summary": {
            "orphan_count": len(orphans),
            "cycle_group_count": len(cycle_groups),
            "conflict_cycle_group_count": len(hard_cycles),
            "unique_conflict_count": len(unique_conflicts),
            "deferred_key_scan_count": deferred_key_count,
            "hard_conflict_count": len(orphans) + len(hard_cycles) + len(unique_conflicts),
        },
        "orphans": orphans,
        "cycle_groups": cycle_groups,
        "unique_conflicts": unique_conflicts,
        "report_hash": None,
    }
    report["report_hash"] = content_hash(
        {key: value for key, value in report.items() if key != "report_hash"}
    )
    return report


def _count_pending_deferred_keys(schema: dict[str, Any], snapshot: dict[str, Any]) -> int:
    count = 0
    for table_name, table in table_map(schema).items():
        deferred_fks = [fk for fk in table.get("foreign_keys", []) if fk.get("timing") == "DEFERRED"]
        deferred_ucs = [uc for uc in table.get("unique_constraints", []) if uc.get("timing") == "DEFERRED"]
        for row in snapshot["tables"][table_name]["rows"]:
            for fk in deferred_fks:
                if row.get(fk["columns"][0]) is not None:
                    count += 1
            for uc in deferred_ucs:
                if all(row.get(col) is not None for col in uc["columns"]):
                    count += 1
    return count


def has_hard_conflicts(report: dict[str, Any]) -> bool:
    return bool(
        report["orphans"]
        or report["unique_conflicts"]
        or [group for group in report["cycle_groups"] if group["is_conflict"]]
    )
