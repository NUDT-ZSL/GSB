"""Deterministic PUCT search with exact budget and audit evidence."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .models import GameNode, GameSpec, InputError

MAX_BUDGET = 200_000
MAX_CHILDREN_LIMIT = 64
TIE_RULE = "UCT分值(容差内)降序 -> 先验降序 -> 展开序号升序"


@dataclass(frozen=True)
class SearchConfig:
    budget: int
    max_children: int
    seed: int
    c_puct: float = 1.35
    rollout_noise: float = 0.06
    tie_tolerance: float = 1e-12

    def __post_init__(self) -> None:
        for name, value in (
            ("budget", self.budget),
            ("max_children", self.max_children),
            ("seed", self.seed),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise InputError(f"{name} 必须是整数")
        if not 0 <= self.budget <= MAX_BUDGET:
            raise InputError(f"budget 必须位于 [0, {MAX_BUDGET}]")
        if not 1 <= self.max_children <= MAX_CHILDREN_LIMIT:
            raise InputError(f"max_children 必须位于 [1, {MAX_CHILDREN_LIMIT}]")
        if not math.isfinite(self.c_puct) or self.c_puct < 0:
            raise InputError("c_puct 必须是非负有限数值")
        if not math.isfinite(self.rollout_noise) or not 0 <= self.rollout_noise <= 0.5:
            raise InputError("rollout_noise 必须位于 [0, 0.5]")
        if not math.isfinite(self.tie_tolerance) or self.tie_tolerance <= 0:
            raise InputError("tie_tolerance 必须是正有限数值")

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "budget": self.budget,
            "max_children": self.max_children,
            "seed": self.seed,
            "c_puct": self.c_puct,
            "rollout_noise": self.rollout_noise,
            "tie_tolerance": self.tie_tolerance,
            "tie_rule": TIE_RULE,
        }


@dataclass
class SearchNode:
    node_id: str
    parent: "SearchNode | None"
    source: GameNode
    move: str
    prior: float
    order: int
    depth: int
    is_root_candidate: bool = False
    active: bool = True
    insufficient_reason: str | None = None
    expanded: bool = False
    expansion_index: int | None = None
    expansion_iteration: int | None = None
    children: list["SearchNode"] = field(default_factory=list)
    visits: int = 0
    value_sum: float = 0.0
    direct_visits: int = 0
    direct_value_sum: float = 0.0
    outcomes: list[float] = field(default_factory=list)
    selected_count: int = 0
    last_selection_basis: str | None = None
    selection_basis_counts: dict[str, int] = field(default_factory=dict)
    source_child_count: int = 0
    omitted_children: int = 0
    cap_hit: bool = False
    omitted_source_ids: list[str] = field(default_factory=list)

    @property
    def win_rate(self) -> float | None:
        return self.value_sum / self.visits if self.visits else None

    @property
    def child_visits(self) -> int:
        return sum(child.visits for child in self.children)

    @property
    def child_value_sum(self) -> float:
        return sum(child.value_sum for child in self.children)

    def add_visit(self, value: float, *, direct: bool) -> None:
        self.visits += 1
        self.value_sum += value
        self.outcomes.append(value)
        if direct:
            self.direct_visits += 1
            self.direct_value_sum += value


class SearchEngine:
    """One deterministic search run.

    Each simulation evaluates exactly one leaf/frontier sample. Every update
    travels through the selected root candidate, so a node's statistics can be
    decomposed into direct leaf samples plus child statistics.
    """

    def __init__(self, game: GameSpec, config: SearchConfig):
        self.game = game
        self.config = config
        self.root = SearchNode(
            node_id="root",
            parent=None,
            source=game.root,
            move="",
            prior=1.0,
            order=-1,
            depth=0,
            expanded=True,
            source_child_count=len(game.root.children),
        )
        self.nodes: list[SearchNode] = [self.root]
        self._node_by_id: dict[str, SearchNode] = {"root": self.root}
        self.selections: list[dict[str, Any]] = []
        self.expansions: list[dict[str, Any]] = []
        self.evaluations: list[dict[str, Any]] = []
        self._expansion_counter = 0
        self.used_budget = 0
        self._build_root_candidates()

    def _build_root_candidates(self) -> None:
        candidates = sorted(
            self.game.root.children,
            key=lambda child: (-child.prior, child.source_index),
        )
        active_count = min(self.config.budget, len(candidates))
        active_source_indexes = {
            candidate.source_index for candidate in candidates[:active_count]
        }
        for order, candidate in enumerate(self.game.root.children):
            child = SearchNode(
                node_id=f"root/c{order}",
                parent=self.root,
                source=candidate,
                move=candidate.move,
                prior=candidate.prior,
                order=order,
                depth=1,
                is_root_candidate=True,
                active=candidate.source_index in active_source_indexes,
                source_child_count=len(candidate.children),
            )
            if not child.active:
                child.insufficient_reason = (
                    f"总预算 {self.config.budget} 小于候选中数 "
                    f"{len(self.game.root.children)}；按先验降序保留前 "
                    f"{active_count} 个分支，本分支进入预算不足队列"
                )
            self.root.children.append(child)
            self.nodes.append(child)
            self._node_by_id[child.node_id] = child

    def run(self) -> dict[str, Any]:
        for iteration in range(1, self.config.budget + 1):
            self._simulate(iteration)
        self._validate_statistics(self.root)
        return self._build_result()

    def _simulate(self, iteration: int) -> None:
        if self.used_budget >= self.config.budget:
            return
        path = [self.root]
        node = self.root

        while True:
            if not node.expanded:
                self._expand(node, iteration)
                if node.children:
                    child = self._select_child(node, iteration)
                    path.append(child)
                    target = child
                else:
                    target = node
                break

            if not node.children:
                target = node
                break

            child = self._select_child(node, iteration)
            path.append(child)
            node = child

        self._evaluate_and_backup(path, target, iteration)

    def _expand(self, node: SearchNode, iteration: int) -> None:
        node.expanded = True
        self._expansion_counter += 1
        node.expansion_index = self._expansion_counter
        node.expansion_iteration = iteration
        node.source_child_count = len(node.source.children)

        ordered = sorted(
            node.source.children,
            key=lambda child: (-child.prior, child.source_index),
        )
        retained = ordered[: self.config.max_children]
        omitted = ordered[self.config.max_children :]
        for position, source_child in enumerate(retained):
            child = SearchNode(
                node_id=f"{node.node_id}/c{position}",
                parent=node,
                source=source_child,
                move=source_child.move,
                prior=source_child.prior,
                order=position,
                depth=node.depth + 1,
                source_child_count=len(source_child.children),
            )
            node.children.append(child)
            self.nodes.append(child)
            self._node_by_id[child.node_id] = child

        node.omitted_children = len(omitted)
        node.cap_hit = bool(omitted)
        node.omitted_source_ids = [child.source_id for child in omitted]
        self.expansions.append(
            {
                "iteration": iteration,
                "expansion_index": node.expansion_index,
                "node_id": node.node_id,
                "parent_id": node.parent.node_id if node.parent else None,
                "move": node.move,
                "source_child_count": len(node.source.children),
                "cap": self.config.max_children,
                "created_count": len(retained),
                "created_children": [
                    {
                        "node_id": child.node_id,
                        "source_id": child.source.source_id,
                        "move": child.move,
                        "prior": round(child.prior, 12),
                    }
                    for child in node.children
                ],
                "omitted_count": len(omitted),
                "omitted_source_ids": node.omitted_source_ids,
                "cap_hit": node.cap_hit,
                "terminal": not retained,
                "basis": "子节点按先验降序，先验相同按输入序号升序，保留前 max_children 个",
            }
        )

    def _selection_rows(self, parent: SearchNode) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        root_visit_scale = math.sqrt(parent.visits + 1.0)
        for child in parent.children:
            if not child.active:
                continue
            q = child.win_rate if child.visits else 0.0
            if child.visits == 0:
                exploration = math.inf
                score = math.inf
                basis = "unvisited_priority"
            else:
                exploration = (
                    self.config.c_puct
                    * child.prior
                    * root_visit_scale
                    / (1.0 + child.visits)
                )
                score = q + exploration
                basis = "exploration" if exploration > q else "exploitation"
            rows.append(
                {
                    "node_id": child.node_id,
                    "move": child.move,
                    "prior": child.prior,
                    "visits_before": child.visits,
                    "q": q,
                    "exploration": exploration,
                    "score": score,
                    "basis": basis,
                    "order": child.order,
                }
            )
        return rows

    def _select_child(self, parent: SearchNode, iteration: int) -> SearchNode:
        rows = self._selection_rows(parent)
        if not rows:
            raise RuntimeError(f"节点 {parent.node_id} 没有可选择子节点")

        if any(row["visits_before"] == 0 for row in rows):
            top_score = math.inf
            tied = [row for row in rows if row["visits_before"] == 0]
            tie_kind = "unvisited_priority"
        else:
            top_score = max(row["score"] for row in rows)
            tied = [
                row
                for row in rows
                if abs(row["score"] - top_score) <= self.config.tie_tolerance
            ]
            tie_kind = "uct_score"
        tied.sort(key=lambda row: (-row["prior"], row["order"]))
        selected = tied[0]
        child = self._node_by_id[selected["node_id"]]
        child.selected_count += 1
        child.last_selection_basis = selected["basis"]
        child.selection_basis_counts[selected["basis"]] = (
            child.selection_basis_counts.get(selected["basis"], 0) + 1
        )

        alternatives = sorted(
            rows,
            key=lambda row: (
                row["visits_before"] != 0,
                -row["score"] if math.isfinite(row["score"]) else 0,
                -row["prior"],
                row["order"],
            ),
        )
        self.selections.append(
            {
                "iteration": iteration,
                "parent_id": parent.node_id,
                "depth": parent.depth,
                "parent_visits_before": parent.visits,
                "selected_id": child.node_id,
                "selected_move": child.move,
                "selected_prior": round(child.prior, 12),
                "selected_visits_before": child.visits,
                "selected_q_before": round(float(selected["q"]), 12),
                "selected_exploration": (
                    None
                    if not math.isfinite(selected["exploration"])
                    else round(float(selected["exploration"]), 12)
                ),
                "selected_score": (
                    None
                    if not math.isfinite(selected["score"])
                    else round(float(selected["score"]), 12)
                ),
                "selected_score_display": (
                    "+inf" if not math.isfinite(selected["score"]) else None
                ),
                "selection_basis": selected["basis"],
                "tie_break_applied": len(tied) > 1,
                "tie_kind": tie_kind,
                "tie_rule": TIE_RULE,
                "tie_candidates": [
                    {
                        "node_id": row["node_id"],
                        "move": row["move"],
                        "prior": round(row["prior"], 12),
                        "score": (
                            None
                            if not math.isfinite(row["score"])
                            else round(float(row["score"]), 12)
                        ),
                        "order": row["order"],
                    }
                    for row in tied
                ],
                "alternatives": [
                    {
                        "node_id": row["node_id"],
                        "move": row["move"],
                        "prior": round(row["prior"], 12),
                        "visits_before": row["visits_before"],
                        "q": round(float(row["q"]), 12),
                        "exploration": (
                            None
                            if not math.isfinite(row["exploration"])
                            else round(float(row["exploration"]), 12)
                        ),
                        "score": (
                            None
                            if not math.isfinite(row["score"])
                            else round(float(row["score"]), 12)
                        ),
                    }
                    for row in alternatives[:6]
                ],
            }
        )
        return child

    def _rollout(self, node: SearchNode) -> dict[str, Any]:
        base_evaluation = float(node.source.evaluation)
        eval_index = node.direct_visits
        material = (
            f"seed={self.config.seed}|node={node.node_id}|eval={eval_index}|"
            f"base={base_evaluation:.12f}"
        )
        digest = hashlib.blake2b(material.encode("utf-8"), digest_size=8).digest()
        rng_seed = int.from_bytes(digest, "little", signed=False)
        rng = np.random.Generator(np.random.PCG64(rng_seed))
        random_u = float(rng.random())
        raw_value = base_evaluation + self.config.rollout_noise * (2.0 * random_u - 1.0)
        value = min(1.0, max(0.0, raw_value))
        return {
            "base_evaluation": base_evaluation,
            "eval_index": eval_index,
            "stable_key": material,
            "stable_key_hash": digest.hex(),
            "random_u": random_u,
            "noise": self.config.rollout_noise,
            "raw_value": raw_value,
            "value": value,
            "source": "lightweight_heuristic_plus_deterministic_rollout",
        }

    def _evaluate_and_backup(
        self,
        path: list[SearchNode],
        target: SearchNode,
        iteration: int,
    ) -> None:
        rollout = self._rollout(target)
        value = rollout["value"]
        before = {
            node.node_id: {
                "visits": node.visits,
                "value_sum": node.value_sum,
            }
            for node in path
        }
        for node in path:
            node.add_visit(value, direct=node is target)
        self.used_budget += 1
        self.evaluations.append(
            {
                "iteration": iteration,
                "path": [node.node_id for node in path],
                "path_moves": [node.move for node in path[1:]],
                "evaluation_node_id": target.node_id,
                "evaluation_move": target.move,
                "base_evaluation": round(rollout["base_evaluation"], 12),
                "eval_index": rollout["eval_index"],
                "stable_key": rollout["stable_key"],
                "stable_key_hash": rollout["stable_key_hash"],
                "random_u": round(rollout["random_u"], 15),
                "rollout_noise": rollout["noise"],
                "raw_value": round(rollout["raw_value"], 15),
                "backpropagated_value": round(value, 15),
                "source": rollout["source"],
                "backup": [
                    {
                        "node_id": node.node_id,
                        "move": node.move,
                        "visits_before": before[node.node_id]["visits"],
                        "visits_after": node.visits,
                        "value_sum_before": round(before[node.node_id]["value_sum"], 15),
                        "value_sum_after": round(node.value_sum, 15),
                        "direct_update": node is target,
                    }
                    for node in path
                ],
            }
        )

    def _validate_statistics(self, node: SearchNode) -> None:
        for child in node.children:
            self._validate_statistics(child)
        expected_visits = node.direct_visits + sum(child.visits for child in node.children)
        expected_value = node.direct_value_sum + sum(
            child.value_sum for child in node.children
        )
        if node.visits != expected_visits:
            raise RuntimeError(
                f"统计不一致 {node.node_id}: visits={node.visits}, "
                f"decomposed={expected_visits}"
            )
        if not math.isclose(node.value_sum, expected_value, rel_tol=0.0, abs_tol=1e-12):
            raise RuntimeError(
                f"统计不一致 {node.node_id}: value_sum={node.value_sum}, "
                f"decomposed={expected_value}"
            )
        if len(node.outcomes) != node.visits:
            raise RuntimeError(
                f"统计不一致 {node.node_id}: outcomes={len(node.outcomes)}, "
                f"visits={node.visits}"
            )
        sample_sum = float(np.sum(node.outcomes, dtype=np.float64)) if node.outcomes else 0.0
        if not math.isclose(node.value_sum, sample_sum, rel_tol=0.0, abs_tol=1e-12):
            raise RuntimeError(f"统计不一致 {node.node_id}: outcomes sum")

    def _node_record(self, node: SearchNode) -> dict[str, Any]:
        outcome_std = (
            float(np.std(node.outcomes, ddof=0)) if len(node.outcomes) >= 2 else 0.0
        )
        return {
            "node_id": node.node_id,
            "parent_id": node.parent.node_id if node.parent else None,
            "move": node.move,
            "depth": node.depth,
            "prior": round(node.prior, 12),
            "source_id": node.source.source_id,
            "source_evaluation": round(node.source.evaluation, 12),
            "source_child_count": node.source_child_count,
            "is_root_candidate": node.is_root_candidate,
            "active": node.active,
            "insufficient_reason": node.insufficient_reason,
            "expanded": node.expanded,
            "expansion_index": node.expansion_index,
            "expansion_iteration": node.expansion_iteration,
            "children": [child.node_id for child in node.children],
            "visits": node.visits,
            "value_sum": round(node.value_sum, 15),
            "win_rate": None if node.win_rate is None else round(node.win_rate, 15),
            "direct_visits": node.direct_visits,
            "direct_value_sum": round(node.direct_value_sum, 15),
            "child_visits": node.child_visits,
            "child_value_sum": round(node.child_value_sum, 15),
            "decomposition": {
                "visits_equation": (
                    f"{node.direct_visits} direct + {node.child_visits} child "
                    f"= {node.visits}"
                ),
                "value_consistent": math.isclose(
                    node.value_sum,
                    node.direct_value_sum + node.child_value_sum,
                    rel_tol=0.0,
                    abs_tol=1e-12,
                ),
            },
            "outcome_std": round(outcome_std, 15),
            "outcome_min": round(float(min(node.outcomes)), 15) if node.outcomes else None,
            "outcome_max": round(float(max(node.outcomes)), 15) if node.outcomes else None,
            "selected_count": node.selected_count,
            "last_selection_basis": node.last_selection_basis,
            "selection_basis_counts": node.selection_basis_counts,
            "cap_hit": node.cap_hit,
            "omitted_children": node.omitted_children,
            "omitted_source_ids": node.omitted_source_ids,
        }

    def _candidate_record(
        self,
        node: SearchNode,
        *,
        rank: int | None,
        root_visits: int,
    ) -> dict[str, Any]:
        win_rate = node.win_rate
        visit_share = node.visits / root_visits if root_visits else 0.0
        composite = (
            0.55 * visit_share
            + 0.35 * (win_rate if win_rate is not None else 0.0)
            + 0.10 * node.prior
        )
        if not node.active:
            status = "budget_insufficient"
            status_text = "预算不足，未分配模拟"
        elif node.visits == 0:
            status = "zero_visits"
            status_text = "已激活但未获得访问"
        else:
            status = "searched"
            status_text = "已搜索"

        final_exploration: float | None = None
        final_score: float | None = None
        if node.visits:
            final_exploration = (
                self.config.c_puct
                * node.prior
                * math.sqrt(self.root.visits + 1.0)
                / (1.0 + node.visits)
            )
            final_score = (win_rate or 0.0) + final_exploration

        return {
            "rank": rank,
            "node_id": node.node_id,
            "source_id": node.source.source_id,
            "move": node.move,
            "visits": node.visits,
            "completed_simulations": node.visits,
            "win_rate": None if win_rate is None else round(win_rate, 15),
            "value_sum": round(node.value_sum, 15),
            "prior": round(node.prior, 12),
            "visit_share": round(visit_share, 15),
            "composite_score": round(composite, 15),
            "final_q": None if win_rate is None else round(win_rate, 15),
            "final_exploration": (
                None if final_exploration is None else round(final_exploration, 15)
            ),
            "final_uct": None if final_score is None else round(final_score, 15),
            "status": status,
            "status_text": status_text,
            "active": node.active,
            "expanded": node.expanded,
            "cap_hit": node.cap_hit,
            "omitted_children": node.omitted_children,
            "outcome_std": (
                round(float(np.std(node.outcomes, ddof=0)), 15)
                if len(node.outcomes) >= 2
                else 0.0
            ),
        }

    def _rank_candidates(
        self, candidates: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        ranked = sorted(
            candidates,
            key=lambda item: (
                0 if item["visits"] > 0 else 1,
                -item["visits"],
                -(item["win_rate"] if item["win_rate"] is not None else -1.0),
                -item["composite_score"],
                -item["prior"],
                int(item["node_id"].rsplit("c", 1)[-1]),
            ),
        )
        for rank, item in enumerate(ranked, start=1):
            item["rank"] = rank
        return ranked

    def _main_variation(
        self, ranking: list[dict[str, Any]]
    ) -> dict[str, Any]:
        if not ranking:
            return {"steps": [], "stop_reason": "no_candidates", "stop_text": "无候选着法"}
        top = self._node_by_id[ranking[0]["node_id"]]
        steps: list[dict[str, Any]] = []

        def append_step(node: SearchNode, ply: int) -> None:
            steps.append(
                {
                    "ply": ply,
                    "node_id": node.node_id,
                    "source_id": node.source.source_id,
                    "move": node.move,
                    "visits": node.visits,
                    "win_rate": (
                        None if node.win_rate is None else round(node.win_rate, 15)
                    ),
                    "prior": round(node.prior, 12),
                    "cap_hit": node.cap_hit,
                    "omitted_children": node.omitted_children,
                }
            )

        append_step(top, 1)
        if not top.active:
            return {
                "steps": steps,
                "stop_reason": "budget_insufficient",
                "stop_text": top.insufficient_reason,
                "stop_node_id": top.node_id,
            }
        if top.visits == 0:
            return {
                "steps": steps,
                "stop_reason": "zero_visits",
                "stop_text": "根候选着法访问次数为 0，无法继续安全路径",
                "stop_node_id": top.node_id,
            }
        if top.cap_hit:
            return {
                "steps": steps,
                "stop_reason": "expansion_cap",
                "stop_text": (
                    f"节点 {top.node_id} 有 {top.omitted_children} 个子着法被单节点"
                    f"扩展上限 {self.config.max_children} 截断"
                ),
                "stop_node_id": top.node_id,
            }

        current = top
        ply = 2
        while True:
            if not current.children:
                if current.source_child_count == 0:
                    reason = "terminal"
                    text = f"节点 {current.node_id} 是终局节点，没有可扩展着法"
                elif current.cap_hit:
                    reason = "expansion_cap"
                    text = (
                        f"节点 {current.node_id} 因单节点扩展上限截断，"
                        f"省略 {current.omitted_children} 个子着法"
                    )
                else:
                    reason = "frontier_unexpanded"
                    text = (
                        f"节点 {current.node_id} 尚未展开，也未记录已访问子节点，"
                        "安全路径在此停止"
                    )
                return {
                    "steps": steps,
                    "stop_reason": reason,
                    "stop_text": text,
                    "stop_node_id": current.node_id,
                }

            ordered = sorted(
                current.children,
                key=lambda child: (
                    -child.visits,
                    -(child.win_rate if child.win_rate is not None else -1.0),
                    -child.prior,
                    child.order,
                ),
            )
            next_node = ordered[0]
            append_step(next_node, ply)
            if next_node.visits == 0:
                return {
                    "steps": steps,
                    "stop_reason": "zero_visits",
                    "stop_text": (
                        f"访问次数最多的子节点 {next_node.node_id} 访问次数为 0"
                    ),
                    "stop_node_id": next_node.node_id,
                }
            if next_node.cap_hit:
                return {
                    "steps": steps,
                    "stop_reason": "expansion_cap",
                    "stop_text": (
                        f"节点 {next_node.node_id} 被单节点扩展上限截断，"
                        f"省略 {next_node.omitted_children} 个子着法"
                    ),
                    "stop_node_id": next_node.node_id,
                }
            current = next_node
            ply += 1

    def _annotations(
        self, ranking: list[dict[str, Any]]
    ) -> dict[str, Any]:
        rollout_std = self.config.rollout_noise / math.sqrt(3.0)
        volatile_threshold = max(0.05, 1.5 * rollout_std)
        candidate_count = max(1, len(self.root.children))
        concentration_threshold = min(
            0.65, max(0.30, 1.75 / candidate_count)
        )
        subtree_concentration_threshold = 0.72
        abandoned: list[dict[str, Any]] = []
        for candidate in ranking:
            node = self._node_by_id[candidate["node_id"]]
            if not node.active:
                abandoned.append(
                    {
                        "type": "abandoned",
                        "reason_code": "budget_insufficient",
                        "node_id": node.node_id,
                        "move": node.move,
                        "reason": (
                            f"{node.insufficient_reason}；先验 {node.prior:.4f}，"
                            f"访问 {node.visits}/{self.root.visits}"
                        ),
                        "stats": {
                            "visits": node.visits,
                            "root_visits": self.root.visits,
                            "prior": round(node.prior, 12),
                        },
                    }
                )
            elif node.visits == 0:
                abandoned.append(
                    {
                        "type": "abandoned",
                        "reason_code": "zero_visits",
                        "node_id": node.node_id,
                        "move": node.move,
                        "reason": (
                            f"根候选着法访问为 0，先验 {node.prior:.4f}；"
                            f"根总访问 {self.root.visits}"
                        ),
                        "stats": {
                            "visits": 0,
                            "root_visits": self.root.visits,
                            "prior": round(node.prior, 12),
                        },
                    }
                )

        zero_leaf_nodes = [
            node
            for node in self.nodes
            if node.parent is not None and node.visits == 0 and node.depth > 1
        ]
        for node in zero_leaf_nodes[:12]:
            abandoned.append(
                {
                    "type": "abandoned",
                    "reason_code": "zero_visits_subtree",
                    "node_id": node.node_id,
                    "move": node.move,
                    "reason": (
                        f"该分支访问为 0；父节点 {node.parent.node_id} 已有 "
                        f"{node.parent.visits} 次访问，先验 {node.prior:.4f}"
                    ),
                    "stats": {
                        "visits": 0,
                        "parent_visits": node.parent.visits,
                        "prior": round(node.prior, 12),
                    },
                }
            )

        volatile_nodes = [
            node
            for node in self.nodes
            if node.parent is not None
            and node.visits >= 2
            and len(node.outcomes) >= 2
        ]
        volatile_nodes.sort(
            key=lambda node: (-float(np.std(node.outcomes, ddof=0)), node.node_id)
        )
        volatile: list[dict[str, Any]] = []
        for node in volatile_nodes:
            std = float(np.std(node.outcomes, ddof=0))
            if std < volatile_threshold:
                continue
            volatile.append(
                {
                    "type": "volatile",
                    "reason_code": "high_outcome_variance",
                    "node_id": node.node_id,
                    "move": node.move,
                    "reason": (
                        f"回传样本标准差 {std:.4f} ≥ {volatile_threshold:.4f}；"
                        f"访问 {node.visits}，"
                        f"均值 {(node.win_rate or 0.0):.4f}，"
                        f"范围 [{min(node.outcomes):.4f}, {max(node.outcomes):.4f}]"
                    ),
                    "stats": {
                        "visits": node.visits,
                        "mean": round(node.win_rate or 0.0, 12),
                        "std": round(std, 12),
                        "min": round(min(node.outcomes), 12),
                        "max": round(max(node.outcomes), 12),
                    },
                }
            )
            if len(volatile) >= 10:
                break

        concentrated: list[dict[str, Any]] = []
        if self.root.visits:
            top_candidate = max(
                self.root.children,
                key=lambda child: (
                    child.visits,
                    child.win_rate if child.win_rate is not None else -1.0,
                    child.prior,
                    -child.order,
                ),
            )
            share = top_candidate.visits / self.root.visits
            if share >= concentration_threshold:
                concentrated.append(
                    {
                        "type": "concentrated",
                        "reason_code": "root_visit_concentration",
                        "node_id": top_candidate.node_id,
                        "move": top_candidate.move,
                        "reason": (
                            f"根层访问集中：{top_candidate.visits}/{self.root.visits} "
                            f"= {share:.1%} ≥ {concentration_threshold:.1%}；先验 "
                            f"{top_candidate.prior:.4f}"
                        ),
                        "stats": {
                            "visits": top_candidate.visits,
                            "root_visits": self.root.visits,
                            "share": round(share, 12),
                            "prior": round(top_candidate.prior, 12),
                        },
                    }
                )

        internal_nodes = [
            node
            for node in self.nodes
            if node.children and sum(child.visits for child in node.children) >= 4
        ]
        for node in internal_nodes:
            total = sum(child.visits for child in node.children)
            top_child = max(
                node.children,
                key=lambda child: (
                    child.visits,
                    child.win_rate if child.win_rate is not None else -1.0,
                    child.prior,
                    -child.order,
                ),
            )
            share = top_child.visits / total
            if share >= subtree_concentration_threshold:
                concentrated.append(
                    {
                        "type": "concentrated",
                        "reason_code": "subtree_visit_concentration",
                        "node_id": top_child.node_id,
                        "move": top_child.move,
                        "reason": (
                            f"子树访问集中：{top_child.visits}/{total} = {share:.1%} "
                            f"≥ {subtree_concentration_threshold:.1%}；"
                            f"节点 {node.node_id} 总访问 {node.visits}"
                        ),
                        "stats": {
                            "visits": top_child.visits,
                            "sibling_visits": total,
                            "share": round(share, 12),
                            "parent_visits": node.visits,
                            "prior": round(top_child.prior, 12),
                        },
                    }
                )
                if len(concentrated) >= 11:
                    break

        return {
            "abandoned": abandoned,
            "volatile": volatile,
            "concentrated": concentrated,
            "thresholds": {
                "volatile_std": round(volatile_threshold, 12),
                "volatile_formula": (
                    "max(0.05, 1.5 * rollout_noise / sqrt(3))"
                ),
                "root_concentration_share": round(concentration_threshold, 12),
                "root_concentration_formula": (
                    "min(0.65, max(0.30, 1.75 / candidate_count))"
                ),
                "subtree_concentration_share": subtree_concentration_threshold,
            },
        }

    def _ledger(
        self,
        ranking: list[dict[str, Any]],
    ) -> dict[str, Any]:
        by_id = {item["node_id"]: item for item in ranking}
        items: list[dict[str, Any]] = []
        for node in self.root.children:
            subtree = [
                item
                for item in self.nodes
                if item is node or item.node_id.startswith(node.node_id + "/")
            ]
            candidate_summary = by_id[node.node_id]
            items.append(
                {
                    "candidate_id": node.node_id,
                    "move": node.move,
                    "rank": candidate_summary["rank"],
                    "status": candidate_summary["status"],
                    "active": node.active,
                    "budget_insufficient": not node.active,
                    "allocated_simulations": node.visits,
                    "completed_simulations": node.visits,
                    "uncompleted_allocations": 0,
                    "expected_share_from_prior": round(
                        node.prior * self.config.budget, 12
                    ),
                    "visit_share": round(
                        node.visits / self.root.visits if self.root.visits else 0.0,
                        15,
                    ),
                    "truncated_expansions": sum(1 for item in subtree if item.cap_hit),
                    "omitted_children": sum(
                        item.omitted_children for item in subtree
                    ),
                    "selection_events_in_subtree": sum(
                        1
                        for event in self.selections
                        if event["selected_id"] == node.node_id
                        or event["selected_id"].startswith(node.node_id + "/")
                    ),
                }
            )

        assigned = sum(item["allocated_simulations"] for item in items)
        completed = self.used_budget
        unspent = self.config.budget - completed
        insufficient_count = sum(1 for item in items if item["budget_insufficient"])
        tie_events = sum(1 for event in self.selections if event["tie_break_applied"])
        truncated_expansions = sum(
            1 for event in self.expansions if event["cap_hit"]
        )
        omitted_children = sum(event["omitted_count"] for event in self.expansions)
        reconciliation_items = [
            {
                "key": "assigned_to_root_candidates",
                "budget_units": assigned,
                "details": "每个根候选的访问次数即其实际完成的模拟次数",
            },
            {
                "key": "unspent_budget",
                "budget_units": unspent,
                "details": "搜索循环在 used_budget == total_budget 时停止",
            },
            {
                "key": "tie_break_decisions",
                "budget_units": 0,
                "decision_count": tie_events,
                "details": "平局裁决不额外消耗预算；选中的一次模拟已计入分项访问",
            },
            {
                "key": "expansion_cap_omissions",
                "budget_units": 0,
                "expansion_count": truncated_expansions,
                "omitted_children": omitted_children,
                "details": "被扩展上限截断的子着法不创建节点，也不消耗模拟预算",
            },
            {
                "key": "budget_insufficient_marks",
                "budget_units": 0,
                "branch_count": insufficient_count,
                "details": "预算不足标记仅说明分支未进入根选择池，不产生模拟消耗",
            },
        ]
        return {
            "budget_total": self.config.budget,
            "assigned_total": assigned,
            "completed_total": completed,
            "difference_total": self.config.budget - completed,
            "completion_equation": (
                f"{assigned} assigned + {unspent} unspent = "
                f"{self.config.budget} total"
            ),
            "candidates": items,
            "reconciliation": reconciliation_items,
            "tie_break_events": tie_events,
            "truncated_expansions": truncated_expansions,
            "omitted_children": omitted_children,
            "budget_insufficient_branches": insufficient_count,
        }

    def _recommendation_evidence(
        self,
        ranking: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not ranking:
            return {"summary": "无候选着法", "top": None, "runner_up": None}
        top = ranking[0]
        top_node = self._node_by_id[top["node_id"]]
        runner = ranking[1] if len(ranking) > 1 else None
        root_events = [
            event
            for event in self.selections
            if event["parent_id"] == "root" and event["selected_id"] == top_node.node_id
        ]
        basis_counts = {
            "unvisited_priority": 0,
            "exploration": 0,
            "exploitation": 0,
        }
        for event in root_events:
            basis_counts[event["selection_basis"]] += 1
        tie_count = sum(1 for event in root_events if event["tie_break_applied"])

        chosen_child = None
        if top_node.children:
            child = max(
                top_node.children,
                key=lambda item: (
                    item.visits,
                    item.win_rate if item.win_rate is not None else -1.0,
                    item.prior,
                    -item.order,
                ),
            )
            chosen_child = {
                "node_id": child.node_id,
                "move": child.move,
                "visits": child.visits,
                "win_rate": (
                    None if child.win_rate is None else round(child.win_rate, 15)
                ),
                "prior": round(child.prior, 12),
            }

        runner_delta: dict[str, Any] | None = None
        if runner is not None:
            runner_delta = {
                "candidate": runner["move"],
                "visits_delta": top["visits"] - runner["visits"],
                "win_rate_delta": (
                    None
                    if top["win_rate"] is None or runner["win_rate"] is None
                    else round(top["win_rate"] - runner["win_rate"], 15)
                ),
                "prior_delta": round(top["prior"] - runner["prior"], 15),
                "composite_delta": round(
                    top["composite_score"] - runner["composite_score"], 15
                ),
            }

        if top["status"] != "searched":
            summary = (
                f"没有可用的预算完成搜索；按先验显示候选 {top['move']}，"
                "但它未被访问，不能作为有效推荐。"
            )
        elif runner is None:
            summary = (
                f"推荐 {top['move']}：唯一候选，访问 {top['visits']}，"
                f"胜率 {top['win_rate']:.4f}。"
            )
        else:
            runner_win_text = (
                "次选未被访问"
                if runner_delta["win_rate_delta"] is None
                else f"胜率差 {runner_delta['win_rate_delta']:+.4f}"
            )
            summary = (
                f"推荐 {top['move']}：访问 {top['visits']} 次"
                f"（占根预算 {top['visit_share']:.1%}），"
                f"胜率 {top['win_rate']:.4f}，先验 {top['prior']:.4f}；"
                f"较次选 {runner['move']} 多 {runner_delta['visits_delta']} 次访问，"
                f"{runner_win_text}。"
            )
        return {
            "summary": summary,
            "top": top,
            "runner_up": runner,
            "runner_up_delta": runner_delta,
            "root_selection_events": len(root_events),
            "root_selection_basis_counts": basis_counts,
            "root_tie_break_count": tie_count,
            "best_child": chosen_child,
            "formula": (
                "综合评分 = 0.55 * 访问份额 + 0.35 * 胜率 + 0.10 * 归一化先验；"
                "推荐排序优先访问次数，再按胜率、综合评分、先验和输入序号裁决"
            ),
        }

    def _build_result(self) -> dict[str, Any]:
        root_visits = self.root.visits
        draft_candidates = [
            self._candidate_record(
                candidate, rank=None, root_visits=root_visits
            )
            for candidate in self.root.children
        ]
        ranking = self._rank_candidates(draft_candidates)
        main_variation = self._main_variation(ranking)
        annotations = self._annotations(ranking)
        ledger = self._ledger(ranking)
        nodes = [self._node_record(node) for node in self.nodes]
        recommendation = self._recommendation_evidence(ranking)
        root_q = self.root.win_rate

        return {
            "schema_version": 1,
            "game": self.game.to_public_dict(),
            "config": self.config.to_public_dict(),
            "summary": {
                "game_id": self.game.game_id,
                "title": self.game.title,
                "budget": self.config.budget,
                "completed_simulations": self.used_budget,
                "seed": self.config.seed,
                "max_children": self.config.max_children,
                "recommended_move": (
                    ranking[0]["move"] if ranking and ranking[0]["visits"] else None
                ),
                "recommended_node_id": ranking[0]["node_id"] if ranking else None,
                "root_visits": root_visits,
                "root_win_rate": None if root_q is None else round(root_q, 15),
                "root_value_sum": round(self.root.value_sum, 15),
                "candidate_count": len(self.root.children),
                "active_candidate_count": sum(
                    1 for child in self.root.children if child.active
                ),
                "node_count": len(self.nodes),
                "selection_event_count": len(self.selections),
                "evaluation_count": len(self.evaluations),
                "expansion_count": len(self.expansions),
                "strict_budget_ok": self.used_budget <= self.config.budget,
                "node_stats_consistent": True,
            },
            "ranking": ranking,
            "main_variation": main_variation,
            "key_branches": annotations,
            "ledger": ledger,
            "recommendation_evidence": recommendation,
            "trace": {
                "nodes": nodes,
                "selections": self.selections,
                "expansions": self.expansions,
                "evaluations": self.evaluations,
            },
        }


def run_search(game: GameSpec, config: SearchConfig) -> dict[str, Any]:
    return SearchEngine(game, config).run()
