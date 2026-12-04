"""以顺序扫描为独立基准，逐条比对命中集合与排序键顺序。"""

from __future__ import annotations

from typing import Any

from .adjudicator import SEQSCAN_ID


def compare_results(
    baseline_keys: list[list[Any]],
    chosen_keys: list[list[Any]],
) -> dict[str, Any]:
    baseline = [list(key) for key in baseline_keys]
    chosen = [list(key) for key in chosen_keys]
    baseline_set = {tuple(key) for key in baseline}
    chosen_set = {tuple(key) for key in chosen}

    # 差异清单按基准/选定结果的稳定顺序输出，便于逐条定位。
    missing_keys = [key for key in baseline if tuple(key) not in chosen_set]
    extra_keys = [key for key in chosen if tuple(key) not in baseline_set]

    order_mismatches: list[dict[str, Any]] = []
    for position, (baseline_key, chosen_key) in enumerate(zip(baseline, chosen)):
        if baseline_key != chosen_key:
            order_mismatches.append(
                {
                    "position": position,
                    "baseline_key": baseline_key,
                    "chosen_key": chosen_key,
                }
            )

    order_key_match = baseline == chosen
    matched = not missing_keys and not extra_keys and order_key_match
    diff_list: list[dict[str, Any]] = []
    for key in missing_keys[:50]:
        diff_list.append({"type": "missing_in_chosen", "sort_key": key})
    for key in extra_keys[:50]:
        diff_list.append({"type": "extra_in_chosen", "sort_key": key})
    for mismatch in order_mismatches[:50]:
        diff_list.append({"type": "order_mismatch", **mismatch})

    return {
        "matched": matched,
        "order_key_match": order_key_match,
        "baseline_path_id": SEQSCAN_ID,
        "baseline_count": len(baseline),
        "chosen_count": len(chosen),
        "missing_count": len(missing_keys),
        "extra_count": len(extra_keys),
        "order_mismatch_count": len(order_mismatches),
        "missing_keys": missing_keys[:50],
        "extra_keys": extra_keys[:50],
        "order_mismatches_sample": order_mismatches[:20],
        "diff_list": diff_list,
    }


def check_path_execution_correspondence(
    chosen_path_id: str,
    path_kind: str,
    explain_plan: list[str],
) -> dict[str, Any]:
    """覆盖/裁决结论必须与实际执行的访问路径对应。"""
    plan_text = " | ".join(explain_plan)
    if chosen_path_id == SEQSCAN_ID:
        upper_plan = plan_text.upper()
        ok = (
            "USING INDEX" not in upper_plan
            and "COVERING INDEX" not in upper_plan
            and "SCAN OBS_RECORD" in upper_plan
        )
        expected = "顺序扫描（NOT INDEXED），EQP 应为 SCAN obs_record 且不出现任何索引"
    else:
        ok = (
            f"USING INDEX {chosen_path_id}" in plan_text
            or f"USING COVERING INDEX {chosen_path_id}" in plan_text
        )
        expected = (
            f"强制索引执行，EQP 应包含 'USING INDEX {chosen_path_id}' "
            f"或 'USING COVERING INDEX {chosen_path_id}'"
        )
    return {"ok": bool(ok), "expected": expected, "explain_plan": explain_plan, "plan_text": plan_text}
