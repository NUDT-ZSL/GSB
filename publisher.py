from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Sequence

from outbox_db import (
    connect_database,
    transaction,
)
from models import DeliveryResult
from station import MockStationTerminal


class OutboxInvariantError(RuntimeError):
    pass


@dataclass
class PublishReport:
    initial_checkpoint: int
    started_from_position: int | None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    successful_positions: list[int] = field(default_factory=list)
    failed_position: int | None = None
    interrupted_at_position: int | None = None
    final_checkpoint: int = 0
    sent_positions: list[int] = field(default_factory=list)
    pending_positions: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_checkpoint": self.initial_checkpoint,
            "started_from_position": self.started_from_position,
            "attempts": self.attempts,
            "successful_positions": self.successful_positions,
            "failed_position": self.failed_position,
            "interrupted_at_position": self.interrupted_at_position,
            "final_checkpoint": self.final_checkpoint,
            "sent_positions": self.sent_positions,
            "pending_positions": self.pending_positions,
            "completed": not self.pending_positions,
        }


def _read_checkpoint(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT last_sent_position FROM publisher_state WHERE singleton_id = 1"
    ).fetchone()
    if row is None:
        raise OutboxInvariantError("publisher_state 缺少 singleton 行")
    return int(row[0])


def _first_unsent(connection: sqlite3.Connection) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT position, event_seq, instruction_id, payload, send_status
        FROM outbox_events
        WHERE send_status = '未发送'
        ORDER BY position
        LIMIT 1
        """
    ).fetchone()


def _pending_positions(connection: sqlite3.Connection) -> list[int]:
    rows = connection.execute(
        """
        SELECT position
        FROM outbox_events
        WHERE send_status = '未发送'
        ORDER BY position
        """
    ).fetchall()
    return [int(row[0]) for row in rows]


def _sent_positions(connection: sqlite3.Connection) -> list[int]:
    rows = connection.execute(
        """
        SELECT position
        FROM outbox_events
        WHERE send_status = '已发送'
        ORDER BY position
        """
    ).fetchall()
    return [int(row[0]) for row in rows]


def _attempt_no(
    connection: sqlite3.Connection,
    outbox_position: int,
) -> int:
    row = connection.execute(
        """
        SELECT COALESCE(MAX(attempt_no), 0) + 1
        FROM publish_attempts
        WHERE outbox_position = ?
        """,
        (outbox_position,),
    ).fetchone()
    return int(row[0])


def _validate_checkpoint(
    connection: sqlite3.Connection,
    checkpoint: int,
    first_unsent: sqlite3.Row | None,
) -> None:
    skipped = connection.execute(
        """
        SELECT position
        FROM outbox_events
        WHERE position <= ? AND send_status = '未发送'
        ORDER BY position
        """,
        (checkpoint,),
    ).fetchall()
    if skipped:
        raise OutboxInvariantError(
            "已发送位点越过未发送事件，禁止跳过: "
            f"checkpoint={checkpoint}, "
            f"skipped={[int(row[0]) for row in skipped]}"
        )
    if first_unsent is not None and int(first_unsent["position"]) <= checkpoint:
        raise OutboxInvariantError(
            f"下一条未发送位点 {first_unsent['position']} 不大于已发送位点 "
            f"{checkpoint}"
        )

    lagging_sent = connection.execute(
        """
        SELECT position
        FROM outbox_events
        WHERE send_status = '已发送' AND position > ?
        ORDER BY position
        LIMIT 1
        """,
        (checkpoint,),
    ).fetchone()
    if lagging_sent is not None:
        raise OutboxInvariantError(
            f"存在已发送但位点未推进的事件: {int(lagging_sent[0])}"
        )


def publish_pending(
    database: str,
    station: MockStationTerminal,
    *,
    interrupt_after: int | None = None,
) -> PublishReport:
    """Publish first-unsent events in position order until empty/fail/interrupt."""
    if interrupt_after is not None and interrupt_after < 1:
        raise ValueError("interrupt_after 必须 >= 1")

    connection = connect_database(database)
    report = PublishReport(initial_checkpoint=0, started_from_position=None)
    try:
        report.initial_checkpoint = _read_checkpoint(connection)
        first_unsent = _first_unsent(connection)
        _validate_checkpoint(
            connection,
            report.initial_checkpoint,
            first_unsent,
        )
        report.started_from_position = (
            int(first_unsent["position"]) if first_unsent is not None else None
        )

        while True:
            event = _first_unsent(connection)
            if event is None:
                break

            checkpoint_before = _read_checkpoint(connection)
            _validate_checkpoint(connection, checkpoint_before, event)
            position = int(event["position"])
            event_seq = int(event["event_seq"])
            instruction_id = str(event["instruction_id"])
            payload = json.loads(event["payload"])
            attempt_no = _attempt_no(connection, position)
            event_for_station = {
                "position": position,
                "event_seq": event_seq,
                "instruction_id": instruction_id,
                "payload": payload,
            }

            try:
                delivery = station.deliver(event_for_station, attempt_no)
            except Exception as exc:  # A station-side exception counts as a failure.
                delivery = DeliveryResult(
                    accepted=False,
                    receipt=None,
                    detail=f"模拟站场调用异常: {exc}",
                )

            if delivery.accepted:
                with transaction(connection):
                    updated = connection.execute(
                        """
                        UPDATE outbox_events
                        SET send_status = '已发送'
                        WHERE position = ?
                          AND send_status = '未发送'
                        """,
                        (position,),
                    )
                    if updated.rowcount != 1:
                        raise OutboxInvariantError(
                            f"位点 {position} 状态标记失败"
                        )
                    advanced = connection.execute(
                        """
                        UPDATE publisher_state
                        SET last_sent_position = ?
                        WHERE singleton_id = 1
                          AND last_sent_position < ?
                        """,
                        (position, position),
                    )
                    if advanced.rowcount != 1:
                        raise OutboxInvariantError(
                            f"位点 {position} 推进失败，当前位点 "
                            f"{_read_checkpoint(connection)}"
                        )
                    connection.execute(
                        """
                        INSERT INTO publish_attempts (
                            outbox_position,
                            event_seq,
                            instruction_id,
                            attempt_no,
                            result,
                            detail
                        ) VALUES (?, ?, ?, ?, '成功', ?)
                        """,
                        (
                            position,
                            event_seq,
                            instruction_id,
                            attempt_no,
                            delivery.detail,
                        ),
                    )

                checkpoint_after = position
                report.successful_positions.append(position)
                report.attempts.append(
                    {
                        "position": position,
                        "event_seq": event_seq,
                        "instruction_id": instruction_id,
                        "attempt_no": attempt_no,
                        "result": "成功",
                        "checkpoint_before": checkpoint_before,
                        "checkpoint_after": checkpoint_after,
                        "detail": delivery.detail,
                    }
                )

                if (
                    interrupt_after is not None
                    and len(report.successful_positions) >= interrupt_after
                ):
                    report.interrupted_at_position = position
                    break
                continue

            with transaction(connection):
                connection.execute(
                    """
                    INSERT INTO publish_attempts (
                        outbox_position,
                        event_seq,
                        instruction_id,
                        attempt_no,
                        result,
                        detail
                    ) VALUES (?, ?, ?, ?, '失败', ?)
                    """,
                    (
                        position,
                        event_seq,
                        instruction_id,
                        attempt_no,
                        delivery.detail,
                    ),
                )
            report.failed_position = position
            report.attempts.append(
                {
                    "position": position,
                    "event_seq": event_seq,
                    "instruction_id": instruction_id,
                    "attempt_no": attempt_no,
                    "result": "失败",
                    "checkpoint_before": checkpoint_before,
                    "checkpoint_after": checkpoint_before,
                    "detail": delivery.detail,
                }
            )
            break

        report.final_checkpoint = _read_checkpoint(connection)
        report.sent_positions = _sent_positions(connection)
        report.pending_positions = _pending_positions(connection)

        if report.successful_positions != sorted(
            set(report.successful_positions)
        ):
            raise OutboxInvariantError("本次发布位点不是严格递增序列")

        if report.pending_positions and report.final_checkpoint >= min(
            report.pending_positions
        ):
            raise OutboxInvariantError(
                "最终已发送位点越过了待发送事件"
            )
        return report
    finally:
        connection.close()


def render_publish_report(report: PublishReport) -> str:
    lines = [
        (
            f"发布起点: checkpoint={report.initial_checkpoint} "
            f"first_unsent={report.started_from_position}"
        )
    ]
    for attempt in report.attempts:
        lines.append(
            f"position={attempt['position']} "
            f"instruction_id={attempt['instruction_id']} "
            f"event_seq={attempt['event_seq']} "
            f"attempt={attempt['attempt_no']} "
            f"result={attempt['result']} "
            f"checkpoint {attempt['checkpoint_before']}"
            f"->{attempt['checkpoint_after']} "
            f"detail={attempt['detail']}"
        )
    if report.failed_position is not None:
        lines.append(f"失败位置: {report.failed_position}")
    if report.interrupted_at_position is not None:
        lines.append(f"中断位置: {report.interrupted_at_position}")
    lines.extend(
        [
            f"最终已发送位点序列: {report.sent_positions}",
            f"待发送位点序列: {report.pending_positions}",
            f"最终已发送位点: {report.final_checkpoint}",
        ]
    )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Outbox 发布器：按 position 顺序发布未发送事件"
    )
    parser.add_argument("--db", default="outbox.db")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument(
        "--failure-event-seq",
        type=int,
        action="append",
        default=[],
        help="指定在该事件序号上注入失败，可重复",
    )
    parser.add_argument(
        "--failure-attempts",
        type=int,
        default=1,
        help="对指定事件在第 1..N 次尝试时失败",
    )
    parser.add_argument("--failure-rate", type=float, default=0.0)
    parser.add_argument("--interrupt-after", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.failure_attempts < 1:
        raise SystemExit("--failure-attempts 必须 >= 1")
    failure_plan = {
        event_seq: frozenset(range(1, args.failure_attempts + 1))
        for event_seq in args.failure_event_seq
    }
    station = MockStationTerminal(
        args.seed,
        failure_plan=failure_plan,
        failure_rate=args.failure_rate,
    )
    report = publish_pending(
        args.db,
        station,
        interrupt_after=args.interrupt_after,
    )
    if args.json:
        print(
            json.dumps(
                report.to_dict(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(render_publish_report(report))
    return 0 if not report.pending_positions else 1


if __name__ == "__main__":
    raise SystemExit(main())
