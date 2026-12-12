from __future__ import annotations

import json
import random

import yaml
import pytest

from placement_kernel.auditor import audit_result, compare_order_runs
from placement_kernel.cli import run_pipeline
from placement_kernel.engine import evaluate_dataset
from placement_kernel.generator import generate_dataset_files, write_update_fixture
from placement_kernel.loader import load_dataset
from placement_kernel.storage import assert_readback_matches, read_result, table_row_counts, write_result
from placement_kernel.utils import parse_cpu_millicores, parse_memory_mib


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    root = tmp_path_factory.mktemp("placement-kernel")
    data_dir = root / "smoke"
    expectations = generate_dataset_files(data_dir, seed=20261212, scale="smoke")
    dataset = load_dataset(data_dir)
    result = evaluate_dataset(dataset)
    audit = audit_result(dataset, result)
    return {"root": root, "data_dir": data_dir, "expectations": expectations, "dataset": dataset, "result": result, "audit": audit}


def test_resource_quantity_parsing():
    assert parse_cpu_millicores("500m") == 500
    assert parse_cpu_millicores("1") == 1000
    assert parse_cpu_millicores(2) == 2000
    assert parse_memory_mib("512Mi") == 512
    assert parse_memory_mib("1Gi") == 1024
    assert parse_memory_mib(1024) == 1024


def test_generated_batch_has_zero_hard_violations_and_valid_attributions(bundle):
    result = bundle["result"]
    audit = bundle["audit"]
    assert audit["ok"] is True
    assert result["counts"]["hard_violations"] == 0
    assert audit["hard_violation_count"] == 0
    assert audit["attribution_audit"]["counterexample_count"] == 0
    assert audit["attribution_audit"]["counterexample_rate"] <= 0.05


def test_story_scenarios_and_categories(bundle):
    result = bundle["result"]
    by_id = {}
    for declaration in result["declarations"]:
        for declaration_id in declaration["declaration_ids"]:
            by_id[declaration_id] = declaration

    new_version = by_id["access-new-v2"]
    new_metric = next(item for item in new_version["topology_metrics"] if item["rule_id"] == "new-zone-hard")
    assert new_version["placed_count"] == 24
    assert new_metric["counts"] == {"az-a": 8, "az-b": 8, "az-c": 8}

    old_version = by_id["access-old-v1"]
    old_metric = next(item for item in old_version["topology_metrics"] if item["rule_id"] == "old-zone-soft")
    assert old_version["placed_count"] == 40
    assert old_metric["actual_max_skew"] == 20
    assert len(old_version["degradations"]) == 30
    assert all(item["topology_domain"] == "old-b" and item["domain_replica_count"] == 30 for item in old_version["degradations"])

    duplicate = by_id["dup-access-submit-a"]
    assert duplicate["source_count"] == 2
    assert len(duplicate["declaration_ids"]) == 2
    assert duplicate["pod_count"] == 12 and duplicate["placed_count"] == 12

    domain_short = by_id["domain-short"]
    assert domain_short["status"] == "hard_unsatisfiable"
    assert domain_short["unplaced_count"] == 8
    domain_attrs = [item for item in result["attributions"] if item["declaration_key"] == domain_short["declaration_key"]]
    assert len(domain_attrs) == 8
    assert all(item["category"] == "TOPOLOGY_DOMAIN_INSUFFICIENT" for item in domain_attrs)

    conflict = by_id["conflict-rules"]
    conflict_attrs = [item for item in result["attributions"] if item["declaration_key"] == conflict["declaration_key"]]
    assert conflict["status"] == "hard_unsatisfiable"
    assert len(conflict_attrs) == 6
    assert all(item["category"] == "HARD_CONSTRAINT_CONFLICT" for item in conflict_attrs)
    assert all(len(set(item["evidence"]["conflict"]["rule_ids"])) >= 2 for item in conflict_attrs)

    taint_attrs = [item for item in result["attributions"] if item["declaration_key"] == by_id["taint-blocked"]["declaration_key"]]
    assert len(taint_attrs) == 4 and all(item["category"] == "TAINT_MISMATCH" for item in taint_attrs)

    starved_attrs = [item for item in result["attributions"] if item["declaration_key"] == by_id["resource-starved"]["declaration_key"]]
    assert len(starved_attrs) == 6 and all(item["category"] == "RESOURCE_INSUFFICIENT" for item in starved_attrs)

    partial = by_id["resource-partial"]
    assert partial["placed_count"] == 2 and partial["unplaced_count"] == 6


