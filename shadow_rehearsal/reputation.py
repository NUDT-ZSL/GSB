"""观众圈层声誉传播图与逐轮迭代。

图：圈层为节点，圈间影响权重为有向边（``source -> target`` 表示
source 的口碑波动影响 target）。

传播模型（同步轮次，数值可手算复核）：

- 第 0 轮初始状态：``rep_i^0`` 初始声誉、``trust_i^0`` 初始信任、
  ``wave_i^0`` 初始口碑波动（样本 ``initial_delta`` 与该圈层关联的
  交涉指令 ``impact`` 之和）。
- 第 k 轮 -> 第 k+1 轮，每条边 e=(u,v) 的传播贡献：
  ``contrib_e^k = decay * weight_e * trust_u^k * wave_u^k``
  （传播量受衰减系数 decay 与来源圈层信任度调节）。
- 目标圈层收到的波：``wave_v^{k+1} = sum_{e:u->v} contrib_e^k``。
- 声誉累积：``rep_v^{k+1} = rep_v^k + wave_v^{k+1}``。
- 信任演化：
  ``trust_v^{k+1} = clip(trust_v^k + rate * wave_v^{k+1} / scale, 0, 1)``。

每条边每轮的贡献依据都写入 ``path_ledger``，每个圈层每轮的来源圈层
写入 ``sources``，供诊断视图与验收手算核对。
"""

from __future__ import annotations

import copy
from typing import Any


def circle_order(sample: dict[str, Any]) -> list[str]:
    return [circle["id"] for circle in sample["circles"]]


