"""完整性审计报告：按文件与批次汇总，并提供块级记录复算校验。"""

import os

from . import manifest
from . import store

STATUS_LABELS = {
    manifest.STATUS_OK: "完好",
    manifest.STATUS_CORRUPTED: "损坏",
    manifest.STATUS_LENGTH_MISMATCH: "长度不符",
}

OUTCOME_LABELS = {
    manifest.OUTCOME_FULLY_RECOVERED: "完全恢复",
    manifest.OUTCOME_PARTIALLY_RECOVERED: "部分恢复",
    manifest.OUTCOME_FAILED: "修复失败",
}

METHOD_LABELS = {
    manifest.METHOD_ERASURE: "条带纠删",
    manifest.METHOD_MIRROR: "镜像副本回退",
}


def build_report(manifest_doc, records):
    """由块级文件记录构造审计报告（机器可读结构）。"""
    file_summaries = []
    batch_totals = _empty_totals()

    for record in records:
        summary = _summarize_file(record)
        file_summaries.append(summary)
        _merge_totals(batch_totals, summary["totals"])

    expected_files = [entry["file_name"] for entry in manifest_doc["files"]]
    recorded_files = [record["file_name"] for record in records]
    recompute_check = _recompute_check(file_summaries)

    return {
        "schema_version": manifest.SCHEMA_VERSION,
        "batch_id": manifest_doc["batch_id"],
        "seed": manifest_doc["seed"],
        "file_count": len(expected_files),
        "recorded_file_count": len(records),
        "pending_files": [
            name for name in expected_files if name not in set(recorded_files)
        ],
        "files": file_summaries,
        "batch_totals": batch_totals,
        "recompute_check": recompute_check,
    }


def _summarize_file(record):
    inspection = record["inspection"]
    repair = record["repair"]
    block_repairs = repair["block_repairs"]

    success_repairs = [item for item in block_repairs if item["success"]]
    failed_repairs = [item for item in block_repairs if not item["success"]]
    failure_reasons = sorted(
        {
            item["failure_reason"]
            for item in failed_repairs
            if item["failure_reason"]
        }
    )
    length_mismatch = inspection["status"] == manifest.STATUS_LENGTH_MISMATCH

    totals = {
        "total_blocks": inspection["block_count"],
        "corrupted_blocks": len(inspection["corrupted_blocks"]),
        "repair_success_blocks": len(success_repairs),
        "repair_failed_blocks": len(failed_repairs),
        "length_mismatch_files": 1 if length_mismatch else 0,
        "fully_recovered_files": 0,
        "partially_recovered_files": 0,
        "repair_failed_files": 0,
    }
    outcome_key = repair["outcome"]
    totals[
        {
            manifest.OUTCOME_FULLY_RECOVERED: "fully_recovered_files",
            manifest.OUTCOME_PARTIALLY_RECOVERED: "partially_recovered_files",
            manifest.OUTCOME_FAILED: "repair_failed_files",
        }[outcome_key]
    ] = 1

    return {
        "file_name": record["file_name"],
        "batch_id": record["batch_id"],
        "inspection_status": inspection["status"],
        "inspection_status_label": STATUS_LABELS[inspection["status"]],
        "outcome": outcome_key,
        "outcome_label": OUTCOME_LABELS[outcome_key],
        "expected_length": inspection["expected_length"],
        "actual_length": inspection["actual_length"],
        "totals": totals,
        "corrupted_blocks": inspection["corrupted_blocks"],
        "block_repairs": block_repairs,
        "stripe_results": repair["stripe_results"],
        "failure_reasons": failure_reasons,
        "final_inspection": repair["final_inspection"],
    }


def _recompute_check(file_summaries):
    """从块级记录逐条复算汇总，并与文件级 totals 比对。"""
    per_file = []
    for summary in file_summaries:
        repairs = summary["block_repairs"]
        recomputed = {
            "corrupted_blocks": len(summary["corrupted_blocks"]),
            "repair_success_blocks": sum(1 for item in repairs if item["success"]),
            "repair_failed_blocks": sum(1 for item in repairs if not item["success"]),
        }
        consistent = (
            recomputed["corrupted_blocks"]
            == summary["totals"]["corrupted_blocks"]
            and recomputed["repair_success_blocks"]
            == summary["totals"]["repair_success_blocks"]
            and recomputed["repair_failed_blocks"]
            == summary["totals"]["repair_failed_blocks"]
            and recomputed["corrupted_blocks"]
            == recomputed["repair_success_blocks"]
            + recomputed["repair_failed_blocks"]
        )
        per_file.append(
            {
                "file_name": summary["file_name"],
                "recomputed": recomputed,
                "consistent": consistent,
            }
        )
    return {
        "all_consistent": all(item["consistent"] for item in per_file),
        "per_file": per_file,
    }


