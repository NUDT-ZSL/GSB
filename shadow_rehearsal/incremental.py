"""指令修改后的圈层依赖闭包增量重推与全量逐项核对（业务要求 6）。

流程：
1. 调度员修改某条交涉指令的字段（本实现支持数值型 ``impact``）；
2. 以该指令直接引用的圈层为种子，沿影响边方向求前向可达闭包 C*，
   闭包即“受影响圈层集合”；引用集合与 C* 相交的指令即“受影响指令集合”；
3. 仅对 C* 重新执行逐轮传播：闭包内部边按修改后种子重算，
   从闭包外指向闭包内的跨边界边，其源圈层不在闭包内、不受修改影响，
   其贡献直接冻结自基线全量台账；闭包不存在指向外部的边（闭包定义保证）；
4. 受影响指令用增量状态重新裁决，未受影响指令沿用基线结论；
5. 同时对修改后样本做一次全量重推作为核对基准，递归逐项比对，
   输出一致性报告与首处差异定位。
"""

from __future__ import annotations

import math
from typing import Any

from .config import COMPARE_ABS_TOL, COMPARE_REL_TOL
from .negotiation import adjudicate_all, adjudicate_instruction
from .reputation import final_states, run_propagation, seed_deltas


def dependency_closure(sample: dict[str, Any], seed_circles: list[str]) -> list[str]:
    """沿有向影响边（source->target）求前向可达圈层闭包（含种子）。"""
    adjacency: dict[str, list[str]] = {
        circle["id"]: [] for circle in sample["circles"]
    }
    for edge in sample["edges"]:
        adjacency.setdefault(edge["source"], []).append(edge["target"])
    visited: set[str] = set()
    queue = list(seed_circles)
    while queue:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        for target in adjacency.get(current, []):
            if target not in visited:
                queue.append(target)
    return sorted(visited)


def affected_instructions(sample: dict[str, Any], closure: list[str]) -> list[str]:
    closure_set = set(closure)
    return sorted(
        instruction["id"]
        for instruction in sample["instructions"]
        if any(ref in closure_set for ref in instruction["circle_refs"])
    )


def apply_instruction_modification(
    sample: dict[str, Any], instruction_id: str, field: str, new_value: Any
) -> tuple[dict[str, Any], Any]:
    """返回 (修改后的样本深拷贝, 旧值)。"""
    modified = {
        key: (value if not isinstance(value, (dict, list)) else _deep_copy(value))
        for key, value in sample.items()
    }
    target = None
    for instruction in modified["instructions"]:
        if instruction["id"] == instruction_id:
            target = instruction
            break
    if target is None:
        raise KeyError(f"交涉指令不存在：{instruction_id}")
    old_value = target.get(field)
    if field == "impact":
        new_value = float(new_value)
    target[field] = new_value
    return modified, old_value


def _deep_copy(value: Any) -> Any:
    import copy

    return copy.deepcopy(value)


def deep_diff(
    expected: Any,
    actual: Any,
    path: str = "$",
    diffs: list[dict[str, Any]] | None = None,
    max_diffs: int = 200,
) -> list[dict[str, Any]]:
    """递归逐项比对；数值按容差比较，返回差异列表（顺序即定位顺序）。"""
    if diffs is None:
        diffs = []
    if len(diffs) >= max_diffs:
        return diffs
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            child_path = f"{path}.{key}"
            if key not in expected:
                diffs.append(
                    {"path": child_path, "kind": "only_in_incremental",
                     "expected": None, "actual": actual[key]}
                )
            elif key not in actual:
                diffs.append(
                    {"path": child_path, "kind": "only_in_full",
                     "expected": expected[key], "actual": None}
                )
            else:
                deep_diff(expected[key], actual[key], child_path, diffs, max_diffs)
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            diffs.append(
                {"path": f"{path}.length", "kind": "length_mismatch",
                 "expected": len(expected), "actual": len(actual)}
            )
        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual)
        ):
            deep_diff(
                expected_item, actual_item, f"{path}[{index}]", diffs, max_diffs
            )
    elif isinstance(expected, bool) or isinstance(actual, bool):
        if expected != actual:
            diffs.append(
                {"path": path, "kind": "value_mismatch",
                 "expected": expected, "actual": actual}
            )
    elif isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if not math.isclose(
            float(expected),
            float(actual),
            rel_tol=COMPARE_REL_TOL,
            abs_tol=COMPARE_ABS_TOL,
        ):
            diffs.append(
                {
                    "path": path,
                    "kind": "numeric_mismatch",
                    "expected": expected,
                    "actual": actual,
                    "abs_diff": abs(float(expected) - float(actual)),
                }
            )
    elif expected != actual:
        diffs.append(
            {"path": path, "kind": "value_mismatch",
             "expected": expected, "actual": actual}
        )
    return diffs


