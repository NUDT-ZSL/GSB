from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Sequence

import numpy as np

from .errors import ConfigurationError
from .schema import Record

ORDER_MODES = ("source", "shuffle", "reverse", "collection_order")


@dataclass(frozen=True)
class TrainConfig:
    microbatch_size: int = 16
    accumulation_window_records: int = 64
    order: str = "shuffle"
    seed: int = 20261211

    def validate(self) -> None:
        if self.microbatch_size <= 0:
            raise ConfigurationError("微批次宽度必须为正整数")
        if self.accumulation_window_records <= 0:
            raise ConfigurationError("累积窗口长度必须为正整数")
        if self.order not in ORDER_MODES:
            raise ConfigurationError(
                f"分片顺序必须是 {', '.join(ORDER_MODES)} 之一，实际为 {self.order!r}"
            )


@dataclass(frozen=True)
class WindowPlan:
    window_id: int
    positions: tuple[int, ...]
    microbatches: tuple[tuple[int, ...], ...]


def build_order(records: Sequence[Record], config: TrainConfig) -> list[int]:
    config.validate()
    count = len(records)
    positions = list(range(count))
    if config.order == "source":
        return positions
    if config.order == "reverse":
        return list(reversed(positions))
    if config.order == "collection_order":
        return sorted(positions, key=lambda position: (records[position].order_number, position))

    rng = np.random.default_rng(config.seed)
    return [int(value) for value in rng.permutation(count)]


def build_windows(records: Sequence[Record], config: TrainConfig) -> list[WindowPlan]:
    order = build_order(records, config)
    windows: list[WindowPlan] = []
    window_id = 0
    for start in range(0, len(order), config.accumulation_window_records):
        member_positions = tuple(order[start : start + config.accumulation_window_records])
        microbatches = tuple(
            member_positions[mb_start : mb_start + config.microbatch_size]
            for mb_start in range(0, len(member_positions), config.microbatch_size)
        )
        window_id += 1
        windows.append(WindowPlan(window_id=window_id, positions=member_positions, microbatches=microbatches))
    return windows
