"""不可达线索的反向阻断追踪与三类归因。

归因类别：
- missing_prereq   缺失前置：依赖节点从未达成所需状态且无互斥/复位证据；
- condition_mutex   条件互斥：同一条件要求的状态与轨迹中实际状态不可共存
                     （含升序 tie-break 导致的负状态条件被先迁移者打破、静态矛盾）；
- reset_swallow     复位吞没：前置机关曾触发、后被一次性复位，依赖方对齐窗口被关闭。
每条归因都绑定依赖图中真实存在的 edge_id。
"""
from __future__ import annotations

from typing import Any

from .conditions import condition_label, walk_refs
from .engine import RESET, TRIGGERED, HELD, UNTRIGGERED, SimResult
from .graph import DependencyGraph, Edge
from .model import Project

MISSING = "missing_prereq"
MUTEX = "condition_mutex"
SWALLOW = "reset_swallow"

CATEGORY_LABELS = {
    MISSING: "缺失前置",
    MUTEX: "条件互斥",
    SWALLOW: "复位吞没",
}

FINDING_CODE = {
    MISSING: "DIAG_MISSING_PREREQ",
    MUTEX: "DIAG_CONDITION_MUTEX",
    SWALLOW: "DIAG_RESET_SWALLOW",
}


class Diagnoser:
    def __init__(self, project: Project, sim: SimResult, graph: DependencyGraph):
        self.project = project
        self.sim = sim
        self.graph = graph
        self.mech_ids = set(project.mech_map)
        self.clue_ids = set(project.clue_map)

    def _finding(self, category: str, edge: Edge, message: str, evidence: dict[str, Any],
                  condition_text: str | None = None) -> dict[str, Any]:
        return {
            "code": FINDING_CODE[category],
            "category": category,
            "category_label": CATEGORY_LABELS[category],
            "edge_id": edge.edge_id,
            "edge": edge.to_dict(),
            "dependent": {"kind": "mechanism" if edge.owner in self.mech_ids else "clue", "id": edge.owner},
            "source_node": {"kind": self._node_kind(edge.source), "id": edge.source},
            "condition_text": condition_text or condition_label(edge.detail.get("condition")) if edge.detail.get("condition") else edge.edge_id,
            "message": message,
            "evidence": evidence,
        }

    def _node_kind(self, node_id: str) -> str:
        if node_id in self.mech_ids:
            return "mechanism"
        if node_id in self.clue_ids:
            return "clue"
        return "event_or_scene"

    def _classify_mech_edge(self, edge: Edge) -> dict[str, Any] | None:
        source = edge.source
        wanted = list(edge.detail.get("states", []))
        outcome = self.sim.mech_outcomes.get(source, {})
        row = self.sim.state_table.get(source, [])
        final_state = row[-1] if row else UNTRIGGERED

        if final_state in wanted:
            return None

        positive = set(wanted) & {TRIGGERED, HELD}
        fired_step = outcome.get("fire_step")
        reset_step = outcome.get("reset_step")

        if edge.kind == "mech_state" and positive and final_state == RESET and fired_step is not None and reset_step is not None:
            window = [t for t in range(1, len(row)) if row[t] in positive]
            evidence = {
                "source_mechanism": source,
                "required_states": wanted,
                "source_fire_step": fired_step,
                "source_reset_step": reset_step,
                "required_state_held_steps": window,
                "dependent_mechanism": edge.owner,
                "dependent_fire_step": outcome and self.sim.mech_outcomes.get(edge.owner, {}).get("fire_step"),
                "note": "前置机关在依赖方条件对齐前/同时被一次性复位，所需活跃状态永久消失",
            }
            return self._finding(
                SWALLOW, edge,
                f"机关 {edge.owner} 的条件要求 {source} 处于 {wanted}，但 {source} 已于第 {reset_step} 步复位"
                f"（第 {fired_step} 步触发），复位吞没了该前置窗口",
                evidence,
            )

        if edge.kind == "mech_state" and wanted == [UNTRIGGERED] and fired_step is not None:
            false_from = next((t for t in range(1, len(row)) if row[t] != UNTRIGGERED), fired_step)
            evidence = {
                "source_mechanism": source,
                "required_state": UNTRIGGERED,
                "actual_final_state": final_state,
                "rival_fire_step": fired_step,
                "leaf_false_from_step": false_from,
                "tie_break_rule": "同一时刻多机关满足条件时按机关编号升序迁移",
                "dependent_mechanism": edge.owner,
                "note": "依赖方要求该机关保持未触发，但升序迁移中该机关先触发，负状态条件自此不可满足",
            }
            return self._finding(
                MUTEX, edge,
                f"机关 {edge.owner} 要求 {source} 保持未触发，而 {source} 已在第 {fired_step} 步先触发，"
                f"二者在同一事件时刻互斥",
                evidence,
            )

        if edge.kind == "clue_held":
            held_wanted = bool(edge.detail.get("held", True))
            is_held = self.sim.clue_held_final(source)
            if held_wanted and not is_held:
                return self._finding(
                    MISSING, edge,
                    f"机关 {edge.owner} 要求线索 {source} 已持有，但该线索在停机时仍不可达",
                    {"clue": source, "required_held": True, "halt_step": self.sim.halt["halt_step"],
                     "stable_untriggered": self.sim.halt["stable_untriggered"]},
                )
            if not held_wanted and is_held:
                return self._finding(
                    MUTEX, edge,
                    f"机关 {edge.owner} 要求线索 {source} 未持有，但该线索已被持有，条件互斥",
                    {"clue": source, "required_held": False, "acquired_step": self.sim.clue_first_acq[source]["step"]},
                )
            return None

        if edge.kind == "mech_state" and fired_step is None:
            return self._finding(
                MISSING, edge,
                f"机关 {edge.owner} 的前置机关 {source} 全程未触发（稳定停机于第 {self.sim.halt['halt_step']} 步）",
                {"source_mechanism": source, "required_states": wanted,
                 "source_final_state": final_state, "halt_step": self.sim.halt["halt_step"],
                 "stable_untriggered": self.sim.halt["stable_untriggered"]},
            )

        return self._finding(
            MISSING, edge,
            f"机关 {edge.owner} 的依赖边 {edge.edge_id} 条件未达成（实际状态 {final_state}）",
            {"source": source, "wanted": wanted, "actual_final_state": final_state},
        )

    def _static_mutex_findings(self, mech_id: str) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        cond = self.project.mech_map[mech_id].get("trigger")
        if not isinstance(cond, dict):
            return findings

        def scan(node: dict[str, Any]) -> None:
            if node.get("op") != "all":
                if node.get("op") in ("all", "any"):
                    for child in node.get("conds", []):
                        scan(child)
                elif node.get("op") == "not":
                    scan(node.get("cond", {}))
                return
            leaves = list(walk_refs(node))
            mech_groups: dict[str, list[tuple[str, list[str]]]] = {}
            clue_groups: dict[str, list[tuple[str, bool]]] = {}
            for path, leaf, _p in leaves:
                edge_id = f"{mech_id}::trigger::{path}"
                if leaf.get("op") == "mech":
                    mech_groups.setdefault(leaf["mech"], []).append((edge_id, list(leaf.get("states", []))))
                elif leaf.get("op") == "clue":
                    clue_groups.setdefault(leaf["clue"], []).append((edge_id, bool(leaf.get("held", True))))
            for ref, entries in mech_groups.items():
                state_sets = [set(states) for _eid, states in entries]
                if len(entries) > 1 and all(not (a & b) for i, a in enumerate(state_sets) for b in state_sets[i + 1:]):
                    for edge_id, states in entries:
                        edge = self.graph.edge_by_id.get(edge_id)
                        if edge is None:
                            continue
                        findings.append(self._finding(
                            MUTEX, edge,
                            f"机关 {mech_id} 的同一合取条件中，对 {ref} 同时要求互斥状态 {states}",
                            {"static_contradiction": True, "reference": ref, "conflicting_edges": [eid for eid, _ in entries]},
                        ))
            for ref, entries in clue_groups.items():
                held_flags = {held for _eid, held in entries}
                if len(held_flags) > 1:
                    for edge_id, held in entries:
                        edge = self.graph.edge_by_id.get(edge_id)
                        if edge is None:
                            continue
                        findings.append(self._finding(
                            MUTEX, edge,
                            f"机关 {mech_id} 的同一合取条件中，对线索 {ref} 同时要求持有与不持有",
                            {"static_contradiction": True, "reference": ref, "conflicting_edges": [eid for eid, _ in entries]},
                        ))
            for child in node.get("conds", []):
                scan(child)

        scan(cond)
        return findings

    def diagnose_clue(self, clue_id: str) -> dict[str, Any]:
        if self.sim.clue_held_final(clue_id):
            return {
                "clue": clue_id,
                "name": self.project.clue_map.get(clue_id, {}).get("name", clue_id),
                "reachable": True,
                "unlock_step": self.sim.clue_first_acq[clue_id]["step"],
                "findings": [],
                "categories": [],
                "cone_edges": [],
                "halt_boundary": self._halt_boundary(),
            }

        findings: list[dict[str, Any]] = []
        seen_finding_keys: set[tuple[str, str]] = set()
        cone_edges: dict[str, dict[str, Any]] = {}
        visited_nodes: set[tuple[str, str]] = set()
        stack: list[tuple[str, str]] = [("clue", clue_id)]

        def add_finding(finding: dict[str, Any]) -> None:
            key = (finding["category"], finding["edge_id"])
            if key in seen_finding_keys:
                return
            seen_finding_keys.add(key)
            findings.append(finding)

        def record_edge(edge: Edge, status: str, category: str | None = None) -> None:
            cone_edges[edge.edge_id] = {
                "edge_id": edge.edge_id,
                "source": edge.source,
                "target": edge.target,
                "kind": edge.kind,
                "status": status,
                "category": category,
            }

        while stack:
            kind, node_id = stack.pop()
            if (kind, node_id) in visited_nodes:
                continue
            visited_nodes.add((kind, node_id))

            if kind == "clue":
                for edge in self.graph.edges_to(node_id, kind="clue_prereq"):
                    prereq = edge.source
                    if self.sim.clue_held_final(prereq):
                        record_edge(edge, "satisfied")
                    else:
                        record_edge(edge, "blocked", MISSING)
                        add_finding(self._finding(
                            MISSING, edge,
                            f"线索 {node_id} 的前置线索 {prereq} 始终未持有",
                            {"clue": node_id, "missing_prerequisite": prereq,
                             "halt_step": self.sim.halt["halt_step"],
                             "stable_untriggered": self.sim.halt["stable_untriggered"]},
                            condition_text=f"前置线索 {prereq} 已持有",
                        ))
                        stack.append(("clue", prereq))
                for edge in self.graph.edges_to(node_id, kind="grant"):
                    mid = edge.source
                    if self.sim.mech_outcomes.get(mid, {}).get("fire_step") is not None:
                        record_edge(edge, "source_fired")
                    else:
                        record_edge(edge, "blocked", None)
                        stack.append(("mech", mid))
                for edge in self.graph.edges_to(node_id, kind="event_grant"):
                    record_edge(edge, "event_occurred")

            elif kind == "mech":
                outcome = self.sim.mech_outcomes.get(node_id, {})
                if outcome.get("fire_step") is not None:
                    continue
                for finding in self._static_mutex_findings(node_id):
                    add_finding(finding)
                for edge in self.graph.trigger_edges(node_id, "trigger"):
                    finding = self._classify_mech_edge(edge)
                    if finding is None:
                        record_edge(edge, "satisfied")
                        continue
                    record_edge(edge, "blocked", finding["category"])
                    add_finding(finding)
                    if edge.kind == "mech_state" and self.sim.mech_outcomes.get(edge.source, {}).get("fire_step") is None:
                        stack.append(("mech", edge.source))
                    elif edge.kind == "clue_held" and not self.sim.clue_held_final(edge.source):
                        stack.append(("clue", edge.source))

        findings.sort(key=lambda f: (f["edge_id"], f["category"]))
        categories = sorted({f["category"] for f in findings}, key=lambda c: (MISSING, MUTEX, SWALLOW).index(c))
        return {
            "clue": clue_id,
            "name": self.project.clue_map.get(clue_id, {}).get("name", clue_id),
            "reachable": False,
            "unlock_step": None,
            "findings": findings,
            "categories": categories,
            "category_labels": [CATEGORY_LABELS[c] for c in categories],
            "cone_edges": [cone_edges[eid] for eid in sorted(cone_edges)],
            "halt_boundary": self._halt_boundary(),
        }

    def _halt_boundary(self) -> dict[str, Any]:
        halt = self.sim.halt
        return {
            "halt_step": halt["halt_step"],
            "total_steps": halt["total_steps"],
            "stable_untriggered": halt["stable_untriggered"],
            "stable_reset": halt["stable_reset"],
            "verdict": halt["verdict"],
            "rule": "事件步后不再产生有效状态变化且仍有未触发机关 -> 稳定停机；"
                    "无底证复位证据的阻断按缺失前置归因，不判复位吞没",
        }


def diagnose_project(project: Project, sim: SimResult, graph: DependencyGraph) -> dict[str, dict[str, Any]]:
    diagnoser = Diagnoser(project, sim, graph)
    return {cid: diagnoser.diagnose_clue(cid) for cid in sim.clue_order}


def summarize_findings(diagnosis: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts = {MISSING: 0, MUTEX: 0, SWALLOW: 0}
    for report in diagnosis.values():
        for finding in report.get("findings", []):
            counts[finding["category"]] += 1
    return counts
