"""线索可达性判定与最短解锁路径构造、逐前置复核。"""
from __future__ import annotations

from typing import Any

from .conditions import EvalContext, eval_condition
from .engine import SimResult, clues_at_tick, state_at_tick
from .model import Project


def _ctx_at_tick(project: Project, sim: SimResult, tick: int, step: int) -> EvalContext:
    states = state_at_tick(sim, tick)
    clues = clues_at_tick(sim, tick)
    event = next((e for e in project.events if int(e.get("step", -1)) == step), None)
    if event and event.get("type") == "move":
        scene = event.get("to_scene") or event.get("scene")
    elif event:
        scene = event.get("scene")
    else:
        scene = None
    return EvalContext(
        step=step,
        event=event,
        scene=scene,
        state_of=lambda m: states.get(m, "untriggered"),
        clue_held=lambda c: c in clues,
    )


def _merge_chains(chains: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for chain in chains:
        for node in chain:
            key = node["key"]
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(node)
    merged.sort(key=lambda n: (n.get("tick", 0), n.get("kind", ""), n["key"]))
    return merged


def _chain_score(chain: list[dict[str, Any]]) -> tuple[int, int, int]:
    mech_count = sum(1 for n in chain if n["kind"] == "mechanism")
    end_tick = max((n.get("tick", 0) for n in chain), default=0)
    return (mech_count, len(chain), end_tick)


class PathPlanner:
    def __init__(self, project: Project, sim: SimResult):
        self.project = project
        self.sim = sim
        self._clue_memo: dict[str, list[dict[str, Any]] | None] = {}
        self._mech_memo: dict[str, list[dict[str, Any]] | None] = {}
        self._sources = self._build_sources()

    def _build_sources(self) -> dict[str, list[tuple[str, str]]]:
        sources: dict[str, list[tuple[str, str]]] = {cid: [] for cid in self.project.clue_map}
        for event in self.project.events:
            clue = event.get("clue")
            if clue in sources:
                sources[clue].append(("event", event["id"]))
        for mech in self.project.mechanisms:
            for clue in mech.get("grants", []) or []:
                if clue in sources:
                    sources[clue].append(("mech", mech["id"]))
        return sources

    # ---- 条件树 -> 满足它的最短动作链候选 ----
    def _condition_chains(self, cond: dict[str, Any] | None, ctx: EvalContext) -> list[list[dict[str, Any]]]:
        if not isinstance(cond, dict):
            return [[]]
        op = cond.get("op")
        if op == "all":
            parts: list[list[dict[str, Any]]] = []
            for child in cond.get("conds", []):
                candidates = self._condition_chains(child, ctx)
                if not candidates:
                    return []
                parts.append(min(candidates, key=_chain_score))
            return [_merge_chains(parts)]
        if op == "any":
            candidates: list[list[dict[str, Any]]] = []
            for child in cond.get("conds", []):
                candidates.extend(self._condition_chains(child, ctx))
            return candidates
        if op == "not":
            return [[]] if eval_condition(cond, ctx) else []
        if not eval_condition(cond, ctx):
            return []
        if op == "mech":
            ref = cond["mech"]
            wanted = set(cond.get("states", []))
            active_wanted = wanted & {"triggered", "held"}
            outcome = self.sim.mech_outcomes.get(ref, {})
            if active_wanted and outcome.get("fire_step") is not None:
                chain = self.mech_chain(ref)
                return [chain] if chain is not None else []
            return [[]]
        if op == "clue":
            ref = cond["clue"]
            if bool(cond.get("held", True)):
                chain = self.clue_chain(ref)
                return [chain] if chain is not None else []
            return [[]]
        return [[]]

    def mech_chain(self, mech_id: str) -> list[dict[str, Any]] | None:
        if mech_id in self._mech_memo:
            return self._mech_memo[mech_id]
        outcome = self.sim.mech_outcomes.get(mech_id)
        if outcome is None or outcome.get("fire_step") is None:
            self._mech_memo[mech_id] = None
            return None
        fire_tick = outcome["fire_tick"]
        step = outcome["fire_step"]
        ctx = _ctx_at_tick(self.project, self.sim, fire_tick - 1, step)
        mech_def = self.project.mech_map[mech_id]
        candidates = self._condition_chains(mech_def.get("trigger"), ctx)
        if not candidates:
            self._mech_memo[mech_id] = None
            return None
        best_deps = min(candidates, key=_chain_score)
        node = {
            "kind": "mechanism", "key": f"mech:{mech_id}",
            "step": step, "tick": fire_tick, "mech": mech_id, "action": "fire",
        }
        chain = _merge_chains([best_deps, [node]])
        self._mech_memo[mech_id] = chain
        return chain

    def clue_chain(self, clue_id: str) -> list[dict[str, Any]] | None:
        if clue_id in self._clue_memo:
            return self._clue_memo[clue_id]
        acq = self.sim.clue_first_acq.get(clue_id)
        if acq is None:
            self._clue_memo[clue_id] = None
            return None
        clue_def = self.project.clue_map.get(clue_id, {})
        prereqs = list(clue_def.get("prerequisites", []) or [])
        prereq_chains: list[list[dict[str, Any]]] = []
        for prereq in prereqs:
            chain = self.clue_chain(prereq)
            if chain is None:
                self._clue_memo[clue_id] = None
                return None
            prereq_chains.append(chain)

        terminal = {
            "kind": "clue", "key": f"clue:{clue_id}",
            "step": acq["step"], "tick": acq["tick"], "clue": clue_id,
            "source_kind": acq.get("source_kind"), "source_id": acq.get("source_id"),
        }
        base = _merge_chains(prereq_chains)
        mode = clue_def.get("unlock_mode", "source")
        candidates: list[list[dict[str, Any]]] = []
        if mode == "prereq" or not self._sources.get(clue_id):
            candidates.append(_merge_chains([base, [terminal]]))
        else:
            for kind, source_id in self._sources[clue_id]:
                source_chain: list[dict[str, Any]] = []
                if kind == "event":
                    event = next((e for e in self.project.events if e["id"] == source_id), None)
                    if event is None:
                        continue
                    step_rec = next((s for s in self.sim.steps if s["event_id"] == source_id), None)
                    event_tick = step_rec["event_tick"] if step_rec else acq["tick"]
                    source_chain = [{
                        "kind": "event", "key": f"event:{source_id}",
                        "step": int(event["step"]), "tick": event_tick,
                        "event_id": source_id, "action": "event_grant", "clue": clue_id,
                    }]
                else:
                    chain = self.mech_chain(source_id)
                    if chain is None:
                        continue
                    source_chain = chain
                candidates.append(_merge_chains([base, source_chain, [terminal]]))
        if not candidates:
            self._clue_memo[clue_id] = None
            return None
        best = min(candidates, key=_chain_score)
        self._clue_memo[clue_id] = best
        return best

    def verify_path(self, clue_id: str, path: list[dict[str, Any]]) -> list[str]:
        errors: list[str] = []
        clue_def = self.project.clue_map.get(clue_id, {})
        terminal = next((n for n in path if n["key"] == f"clue:{clue_id}"), None)
        terminal_tick = terminal["tick"] if terminal else 10**9
        for prereq in clue_def.get("prerequisites", []) or []:
            acq = self.sim.clue_first_acq.get(prereq)
            if acq is None or acq["tick"] > terminal_tick:
                errors.append(f"线索 {clue_id} 的前置 {prereq} 未在解锁时刻前持有")
        for node in path:
            if node["kind"] != "mechanism":
                continue
            mid = node["mech"]
            outcome = self.sim.mech_outcomes.get(mid, {})
            if outcome.get("fire_tick") != node["tick"]:
                errors.append(f"路径节点 {mid} 的触发时刻与迁移记录不一致")
                continue
            ctx = _ctx_at_tick(self.project, self.sim, outcome["fire_tick"] - 1, outcome["fire_step"])
            if not eval_condition(self.project.mech_map[mid].get("trigger"), ctx):
                errors.append(f"路径节点机关 {mid} 在触发时刻前置条件不成立")
        ticks = [n.get("tick", 0) for n in path]
        if ticks != sorted(ticks):
            errors.append(f"线索 {clue_id} 路径节点未按时刻有序")
        return errors


def analyze_clues(project: Project, sim: SimResult) -> dict[str, dict[str, Any]]:
    planner = PathPlanner(project, sim)
    reports: dict[str, dict[str, Any]] = {}
    for clue_id in sim.clue_order:
        clue_def = project.clue_map[clue_id]
        acq = sim.clue_first_acq.get(clue_id)
        if acq is None:
            reports[clue_id] = {
                "id": clue_id,
                "name": clue_def.get("name", clue_id),
                "reachable": False,
                "unlock_step": None,
                "unlock_tick": None,
                "path": None,
                "path_length_mech": None,
                "path_length_total": None,
                "mechanism_sequence": [],
                "event_steps": [],
                "verified": False,
                "verify_errors": ["不存在可行解锁路径"],
            }
            continue
        path = planner.clue_chain(clue_id) or []
        verify_errors = planner.verify_path(clue_id, path)
        mech_seq = [n["mech"] for n in path if n["kind"] == "mechanism"]
        event_steps = sorted({n["step"] for n in path if n.get("step") is not None})
        reports[clue_id] = {
            "id": clue_id,
            "name": clue_def.get("name", clue_id),
            "reachable": True,
            "unlock_step": acq["step"],
            "unlock_tick": acq["tick"],
            "path": path,
            "path_length_mech": sum(1 for n in path if n["kind"] == "mechanism"),
            "path_length_total": len(path),
            "mechanism_sequence": mech_seq,
            "event_steps": event_steps,
            "verified": not verify_errors,
            "verify_errors": verify_errors,
        }
    return reports
