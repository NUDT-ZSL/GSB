"""Per-batch comparison of expected mirror sets and shadow receipts."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .timeutils import current_utc_iso


def build_consistency_report(
    batches: list[dict[str, Any]],
    records_by_id: dict[str, dict[str, Any]],
    receipts: list[dict[str, Any]],
) -> dict[str, Any]:
    receipt_counts: Counter[str] = Counter()
    receipt_ids_by_message: dict[str, list[str]] = defaultdict(list)
    malformed_receipts: list[dict[str, Any]] = []

    for index, receipt in enumerate(receipts):
        if not isinstance(receipt, dict):
            malformed_receipts.append({"source_index": index, "reason": "receipt must be an object"})
            continue
        message_id = receipt.get("message_id")
        if not isinstance(message_id, str) or not message_id.strip():
            malformed_receipts.append(
                {
                    "source_index": index,
                    "receipt_id": receipt.get("receipt_id"),
                    "reason": "receipt missing message_id",
                }
            )
            continue
        message_id = message_id.strip()
        receipt_counts[message_id] += 1
        receipt_ids_by_message[message_id].append(str(receipt.get("receipt_id") or f"RECEIPT-INDEX-{index:05d}"))

    expected_ids = {message_id for batch in batches for message_id in batch["message_ids"]}
    unexpected_receipt_ids = sorted(message_id for message_id in receipt_counts if message_id not in expected_ids)
    batch_reports: list[dict[str, Any]] = []
    global_first_issue: dict[str, Any] | None = None

    for batch in batches:
        issues: list[dict[str, Any]] = []
        first_inconsistent: dict[str, Any] | None = None
        receipt_record_count = 0

        for message_id in batch["message_ids"]:
            record = records_by_id.get(message_id, {})
            actual_count = receipt_counts.get(message_id, 0)
            receipt_record_count += actual_count
            issue_type = None
            category = None
            message = None

            if actual_count == 0:
                issue_type = "MISSING_RECEIPT"
                category = "missing"
                message = f"批次 {batch['batch_no']} 的消息 {message_id} 缺少影子服务回执"
            elif actual_count > 1:
                issue_type = "DUPLICATE_RECEIPT"
                category = "duplicate"
                message = f"批次 {batch['batch_no']} 的消息 {message_id} 出现 {actual_count} 条影子回执，存在重复"

            if issue_type is not None:
                issue = {
                    "message_id": message_id,
                    "issue_type": issue_type,
                    "category": category,
                    "message": message,
                    "batch_no": batch["batch_no"],
                    "batch_code": batch["batch_code"],
                    "terminal_id": record.get("terminal_id"),
                    "firmware_version": record.get("firmware_version"),
                    "config_digest": record.get("config_digest"),
                    "logical_time": record.get("logical_time"),
                    "mirror_rule_id": record.get("mirror_rule_id"),
                    "expected_receipt_count": 1,
                    "actual_receipt_count": actual_count,
                    "receipt_ids": receipt_ids_by_message.get(message_id, []),
                }
                issues.append(issue)
                if first_inconsistent is None:
                    first_inconsistent = issue
                    if global_first_issue is None:
                        global_first_issue = issue

        missing_count = sum(1 for issue in issues if issue["category"] == "missing")
        duplicate_message_count = sum(1 for issue in issues if issue["category"] == "duplicate")
        duplicate_extra_count = sum(
            issue["actual_receipt_count"] - 1
            for issue in issues
            if issue["category"] == "duplicate"
        )
        batch_reports.append(
            {
                "batch_no": batch["batch_no"],
                "batch_code": batch["batch_code"],
                "status": "CONSISTENT" if not issues else "INCONSISTENT",
                "expected_message_count": batch["message_count"],
                "distinct_received_message_count": sum(
                    1 for message_id in batch["message_ids"] if receipt_counts.get(message_id, 0) > 0
                ),
                "receipt_record_count": receipt_record_count,
                "missing_count": missing_count,
                "duplicate_message_count": duplicate_message_count,
                "duplicate_extra_count": duplicate_extra_count,
                "first_inconsistent_message_id": first_inconsistent["message_id"] if first_inconsistent else None,
                "first_issue_type": first_inconsistent["issue_type"] if first_inconsistent else None,
                "first_category": first_inconsistent["category"] if first_inconsistent else None,
                "first_terminal_id": first_inconsistent["terminal_id"] if first_inconsistent else None,
                "first_inconsistent": first_inconsistent,
                "issues": issues,
            }
        )

    unexpected_receipts = [
        {
            "message_id": message_id,
            "receipt_count": receipt_counts[message_id],
            "receipt_ids": receipt_ids_by_message[message_id],
            "category": "extra_receipt",
            "issue_type": "EXTRA_RECEIPT",
        }
        for message_id in unexpected_receipt_ids
    ]
    has_extra = bool(unexpected_receipts) or bool(malformed_receipts)
    all_consistent = not any(report["status"] == "INCONSISTENT" for report in batch_reports) and not has_extra

    return {
        "generated_at": current_utc_iso(),
        "status": "CONSISTENT" if all_consistent else "INCONSISTENT",
        "all_consistent": all_consistent,
        "batch_reports": batch_reports,
        "unexpected_receipts": unexpected_receipts,
        "malformed_receipts": malformed_receipts,
        "summary": {
            "batch_count": len(batch_reports),
            "consistent_batch_count": sum(1 for report in batch_reports if report["status"] == "CONSISTENT"),
            "inconsistent_batch_count": sum(1 for report in batch_reports if report["status"] == "INCONSISTENT"),
            "missing_message_count": sum(report["missing_count"] for report in batch_reports),
            "duplicate_message_count": sum(report["duplicate_message_count"] for report in batch_reports),
            "duplicate_extra_receipt_count": sum(report["duplicate_extra_count"] for report in batch_reports),
            "unexpected_receipt_message_count": len(unexpected_receipts),
            "malformed_receipt_count": len(malformed_receipts),
            "first_inconsistent": global_first_issue,
        },
    }
