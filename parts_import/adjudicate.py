"""依据冲突清单裁决 COMMIT_ALL / PARTIAL_COMMIT / FULL_ROLLBACK。"""

from __future__ import annotations

from typing import Any

from .schema_loader import all_foreign_keys, primary_key, table_map

FAMILY_TABLES = {"parts", "fitments"}
SHARED_SCOPE = "SHARED_CATALOG"


def _family_of_node(node: tuple[str, Any], row: dict[str, Any] | None) -> str:
    table_name = node[0]
    if table_name in FAMILY_TABLES and row is not None and row.get("family_id"):
        return str(row["family_id"])
    return SHARED_SCOPE


def build_row_reference_edges(schema: dict[str, Any], snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    tables = table_map(schema)
    row_index: dict[tuple[str, Any], dict[str, Any]] = {}
    for table_name, table in tables.items():
        pk = primary_key(table)
        for row in snapshot["tables"][table_name]["rows"]:
            row_index[(table_name, row[pk])] = row

    edges: list[dict[str, Any]] = []
    for fk in all_foreign_keys(schema):
        source_table = fk["source_table"]
        target_table = fk["references"]["table"]
        source_col = fk["columns"][0]
        target_col = fk["references"]["columns"][0]
        source_pk = primary_key(tables[source_table])
        for row in snapshot["tables"][source_table]["rows"]:
            value = row.get(source_col)
            if value is None:
                continue
            src = (source_table, row[source_pk])
            dst = (target_table, value)
            edges.append(
                {
                    "src": src,
                    "dst": dst,
                    "src_family": _family_of_node(src, row_index.get(src)),
                    "dst_family": _family_of_node(dst, row_index.get(dst)),
                    "target_exists": dst in row_index,
                    "field_path": f"{source_table}.{source_col} -> {target_table}.{target_col}",
                    "constraint": fk["name"],
                    "timing": fk.get("timing", "IMMEDIATE"),
                }
            )
    return edges


def _collect_conflict_records(report: dict[str, Any]) -> dict[tuple[str, Any], dict[str, Any]]:
    implicated: dict[tuple[str, Any], dict[str, Any]] = {}

    def mark(table: str, record_id: Any, family: str | None, finding: str) -> None:
        node = (table, record_id)
        item = implicated.setdefault(
            node,
            {"table": table, "record_id": record_id, "family_id": family, "findings": []},
        )
        if family and not item.get("family_id"):
            item["family_id"] = family
        if finding not in item["findings"]:
            item["findings"].append(finding)

    for orphan in report.get("orphans", []):
        mark(
            orphan["source_table"],
            orphan["source_record_id"],
            orphan.get("source_family_id"),
            f"orphan:{orphan['orphan_id']}({orphan['field_path']}->{orphan['missing_key']})",
        )
    for group in report.get("cycle_groups", []):
        if not group.get("is_conflict"):
            continue
        for member in group["members"]:
            mark(member["table"], member["record_id"], member.get("family_id"),
                 f"cycle:{group['cycle_id']}({group['cycle_type']})")
    for conflict in report.get("unique_conflicts", []):
        for occurrence in conflict["records"]:
            mark(
                occurrence["table"],
                occurrence["record_id"],
                None,
                f"unique:{conflict['conflict_id']}({conflict['field_path']}={conflict['key_values']})",
            )
    return implicated


def adjudicate(
    schema: dict[str, Any],
    snapshot: dict[str, Any],
    report: dict[str, Any],
    seed: int | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    edges = build_row_reference_edges(schema, snapshot)
    implicated = _collect_conflict_records(report)

    if not implicated:
        return {
            "verdict": "COMMIT_ALL",
            "batch_id": batch_id,
            "seed": seed,
            "reasons": [
                {
                    "code": "no_hard_conflict",
                    "message": "提交前统一校验未发现孤儿悬空外键、硬循环引用组或唯一冲突，整批提交并递增版本号。",
                    "evidence": report["summary"],
                }
            ],
            "rollback_families": [],
            "commit_families": sorted(
                {
                    row.get("family_id")
                    for table_name in FAMILY_TABLES
                    for row in snapshot["tables"][table_name]["rows"]
                    if row.get("family_id")
                }
            ) + [SHARED_SCOPE],
            "affected_record_ids": [],
            "rolled_back_family_records": [],
            "isolation_analysis": {"cross_family_edges": [], "orphan_key_references": []},
            "rule_basis": ["业务要求 5：无冲突时正常提交。"],
        }

    # 为唯一冲突记录补全族归属。
    family_lookup: dict[tuple[str, Any], str] = {}
    for table_name in FAMILY_TABLES:
        pk = primary_key(table_map(schema)[table_name])
        for row in snapshot["tables"][table_name]["rows"]:
            family_lookup[(table_name, row[pk])] = str(row.get("family_id") or "UNATTRIBUTED")
    for node, item in implicated.items():
        if not item.get("family_id") or item["family_id"] == "UNATTRIBUTED":
            item["family_id"] = family_lookup.get(node, "UNATTRIBUTED")

    conflict_families = sorted({item["family_id"] for item in implicated.values() if item["family_id"]})

    # 族间引用边（仅部件/适配关系之间；图册版本是共享参考数据，不参与族隔离）。
    cross_family_edges = [
        {
            "field_path": edge["field_path"],
            "constraint": edge["constraint"],
            "source": f"{edge['src'][0]}:{edge['src'][1]}",
            "source_family": edge["src_family"],
            "target": f"{edge['dst'][0]}:{edge['dst'][1]}",
            "target_family": edge["dst_family"],
        }
        for edge in edges
        if edge["src"][0] in FAMILY_TABLES and edge["dst"][0] in FAMILY_TABLES
        and edge["target_exists"]
        and edge["src_family"] != edge["dst_family"]
    ]

    # 孤儿键被“非冲突记录”引用的检查。
    orphan_key_references: list[dict[str, Any]] = []
    for orphan in report.get("orphans", []):
        target_node = (orphan["source_table"] and _target_table_of(schema, orphan["constraint"]), orphan["missing_key"])
        target_table = _target_table_of(schema, orphan["constraint"])
        dangling_edges = [
            edge for edge in edges if edge["dst"] == (target_table, orphan["missing_key"])
        ]
        referrers = []
        for edge in dangling_edges:
            source_node = edge["src"]
            referrers.append(
                {
                    "source": f"{source_node[0]}:{source_node[1]}",
                    "field_path": edge["field_path"],
                    "in_conflict_set": source_node in implicated,
                }
            )
        clean_referrers = [item for item in referrers if not item["in_conflict_set"]]
        orphan_key_references.append(
            {
                "orphan_id": orphan["orphan_id"],
                "missing_key": orphan["missing_key"],
                "target_table": target_table,
                "referrers": referrers,
                "clean_referrers": clean_referrers,
            }
        )

    reasons: list[dict[str, Any]] = []
    full_rollback = False

    if len(conflict_families) > 1:
        full_rollback = True
        reasons.append(
            {
                "code": "conflicts_span_multiple_families",
                "message": f"冲突记录跨越多个部件族 {conflict_families}，无法隔离到单一族，按规则整体回滚。",
                "evidence": {"conflict_families": conflict_families},
            }
        )

    rollback_family = conflict_families[0] if len(conflict_families) == 1 else None
    boundary_cross = []
    if rollback_family is not None:
        for edge in cross_family_edges:
            if rollback_family in (edge["source_family"], edge["target_family"]):
                boundary_cross.append(edge)
        if boundary_cross:
            full_rollback = True
            reasons.append(
                {
                    "code": "cross_family_reference_boundary",
                    "message": (
                        f"冲突族 {rollback_family} 与其他部件族之间存在跨族引用边，"
                        "回滚该族会使其余族产生悬空外键或破坏循环组，按规则整体回滚。"
                    ),
                    "evidence": {"boundary_edges": boundary_cross},
                }
            )

    clean_orphan_refs = [item for item in orphan_key_references if item["clean_referrers"]]
    if clean_orphan_refs:
        full_rollback = True
        reasons.append(
            {
                "code": "orphan_referenced_by_clean_record",
                "message": "存在孤儿键被未卷入冲突的记录引用，仅回滚冲突族会留下新的悬空引用，按规则整体回滚。",
                "evidence": {"orphan_key_references": clean_orphan_refs},
            }
        )

    affected_ids = sorted(
        [
            {
                "table": node[0],
                "record_id": node[1],
                "family_id": item["family_id"],
                "findings": sorted(item["findings"]),
            }
            for node, item in implicated.items()
        ],
        key=lambda item: (item["table"], str(item["record_id"])),
    )

    rolled_back_family_records: list[dict[str, Any]] = []
    commit_families: list[str] = []
    all_families = sorted(
        {
            row.get("family_id")
            for table_name in FAMILY_TABLES
            for row in snapshot["tables"][table_name]["rows"]
            if row.get("family_id")
        }
    )
    if full_rollback:
        verdict = "FULL_ROLLBACK"
        rollback_families_out: list[str] = []
        commit_families = []
        reasons.append(
            {
                "code": "whole_transaction_rollback",
                "message": "裁决为整体回滚：事务内全部变更撤销，回滚事务不消耗版本号，表状态恢复到事务前快照。",
                "evidence": {"affected_record_count": len(affected_ids)},
            }
        )
    else:
        verdict = "PARTIAL_COMMIT"
        rollback_families_out = [rollback_family]  # type: ignore[list-item]
        commit_families = [family for family in all_families if family != rollback_family] + [SHARED_SCOPE]
        for table_name in FAMILY_TABLES:
            pk = primary_key(table_map(schema)[table_name])
            for row in snapshot["tables"][table_name]["rows"]:
                if row.get("family_id") == rollback_family:
                    rolled_back_family_records.append(
                        {"table": table_name, "record_id": row[pk], "family_id": rollback_family}
                    )
        reasons.append(
            {
                "code": "conflicts_isolated_to_single_family",
                "message": (
                    f"全部冲突仅出现在可隔离部件族 {rollback_family} 内，且该族与其他族无部件/适配"
                    "跨族引用；回滚该族全部暂存行，提交其余族与图册版本数据。"
                ),
                "evidence": {
                    "rollback_family": rollback_family,
                    "affected_record_count": len(affected_ids),
                    "rolled_back_family_record_count": len(rolled_back_family_records),
                },
            }
        )

    return {
        "verdict": verdict,
        "batch_id": batch_id,
        "seed": seed,
        "reasons": reasons,
        "rollback_families": rollback_families_out,
        "commit_families": sorted(commit_families),
        "affected_record_ids": affected_ids,
        "rolled_back_family_records": sorted(
            rolled_back_family_records, key=lambda item: (item["table"], str(item["record_id"]))
        ),
        "isolation_analysis": {
            "conflict_families": conflict_families,
            "all_part_families": all_families,
            "cross_family_edges": cross_family_edges,
            "boundary_cross_edges": boundary_cross if not full_rollback or len(conflict_families) == 1 else [],
            "orphan_key_references": orphan_key_references,
        },
        "rule_basis": [
            "业务要求 5-1：冲突仅出现在可隔离部件族内且不涉及跨族引用 → 回滚冲突记录所在族，提交其余族。",
            "业务要求 5-2：循环引用或唯一冲突跨族，或孤儿部件被未冲突记录引用 → 整体回滚。",
            "版本规则：仅成功 COMMIT 的事务递增版本号；ROLLBACK 不消耗版本号。",
        ],
    }


def _target_table_of(schema: dict[str, Any], constraint_name: str) -> str:
    for fk in all_foreign_keys(schema):
        if fk["name"] == constraint_name:
            return fk["references"]["table"]
    raise KeyError(f"未知外键约束 {constraint_name}")


def build_disposition_snapshot(
    snapshot: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    verdict = decision["verdict"]
    rollback_families = set(decision.get("rollback_families", []))
    affected_nodes = {
        (item["table"], item["record_id"]) for item in decision.get("affected_record_ids", [])
    }
    rows_out: list[dict[str, Any]] = []
    counts = {"committed": 0, "rolled_back": 0}
    for table_name, payload in snapshot["tables"].items():
        pk = payload["primary_key"]
        for row, row_hash_value in zip(payload["rows"], payload["row_hashes"]):
            node = (table_name, row[pk])
            family_id = row.get("family_id") if table_name in FAMILY_TABLES else SHARED_SCOPE
            if verdict == "COMMIT_ALL":
                status = "committed"
                reason = "无冲突，随事务提交"
            elif verdict == "FULL_ROLLBACK":
                status = "rolled_back"
                reason = "整体回滚：事务撤销，未写入提交后状态"
            elif family_id in rollback_families:
                status = "rolled_back"
                reason = (
                    "冲突隔离族整族回滚"
                    if node not in affected_nodes
                    else "冲突记录所在族回滚（命中冲突清单）"
                )
            else:
                status = "committed"
                reason = "属于已提交部件族/共享图册数据"
            counts[status] += 1
            rows_out.append(
                {
                    "table": table_name,
                    "primary_key": pk,
                    "record_id": row[pk],
                    "family_id": family_id,
                    "commit_status": status,
                    "disposition_reason": reason,
                    "row_hash": row_hash_value,
                    "row": row,
                }
            )
    rows_out.sort(key=lambda item: (item["table"], str(item["record_id"])))
    return {
        "verdict": verdict,
        "counts": counts,
        "rows": rows_out,
    }
