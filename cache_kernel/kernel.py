"""End-to-end adjudication kernel."""

from __future__ import annotations

from typing import Any

from .graph import DependencyGraph, analyze_impact
from .keys import (
    KEY_CALIBER,
    build_target_key_manifest,
    detect_semantic_conflicts,
    key_basis_summary,
    lookup_cache_entries,
)
from .policy import select_tests
from .util import sha256_canonical, short_hash

KERNEL_INPUT_KEYS = (
    "schema_version",
    "seed",
    "scenario_id",
    "scenario_title",
    "sequence",
    "source_graph",
    "commit",
    "build_declarations",
    "cache_records",
    "test_catalog",
    "test_evidence",
    "timeout_budget",
)

VERDICT_LABELS = {
    "reuse": "复用缓存",
    "partial_rebuild": "部分重建",
    "rebuild": "保守重建",
}


def kernel_input_view(bundle: dict[str, Any]) -> dict[str, Any]:
    missing = [key for key in ("seed", "scenario_id", "source_graph", "commit",
                               "build_declarations", "cache_records", "test_catalog",
                               "test_evidence", "timeout_budget") if key not in bundle]
    if missing:
        raise ValueError("input bundle missing required keys: " + ", ".join(missing))
    return {key: bundle[key] for key in KERNEL_INPUT_KEYS if key in bundle}


