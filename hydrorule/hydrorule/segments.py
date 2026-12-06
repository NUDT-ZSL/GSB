"""触发时段的纯函数运算：交集、并集、Jaccard、标签切分等。"""

from bisect import bisect_right
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Segment = Tuple[int, int]


def duration(segment: Segment) -> int:
    start, end = segment
    return max(0, end - start)


def intersect(a: Segment, b: Segment) -> Optional[Segment]:
    start = max(a[0], b[0])
    end = min(a[1], b[1])
    if start < end:
        return start, end
    return None


def merge(segments: Iterable[Segment]) -> List[Segment]:
    """合并重叠或首尾相接的时段，返回排序后的最小时段集合。"""
    ordered = sorted((s, e) for s, e in segments if e > s)
    merged: List[Segment] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def total_duration(segments: Iterable[Segment]) -> int:
    return sum(duration(segment) for segment in merge(segments))


def intersection_duration(a: Sequence[Segment], b: Sequence[Segment]) -> int:
    left = merge(a)
    right = merge(b)
    i = j = 0
    total = 0
    while i < len(left) and j < len(right):
        overlap = intersect(left[i], right[j])
        if overlap is not None:
            total += duration(overlap)
        if left[i][1] <= right[j][1]:
            i += 1
        else:
            j += 1
    return total


def jaccard(a: Sequence[Segment], b: Sequence[Segment]) -> float:
    """交集时长 / 并集时长；双方均无触发时定义为 0.0。"""
    merged_a = merge(a)
    merged_b = merge(b)
    union = total_duration(merged_a + merged_b)
    if union == 0:
        return 0.0
    return intersection_duration(merged_a, merged_b) / union


def clip(segments: Iterable[Segment], lower: int, upper: int) -> List[Segment]:
    clipped: List[Segment] = []
    for start, end in segments:
        seg = intersect((start, end), (lower, upper))
        if seg is not None:
            clipped.append(seg)
    return merge(clipped)


def min_gap(starts: Iterable[int]) -> Optional[int]:
    ordered = sorted(starts)
    if len(ordered) < 2:
        return None
    return min(b - a for a, b in zip(ordered, ordered[1:]))


def label_at(ts: int, periods: Sequence[Tuple[str, int, int]]) -> Optional[str]:
    """按时间戳返回状态标签；周期表左闭右开且互不重叠。"""
    starts = [period[1] for period in periods]
    index = bisect_right(starts, ts) - 1
    if index < 0:
        return None
    label, start, end = periods[index]
    return label if start <= ts < end else None


def split_by_labels(
    segments: Sequence[Segment], periods: Sequence[Tuple[str, int, int]]
) -> Dict[str, List[Segment]]:
    """把触发时段按状态标注周期切开，返回各标签下的子时段。"""
    result: Dict[str, List[Segment]] = {}
    for segment in merge(segments):
        for label, start, end in periods:
            overlap = intersect(segment, (start, end))
            if overlap is not None:
                result.setdefault(label, []).append(overlap)
    return {label: merge(parts) for label, parts in result.items()}

