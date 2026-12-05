"""End-to-end acceptance checks against the injected sample truth."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .compare import build_parameter_comparison, replay_same_input
from .engine import run_scenario
from .jsonio import dump_json, load_json
from .sample import DEFAULT_SEED, generate_sample
from .schema import validate_scenario


def load_sample_documents(sample_dir: str | Path) -> dict[str, Any]:
    root = Path(sample_dir)
    return {
        "components": load_json(root / "components.json"),
        "base_supports": load_json(root / "base_supports.json"),
        "initial_assembly": load_json(root / "initial_assembly.json"),
        "commands": load_json(root / "commands.json"),
        "ground_truth": load_json(root / "ground_truth.json"),
        "components_capacity_adjusted": load_json(root / "components_capacity_adjusted.json"),
        "components_weight_adjusted": load_json(root / "components_weight_adjusted.json"),
    }


def _check(checks: list[dict[str, Any]], name: str, ok: bool, details: Any = None) -> dict[str, Any]:
    check = {"name": name, "ok": bool(ok), "details": details or {}}
    checks.append(check)
    return check


def _ledger_by_turn(report: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(entry["turn_index"]): entry for entry in report["ledger"]}


def verify_sample_truth(report: dict[str, Any], truth: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    ledgers = _ledger_by_turn(report)

    for expected in truth.get("expected_rejections", []):
        entry = ledgers[expected["turn_index"]]
        result = next(item for item in entry["instruction_results"] if item["seq"] == expected["seq"])
        ok = (
            result["accepted"] is False
            and result["reason_code"] == expected["reason_code"]
            and result.get("component_id") == expected["component_id"]
        )
        _check(
            checks,
            f"拒绝判定 T{expected['turn_index']}#{expected['seq']} {expected['reason_code']}",
            ok,
            {"expected": expected, "actual": result},
        )

    for expected in truth.get("expected_overload_lists", []):
        entry = ledgers[expected["turn_index"]]
        actual = [item["component_id"] for item in entry["overload_list"]]
        _check(
            checks,
            f"超限清单 T{expected['turn_index']}",
            actual == expected["component_ids"],
            {"expected": expected["component_ids"], "actual": actual},
        )

    weak_truth = truth.get("injected_weak_interface_truth", [])
    for item in weak_truth:
        entry = ledgers[item["turn_index"]]
        overload = next((row for row in entry["overload_list"] if row["component_id"] == item["component_id"]), None)
        ok = (
            overload is not None
            and overload["critical_interface_id"] == item["interface_id"]
            and overload["critical_edge_id"] == item["critical_edge_id"]
            and overload["load_ratio"] >= item["expected_min_ratio"]
        )
        _check(
            checks,
            f"注入薄弱接口真值 {item['component_id']} -> {item['interface_id']}",
            ok,
            {"expected": item, "actual": overload},
        )

    for expected in truth.get("expected_collapses", []):
        entry = ledgers[expected["turn_index"]]
        collapse = entry["collapse"]
        actual_sequence = collapse["collapsed_component_ids"]
        actual_edges = [item["propagation_edge_id"] for item in collapse["sequence"]]
        source = next((source for source in collapse["sources"] if source["component_id"] == expected["trigger_component_id"]), None)
        cause_ok = source is not None and expected["cause_type"] in [cause["cause_type"] for cause in source["causes"]]
        edge_position_ok = False
        if expected["cause_type"] == "SUPPORT_PATH_CUT":
            unsupported = next((row for row in entry["unsupported_list"] if row["component_id"] == expected["trigger_component_id"]), None)
            edge_position_ok = unsupported is not None and unsupported.get("causal_cut_edge_id") == expected["cut_edge_id"]
        else:
            root_item = next((item for item in collapse["sequence"] if item["component_id"] == expected["trigger_component_id"]), None)
            edge_position_ok = root_item is not None and root_item.get("propagation_edge_id") == expected["critical_edge_id"]
        ok = (
            actual_sequence == expected["sequence"]
            and actual_edges == expected["propagation_edge_ids"]
            and cause_ok
            and edge_position_ok
        )
        _check(
            checks,
            f"倒塌链 T{expected['turn_index']} {expected['cause_type']} @ {expected['trigger_component_id']}",
            ok,
            {
                "expected": expected,
                "actual_sequence": actual_sequence,
                "actual_edge_ids": actual_edges,
                "source": source,
                "edge_position_ok": edge_position_ok,
            },
        )

    for expected in truth.get("expected_turn4_baseline_judgments", []):
        entry = ledgers[4]
        result = next(item for item in entry["instruction_results"] if item["seq"] == expected["seq"])
        ok = result["accepted"] == expected["accepted"] and result["reason_code"] == expected["reason_code"]
        _check(checks, f"基线 T4#{expected['seq']} 可拆判定", ok, {"expected": expected, "actual": result})

    return checks


def verify_diagnostic_and_incremental(report: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    diagnostics = {int(item["turn_index"]): item for item in report["diagnostics"]}

    for entry in report["ledger"]:
        turn_index = int(entry["turn_index"])
        diagnostic = diagnostics.get(turn_index)
        node_by_id = {node["component_id"]: node for node in diagnostic["nodes"]} if diagnostic else {}
        force_mismatches = []
        for row in entry["component_loads"]:
            node = node_by_id.get(row["component_id"])
            if node is None or node.get("actual_force") is None:
                force_mismatches.append({"component_id": row["component_id"], "problem": "missing diagnostic force"})
                continue
            if not math.isclose(node["actual_force"], row["actual_force"], rel_tol=1e-9, abs_tol=1e-12):
                force_mismatches.append(
                    {"component_id": row["component_id"], "ledger": row["actual_force"], "diagnostic": node["actual_force"]}
                )
            if not math.isclose(node["load_ratio"], row["load_ratio"], rel_tol=1e-9, abs_tol=1e-12):
                force_mismatches.append(
                    {"component_id": row["component_id"], "problem": "ratio mismatch", "ledger": row["load_ratio"], "diagnostic": node["load_ratio"]}
                )
        _check(
            checks,
            f"诊断视图受力与账本一致 T{turn_index}",
            not force_mismatches,
            {"mismatches": force_mismatches, "compared_component_count": len(entry["component_loads"])},
        )

        incremental = entry.get("incremental", {})
        check_data = incremental.get("check", {})
        _check(
            checks,
            f"增量与全量受力一致 T{turn_index}",
            bool(check_data.get("matched")),
            {
                "max_abs_diff": check_data.get("max_abs_diff"),
                "tolerance": {"relative": check_data.get("relative_tolerance"), "absolute": check_data.get("absolute_tolerance")},
                "affected_component_ids": incremental.get("affected_component_ids"),
                "reused_component_ids": incremental.get("reused_component_ids"),
            },
        )
    return checks


def _replay_summary(replay: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in replay.items() if key not in ("run_1", "run_2")}


def run_acceptance(
    sample_dir: str | Path,
    output_path: str | Path | None = None,
    seed: int = DEFAULT_SEED,
    regenerate: bool = True,
) -> dict[str, Any]:
    sample_root = Path(sample_dir)
    if regenerate or not (sample_root / "components.json").exists():
        generate_sample(sample_root, seed)

    docs = load_sample_documents(sample_root)
    scenario = validate_scenario(
        docs["components"],
        docs["base_supports"],
        docs["initial_assembly"],
        docs["commands"],
    )
    baseline_report = run_scenario(scenario)
    replay = replay_same_input(scenario)
    replay_summary = _replay_summary(replay)

    checks = verify_sample_truth(baseline_report, docs["ground_truth"])
    checks.extend(verify_diagnostic_and_incremental(baseline_report))
    _check(checks, "同一固定序列两次回放账本完全一致", replay_summary["match"], replay_summary)

    capacity_scenario = validate_scenario(
        docs["components_capacity_adjusted"],
        docs["base_supports"],
        docs["initial_assembly"],
        docs["commands"],
    )
    capacity_report = run_scenario(capacity_scenario)
    capacity_replay = replay_same_input(capacity_scenario)
    capacity_replay_summary = _replay_summary(capacity_replay)
    capacity_comparison = build_parameter_comparison(
        baseline_report,
        capacity_report,
        parameter_change=docs["ground_truth"]["capacity_adjustment_expected"],
    )
    cap_summary = capacity_comparison["summary"]
    cap_expected = docs["ground_truth"]["capacity_adjustment_expected"]
    cap_check_ok = (
        cap_summary["unchanged_turn_indexes"] == cap_expected["unchanged_turn_indexes"]
        and cap_summary["changed_turn_indexes"] == cap_expected["changed_turn_indexes"]
        and [item["component_id"] for item in capacity_report["ledger"][2]["overload_list"]] == []
        and capacity_report["ledger"][2]["collapse"]["collapsed_component_ids"] == []
        and [
            (result["seq"], result["accepted"], result["reason_code"])
            for result in capacity_report["ledger"][3]["instruction_results"]
        ]
        == [
            (item["seq"], item["accepted"], item["reason_code"])
            for item in cap_expected["adjusted_turn4_judgments"]
        ]
    )
    _check(checks, "承载上限调整只影响预期牵连回合", cap_check_ok, capacity_comparison["summary"])
    _check(checks, "调整后第二组输入两次回放一致", capacity_replay_summary["match"], capacity_replay_summary)

    weight_scenario = validate_scenario(
        docs["components_weight_adjusted"],
        docs["base_supports"],
        docs["initial_assembly"],
        docs["commands"],
    )
    weight_report = run_scenario(weight_scenario)
    weight_comparison = build_parameter_comparison(
        baseline_report,
        weight_report,
        parameter_change=docs["ground_truth"]["weight_adjustment_expected"],
    )
    weight_summary = weight_comparison["summary"]
    weight_expected = docs["ground_truth"]["weight_adjustment_expected"]
    weight_collapse_same = all(
        baseline_report["ledger"][i]["collapse"]["collapsed_component_ids"]
        == weight_report["ledger"][i]["collapse"]["collapsed_component_ids"]
        for i in range(len(baseline_report["ledger"]))
    )
    weight_check_ok = (
        weight_summary["changed_turn_indexes"] == weight_expected["changed_turn_indexes"]
        and weight_summary["unchanged_turn_indexes"] == weight_expected["unchanged_turn_indexes"]
        and weight_collapse_same
    )
    _check(checks, "分摊权重调整改变载荷分摊但不改变倒塌真值", weight_check_ok, weight_comparison["summary"])
    checks.extend(verify_diagnostic_and_incremental(weight_report))
    checks.extend(verify_diagnostic_and_incremental(capacity_report))

    all_ok = all(check["ok"] for check in checks)
    acceptance_report = {
        "ok": all_ok,
        "seed": docs["ground_truth"].get("seed", seed),
        "sample_dir": str(sample_root),
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["ok"]),
        "failed_checks": [check for check in checks if not check["ok"]],
        "checks": checks,
        "replay_same_input": replay_summary,
        "capacity_adjustment": {
            "comparison": capacity_comparison,
            "adjusted_replay": capacity_replay_summary,
        },
        "weight_adjustment": {
            "comparison": weight_comparison,
        },
        "baseline_summary": baseline_report["summary"],
    }

    output_dir = Path(output_path).parent if output_path is not None else sample_root.parent / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    dump_json(output_dir / "baseline_report.json", baseline_report)
    dump_json(output_dir / "replay_report.json", replay)
    dump_json(output_dir / "capacity_adjusted_report.json", capacity_report)
    dump_json(output_dir / "capacity_comparison.json", capacity_comparison)
    dump_json(output_dir / "weight_adjusted_report.json", weight_report)
    dump_json(output_dir / "weight_comparison.json", weight_comparison)
    dump_json(output_dir / "acceptance_report.json", acceptance_report)
    if output_path is not None:
        dump_json(output_path, acceptance_report)
    return acceptance_report
