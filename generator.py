from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from models import DispatchInstruction, StationReceipt


PIPELINE_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("西气东输一线-甘宁段", ("GS-101", "GS-102", "GS-103")),
    ("西气东输二线-宁陕段", ("NS-201", "NS-202", "NS-203")),
    ("西部原油管道-河西段", ("HX-301", "HX-302", "HX-303")),
    ("川气东送-鄂西段", ("EX-401", "EX-402", "EX-403")),
)

ACTION_TYPES: tuple[str, ...] = (
    "调峰增输",
    "分输",
    "流程切换",
    "压力平衡",
)

TARGET_FLOWS_M3H: tuple[int, ...] = tuple(range(100, 1201, 25))

OPERATORS: tuple[str, ...] = (
    "调度员-张岚",
    "调度员-李轲",
    "调度员-王宁",
    "调度员-赵川",
)

BASE_EFFECTIVE_TIME = datetime(
    2026, 3, 1, 8, 0, 0, tzinfo=timezone(timedelta(hours=8))
)

INSTRUCTION_FIELDS: tuple[str, ...] = (
    "instruction_id",
    "event_seq",
    "pipeline_section",
    "station_code",
    "action_type",
    "target_flow_m3h",
    "effective_at",
    "operator",
)

RECEIPT_FIELDS: tuple[str, ...] = (
    "instruction_id",
    "event_seq",
    "station_code",
    "exec_result",
    "received_at",
)

RECEIPT_BASE_TIME = datetime(
    2026, 3, 1, 9, 0, 0, tzinfo=timezone(timedelta(hours=8))
)


def _validate_seed(seed: int) -> None:
    if not 0 <= seed <= 2_147_483_647:
        raise ValueError("seed 必须在 0..2147483647 之间")


def generate_instructions(seed: int, count: int) -> list[DispatchInstruction]:
    """Generate the exact fixed-seed instruction stream.

    Selection order per record is fixed and documented in README.md:
    section, station, action, target flow, effective-time jitter, operator.
    """
    _validate_seed(seed)
    if not 1 <= count <= 9999:
        raise ValueError("指令条数必须在 1..9999 之间")

    rng = random.Random(seed)
    instructions: list[DispatchInstruction] = []
    for event_seq in range(1, count + 1):
        section_index = rng.randrange(len(PIPELINE_SECTIONS))
        section_name, station_codes = PIPELINE_SECTIONS[section_index]
        station_code = station_codes[rng.randrange(len(station_codes))]
        action_type = ACTION_TYPES[rng.randrange(len(ACTION_TYPES))]
        target_flow = TARGET_FLOWS_M3H[
            rng.randrange(len(TARGET_FLOWS_M3H))
        ]
        jitter_minutes = rng.randrange(0, 10)
        operator = OPERATORS[rng.randrange(len(OPERATORS))]

        effective_at = BASE_EFFECTIVE_TIME + timedelta(
            minutes=15 * (event_seq - 1) + jitter_minutes
        )
        instructions.append(
            DispatchInstruction(
                instruction_id=f"CMD-{seed:010d}-{event_seq:04d}",
                event_seq=event_seq,
                pipeline_section=section_name,
                station_code=station_code,
                action_type=action_type,
                target_flow_m3h=target_flow,
                effective_at=effective_at.isoformat(timespec="seconds"),
                operator=operator,
            )
        )
    return instructions


def instruction_json_line(instruction: DispatchInstruction) -> str:
    return json.dumps(
        instruction.to_dict(),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def canonical_event_payload(instruction: DispatchInstruction) -> str:
    return json.dumps(
        instruction.event_payload(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def generate_receipts(
    seed: int,
    sent_events: Sequence[dict[str, Any]],
    *,
    duplicate_count: int = 0,
    shuffle: bool = False,
    omit_event_seqs: Iterable[int] = (),
    duplicate_exec_result: str | None = None,
) -> list[StationReceipt]:
    """Build deterministic station acks from already-sent outbox events.

    Duplicates deliberately append a second message with the same
    (instruction_id, event_seq) key. The generator can also shuffle messages
    to model out-of-order arrival. ``receipt_id`` remains the arrival order in
    SQLite, and deduplication keeps the first arrived result.
    """
    _validate_seed(seed)
    if duplicate_count < 0:
        raise ValueError("duplicate_count 不能为负数")

    omitted = {int(seq) for seq in omit_event_seqs}
    rng = random.Random(seed ^ 0x5EEDC0DE)
    raw: list[dict[str, Any]] = []

    ordered_events = sorted(sent_events, key=lambda event: int(event["position"]))
    for event in ordered_events:
        payload = event["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        event_seq = int(payload["event_seq"])
        if event_seq in omitted:
            continue
        raw.append(
            {
                "instruction_id": payload["instruction_id"],
                "event_seq": event_seq,
                "station_code": payload["station_code"],
                "exec_result": "成功",
            }
        )

    if raw and duplicate_count:
        for _ in range(duplicate_count):
            source = raw[rng.randrange(len(raw))]
            duplicate = dict(source)
            if duplicate_exec_result is not None:
                duplicate["exec_result"] = duplicate_exec_result
            raw.append(duplicate)

    if shuffle:
        rng.shuffle(raw)

    receipts: list[StationReceipt] = []
    for arrival_index, item in enumerate(raw):
        received_at = RECEIPT_BASE_TIME + timedelta(seconds=arrival_index)
        receipts.append(
            StationReceipt(
                instruction_id=item["instruction_id"],
                event_seq=int(item["event_seq"]),
                station_code=item["station_code"],
                exec_result=item["exec_result"],
                received_at=received_at.isoformat(timespec="seconds"),
            )
        )
    return receipts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="确定性调度指令流生成器（JSONL 或 SQLite）"
    )
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("jsonl", "sqlite"),
        default="jsonl",
    )
    parser.add_argument("--db", default="outbox.db")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--rollback-event-seq", type=int, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    instructions = generate_instructions(args.seed, args.count)
    if args.output_format == "jsonl":
        for instruction in instructions:
            print(instruction_json_line(instruction))
        return 0

    from outbox_db import (
        atomic_consistency_snapshot,
        ingest_instructions,
        initialize_database,
        render_atomic_report,
    )

    initialize_database(args.db, reset=args.reset)
    report = ingest_instructions(
        args.db,
        instructions,
        rollback_event_seq=args.rollback_event_seq,
    )
    snapshot = atomic_consistency_snapshot(args.db)
    print(render_atomic_report(report, snapshot))
    return 0 if snapshot["matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
