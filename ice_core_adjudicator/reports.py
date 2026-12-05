from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .io_utils import ensure_directory, write_csv, write_json


QUERY_COLUMNS = [
    "visibility_id", "record_kind", "query_id", "arrival_seq", "batch_id", "barcode",
    "barcode_key", "phase", "audit_stage", "related_split_event_id",
    "related_directory_event_id", "old_directory_depth", "old_slot_index",
    "old_located_bucket_id", "old_found", "old_bucket_id", "old_container_location",
    "old_verdict", "new_directory_depth", "new_slot_index", "new_located_bucket_id",
    "new_found", "new_bucket_id", "new_container_location", "new_verdict",
    "branch_visibility", "bucket_transition", "expected_container_location",
    "current_bucket_id", "current_container_location", "current_verdict",
    "raw_reported_location", "raw_verdict", "note",
]


def canonical_report_hash(report: dict[str, Any]) -> str:
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _flatten_conflict(conflict: dict[str, Any]) -> dict[str, Any]:
    row = dict(conflict)
    for key in ("arrival_seqs", "reported_locations", "participant_barcodes", "loser_seqs", "loser_barcodes"):
        if key in row and isinstance(row[key], list):
            row[key + "_json"] = json.dumps(row[key], ensure_ascii=False, sort_keys=True)
    return row


def _split_event_csv_row(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "split_event_id": event["split_event_id"],
        "occurrence_order": event["occurrence_order"],
        "directory_event_id": event.get("directory_event_id") or "",
        "trigger_barcode": event["trigger_barcode"],
        "trigger_arrival_seq": event["trigger_arrival_seq"],
        "batch_id": event["batch_id"],
        "event_hint": event.get("event_hint") or "",
        "source_bucket_id": event["source_bucket_id"],
        "retained_bucket_id": event["retained_bucket_id"],
        "migrated_bucket_id": event["migrated_bucket_id"],
        "old_local_depth": event["old_local_depth"],
        "new_local_depth": event["new_local_depth"],
        "split_bit_index": event["split_bit_index"],
        "old_prefix": event["old_prefix"],
        "migrated_prefix": event["migrated_prefix"],
        "pre_split_record_count": event["pre_split_record_count"],
        "retained_barcodes": ",".join(record["barcode"] for record in event["retained_records"]),
        "migrated_barcodes": ",".join(record["barcode"] for record in event["migrated_records"]),
        "pointer_changes_json": json.dumps(event["pointer_changes"], ensure_ascii=False, sort_keys=True),
    }


