"""降级 / 限流裁决（业务要求 5）。

缺口超过阈值的步骤：关键资料限流（保证手册最大完成时长内完成），
非关键资料对所在节点降级只读。
"""
from __future__ import annotations


def adjudicate(rows, steps_by_id, shards_by_id, config):
    """返回逐步骤裁决清单。"""
    threshold = int(config["gap_threshold_bytes"])
    decisions = []
    for row in rows:
        gap = row["gap_bytes"]
        if gap <= threshold:
            continue
        step = steps_by_id[row["step_id"]]
        shard = shards_by_id[step["shard_id"]]
        stype = shard["data_type"]
        node = row["target_node"]
        if stype in config["non_critical_types"]:
            decisions.append({
                "step_id": row["step_id"],
                "target_node": node,
                "action": "degrade_readonly",
                "granularity": f"node:{node}/type:{stype}",
                "throttle_bps": None,
                "load_relief": int(config["degrade_load_relief"]),
                "rationale": (
                    f"缺口 {gap} 字节超过阈值 {threshold}，"
                    f"对节点 {node} 上非关键 {stype} 资料按类型粒度降级只读以释放读负载"
                ),
            })
        else:
            rate = max(
                int(config["min_throttle_bps"]),
                -(-int(step["write_bytes"]) // int(step["max_duration_sec"])),
            )
            duration = -(-int(step["write_bytes"]) // rate)
            if duration > int(step["max_duration_sec"]):
                raise RuntimeError(
                    f"步骤 {row['step_id']} 限流后仍需 {duration} 秒，"
                    f"超过手册最大完成时长 {step['max_duration_sec']} 秒"
                )
            decisions.append({
                "step_id": row["step_id"],
                "target_node": node,
                "action": "throttle",
                "granularity": f"step:{row['step_id']}",
                "throttle_bps": rate,
                "duration_sec": duration,
                "rationale": (
                    f"缺口 {gap} 字节超过阈值 {threshold}，关键 {stype} 资料不可延迟，"
                    f"限流至 {rate} 字节/秒以保证在手册允许的 "
                    f"{step['max_duration_sec']} 秒内完成"
                ),
            })
    return decisions
