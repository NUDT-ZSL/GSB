"""Repeatability and budget-sensitivity analysis for review batches."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any, Iterable

from .engine import SearchConfig, run_search
from .models import GameSpec


def _float_bits(value: float | None) -> str | None:
    return None if value is None else float(value).hex()


def _root_signature(result: dict[str, Any]) -> dict[str, Any]:
    ranking = result["ranking"]
    pv_ids = [
        step["node_id"] for step in result["main_variation"]["steps"]
    ]
    return {
        "ranking": [
            {
                "node_id": item["node_id"],
                "move": item["move"],
                "visits": item["visits"],
                "value_sum_bits": _float_bits(item["value_sum"]),
                "win_rate_bits": _float_bits(item["win_rate"]),
                "prior_bits": _float_bits(item["prior"]),
            }
            for item in ranking
        ],
        "root_visits": result["summary"]["root_visits"],
        "root_win_rate_bits": _float_bits(result["summary"]["root_win_rate"]),
        "pv_node_ids": pv_ids,
        "pv_stop_reason": result["main_variation"]["stop_reason"],
    }


def _signature_digest(signature: dict[str, Any]) -> str:
    material = json.dumps(
        signature, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def repeatability_check(
    game: GameSpec,
    config: SearchConfig,
    *,
    repeats: int = 3,
) -> dict[str, Any]:
    if repeats < 2:
        raise ValueError("repeats 至少为 2")
    if repeats > 20:
        raise ValueError("repeats 最多为 20")

    signatures: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for _ in range(repeats):
        result = run_search(game, config)
        results.append(result)
        signatures.append(_root_signature(result))

    baseline = signatures[0]
    exact_equal = all(signature == baseline for signature in signatures[1:])

    def all_equal(path: tuple[str, ...]) -> bool:
        def get(value: Any) -> Any:
            for part in path:
                value = value[part]
            return value

        first = get(baseline)
        return all(get(signature) == first for signature in signatures[1:])

    runs = []
    for index, (result, signature) in enumerate(
        zip(results, signatures, strict=True), start=1
    ):
        runs.append(
            {
                "run": index,
                "signature_digest": _signature_digest(signature),
                "root_visits": signature["root_visits"],
                "root_win_rate": None
                if signature["root_win_rate_bits"] is None
                else float.fromhex(signature["root_win_rate_bits"]),
                "ranking": [item["move"] for item in signature["ranking"]],
                "visits": [item["visits"] for item in signature["ranking"]],
                "win_rates": [
                    None
                    if item["win_rate_bits"] is None
                    else float.fromhex(item["win_rate_bits"])
                    for item in signature["ranking"]
                ],
            }
        )

    return {
        "repeats": repeats,
        "strict_bitwise_equal": exact_equal,
        "checks": {
            "visits_bitwise_equal": all_equal(("ranking", 0, "visits"))
            and all(
                [item["visits"] for item in signature["ranking"]]
                == [item["visits"] for item in baseline["ranking"]]
                for signature in signatures
            ),
            "value_sum_bitwise_equal": all_equal(("ranking", 0, "value_sum_bits"))
            and all(
                [item["value_sum_bits"] for item in signature["ranking"]]
                == [item["value_sum_bits"] for item in baseline["ranking"]]
                for signature in signatures
            ),
            "win_rate_bitwise_equal": all_equal(("ranking", 0, "win_rate_bits"))
            and all(
                [item["win_rate_bits"] for item in signature["ranking"]]
                == [item["win_rate_bits"] for item in baseline["ranking"]]
                for signature in signatures
            ),
            "ranking_equal": all_equal(("ranking",)),
            "main_variation_equal": all_equal(("pv_node_ids",)),
        },
        "baseline_signature": _signature_digest(baseline),
        "runs": runs,
        "method": (
            "每次运行都重新构造搜索树；访问次数按整数精确比较，胜率/价值按 "
            "float.hex() 逐位比较，随机回传键由 seed、节点稳定编号和访问序号生成"
        ),
    }


def _compact_scan_snapshot(result: dict[str, Any]) -> dict[str, Any]:
    ranking = result["ranking"]
    searched = [item for item in ranking if item["visits"] > 0]
    exploration_total = sum(
        item["final_exploration"] or 0.0 for item in searched
    )
    uct_total = sum(item["final_uct"] or 0.0 for item in searched)
    return {
        "budget": result["config"]["budget"],
        "completed": result["summary"]["completed_simulations"],
        "top_move": ranking[0]["move"] if ranking else None,
        "top_node_id": ranking[0]["node_id"] if ranking else None,
        "ranking": [
            {
                "rank": item["rank"],
                "move": item["move"],
                "node_id": item["node_id"],
                "visits": item["visits"],
                "win_rate": item["win_rate"],
                "prior": item["prior"],
                "composite_score": item["composite_score"],
                "final_exploration": item["final_exploration"],
                "final_uct": item["final_uct"],
                "status": item["status"],
            }
            for item in ranking
        ],
        "root_exploration_share": (
            exploration_total / uct_total if uct_total > 0 else 0.0
        ),
        "budget_insufficient_branches": result["ledger"][
            "budget_insufficient_branches"
        ],
    }


def _change_cause(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, Any] | None:
    previous_order = [item["node_id"] for item in previous["ranking"]]
    current_order = [item["node_id"] for item in current["ranking"]]
    if previous_order == current_order:
        return None

    current_by_id = {item["node_id"]: item for item in current["ranking"]}
    first_changed_index = next(
        (
            index
            for index, node_id in enumerate(previous_order)
            if node_id != current_order[index]
        ),
        0,
    )
    old_top = previous["ranking"][0]
    new_top = current["ranking"][0]
    old_node = previous["ranking"][first_changed_index]
    new_node = current_by_id[current_order[first_changed_index]]

    prior_order = sorted(
        current["ranking"], key=lambda item: (-item["prior"], item["node_id"])
    )
    win_order = sorted(
        current["ranking"],
        key=lambda item: (
            -(item["win_rate"] if item["win_rate"] is not None else -1.0),
            item["node_id"],
        ),
    )
    prior_rank = {
        item["node_id"]: index + 1 for index, item in enumerate(prior_order)
    }
    win_rank = {
        item["node_id"]: index + 1 for index, item in enumerate(win_order)
    }

    old_win = old_node["win_rate"] if old_node["win_rate"] is not None else -1.0
    new_win = new_node["win_rate"] if new_node["win_rate"] is not None else -1.0
    prior_advantage = new_node["prior"] - old_node["prior"]
    win_advantage = new_win - old_win
    visit_advantage = new_node["visits"] - old_node["visits"]

    if prior_advantage > 1e-12 and win_advantage <= 1e-12:
        cause = "prior"
        cause_text = (
            "新领先者依靠更高先验获得探索排序优势，胜率没有超过原领先者"
        )
    elif win_advantage > 1e-12:
        cause = "exploration"
        cause_text = (
            "探索项推动了额外访问，新领先者在回传胜率上取得优势"
        )
    elif visit_advantage > 0:
        cause = "exploration"
        cause_text = (
            "新位置获得更多访问，访问迁移来自 UCT 探索分配而非胜率反超"
        )
    elif current["root_exploration_share"] >= 0.5:
        cause = "exploration"
        cause_text = (
            "根层 UCT 中探索项合计占比不低于 50%，访问迁移由探索项主导"
        )
    else:
        cause = "prior"
        cause_text = (
            "胜率差异不足以解释换位，排序随先验与访问数组合变化"
        )

    return {
        "from_move": old_node["move"],
        "to_move": new_node["move"],
        "from_top_move": old_top["move"],
        "to_top_move": new_top["move"],
        "top_changed": old_top["node_id"] != new_top["node_id"],
        "previous_budget": previous["budget"],
        "budget": current["budget"],
        "threshold_low": previous["budget"],
        "threshold_high": current["budget"],
        "first_changed_rank": first_changed_index + 1,
        "previous_order": [item["move"] for item in previous["ranking"]],
        "current_order": [item["move"] for item in current["ranking"]],
        "cause": cause,
        "cause_text": cause_text,
        "evidence": {
            "new_position": {
                "move": new_node["move"],
                "visits": new_node["visits"],
                "win_rate": new_node["win_rate"],
                "prior": new_node["prior"],
                "prior_rank": prior_rank[new_node["node_id"]],
                "win_rate_rank": win_rank[new_node["node_id"]],
                "final_exploration": new_node["final_exploration"],
            },
            "previous_position_at_new_budget": {
                "move": old_node["move"],
                "visits": old_node["visits"],
                "win_rate": old_node["win_rate"],
                "prior": old_node["prior"],
                "prior_rank": prior_rank[old_node["node_id"]],
                "win_rate_rank": win_rank[old_node["node_id"]],
                "final_exploration": old_node["final_exploration"],
            },
            "prior_advantage_for_new_position": round(prior_advantage, 15),
            "win_rate_advantage_for_new_position": round(win_advantage, 15),
            "visit_advantage_for_new_position": visit_advantage,
            "root_exploration_share": round(
                current["root_exploration_share"], 15
            ),
            "current_recommendation": new_top["move"],
            "previous_recommendation": old_top["move"],
            "prior_leader": prior_order[0]["move"],
            "win_rate_leader": win_order[0]["move"],
        },
    }


def budget_scan(
    game: GameSpec,
    config: SearchConfig,
    budgets: Iterable[int],
    *,
    refine: bool = False,
) -> dict[str, Any]:
    requested = sorted({int(value) for value in budgets})
    if not requested:
        raise ValueError("至少提供一个预算")
    if requested[0] < 0:
        raise ValueError("预算不能为负数")

    if refine and requested[-1] - requested[0] <= 512:
        scan_values = list(range(requested[0], requested[-1] + 1))
    else:
        scan_values = requested

    snapshots: list[dict[str, Any]] = []
    for value in scan_values:
        result = run_search(game, replace(config, budget=value))
        snapshots.append(_compact_scan_snapshot(result))

    transitions: list[dict[str, Any]] = []
    for previous, current in zip(snapshots, snapshots[1:], strict=False):
        change = _change_cause(previous, current)
        if change is not None:
            transitions.append(change)

    return {
        "requested_budgets": requested,
        "refine": refine,
        "scanned_budgets": scan_values,
        "snapshots": snapshots,
        "transitions": transitions,
        "threshold_note": (
            "阈值区间为相邻测试预算 [low, high]；refine=true 时若跨度不超过 512，"
            "会逐单位扫描，因此 high 是该排序首次出现的精确预算。"
        ),
        "cause_rule": (
            "若新领先者凭更高先验换位且胜率未占优，归因先验；若胜率占优，"
            "或根层探索项占比 ≥50%，归因探索项。证据区同时保留先验排名、"
            "胜率排名和探索项数值。"
        ),
    }


def analyze_review_batch(
    game: GameSpec,
    config: SearchConfig,
    *,
    repeats: int = 3,
    budgets: Iterable[int] | None = None,
    refine: bool = False,
) -> dict[str, Any]:
    if budgets is None:
        budgets = sorted(
            {
                max(0, config.budget // 8),
                max(0, config.budget // 4),
                max(0, config.budget // 2),
                config.budget,
                config.budget * 2,
            }
        )
    repeatability = repeatability_check(game, config, repeats=repeats)
    scan = budget_scan(game, config, budgets, refine=refine)
    return {
        "repeatability": repeatability,
        "budget_scan": scan,
    }
