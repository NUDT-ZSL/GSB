"""独立参考执行状态机：依据同一份执行计划与事件序列独立推算，作为校验基准。"""


def reference_run(plan, cancel_time):
    """独立推算每个检查点的累计完成行数与取消分支（不依赖执行引擎实现）。"""
    checkpoints = plan["checkpoints"]
    total = len(checkpoints)

    if cancel_time is None:
        branch, effective = "NO_CANCEL_COMPLETED", total
    elif cancel_time >= total:
        branch, effective = "COMPLETED_NOT_CANCELLABLE", total
    else:
        current = checkpoints[cancel_time]
        if current["interruptible"]:
            branch, effective = "INTERRUPTED", cancel_time
        else:
            branch, effective = "PENDING_SEGMENT_END", current["end_time"]

    trajectory = []
    cumulative = 0
    for cp in checkpoints:
        if cp["end_time"] <= effective:
            cumulative += cp["expected_rows"]
            trajectory.append(
                {"checkpoint_id": cp["checkpoint_id"], "cumulative_rows": cumulative}
            )
    return {"branch": branch, "effective_time": effective, "trajectory": trajectory}


def compare(detail):
    """将本机服务输出与参考状态机逐语句逐检查点比对，返回偏差项列表。"""
    plan = detail["plan"]
    verdict = detail["verdict"]
    cancel_time = verdict["request_time"] if verdict else None
    ref = reference_run(plan, cancel_time)
    deviations = []
    sid = plan["statement_id"]

    if verdict is None:
        deviations.append(
            {"statement_id": sid, "checkpoint_id": None, "field": "verdict",
             "expected": ref["branch"], "actual": "NONE"}
        )
        return deviations

    if verdict["branch"] != ref["branch"]:
        deviations.append(
            {"statement_id": sid, "checkpoint_id": None, "field": "branch",
             "expected": ref["branch"], "actual": verdict["branch"]}
        )
    if verdict["effective_time"] != ref["effective_time"]:
        deviations.append(
            {"statement_id": sid, "checkpoint_id": None, "field": "effective_time",
             "expected": ref["effective_time"], "actual": verdict["effective_time"]}
        )

    actual_by_cp = {
        e["checkpoint_id"]: e["cumulative_rows"]
        for e in detail["trajectory"]
        if e["status"] == "completed"
    }
    ref_by_cp = {e["checkpoint_id"]: e["cumulative_rows"] for e in ref["trajectory"]}

    for cp_id in sorted(set(ref_by_cp) | set(actual_by_cp)):
        expected = ref_by_cp.get(cp_id)
        actual = actual_by_cp.get(cp_id)
        if expected != actual:
            deviations.append(
                {"statement_id": sid, "checkpoint_id": cp_id,
                 "field": "cumulative_rows", "expected": expected, "actual": actual}
            )
    return deviations
