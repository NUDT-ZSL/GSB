"""二维正投影几何：可见覆盖区间、外轮廓折线与轮廓差异度量。

口径约定（整数毫米网格，便于人工标注核验）：

* 发丝根部锚点为 ``(x, 0)``，发丝沿 ``+y`` 方向向下生长，
  长度为 ``L`` 时覆盖单元段集合 ``{0, 1, ..., L-1}``（每段 1 毫米）。
* ``layer_order`` 越小越靠上；处理某束发丝时，长度区间与任一更上层
  发丝重叠的部分都被遮挡，剩余区间即该束的可见覆盖区间。
* 卷曲使发尾产生横向摆动，发尾坐标取
  ``tip = (root_x + curl_radius // 2, root_y + 可见长度)``，
  全部使用整数，结果可复现。
* 外轮廓为闭合多边形：按 ``x`` 排序的发尾折线（底链）加上回到发根
  顶链的闭合线段；面积用鞋带公式得到整数平方毫米，点偏移为对应发尾
  之间的欧氏距离最大值（保留两位小数）。
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Sequence, Tuple

from .models import Strand

Point = Tuple[int, int]


def sway_x(curl_radius_mm: int) -> int:
    """卷曲半径对应的整数横向摆动量。"""

    return curl_radius_mm // 2


def visible_intervals(strands: Sequence[Strand]) -> Dict[str, List[List[int]]]:
    """按层次上下顺序计算每束发丝的可见单元段区间。

    返回 ``{strand_id: [[起点, 终点], ...]}``，区间为闭区间且互不重叠；
    完全被上层遮挡时返回空列表，该束不参与外轮廓。
    """

    ordered = sorted(strands, key=lambda item: (item.layer_order, item.id))
    upper_ranges: List[Tuple[int, int]] = []
    result: Dict[str, List[List[int]]] = {}

    for strand in ordered:
        start = 0
        end = strand.length_mm - 1
        visible: List[List[int]] = []
        if strand.length_mm > 0:
            cursor = start
            for upper_start, upper_end in sorted(upper_ranges):
                if upper_end < cursor:
                    continue
                if upper_start > end:
                    break
                if upper_start > cursor:
                    visible.append([cursor, min(upper_start - 1, end)])
                cursor = max(cursor, upper_end + 1)
                if cursor > end:
                    break
            if cursor <= end:
                visible.append([cursor, end])
        result[strand.id] = visible
        upper_ranges.append((start, end))

    return result


def visible_length(strand_id: str, intervals: Dict[str, List[List[int]]]) -> int:
    """一束发丝所有可见单元段长度之和（毫米）。"""

    return sum(end - start + 1 for start, end in intervals[strand_id])


def tip_point(strand: Strand, intervals: Dict[str, List[List[int]]]) -> Point:
    """发尾外轮廓点；完全遮挡时返回发根正下方长度为 0 的退化点。"""

    root_x, root_y = strand.root_anchor
    return (
        root_x + sway_x(strand.curl_radius_mm),
        root_y + visible_length(strand.id, intervals),
    )


def contour_points(strands: Sequence[Strand]) -> Dict[str, object]:
    """构造外轮廓折线，并保留逐束可见区间与发尾点。"""

    intervals = visible_intervals(strands)
    strand_by_id = {strand.id: strand for strand in strands}

    bottom: List[Dict[str, object]] = []
    for strand in sorted(
        strands,
        key=lambda item: (
            item.root_anchor[0] + sway_x(item.curl_radius_mm),
            item.root_anchor[1],
            item.id,
        ),
    ):
        if not intervals[strand.id]:
            continue
        tip_x, tip_y = tip_point(strand, intervals)
        bottom.append(
            {
                "strand_id": strand.id,
                "point": [tip_x, tip_y],
                "visible_intervals": [list(segment) for segment in intervals[strand.id]],
            }
        )

    return {
        "bottom_chain": bottom,
        "intervals": {
            strand_id: [list(segment) for segment in segment_list]
            for strand_id, segment_list in intervals.items()
        },
        "strand_order": [strand.id for strand in sorted(strands, key=lambda item: item.id)],
    }


def _polygon_from_bottom(bottom_points: List[Point], root_y: int = 0) -> List[Point]:
    """底链发尾点 + 发根顶链组成闭合多边形（不重复闭合点）。"""

    if not bottom_points:
        return []
    ordered = sorted(bottom_points, key=lambda point: (point[0], point[1]))
    top = [(point[0], root_y) for point in reversed(ordered)]
    return ordered + top


def polygon_area_mm2(polygon: List[Point]) -> int:
    """鞋带公式求闭合多边形面积，整数毫米网格下结果为整数。"""

    if len(polygon) < 3:
        return 0
    doubled = 0
    for index, point in enumerate(polygon):
        next_point = polygon[(index + 1) % len(polygon)]
        doubled += point[0] * next_point[1] - next_point[0] * point[1]
    return abs(doubled) // 2


def _bottom_points(contour: Dict[str, object]) -> List[Point]:
    return [tuple(item["point"]) for item in contour["bottom_chain"]]  # type: ignore[index]


def contour_area(strands: Sequence[Strand]) -> int:
    """当前发丝集合外轮廓多边形面积（平方毫米整数）。"""

    contour = contour_points(strands)
    return polygon_area_mm2(_polygon_from_bottom(_bottom_points(contour)))


def area_difference_mm2(
    current_strands: Sequence[Strand], target_strands: Sequence[Strand]
) -> int:
    """两条外轮廓折线围成面积之差的绝对值（平方毫米整数）。"""

    return abs(contour_area(current_strands) - contour_area(target_strands))


def maximum_point_offset_mm(
    current_strands: Sequence[Strand], target_strands: Sequence[Strand]
) -> float:
    """按发丝标识配对发尾点，求最大欧氏偏移（毫米，保留两位小数）。"""

    current_intervals = visible_intervals(current_strands)
    target_intervals = visible_intervals(target_strands)
    current_by_id = {strand.id: strand for strand in current_strands}
    target_by_id = {strand.id: strand for strand in target_strands}

    maximum = 0.0
    for strand_id in sorted(current_by_id):
        if strand_id not in target_by_id:
            continue
        current_point = tip_point(current_by_id[strand_id], current_intervals)
        target_point = tip_point(target_by_id[strand_id], target_intervals)
        distance = math.hypot(
            current_point[0] - target_point[0],
            current_point[1] - target_point[1],
        )
        maximum = max(maximum, distance)
    return round(maximum, 2)


def contour_metrics(
    current_strands: Sequence[Strand], target_strands: Sequence[Strand]
) -> Dict[str, object]:
    """整体轮廓差异度量：面积差、最大点偏移与两条轮廓折线明细。"""

    current_contour = contour_points(current_strands)
    target_contour = contour_points(target_strands)
    return {
        "area_difference_mm2": area_difference_mm2(current_strands, target_strands),
        "max_point_offset_mm": maximum_point_offset_mm(
            current_strands, target_strands
        ),
        "current_contour": current_contour,
        "target_contour": target_contour,
    }


def without_strand(
    strands: Iterable[Strand], strand_id: str
) -> List[Strand]:
    """返回移除指定发丝束后的列表（供贡献份额消融计算）。"""

    return [strand for strand in strands if strand.id != strand_id]