def recompute_closure(
    modified_sample: dict[str, Any],
    base_result: dict[str, Any],
    closure: list[str],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """仅重算闭包圈层的逐轮传播，跨边界边贡献冻结自基线台账。"""
    cfg = modified_sample["propagation"]
    round_count = int(cfg["rounds"])
    decay = float(cfg["decay"])
    trust_rate = float(cfg["trust_update_rate"])
    trust_scale = float(cfg["trust_scale"])
    clip_low, clip_high = cfg.get("trust_clip", [0.0, 1.0])

    closure_set = set(closure)
    circle_by_id = {c["id"]: c for c in modified_sample["circles"]}
    edges = sorted(modified_sample["edges"], key=lambda e: e["id"])
    seeds = seed_deltas(modified_sample)

    base_contrib: dict[tuple[int, str], float] = {
        (record["round"], record["edge_id"]): float(record["amount"])
        for record in base_result["path_ledger"]
    }
    base_ledger_by_key: dict[tuple[int, str], dict[str, Any]] = {
        (record["round"], record["edge_id"]): record
        for record in base_result["path_ledger"]
    }

    rep = {cid: float(circle_by_id[cid]["initial_reputation"]) for cid in closure}
    trust = {cid: float(circle_by_id[cid]["initial_trust"]) for cid in closure}
    wave = {cid: float(seeds[cid]) for cid in closure}

    series: dict[str, list[dict[str, Any]]] = {cid: [] for cid in closure}
    for cid in closure:
        series[cid].append(
            {
                "round": 0,
                "reputation": round(rep[cid], 9),
                "trust": round(trust[cid], 9),
                "wave": round(wave[cid], 9),
                "sources": [],
            }
        )

    incremental_ledger: list[dict[str, Any]] = []
    for step in range(round_count):
        arrival_round = step + 1
        incoming = {cid: 0.0 for cid in closure}
        sources_by_circle: dict[str, list[dict[str, Any]]] = {
            cid: [] for cid in closure
        }

        for edge in edges:
            source = edge["source"]
            target = edge["target"]
            if target not in closure_set:
                continue
            if source in closure_set:
                weight = float(edge["weight"])
                amount = decay * weight * trust[source] * wave[source]
                record = {
                    "round": arrival_round,
                    "edge_id": edge["id"],
                    "source_circle": source,
                    "target_circle": target,
                    "weight": weight,
                    "decay": decay,
                    "source_trust": trust[source],
                    "source_wave": wave[source],
                    "amount": amount,
                    "boundary_frozen": False,
                    "recompute_scope": "closure_internal",
                }
            else:
                key = (arrival_round, edge["id"])
                amount = base_contrib[key]
                frozen = dict(base_ledger_by_key[key])
                record = dict(frozen)
                record["boundary_frozen"] = True
                record["recompute_scope"] = "cross_boundary_frozen"
            incremental_ledger.append(record)
            incoming[target] += amount
            sources_by_circle[target].append(
                {
                    "round": arrival_round,
                    "edge_id": edge["id"],
                    "from_circle": source,
                    "weight": float(edge["weight"]),
                    "amount": amount,
                    "boundary_frozen": bool(record.get("boundary_frozen")),
                    "basis": (
                        f"decay({decay})*weight({edge['weight']})"
                        f"*trust[{source}]({trust.get(source, float('nan')):.6f})"
                        f"*wave[{source}]({wave.get(source, float('nan')):.6f})"
                        + (" [跨边界冻结基线]" if record.get("boundary_frozen") else "")
                    ),
                }
            )
            if source in closure_set and target not in closure_set:  # pragma: no cover
                raise RuntimeError("闭包存在指向外部的边，闭包计算错误")

        for cid in closure:
            rep[cid] = rep[cid] + incoming[cid]
            updated_trust = trust[cid] + trust_rate * incoming[cid] / trust_scale
            trust[cid] = min(
                float(cfg.get("trust_clip", [0.0, 1.0])[1]),
                max(float(cfg.get("trust_clip", [0.0, 1.0])[0]), updated_trust),
            )
            wave[cid] = incoming[cid]

        for cid in closure:
            sources = sorted(
                sources_by_circle[cid],
                key=lambda item: abs(float(item["amount"])),
                reverse=True,
            )
            series[cid].append(
                {
                    "round": arrival_round,
                    "reputation": round(rep[cid], 9),
                    "trust": round(trust[cid], 9),
                    "wave": round(wave[cid], 9),
                    "sources": sources,
                }
            )
    return series, incremental_ledger


def _circle_round_rows(
    inc_series: dict[str, list[dict[str, Any]]],
    full_series: dict[str, list[dict[str, Any]]],
    order: list[str],
    rounds: int,
) -> list[dict[str, Any]]:
    rows = []
    for cid in order:
        for round_index in range(rounds + 1):
            inc_entry = inc_series[cid][round_index]
            full_entry = full_series[cid][round_index]
            field_diffs = {}
            match = True
            for field in ("reputation", "trust", "wave"):
                diff = abs(
                    float(inc_entry[field]) - float(full_entry[field])
                )
                field_diffs[field] = round(diff, 12)
                if diff > COMPARE_ABS_TOL:
                    match = False
            rows.append(
                {
                    "circle_id": cid,
                    "round": round_index,
                    "match": match,
                    "abs_diff": field_diffs,
                }
            )
    return rows


def _normalize_series_for_compare(
    series: dict[str, list[dict[str, Any]]], order: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """抽取逐项核对的业务字段：轮次/声誉/信任/波动与每条路径贡献量。

    来源记录中的 ``basis`` 文案、``boundary_frozen`` 等溯源元数据不参与
    数值一致性比对（增量侧会额外标注跨边界冻结来源）。
    """
    normalized: dict[str, list[dict[str, Any]]] = {}
    for cid in order:
        normalized[cid] = []
        for entry in series[cid]:
            normalized[cid].append(
                {
                    "round": int(entry["round"]),
                    "reputation": float(entry["reputation"]),
                    "trust": float(entry["trust"]),
                    "wave": float(entry["wave"]),
                    "sources": sorted(
                        [
                            {
                                "edge_id": str(source["edge_id"]),
                                "from_circle": str(source["from_circle"]),
                                "amount": float(source["amount"]),
                            }
                            for source in entry.get("sources", [])
                        ],
                        key=lambda item: item["edge_id"],
                    ),
                }
            )
    return normalized


def run_incremental_check(
    sample: dict[str, Any], modification: dict[str, Any]
) -> dict[str, Any]:
    """执行一次完整的“修改 -> 闭包增量 -> 全量核对”并返回报告。"""
    instruction_id = modification["instruction_id"]
    field = modification.get("field", "impact")
    new_value = modification["new_value"]

    modified_sample, old_value = apply_instruction_modification(
        sample, instruction_id, field, new_value
    )
    modified_instruction = next(
        item for item in modified_sample["instructions"] if item["id"] == instruction_id
    )
    target_circles = list(modified_instruction["circle_refs"])
    closure = dependency_closure(modified_sample, target_circles)
    affected = affected_instructions(modified_sample, closure)
    closure_set = set(closure)

    # 基线全量（修改前）
    base_result = run_propagation(sample)
    base_verdicts = adjudicate_all(sample, final_states(base_result))
    base_verdict_by_id = {item["instruction_id"]: item for item in base_verdicts}

    # 增量重算闭包
    closure_series, closure_ledger = recompute_closure(
        modified_sample, base_result, closure
    )
    order = base_result["circle_order"]
    rounds = base_result["rounds"]
    inc_series: dict[str, list[dict[str, Any]]] = {}
    inc_final: dict[str, dict[str, float]] = {}
    for cid in order:
        if cid in closure_set:
            inc_series[cid] = closure_series[cid]
        else:
            inc_series[cid] = base_result["series"][cid]
        last = inc_series[cid][rounds]
        inc_final[cid] = {
            "reputation": float(last["reputation"]),
            "trust": float(last["trust"]),
        }

    # 增量裁决：受影响指令重算，其余沿用基线
    inc_verdicts: list[dict[str, Any]] = []
    for instruction in modified_sample["instructions"]:
        if instruction["id"] in affected:
            inc_verdicts.append(
                adjudicate_instruction(
                    instruction, inc_final, modified_sample["negotiation_tiers"]
                )
            )
        else:
            inc_verdicts.append(dict(base_verdict_by_id[instruction["id"]]))

    # 全量重推（修改后，作为核对基准）
    full_result = run_propagation(modified_sample)
    full_verdicts = adjudicate_all(
        modified_sample, final_states(full_result)
    )
    full_verdict_by_id = {item["instruction_id"]: item for item in full_verdicts}
    inc_verdict_by_id = {item["instruction_id"]: item for item in inc_verdicts}

    # 逐项比对：声誉序列（业务字段归一化）+ 裁决结论
    normalized_full = _normalize_series_for_compare(
        full_result["series"], order
    )
    normalized_inc = _normalize_series_for_compare(inc_series, order)
    series_diffs = deep_diff(
        normalized_full, normalized_inc, path="reputation_series"
    )
    verdict_compare = []
    verdict_diffs: list[dict[str, Any]] = []
    for instruction in modified_sample["instructions"]:
        iid = instruction["id"]
        inc_v = inc_verdict_by_id[iid]
        full_v = full_verdict_by_id[iid]
        score_diff = abs(
            float(inc_v["decision_score"]) - float(full_v["decision_score"])
        )
        code_match = inc_v["verdict_code"] == full_v["verdict_code"]
        score_match = math.isclose(
            float(inc_v["decision_score"]),
            float(full_v["decision_score"]),
            rel_tol=COMPARE_REL_TOL,
            abs_tol=COMPARE_ABS_TOL,
        )
        verdict_compare.append(
            {
                "instruction_id": iid,
                "in_affected_set": iid in affected,
                "incremental_code": inc_v["verdict_code"],
                "full_code": full_v["verdict_code"],
                "incremental_score": inc_v["decision_score"],
                "full_score": full_v["decision_score"],
                "score_abs_diff": score_diff,
                "match": code_match and score_match,
            }
        )
        if not (code_match and score_match):
            verdict_diffs.append(
                {
                    "path": f"verdicts.{iid}",
                    "kind": "verdict_mismatch",
                    "expected": {
                        "code": full_v["verdict_code"],
                        "score": full_v["decision_score"],
                    },
                    "actual": {
                        "code": inc_v["verdict_code"],
                        "score": inc_v["decision_score"],
                    },
                }
            )

    row_rows = _circle_round_rows(inc_series, full_result["series"], order, rounds)
    row_mismatches = [row for row in row_rows if not row["match"]]
    all_diffs = series_diffs + verdict_diffs
    max_abs_diff = 0.0
    for diff in all_diffs:
        if "abs_diff" in diff:
            max_abs_diff = max(max_abs_diff, float(diff["abs_diff"]))
    for row in row_mismatches:
        for field_diff in row["abs_diff"].values():
            max_abs_diff = max(max_abs_diff, float(field_diff))

    # 基线 -> 修改后全量的裁决变化（叙事：口碑波动把交涉推到临界档）
    changes = []
    for full_v in full_verdicts:
        base_v = base_verdict_by_id[full_v["instruction_id"]]
        if (
            base_v["verdict_code"] != full_v["verdict_code"]
            or float(base_v["decision_score"]) != float(full_v["decision_score"])
        ):
            changes.append(
                {
                    "instruction_id": full_v["instruction_id"],
                    "instruction_title": full_v["instruction_title"],
                    "baseline_code": base_v["verdict_code"],
                    "baseline_label": base_v["verdict_label"],
                    "baseline_score": base_v["decision_score"],
                    "modified_code": full_v["verdict_code"],
                    "modified_label": full_v["verdict_label"],
                    "modified_score": full_v["decision_score"],
                    "modified_boundary_hit": full_v["boundary_hit"],
                    "tier_changed": base_v["verdict_code"] != full_v["verdict_code"],
                }
            )

    return {
        "business_code": "OK",
        "modification": {
            "instruction_id": instruction_id,
            "field": field,
            "old_value": old_value,
            "new_value": new_value,
            "description": modification.get("description", ""),
        },
        "target_circles": target_circles,
        "dependency_closure": closure,
        "closure_size": len(closure),
        "all_circle_count": len(order),
        "affected_instructions": affected,
        "recompute_scope": {
            "circles": closure,
            "instructions": affected,
        },
        "incremental_ledger_entries": len(closure_ledger),
        "cross_boundary_frozen_entries": sum(
            1 for record in closure_ledger if record.get("boundary_frozen")
        ),
        "comparison": {
            "method": "增量闭包重算结果 vs 修改后全量重推，递归逐项比对",
            "circle_round_rows": len(row_rows),
            "row_mismatch_count": len(row_mismatches),
            "series_diff_count": len(series_diffs),
            "verdict_diff_count": len(verdict_diffs),
            "items_compared": len(row_rows) * 3 + len(verdict_compare),
            "mismatch_count": len(all_diffs) + len(row_mismatches),
            "max_abs_diff": max_abs_diff,
            "consistent": len(all_diffs) == 0 and len(row_mismatches) == 0,
            "first_diff": all_diffs[0] if all_diffs else None,
            "diffs": all_diffs[:50],
            "circle_round_detail": row_rows,
            "verdict_compare_rows": verdict_compare,
        },
        "verdict_changes_vs_baseline": changes,
        "incremental_verdicts": inc_verdicts,
        "full_modified_verdicts": full_verdicts,
    }


def find_first_diff_demo() -> None:  # pragma: no cover
    """供文档/测试演示首处差异定位（实际定位逻辑见 deep_diff）。"""
    expected = {"a": [1.0, 2.0], "b": {"x": 3.0}}
    actual = {"a": [1.0, 2.5], "b": {"x": 3.0}}
    diffs = deep_diff(expected, actual)
    assert diffs[0]["path"] == "$.a[1]"
