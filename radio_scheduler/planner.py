"""GPU 配额约束下的批次调度计划生成与真值核对。"""

from .dag import build_dag


def estimate_duration(node, resources):
    """预计耗时（槽时）= 数据量系数 × 迭代数 × 每轮单数据耗时。"""
    per_unit = resources.get("itertime_per_unit", 1)
    return node["iterations"] * node["data_units"] * per_unit


def plan_batches(shards, resources):
    """按优先级（高在前）、数据量（大在前）贪婪填充批次。

    仅当全部依赖已被前置批次覆盖时，分片才可进入当前批次；
    任一批次 GPU 占用严格不超过 total_gpu。
    """
    dag = build_dag(shards)
    total_gpu = resources["total_gpu"]
    nodes = dag["nodes"]
    deps = {sid: set(dag["deps"][sid]) for sid in dag["topo_order"]}
    children = dag["children"]
    remaining = set(dag["topo_order"])
    scheduled = set()
    batches = []
    batch_index = 0

    while remaining:
        ready = [
            sid
            for sid in dag["topo_order"]
            if sid in remaining and deps[sid].issubset(scheduled)
        ]
        ready.sort(key=lambda sid: (-nodes[sid]["priority"], -nodes[sid]["data_units"], sid))
        batch_members = []
        used_gpu = 0
        skipped = []
        for sid in ready:
            demand = nodes[sid]["gpu_demand"]
            if used_gpu + demand <= total_gpu:
                batch_members.append(sid)
                used_gpu += demand
            else:
                skipped.append(sid)
        if not batch_members:
            # 单个分片需求超过总配额等不可调度情形。
            raise RuntimeError(
                f"无法在 GPU 配额 {total_gpu} 内容纳分片 {skipped[0]}"
                f"（需求 {nodes[skipped[0]]['gpu_demand']}）"
            )
        duration = max(estimate_duration(nodes[sid], resources) for sid in batch_members)
        gpu_allocation = {sid: nodes[sid]["gpu_demand"] for sid in batch_members}
        batches.append(
            {
                "batch_id": f"B{batch_index:03d}",
                "shards": batch_members,
                "gpu_allocation": gpu_allocation,
                "gpu_used": used_gpu,
                "gpu_quota": total_gpu,
                "estimated_duration": duration,
                "batch_boundary": {
                    "starts_after_batches": [f"B{index:03d}" for index in range(batch_index)],
                    "ends_batch": f"B{batch_index:03d}",
                },
            }
        )
        for sid in batch_members:
            remaining.remove(sid)
            scheduled.add(sid)
        batch_index += 1

    return {
        "batches": batches,
        "dag": dag,
        "warnings": list(dag["warnings"]),
        "blocked": dag["blocked"],
        "cyclic": dag["cyclic"],
    }


def validate_plan(plan, resources):
    """以依赖与资源真值核对计划，返回告警与可下调批次建议。"""
    total_gpu = resources["total_gpu"]
    threshold = resources.get("warning_threshold", 0.8)
    dag = plan["dag"]
    deps = dag["deps"]
    issues = []
    seen = set()
    for batch in plan["batches"]:
        used = sum(batch["gpu_allocation"].values())
        if used != batch["gpu_used"]:
            issues.append(
                {
                    "type": "gpu_bookkeeping_mismatch",
                    "batch_id": batch["batch_id"],
                    "detail": f"账面占用 {batch['gpu_used']} 与分配合计 {used} 不一致",
                }
            )
        if used > total_gpu:
            issues.append(
                {
                    "type": "gpu_over_quota",
                    "batch_id": batch["batch_id"],
                    "detail": f"批次占用 {used} 超过配额 {total_gpu}",
                    "suggestion": _downscale_suggestion(batch, total_gpu),
                }
            )
        elif used >= total_gpu * threshold:
            issues.append(
                {
                    "type": "gpu_threshold_warning",
                    "batch_id": batch["batch_id"],
                    "detail": f"批次占用 {used} 达到/超过告警阈值 {threshold:.0%}",
                    "suggestion": _downscale_suggestion(batch, total_gpu),
                }
            )
        for sid in batch["shards"]:
            unsatisfied = [dep for dep in deps[sid] if dep not in seen]
            if unsatisfied:
                issues.append(
                    {
                        "type": "dependency_violation",
                        "batch_id": batch["batch_id"],
                        "shard_id": sid,
                        "detail": f"分片 {sid} 的依赖 {unsatisfied} 未在前置批次完成",
                    }
                )
            seen.add(sid)
    expected = set(dag["topo_order"])
    if seen != expected:
        issues.append(
            {
                "type": "coverage_mismatch",
                "detail": f"计划覆盖 {sorted(seen)} 与可调度集合 {sorted(expected)} 不一致",
            }
        )
    return issues


def _downscale_suggestion(batch, total_gpu):
    target = int(total_gpu * 0.8)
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
    return f"将 {move} 顺延至下一批，可把占用由 {batch['gpu_used']} 下调到 {used}"
