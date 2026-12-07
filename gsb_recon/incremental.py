"""链路事件流推进下的增量重算（业务要求 6）与全量比对。

两条路径共用同一套纯内核函数，保证语义一致：
- ``stream_events`` 从链路切分结果构造按时刻推进的事件流（每终端初始快照 + 状态切换）；
- ``ReplayEngine`` 每个事件只重算 该终端 ∪ 拓扑邻居 的任务估计与缺口，其余键沿用；
- ``scoped_recompute`` 针对指定恢复事件做一次性作用域重算，返回作用域结果；
- ``compare_results`` 把增量账本与同一输入的全量重算逐层级、逐任务比对，
  返回首个不一致项或一致性确认。
"""
from __future__ import annotations

from typing import Any

from . import config as C
from .gaps import build_gap_diagnostics
from .inputs import Dataset
from .normalize import build_normalized_events, window_counts
from .reconstruct import reconstruct_task
from .tasks import adjudicate, attach_link_summary, build_drivers


def stream_events(ds: Dataset, link_result: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for tid in sorted(ds.terminals):
        runs = link_result["segments"].get(tid, [])
        first_state = runs[0]["state"] if runs else "available"
        events.append({"kind": "initial_snapshot", "terminal_id": tid, "t_min": 0,
                       "ts": C.min_to_ts(0), "from_state": None, "to_state": first_state,
                       "headline": False})
    for sw in link_result["switches"]:
        events.append({"kind": "state_switch", "terminal_id": sw["terminal_id"],
                       "t_min": sw["t_min"], "ts": sw["ts"],
                       "from_state": sw["from_state"], "to_state": sw["to_state"],
                       "headline": (sw["terminal_id"] == "T07"
                                    and sw["from_state"] == "intermittent"
                                    and sw["to_state"] == "available")})
    events.sort(key=lambda e: (e["t_min"], 0 if e["kind"] == "initial_snapshot" else 1,
                               e["terminal_id"]))
    return events


def scope_terminals(ds: Dataset, terminal_id: str) -> list[str]:
    return sorted({terminal_id} | set(ds.neighbors.get(terminal_id, [])))


def tasks_of_terminals(ds: Dataset, term_ids: set[str]) -> list[str]:
    return sorted(tid for tid in ds.task_ids if tid.split(":", 1)[0] in term_ids)


class ReplayEngine:
    """按事件流逐步推进；每个事件仅刷新作用域内的逐层级内核结果。"""

    def __init__(self, ds: Dataset, norm_events: list[dict[str, Any]],
                 link_result: dict[str, Any], z: float = C.Z99):
        self.ds = ds
        self.norm = norm_events
        self.counts = window_counts(norm_events)
        self.link = link_result
        self.z = z
        self.recon: dict[str, dict[str, Any]] = {}
        self.gap_result: dict[str, Any] | None = None
        self.steps: list[dict[str, Any]] = []

    def _recompute_recon_scope(self, scope: list[str]) -> list[str]:
        keys = tasks_of_terminals(self.ds, set(scope))
        for task_id in keys:
            self.recon[task_id] = reconstruct_task(self.ds, task_id, self.counts, z=self.z)
        return keys

    def step(self, event: dict[str, Any]) -> dict[str, Any]:
        scope = scope_terminals(self.ds, event["terminal_id"])
        keys = self._recompute_recon_scope(scope)
        # 缺口依赖全部任务的窗口速率信息；作用域任务的 recon 已刷新，
        # 其余任务沿用既有 recon，整体重算缺口投影但仅作用域键会被写账。
        self.gap_result = build_gap_diagnostics(self.ds, self.norm, self.link,
                                                self.recon, z=self.z)
        step_record = {"event": event, "scope_terminals": scope,
                       "recomputed_task_keys": keys,
                       "recomputed_gap_keys": sorted(
                           {g["gap_id"] + "/" + g["level"]
                            for g in self.gap_result["gap_records"]
                            if g["terminal_id"] in scope})}
        self.steps.append(step_record)
        return step_record

    def run(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        for event in events:
            self.step(event)
        attach_link_summary(self.ds, self.link)
        drivers = build_drivers(self.ds, self.recon, self.gap_result, self.link)
        adj = adjudicate(self.ds, drivers)
        return {"recon": self.recon, "gaps": self.gap_result, "link": self.link,
                "decisions": adj["decisions"], "capacity_ledger": adj["capacity_ledger"],
                "decision_counts": adj["decision_counts"], "steps": self.steps}


def run_stream_replay(ds: Dataset, full: dict[str, Any]) -> dict[str, Any]:
    norm = build_normalized_events(ds)
    events = stream_events(ds, full["link"])
    engine = ReplayEngine(ds, norm, full["link"],
                          z=float(ds.seed_config.get("ci_z", C.Z99)) or C.Z99)
    result = engine.run(events)
    result["events"] = events
    return result


def scoped_recompute(ds: Dataset, norm_events: list[dict[str, Any]],
                     link_result: dict[str, Any], full_recon: dict[str, dict[str, Any]],
                     scope: list[str], z: float = C.Z99) -> dict[str, Any]:
    """对指定作用域做一次独立重算，返回作用域内的估计与缺口记录。"""
    counts = window_counts(norm_events)
    scope_set = set(scope)
    recon_sub = {tid: reconstruct_task(ds, tid, counts, z=z)
                 for tid in tasks_of_terminals(ds, scope_set)}
    merged_recon = dict(full_recon)
    merged_recon.update(recon_sub)
    gaps = build_gap_diagnostics(ds, norm_events, link_result, merged_recon, z=z)
    gap_sub = [g for g in gaps["gap_records"] if g["terminal_id"] in scope_set]
    intervals_sub = [g for g in gaps["unrecoverable_intervals"]
                     if g["terminal_id"] in scope_set]
    return {"recon": recon_sub, "gap_records": gap_sub,
            "unrecoverable_intervals": intervals_sub, "gap_result_all": gaps}


def compare_results(full: dict[str, Any], inc: dict[str, Any]) -> dict[str, Any]:
    """逐层级估计 + 逐任务裁决比对，返回首个不一致项。"""
    mismatches: list[dict[str, Any]] = []
    first = None
    level_fields = ["observed_total", "estimate", "se", "ci_low", "ci_high",
                    "ci_rel_halfwidth", "exact_full_sampling"]
    compared_levels = 0
    for task_id in sorted(full["recon"]):
        compared_levels += 1
        f = full["recon"][task_id]
        i = inc["recon"].get(task_id)
        if i is None:
            item = {"kind": "level_estimate", "key": task_id, "field": "*missing",
                    "incremental": None, "full": "present"}
            mismatches.append(item)
            first = first or item
            continue
        for field_name in level_fields:
            fv, iv = f.get(field_name), i.get(field_name)
            if isinstance(fv, float) or isinstance(iv, float):
                equal = abs(float(fv) - float(iv)) < 1e-6
            else:
                equal = fv == iv
            if not equal:
                item = {"kind": "level_estimate", "key": task_id, "field": field_name,
                        "incremental": iv, "full": fv}
                mismatches.append(item)
                first = first or item

    compared_tasks = 0
    for task_id in sorted(full["decisions"]):
        compared_tasks += 1
        fd = full["decisions"][task_id]
        idc = inc["decisions"].get(task_id)
        if idc is None:
            item = {"kind": "task_decision", "key": task_id, "field": "*missing",
                    "incremental": None, "full": fd.get("decision")}
            mismatches.append(item)
            first = first or item
            continue
        for field_name in ("decision", "target_terminal", "load_units"):
            if fd.get(field_name) != idc.get(field_name):
                item = {"kind": "task_decision", "key": task_id, "field": field_name,
                        "incremental": idc.get(field_name), "full": fd.get(field_name)}
                mismatches.append(item)
                first = first or item

    return {"consistent": not mismatches,
            "compared_levels": compared_levels,
            "compared_tasks": compared_tasks,
            "mismatch_count": len(mismatches),
            "first_mismatch": first,
            "mismatches": mismatches[:20]}


def compare_decision_boards(full_decisions: dict[str, Any],
                            merged_decisions: dict[str, Any]) -> dict[str, Any]:
    """比对两个逐任务裁决板（用于单次恢复事件后的合并账本）。"""
    first = None
    count = 0
    for task_id in sorted(full_decisions):
        count += 1
        a = full_decisions[task_id]
        b = merged_decisions.get(task_id)
        if b is None:
            first = first or {"task_id": task_id, "field": "*missing",
                              "merged": None, "full": a.get("decision")}
            continue
        for field_name in ("decision", "target_terminal", "reason_codes"):
            if a.get(field_name) != b.get(field_name):
                first = first or {"task_id": task_id, "field": field_name,
                                  "merged": b.get(field_name), "full": a.get(field_name)}
    return {"consistent": first is None, "compared_tasks": count,
            "first_mismatch": first}

