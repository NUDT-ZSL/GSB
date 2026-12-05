"""Replay determinism checks and before/after parameter comparison."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .engine import run_scenario
from .models import Scenario


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def deep_diff(left: Any, right: Any, path: str = "$", limit: int = 200) -> list[dict[str, Any]]:
    """Return a bounded list of JSON-path differences."""
    differences: list[dict[str, Any]] = []

    def visit(a: Any, b: Any, current_path: str) -> None:
        if len(differences) >= limit:
            return
        if type(a) is not type(b):
            differences.append({"path": current_path, "baseline": a, "adjusted": b, "kind": "type"})
            return
        if isinstance(a, dict):
            for key in sorted(set(a) | set(b), key=str):
                child_path = f"{current_path}.{key}"
                if key not in a:
                    differences.append({"path": child_path, "baseline": None, "adjusted": b[key], "kind": "added"})
                elif key not in b:
                    differences.append({"path": child_path, "baseline": a[key], "adjusted": None, "kind": "removed"})
                else:
                    visit(a[key], b[key], child_path)
        elif isinstance(a, list):
            if len(a) != len(b):
                differences.append(
                    {"path": current_path, "baseline_length": len(a), "adjusted_length": len(b), "kind": "list_length"}
                )
            for index, (item_a, item_b) in enumerate(zip(a, b)):
                visit(item_a, item_b, f"{current_path}[{index}]")
        elif a != b:
            differences.append({"path": current_path, "baseline": a, "adjusted": b, "kind": "value"})

    visit(left, right, path)
    return differences


def replay_same_input(scenario: Scenario) -> dict[str, Any]:
    """Run the same validated scenario twice in fresh engines."""
    first = run_scenario(scenario)
    second = run_scenario(scenario)
    differences = deep_diff(first, second, limit=500)
    return {
        "check": "same_fixed_sequence_replayed_twice",
        "match": not differences,
        "canonical_hash_run_1": canonical_hash(first),
        "canonical_hash_run_2": canonical_hash(second),
        "compared_scopes": [
            "turn_instruction_acceptance_and_reason_codes",
            "component_forces_and_ratios",
            "overload_lists",
            "collapse_sequences",
            "propagation_edges",
            "attribution_chains",
            "diagnostic_views",
        ],
        "difference_count": len(differences),
        "differences": differences,
        "run_1": first,
        "run_2": second,
    }


def _load_row_map(ledger_entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["component_id"]: row for row in ledger_entry.get("component_loads", [])}


def build_parameter_comparison(
    baseline_report: dict[str, Any],
    adjusted_report: dict[str, Any],
    parameter_change: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare turn ledgers after a capacity or allocation-weight change."""
    baseline_ledger = baseline_report.get("ledger", [])
    adjusted_ledger = adjusted_report.get("ledger", [])
    turn_diffs: list[dict[str, Any]] = []
    affected_components: set[str] = set()
    judgment_change_turns: list[int] = []
    overload_change_turns: list[int] = []
    collapse_change_turns: list[int] = []

    pair_count = min(len(baseline_ledger), len(adjusted_ledger))
    for index in range(pair_count):
        baseline_turn = baseline_ledger[index]
        adjusted_turn = adjusted_ledger[index]
        turn_index = int(baseline_turn.get("turn_index", index + 1))

        judgment_diffs: list[dict[str, Any]] = []
        baseline_results = baseline_turn.get("instruction_results", [])
        adjusted_results = adjusted_turn.get("instruction_results", [])
        for seq_index, (before, after) in enumerate(zip(baseline_results, adjusted_results)):
            if (before.get("accepted"), before.get("reason_code")) != (after.get("accepted"), after.get("reason_code")):
                judgment_diffs.append(
                    {
                        "seq": before.get("seq", after.get("seq", seq_index + 1)),
                        "component_id": before.get("component_id") or after.get("component_id"),
                        "baseline": {"accepted": before.get("accepted"), "reason_code": before.get("reason_code")},
                        "adjusted": {"accepted": after.get("accepted"), "reason_code": after.get("reason_code")},
                    }
                )
                target = before.get("component_id") or after.get("component_id")
                if target:
                    affected_components.add(str(target))
        if len(baseline_results) != len(adjusted_results):
            judgment_diffs.append({"seq": None, "message": "指令数量不同"})
        if judgment_diffs:
            judgment_change_turns.append(turn_index)

        baseline_rows = _load_row_map(baseline_turn)
        adjusted_rows = _load_row_map(adjusted_turn)
        load_diffs: list[dict[str, Any]] = []
        for cid in sorted(set(baseline_rows) | set(adjusted_rows)):
            before_row = baseline_rows.get(cid)
            after_row = adjusted_rows.get(cid)
            if before_row is None or after_row is None:
                load_diffs.append(
                    {
                        "component_id": cid,
                        "change_kind": "added_in_ledger" if after_row else "removed_from_ledger",
                        "baseline_force": before_row.get("actual_force") if before_row else None,
                        "adjusted_force": after_row.get("actual_force") if after_row else None,
                        "baseline_ratio": before_row.get("load_ratio") if before_row else None,
                        "adjusted_ratio": after_row.get("load_ratio") if after_row else None,
                    }
                )
                affected_components.add(cid)
                continue
            force_delta = float(after_row["actual_force"]) - float(before_row["actual_force"])
            ratio_delta = float(after_row["load_ratio"]) - float(before_row["load_ratio"])
            flag_changed = bool(before_row.get("overloaded")) != bool(after_row.get("overloaded"))
            if abs(force_delta) > 1e-12 or abs(ratio_delta) > 1e-12 or flag_changed:
                load_diffs.append(
                    {
                        "component_id": cid,
                        "change_kind": "numeric_or_flag",
                        "baseline_force": before_row["actual_force"],
                        "adjusted_force": after_row["actual_force"],
                        "force_delta": force_delta,
                        "baseline_ratio": before_row["load_ratio"],
                        "adjusted_ratio": after_row["load_ratio"],
                        "ratio_delta": ratio_delta,
                        "baseline_overloaded": before_row.get("overloaded"),
                        "adjusted_overloaded": after_row.get("overloaded"),
                    }
                )
                affected_components.add(cid)

        baseline_overload_ids = [item["component_id"] for item in baseline_turn.get("overload_list", [])]
        adjusted_overload_ids = [item["component_id"] for item in adjusted_turn.get("overload_list", [])]
        overload_diff = {
            "baseline": baseline_overload_ids,
            "adjusted": adjusted_overload_ids,
            "added": sorted(set(adjusted_overload_ids) - set(baseline_overload_ids)),
            "removed": sorted(set(baseline_overload_ids) - set(adjusted_overload_ids)),
        }
        if overload_diff["added"] or overload_diff["removed"]:
            overload_change_turns.append(turn_index)
            affected_components.update(overload_diff["added"] + overload_diff["removed"])

        baseline_collapse = baseline_turn.get("collapse", {})
        adjusted_collapse = adjusted_turn.get("collapse", {})
        baseline_sequence = [item["component_id"] for item in baseline_collapse.get("sequence", [])]
        adjusted_sequence = [item["component_id"] for item in adjusted_collapse.get("sequence", [])]
        baseline_chain_hash = canonical_hash(baseline_collapse.get("cause_summary", []))
        adjusted_chain_hash = canonical_hash(adjusted_collapse.get("cause_summary", []))
        collapse_diff = {
            "baseline_sequence": baseline_sequence,
            "adjusted_sequence": adjusted_sequence,
            "sequence_added": sorted(set(adjusted_sequence) - set(baseline_sequence)),
            "sequence_removed": sorted(set(baseline_sequence) - set(adjusted_sequence)),
            "cause_chain_changed": baseline_chain_hash != adjusted_chain_hash,
        }
        if baseline_sequence != adjusted_sequence or collapse_diff["cause_chain_changed"]:
            collapse_change_turns.append(turn_index)
            affected_components.update(baseline_sequence + adjusted_sequence)

        baseline_state = baseline_turn.get("state_after_turn", {})
        adjusted_state = adjusted_turn.get("state_after_turn", {})
        state_diff = {
            "active_added": sorted(set(adjusted_state.get("active_component_ids", [])) - set(baseline_state.get("active_component_ids", []))),
            "active_removed": sorted(set(baseline_state.get("active_component_ids", [])) - set(adjusted_state.get("active_component_ids", []))),
        }

        entry_differences = deep_diff(baseline_turn, adjusted_turn, limit=1000)
        turn_diff = {
            "turn_index": turn_index,
            "turn": baseline_turn.get("turn", turn_index),
            "unchanged_ledger_entry": not entry_differences,
            "judgment_diffs": judgment_diffs,
            "load_diffs": load_diffs,
            "overload_diff": overload_diff,
            "collapse_diff": collapse_diff,
            "state_diff": state_diff,
            "entry_difference_count": len(entry_differences),
            "entry_differences_sample": entry_differences[:20],
        }
        turn_diffs.append(turn_diff)

    if len(baseline_ledger) != len(adjusted_ledger):
        turn_diffs.append(
            {
                "turn_index": None,
                "unchanged_ledger_entry": False,
                "message": f"回合数不同: baseline={len(baseline_ledger)}, adjusted={len(adjusted_ledger)}",
            }
        )

    unchanged_turns = [item["turn_index"] for item in turn_diffs if item.get("unchanged_ledger_entry") and item.get("turn_index") is not None]
    changed_turns = [item["turn_index"] for item in turn_diffs if not item.get("unchanged_ledger_entry") and item.get("turn_index") is not None]
    conclusion = (
        f"参数调整影响回合 {changed_turns}，未受影响且账本逐项相同的回合为 {unchanged_turns}；"
        f"被牵连构件为 {sorted(affected_components)}。"
    )
    return {
        "comparison_type": "parameter_adjustment_ledger_diff",
        "parameter_change": parameter_change or {},
        "tolerance": {"force_relative": 1e-9, "force_absolute": 1e-12, "numeric_report_delta_threshold": 1e-12},
        "turn_diffs": turn_diffs,
        "summary": {
            "baseline_turn_count": len(baseline_ledger),
            "adjusted_turn_count": len(adjusted_ledger),
            "unchanged_turn_indexes": unchanged_turns,
            "changed_turn_indexes": changed_turns,
            "judgment_change_turn_indexes": judgment_change_turns,
            "overload_change_turn_indexes": overload_change_turns,
            "collapse_change_turn_indexes": collapse_change_turns,
            "affected_component_ids": sorted(affected_components),
        },
        "conclusion": conclusion,
    }
