"""有限时间启发式求解器与小规模穷举最优核对。

启发式：
1. 按综合优先级降序，使用“最佳位置插入”构造初始方案（同时评估等待与切换）；
2. 在工位内/跨工位重定位、交换邻域上做最速下降局部搜索；
3. 达到局部最优后做随机扰动 + 随机化重建，直到时间预算耗尽；
4. 始终保留搜索过程中最优的可行（含未排惩罚）方案；预算耗尽返回当前最优，
   并以 reached_optimum=False 标记未证明最优。

穷举：枚举所有“轮对 -> 候选工位”分配与各工位内排列，用同一解码器评估，
用于小规模实例与启发式结果核对目标值。
"""
from __future__ import annotations

import itertools
import random
import time
from dataclasses import dataclass, field
from typing import Optional

from .model import (
    DecodeResult,
    ResourceModel,
    WheelJob,
    decode_schedule,
)


@dataclass
class SolveResult:
    best: DecodeResult
    routes: dict[str, list[str]]
    time_budget_sec: float
    elapsed_sec: float
    iterations: int
    descents: int
    timed_out: bool
    reached_optimum: bool
    seed: int
    strategy: str = "priority_insertion_plus_local_search"
    history_best_cost: float = 0.0


@dataclass
class ExhaustiveResult:
    best: Optional[DecodeResult]
    best_routes: Optional[dict[str, list[str]]]
    schedules_evaluated: int
    feasible_schedules: int
    optimum_objective: Optional[float]


def _empty_routes(res: ResourceModel) -> dict[str, list[str]]:
    return {station_id: [] for station_id in res.stations}


def _evaluate(
    routes: dict[str, list[str]],
    unassigned: list[str],
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
) -> DecodeResult:
    return decode_schedule(routes, unassigned, jobs, res, candidates)


def _greedy_construct(
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
    order: Optional[list[str]] = None,
    rng: Optional[random.Random] = None,
    randomized: bool = False,
) -> tuple[dict[str, list[str]], list[str], DecodeResult]:
    """按优先级顺序逐只最佳插入；无法放入的轮对进入 unassigned。"""
    if order is None:
        order = sorted(
            jobs.keys(),
            key=lambda wid: (-jobs[wid].priority_weight, -jobs[wid].severity, wid),
        )
    routes = _empty_routes(res)
    unassigned: list[str] = []

    for wid in order:
        best_trial: Optional[tuple[dict[str, list[str]], DecodeResult]] = None
        station_ids = list(candidates.get(wid, {}).keys())
        if randomized and rng is not None:
            rng.shuffle(station_ids)
        for station_id in station_ids:
            current = routes[station_id]
            positions = list(range(len(current) + 1))
            if randomized and rng is not None:
                rng.shuffle(positions)
            for pos in positions:
                trial_routes = {sid: list(seq) for sid, seq in routes.items()}
                trial_routes[station_id] = current[:pos] + [wid] + current[pos:]
                decoded = _evaluate(trial_routes, unassigned, jobs, res, candidates)
                # 构造阶段已插入的轮对都在 routes 中；unassigned 暂不参与惩罚差异
                if not decoded.feasible:
                    continue
                if best_trial is None or decoded.search_cost < best_trial[1].search_cost - 1e-12:
                    best_trial = (trial_routes, decoded)
        if best_trial is None:
            unassigned.append(wid)
        else:
            routes = best_trial[0]

    final = _evaluate(routes, unassigned, jobs, res, candidates)
    return routes, unassigned, final


