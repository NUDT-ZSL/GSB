"""块效应、振铃与暗部色带的确定性定位。

三类失真使用相互独立的判据，输出互不混类的记录：
  * blocking：只在 8px 块边界上、且跨边界跃变显著强于块内跃变（周期性）；
  * ringing：在构造高对比边缘附近、参考图局部平滑处出现的梯度过冲；
  * banding：暗部渐变区内相邻行灰度等值化（色带），与前两类完全分离。
"""

import numpy as np

from . import config as C
from .metrics import to_luma

BLOCK_JUMP_RATIO = 2.2
BLOCK_INDUCED_MIN = 2.5
RING_GRADIENT_MIN = 3.0
RING_RATIO = 1.4
BANDING_MIN_RUN = 3

#: 块效应只在平滑分区判定；细密纹理与高对比边缘的高频不属于块边界
BLOCKING_ZONES = (C.ZONE_FACE, C.ZONE_DARK_GRADIENT, C.ZONE_NEUTRAL, C.ZONE_NONE)


def _block_boundary_jumps(luma, block):
    """计算块边界与块内基线的相邻像素绝对差。"""
    horizontal = np.abs(np.diff(luma, axis=1))
    vertical = np.abs(np.diff(luma, axis=0))

    boundary_cols = np.arange(block - 1, horizontal.shape[1], block)
    interior_cols = np.array(
        [col for col in range(horizontal.shape[1]) if col not in set(boundary_cols)]
    )
    boundary_rows = np.arange(block - 1, vertical.shape[0], block)
    interior_rows = np.array(
        [row for row in range(vertical.shape[0]) if row not in set(boundary_rows)]
    )

    h_boundary = horizontal[:, boundary_cols]
    h_interior = horizontal[:, interior_cols]
    v_boundary = vertical[boundary_rows, :]
    v_interior = vertical[interior_rows, :]
    h_baseline = float(np.median(h_interior)) + 1e-6
    v_baseline = float(np.median(v_interior)) + 1e-6
    return (
        h_boundary,
        v_boundary,
        h_baseline,
        v_baseline,
        boundary_cols,
        boundary_rows,
    )


def _smooth_baseline(luma, mask, block):
    """仅在平滑分区统计块内相邻差，避免纹理抬高基线。"""
    smooth = np.isin(mask, BLOCKING_ZONES)
    horizontal = np.abs(np.diff(luma, axis=1))
    vertical = np.abs(np.diff(luma, axis=0))
    interior_cols = np.array(
        [col for col in range(horizontal.shape[1]) if (col + 1) % block]
    )
    interior_rows = np.array(
        [row for row in range(vertical.shape[0]) if (row + 1) % block]
    )
    h_mask = smooth[:, :-1]
    v_mask = smooth[:-1, :]
    h_values = horizontal[:, interior_cols][h_mask[:, interior_cols]]
    v_values = vertical[interior_rows, :][v_mask[interior_rows, :]]
    return float(np.median(h_values)) + 1e-6, float(np.median(v_values)) + 1e-6


def detect_blocking(reference, distorted, mask):
    """定位 8px 对齐的周期性块边界，按网格线聚合成 blocking 线段记录。"""
    ref_luma = to_luma(reference)
    out_luma = to_luma(distorted)
    block = C.BLOCK_SIZE
    (
        h_boundary,
        v_boundary,
        _h_base,
        _v_base,
        boundary_cols,
        boundary_rows,
    ) = _block_boundary_jumps(out_luma, block)
    h_baseline, v_baseline = _smooth_baseline(out_luma, mask, block)
    ref_h, ref_v, _, _, _, _ = _block_boundary_jumps(ref_luma, block)

    records = []
    h_delta = h_boundary - ref_h
    for index, col in enumerate(boundary_cols):
        hit = (
            (h_delta[:, index] > BLOCK_INDUCED_MIN)
            & (h_boundary[:, index] > BLOCK_JUMP_RATIO * h_baseline)
        )
        for row in range(hit.shape[0]):
            if not hit[row] or int(mask[row, int(col) + 1]) not in BLOCKING_ZONES:
                hit[row] = False
        records.extend(
            _segments(
                hit,
                h_boundary[:, index],
                axis="y",
                fixed=int(col) + 1,
                mask=mask,
                reason="vertical_block_boundary",
            )
        )
    v_delta = v_boundary - ref_v
    for index, row in enumerate(boundary_rows):
        hit = (
            (v_delta[index, :] > BLOCK_INDUCED_MIN)
            & (v_boundary[index, :] > BLOCK_JUMP_RATIO * v_baseline)
        )
        for col in range(hit.shape[0]):
            if not hit[col] or int(mask[int(row) + 1, col]) not in BLOCKING_ZONES:
                hit[col] = False
        records.extend(
            _segments(
                hit,
                v_boundary[index, :],
                axis="x",
                fixed=int(row) + 1,
                mask=mask,
                reason="horizontal_block_boundary",
            )
        )
    return records


