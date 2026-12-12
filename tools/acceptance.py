#!/usr/bin/env python3
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from placement_kernel.auditor import audit_result, compare_order_runs  # noqa: E402
from placement_kernel.engine import evaluate_dataset  # noqa: E402
from placement_kernel.generator import generate_dataset_files, write_update_fixture  # noqa: E402
from placement_kernel.loader import load_dataset  # noqa: E402
from placement_kernel.storage import assert_readback_matches, read_result, table_row_counts, connect  # noqa: E402


class CheckRunner:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, detail: Any = None) -> bool:
        item = {"name": name, "ok": bool(condition), "detail": detail}
        self.checks.append(item)
        if not condition:
            print(f"FAIL: {name}: {json.dumps(detail, ensure_ascii=False)[:1000]}")
        return bool(condition)

    @property
    def ok(self) -> bool:
        return all(item["ok"] for item in self.checks)


def declaration_by_id(result: dict[str, Any], declaration_id: str) -> dict[str, Any]:
    return next(item for item in result["declarations"] if declaration_id in item.get("declaration_ids", []))


def metric_for(declaration: dict[str, Any], rule_id: str) -> dict[str, Any]:
    return next(item for item in declaration["topology_metrics"] if item["rule_id"] == rule_id)


def attribution_map(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["pod_id"]: item for item in result["attributions"]}


