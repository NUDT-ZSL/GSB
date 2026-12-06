"""按部件族汇总适配关系完整性，供技术员复核。"""

from __future__ import annotations

from typing import Any

from .schema_loader import family_labels, primary_key, table_map


def build_family_report(
    schema: dict[str, Any],
    snapshot: dict[str, Any],
    validation: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    labels = family_labels(schema)
    tables = table_map(schema)
    parts_rows = snapshot["tables"]["parts"]["rows"]
    fitments_rows = snapshot["tables"]["fitments"]["rows"]
    part_pk = primary_key(tables["parts"])
    fit_pk = primary_key(tables["fitments"])

    parts_by_id = {row[part_pk]: row for row in parts_rows}
    fitments_by_id = {row[fit_pk]: row for row in fitments_rows}

    # 仅汇总本批候选状态中实际出现的部件族；声明文件中的其他场景族不进入本报告。
    family_ids = sorted(
        {row.get("family_id") for row in parts_rows if row.get("family_id")}
        | {row.get("family_id") for row in fitments_rows if row.get("family_id")}
    )

    # 冲突索引。
    dangling_by_family: dict[str, list[dict[str, Any]]] = {}
    for orphan in validation.get("orphans", []):
        family = orphan.get("source_family_id") or "UNATTRIBUTED"
        dangling_by_family.setdefault(family, []).append(
            {
                "fitment_id": orphan["source_record_id"] if orphan["source_table"] == "fitments" else None,
                "source_table": orphan["source_table"],
                "source_record_id": orphan["source_record_id"],
                "field_path": orphan["field_path"],
                "missing_part_id": orphan["missing_key"],
                "stmt_seq": orphan.get("stmt_seq"),
            }
        )

    cycle_members_by_family: dict[str, dict[str, set[str]]] = {}
    for group in validation.get("cycle_groups", []):
        if not group.get("is_conflict"):
            continue
        for member in group["members"]:
            family = member.get("family_id") or "UNATTRIBUTED"
            bucket = cycle_members_by_family.setdefault(family, {"members": set(), "cycle_ids": set()})
            bucket["members"].add(f"{member['table']}:{member['record_id']}")
            bucket["cycle_ids"].add(group["cycle_id"])

    unique_by_family: dict[str, list[dict[str, Any]]] = {}
    family_of_fitment = {row[fit_pk]: row.get("family_id") for row in fitments_rows}
    family_of_part = {row[part_pk]: row.get("family_id") for row in parts_rows}
    for conflict in validation.get("unique_conflicts", []):
        families = set()
        for occurrence in conflict["records"]:
            if occurrence["table"] == "fitments":
                families.add(family_of_fitment.get(occurrence["record_id"], "UNATTRIBUTED"))
            elif occurrence["table"] == "parts":
                families.add(family_of_part.get(occurrence["record_id"], "UNATTRIBUTED"))
        for family in families:
            unique_by_family.setdefault(family, []).append(
                {
                    "conflict_id": conflict["conflict_id"],
                    "field_path": conflict["field_path"],
                    "key_values": conflict["key_values"],
                    "occurrence_seqs": conflict["occurrence_seqs"],
                }
            )

    rollback_families = set(decision.get("rollback_families", []))
    verdict = decision["verdict"]
    families_report: list[dict[str, Any]] = []

    for family_id in family_ids:
        family_parts = [row for row in parts_rows if row.get("family_id") == family_id]
        family_fitments = [row for row in fitments_rows if row.get("family_id") == family_id]

        missing_reverse: list[dict[str, Any]] = []
        for part in sorted(family_parts, key=lambda row: str(row[part_pk])):
            pointer = part.get("primary_fitment_id")
            if pointer is None:
                missing_reverse.append(
                    {
                        "part_id": part[part_pk],
                        "part_name": part.get("name"),
                        "primary_fitment_id": None,
                        "reason": "no_reverse_pointer：部件未填写反查主适配关系",
                    }
                )
                continue
            target_fitment = fitments_by_id.get(pointer)
            if target_fitment is None:
                missing_reverse.append(
                    {
                        "part_id": part[part_pk],
                        "part_name": part.get("name"),
                        "primary_fitment_id": pointer,
                        "reason": "reverse_target_missing：反查字段指向的适配关系不存在",
                    }
                )
            elif target_fitment.get("part_id") != part[part_pk]:
                missing_reverse.append(
                    {
                        "part_id": part[part_pk],
                        "part_name": part.get("name"),
                        "primary_fitment_id": pointer,
                        "reason": (
                            f"reverse_not_reciprocated：适配 {pointer} 的 part_id="
                            f"{target_fitment.get('part_id')} 未回指本部件"
                        ),
                    }
                )

        dangling = sorted(
            dangling_by_family.get(family_id, []),
            key=lambda item: (item["field_path"], str(item["source_record_id"])),
        )
        cycle_bucket = cycle_members_by_family.get(family_id, {"members": set(), "cycle_ids": set()})
        unique_items = sorted(
            unique_by_family.get(family_id, []),
            key=lambda item: (item["field_path"], str(item["key_values"])),
        )

        if verdict == "FULL_ROLLBACK":
            disposition = "transaction_rolled_back"
        elif family_id in rollback_families:
            disposition = "family_rolled_back"
        else:
            disposition = "committed"

        families_report.append(
            {
                "family_id": family_id,
                "family_label": labels.get(family_id, family_id),
                "disposition": disposition,
                "part_count": len(family_parts),
                "fitment_count": len(family_fitments),
                "missing_reverse_relation_parts": missing_reverse,
                "missing_reverse_count": len(missing_reverse),
                "dangling_fitments": dangling,
                "dangling_fk_count": len(dangling),
                "cycle_member_count": len(cycle_bucket["members"]),
                "cycle_member_ids": sorted(cycle_bucket["members"]),
                "cycle_ids": sorted(cycle_bucket["cycle_ids"]),
                "unique_conflicts": unique_items,
                "unique_conflict_count": len(unique_items),
            }
        )

    totals = {
        "family_count": len(families_report),
        "part_count": len(parts_rows),
        "fitment_count": len(fitments_rows),
        "missing_reverse_total": sum(item["missing_reverse_count"] for item in families_report),
        "dangling_fk_total": sum(item["dangling_fk_count"] for item in families_report),
        "cycle_member_total": sum(item["cycle_member_count"] for item in families_report),
        "unique_conflict_total": sum(item["unique_conflict_count"] for item in families_report),
    }
    return {
        "batch_id": validation.get("batch_id"),
        "verdict": decision["verdict"],
        "rollback_families": decision.get("rollback_families", []),
        "totals": totals,
        "families": families_report,
        "review_note": (
            "本报告基于提交前候选状态按部件族汇总；被裁决整族回滚或整事务回滚的族其冲突行不会进入"
            "提交后快照，仍在此列出以供技术员复核与修正后重导。"
        ),
    }


def render_family_report_markdown(report: dict[str, Any]) -> str:
    lines = ["# 部件族适配关系完整性报告", ""]
    totals = report["totals"]
    lines.append(
        f"裁决：`{report['verdict']}`；回滚族："
        f"{', '.join(f'`{f}`' for f in report['rollback_families']) or '无'}。"
    )
    lines.append("")
    lines.append(
        f"汇总：{totals['family_count']} 个族、{totals['part_count']} 个部件、"
        f"{totals['fitment_count']} 条适配；缺失反查 {totals['missing_reverse_total']} 件、"
        f"悬空外键 {totals['dangling_fk_total']} 条、循环成员 {totals['cycle_member_total']} 个、"
        f"唯一冲突 {totals['unique_conflict_total']} 组。"
    )
    lines.append("")
    lines.append(
        "| 部件族 | 处置 | 部件数 | 适配数 | 缺失反查部件 | 悬空适配 | 循环成员 | 唯一冲突 |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for family in report["families"]:
        lines.append(
            f"| `{family['family_id']}` {family['family_label']} | {family['disposition']} | "
            f"{family['part_count']} | {family['fitment_count']} | {family['missing_reverse_count']} | "
            f"{family['dangling_fk_count']} | {family['cycle_member_count']} | "
            f"{family['unique_conflict_count']} |"
        )
    lines.append("")
    for family in report["families"]:
        lines.append(f"## {family['family_id']} {family['family_label']}（{family['disposition']}）")
        lines.append("")
        if family["missing_reverse_relation_parts"]:
            lines.append("- 缺失反查关系的部件：")
            for item in family["missing_reverse_relation_parts"]:
                pointer = f" -> `{item['primary_fitment_id']}`" if item["primary_fitment_id"] else ""
                lines.append(
                    f"  - `{item['part_id']}` {item.get('part_name', '')}{pointer}：{item['reason']}"
                )
        else:
            lines.append("- 缺失反查关系的部件：无")
        if family["dangling_fitments"]:
            lines.append("- 外键悬空的适配记录：")
            for item in family["dangling_fitments"]:
                lines.append(
                    f"  - `{item['source_table']}:{item['source_record_id']}` "
                    f"[{item['field_path']}] 缺失 `{item['missing_part_id']}`（语句序号 {item['stmt_seq']}）"
                )
        if family["cycle_member_ids"]:
            lines.append(f"- 仍处于循环引用中的成员（{family['cycle_member_count']}）："
                         + ", ".join(f"`{member}`" for member in family["cycle_member_ids"]))
            lines.append(f"  - 循环组：{', '.join(f'`{cid}`' for cid in family['cycle_ids'])}")
        if family["unique_conflicts"]:
            lines.append("- 唯一冲突：")
            for item in family["unique_conflicts"]:
                lines.append(
                    f"  - `{item['conflict_id']}` {item['field_path']} 键={item['key_values']} "
                    f"发生序号={item['occurrence_seqs']}"
                )
        lines.append("")
    return "\n".join(lines)
