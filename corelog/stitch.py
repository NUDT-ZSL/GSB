"""把补全后的分段重新拼接为连续岩芯剖面图，并输出逐段边界对齐记录。"""

from __future__ import annotations

import numpy as np


def stitch_segments(completed_images: list, masks: list):
    """按分段顺序纵向拼接，返回 (profile, boundary_records)。"""
    heights = [img.shape[0] for img in completed_images]
    widths = [img.shape[1] for img in completed_images]
    profile = np.concatenate(completed_images, axis=0)
    records = []
    offset = 0
    for i in range(len(completed_images) - 1):
        boundary_y = offset + heights[i]
        width_match = widths[i] == widths[i + 1]
        row_above = completed_images[i][-1].astype(np.float64)
        row_below = completed_images[i + 1][0].astype(np.float64)
        mean_abs_diff = float(np.abs(row_above - row_below).mean())
        records.append(
            {
                "boundary_index": i,
                "segment_above": i,
                "segment_below": i + 1,
                "boundary_y": int(boundary_y),
                "width_match": bool(width_match),
                "aligned": bool(width_match),
                "mean_abs_diff": round(mean_abs_diff, 4),
            }
        )
        offset += heights[i]
    return profile, records