def _neighbors(
    routes: dict[str, list[str]],
    unassigned: list[str],
    jobs: dict[str, WheelJob],
    candidates: dict[str, dict[str, list[str]]],
) -> list[tuple[str, dict[str, list[str]], list[str]]]:
    """生成邻域移动：重定位（含未排轮对插入）与交换。"""
    neighbors: list[tuple[str, dict[str, list[str]], list[str]]] = []
    scheduled = [wid for seq in routes.values() for wid in seq]

    def clone_routes() -> dict[str, list[str]]:
        return {sid: list(seq) for sid, seq in routes.items()}

    # 1) 重定位：把某只已排轮对移到任意候选工位的任意位置
    for wid in scheduled:
        src_station = next(sid for sid, seq in routes.items() if wid in seq)
        src_seq = routes[src_station]
        src_pos = src_seq.index(wid)
        for dst_station in candidates.get(wid, {}).keys():
            for dst_pos in range(len(routes[dst_station]) + 1):
                if dst_station == src_station and dst_pos in (src_pos, src_pos + 1):
                    continue
                trial = clone_routes()
                trial[src_station].pop(src_pos)
                insert_pos = dst_pos
                if dst_station == src_station and dst_pos > src_pos:
                    insert_pos = dst_pos - 1
                trial[dst_station].insert(insert_pos, wid)
                neighbors.append(("relocate", trial, list(unassigned)))

    # 2) 未排轮对插入
    for wid in list(unassigned):
        for station_id in candidates.get(wid, {}).keys():
            for pos in range(len(routes[station_id]) + 1):
                trial = clone_routes()
                trial[station_id].insert(pos, wid)
                new_unassigned = [u for u in unassigned if u != wid]
                neighbors.append(("insert_unassigned", trial, new_unassigned))

    # 3) 交换两只已排轮对的位置（跨工位时需双方互为候选）
    for i, wid_a in enumerate(scheduled):
        for wid_b in scheduled[i + 1:]:
            sta_a = next(sid for sid, seq in routes.items() if wid_a in seq)
            sta_b = next(sid for sid, seq in routes.items() if wid_b in seq)
            if sta_a != sta_b:
                if sta_b not in candidates.get(wid_a, {}):
                    continue
                if sta_a not in candidates.get(wid_b, {}):
                    continue
            trial = clone_routes()
            pos_a = trial[sta_a].index(wid_a)
            pos_b = trial[sta_b].index(wid_b)
            trial[sta_a][pos_a], trial[sta_b][pos_b] = trial[sta_b][pos_b], trial[sta_a][pos_a]
            neighbors.append(("swap", trial, list(unassigned)))
    return neighbors


def _best_descent(
    routes: dict[str, list[str]],
    unassigned: list[str],
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
    deadline: float,
) -> tuple[dict[str, list[str]], list[str], DecodeResult, int, bool]:
    """最速下降到局部最优；返回 (routes, unassigned, eval, 扫描次数, 是否超时)。"""
    current_eval = _evaluate(routes, unassigned, jobs, res, candidates)
    scans = 0
    while True:
        if time.monotonic() >= deadline:
            return routes, unassigned, current_eval, scans, True
        scans += 1
        best_move: Optional[tuple[dict[str, list[str]], list[str], DecodeResult]] = None
        for _kind, trial_routes, trial_unassigned in _neighbors(
            routes, unassigned, jobs, candidates
        ):
            decoded = _evaluate(trial_routes, trial_unassigned, jobs, res, candidates)
            if not decoded.feasible:
                continue
            if best_move is None or decoded.search_cost < best_move[2].search_cost - 1e-10:
                best_move = (trial_routes, trial_unassigned, decoded)
        if best_move is None:
            return routes, unassigned, current_eval, scans, False
        best_cost = best_move[2].search_cost
        if best_cost >= current_eval.search_cost - 1e-10:
            # 最速下降：邻域中没有严格更优的移动，已到局部最优。
            return routes, unassigned, current_eval, scans, False
        routes, unassigned, current_eval = best_move


