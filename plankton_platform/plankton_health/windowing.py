"""按节点探测周期/超时预算切分滑动窗口并做向量化窗口统计。

窗口长度 = 生效探测周期 * ``config.WINDOW_PERIOD_MULTIPLE``；窗口跨过探测参数
变更时刻时，按变更前后的参数把窗口内探测样本拆成多个分段分别统计，并额外给出
全窗口聚合统计。统计项：连续失败次数（窗口尾部）、超时事件占比、响应码分布。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np

from . import config
from .generator import effective_params
from .models import NodeSpec, ProbeRecord


@dataclass
class SegmentStat:
    start_tick: int
    end_tick: int
    period: int
    timeout_budget_ms: int
    samples: int
    failures: int
    timeouts: int
    timeout_ratio: float
    code_distribution: dict


@dataclass
class WindowStat:
    node_id: str
    tick: int
    window_start: int
    window_end: int
    window_size_ticks: int
    samples: int
    consecutive_failures: int
    timeout_count: int
    timeout_ratio: float
    code_distribution: dict
    segments: list[SegmentStat]

    def to_dict(self) -> dict:
        data = asdict(self)
        return data


def _trailing_failure_streak(fail_window: np.ndarray) -> int:
    """窗口尾部连续失败数（向量化累计）。"""
    if fail_window.size == 0:
        return 0
    fail_window = fail_window.astype(np.int64)
    # 最后一个非失败（0）位置之后的样本数，即窗口尾部连续失败数（全向量化）
    zero_positions = np.flatnonzero(fail_window == 0)
    last_zero = int(zero_positions[-1]) if zero_positions.size else -1
    return int(fail_window.size - 1 - last_zero)


def _code_distribution(code_window: np.ndarray) -> dict:
    codes = [int(code) for code in code_window if code > 0]
    distribution: dict[str, int] = {}
    for code in codes:
        distribution[str(code)] = distribution.get(str(code), 0) + 1
    return distribution


def _segment_stats(node: NodeSpec, rows: list[ProbeRecord],
                   window_start: int, window_end: int) -> list[SegmentStat]:
    in_window = [row for row in rows
                 if window_start <= row.tick <= window_end and row.probed]
    if not in_window:
        return []
    segments: list[SegmentStat] = []
    current_key: Optional[tuple[int, int]] = None
    bucket: list[ProbeRecord] = []

    def flush(rows_in_bucket: list[ProbeRecord], key: tuple[int, int]) -> None:
        failures = sum(1 for row in rows_in_bucket if row.failed)
        timeouts = sum(1 for row in rows_in_bucket if row.timed_out)
        segments.append(SegmentStat(
            start_tick=rows_in_bucket[0].tick,
            end_tick=rows_in_bucket[-1].tick,
            period=key[0],
            timeout_budget_ms=key[1],
            samples=len(rows_in_bucket),
            failures=failures,
            timeouts=timeouts,
            timeout_ratio=round(timeouts / len(rows_in_bucket), 6),
            code_distribution=_code_distribution(
                np.array([row.response_code or 0 for row in rows_in_bucket])),
        ))

    for row in in_window:
        key = effective_params(node, row.tick)
        if current_key is None:
            current_key = key
        if key != current_key:
            flush(bucket, current_key)
            bucket = []
            current_key = key
        bucket.append(row)
    flush(bucket, current_key)
    return segments


def build_windows_for_node(node: NodeSpec, records: list[ProbeRecord]) -> list[WindowStat]:
    rows = sorted((row for row in records if row.node_id == node.node_id),
                  key=lambda row: row.tick)
    ticks = np.arange(1, config.T_TOTAL + 1, dtype=np.int64)
    probed = np.array([row.probed for row in rows], dtype=bool)
    failed = np.array([row.failed for row in rows], dtype=bool)
    timed_out = np.array([row.timed_out for row in rows], dtype=bool)
    codes = np.array([(row.response_code or 0) for row in rows], dtype=np.int64)

    # 向量化累计，供任意窗口以差分方式求区间和
    fail_cum = np.concatenate(([0], np.cumsum(failed.astype(np.int64))))
    timeout_cum = np.concatenate(([0], np.cumsum(timed_out.astype(np.int64))))
    probe_cum = np.concatenate(([0], np.cumsum(probed.astype(np.int64))))

    windows: list[WindowStat] = []
    for index, tick in enumerate(ticks):
        period, _budget = effective_params(node, int(tick))
        window_size = period * config.WINDOW_PERIOD_MULTIPLE
        window_start = max(1, int(tick) - window_size + 1)
        window_end = int(tick)
        left = window_start - 1
        right = index + 1  # cum 数组下标（含当前 tick）

        samples = int(probe_cum[right] - probe_cum[left])
        failures = int(fail_cum[right] - fail_cum[left])
        timeouts = int(timeout_cum[right] - timeout_cum[left])
        timeout_ratio = round(timeouts / samples, 6) if samples else 0.0
        streak = _trailing_failure_streak(failed[left:right])
        distribution = _code_distribution(codes[left:right])
        segments = _segment_stats(node, rows, window_start, window_end)

        windows.append(WindowStat(
            node_id=node.node_id,
            tick=int(tick),
            window_start=window_start,
            window_end=window_end,
            window_size_ticks=window_size,
            samples=samples,
            consecutive_failures=streak,
            timeout_count=timeouts,
            timeout_ratio=timeout_ratio,
            code_distribution=distribution,
            segments=segments,
        ))
    return windows


def build_all_windows(nodes: list[NodeSpec],
                      records: list[ProbeRecord]) -> dict[str, list[WindowStat]]:
    return {node.node_id: build_windows_for_node(node, records) for node in nodes}
