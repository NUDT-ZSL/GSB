from __future__ import annotations

import json
import random
from typing import Any, Iterable, Mapping

from models import DeliveryResult


STATION_FAILURE_SALT = 0x53544154


def seeded_failure_sequence(
    seed: int,
    event_sequences: Iterable[int],
) -> int:
    """Choose one middle event deterministically for a transient failure.

    Excluding the first and last event means the failure scenario always has
    both successful events before the failure and unsent events after it.
    """
    sequences = sorted({int(seq) for seq in event_sequences})
    if not sequences:
        raise ValueError("event_sequences 不能为空")
    candidates = sequences[1:-1] or sequences
    rng = random.Random(seed ^ STATION_FAILURE_SALT)
    return candidates[rng.randrange(len(candidates))]


def seed_transient_failure_plan(
    seed: int,
    event_sequences: Iterable[int],
) -> dict[int, frozenset[int]]:
    """Fail the selected event on attempt 1 only; the resume succeeds."""
    failed_seq = seeded_failure_sequence(seed, event_sequences)
    return {failed_seq: frozenset({1})}


class MockStationTerminal:
    """Deterministic in-process station terminal; no network access."""

    def __init__(
        self,
        seed: int,
        *,
        failure_plan: Mapping[int, Iterable[int]] | None = None,
        failure_rate: float = 0.0,
    ) -> None:
        if not 0.0 <= failure_rate <= 1.0:
            raise ValueError("failure_rate 必须在 0..1 之间")
        self.seed = seed
        self.failure_rate = failure_rate
        self.failure_plan = {
            int(event_seq): frozenset(int(attempt) for attempt in attempts)
            for event_seq, attempts in (failure_plan or {}).items()
        }

    def deliver(
        self,
        event: Mapping[str, Any],
        attempt_no: int = 1,
    ) -> DeliveryResult:
        payload = event.get("payload", event)
        if isinstance(payload, str):
            payload = json.loads(payload)

        event_seq = int(payload["event_seq"])
        instruction_id = str(payload["instruction_id"])
        station_code = str(payload["station_code"])

        forced_attempts = self.failure_plan.get(event_seq, frozenset())
        if attempt_no in forced_attempts:
            return DeliveryResult(
                accepted=False,
                receipt=None,
                detail=(
                    f"模拟站场 {station_code} 第 {attempt_no} 次接收 "
                    f"{instruction_id}/{event_seq} 失败"
                ),
            )

        if self.failure_rate:
            decision_rng = random.Random(
                f"{self.seed}:{event_seq}:{attempt_no}:{station_code}"
            )
            if decision_rng.random() < self.failure_rate:
                return DeliveryResult(
                    accepted=False,
                    receipt=None,
                    detail=(
                        f"模拟站场 {station_code} 按种子判定 "
                        f"{instruction_id}/{event_seq} 失败"
                    ),
                )

        receipt = {
            "instruction_id": instruction_id,
            "event_seq": event_seq,
            "station_code": station_code,
            "exec_result": "成功",
        }
        return DeliveryResult(
            accepted=True,
            receipt=receipt,
            detail=f"模拟站场 {station_code} 接收成功",
        )
