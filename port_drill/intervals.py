"""Logical-time interval helpers.

An outage episode is recorded as ``(first_affected, last_recovered)`` where the
service is unavailable at every integer logical moment ``t`` with
``first_affected <= t < last_recovered``.  ``last_recovered`` is the moment at
which the recovery event / recovery propagation is processed.  An open episode
uses ``None`` as its right boundary.

Merging follows the standard interval-union rule: episodes that overlap or
touch (``next_start <= current_end``) are merged into one component whose
span is ``end - start`` logical steps.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence, Tuple

Interval = Tuple[int, Optional[int]]


def span(interval: Interval, horizon_end: Optional[int] = None) -> int:
    """Return the logical-step span of an interval."""
    start, end = interval
    if end is None:
        if horizon_end is None:
            raise ValueError("open interval requires a horizon end for span")
        return max(0, horizon_end - start)
    return max(0, end - start)


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Merge overlapping or touching intervals.

    Input intervals may be unsorted.  The returned list is sorted by start and
    contains disjoint merged components.  Open intervals (``end is None``)
    swallow every later interval.
    """
    ordered = sorted(
        ((int(start), None if end is None else int(end)) for start, end in intervals),
        key=lambda item: (item[0], item[1] is None, item[1] if item[1] is not None else 1 << 30),
    )
    merged: list[Interval] = []
    for start, end in ordered:
        if not merged:
            merged.append((start, end))
            continue
        cur_start, cur_end = merged[-1]
        if cur_end is None:
            continue
        if end is None:
            if start <= cur_end:
                merged[-1] = (cur_start, None)
            else:
                merged.append((start, None))
            continue
        if start <= cur_end:
            merged[-1] = (cur_start, max(cur_end, end))
        else:
            merged.append((start, end))
    return merged


def contains(interval: Interval, moment: int) -> bool:
    """Whether the service is unavailable at ``moment`` under half-open rules."""
    start, end = interval
    if moment < start:
        return False
    return end is None or moment < end


def total_span(intervals: Sequence[Interval], horizon_end: Optional[int] = None) -> int:
    """Sum of merged-component spans."""
    return sum(span(item, horizon_end) for item in merge_intervals(intervals))


def to_boundary_pairs(intervals: Sequence[Interval]) -> list[dict]:
    """Serialise intervals as ``{first_affected, last_recovered, span_ticks}``."""
    result = []
    for first, last in merge_intervals(intervals):
        result.append(
            {
                "first_affected": first,
                "last_recovered": last,
                "span_ticks": None if last is None else last - first,
            }
        )
    return result
