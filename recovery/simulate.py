"""容量模拟（业务要求 4）。

按步骤序列逐步骤模拟恢复写入，计算目标节点占用与相对安全水位的缺口。
占用与水位使用 numpy 向量计算。
"""
from __future__ import annotations

import numpy as np


def simulate(order, steps_by_id, nodes, watermark_percent):
    """返回 (逐步骤估算表, 最终各节点占用)。"""
    ids = [n["node_id"] for n in nodes]
    pos = {nid: i for i, nid in enumerate(ids)}
    used = np.array([int(n["used_bytes"]) for n in nodes], dtype=np.int64)
    watermark = np.array(
        [int(n["capacity_bytes"]) * watermark_percent // 100 for n in nodes],
        dtype=np.int64,
    )
    rows = []
    for sid in order:
        step = steps_by_id[sid]
        j = pos[step["target_node"]]
        used[j] += int(step["write_bytes"])
        rows.append({
            "step_id": sid,
            "target_node": step["target_node"],
            "write_bytes": int(step["write_bytes"]),
            "used_after": int(used[j]),
            "watermark": int(watermark[j]),
            "gap_bytes": int(max(0, used[j] - watermark[j])),
        })
    final_used = {nid: int(used[pos[nid]]) for nid in ids}
    return rows, final_used
