from __future__ import annotations

import argparse
import json
from typing import Any, Sequence

from outbox_db import (
    atomic_consistency_snapshot,
    connect_database,
    list_instructions,
    list_receipts,
)


class SummaryInvariantError(RuntimeError):
    pass


def deduplicate_receipts(
    receipts: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Keep the first arrived receipt for each (instruction_id, event_seq)."""
    ordered = sorted(receipts, key=lambda item: int(item["receipt_id"]))
    by_key: dict[tuple[str, int], dict[str, Any]] = {}
    confirmations: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []

    for receipt in ordered:
        key = (str(receipt["instruction_id"]), int(receipt["event_seq"]))
        if key not in by_key:
            confirmation = {
                "instruction_id": key[0],
                "event_seq": key[1],
                "station_code": receipt["station_code"],
                "exec_result": receipt["exec_result"],
                "received_at": receipt["received_at"],
                "first_receipt_id": int(receipt["receipt_id"]),
                "receipt_count": 1,
                "duplicate_receipt_ids": [],
            }
            by_key[key] = confirmation
            confirmations.append(confirmation)
            continue

        kept = by_key[key]
        kept["receipt_count"] += 1
        kept["duplicate_receipt_ids"].append(int(receipt["receipt_id"]))
        duplicates.append(
            {
                "instruction_id": key[0],
                "event_seq": key[1],
                "kept_receipt_id": kept["first_receipt_id"],
                "duplicate_receipt_id": int(receipt["receipt_id"]),
                "kept_exec_result": kept["exec_result"],
                "ignored_exec_result": receipt["exec_result"],
                "kept_station_code": kept["station_code"],
                "duplicate_station_code": receipt["station_code"],
            }
        )

    return {
        "raw_receipt_count": len(ordered),
        "deduplicated_count": len(confirmations),
        "duplicate_count": len(duplicates),
        "confirmations": confirmations,
        "duplicates": duplicates,
    }


def _raw_receipts_by_key(
    receipts: Sequence[dict[str, Any]],
) -> dict[tuple[str, int], list[dict[str, Any]]]:
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for receipt in sorted(
        receipts,
        key=lambda item: int(item["receipt_id"]),
    ):
        key = (str(receipt["instruction_id"]), int(receipt["event_seq"]))
        grouped.setdefault(key, []).append(receipt)
    return grouped


def check_consistency(database: str) -> dict[str, Any]:
    instructions = list_instructions(database)
    receipts = list_receipts(database)
    dedup = deduplicate_receipts(receipts)
    receipts_by_key = _raw_receipts_by_key(receipts)
    atomic_snapshot = atomic_consistency_snapshot(database)

    connection = connect_database(database)
    try:
        outbox_rows = connection.execute(
            """
            SELECT position, instruction_id, event_seq, send_status, payload
            FROM outbox_events
            ORDER BY position
            """
        ).fetchall()
        state_row = connection.execute(
            "SELECT last_sent_position FROM publisher_state WHERE singleton_id = 1"
        ).fetchone()
    finally:
        connection.close()

    outbox_by_instruction = {
        str(row["instruction_id"]): dict(row) for row in outbox_rows
    }
    checkpoint = int(state_row["last_sent_position"]) if state_row else 0
    instruction_keys = {
        (str(item["instruction_id"]), int(item["event_seq"]))
        for item in instructions
    }

    all_receipt_ids = {int(item["receipt_id"]) for item in receipts}
    dedup_receipt_ids = {
        int(item["first_receipt_id"]) for item in dedup["confirmations"]
    }
    duplicate_receipt_ids = all_receipt_ids - dedup_receipt_ids

    unreached: list[dict[str, Any]] = []
    inconsistent: list[dict[str, Any]] = []
    by_type: dict[str, int] = {}

    for instruction in instructions:
        instruction_id = str(instruction["instruction_id"])
        event_seq = int(instruction["event_seq"])
        event = outbox_by_instruction.get(instruction_id)
        key = (instruction_id, event_seq)
        key_receipts = receipts_by_key.get(key, [])
        send_status = event["send_status"] if event is not None else None
        issue_type: str | None = None

        if event is None:
            issue_type = "事件缺失"
        elif int(event["event_seq"]) != event_seq:
            issue_type = "事件序号不一致"
        elif send_status != "已发送":
            issue_type = "未发送"
        elif not key_receipts:
            issue_type = "发送无回执"
        elif len(key_receipts) > 1:
            issue_type = "回执重复"
        elif str(key_receipts[0]["station_code"]) != str(
            instruction["station_code"]
        ):
            issue_type = "回执站场不匹配"

        if issue_type is None:
            continue

        item = {
            "instruction_id": instruction_id,
            "event_seq": event_seq,
            "pipeline_section": instruction["pipeline_section"],
            "station_code": instruction["station_code"],
            "position": int(event["position"]) if event is not None else None,
            "send_status": send_status,
            "receipt_count": len(key_receipts),
            "first_exec_result": (
                key_receipts[0]["exec_result"] if key_receipts else None
            ),
            "issue_type": issue_type,
        }
        inconsistent.append(item)
        by_type[issue_type] = by_type.get(issue_type, 0) + 1
        if issue_type in {"事件缺失", "未发送", "发送无回执"}:
            unreached.append(item)

    orphan_receipts = [
        {
            "receipt_id": int(receipt["receipt_id"]),
            "instruction_id": receipt["instruction_id"],
            "event_seq": int(receipt["event_seq"]),
            "reason": "指令库中不存在该指令号/事件序号",
        }
        for receipt in receipts
        if (str(receipt["instruction_id"]), int(receipt["event_seq"]))
        not in instruction_keys
    ]

    unsent_positions = sorted(
        int(row["position"])
        for row in outbox_rows
        if row["send_status"] == "未发送"
    )
    sent_positions = sorted(
        int(row["position"])
        for row in outbox_rows
        if row["send_status"] == "已发送"
    )
    unsent_at_or_before_checkpoint = [
        position for position in unsent_positions if position <= checkpoint
    ]
    sent_after_checkpoint = [
        position for position in sent_positions if position > checkpoint
    ]
    checkpoint_consistent = not (
        unsent_at_or_before_checkpoint or sent_after_checkpoint
    )

    first_inconsistent = inconsistent[0] if inconsistent else None
    all_consistent = (
        not inconsistent
        and not orphan_receipts
        and checkpoint_consistent
        and atomic_snapshot["matched"]
    )

    return {
        "instruction_count": len(instructions),
        "outbox_event_count": len(outbox_rows),
        "sent_event_count": len(sent_positions),
        "unsent_event_count": len(unsent_positions),
        "raw_receipt_count": len(receipts),
        "unique_receipt_count": len(dedup["confirmations"]),
        "duplicate_receipt_count": len(duplicate_receipt_ids),
        "last_sent_position": checkpoint,
        "sent_positions": sent_positions,
        "unsent_positions": unsent_positions,
        "unsent_at_or_before_checkpoint": unsent_at_or_before_checkpoint,
        "sent_after_checkpoint": sent_after_checkpoint,
        "checkpoint_consistent": checkpoint_consistent,
        "atomic_tables_matched": atomic_snapshot["matched"],
        "unreached": unreached,
        "inconsistent": inconsistent,
        "inconsistent_by_type": dict(sorted(by_type.items())),
        "first_inconsistent_instruction_id": (
            first_inconsistent["instruction_id"]
            if first_inconsistent is not None
            else None
        ),
        "first_inconsistent": first_inconsistent,
        "orphan_receipts": orphan_receipts,
        "all_consistent": all_consistent,
    }


def summarize_delivery(database: str) -> dict[str, Any]:
    connection = connect_database(database)
    try:
        rows = connection.execute(
            """
            WITH dedup AS (
                SELECT
                    instruction_id,
                    event_seq,
                    MIN(receipt_id) AS first_receipt_id
                FROM station_receipts
                GROUP BY instruction_id, event_seq
            )
            SELECT
                i.pipeline_section,
                i.station_code,
                COUNT(*) AS submitted_count,
                SUM(
                    CASE WHEN o.send_status = '已发送' THEN 1 ELSE 0 END
                ) AS sent_event_count,
                SUM(
                    CASE
                        WHEN o.send_status = '已发送'
                         AND d.first_receipt_id IS NOT NULL
                        THEN 1
                        ELSE 0
                    END
                ) AS confirmed_receipt_count
            FROM instructions AS i
            LEFT JOIN outbox_events AS o
                ON o.instruction_id = i.instruction_id
            LEFT JOIN dedup AS d
                ON d.instruction_id = i.instruction_id
               AND d.event_seq = i.event_seq
            GROUP BY i.pipeline_section, i.station_code
            ORDER BY i.pipeline_section, i.station_code
            """
        ).fetchall()
    finally:
        connection.close()

    summary_rows = [
        {
            "pipeline_section": row["pipeline_section"],
            "station_code": row["station_code"],
            "submitted_count": int(row["submitted_count"]),
            "sent_event_count": int(row["sent_event_count"] or 0),
            "confirmed_receipt_count": int(
                row["confirmed_receipt_count"] or 0
            ),
        }
        for row in rows
    ]
    for row in summary_rows:
        if not (
            row["confirmed_receipt_count"]
            <= row["sent_event_count"]
            <= row["submitted_count"]
        ):
            raise SummaryInvariantError(
                "汇总违反 confirmed <= sent <= submitted: "
                f"{row}"
            )

    return {
        "rows": summary_rows,
        "totals": {
            "submitted_count": sum(
                row["submitted_count"] for row in summary_rows
            ),
            "sent_event_count": sum(
                row["sent_event_count"] for row in summary_rows
            ),
            "confirmed_receipt_count": sum(
                row["confirmed_receipt_count"] for row in summary_rows
            ),
        },
        "invariant_holds": all(
            row["confirmed_receipt_count"]
            <= row["sent_event_count"]
            <= row["submitted_count"]
            for row in summary_rows
        ),
    }


def verify_database(database: str) -> dict[str, Any]:
    receipts = list_receipts(database)
    return {
        "receipt_deduplication": deduplicate_receipts(receipts),
        "consistency": check_consistency(database),
        "summary": summarize_delivery(database),
    }


def render_receipts_report(dedup: dict[str, Any]) -> str:
    lines = ["去重后的站场执行确认清单"]
    for item in dedup["confirmations"]:
        lines.append(
            f"{item['instruction_id']} | event_seq={item['event_seq']} | "
            f"station={item['station_code']} | "
            f"exec_result={item['exec_result']} | "
            f"first_receipt_id={item['first_receipt_id']} | "
            f"receipt_count={item['receipt_count']}"
        )
    lines.extend(
        [
            (
                f"原始回执={dedup['raw_receipt_count']} "
                f"去重确认={dedup['deduplicated_count']} "
                f"重复={dedup['duplicate_count']}"
            ),
            "重复回执识别结果",
        ]
    )
    for item in dedup["duplicates"]:
        lines.append(
            f"{item['instruction_id']} | event_seq={item['event_seq']} | "
            f"保留={item['kept_receipt_id']}("
            f"{item['kept_exec_result']}) | "
            f"忽略={item['duplicate_receipt_id']}("
            f"{item['ignored_exec_result']})"
        )
    return "\n".join(lines)


def render_consistency_report(consistency: dict[str, Any]) -> str:
    lines = [
        "三端一致性核对",
        (
            f"指令={consistency['instruction_count']} "
            f"出站事件={consistency['outbox_event_count']} "
            f"已发送={consistency['sent_event_count']} "
            f"原始回执={consistency['raw_receipt_count']} "
            f"唯一回执={consistency['unique_receipt_count']} "
            f"重复回执={consistency['duplicate_receipt_count']}"
        ),
        f"已发送位点={consistency['last_sent_position']}",
        (
            "不一致类型计数: "
            f"{consistency['inconsistent_by_type'] or '{}'}"
        ),
        (
            "首个不一致指令号: "
            f"{consistency['first_inconsistent_instruction_id']}"
        ),
        "未送达指令清单",
    ]
    if consistency["unreached"]:
        for item in consistency["unreached"]:
            lines.append(
                f"{item['instruction_id']} | event_seq={item['event_seq']} | "
                f"type={item['issue_type']}"
            )
    else:
        lines.append("(空)")

    lines.append("全部不一致清单")
    if consistency["inconsistent"]:
        for item in consistency["inconsistent"]:
            lines.append(
                f"{item['instruction_id']} | event_seq={item['event_seq']} | "
                f"type={item['issue_type']} | receipt_count="
                f"{item['receipt_count']}"
            )
    else:
        lines.append("(空)")
    lines.append(f"all_consistent={consistency['all_consistent']}")
    return "\n".join(lines)


def render_summary_report(summary: dict[str, Any]) -> str:
    lines = [
        "按管线区段与站场汇总",
        (
            "pipeline_section | station_code | submitted | sent | confirmed"
        ),
    ]
    for row in summary["rows"]:
        lines.append(
            f"{row['pipeline_section']} | {row['station_code']} | "
            f"{row['submitted_count']} | {row['sent_event_count']} | "
            f"{row['confirmed_receipt_count']}"
        )
    totals = summary["totals"]
    lines.append(
        f"合计 | - | {totals['submitted_count']} | "
        f"{totals['sent_event_count']} | "
        f"{totals['confirmed_receipt_count']}"
    )
    lines.append(f"invariant_holds={summary['invariant_holds']}")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Outbox 回执去重、三端一致性与送达摘要核对入口"
    )
    parser.add_argument("--db", default="outbox.db")
    parser.add_argument(
        "--section",
        choices=("all", "receipts", "consistency", "summary"),
        default="all",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--fail-on-inconsistent", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = verify_database(args.db)

    if args.section == "all":
        selected: Any = report
        if args.json:
            print(
                json.dumps(
                    selected,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(render_receipts_report(report["receipt_deduplication"]))
            print()
            print(render_consistency_report(report["consistency"]))
            print()
            print(render_summary_report(report["summary"]))
    elif args.section == "receipts":
        selected = report["receipt_deduplication"]
        print(
            json.dumps(
                selected,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            if args.json
            else render_receipts_report(selected)
        )
    elif args.section == "consistency":
        selected = report["consistency"]
        print(
            json.dumps(
                selected,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            if args.json
            else render_consistency_report(selected)
        )
    else:
        selected = report["summary"]
        print(
            json.dumps(
                selected,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            if args.json
            else render_summary_report(selected)
        )

    if args.fail_on_inconsistent and not report["consistency"]["all_consistent"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