def test_pod_and_node_order_are_invariant(bundle):
    base = bundle["result"]

    pod_shuffled = load_dataset(bundle["data_dir"])
    random.Random(11).shuffle(pod_shuffled.pods)
    pod_result = evaluate_dataset(pod_shuffled)
    pod_compare = compare_order_runs(base, pod_result)
    assert pod_compare["ok"] is True
    assert pod_compare["pod_difference_count"] == 0
    assert pod_compare["declaration_difference_count"] == 0

    node_shuffled = load_dataset(bundle["data_dir"])
    random.Random(22).shuffle(node_shuffled.nodes)
    node_result = evaluate_dataset(node_shuffled)
    node_compare = compare_order_runs(base, node_result)
    assert node_compare["ok"] is True
    assert node_compare["pod_difference_count"] == 0
    assert node_compare["declaration_difference_count"] == 0


def test_sqlite_roundtrip_and_record_bound(bundle, tmp_path):
    db_path = tmp_path / "placement.db"
    result = bundle["result"]
    result["metrics"] = {"elapsed_seconds": 0.123, "peak_rss_mib": 45.5}
    counts = write_result(db_path, result)
    assert_readback_matches(db_path, result)
    reread = read_result(db_path)
    assert len(reread["pods"]) == result["counts"]["pods"]
    assert len(reread["declarations"]) == result["counts"]["declarations"]
    assert len(reread["attributions"]) == result["counts"]["attributions"]
    assert reread["metrics"]["elapsed_seconds"] == pytest.approx(0.123, abs=0.001)
    assert reread["metrics"]["peak_rss_mib"] == pytest.approx(45.5, abs=0.002)
    with __import__("placement_kernel.storage", fromlist=["connect"]).connect(db_path) as connection:
        db_counts = table_row_counts(connection)
    assert db_counts == {
        "pod_decisions": result["counts"]["pods"],
        "declaration_results": result["counts"]["declarations"],
        "attributions": result["counts"]["attributions"],
    }
    assert counts["business_record_total"] == result["counts"]["pods"] + result["counts"]["declarations"] + result["counts"]["attributions"]


def test_node_pool_update_replaces_old_conclusions(tmp_path):
    fixture = write_update_fixture(tmp_path / "update-fixture")
    db_path = tmp_path / "update.db"
    base_result, _ = run_pipeline(fixture["base"], db_path, None, write_summary=False)
    assert base_result["counts"]["placed"] == 0
    assert base_result["counts"]["attributions"] == 10

    updated_result, _ = run_pipeline(fixture["updated"], db_path, None, write_summary=False)
    assert updated_result["counts"]["placed"] == 10
    assert updated_result["counts"]["attributions"] == 0
    updated_audit = audit_result(load_dataset(fixture["updated"]), updated_result)
    assert updated_audit["ok"] is True

    reread = read_result(db_path)
    assert len(reread["pods"]) == 10
    assert all(pod["status"] == "placed" for pod in reread["pods"])
    assert reread["attributions"] == []


def test_combined_json_bundle_is_supported(bundle, tmp_path):
    source = bundle["data_dir"]
    node_document = yaml.safe_load((source / "node_pools.yaml").read_text(encoding="utf-8"))
    declarations = yaml.safe_load((source / "workload_declarations.yaml").read_text(encoding="utf-8"))
    pods = json.loads((source / "pod_requests.json").read_text(encoding="utf-8"))
    combined_path = tmp_path / "combined-bundle.json"
    combined_path.write_text(
        json.dumps({
            "nodePools": node_document["nodePools"],
            "declarations": declarations,
            "podRequests": pods,
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    dataset = load_dataset(combined_path)
    result = evaluate_dataset(dataset)
    assert len(dataset.nodes) == bundle["expectations"]["node_count"]
    assert len(dataset.declarations) == bundle["expectations"]["merged_declaration_count"]
    assert len(dataset.pods) == bundle["expectations"]["pod_count"]
    assert result["counts"]["hard_violations"] == 0
    assert audit_result(dataset, result)["ok"] is True