def build_adjacency(sample: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    adjacency: dict[str, list[dict[str, Any]]] = {
        circle["id"]: [] for circle in sample["circles"]
    }
    for edge in sample["edges"]:
        adjacency[edge["source"]].append(edge)
    for neighbors in adjacency.values():
        neighbors.sort(key=lambda edge: edge["id"])
    return adjacency


def instruction_impact_by_circle(
    sample: dict[str, Any], impact_override: dict[str, float] | None = None
) -> dict[str, float]:
    """汇总每条指令对其引用圈层的初始波动冲击。"""
    impact_by_circle: dict[str, float] = {circle["id"]: 0.0 for circle in sample["circles"]}
    override = impact_override or {}
    for instruction in sample["instructions"]:
        impact = float(override.get(instruction["id"], instruction["impact"]))
        for circle_id in instruction["circle_refs"]:
            impact_by_circle[circle_id] += impact
    return impact_by_circle


def seed_deltas(
    sample: dict[str, Any], impact_override: dict[str, float] | None = None
) -> dict[str, float]:
    impacts = instruction_impact_by_circle(sample, impact_override)
    return {
        circle["id"]: float(circle["initial_delta"]) + impacts[circle["id"]]
        for circle in sample["circles"]
    }


def _round_record(
    round_index: int,
    rep: dict[str, float],
    trust: dict[str, float],
    wave: dict[str, float],
    sources_by_circle: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    return {
        "round": round_index,
        "reputation": {cid: round(rep[cid], 9) for cid in rep},
        "trust": {cid: round(trust[cid], 9) for cid in trust},
        "wave": {cid: round(wave[cid], 9) for cid in wave},
        "sources": {
            cid: sorted(
                sources_by_circle.get(cid, []),
                key=lambda item: abs(float(item["amount"])),
                reverse=True,
            )
            for cid in rep
        },
    }


def run_propagation(
    sample: dict[str, Any],
    *,
    impact_override: dict[str, float] | None = None,
    rounds: int | None = None,
) -> dict[str, Any]:
    """执行全量逐轮传播，返回完整序列与路径台账。"""
    propagation_cfg = sample["propagation"]
    round_count = int(rounds if rounds is not None else propagation_cfg["rounds"])
    decay = float(propagation_cfg["decay"])
    trust_rate = float(propagation_cfg["trust_update_rate"])
    trust_scale = float(propagation_cfg["trust_scale"])
    clip_low, clip_high = propagation_cfg.get("trust_clip", [0.0, 1.0])

    order = circle_order(sample)
    circle_by_id = {circle["id"]: circle for circle in sample["circles"]}
    edges = sorted(sample["edges"], key=lambda edge: edge["id"])
    seeds = seed_deltas(sample, impact_override)

    rep = {cid: float(circle_by_id[cid]["initial_reputation"]) for cid in order}
    trust = {cid: float(circle_by_id[cid]["initial_trust"]) for cid in order}
    wave = {cid: float(seeds[cid]) for cid in order}

    series: dict[str, list[dict[str, Any]]] = {cid: [] for cid in order}
    path_ledger: list[dict[str, Any]] = []
    round_sources: list[dict[str, Any]] = []

    initial_sources = {cid: [] for cid in order}
    initial_record = _round_record(0, rep, trust, wave, initial_sources)
    for cid in order:
        series[cid].append(
            {
                "round": 0,
                "reputation": initial_record["reputation"][cid],
                "trust": initial_record["trust"][cid],
                "wave": initial_record["wave"][cid],
                "sources": [],
            }
        )

    for step in range(round_count):
        arrival_round = step + 1
        incoming: dict[str, float] = {cid: 0.0 for cid in order}
        sources_by_circle: dict[str, list[dict[str, Any]]] = {cid: [] for cid in order}

        for edge in edges:
            source = edge["source"]
            target = edge["target"]
            weight = float(edge["weight"])
            source_trust = trust[source]
            source_wave = wave[source]
            amount = decay * weight * source_trust * source_wave
            incoming[target] += amount
            contribution = {
                "round": arrival_round,
                "edge_id": edge["id"],
                "source_circle": source,
                "target_circle": target,
                "weight": weight,
                "decay": decay,
                "source_trust": source_trust,
                "source_wave": source_wave,
                "amount": amount,
                "boundary_frozen": False,
            }
            path_ledger.append(contribution)
            sources_by_circle[target].append(
                {
                    "round": arrival_round,
                    "edge_id": edge["id"],
                    "from_circle": source,
                    "weight": weight,
                    "amount": amount,
                    "basis": (
                        f"decay({decay})*weight({weight})"
                        f"*trust[{source}]({source_trust:.6f})"
                        f"*wave[{source}]({source_wave:.6f})"
                    ),
                }
            )

        new_wave = dict(incoming)
        for cid in order:
            rep[cid] = rep[cid] + new_wave[cid]
            updated_trust = trust[cid] + trust_rate * new_wave[cid] / trust_scale
            trust[cid] = min(clip_high, max(clip_low, updated_trust))
            wave[cid] = new_wave[cid]

        record = _round_record(arrival_round, rep, trust, wave, sources_by_circle)
        round_sources.append(record)
        for cid in order:
            series[cid].append(
                {
                    "round": arrival_round,
                    "reputation": record["reputation"][cid],
                    "trust": record["trust"][cid],
                    "wave": record["wave"][cid],
                    "sources": record["sources"][cid],
                }
            )

    return {
        "business_code": "OK",
        "seed": sample.get("seed"),
        "rounds": round_count,
        "parameters": {
            "decay": decay,
            "trust_update_rate": trust_rate,
            "trust_scale": trust_scale,
            "trust_clip": list(propagation_cfg.get("trust_clip", [0.0, 1.0])),
            "model": propagation_cfg.get("model", ""),
        },
        "circle_order": order,
        "series": series,
        "round_records": round_sources,
        "path_ledger": path_ledger,
        "seed_deltas": seeds,
    }


def final_states(result: dict[str, Any]) -> dict[str, dict[str, float]]:
    """取最后一轮的声誉/信任，供档位裁决。"""
    last_round = result["rounds"]
    return {
        cid: {
            "reputation": float(result["series"][cid][last_round]["reputation"]),
            "trust": float(result["series"][cid][last_round]["trust"]),
        }
        for cid in result["circle_order"]
    }


def clone_sample(sample: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(sample)
