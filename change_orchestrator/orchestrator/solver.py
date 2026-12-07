"""冲突图上的互斥串行批次求解（业务要求 3）。

模型：
- 批次是冲突图的独立集（同批任意两变更无冲突边），即图染色的颜色类；
- 批次按序编号，偏序边 u->v 满足 batch(u) <= batch(v)；
  若该偏序同时是冲突边（上下游必然冲突），不等式收紧为严格小于；
- 以“批次数最少”为目标：先用最大团与严格偏序链给出下界，
  再用 MRV 回溯在 [lb, 贪心上界] 上找首个可行 k，保证基准样本可证明最优；
- 容量约束在批内顺序确定后做保守口径切分（见 split_ordered_for_capacity）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .conflicts import ConflictAnalysis
from .models import Change, WindowSpec


class SearchBudgetExceeded(RuntimeError):
    pass


@dataclass
class BatchSolveResult:
    assignments: dict[str, int]
    batch_count: int
    min_conflict_batches: int
    ordered_min_batches: int
    optimal_proven: bool
    fallback_used: bool = False
    search_nodes: int = 0
    lower_bound: dict[str, Any] = field(default_factory=dict)
    solver_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "assignments": dict(sorted(self.assignments.items(), key=lambda kv: (kv[1], kv[0]))),
            "batch_count": self.batch_count,
            "min_conflict_batches_clique_lb": self.min_conflict_batches,
            "ordered_min_batches": self.ordered_min_batches,
            "optimal_proven": self.optimal_proven,
            "fallback_used": self.fallback_used,
            "search_nodes": self.search_nodes,
            "lower_bound": self.lower_bound,
            "solver_notes": self.solver_notes,
        }


def max_clique_size(nodes: list[str], adjacency: dict[str, set[str]]) -> int:
    """位掩码 Bron–Kerbosch 风格最大团（带染色上界剪枝），小规模图精确。"""
    index = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    adj_mask = [0] * n
    for node in nodes:
        i = index[node]
        for nb in adjacency.get(node, ()):
            if nb in index:
                adj_mask[i] |= 1 << index[nb]

    best = 0
    nodes_all = (1 << n) - 1

    def color_bound(candidates: int) -> int:
        # 贪心染色给出候选集色数上界，作为团大小剪枝
        colors = 0
        remaining = candidates
        while remaining:
            colors += 1
            available = remaining
            independent = 0
            while available:
                bit = available & -available
                v = bit.bit_length() - 1
                independent |= bit
                available ^= bit
                # 同色内不能有边：从 available 中移除 v 的邻居
                available &= ~adj_mask[v]
            remaining &= ~independent
        return colors

    def dfs(size: int, candidates: int) -> None:
        nonlocal best
        if size + color_bound(candidates) <= best:
            return
        if candidates == 0:
            best = max(best, size)
            return
        # 选候选中度数（候选内）最大的节点先扩展
        cand = candidates
        pivot = -1
        best_deg = -1
        while cand:
            bit = cand & -cand
            v = bit.bit_length() - 1
            deg = (adj_mask[v] & candidates).bit_count()
            if deg > best_deg:
                best_deg, pivot = deg, v
            cand ^= bit
        # 枚举 pivot 及其非邻居（最大团必含其一）
        branch = candidates & ~adj_mask[pivot] if pivot >= 0 else candidates
        while branch:
            bit = branch & -branch
            v = bit.bit_length() - 1
            dfs(size + 1, candidates & adj_mask[v])
            candidates ^= bit
            branch ^= bit

    dfs(0, nodes_all)
    return best


def strict_chain_lower_bound(
    nodes: list[str], analysis: ConflictAnalysis
) -> tuple[int, list[list[str]]]:
    """统计“偏序边同时是冲突边”的最长严格链长度（边数+1）。"""
    node_set = set(nodes)
    strict_edges: list[tuple[str, str]] = []
    for edge in analysis.precedence_edges:
        if edge.before not in node_set or edge.after not in node_set:
            continue
        if analysis.pair_between(edge.before, edge.after) is not None:
            strict_edges.append((edge.before, edge.after))
    succ: dict[str, list[str]] = {n: [] for n in nodes}
    indeg: dict[str, int] = {n: 0 for n in nodes}
    for u, v in strict_edges:
        succ[u].append(v)
        indeg[v] += 1
    # 图在剔除环节点后应为 DAG；Kahn + DP 求最长路径
    from collections import deque

    queue = deque(sorted(n for n in nodes if indeg[n] == 0))
    dp: dict[str, int] = {n: 1 for n in nodes}
    longest = 1
    longest_path: list[str] = []
    parent: dict[str, str | None] = {n: None for n in nodes}
    processed = 0
    while queue:
        u = queue.popleft()
        processed += 1
        for v in sorted(succ[u]):
            if dp[u] + 1 > dp[v]:
                dp[v] = dp[u] + 1
                parent[v] = u
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
        if dp[u] > longest:
            longest = dp[u]
            cur = u
            path: list[str] = []
            while cur is not None:
                path.append(cur)
                cur = parent[cur]
            longest_path = list(reversed(path))
    if processed < len(nodes):
        # 仍有环（理论上环节点已剔除），退化为边数下界
        return max(1, len(strict_edges)), []
    return longest, longest_path


def greedy_ordered_batches(
    nodes: list[str],
    changes_by_id: dict[str, Change],
    analysis: ConflictAnalysis,
) -> dict[str, int]:
    """拓扑优先 + 最早可行批次的确定性贪心构造（可行上界/兜底）。"""
    node_set = set(nodes)
    preds = {n: set(analysis.preds.get(n, set()) & node_set) for n in nodes}
    succs = {n: set(analysis.succs.get(n, set()) & node_set) for n in nodes}
    indeg = {n: len(preds[n]) for n in nodes}

    def topo_key(node: str) -> tuple[int, str]:
        start = changes_by_id[node].planned_start_minute
        return (start if start is not None else 10**9, node)

    ready = sorted((n for n in nodes if indeg[n] == 0), key=topo_key)
    order: list[str] = []
    while ready:
        node = ready.pop(0)
        order.append(node)
        for nxt in sorted(succs[node], key=topo_key):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=topo_key)
    if len(order) < len(nodes):  # 兜底：环残留时按 id 全量处理
        order = sorted(nodes)

    batch_members: list[list[str]] = []
    assignment: dict[str, int] = {}
    for node in order:
        floor = max((assignment[p] for p in preds[node] if p in assignment), default=0)
        placed = False
        for idx in range(floor, len(batch_members)):
            batch_no = idx + 1
            if any(analysis.pair_between(node, m) is not None
                   for m in batch_members[idx]):
                continue
            assignment[node] = batch_no
            batch_members[idx].append(node)
            placed = True
            break
        if not placed:
            assignment[node] = len(batch_members) + 1
            batch_members.append([node])
    return assignment


def exact_ordered_solve(
    nodes: list[str],
    analysis: ConflictAnalysis,
    k: int,
    node_budget: int = 300_000,
) -> tuple[dict[str, int] | None, int]:
    """MRV 回溯求 k 个有序批次位置下的可行赋值。返回 (assignment, nodes_visited)。"""
    n = len(nodes)
    if n == 0:
        return {}, 0
    index = {node: i for i, node in enumerate(nodes)}
    conflict_mask = [0] * n
    for node in nodes:
        i = index[node]
        for nb in analysis.adjacency.get(node, ()):
            if nb in index:
                conflict_mask[i] |= 1 << index[nb]

    pred_idx: list[list[int]] = [[] for _ in range(n)]
    succ_idx: list[list[int]] = [[] for _ in range(n)]
    for edge in analysis.precedence_edges:
        u, v = edge.before, edge.after
        if u in index and v in index:
            pred_idx[index[v]].append(index[u])
            succ_idx[index[u]].append(index[v])

    degree = [conflict_mask[i].bit_count() for i in range(n)]
    assignment = [-1] * n
    visited = 0
    budget_hit = False

    def domain_of(v: int) -> list[int]:
        domain = []
        for val in range(1, k + 1):
            ok = True
            cmask = conflict_mask[v]
            for u in range(n):
                if assignment[u] < 0 or u == v:
                    continue
                if (cmask >> u) & 1 and assignment[u] == val:
                    ok = False
                    break
                if u in pred_idx[v] and val < assignment[u]:
                    ok = False
                    break
                if u in succ_idx[v] and val > assignment[u]:
                    ok = False
                    break
            if ok:
                domain.append(val)
        return domain

    def backtrack() -> bool:
        nonlocal visited, budget_hit
        visited += 1
        if visited > node_budget:
            budget_hit = True
            return False
        unassigned = [i for i in range(n) if assignment[i] < 0]
        if not unassigned:
            return True
        # MRV 选变量，平局按冲突度数降序、id 升序
        best_v = -1
        best_domain: list[int] | None = None
        for v in unassigned:
            dom = domain_of(v)
            if not dom:
                return False
            if (best_domain is None
                    or len(dom) < len(best_domain)
                    or (len(dom) == len(best_domain)
                        and (degree[v] > degree[best_v]
                             or (degree[v] == degree[best_v]
                                 and nodes[v] < nodes[best_v])))):
                best_v, best_domain = v, dom
        assert best_domain is not None
        for val in best_domain:
            assignment[best_v] = val
            if backtrack():
                return True
            assignment[best_v] = -1
            if budget_hit:
                return False
        return False

    if backtrack():
        return {nodes[i]: assignment[i] for i in range(n)}, visited
    if budget_hit:
        raise SearchBudgetExceeded(f"回溯节点超过预算 {node_budget}")
    return None, visited


def solve_batches(
    changes: list[Change],
    analysis: ConflictAnalysis,
    excluded_nodes: set[str] | None = None,
) -> BatchSolveResult:
    """求解最小有序批次。excluded_nodes 为偏序环上节点（不参与编排）。"""
    excluded = excluded_nodes or set()
    changes_by_id = {c.change_id: c for c in changes}
    nodes = sorted(cid for cid in changes_by_id if cid not in excluded)
    notes: list[str] = []

    if not nodes:
        return BatchSolveResult(
            assignments={}, batch_count=0, min_conflict_batches=0,
            ordered_min_batches=0, optimal_proven=True,
            lower_bound={"clique_size": 0, "strict_chain_len": 0})

    clique_lb = max_clique_size(nodes, analysis.adjacency)
    chain_lb, chain_path = strict_chain_lower_bound(nodes, analysis)
    lb = max(clique_lb, chain_lb, 1)
    greedy_assignment = greedy_ordered_batches(nodes, changes_by_id, analysis)
    ub = max(greedy_assignment.values()) if greedy_assignment else 1
    notes.append(f"贪心构造上界 k={ub}；最大团下界={clique_lb}；严格偏序链下界={chain_lb}")
    if chain_path:
        notes.append("最长严格上下游链: " + " -> ".join(chain_path))

    total_nodes = 0
    last_visited = 0
    for k in range(lb, ub + 1):
        try:
            solution, visited = exact_ordered_solve(nodes, analysis, k)
            total_nodes += visited
            last_visited = visited
        except SearchBudgetExceeded:
            notes.append("精确回溯超出节点预算，回退到确定性贪心批次（最优性未证明）")
            return BatchSolveResult(
                assignments=greedy_assignment, batch_count=ub,
                min_conflict_batches=clique_lb, ordered_min_batches=ub,
                optimal_proven=False, fallback_used=True, search_nodes=total_nodes,
                lower_bound={"clique_size": clique_lb, "strict_chain_len": chain_lb,
                             "strict_chain_path": chain_path},
                solver_notes=notes)
        if solution is not None:
            used = max(solution.values())
            notes.append(f"k={k} 求得可行有序批次（回溯节点 {visited}），采用 k={used}")
            return BatchSolveResult(
                assignments=solution, batch_count=used,
                min_conflict_batches=clique_lb, ordered_min_batches=k,
                optimal_proven=(k == lb), search_nodes=total_nodes,
                lower_bound={"clique_size": clique_lb, "strict_chain_len": chain_lb,
                             "strict_chain_path": chain_path,
                             "greedy_upper_bound": ub},
                solver_notes=notes)

    # 理论上贪心 UB 一定可行，这里兜底
    notes.append("精确搜索未覆盖贪心解，使用贪心结果")
    return BatchSolveResult(
        assignments=greedy_assignment, batch_count=ub,
        min_conflict_batches=clique_lb, ordered_min_batches=ub,
        optimal_proven=False, fallback_used=True, search_nodes=total_nodes,
        lower_bound={"clique_size": clique_lb, "strict_chain_len": chain_lb,
                     "strict_chain_path": chain_path},
        solver_notes=notes)


def split_ordered_for_capacity(
    ordered_ids: list[str],
    changes_by_id: dict[str, Change],
    window: WindowSpec,
) -> tuple[list[list[str]], list[str], list[dict[str, Any]]]:
    """按批内顺序做窗口容量切分。

    返回 (segments, overlong_ids, split_trace)。
    - serial_sum（默认保守口径）：批时长=成员时长之和，每段 ≤ 窗口长度；
    - parallel_span：批占用=最大成员时长，仅当单个变更超长时剔除。
    """
    capacity = int(window.rule("batch_capacity_minutes", window.minutes) or window.minutes)
    accounting = window.rule("capacity_accounting", "serial_sum")
    overlong: list[str] = []
    viable: list[str] = []
    for cid in ordered_ids:
        duration = changes_by_id[cid].duration_minutes or 0
        if duration > capacity:
            overlong.append(cid)
        else:
            viable.append(cid)

    if accounting == "parallel_span":
        return [viable] if viable else [], overlong, [{
            "accounting": "parallel_span", "capacity_minutes": capacity,
            "note": "并行口径下批占用为最大变更时长"}]

    segments: list[list[str]] = []
    current: list[str] = []
    current_sum = 0
    trace: list[dict[str, Any]] = []
    for cid in viable:
        duration = changes_by_id[cid].duration_minutes or 0
        if current and current_sum + duration > capacity:
            segments.append(current)
            trace.append({
                "split_after": current[-1], "new_segment_start": cid,
                "segment_duration": current_sum, "capacity_minutes": capacity})
            current = [cid]
            current_sum = duration
        else:
            current.append(cid)
            current_sum += duration
    if current:
        segments.append(current)
    return segments, overlong, trace