def shuffle_inputs(source: Path, target: Path, seed: int = 20261212) -> None:
    target.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    pods = json.loads((source / "pod_requests.json").read_text(encoding="utf-8"))
    rng.shuffle(pods)
    (target / "pod_requests.json").write_text(json.dumps(pods, ensure_ascii=False, indent=2), encoding="utf-8")

    node_doc = yaml.safe_load((source / "node_pools.yaml").read_text(encoding="utf-8"))
    rng.shuffle(node_doc["nodePools"])
    for pool in node_doc["nodePools"]:
        rng.shuffle(pool.get("nodes", []))
    (target / "node_pools.yaml").write_text(
        yaml.safe_dump(node_doc, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8"
    )
    shutil.copy2(source / "workload_declarations.yaml", target / "workload_declarations.yaml")


def run() -> int:
    runner = CheckRunner()
    report_path = ROOT / "artifacts" / "acceptance-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    workdir = ROOT / ".bench" / "acceptance"
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()

    full_dir = workdir / "full"
    expectations = generate_dataset_files(full_dir, seed=20261212, scale="full")
    runner.check("full-scale-shapes", expectations["node_count"] == 60 and expectations["merged_declaration_count"] == 20 and 300 <= expectations["pod_count"] <= 900, expectations)

    db_path = workdir / "placement.db"
    summary_path = workdir / "summary.json"
    cli_started = time.perf_counter()
    cli = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "run", "--input", str(full_dir), "--db", str(db_path), "--summary", str(summary_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    cli_wall = time.perf_counter() - cli_started
    runner.check("cli-exit-zero", cli.returncode == 0, {"returncode": cli.returncode, "stderr": cli.stderr[-2000:], "stdout": cli.stdout[-1000:]})
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    metrics = summary.get("metrics", {})
    elapsed = float(metrics.get("elapsed_seconds", 999))
    rss_mib = float(metrics.get("peak_rss_mib", 999))
    strict_combo = elapsed <= 90.0 and rss_mib <= 400.0
    relaxed_combo = rss_mib <= 260.0 and elapsed <= 140.0
    runner.check("performance-combo", strict_combo or relaxed_combo, {"elapsed_seconds": elapsed, "peak_rss_mib": rss_mib, "cli_wall_seconds": cli_wall, "strict_combo": strict_combo, "relaxed_combo": relaxed_combo})

    dataset = load_dataset(full_dir)
    result = evaluate_dataset(dataset)
    audit = audit_result(dataset, result)
    runner.check("independent-audit-ok", audit["ok"], {"errors": audit["errors"][:30], "hard": audit["hard_violation_count"], "attr": audit["attribution_audit"]})
    runner.check("hard-zero", result["counts"]["hard_violations"] == 0 and audit["hard_violation_count"] == 0, result["counts"])
    attr_audit = audit["attribution_audit"]
    runner.check("attribution-counterexample-rate", attr_audit["counterexample_rate"] <= 0.05, attr_audit)

    reread = read_result(db_path)
    assert_readback_matches(db_path, result)
    runner.check("sqlite-readback", True, {"pods": len(reread["pods"]), "declarations": len(reread["declarations"]), "attributions": len(reread["attributions"]), "metrics": reread["metrics"]})
    with connect(db_path) as connection:
        db_counts = table_row_counts(connection)
    p_count = len(result["pods"])
    d_count = len(result["declarations"])
    a_count = len(result["attributions"])
    runner.check("sqlite-record-bound", db_counts["pod_decisions"] == p_count and db_counts["declaration_results"] == d_count and db_counts["attributions"] == a_count
                  and db_counts["pod_decisions"] + db_counts["declaration_results"] + db_counts["attributions"] <= p_count + d_count + a_count,
                  {"db_counts": db_counts, "limit": p_count + d_count + a_count})

    new_decl = declaration_by_id(result, "access-new-v2")
    new_metric = metric_for(new_decl, "new-zone-hard")
    runner.check("story-new-hard-balanced", new_decl["placed_count"] == 24 and new_metric["max_skew"] == 1 and new_metric["actual_max_skew"] == 0 and new_metric["counts"] == {"az-a": 8, "az-b": 8, "az-c": 8}, new_metric)

    old_decl = declaration_by_id(result, "access-old-v1")
    old_metric = metric_for(old_decl, "old-zone-soft")
    old_degradations = old_decl["degradations"]
    runner.check("story-old-soft-degradation", old_decl["placed_count"] == 40 and old_metric["actual_max_skew"] == 20 and len(old_degradations) == 30
                  and all(item["topology_domain"] == "old-b" and item["domain_replica_count"] == 30 for item in old_degradations),
                  {"metric": old_metric, "degradation_sample": old_degradations[:3]})

    default_decl = declaration_by_id(result, "default-balance")
    explicit_decl = declaration_by_id(result, "explicit-balance")
    default_rule = default_decl["rules"][0]
    explicit_rule = explicit_decl["rules"][0]
    runner.check("default-fields-match-explicit", default_rule["max_skew"] == explicit_rule["max_skew"] == 1 and default_rule["policy"] == explicit_rule["policy"] == "soft"
                  and metric_for(default_decl, default_rule["rule_id"])["actual_max_skew"] == 0
                  and metric_for(explicit_decl, explicit_rule["rule_id"])["actual_max_skew"] == 0,
                  {"default_rule": default_rule, "explicit_rule": explicit_rule})

    dup_decl = declaration_by_id(result, "dup-access-submit-a")
    runner.check("duplicate-version-merge", dup_decl["source_count"] == 2 and len(dup_decl["declaration_ids"]) == 2 and dup_decl["pod_count"] == 12
                 and dup_decl["placed_count"] == 12 and len(result["declarations"]) == 20, dup_decl)

    domain_decl = declaration_by_id(result, "domain-short")
    domain_attrs = [item for item in result["attributions"] if item["declaration_key"] == domain_decl["declaration_key"]]
    runner.check("domain-short-all-unplaceable", domain_decl["status"] == "hard_unsatisfiable" and domain_decl["unplaced_count"] == 8
                 and len(domain_attrs) == 8 and all(item["category"] == "TOPOLOGY_DOMAIN_INSUFFICIENT" for item in domain_attrs)
                 and domain_decl["conflicts"][0]["details"][0]["available_domain_count"] == 2, domain_decl["conflicts"])

    conflict_decl = declaration_by_id(result, "conflict-rules")
    conflict_attrs = [item for item in result["attributions"] if item["declaration_key"] == conflict_decl["declaration_key"]]
    conflict_rule_ok = all(len(set((item.get("evidence", {}).get("conflict") or {}).get("rule_ids", []))) >= 2 for item in conflict_attrs)
    runner.check("hard-conflict-evidence", conflict_decl["status"] == "hard_unsatisfiable" and len(conflict_attrs) == 6
                 and all(item["category"] == "HARD_CONSTRAINT_CONFLICT" for item in conflict_attrs) and conflict_rule_ok,
                 {"categories": [item["category"] for item in conflict_attrs], "rule_ids": [item["evidence"]["conflict"]["rule_ids"] for item in conflict_attrs]})

    taint_decl = declaration_by_id(result, "taint-blocked")
    taint_attrs = [item for item in result["attributions"] if item["declaration_key"] == taint_decl["declaration_key"]]
    runner.check("taint-attribution", len(taint_attrs) == 4 and all(item["category"] == "TAINT_MISMATCH" for item in taint_attrs), taint_attrs)

    starved_decl = declaration_by_id(result, "resource-starved")
    starved_attrs = [item for item in result["attributions"] if item["declaration_key"] == starved_decl["declaration_key"]]
    runner.check("resource-starved-attribution", len(starved_attrs) == 6 and all(item["category"] == "RESOURCE_INSUFFICIENT" for item in starved_attrs), starved_attrs)

    partial_decl = declaration_by_id(result, "resource-partial")
    partial_attrs = [item for item in result["attributions"] if item["declaration_key"] == partial_decl["declaration_key"]]
    runner.check("resource-partial-placement", partial_decl["placed_count"] == 2 and partial_decl["unplaced_count"] == 6
                 and len(partial_attrs) == 6 and all(item["category"] == "RESOURCE_INSUFFICIENT" for item in partial_attrs), partial_decl)

    shuffled_dir = workdir / "shuffled"
    shuffle_inputs(full_dir, shuffled_dir, seed=987654)
    shuffled_dataset = load_dataset(shuffled_dir)
    shuffled_result = evaluate_dataset(shuffled_dataset)
    order_compare = compare_order_runs(result, shuffled_result)
    runner.check("file-order-invariance", order_compare["ok"] and order_compare["pod_difference_count"] == 0
                  and order_compare["declaration_difference_count"] == 0, order_compare)

    pod_shuffle_dataset = load_dataset(full_dir)
    random.Random(2468).shuffle(pod_shuffle_dataset.pods)
    pod_shuffle_result = evaluate_dataset(pod_shuffle_dataset)
    pod_order_compare = compare_order_runs(result, pod_shuffle_result)
    runner.check("pod-list-order-invariance", pod_order_compare["ok"] and pod_order_compare["pod_difference_count"] == 0, pod_order_compare)

    expanded_dataset = load_dataset(full_dir)
    expanded_dataset.nodes.extend([
        {
            "node_id": "domain-short-c-1",
            "pool_id": "domain-short-pool",
            "labels": {
                "topology.kubernetes.io/zone": "ds-c",
                "zone": "ds-c",
                "node-pool": "domain-short-pool",
                "pool": "domain-short-pool",
            },
            "taints": [],
            "capacity": {"cpu_milli": 8000, "memory_mib": 16384},
            "used": {"cpu_milli": 0, "memory_mib": 0},
            "free": {"cpu_milli": 8000, "memory_mib": 16384},
            "ready": True,
            "unschedulable": False,
        },
        {
            "node_id": "domain-short-c-2",
            "pool_id": "domain-short-pool",
            "labels": {
                "topology.kubernetes.io/zone": "ds-c",
                "zone": "ds-c",
                "node-pool": "domain-short-pool",
                "pool": "domain-short-pool",
            },
            "taints": [],
            "capacity": {"cpu_milli": 8000, "memory_mib": 16384},
            "used": {"cpu_milli": 0, "memory_mib": 0},
            "free": {"cpu_milli": 8000, "memory_mib": 16384},
            "ready": True,
            "unschedulable": False,
        },
    ])
    expanded_result = evaluate_dataset(expanded_dataset)
    expanded_audit = audit_result(expanded_dataset, expanded_result)
    expanded_domain = declaration_by_id(expanded_result, "domain-short")
    expanded_metric = metric_for(expanded_domain, "domain-need-three")
    runner.check(
        "domain-expansion-resolves",
        expanded_audit["ok"] and expanded_domain["status"] == "fully_placed" and expanded_domain["placed_count"] == 8
        and expanded_metric["domain_count"] == 3 and expanded_metric["actual_max_skew"] <= 1
        and expanded_result["counts"]["attributions"] == a_count - 8,
        {"audit_errors": expanded_audit["errors"][:10], "domain": expanded_metric, "counts": expanded_result["counts"]},
    )

    update_fixture = write_update_fixture(workdir / "update-fixture", seed=20261212)
    update_db = workdir / "update.db"
    from placement_kernel.cli import run_pipeline

    base_update, _ = run_pipeline(update_fixture["base"], update_db, None, write_summary=False)
    base_update_audit = audit_result(load_dataset(update_fixture["base"]), base_update)
    runner.check("update-base-blocked", base_update["counts"]["placed"] == 0 and base_update["counts"]["attributions"] == 10
                  and base_update_audit["attribution_audit"]["counterexample_count"] == 0, base_update["counts"])

    updated_dataset = load_dataset(update_fixture["updated"])
    updated_update, _ = run_pipeline(update_fixture["updated"], update_db, None, write_summary=False)
    updated_audit = audit_result(updated_dataset, updated_update)
    updated_db_read = read_result(update_db)
    stale_categories = [item for item in updated_db_read["attributions"] if item["pod_id"].startswith("update-")]
    runner.check("update-rerun-refreshes", updated_update["counts"]["placed"] == 10 and updated_update["counts"]["attributions"] == 0
                  and updated_audit["ok"] and not stale_categories and len(updated_db_read["pods"]) == 10
                  and all(pod["status"] == "placed" for pod in updated_db_read["pods"]),
                  {"counts": updated_update["counts"], "audit_errors": updated_audit["errors"][:10], "stale": stale_categories})

    report = {
        "ok": runner.ok,
        "elapsed_wall_seconds": round(time.perf_counter() - started, 3),
        "full_cli": {"wall_seconds": round(cli_wall, 3), "metrics": metrics},
        "counts": result["counts"],
        "audit": audit,
        "order_compare": order_compare,
        "pod_order_compare": pod_order_compare,
        "domain_expansion": {"ok": expanded_audit["ok"], "counts": expanded_result["counts"], "metric": expanded_metric},
        "update": {"base_counts": base_update["counts"], "updated_counts": updated_update["counts"]},
        "checks": runner.checks,
        "workdir": str(workdir),
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"ok": runner.ok, "report": str(report_path), "checks": len(runner.checks), "failed": [c["name"] for c in runner.checks if not c["ok"]]}, ensure_ascii=False, indent=2))
    return 0 if runner.ok else 1


if __name__ == "__main__":
    raise SystemExit(run())