def write_artifacts(report: dict[str, Any], output_dir: Path | str) -> dict[str, Path]:
    output = ensure_directory(Path(output_dir))
    paths: dict[str, Path] = {}

    json_path = output / "adjudication_report.json"
    write_json(json_path, report)
    paths["report_json"] = json_path

    write_csv(
        output / "01_final_buckets.csv",
        report["final_buckets"],
        ["bucket_id", "local_depth", "prefix", "prefix_bits", "record_count", "capacity",
         "utilization", "split_count", "created_event_id", "last_split_event_id"],
    )
    write_csv(
        output / "02_directory_slots.csv",
        report["final_directory_slots"],
        ["directory_depth", "slot_index", "slot_binary", "bucket_id", "bucket_local_depth", "bucket_prefix"],
    )
    write_csv(
        output / "03_bucket_records.csv",
        report["bucket_records"],
        ["bucket_id", "local_depth", "prefix", "barcode", "barcode_key", "container_location",
         "batch_id", "arrival_seq", "event_hint"],
    )
    write_csv(
        output / "04_conflicts.csv",
        [_flatten_conflict(item) for item in report["conflicts"]],
        ["conflict_id", "conflict_type", "batch_id", "barcode", "location", "occurrence_count",
         "arrival_seqs_json", "reported_locations_json", "participant_barcodes_json",
         "winner_barcode", "winner_seq", "winner_location",
         "final_winner_barcode", "final_winner_seq", "final_winner_location",
         "loser_seqs_json", "loser_barcodes_json",
         "resolution", "detail"],
    )
    write_csv(
        output / "05_split_events.csv",
        [_split_event_csv_row(event) for event in report["split_events"]],
        ["split_event_id", "occurrence_order", "directory_event_id", "trigger_barcode",
         "trigger_arrival_seq", "batch_id", "event_hint", "source_bucket_id", "retained_bucket_id",
         "migrated_bucket_id", "old_local_depth", "new_local_depth", "split_bit_index", "old_prefix",
         "migrated_prefix", "pre_split_record_count", "retained_barcodes", "migrated_barcodes",
         "pointer_changes_json"],
    )
    migration_rows: list[dict[str, Any]] = []
    for event in report["split_events"]:
        for role in ("retained", "migrated"):
            for order, record in enumerate(event[role + "_records"], start=1):
                migration_rows.append(
                    {
                        "split_event_id": event["split_event_id"],
                        "role": role,
                        "sort_order": order,
                        "barcode": record["barcode"],
                        "barcode_key": record["barcode_key"],
                        "container_location": record["container_location"],
                        "batch_id": record["batch_id"],
                        "arrival_seq": record["arrival_seq"],
                    }
                )
    write_csv(
        output / "06_split_migrations.csv",
        migration_rows,
        ["split_event_id", "role", "sort_order", "barcode", "barcode_key", "container_location",
         "batch_id", "arrival_seq"],
    )
    doubling_rows = []
    mapping_rows: list[dict[str, Any]] = []
    for event in report["directory_doublings"]:
        doubling_rows.append(
            {
                "directory_event_id": event["directory_event_id"],
                "trigger_split_id": event.get("trigger_split_id", ""),
                "trigger_barcode": event["trigger_barcode"],
                "trigger_arrival_seq": event["trigger_arrival_seq"],
                "batch_id": event["batch_id"],
                "old_directory_depth": event["old_directory_depth"],
                "new_directory_depth": event["new_directory_depth"],
                "old_directory_json": json.dumps(event["old_directory"], ensure_ascii=False, sort_keys=True),
                "new_directory_json": json.dumps(event["new_directory"], ensure_ascii=False, sort_keys=True),
            }
        )
        for mapping in event["bucket_slot_mappings"]:
            mapping_rows.append(
                {
                    "directory_event_id": event["directory_event_id"],
                    "bucket_id": mapping["bucket_id"],
                    "local_depth": mapping["local_depth"],
                    "prefix": mapping["prefix"],
                    "old_directory_depth": mapping["old_directory_depth"],
                    "new_directory_depth": mapping["new_directory_depth"],
                    "old_slots": ",".join(map(str, mapping["old_slots"])),
                    "new_slots": ",".join(map(str, mapping["new_slots"])),
                }
            )
    write_csv(
        output / "07_directory_doublings.csv",
        doubling_rows,
        ["directory_event_id", "trigger_split_id", "trigger_barcode", "trigger_arrival_seq", "batch_id",
         "old_directory_depth", "new_directory_depth", "old_directory_json", "new_directory_json"],
    )
    write_csv(
        output / "08_directory_slot_mappings.csv",
        mapping_rows,
        ["directory_event_id", "bucket_id", "local_depth", "prefix", "old_directory_depth",
         "new_directory_depth", "old_slots", "new_slots"],
    )
    write_csv(output / "09_query_visibility.csv", report["query_visibility"], QUERY_COLUMNS)
    write_csv(
        output / "10_final_reconciliation.csv",
        report["final_reconciliation"],
        ["barcode", "barcode_key", "batch_id", "expected_container_location", "final_bucket_id",
         "final_local_depth", "final_slot_index", "index_container_location", "status",
         "last_split_event_id", "affected_split_event_ids", "attribution_event_id"],
    )
    write_csv(
        output / "11_discrepancies.csv",
        report["discrepancies"],
        ["discrepancy_id", "discrepancy_type", "scope", "barcode", "query_id", "arrival_seq",
         "batch_id", "expected_container_location", "observed_container_location", "event_id",
         "directory_event_id", "old_bucket_id", "new_bucket_id", "root_cause", "attribution",
         "evidence_visibility_id"],
    )
    write_csv(
        output / "12_bucket_utilization.csv",
        report["stability"]["bucket_utilization"],
        ["bucket_id", "local_depth", "prefix", "prefix_bits", "record_count", "capacity",
         "utilization", "split_count", "created_event_id", "last_split_event_id"],
    )

    final_depth = report["stability"]["final_directory_depth"]
    slots_by_bucket: dict[str, list[int]] = {}
    for slot in report["final_directory_slots"]:
        slots_by_bucket.setdefault(slot["bucket_id"], []).append(slot["slot_index"])
    bucket_slot_rows = []
    for bucket in report["final_buckets"]:
        slots = sorted(slots_by_bucket.get(bucket["bucket_id"], []))
        bucket_slot_rows.append(
            {
                "bucket_id": bucket["bucket_id"],
                "local_depth": bucket["local_depth"],
                "prefix": bucket["prefix"],
                "prefix_bits": bucket["prefix_bits"],
                "record_count": bucket["record_count"],
                "capacity": bucket["capacity"],
                "slot_count": len(slots),
                "slot_indices": ",".join(map(str, slots)),
                "slot_binary": ",".join(format(slot, f"0{final_depth}b") for slot in slots),
            }
        )
    write_csv(
        output / "13_bucket_slot_table.csv",
        bucket_slot_rows,
        ["bucket_id", "local_depth", "prefix", "prefix_bits", "record_count", "capacity",
         "slot_count", "slot_indices", "slot_binary"],
    )

    markdown_path = output / "冰芯索引裁决报告.md"
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    paths["markdown_report"] = markdown_path
    return paths


