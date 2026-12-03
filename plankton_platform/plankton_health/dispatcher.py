"""结合任务到达流、能力档与健康分级给出可派发集合与拦截清单。"""

from __future__ import annotations

from dataclasses import dataclass, asdict

from . import config
from .classifier import Classification
from .models import NodeSpec, TaskArrival


@dataclass
class DispatchEntry:
    task_id: str
    tick: int
    required_tier: int
    eligible_nodes: list[str]
    blocked: list[dict]

    def to_dict(self) -> dict:
        return asdict(self)


def _state_at(classifications: dict[str, list[Classification]],
               node_id: str, tick: int) -> Classification:
    return next(item for item in classifications[node_id] if item.tick == tick)


def dispatch(nodes: list[NodeSpec], tasks: list[TaskArrival],
             classifications: dict[str, list[Classification]]) -> list[DispatchEntry]:
    entries: list[DispatchEntry] = []
    for task in sorted(tasks, key=lambda item: item.tick):
        eligible: list[str] = []
        blocked: list[dict] = []
        for node in nodes:
            item = _state_at(classifications, node.node_id, task.tick)
            reasons: list[str] = []
            if item.state == config.REMOVED:
                reasons.append(
                    "BUDGET_EXHAUSTED" if item.forced_by_budget else "NODE_REMOVED")
            if node.tier < task.required_tier:
                reasons.append(
                    f"TIER_INSUFFICIENT(node={node.tier},required={task.required_tier})")
            if item.budget_balance <= 0 and "BUDGET_EXHAUSTED" not in reasons:
                reasons.append("BUDGET_EXHAUSTED")
            if reasons:
                blocked.append({
                    "node_id": node.node_id,
                    "tier": node.tier,
                    "state": item.state,
                    "budget_balance": item.budget_balance,
                    "reasons": reasons,
                })
            else:
                eligible.append(node.node_id)
        entries.append(DispatchEntry(
            task_id=task.task_id,
            tick=task.tick,
            required_tier=task.required_tier,
            eligible_nodes=eligible,
            blocked=blocked,
        ))
    return entries


def dispatchable_node_set(classifications: dict[str, list[Classification]]) -> dict:
    """本轮（最后一个逻辑时刻）仍可接活的节点集合与各节点状态摘要。"""
    final = {}
    for node_id, series in classifications.items():
        item = series[-1]
        final[node_id] = {
            "state": item.state,
            "budget_balance": item.budget_balance,
            "forced_by_budget": item.forced_by_budget,
            "dispatchable": item.state != config.REMOVED and item.budget_balance > 0,
        }
    eligible_set = sorted(node_id for node_id, info in final.items()
                          if info["dispatchable"])
    return {"final_tick": max(series[-1].tick for series in classifications.values()),
            "dispatchable_nodes": eligible_set,
            "node_summary": final}