def _segments(hit, strength, axis, fixed, mask, reason, min_run=4):
    """把布尔命中数组上的连续段聚合为一条线段记录。"""
    records = []
    index = 0
    while index < len(hit):
        if not hit[index]:
            index += 1
            continue
        start = index
        while index < len(hit) and hit[index]:
            index += 1
        end = index - 1
        if end - start + 1 < min_run:
            continue
        peak = int(start + np.argmax(strength[start : end + 1]))
        if axis == "y":
            y, x = peak, fixed
            coords = {"y0": int(start), "y1": int(end), "x": int(fixed)}
        else:
            y, x = fixed, peak
            coords = {"y": int(fixed), "x0": int(start), "x1": int(end)}
        record = _record(
            y,
            x,
            int(mask[y, x]),
            "blocking",
            reason,
            float(strength[peak]),
        )
        record.update(coords)
        records.append(record)
    return records


def _constructed_edge_columns(mask):
    """从高对比边缘分区中提取构造边缘的 x 坐标列。"""
    edge_mask = mask == C.ZONE_EDGE
    columns = np.nonzero(edge_mask.any(axis=0))[0]
    if columns.size == 0:
        return np.array([], dtype=int)
    breaks = np.nonzero(np.diff(columns) > 1)[0]
    groups = np.split(columns, breaks + 1)
    return np.array([int(group[len(group) // 2]) for group in groups], dtype=int)


def detect_ringing(reference, distorted, mask, max_distance=6):
    """定位构造锐利边缘附近的梯度过冲，记录 ringing 类型。"""
    ref_luma = to_luma(reference)
    out_luma = to_luma(distorted)
    ref_grad_x = np.abs(np.diff(ref_luma, axis=1))
    out_grad_x = np.abs(np.diff(out_luma, axis=1))
    edge_columns = _constructed_edge_columns(mask)
    edge_rows = np.nonzero((mask == C.ZONE_EDGE).any(axis=1))[0]
    if edge_columns.size == 0 or edge_rows.size == 0:
        return []

    smooth = ref_grad_x < 1.0
    block_aligned_cols = set(np.arange(0, out_luma.shape[1], C.BLOCK_SIZE))
    block_boundary_cols = set(
        np.arange(C.BLOCK_SIZE - 1, out_luma.shape[1], C.BLOCK_SIZE)
    )
    block_excluded_cols = block_aligned_cols | block_boundary_cols
    records = []
    for edge_col in edge_columns:
        for distance in range(1, max_distance + 1):
            for sign in (-1, 1):
                col = edge_col + sign * distance
                if col < 1 or col >= out_luma.shape[1] - 1 or col in block_excluded_cols:
                    continue
                for row in edge_rows:
                    grad = out_grad_x[row, col]
                    ref_grad = ref_grad_x[row, col]
                    if (
                        smooth[row, col]
                        and grad > RING_GRADIENT_MIN
                        and grad > RING_RATIO * (ref_grad + 1e-6)
                    ):
                        records.append(
                            _record(
                                row,
                                col,
                                int(mask[row, col]),
                                "ringing",
                                "edge_overshoot",
                                float(grad),
                            )
                        )
    return _dedupe(records)


def detect_banding(reference, distorted, mask):
    """在暗部渐变区检测相邻行等值化形成的色带。"""
    out_luma = to_luma(distorted)
    ref_luma = to_luma(reference)
    dark = mask == C.ZONE_DARK_GRADIENT
    rows, cols = np.nonzero(dark)
    if rows.size == 0:
        return []
    row_min, row_max = rows.min(), rows.max()
    col_min, col_max = cols.min(), cols.max()
    region_out = out_luma[row_min : row_max + 1, col_min : col_max + 1]
    region_ref = ref_luma[row_min : row_max + 1, col_min : col_max + 1]
    # 参考渐变每行单调变化；输出中连续多行完全相等即色带
    equal_vertical = np.diff(region_out, axis=0) == 0
    ref_changes = np.abs(np.diff(region_ref, axis=0)).mean(axis=1)
    records = []
    width = region_out.shape[1]
    for offset in range(equal_vertical.shape[0]):
        global_row = row_min + offset
        if global_row % C.BLOCK_SIZE in (0, 1, C.BLOCK_SIZE - 1):
            continue
        if ref_changes[offset] < 0.2:
            continue
        run_cols = np.nonzero(equal_vertical[offset])[0]
        if run_cols.size >= BANDING_MIN_RUN and run_cols.size >= width * 0.6:
            global_col = col_min + int(run_cols[len(run_cols) // 2])
            records.append(
                _record(
                    global_row,
                    global_col,
                    C.ZONE_DARK_GRADIENT,
                    "banding",
                    "flat_gradient_run",
                    float(run_cols.size),
                )
            )
    return _dedupe(records)


def locate_artifacts(reference, distorted, mask):
    """汇总三类互不混类的失真记录。"""
    blocking = detect_blocking(reference, distorted, mask)
    ringing = detect_ringing(reference, distorted, mask)
    banding = detect_banding(reference, distorted, mask)
    # 块边界及其紧邻列上的过冲归块效应，振铃只保留远离块网格的点
    blocking_points = {(r["y"], r["x"]) for r in blocking}
    blocked = set()
    for y, x in blocking_points:
        blocked.update(((y, x - 1), (y, x), (y, x + 1)))
    ringing = [
        record for record in ringing if (record["y"], record["x"]) not in blocked
    ]
    banding = [
        record for record in banding if (record["y"], record["x"]) not in blocked
    ]
    _assert_disjoint(blocking, ringing, banding)
    records = blocking + ringing + banding
    return records


def _record(row, col, zone, artifact_type, reason, strength):
    return {
        "y": int(row),
        "x": int(col),
        "zone": int(zone),
        "zone_name": C.ZONE_NAMES.get(zone, "none"),
        "type": artifact_type,
        "reason": reason,
        "strength": round(float(strength), 4),
    }


def _dedupe(records):
    seen = set()
    unique = []
    for record in records:
        key = (record["y"], record["x"], record["type"])
        if key not in seen:
            seen.add(key)
            unique.append(record)
    return unique


def _assert_disjoint(blocking, ringing, banding):
    """块效应与振铃的坐标集合必须互不重叠。"""
    blocking_points = {(r["y"], r["x"]) for r in blocking}
    ringing_points = {(r["y"], r["x"]) for r in ringing}
    banding_points = {(r["y"], r["x"]) for r in banding}
    overlap = blocking_points & ringing_points
    if overlap:
        raise AssertionError("块效应与振铃记录混类: %s" % sorted(overlap)[:5])
    if blocking_points & banding_points or ringing_points & banding_points:
        raise AssertionError(
            "色带记录与块效应/振铃坐标混类: %s"
            % sorted((blocking_points | ringing_points) & banding_points)[:5]
        )
    for records, expected in (
        (blocking, "blocking"),
        (ringing, "ringing"),
        (banding, "banding"),
    ):
        types = {r["type"] for r in records}
        if types and types != {expected}:
            raise AssertionError("%s 记录混入其它类型: %s" % (expected, types))
