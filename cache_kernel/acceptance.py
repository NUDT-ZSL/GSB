"""Acceptance checks with an independent cache-key oracle."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .kernel import adjudicate_bundle
from .ledger import save_run
from .util import canonical_json, read_json, sha256_text, write_json


class AcceptanceFailure(RuntimeError):
    pass


def _sha_canonical(value: Any) -> str:
    return sha256_text(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False))


def _graph_adjacency(graph_data: dict[str, Any]) -> dict[str, list[str]]:
    adjacency: dict[str, list[str]] = {}
    for edge in graph_data.get("edges", []):
        adjacency.setdefault(edge["from"], []).append(edge["to"])
    return adjacency


def _reachable_file_nodes(graph_data: dict[str, Any], start_id: str) -> list[dict[str, Any]]:
    nodes = {node["id"]: node for node in graph_data["nodes"]}
    adjacency = _graph_adjacency(graph_data)
    seen: set[str] = set()
    stack = [start_id]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(adjacency.get(current, []))
    return [nodes[node_id] for node_id in sorted(seen) if nodes[node_id].get("type") == "file"]


def independent_dependency_fingerprint(graph_data: dict[str, Any], start_id: str) -> str:
    files = []
    for node in _reachable_file_nodes(graph_data, start_id):
        files.append(
            {
                "path": node["path"],
                "semantic_sha256": node.get("semantic_sha256") or node["raw_sha256"],
                "hash_basis": node.get("semantic_hash_basis", "normalized-source-sha256/v1"),
            }
        )
    return _sha_canonical({"algorithm": "dependency-fingerprint/v1", "files": files})


def independent_cache_key(
    bundle: dict[str, Any],
    target_id: str,
    *,
    scope: str = "target",
    unit: str | None = None,
) -> str:
    graph_data = bundle["source_graph"]
    container = bundle["build_declarations"]["targets"][target_id]
    active_version = container["active_declaration_version"]
    active = next(item for item in container["declarations"]
                  if item["declaration_version"] == active_version)
    if scope == "target":
        start_id = f"target:{target_id}"
        dep = independent_dependency_fingerprint(graph_data, start_id)
        graph_units = sorted(
            node["unit_name"] for node in graph_data["nodes"]
            if node.get("type") == "unit" and node.get("target_id") == target_id
        )
        effective_parameters: dict[str, Any] = {}
        effective_toolchains: dict[str, Any] = {}
        for unit_name in graph_units:
            unit_decl = active.get("units", {}).get(unit_name, {})
            params = dict(active.get("build_parameters", {}))
            params.update(unit_decl.get("build_parameters", {}))
            effective_parameters[unit_name] = params
            effective_toolchains[unit_name] = unit_decl.get(
                "toolchain_version", active.get("toolchain_version")
            )
        build_parameters = {
            "target_defaults": active.get("build_parameters", {}),
            "effective_units": effective_parameters,
        }
        toolchain_version = {
            "target_default": active.get("toolchain_version"),
            "effective_units": effective_toolchains,
        }
        scope_name = target_id
    else:
        assert unit is not None
        start_id = f"unit:{target_id}/{unit}"
        dep = independent_dependency_fingerprint(graph_data, start_id)
        unit_decl = active.get("units", {}).get(unit, {})
        build_parameters = dict(active.get("build_parameters", {}))
        build_parameters.update(unit_decl.get("build_parameters", {}))
        toolchain_version = unit_decl.get("toolchain_version", active.get("toolchain_version"))
        scope_name = unit

    payload = {
        "key_schema": "build-cache-key/v1",
        "target_id": target_id,
        "scope": scope,
        "scope_name": scope_name,
        "dependency_fingerprint": dep,
        "build_parameters": build_parameters,
        "toolchain_version": toolchain_version,
    }
    return _sha_canonical(payload)


def independent_reverse_affected_targets(bundle: dict[str, Any]) -> set[str]:
    predecessors: dict[str, list[str]] = {}
    for edge in bundle["source_graph"]["edges"]:
        predecessors.setdefault(edge["to"], []).append(edge["from"])
    changed_ids = {f"file:{item['path']}" for item in bundle["commit"]["changed_files"]}
    affected: set[str] = set()
    for changed_id in changed_ids:
        seen: set[str] = set()
        stack = [changed_id]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            node = next((n for n in bundle["source_graph"]["nodes"] if n["id"] == current), None)
            if node and node.get("type") == "target":
                affected.add(node["target_id"])
            stack.extend(predecessors.get(current, []))
    return affected


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: Any = None) -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


def verify_scenario(
    scenario_dir: str | Path,
    *,
    runs_root: str | Path = "runs",
    ledger_root: str | Path = "ledger",
    persist: bool = True,
) -> dict[str, Any]:
    scenario_path = Path(scenario_dir)
    bundle = read_json(scenario_path / "input.json")
    truth = read_json(scenario_path / "ground_truth.json")
    report = adjudicate_bundle(bundle)
    report_again = adjudicate_bundle(bundle)
    checks: list[dict[str, Any]] = []

    _check(checks, "deterministic_adjudication", canonical_json(report) == canonical_json(report_again))
    _check(
        checks,
        "global_declaration_conflict_audit",
        "billing-service" in report["declaration_audit"]["conflict_target_ids"]
        and any(
            conflict["field"] == "build_parameters.optimization"
            for conflict in report["declaration_audit"]["conflicts"]
            if conflict["target_id"] == "billing-service"
        ),
        report["declaration_audit"],
    )

    expected_affected = set(truth["closure_truth"]["affected_target_ids"])
    actual_affected = set(report["impact_closure"]["affected_target_ids"])
    _check(checks, "closure_matches_generator_truth", actual_affected == expected_affected,
           {"expected": sorted(expected_affected), "actual": sorted(actual_affected)})
    _check(checks, "independent_reverse_closure",
           independent_reverse_affected_targets(bundle) == expected_affected)

    reports_by_target = {item["target_id"]: item for item in report["target_decisions"]}
    for target_id, truth_target in truth["closure_truth"]["targets"].items():
        target_report = reports_by_target[target_id]
        trigger = truth_target["trigger_files"][0]
        _check(
            checks,
            f"path_trigger:{target_id}",
            trigger in target_report["trigger_files"]
            and truth_target["must_appear_on_primary_path"] in target_report["introduction"]["primary_path"]["path"],
            {"trigger": trigger, "primary_path": target_report["introduction"]["primary_path"]["path"]},
        )
        closure_paths = {
            file_item["path"]
            for file_item in target_report["cache"]["dependency_closure"]["files"]
        }
        _check(
            checks,
            f"cache_dependency_closure_contains_trigger:{target_id}",
            trigger in closure_paths,
            {"trigger": trigger, "closure_file_count": len(closure_paths)},
        )

    for target_id, decision_truth in truth["decision_truth"].items():
        target_report = reports_by_target[target_id]
        expected_key = independent_cache_key(bundle, target_id)
        _check(checks, f"independent_target_key:{target_id}",
               target_report["cache"]["cache_key"] == expected_key,
               {"kernel": target_report["cache"]["cache_key"], "oracle": expected_key})
        for unit in target_report["units"]:
            expected_unit_key = independent_cache_key(
                bundle, target_id, scope="unit", unit=unit["unit"]
            )
            _check(checks, f"independent_unit_key:{target_id}/{unit['unit']}",
                   unit["cache_key"] == expected_unit_key)
        _check(checks, f"verdict:{target_id}",
               target_report["verdict"] == decision_truth["expected_verdict"],
               {"expected": decision_truth["expected_verdict"], "actual": target_report["verdict"]})

    record_index = {
        (record.get("scope", "target"), record.get("target_id"), record.get("unit"), record["cache_key"]): record
        for record in bundle["cache_records"]
        if record.get("status", "available") in {"available", "hit", "warm"}
    }
    for target_report in report["target_decisions"]:
        target_id = target_report["target_id"]
        oracle_target_hit = ("target", target_id, None, target_report["cache"]["cache_key"]) in record_index
        _check(checks, f"target_cache_lookup:{target_id}",
               target_report["cache"]["cache_hit"] == oracle_target_hit)
        for unit in target_report["units"]:
            oracle_unit_hit = ("unit", target_id, unit["unit"], unit["cache_key"]) in record_index
            _check(checks, f"unit_cache_lookup:{target_id}/{unit['unit']}",
                   unit["cache_hit"] == oracle_unit_hit,
                   {"kernel": unit["cache_hit"], "oracle": oracle_unit_hit})

    selected_ids = {test["test_id"] for test in report["test_selection"]["selected_tests"]}
    skipped_ids = {test["test_id"] for test in report["test_selection"]["skipped_tests"]}
    known_failing = truth["test_truth"]["known_failing_test_ids"]
    _check(checks, "known_failing_cases_executed",
           all(test_id in selected_ids and test_id not in skipped_ids for test_id in known_failing),
           {"known_failing": known_failing, "selected": sorted(selected_ids)})

    for skipped in report["test_selection"]["skipped_tests"]:
        margin = skipped["budget_margin"]["budget_remaining_ms"]
        guarantee_ok = True
        details = []
        for guarantee in skipped["coverage_guarantees"]:
            if guarantee["reuse_safe"]:
                ok = (
                    reports_by_target[guarantee["target_id"]]["verdict"] == "reuse"
                    and bool(guarantee["matching_current_key_evidence"])
                )
            else:
                ok = bool(guarantee["covered_by_executing_tests"])
            guarantee_ok = guarantee_ok and ok
            details.append({"target": guarantee["target_id"], "ok": ok})
        _check(checks, f"skip_guarantee:{skipped['test_id']}",
               bool(skipped["latest_evidence_id"]) and int(skipped["historical_pass_round"]) > 0
               and margin >= 0 and guarantee_ok and skipped["test_id"] not in known_failing,
               {"margin_ms": margin, "guarantees": details})

    for target_id in expected_affected:
        coverage = report["test_selection"]["coverage_by_target"].get(target_id, [])
        target_verdict = reports_by_target[target_id]["verdict"]
        if target_verdict in {"rebuild", "partial_rebuild"}:
            _check(checks, f"risk_target_has_executing_test:{target_id}", bool(coverage), coverage)

    sid = truth["scenario_id"]
    changed = bundle["commit"]["changed_files"][0]
    if sid == "comment-only":
        _check(checks, "comment_semantic_hash_unchanged",
               changed["before_semantic_sha256"] == changed["after_semantic_sha256"])
        _check(checks, "comment_branch_reuses",
               all(reports_by_target[t]["verdict"] == "reuse" for t in truth["closure_truth"]["affected_target_ids"]))
        _check(checks, "comment_branch_has_skip_evidence",
               report["account"]["test_totals"]["skipped_count"] >= 3)
        core_path_text = "\n".join(path["path"] for path in reports_by_target["core-service"]["introduction"]["paths"])
        payment_path_text = "\n".join(path["path"] for path in reports_by_target["payment-service"]["introduction"]["paths"])
        _check(
            checks,
            "comment_transitive_core_chain",
            "src/common/comments.py" in core_path_text
            and "src/core/version.py" in core_path_text
            and "src/core/cli.py" in core_path_text
            and "core-service" in core_path_text,
            core_path_text,
        )
        _check(
            checks,
            "comment_transitive_payment_chain",
            "src/common/comments.py" in payment_path_text
            and "src/payment/charge.py" in payment_path_text
            and "src/payment/api.py" in payment_path_text
            and "payment-service" in payment_path_text,
            payment_path_text,
        )
    elif sid == "dependency-version":
        _check(checks, "dependency_fingerprint_changed",
               changed["before_semantic_sha256"] != changed["after_semantic_sha256"])
        payment = reports_by_target["payment-service"]
        checkout = reports_by_target["checkout-service"]
        _check(checks, "dependency_partial_units",
               payment["verdict"] == "partial_rebuild" and checkout["verdict"] == "partial_rebuild"
               and payment["unit_cache_hit_count"] == 2 and payment["unit_total"] == 3
               and sum(1 for u in payment["units"] if u["verdict"] == "rebuild") == 1
               and checkout["unit_cache_hit_count"] == 1 and checkout["unit_total"] == 2
               and sum(1 for u in checkout["units"] if u["verdict"] == "rebuild") == 1)
    elif sid == "build-parameter":
        search = reports_by_target["search-service"]
        indexer = next(unit for unit in search["units"] if unit["unit"] == "indexer_lib")
        query = next(unit for unit in search["units"] if unit["unit"] == "query_api")
        _check(checks, "parameter_scoped_partial",
               search["verdict"] == "partial_rebuild"
               and indexer["verdict"] == "reuse" and indexer["cache_hit"]
               and query["verdict"] == "rebuild" and not query["cache_hit"])
    elif sid == "declaration-conflict":
        billing = reports_by_target["billing-service"]
        conflict_fields = {
            (conflict["scope"], conflict["field"])
            for conflict in billing["declaration"]["conflicts"]
        }
        _check(checks, "conflict_reported",
               ("target", "build_parameters.optimization") in conflict_fields
               and {"build-v1", "build-v2"} <= {
                   version for conflict in billing["declaration"]["conflicts"]
                   for version in conflict["declaration_versions"]
               })
        _check(checks, "conflict_forces_rebuild_despite_key_hit",
               billing["cache"]["cache_hit"] is True and billing["verdict"] == "rebuild")
        promoted = report["degradation_recomputation"]["test_selection_delta"]["promoted_to_run"]
        _check(checks, "conflict_promotes_tests",
               {"T-BILLING-INVOICE", "T-BILLING-RUNTIME"} <= set(promoted), promoted)

    if persist:
        paths = save_run(report, runs_root=runs_root, ledger_root=ledger_root)
        persisted_report = read_json(paths["decision"])
        _check(checks, "persisted_decision_matches",
               canonical_json(persisted_report) == canonical_json(report),
               str(paths["decision"]))

    ok = all(check["ok"] for check in checks)
    return {
        "scenario_id": sid,
        "ok": ok,
        "check_count": len(checks),
        "failed_checks": [check for check in checks if not check["ok"]],
        "summary": report["account"],
        "report_ref": str(Path(runs_root) / f"seed-{bundle['seed']}" / sid / "decision.json"),
        "checks": checks,
    }


def run_acceptance(
    dataset_dir: str | Path,
    *,
    runs_root: str | Path = "runs",
    ledger_root: str | Path = "ledger",
) -> dict[str, Any]:
    dataset_path = Path(dataset_dir)
    manifest = read_json(dataset_path / "manifest.json")
    results = []
    for scenario in manifest["scenarios"]:
        results.append(
            verify_scenario(
                dataset_path / "scenarios" / scenario["scenario_id"],
                runs_root=runs_root,
                ledger_root=ledger_root,
                persist=True,
            )
        )
    overall_ok = all(result["ok"] for result in results)
    acceptance_report = {
        "schema_version": "acceptance-report/1.0",
        "seed": manifest["seed"],
        "dataset": str(dataset_path),
        "ok": overall_ok,
        "scenario_count": len(results),
        "scenarios": [
            {
                "scenario_id": result["scenario_id"],
                "ok": result["ok"],
                "check_count": result["check_count"],
                "failed_checks": result["failed_checks"],
                "summary": result["summary"],
                "report_ref": result["report_ref"],
            }
            for result in results
        ],
    }
    markdown = ["# 验收报告", ""]
    for result in results:
        markdown.append(
            f"- `{result['scenario_id']}`: {'PASS' if result['ok'] else 'FAIL'} "
            f"({result['check_count']} checks)"
        )
        for failed in result["failed_checks"]:
            markdown.append(f"  - FAILED {failed['name']}: {json.dumps(failed['detail'], ensure_ascii=False)}")
    write_json(dataset_path / "acceptance-report.json", acceptance_report)
    (dataset_path / "acceptance-report.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    if not overall_ok:
        failed = [item for result in results if not result["ok"] for item in result["failed_checks"]]
        raise AcceptanceFailure(f"acceptance failed: {len(failed)} failed checks")
    return acceptance_report
