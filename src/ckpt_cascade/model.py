"""统一内部模型：归一化后的列式卡口检测块。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import SOURCE_CANONICAL_CODES


@dataclass
class ColumnBlock:
    """一个按 (列车号, 作业阶段) 组织的列式块（归一化后）。

    ``cols`` 中所有数组长度均为 ``n``，行号即数组下标（块内 0..n-1），
    与物理存储/到达顺序一致；补传乱序只体现在 ``event_seq`` 与
    ``arrival_seq`` 的差异上，不改变行号身份。
    """

    block_id: str
    train_id: str
    stage: str
    stage_label: str
    schema_version: str
    cols: dict[str, np.ndarray]
    segments: list[dict[str, Any]] = field(default_factory=list)
    expectation: list[dict[str, Any]] = field(default_factory=list)

    @property
    def n(self) -> int:
        return int(self.cols["value"].shape[0])

    def slice(self, start: int, end: int) -> "ColumnBlock":
        """返回 [start, end) 行的切片块（数组视图，复用同一份列数据）。"""
        sliced_cols = {key: arr[start:end] for key, arr in self.cols.items()}
        return ColumnBlock(
            block_id=self.block_id,
            train_id=self.train_id,
            stage=self.stage,
            stage_label=self.stage_label,
            schema_version=self.schema_version,
            cols=sliced_cols,
            segments=self.segments,
            expectation=self.expectation[start:end],
        )

    def key(self) -> tuple[str, str]:
        return self.train_id, self.stage


def make_columns(
    *,
    train_ids: list[Any],
    stages: list[Any],
    checkpoint_ids: list[Any],
    items: list[Any],
    values: list[float | None],
    source_canonical: list[str],
    null_mask: list[int],
    arrival_seq: list[int],
    event_seq: list[int],
    link_state: list[str],
    raw_source_tokens: list[Any],
) -> dict[str, np.ndarray]:
    """构造统一列字典，并派生补传/来源冲突布尔列。"""
    n = len(values)
    source_codes = np.array(
        [SOURCE_CANONICAL_CODES.get(name, 0) for name in source_canonical],
        dtype=np.int8,
    )
    link_arr = np.array(link_state, dtype=object)
    is_backfill = np.array([str(flag) == "RECOVERED" for flag in link_state], dtype=bool)
    source_conflict = np.array(
        [source_canonical[i] == "RT" and bool(is_backfill[i]) for i in range(n)],
        dtype=bool,
    )
    return {
        "train_id": np.array(train_ids, dtype=object),
        "stage": np.array(stages, dtype=object),
        "checkpoint_id": np.array(checkpoint_ids, dtype=object),
        "item": np.array(items, dtype=object),
        "value": np.array(
            [np.nan if value is None else float(value) for value in values],
            dtype=np.float64,
        ),
        "source": source_codes,
        "null_mask": np.array(null_mask, dtype=np.uint8),
        "arrival_seq": np.array(arrival_seq, dtype=np.int64),
        "event_seq": np.array(event_seq, dtype=np.int64),
        "link_state": link_arr,
        "raw_source": np.array(raw_source_tokens, dtype=object),
        "is_backfill": is_backfill,
        "source_conflict": source_conflict,
    }