def _empty_totals():
    return {
        "total_blocks": 0,
        "corrupted_blocks": 0,
        "repair_success_blocks": 0,
        "repair_failed_blocks": 0,
        "length_mismatch_files": 0,
        "fully_recovered_files": 0,
        "partially_recovered_files": 0,
        "repair_failed_files": 0,
    }


def _merge_totals(target, source):
    for key, value in source.items():
        target[key] += value


def render_text(report):
    """渲染人类可读的中文审计报告文本。"""
    lines = [
        "支付清算备份集完整性巡检与修复审计报告",
        "=" * 44,
        "批次: %s    种子: %s" % (report["batch_id"], report["seed"]),
        "文件总数: %d    已出具记录: %d    待处理: %d"
        % (
            report["file_count"],
            report["recorded_file_count"],
            len(report["pending_files"]),
        ),
        "",
        "一、文件级明细",
        "-" * 44,
    ]
    for summary in report["files"]:
        totals = summary["totals"]
        lines.append(
            "[%s] %s  巡检=%s  结论=%s"
            % (
                summary["batch_id"],
                summary["file_name"],
                summary["inspection_status_label"],
                summary["outcome_label"],
            )
        )
        lines.append(
            "    总块数=%d 损坏块=%d 修复成功=%d 修复失败=%d 长度=%s/%s"
            % (
                totals["total_blocks"],
                totals["corrupted_blocks"],
                totals["repair_success_blocks"],
                totals["repair_failed_blocks"],
                summary["actual_length"],
                summary["expected_length"],
            )
        )
        for block in summary["corrupted_blocks"]:
            lines.append(
                "    损坏块 #%d 条带#%d 偏移=%d 期望CRC=%08x 实际CRC=%08x"
                % (
                    block["block_index"],
                    block["stripe_index"],
                    block["byte_offset"],
                    block["expected_crc32c"],
                    block["actual_crc32c"],
                )
            )
        for item in summary["block_repairs"]:
            status = "成功" if item["success"] else "失败"
            lines.append(
                "    块 #%d 修复%s 方式=%s%s"
                % (
                    item["block_index"],
                    status,
                    METHOD_LABELS[item["method"]],
                    (" 原因=" + item["failure_reason"])
                    if item["failure_reason"]
                    else "",
                )
            )
        for reason in summary["failure_reasons"]:
            lines.append("    失败原因: " + reason)

    totals = report["batch_totals"]
    lines += [
        "",
        "二、批次汇总",
        "-" * 44,
        "总块数: %d" % totals["total_blocks"],
        "损坏块数: %d" % totals["corrupted_blocks"],
        "修复成功块数: %d" % totals["repair_success_blocks"],
        "修复失败块数: %d" % totals["repair_failed_blocks"],
        "长度不符文件数: %d" % totals["length_mismatch_files"],
        "完全恢复文件数: %d" % totals["fully_recovered_files"],
        "部分恢复文件数: %d" % totals["partially_recovered_files"],
        "修复失败文件数: %d" % totals["repair_failed_files"],
        "",
        "三、块级记录复算校验",
        "-" * 44,
        "复算一致: %s"
        % ("是" if report["recompute_check"]["all_consistent"] else "否"),
    ]
    for item in report["recompute_check"]["per_file"]:
        lines.append(
            "    %s: 一致=%s 复算=%s"
            % (
                item["file_name"],
                "是" if item["consistent"] else "否",
                item["recomputed"],
            )
        )
    if report["pending_files"]:
        lines += ["", "警告: 存在尚未完成巡检修复的文件: %s"
                  % ", ".join(report["pending_files"])]
    return "\n".join(lines) + "\n"


def write_report(root, batch_id):
    """加载全部记录，生成 JSON 与文本审计报告并原子落盘。"""
    manifest_doc, records = store.load_all_records(root, batch_id)
    report = build_report(manifest_doc, records)
    manifest.dump_json(report, manifest.report_json_path(root, batch_id))
    text_path = manifest.report_text_path(root, batch_id)
    manifest.ensure_dir(os.path.dirname(text_path))
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write(render_text(report))
    return report, text_path
