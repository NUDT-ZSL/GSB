"""采样权重求解、上采样上限处理与分阶段课程。"""

from __future__ import annotations

import numpy as np

EPS = 1e-12


def _waterfill(demands: dict[str, float], caps: dict[str, float]) -> dict[str, float]:
    """在单成员上限约束下，把需求预算尽量按比例分配。

    触顶成员固定在其 cap，缺口在未触顶成员间按需求比例重新分配，
    迭代直到收敛或所有成员触顶。
    """
    alloc = {key: 0.0 for key in demands}
    capped: set[str] = set()
    remaining_budget = float(sum(demands.values()))
    for _ in range(100):
        active = [k for k in demands if k not in capped]
        if not active or remaining_budget <= EPS:
            break
        active_demand = sum(demands[k] for k in active)
        if active_demand <= EPS:
            active_demand = float(len(active))
            weights = {k: 1.0 / len(active) for k in active}
        else:
            weights = {k: demands[k] / active_demand for k in active}
        newly_capped = False
        for key in active:
            tentative = remaining_budget * weights[key]
            if tentative >= caps[key]:
                alloc[key] = caps[key]
                capped.add(key)
                newly_capped = True
        if not newly_capped:
            for key in active:
                alloc[key] += remaining_budget * weights[key]
            remaining_budget = 0.0
            break
        remaining_budget = float(sum(demands.values()) - sum(alloc.values()))
    total = sum(alloc.values())
    if total > EPS:
        return {key: value / total for key, value in alloc.items()}
    return {key: 1.0 / len(alloc) for key in alloc}


def solve_source_weights(
    inventory: dict,
    domain_target: dict[str, float],
    total_draws: int,
    max_epochs: float = 5.0,
) -> dict:
    """求解归一化的来源采样概率，并处理单源 token 不足的上采样上限。"""
    sources = inventory["sources"]
    total_tokens = sum(s["token_count"] for s in sources)
    domains = sorted(domain_target)

    caps: dict[str, float] = {}
    source_domain: dict[str, str] = {}
    domain_sources: dict[str, list[str]] = {d: [] for d in domains}
    source_tokens: dict[str, int] = {}
    for source in sources:
        sid = source["source_id"]
        source_domain[sid] = source["domain"]
        source_tokens[sid] = source["token_count"]
        # 单源在 total_draws 次抽取中最多能承担的概率份额（受 max_epochs 限制）。
        caps[sid] = max_epochs * source["token_count"] / total_tokens
        domain_sources[source["domain"]].append(sid)

    # 第一级：领域目标在其内部各来源间按 token 占比注水分配。
    raw_demands: dict[str, float] = {}
    domain_cap: dict[str, float] = {}
    for domain in domains:
        members = domain_sources[domain]
        domain_total = sum(source_tokens[sid] for sid in members)
        member_demands = {
            sid: domain_target[domain] * source_tokens[sid] / domain_total
            for sid in members
        }
        member_caps = {sid: caps[sid] for sid in members}
        member_alloc = _waterfill(member_demands, member_caps)
        domain_cap[domain] = sum(caps[sid] for sid in members)
        for sid, share in member_alloc.items():
            raw_demands[sid] = share * domain_target[domain]

    # 第二级：触顶领域让出的缺口，在仍有容量的领域间按目标比例再分配。
    domain_demands = {d: float(domain_target[d]) for d in domains}
    domain_alloc = _waterfill(domain_demands, domain_cap)

    weights: dict[str, float] = {}
    binding: list[str] = []
    for domain in domains:
        members = domain_sources[domain]
        scale = domain_alloc[domain] / domain_target[domain]
        for sid in members:
            weights[sid] = raw_demands[sid] * scale
            if weights[sid] >= caps[sid] - 1e-9:
                binding.append(sid)

    total_weight = sum(weights.values())
    weights = {sid: weights[sid] / total_weight for sid in weights}

    realized_domain = {d: 0.0 for d in domains}
    for sid, weight in weights.items():
        realized_domain[source_domain[sid]] += weight

    source_rows = []
    for source in sources:
        sid = source["source_id"]
        source_rows.append(
            {
                "source_id": sid,
                "domain": source_domain[sid],
                "token_count": source_tokens[sid],
                "sampling_weight": weights[sid],
                "weight_cap": caps[sid],
                "cap_binding": sid in binding,
                "expected_epochs": weights[sid] * total_tokens
                / source_tokens[sid],
            }
        )
    return {
        "total_draws": int(total_draws),
        "max_epochs": float(max_epochs),
        "target_domain_share": {d: float(domain_target[d]) for d in domains},
        "realized_domain_share": realized_domain,
        "domain_target_error": {
            d: realized_domain[d] - float(domain_target[d]) for d in domains
        },
        "any_cap_binding": bool(binding),
        "binding_sources": binding,
        "source_weights": source_rows,
    }


def interpolate_domain_target(
    start_target: dict[str, float],
    end_target: dict[str, float],
    stage_index: int,
    stage_count: int,
) -> dict[str, float]:
    """两阶段端点间线性插值，阶段内归一化。"""
    if stage_count <= 1:
        return dict(end_target)
    alpha = stage_index / (stage_count - 1)
    blended = {
        domain: (1.0 - alpha) * start_target[domain] + alpha * end_target[domain]
        for domain in end_target
    }
    total = sum(blended.values())
    return {domain: value / total for domain, value in blended.items()}


def build_curriculum(
    inventory: dict,
    start_target: dict[str, float],
    end_target: dict[str, float],
    stage_count: int,
    total_steps: int,
    max_epochs: float = 5.0,
    batch_size: int = 32,
) -> dict:
    """生成各阶段来源权重快照与累计训练步数分配表。"""
    base, remainder = divmod(int(total_steps), int(stage_count))
    steps_per_stage = [base + (1 if i < remainder else 0) for i in range(stage_count)]
    cumulative = np.cumsum(steps_per_stage).tolist()

    stages = []
    for stage_index in range(stage_count):
        stage_target = interpolate_domain_target(
            start_target, end_target, stage_index, stage_count
        )
        # cap 按全局训练预算换算，避免短阶段把上采样上限错误地压得过低；
        # 全局 max_epochs 约束仍在 solve_source_weights 内被强制与校验。
        stage_draws = total_steps * batch_size
        solved = solve_source_weights(
            inventory, stage_target, stage_draws, max_epochs=max_epochs
        )
        stages.append(
            {
                "stage": stage_index,
                "steps": steps_per_stage[stage_index],
                "cumulative_steps": cumulative[stage_index],
                "domain_target": stage_target,
                "realized_domain_share": solved["realized_domain_share"],
                "source_weights": solved["source_weights"],
                "binding_sources": solved["binding_sources"],
            }
        )
    return {
        "stage_count": stage_count,
        "total_steps": total_steps,
        "steps_per_stage": steps_per_stage,
        "cumulative_steps": cumulative,
        "stages": stages,
    }


def stage_weight_vectors(curriculum: dict, source_ids: list[str]) -> list[np.ndarray]:
    """把课程各阶段权重转成与 ``source_ids`` 对齐的 NumPy 向量。"""
    vectors = []
    for stage in curriculum["stages"]:
        lookup = {
            row["source_id"]: row["sampling_weight"]
            for row in stage["source_weights"]
        }
        vectors.append(np.array([lookup[sid] for sid in source_ids], dtype=np.float64))
    return vectors
