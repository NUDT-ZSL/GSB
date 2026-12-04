"""逐批 GPU 槽时账目、配额阈值告警与可下调批次建议。"""


def summarize_accounting(state, plan):
    """按已完成/待执行/重算三类分开计量槽时并汇总配额消耗。"""
    batch_reports = []
    totals = {
        "completed_slot_hours": 0,
        "recompute_slot_hours": 0,
        "pending_slot_hours": 0,
        "gpu_used": 0,
        "gpu_quota": 0,
    }
    alerts = []
    for record in state["accounting"]:
        quota = record["gpu_quota"]
        threshold = record["threshold"]
        usage_ratio = record["gpu_used"] / quota if quota else 0.0
        report = {
            "batch_id": record["batch_id"],
            "gpu_used": record["gpu_used"],
            "gpu_quota": quota,
            "usage_ratio": round(usage_ratio, 4),
            "completed_slot_hours": record["completed_slot_hours"],
            "recompute_slot_hours": record["recompute_slot_hours"],
            "pending_slot_hours": record["pending_slot_hours"],
        }
        if record["gpu_used"] > quota:
            report["alert"] = "over_quota"
            alerts.append(
                {
                    "type": "over_quota",
                    "batch_id": record["batch_id"],
                    "detail": f"GPU 占用 {record['gpu_used']} 超过配额 {quota}",
                    "suggestion": downscale_advice(plan, record["batch_id"], quota),
                }
            )
        elif usage_ratio >= threshold:
            report["alert"] = "threshold"
            alerts.append(
                {
                    "type": "threshold",
                    "batch_id": record["batch_id"],
                    "detail": f"GPU 占用率 {usage_ratio:.0%} 达到阈值 {threshold:.0%}",
                    "suggestion": downscale_advice(plan, record["batch_id"], quota),
                }
            )
        else:
            report["alert"] = "ok"
        batch_reports.append(report)
        for key in (
            "completed_slot_hours",
            "recompute_slot_hours",
            "pending_slot_hours",
        ):
            totals[key] += record[key]
        totals["gpu_used"] += record["gpu_used"]
        totals["gpu_quota"] += quota
    totals["total_slot_hours"] = (
        totals["completed_slot_hours"]
        + totals["recompute_slot_hours"]
        + totals["pending_slot_hours"]
    )
    return {
        "batches": batch_reports,
        "totals": totals,
        "alerts": alerts,
        "note": "已完成槽时只计成功完成的迭代，抢占浪费的迭代计入重算槽时，重启不重复计入已完成分片。",
    }


def downscale_advice(plan, batch_id, quota):
    batch = next(item for item in plan["batches"] if item["batch_id"] == batch_id)
    target = int(quota * 0.8)
    movable = sorted(
        batch["shards"],
        key=lambda sid: (-batch["gpu_allocation"][sid], sid),
    )
    used = batch["gpu_used"]
    move = []
    for sid in movable:
        if used <= target:
            break
        move.append(sid)
        used -= batch["gpu_allocation"][sid]
    return {"move_to_next_batch": move, "projected_gpu_used": used}
