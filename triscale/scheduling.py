"""Dependency-aware scheduling and scaling-policy recommendations."""

from __future__ import annotations

from typing import Any


def topological_order(tasks: list[dict[str, Any]]) -> list[str]:
    ids = [task["task_id"] for task in tasks]
    positions = {task_id: index for index, task_id in enumerate(ids)}
    indegree = {task["task_id"]: len(task["dependencies"]) for task in tasks}
    children: dict[str, list[str]] = {task_id: [] for task_id in ids}
    for task in tasks:
        for dependency in task["dependencies"]:
            children[dependency].append(task["task_id"])
    ready = sorted(task_id for task_id, degree in indegree.items() if degree == 0)
    order: list[str] = []
    while ready:
        task_id = ready.pop(0)
        order.append(task_id)
        for child in sorted(children[task_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if len(order) != len(tasks):
        raise ValueError("task graph is not a DAG")
    return order


def _critical_path(
    tasks: list[dict[str, Any]], predictions: dict[str, float], order: list[str]
) -> dict[str, Any]:
    by_id = {task["task_id"]: task for task in tasks}
    finish: dict[str, float] = {}
    predecessor: dict[str, str | None] = {}
    for task_id in order:
        task = by_id[task_id]
        best_parent: str | None = None
        best_finish = 0.0
        for dependency in task["dependencies"]:
            if finish[dependency] > best_finish:
                best_finish = finish[dependency]
                best_parent = dependency
        finish[task_id] = best_finish + predictions[task_id]
        predecessor[task_id] = best_parent
    end = max(finish, key=lambda key: (finish[key], key)) if finish else None
    path: list[str] = []
    cursor = end
    while cursor is not None:
        path.append(cursor)
        cursor = predecessor[cursor]
    path.reverse()
    return {
        "total_predicted_cost_ms": float(finish[end]) if end else 0.0,
        "task_path": path,
    }


def _recommendation_for_task(
    task: dict[str, Any],
    feature_row: dict[str, float],
    cost: dict[str, float],
    anomaly: dict[str, Any],
    stability: dict[str, Any],
) -> dict[str, Any]:
    labels = set(anomaly["labels"])
    numerical_history = "numerical_anomaly" in labels
    resource_history = "resource_overdeclaration" in labels
    duration_history = "duration_outlier" in labels
    memory_history = "memory_outlier" in labels

    scaling_needed = numerical_history or stability["overflow_risk"] or stability[
        "underflow_risk"
    ]
    resource_needed = resource_history or duration_history or memory_history
    if scaling_needed and resource_needed:
        category = "both"
    elif scaling_needed:
        category = "scaling_policy"
    elif resource_needed:
        category = "resource_reallocation"
    else:
        category = "monitor"

    if category == "both":
        priority = "high"
    elif category in {"scaling_policy", "resource_reallocation"}:
        priority = "medium"
    else:
        priority = "low"

    scaling_action: dict[str, Any] | None = None
    if scaling_needed:
        if stability["overflow_risk"]:
            stable_scale = stability.get("selected_scale")
            if stable_scale is None:
                stable_scale = stability["final_scale"]
            suggested_initial = max(
                1.0e-4,
                min(
                    float(stable_scale),
                    128.0,
                ),
            )
            notes = [
                "出现溢出，降低初始缩放并保留 overflow backoff。",
                "对溢出尝试执行 skip/retry，不要用非有限解更新状态。",
            ]
        elif stability["underflow_risk"]:
            suggested_initial = min(
                2.0**24,
                max(128.0, float(stability["final_scale"])),
            )
            notes = [
                "出现下溢，提高初始缩放以保留小幅值分量。",
                "下溢尝试可提高缩放后重试，并检查极小梯度是否应裁剪。",
            ]
        else:
            suggested_initial = 128.0
            notes = ["历史统计提示数值异常，使用保守初始缩放并逐任务监控。"]
        scaling_action = {
            "suggested_initial_scale": float(suggested_initial),
            "overflow_backoff_factor": 0.5,
            "growth_factor": 2.0,
            "growth_interval": 3,
            "notes": notes,
        }

    resource_action: dict[str, Any] | None = None
    if resource_needed:
        gpu_target = max(
            1.0,
            feature_row["history_gpu_memory_p90_mb"] * 1.15,
        )
        host_target = max(
            1.0,
            feature_row["history_host_memory_p90_mb"] * 1.15,
        )
        requested_gpu = task["declared"]["gpu_memory_mb"]
        requested_host = task["declared"]["host_memory_mb"]
        resource_action = {
            "gpu_memory_target_mb": float(gpu_target),
            "host_memory_target_mb": float(host_target),
            "gpu_reduction_mb": float(max(0.0, requested_gpu - gpu_target)),
            "host_reduction_mb": float(max(0.0, requested_host - host_target)),
            "cost_ci95_high_ms": float(cost["ci95_high_ms"]),
            "notes": [
                "按历史显存 P90 上浮 15% 重新声明，而不是按峰值申请表观余量。",
                "时长异常任务应复核依赖等待与资源争用，再决定扩容或改调度顺序。",
            ],
        }

    return {
        "task_id": task["task_id"],
        "category": category,
        "priority": priority,
        "scaling_action": scaling_action,
        "resource_action": resource_action,
        "evidence": {
            "anomaly_labels": anomaly["labels"],
            "stability_level": stability["level"],
            "stability_evidence_steps": [
                item["step"] for item in stability["evidence"]
            ],
            "trajectory_digest": stability["trajectory_digest"],
        },
    }


def build_schedule_and_recommendations(
    tasks: list[dict[str, Any]],
    features: list[dict[str, float]],
    costs: list[dict[str, float]],
    anomalies: list[dict[str, Any]],
    stability: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    order = topological_order(tasks)
    costs_by_id = {
        task["task_id"]: cost["predicted_cost_ms"]
        for task, cost in zip(tasks, costs, strict=True)
    }
    critical = _critical_path(tasks, costs_by_id, order)
    recommendations = [
        _recommendation_for_task(
            task, feature, cost, anomaly, stable
        )
        for task, feature, cost, anomaly, stable in zip(
            tasks, features, costs, anomalies, stability, strict=True
        )
    ]

    categories = {
        "resource_reallocation": [],
        "scaling_policy": [],
        "both": [],
        "monitor": [],
    }
    for recommendation in recommendations:
        categories[recommendation["category"]].append(
            recommendation["task_id"]
        )

    return (
        {
            "topological_order": order,
            "critical_path": critical,
            "categories": categories,
            "strategy": {
                "resource_first": (
                    "先对 resource_reallocation 任务压缩声明并重放，"
                    "再决定是否扩容。"
                ),
                "scaling_first": (
                    "对 scaling_policy 任务使用逐任务自适应缩放，"
                    "溢出回退、下溢上调并保留轨迹。"
                ),
                "both": (
                    "both 任务需同时重新声明资源和调整缩放，"
                    "否则无法区分资源声明偏差与数值不稳定。"
                ),
                "dependency_aware": (
                    "按拓扑序提交；关键路径任务的成本区间上界用于预留资源。"
                ),
            },
        },
        recommendations,
    )