def _compact_record(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if not record:
        return None
    return {
        "cache_record_id": record.get("cache_record_id"),
        "artifact_id": record.get("artifact_id"),
        "artifact_path": record.get("artifact_path"),
        "scope": record.get("scope", "target"),
        "target_id": record.get("target_id"),
        "unit": record.get("unit"),
        "cache_key": record.get("cache_key"),
        "status": record.get("status", "available"),
        "created_round": record.get("created_round"),
        "hit_count": record.get("hit_count", 0),
    }


def _evaluate_target(
    graph: DependencyGraph,
    bundle: dict[str, Any],
    impact_target: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    target_name = impact_target["target_id"]
    manifest = build_target_key_manifest(bundle["build_declarations"], graph, target_name)
    target_bundle = manifest["target_key"]
    target_matches = lookup_cache_entries(
        bundle["cache_records"], target_name, target_bundle["cache_key"], scope="target"
    )
    target_record = target_matches[0] if target_matches else None
    conflict_codes = [item["code"] for item in manifest["conflicts"]]

    unit_decisions: list[dict[str, Any]] = []
    raw_unit_hit_count = 0
    reusable_unit_count = 0
    for unit_name in sorted(manifest["unit_keys"]):
        unit_bundle = manifest["unit_keys"][unit_name]
        matches = lookup_cache_entries(
            bundle["cache_records"], target_name, unit_bundle["cache_key"],
            scope="unit", unit=unit_name,
        )
        record = matches[0] if matches else None
        raw_hit = bool(matches)
        raw_unit_hit_count += int(raw_hit)
        unit_conflicts = [
            conflict for conflict in manifest["conflicts"]
            if conflict["scope"] == "target" or conflict["scope"] == f"unit:{unit_name}"
        ]
        conflict_for_unit = bool(unit_conflicts)
        if conflict_for_unit:
            verdict = "rebuild"
            usable = False
            reason = "declaration_semantic_conflict_forces_conservative_rebuild"
        elif raw_hit:
            verdict = "reuse"
            usable = True
            reusable_unit_count += 1
            reason = "exact_unit_cache_key_hit"
        else:
            verdict = "rebuild"
            usable = False
            reason = "no_exact_unit_cache_key"
        unit_decisions.append(
            {
                "unit": unit_name,
                "verdict": verdict,
                "cache_hit": raw_hit,
                "cache_usable": usable,
                "cache_key": unit_bundle["cache_key"],
                "logical_cache_key": unit_bundle["logical_cache_key"],
                "cache_record": _compact_record(record),
                "cache_record_id": record.get("cache_record_id") if record else None,
                "artifact_id": record.get("artifact_id") if record else None,
                "conflict_fields": sorted({c["field"] for c in unit_conflicts}),
                "reasons": [reason],
                "key_field_basis": key_basis_summary(unit_bundle, raw_hit),
                "field_sources": unit_bundle["field_sources"],
                "dependency_closure": unit_bundle["dependency_detail"],
            }
        )

    conflict_override = manifest["has_conflict"] and manifest["conflict_affects_target"]
    if conflict_override:
        verdict = "rebuild"
        reuse_safe = False
        reasons = [
            "source dependency closure affects target via: " + impact_target["primary_path"]["path"],
            f"declaration semantic conflict in fields: {', '.join(manifest['conflict_fields'])}",
            "conflict blocks trusting cross-version cache-key semantics; conservative full rebuild",
        ]
    elif target_record and all(item["verdict"] == "reuse" for item in unit_decisions):
        verdict = "reuse"
        reuse_safe = True
        reasons = [
            "source dependency closure affects target via: " + impact_target["primary_path"]["path"],
            "target aggregate cache key and all unit keys exactly match available records",
            f"matched target cache record {target_record.get('cache_record_id')} / "
            f"artifact {target_record.get('artifact_id')}",
        ]
    elif any(item["cache_usable"] for item in unit_decisions) and any(
        item["verdict"] == "rebuild" for item in unit_decisions
    ):
        verdict = "partial_rebuild"
        reuse_safe = False
        reused = [item["unit"] for item in unit_decisions if item["cache_usable"]]
        rebuilt = [item["unit"] for item in unit_decisions if item["verdict"] == "rebuild"]
        reasons = [
            "source dependency closure affects target via: " + impact_target["primary_path"]["path"],
            f"reusable units: {', '.join(reused) if reused else 'none'}",
            f"rebuild units: {', '.join(rebuilt)}",
            "unaffected exact-key units reuse artifacts; changed-key/missing units rebuild",
        ]
    else:
        verdict = "rebuild"
        reuse_safe = False
        reasons = [
            "source dependency closure affects target via: " + impact_target["primary_path"]["path"],
            "no complete exact cache-key reuse path; conservative rebuild",
        ]

    target_account = {
        "target_id": target_name,
        "target_node_id": impact_target["target_node_id"],
        "verdict": verdict,
        "verdict_label": VERDICT_LABELS[verdict],
        "reuse_safe": reuse_safe,
        "reasons": reasons,
        "trigger_files": impact_target["trigger_files"],
        "trigger_change_types": impact_target["trigger_change_types"],
        "introduction": {
            "primary_path": impact_target["primary_path"],
            "path_count": impact_target["path_count"],
            "reported_path_count": impact_target["reported_path_count"],
            "paths_truncated": impact_target["paths_truncated"],
            "paths": impact_target["paths"],
        },
        "affected_units": impact_target["affected_units"],
        "cache": {
            "cache_key": target_bundle["cache_key"],
            "logical_cache_key": target_bundle["logical_cache_key"],
            "cache_hit": bool(target_matches),
            "match_count": len(target_matches),
            "cache_record_id": target_record.get("cache_record_id") if target_record else None,
            "artifact_id": target_record.get("artifact_id") if target_record else None,
            "matched_record": _compact_record(target_record),
            "key_field_basis": key_basis_summary(target_bundle, bool(target_matches)),
            "field_sources": target_bundle["field_sources"],
            "dependency_closure": target_bundle["dependency_detail"],
        },
        "declaration": {
            "active_declaration_version": manifest["active_declaration_version"],
            "declaration_versions": manifest["declaration_versions"],
            "conflicts": manifest["conflicts"],
            "conflict_codes": conflict_codes,
        },
        "units": unit_decisions,
        "unit_cache_hit_count": raw_unit_hit_count,
        "unit_total": len(unit_decisions),
        "unit_reusable_count": reusable_unit_count,
        "test_account": {"run_count": 0, "skipped_count": 0},
    }
    decision_view = {
        "target_id": target_name,
        "verdict": verdict,
        "reuse_safe": reuse_safe,
        "cache_key": target_bundle["cache_key"],
        "unit_decisions": [
            {"unit": item["unit"], "verdict": item["verdict"], "cache_key": item["cache_key"],
             "cache_hit": item["cache_hit"], "cache_usable": item["cache_usable"]}
            for item in unit_decisions
        ],
    }
    degradation_events: list[dict[str, Any]] = []
    if manifest["conflicts"]:
        for conflict in manifest["conflicts"]:
            degradation_events.append(
                {
                    "target_id": target_name,
                    "code": conflict["code"],
                    "severity": "conservative_rebuild",
                    "reason": conflict["impact"],
                    "details": {
                        "scope": conflict["scope"],
                        "field": conflict["field"],
                        "declaration_versions": conflict["declaration_versions"],
                    },
                }
            )
    if not target_matches:
        degradation_events.append(
            {
                "target_id": target_name,
                "code": "TARGET_CACHE_KEY_MISS",
                "severity": "conservative_rebuild_scope",
                "reason": "Current unified target cache key has no available cache record",
                "details": {
                    "cache_key": target_bundle["cache_key"],
                    "logical_cache_key": target_bundle["logical_cache_key"],
                    "unit_hit_count": raw_unit_hit_count,
                    "unit_total": len(unit_decisions),
                },
            }
        )
    return target_account, decision_view, degradation_events


def _naive_decisions(
    target_accounts: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Construct the pre-degradation lookup view for change-delta reporting."""
    naive: dict[str, dict[str, Any]] = {}
    for target_id, account in target_accounts.items():
        target_hit = bool(account["cache"]["cache_hit"])
        units = [
            {
                "unit": unit["unit"],
                "verdict": "reuse" if unit["cache_hit"] else "rebuild",
                "cache_key": unit["cache_key"],
                "cache_hit": unit["cache_hit"],
                "cache_usable": unit["cache_hit"],
            }
            for unit in account["units"]
        ]
        if target_hit:
            verdict = "reuse"
            reuse_safe = True
        elif any(unit["cache_usable"] for unit in units):
            verdict = "partial_rebuild"
            reuse_safe = False
        else:
            verdict = "rebuild"
            reuse_safe = False
        naive[target_id] = {
            "target_id": target_id,
            "verdict": verdict,
            "reuse_safe": reuse_safe,
            "cache_key": account["cache"]["cache_key"],
            "unit_decisions": units,
        }
    return naive


def _augment_target_test_accounts(
    target_accounts: dict[str, dict[str, Any]],
    selection: dict[str, Any],
) -> None:
    for target_id, account in target_accounts.items():
        run_tests = [
            test["test_id"] for test in selection["selected_tests"]
            if any(point["target_id"] == target_id for point in test["covered_points"])
        ]
        skipped_tests = [
            test["test_id"] for test in selection["skipped_tests"]
            if any(point["target_id"] == target_id for point in test["covered_points"])
        ]
        account["test_account"] = {
            "run_count": len(run_tests),
            "skipped_count": len(skipped_tests),
            "run_test_ids": sorted(run_tests),
            "skipped_test_ids": sorted(skipped_tests),
        }


def adjudicate_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    kernel_input = kernel_input_view(bundle)
    input_fingerprint = sha256_canonical(kernel_input)
    seed = int(bundle["seed"])
    scenario_id = str(bundle["scenario_id"])
    run_key = f"seed-{seed}::{scenario_id}::{short_hash(input_fingerprint, 16)}"

    graph = DependencyGraph(bundle["source_graph"])
    impact = analyze_impact(graph, bundle["commit"]["changed_files"])

    target_accounts: dict[str, dict[str, Any]] = {}
    decision_views: dict[str, dict[str, Any]] = {}
    degradation_events: list[dict[str, Any]] = []
    for target_node_id in impact["affected_target_node_ids"]:
        impact_target = impact["targets"][target_node_id]
        account, view, events = _evaluate_target(graph, bundle, impact_target)
        target_accounts[account["target_id"]] = account
        decision_views[account["target_id"]] = view
        degradation_events.extend(events)

    selection = select_tests(
        bundle["test_catalog"],
        bundle["test_evidence"],
        bundle["timeout_budget"],
        impact["affected_target_ids"],
        decision_views,
    )
    _augment_target_test_accounts(target_accounts, selection)

    naive_selection = select_tests(
        bundle["test_catalog"],
        bundle["test_evidence"],
        bundle["timeout_budget"],
        impact["affected_target_ids"],
        _naive_decisions(target_accounts),
    )
    final_run_ids = {item["test_id"] for item in selection["selected_tests"]}
    naive_run_ids = {item["test_id"] for item in naive_selection["selected_tests"]}
    final_skip_ids = {item["test_id"] for item in selection["skipped_tests"]}
    naive_skip_ids = {item["test_id"] for item in naive_selection["skipped_tests"]}

    verdict_counts = {"reuse": 0, "partial_rebuild": 0, "rebuild": 0}
    target_key_hits = 0
    unit_total = 0
    unit_hits = 0
    for account in target_accounts.values():
        verdict_counts[account["verdict"]] += 1
        target_key_hits += int(account["cache"]["cache_hit"])
        unit_total += account["unit_total"]
        unit_hits += account["unit_cache_hit_count"]

    affected_count = len(target_accounts)
    account_summary = {
        "run_key": run_key,
        "seed": seed,
        "scenario_id": scenario_id,
        "commit_id": bundle["commit"].get("commit_id"),
        "input_fingerprint": input_fingerprint,
        "affected_target_count": affected_count,
        "verdict_counts": verdict_counts,
        "target_cache_key_hit_count": target_key_hits,
        "target_cache_key_hit_rate": round(target_key_hits / affected_count, 6) if affected_count else 0.0,
        "target_reuse_verdict_count": verdict_counts["reuse"],
        "target_reuse_rate": round(verdict_counts["reuse"] / affected_count, 6) if affected_count else 0.0,
        "partial_rebuild_count": verdict_counts["partial_rebuild"],
        "rebuild_count": verdict_counts["rebuild"],
        "unit_cache_total": unit_total,
        "unit_cache_hit_count": unit_hits,
        "unit_cache_hit_rate": round(unit_hits / unit_total, 6) if unit_total else 0.0,
        "degradation_event_count": len(degradation_events),
        "test_totals": selection["totals"],
        "budget": selection["budget"],
    }

    degradation_recomputation = {
        "reason_policy": (
            "Cache-key absence removes the reuse proof; declaration semantic conflicts "
            "invalidate cross-version key comparison. Both trigger conservative adjudication."
        ),
        "phase_1_affected_target_ids": impact["affected_target_ids"],
        "degradation_events": degradation_events,
        "recomputed_impact": {
            "affected_target_ids_after": impact["affected_target_ids"],
            "affected_set_changed": False,
            "conservative_rebuild_target_ids": sorted(
                target_id for target_id, account in target_accounts.items()
                if account["verdict"] == "rebuild"
            ),
            "partial_rebuild_target_ids": sorted(
                target_id for target_id, account in target_accounts.items()
                if account["verdict"] == "partial_rebuild"
            ),
            "reuse_target_ids": sorted(
                target_id for target_id, account in target_accounts.items()
                if account["verdict"] == "reuse"
            ),
        },
        "test_selection_delta": {
            "before_conservative": {
                "run_count": naive_selection["totals"]["run_count"],
                "skipped_count": naive_selection["totals"]["skipped_count"],
                "run_test_ids": sorted(naive_run_ids),
                "skipped_test_ids": sorted(naive_skip_ids),
            },
            "after_conservative": {
                "run_count": selection["totals"]["run_count"],
                "skipped_count": selection["totals"]["skipped_count"],
                "run_test_ids": sorted(final_run_ids),
                "skipped_test_ids": sorted(final_skip_ids),
            },
            "promoted_to_run": sorted(final_run_ids - naive_run_ids),
            "removed_from_skip": sorted(naive_skip_ids - final_skip_ids),
            "newly_skipped": sorted(final_skip_ids - naive_skip_ids),
        },
    }

    declaration_audit_conflicts: list[dict[str, Any]] = []
    for declared_target_id, container in bundle["build_declarations"].get("targets", {}).items():
        for conflict in detect_semantic_conflicts(container):
            declaration_audit_conflicts.append({"target_id": declared_target_id, **conflict})
    declaration_audit = {
        "target_count": len(bundle["build_declarations"].get("targets", {})),
        "conflict_count": len(declaration_audit_conflicts),
        "conflict_target_ids": sorted({item["target_id"] for item in declaration_audit_conflicts}),
        "conflicts": declaration_audit_conflicts,
        "note": "Audits every declared target, including targets outside this commit's affected closure.",
    }

    return {
        "schema_version": "cache-kernel-report/1.0",
        "run_key": run_key,
        "seed": seed,
        "scenario_id": scenario_id,
        "scenario_title": bundle.get("scenario_title", scenario_id),
        "sequence": bundle.get("sequence"),
        "input_fingerprint": input_fingerprint,
        "commit": bundle["commit"],
        "impact_closure": impact,
        "cache_key_caliber": KEY_CALIBER,
        "declaration_summary": {
            "declaration_versions": sorted({
                version
                for account in target_accounts.values()
                for version in account["declaration"]["declaration_versions"]
            }),
            "conflicts": [
                conflict
                for account in target_accounts.values()
                for conflict in account["declaration"]["conflicts"]
            ],
        },
        "declaration_audit": declaration_audit,
        "target_decisions": [target_accounts[target_id] for target_id in sorted(target_accounts)],
        "test_selection": selection,
        "degradation_recomputation": degradation_recomputation,
        "account": account_summary,
        "verdict_labels": VERDICT_LABELS,
    }


def adjudicate_file(input_path: str) -> dict[str, Any]:
    from .util import read_json

    return adjudicate_bundle(read_json(input_path))