def solve_schedule(
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
    time_budget_sec: float = 10.0,
    seed: int = 20261202,
) -> SolveResult:
    """受时间预算控制的启发式求解入口。"""
    start_clock = time.monotonic()
    deadline = start_clock + max(0.05, float(time_budget_sec))
    rng = random.Random(seed)

    routes, unassigned, initial = _greedy_construct(jobs, res, candidates)
    best_routes = {sid: list(seq) for sid, seq in routes.items()}
    best_unassigned = list(unassigned)
    best_eval = initial

    iterations = 0
    descents = 0
    timed_out = False

    # 第一轮：从确定性贪心解下降。
    routes, unassigned, local_eval, scans, timeout = _best_descent(
        routes, unassigned, jobs, res, candidates, deadline
    )
    descents += 1
    iterations += scans
    if local_eval.search_cost < best_eval.search_cost - 1e-10:
        best_routes = {sid: list(seq) for sid, seq in routes.items()}
        best_unassigned = list(unassigned)
        best_eval = local_eval
    if timeout:
        timed_out = True

    # 预算剩余时间内：随机扰动下降 + 多种随机化重建，持续刷新最优。
    while time.monotonic() < deadline:
        descents += 1
        mode = rng.random()
        if mode < 0.45:
            # 随机扰动当前最优：施加 2~5 个随机可行邻域移动
            kick_routes = {sid: list(seq) for sid, seq in best_routes.items()}
            kick_unassigned = list(best_unassigned)
            for _ in range(rng.randint(2, 6)):
                all_moves = _neighbors(kick_routes, kick_unassigned, jobs, candidates)
                feasible_moves = []
                for _kind, tr, tu in all_moves:
                    dec = _evaluate(tr, tu, jobs, res, candidates)
                    if dec.feasible:
                        feasible_moves.append((tr, tu))
                if not feasible_moves:
                    break
                kick_routes, kick_unassigned = rng.choice(feasible_moves)
            start_routes, start_unassigned = kick_routes, kick_unassigned
        elif mode < 0.8:
            # 随机化优先级重建：按权重加随机抖动排序
            order = sorted(
                jobs.keys(),
                key=lambda wid: -(
                    jobs[wid].priority_weight * rng.uniform(0.7, 1.3)
                ),
            )
            start_routes, start_unassigned, _ = _greedy_construct(
                jobs, res, candidates, order=order, rng=rng, randomized=True
            )
        else:
            # 资源稀缺优先重建：候选工位越少（越受约束）越先插入，
            # 同档按优先级降序并加轻微抖动。
            order = sorted(
                jobs.keys(),
                key=lambda wid: (
                    len(candidates.get(wid, {})),
                    -jobs[wid].priority_weight * rng.uniform(0.9, 1.1),
                    wid,
                ),
            )
            start_routes, start_unassigned, _ = _greedy_construct(
                jobs, res, candidates, order=order, rng=rng, randomized=False
            )

        routes, unassigned, local_eval, scans, timeout = _best_descent(
            start_routes, start_unassigned, jobs, res, candidates, deadline
        )
        iterations += scans
        if local_eval.search_cost < best_eval.search_cost - 1e-10:
            best_routes = {sid: list(seq) for sid, seq in routes.items()}
            best_unassigned = list(unassigned)
            best_eval = local_eval
        if timeout:
            timed_out = True
            break

    elapsed = time.monotonic() - start_clock
    if elapsed >= time_budget_sec - 1e-6:
        timed_out = True

    # 最终用最优表示重新解码一次，确保返回结果与路由完全一致。
    best_eval = _evaluate(best_routes, best_unassigned, jobs, res, candidates)
    return SolveResult(
        best=best_eval,
        routes=best_routes,
        time_budget_sec=float(time_budget_sec),
        elapsed_sec=round(elapsed, 4),
        iterations=iterations,
        descents=descents,
        timed_out=timed_out,
        reached_optimum=False,  # 启发式不证明全局最优；穷举核对路径可另行验证
        seed=seed,
        history_best_cost=best_eval.search_cost,
    )


def exhaustive_solve(
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
) -> ExhaustiveResult:
    """枚举全部分配与工位内排列，返回目标值最小的可行方案。"""
    wheel_ids = list(jobs.keys())
    station_choices = [list(candidates.get(wid, {}).keys()) for wid in wheel_ids]
    if any(not choices for choices in station_choices):
        return ExhaustiveResult(None, None, 0, 0, None)

    best_decode: Optional[DecodeResult] = None
    best_routes: Optional[dict[str, list[str]]] = None
    evaluated = 0
    feasible_count = 0
    active_stations = [sid for sid in res.stations if any(
        sid in choices for choices in station_choices
    )]

    for assignment in itertools.product(*station_choices):
        groups: dict[str, list[str]] = {sid: [] for sid in res.stations}
        for wid, station_id in zip(wheel_ids, assignment):
            groups[station_id].append(wid)
        perm_lists = [
            list(itertools.permutations(groups[sid]))
            for sid in active_stations
            if groups[sid]
        ]
        active_nonempty = [sid for sid in active_stations if groups[sid]]
        for combo in itertools.product(*perm_lists):
            evaluated += 1
            routes = _empty_routes(res)
            for sid, perm in zip(active_nonempty, combo):
                routes[sid] = list(perm)
            decoded = _evaluate(routes, [], jobs, res, candidates)
            if not decoded.feasible:
                continue
            feasible_count += 1
            if best_decode is None or decoded.objective < best_decode.objective - 1e-12:
                best_decode = decoded
                best_routes = {sid: list(seq) for sid, seq in routes.items()}

    return ExhaustiveResult(
        best=best_decode,
        best_routes=best_routes,
        schedules_evaluated=evaluated,
        feasible_schedules=feasible_count,
        optimum_objective=(best_decode.objective if best_decode else None),
    )