def _branch_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["branch_visibility"]] = counts.get(row["branch_visibility"], 0) + 1
    return counts


def render_markdown(report: dict[str, Any]) -> str:
    params = report["parameters"]
    counts = report["counts"]
    stability = report["stability"]
    branch_counts = _branch_counts(report["query_visibility"])
    discrepancy_types: dict[str, int] = {}
    for item in report["discrepancies"]:
        discrepancy_types[item["discrepancy_type"]] = discrepancy_types.get(item["discrepancy_type"], 0) + 1

    lines: list[str] = []
    lines.append("# 极地冰芯低比特可扩展哈希索引扩容裁决报告")
    lines.append("")
    lines.append("## 运行参数与结论")
    lines.append("")
    lines.append(f"- 固定种子：`{params['seed']}`；桶容量：`{params['capacity']}`；目录初始深度：`{params['initial_directory_depth']}`")
    lines.append(f"- 条码真值：`{counts['samples']}` 条；交接操作：`{counts['sequence_operations']}` 条（插入 `{counts['insert_operations']}`、查询 `{counts['query_operations']}`）")
    lines.append(f"- 冲突记录：`{counts['conflicts']}` 组；去重后唯一条码：`{counts['resolved_unique_barcodes']}`；抑制重复插入：`{counts['suppressed_duplicate_inserts']}`")
    lines.append(f"- 分裂事件：`{counts['split_events']}`；目录翻倍：`{counts['directory_doublings']}`；查询双读记录：`{counts['query_visibility_rows']}`")
    lines.append(f"- 最终真值核对：漏检 `{counts['final_missing']}`，错指 `{counts['final_wrong_location']}`；引擎不变量问题 `{len(report['invariant_issues'])}` 个")
    lines.append(f"- 过渡审计差异：`{counts['discrepancies']}` 条，类型统计 `{json.dumps(discrepancy_types, ensure_ascii=False, sort_keys=True)}`")
    lines.append("")
    lines.append(f"> {stability['conclusion']}")
    lines.append("")
    lines.append("## 双读分支统计")
    lines.append("")
    lines.append("| 分支 | 记录数 | 含义 |")
    lines.append("| --- | ---: | --- |")
    meanings = {
        "BOTH_HIT": "旧目录与新目录均命中",
        "ONLY_NEW_HIT": "仅新目录/新桶视图命中，旧分支处于迁移窗口",
        "ONLY_OLD_HIT": "仅旧提交视图命中，新目录指针尚未重算",
        "BOTH_MISS": "两个视图均未命中",
    }
    for branch in ("BOTH_HIT", "ONLY_NEW_HIT", "ONLY_OLD_HIT", "BOTH_MISS"):
        lines.append(f"| `{branch}` | {branch_counts.get(branch, 0)} | {meanings[branch]} |")
    lines.append("")

    lines.append("## 分裂与翻倍谱系")
    lines.append("")
    lines.append("| 分裂事件 | 前置翻倍 | 触发条码/序号 | 源桶→保留桶/迁移桶 | 深度变化 | 迁移条码 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for event in report["split_events"]:
        migrated = ", ".join(record["barcode"] for record in event["migrated_records"]) or "—"
        lines.append(
            f"| `{event['split_event_id']}` | `{event.get('directory_event_id') or '无'}` | "
            f"`{event['trigger_barcode']}` / #{event['trigger_arrival_seq']} | "
            f"`{event['source_bucket_id']}` → `{event['retained_bucket_id']}` / `{event['migrated_bucket_id']}` | "
            f"{event['old_local_depth']}→{event['new_local_depth']} | {migrated} |"
        )
    lines.append("")

    lines.append("## 目录翻倍槽位对照")
    lines.append("")
    for event in report["directory_doublings"]:
        lines.append(f"### `{event['directory_event_id']}`：深度 {event['old_directory_depth']} → {event['new_directory_depth']}")
        lines.append("")
        lines.append("| 桶 | 桶局部深度 | 旧槽位 | 新槽位 |")
        lines.append("| --- | ---: | --- | --- |")
        for mapping in event["bucket_slot_mappings"]:
            lines.append(
                f"| `{mapping['bucket_id']}` | {mapping['local_depth']} | "
                f"`{', '.join(map(str, mapping['old_slots']))}` | "
                f"`{', '.join(map(str, mapping['new_slots']))}` |"
            )
        lines.append("")

    lines.append("## 冲突裁决")
    lines.append("")
    if report["conflicts"]:
        lines.append("| 冲突 ID | 类型 | 批次 | 条码/位置 | 最终归属 | 裁决 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for conflict in report["conflicts"]:
            subject = conflict["barcode"] if conflict["conflict_type"] == "barcode_duplicate" else conflict["location"]
            winner = conflict.get("winner_barcode", "") or conflict.get("winner_location", "")
            final_location = conflict.get("final_winner_location") or conflict.get("winner_location", "")
            final_seq = conflict.get("final_winner_seq") or conflict.get("winner_seq")
            lines.append(
                f"| `{conflict['conflict_id']}` | {conflict['conflict_type']} | {conflict['batch_id']} | "
                f"`{subject}` | 当次 `{winner}` (#{conflict['winner_seq']})<br>最终 `{conflict.get('final_winner_barcode') or winner}` "
                f"→ `{final_location}` (#{final_seq}) | {conflict['resolution']} |"
            )
    else:
        lines.append("无冲突。")
    lines.append("")

    lines.append("## 最终桶负载与扩容压力")
    lines.append("")
    lines.append("| 桶 | 局部深度 | 记录数/容量 | 利用率 | 分裂次数 | 压力原因 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
    pressure_by_bucket = {item["bucket_id"]: item for item in stability["unconverged_buckets"]}
    for bucket in report["final_buckets"]:
        pressure = pressure_by_bucket.get(bucket["bucket_id"])
        reasons = "；".join(pressure["reasons"]) if pressure else ""
        lines.append(
            f"| `{bucket['bucket_id']}` | {bucket['local_depth']} | {bucket['record_count']}/{bucket['capacity']} | "
            f"{bucket['utilization']:.2%} | {bucket['split_count']} | {reasons} |"
        )
    lines.append("")
    lines.append(f"- 已满桶：{', '.join(f'`{item}`' for item in stability['full_bucket_ids']) or '无'}")
    lines.append(f"- 局部深度等于目录深度的边界桶：{', '.join(f'`{item}`' for item in stability['directory_depth_boundary_bucket_ids']) or '无'}")
    lines.append(f"- 按批次事件：`{json.dumps(stability['events_by_batch'], ensure_ascii=False, sort_keys=True)}`")
    lines.append("")

    lines.append("## 可回溯差异清单（前 30 条）")
    lines.append("")
    if report["discrepancies"]:
        lines.append("| 差异 ID | 类型 | 条码 | 归属分裂 | 归属翻倍 | 根因/证据 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for item in report["discrepancies"][:30]:
            root_cause = item["root_cause"].replace("|", "/")
            lines.append(
                f"| `{item['discrepancy_id']}` | {item['discrepancy_type']} | `{item['barcode']}` | "
                f"`{item.get('event_id', '')}` | `{item.get('directory_event_id', '')}` | {root_cause} |"
            )
        if len(report["discrepancies"]) > 30:
            lines.append("")
            lines.append(f"其余 {len(report['discrepancies']) - 30} 条见 `11_discrepancies.csv` 与 SQLite `discrepancy` 表。")
    else:
        lines.append("无差异。")
    lines.append("")
    lines.append("## 复跑与回查")
    lines.append("")
    lines.append("```bash")
    lines.append("python -m ice_core_adjudicator.sample_generator --data-dir data --seed 20261206")
    lines.append("python rebuild_ice_index.py rebuild --data-dir data --output-dir output")
    lines.append("python rebuild_ice_index.py history --barcode IC-9000000032 --db output/ice_core_index.sqlite3")
    lines.append("python -m unittest discover -s tests -v")
    lines.append("```")
    lines.append("")
    lines.append(f"报告规范 JSON SHA-256：`{canonical_report_hash(report)}`")
    lines.append("")
    return "\n".join(lines)
