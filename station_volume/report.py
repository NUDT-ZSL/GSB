from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from .format import pretty_json_bytes, write_bytes_atomic


def _write_json(path: Path, value: Any) -> None:
    write_bytes_atomic(path, pretty_json_bytes(value))


def _blocks_by_stripe(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for block in blocks:
        if current is None or current["stripe_no"] != block["stripe_no"]:
            current = {"stripe_no": block["stripe_no"], "blocks": []}
            grouped.append(current)
        current["blocks"].append(
            {
                "block_no": block["block_no"],
                "role": block["role"],
                "physical_offset": block["physical_offset"],
                "write_seq": block["write_seq"],
                "completed": block["completed"],
                "registered_digest": block["registered_digest"],
                "computed_body_digest": block["computed_body_digest"],
                "digest_matches": block["digest_matches"],
                "status": block["status"],
                "silently_damaged": block["silently_damaged"],
                "damage_in_incomplete_stripe": block[
                    "damage_in_incomplete_stripe"
                ],
                "layout_errors": block["layout_errors"],
            }
        )
    return grouped


def _rebuilt_with_content(
    work_dir: Path,
    rebuilt_blocks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for entry in rebuilt_blocks:
        item = dict(entry)
        body_file = entry.get("body_file")
        if body_file:
            body_path = work_dir / body_file
            try:
                content = body_path.read_bytes()
                item["content_base64"] = base64.b64encode(content).decode("ascii")
                item["content_file_bytes"] = len(content)
            except OSError:
                item["content_base64"] = None
                item["content_file_bytes"] = None
        result.append(item)
    return result


def write_reports(work_dir: Path, state: dict[str, Any]) -> list[str]:
    if state["progress"]["status"] != "complete":
        return []
    report_dir = work_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)

    inventory = {
        "layout": state["layout"],
        "summary": state["summary"],
        "incomplete_write_stripes": state["incomplete_write_stripes"],
        "blocks_by_stripe": _blocks_by_stripe(state["blocks"]),
        "write_sequence_view": state["write_sequence_view"],
    }
    _write_json(report_dir / "block_inventory.json", inventory)

    stripe_classification = {
        "summary": state["summary"],
        "incomplete_write_stripes": state["incomplete_write_stripes"],
        "stripes": state["stripes"],
        "stripe_resolution": [
            {
                "stripe_no": stripe["stripe_no"],
                "write_status": stripe["write_status"],
                "damage_class": stripe["damage_class"],
                "recovery_status": stripe["recovery_status"],
                "recovery_reason": stripe["recovery_reason"],
                "healthy_data_block_count": stripe["healthy_data_block_count"],
                "data_block_count": stripe["data_block_count"],
                "damaged_block_positions": stripe["damaged_block_positions"],
                "target_block_positions": stripe["target_block_positions"],
            }
            for stripe in state["stripes"]
        ],
    }
    _write_json(report_dir / "stripe_classification.json", stripe_classification)

    reconstruction = {
        "rebuilt_blocks": _rebuilt_with_content(
            work_dir,
            state["rebuilt_blocks"],
        ),
        "failed_rebuilds": state["failed_rebuilds"],
        "non_rebuild_decisions": [
            {
                "stripe_no": stripe["stripe_no"],
                "damage_class": stripe["damage_class"],
                "recovery_status": stripe["recovery_status"],
                "recovery_reason": stripe["recovery_reason"],
                "target_block_positions": stripe["target_block_positions"],
            }
            for stripe in state["stripes"]
            if stripe["recovery_status"] != "repairable"
        ],
        "rebuilt_block_count": state["stats"]["rebuilt_block_count"],
        "failed_rebuild_count": state["stats"]["failed_rebuild_count"],
        "attempt_count": state["stats"]["rebuild_attempt_count"],
        "reconstruction_read_bytes": state["stats"]["reconstruction_read_bytes"],
        "reconstruction_write_bytes": state["stats"]["reconstruction_write_bytes"],
    }
    _write_json(report_dir / "reconstruction.json", reconstruction)

    _write_json(report_dir / "read_redirect_table.json", state["read_redirect_table"])
    _write_json(
        report_dir / "read_verification.json",
        state["read_verification"],
    )

    summary = {
        "verdict": {
            "all_served_record_contents_unchanged": state["read_verification"][
                "read_content_unchanged_for_all_served_records"
            ],
            "no_unexpected_degraded_failures": state["read_verification"][
                "unexpected_degraded_failure_count"
            ]
            == 0,
            "mapping_boundary_checks_ok": state["read_verification"][
                "mapping_boundary_checks_ok"
            ],
            "state_complete": state["progress"]["status"] == "complete",
        },
        "summary": state["summary"],
        "stats": state["stats"],
    }
    _write_json(report_dir / "summary.json", summary)

    verification_markdown = _verification_markdown(state)
    write_bytes_atomic(report_dir / "read_verification.md", verification_markdown.encode("utf-8"))
    summary_markdown = _summary_markdown(state)
    write_bytes_atomic(report_dir / "summary.md", summary_markdown.encode("utf-8"))
    return [
        "reports/block_inventory.json",
        "reports/stripe_classification.json",
        "reports/reconstruction.json",
        "reports/read_redirect_table.json",
        "reports/read_verification.json",
        "reports/read_verification.md",
        "reports/summary.json",
        "reports/summary.md",
    ]


def _summary_markdown(state: dict[str, Any]) -> str:
    stats = state["stats"]
    verification = state["read_verification"]
    lines = [
        "# 野外测点块卷降级读取报告",
        "",
        "## 结论",
        "",
        f"- 状态：{state['progress']['status']}",
        f"- 已重建块数：{stats['rebuilt_block_count']}",
        f"- 重建尝试数：{stats['rebuild_attempt_count']}",
        f"- 失败重建数：{stats['failed_rebuild_count']}",
        f"- 损坏清单条数：{stats['damage_list_count']}",
        f"- 未完成写入条带数：{stats['incomplete_write_stripe_count']}",
        f"- 成功读请求：{stats['read_success_count']}/{stats['read_request_count']}",
        f"- 预期降级失败：{stats['expected_degraded_failure_count']}",
        f"- 成功读取内容的差异数：{stats['successful_content_mismatch_count']}",
        f"- 成功读取记录键差异数：{stats['successful_key_mismatch_count']}",
        f"- 意外降级失败数：{verification['unexpected_degraded_failure_count']}",
        f"- 条带边界/卷末尾映射检查：{'通过' if verification['mapping_boundary_checks_ok'] else '失败'}",
        "",
        "## 放大统计",
        "",
        f"- 逻辑读请求字节：{stats['logical_requested_read_bytes']}",
        f"- 物理读字节（扫描+重建所需+实际供给）：{stats['physical_read_bytes']}",
        f"- 读放大：{stats['read_amplification']}",
        f"- 重建写入字节：{stats['local_repair_write_bytes']}",
        f"- 写放大：{stats['write_amplification']}",
        f"- 整卷重写字节：{stats['full_volume_rewrite_bytes']}",
        f"- 局部修复/整卷重写写入比：{stats['repair_to_full_volume_write_ratio']}",
        "",
        "说明：单校验块 XOR 布局最多恢复一个数据块丢失；多块数据损坏不会被近似内容顶替。",
        "",
    ]
    return "\n".join(lines)


def _verification_markdown(state: dict[str, Any]) -> str:
    verification = state["read_verification"]
    stats = state["stats"]
    lines = [
        "# 读请求逐读比对报告",
        "",
        f"- 请求总数：{verification['request_count']}",
        f"- 成功内容一致：{verification['result_counts']['matched']}",
        f"- 成功内容不一致：{verification['result_counts']['inconsistent']}",
        f"- 意外降级失败：{verification['result_counts']['unexpected_degraded_failure']}",
        f"- 预期降级失败：{verification['result_counts']['expected_degraded_failure']}",
        f"- 已重建块数：{stats['rebuilt_block_count']}",
        f"- 读放大：{stats['read_amplification']}",
        f"- 写放大：{stats['write_amplification']}",
        "",
        "## 不一致归因",
        "",
    ]
    inconsistencies = (
        verification["content_inconsistencies"]
        + verification["unexpected_failures"]
        + verification["key_sequence_mismatches"]
    )
    if not inconsistencies:
        lines.append("- 无成功读取内容差异，也无意外降级失败。")
    else:
        for item in inconsistencies:
            lines.append(
                f"- `{item['request_id']}`：{item.get('attribution', 'unknown')}"
            )

    lines.extend(
        [
            "",
            "## 预期降级失败",
            "",
        ]
    )
    if not verification["expected_degraded_failures"]:
        lines.append("- 无。")
    else:
        for item in verification["expected_degraded_failures"]:
            lines.append(
                f"- `{item['request_id']}`：stripe {item['stripe_no']} / block "
                f"{item['block_no']}，{item['failure_reason']}"
            )

    lines.extend(
        [
            "",
            "## 逐请求结果",
            "",
            "| 请求 | 偏移 | stripe | block | 来源 | 结果 | 归因 |",
            "|---|---:|---:|---:|---|---|---|",
        ]
    )
    for item in verification["request_checks"]:
        mapping = item.get("actual_mapping") or {}
        lines.append(
            "| {request_id} | {offset} | {stripe_no} | {block_no} | {source} | "
            "{result} | {attribution} |".format(
                request_id=item["request_id"],
                offset=item["offset"],
                stripe_no=mapping.get("stripe_no", ""),
                block_no=mapping.get("block_no", ""),
                source=item["source"],
                result=item["result"],
                attribution=item.get("attribution") or "",
            )
        )
    lines.append("")
    lines.extend(
        [
            "## 映射边界检查",
            "",
            "| 检查 | 偏移 | 预期 | 实际 | 通过 |",
            "|---|---:|---|---|---|",
        ]
    )
    for check in verification["mapping_boundary_checks"]:
        lines.append(
            f"| {check['name']} | {check['offset']} | "
            f"{check['expected']} | {check['actual']} | "
            f"{'是' if check['ok'] else '否'} |"
        )
    lines.append("")
    return "\n".join(lines)

