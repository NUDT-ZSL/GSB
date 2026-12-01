"""Acceptance checks for the task's 验收 criteria.

Runnable as ``python -m skillrec.acceptance``; also imported by
``tests/test_acceptance.py``.  Every check returns a structured result and the
full run writes ``artifacts/acceptance_report.json`` as evidence.
"""

from __future__ import annotations

import copy
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from .generator import generate_graph
from .graph_io import load_graph
from .pipeline import compare_bundles, merge_bundles, run_pipeline
from .schema import normalize_config
from .validate import validate_graph

REPO_ROOT = Path(__file__).resolve().parent.parent
HAND_GRAPH_PATH = REPO_ROOT / "tests" / "fixtures" / "hand_graph.json"
REPORT_PATH = REPO_ROOT / "artifacts" / "acceptance_report.json"

CHANNELS = ["job_skill", "skill_skill", "resume_skill"]


def cfg(budget: int, downweight: float = 1.0) -> dict[str, Any]:
    return normalize_config(
        {
            "sampling": {"budget": budget, "downweight": downweight, "channels": CHANNELS},
            "ranking": {"norm_eps": 1e-12, "contrib_tol": 1e-8},
        }
    )


def _check(name: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        details = fn()
        return {"name": name, "ok": True, "details": details}
    except AssertionError as exc:
        return {"name": name, "ok": False, "error": f"AssertionError: {exc}"}
    except Exception as exc:  # noqa: BLE001 - report any failure as a check result
        return {"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _approx(actual: float, expected: float, tol: float = 1e-12) -> bool:
    return abs(actual - expected) <= tol * max(1.0, abs(expected), abs(actual))


def _hand_graph() -> dict[str, Any]:
    return load_graph(str(HAND_GRAPH_PATH))


def check_hand_graph_valid() -> dict[str, Any]:
    report = validate_graph(_hand_graph())
    assert report.ok, report.errors
    return {"nodes": report.stats["nodes"], "edges": report.stats["edges"], "warnings": report.warnings}


def check_hand_exact_accounting() -> dict[str, Any]:
    """Hand-derived oracle for target j1 / budget 6 / candidates j2,j3,j4."""
    graph = _hand_graph()
    bundle = run_pipeline(graph, cfg(6), target_ids=["j1"], candidate_ids=["j2", "j3", "j4"])
    target = bundle["results"]["j1"]
    sampling = target["sampling"]

    actual_pairs = [(item["edge_id"], item["neighbor_id"]) for item in sampling["neighbors"]]
    expected_pairs = [("e0", "s1"), ("e1", "s2"), ("e8", "s4"), ("e9", "s3"), ("e5", "r1"), ("e6", "r2")]
    assert actual_pairs == expected_pairs, f"neighbour set mismatch: {actual_pairs}"

    weight_by_edge = {item["edge_id"]: item["sample_weight"] for item in sampling["neighbors"]}
    expected_weights = {"e0": 1.0 / 3.0, "e1": 0.5, "e8": 1.0, "e9": 1.0 / 3.0, "e5": 1.0, "e6": 1.0}
    for edge_id, expected_weight in expected_weights.items():
        assert _approx(weight_by_edge[edge_id], expected_weight, 1e-12), (edge_id, weight_by_edge[edge_id])

    preference = target["preference"]
    assert _approx(preference["vector"][0], 7 / 5)
    assert _approx(preference["vector"][1], 9 / 4)
    assert _approx(preference["vector"][2], 3 / 2)
    assert _approx(preference["norm"], math.sqrt(3709) / 20, 1e-12)
    assert preference["degraded"] is False

    ranking_ids = [entry["candidate_id"] for entry in target["ranking"]]
    assert ranking_ids == ["j2", "j4", "j3"], ranking_ids
    scores = {entry["candidate_id"]: entry["score"] for entry in target["ranking"]}
    oracle_j2 = 103 / math.sqrt(11127)
    oracle_j3 = 58 / math.sqrt(7418)
    assert _approx(scores["j2"], oracle_j2, 1e-12), scores["j2"]
    assert _approx(scores["j4"], oracle_j2, 1e-12), scores["j4"]
    assert scores["j2"] == scores["j4"], "identical feature vectors must yield bit-identical tied scores"
    assert target["ranking"][0]["tied"] and target["ranking"][1]["tied"]
    assert target["ranking"][0]["tie_group"] == ["j2", "j4"]
    assert _approx(scores["j3"], oracle_j3, 1e-12), scores["j3"]

    contributions = {block["candidate_id"]: block for block in target["contributions"]["candidates"]}
    expected_contrib_j2 = {
        "e0": 16 / math.sqrt(11127),
        "e1": 12 / math.sqrt(11127),
        "e8": 45 / math.sqrt(11127),
        "e9": 0.0,
        "e5": 20 / math.sqrt(11127),
        "e6": 10 / math.sqrt(11127),
    }
    expected_contrib_j3 = {
        "e0": 16 / math.sqrt(7418),
        "e1": 12 / math.sqrt(7418),
        "e8": 0.0,
        "e9": 0.0,
        "e5": 20 / math.sqrt(7418),
        "e6": 10 / math.sqrt(7418),
    }
    for candidate_id, expected_map, oracle_score in (
        ("j2", expected_contrib_j2, oracle_j2),
        ("j3", expected_contrib_j3, oracle_j3),
    ):
        block = contributions[candidate_id]
        assert block["explainable"] is True, block
        assert _approx(block["contribution_sum"], block["score"], 1e-12)
        assert _approx(block["score"], oracle_score, 1e-12)
        records_by_edge = {record["edge_id"]: record for record in block["neighbor_contributions"]}
        assert set(records_by_edge) == set(expected_map)
        for edge_id, expected_value in expected_map.items():
            record = records_by_edge[edge_id]
            assert _approx(record["contribution"], expected_value, 1e-12), (candidate_id, edge_id, record["contribution"])
            assert record["edge_type"] in CHANNELS
            assert record["bucket"].startswith("pow2_")
            assert record["sample_weight"] > 0
            assert "degree" in record and "bucket_index" in record
    return {
        "neighbour_pairs": actual_pairs,
        "preference": preference["vector"],
        "scores": scores,
        "j2_contribution_sum": contributions["j2"]["contribution_sum"],
    }


def check_overbudget_quota_downweighting() -> dict[str, Any]:
    """Budget 2 on j2: exact quota outcome must exclude the hot b2 direct skills."""
    graph = _hand_graph()
    bundle = run_pipeline(graph, cfg(2), target_ids=["j2"], candidate_ids=["j1", "j2", "j3", "j4"])
    sampling = bundle["results"]["j2"]["sampling"]
    pairs = [(item["edge_id"], item["neighbor_id"]) for item in sampling["neighbors"]]
    assert pairs == [("e8", "s4"), ("e5", "r1")], pairs

    quota_by_bucket = {row["bucket_index"]: row["quota"] for row in sampling["bucket_summary"]}
    assert quota_by_bucket == {0: 1, 1: 1, 2: 0}, quota_by_bucket
    selected_edges = {edge_id for edge_id, _ in pairs}
    assert {"e2", "e3"}.isdisjoint(selected_edges), "hot high-bucket direct skills must not monopolize slots"

    codes = {marker["code"] for marker in sampling["markers"]}
    assert "BUDGET_BELOW_MAX_DEGREE_SCALE" in codes
    type_missing = [m for m in sampling["markers"] if m["code"] == "TYPE_MISSING_AFTER_SAMPLING"]
    assert any(m["edge_type"] == "job_skill" and m["selected_count"] == 0 for m in type_missing), type_missing
    return {"selected": pairs, "quotas": quota_by_bucket, "markers": sorted(codes)}


def check_coverage_and_degradation_markers() -> dict[str, Any]:
    graph = _hand_graph()
    targets = ["j0", "jz", "j1", "j2"]
    candidates = ["j0", "j1", "j2", "j3", "j4", "jz"]
    bundle = run_pipeline(graph, cfg(10), target_ids=targets, candidate_ids=candidates)
    results = bundle["results"]

    def codes(target_id: str) -> set[str]:
        return {marker["code"] for marker in results[target_id]["markers"]}

    assert "EMPTY_NEIGHBORHOOD" in codes("j0")
    assert "PREFERENCE_DEGRADED" in codes("j0")
    assert "PREFERENCE_DEGRADED" in codes("jz")
    jz_shortfall = [m for m in results["jz"]["markers"] if m["code"] == "BUDGET_SHORTFALL"]
    assert len(jz_shortfall) == 1 and jz_shortfall[0]["gap"] == 8
    jz_type_missing = [m for m in results["jz"]["markers"] if m["code"] == "TYPE_MISSING_AFTER_SAMPLING"]
    assert len(jz_type_missing) == 1 and jz_type_missing[0]["edge_type"] == "resume_skill"
    assert any(m["code"] == "BUDGET_SHORTFALL" and m["gap"] == 4 for m in results["j1"]["markers"])
    assert any(m["code"] == "BUDGET_SHORTFALL" and m["gap"] == 3 for m in results["j2"]["markers"])

    expected_counts = {
        "BUDGET_SHORTFALL": 3,
        "EMPTY_NEIGHBORHOOD": 1,
        "PREFERENCE_DEGRADED": 2,
        "TYPE_MISSING_AFTER_SAMPLING": 4,
    }
    assert bundle["coverage"]["marker_counts"] == expected_counts, bundle["coverage"]["marker_counts"]
    gaps = {(item["target_id"], item["gap"], item["reason"]) for item in bundle["coverage"]["gap_targets"]}
    assert ("j0", 10, "empty_neighborhood") in gaps
    assert ("jz", 8, "pool_size_below_budget") in gaps

    for target_id in targets:
        for block in results[target_id]["contributions"]["candidates"]:
            assert block["explainable"] is True, (target_id, block["candidate_id"], block["contribution_abs_error"])
            assert _approx(block["contribution_sum"], block["score"], 1e-10)

    j0_ranking = results["j0"]["ranking"]
    assert [entry["candidate_id"] for entry in j0_ranking] == candidates
    assert all(entry["score"] == 0.0 and entry["preference_degraded"] for entry in j0_ranking)
    jz_blocks = results["jz"]["contributions"]["candidates"]
    assert all(record["contribution"] == 0.0 and record["status"] == "zero_due_to_degraded_norm"
               for block in jz_blocks for record in block["neighbor_contributions"])
    return {"marker_counts": bundle["coverage"]["marker_counts"], "gap_targets": bundle["coverage"]["gap_targets"]}


def check_determinism_and_shards() -> dict[str, Any]:
    graph = _hand_graph()
    config = cfg(10)
    targets = ["j0", "jz", "j1", "j2"]
    candidates = ["j0", "j1", "j2", "j3", "j4", "jz"]
    full_a = run_pipeline(graph, config, target_ids=targets, candidate_ids=candidates)
    full_b = run_pipeline(graph, config, target_ids=targets, candidate_ids=candidates)
    assert full_a["results"] == full_b["results"], "repeated in-process runs differ"

    for shard_count in (2, 4):
        shards = [
            run_pipeline(graph, config, target_ids=targets, candidate_ids=candidates,
                          shard=(index, shard_count))
            for index in range(shard_count)
        ]
        merged = merge_bundles(shards)
        assert merged["target_ids"] == targets, (shard_count, merged["target_ids"])
        assert merged["results"] == full_a["results"], f"shard count {shard_count} merge differs"
        assert merged["coverage"] == full_a["coverage"], f"shard count {shard_count} coverage differs"
    return {"repeat_equal": True, "shard_merge_equal": [2, 4]}


def _mutated_graphs() -> dict[str, dict[str, Any]]:
    base = _hand_graph()

    dangling = copy.deepcopy(base)
    dangling["adjacency"]["j1"].append("e999")

    missing_node = copy.deepcopy(base)
    missing_node["edges"][0]["target"] = "skill:ghost"

    duplicate = copy.deepcopy(base)
    duplicate["edges"].append({"id": "e11", "type": "job_skill", "source": "j1", "target": "s1", "weight": 1.0})
    duplicate["adjacency"]["j1"].append("e11")
    duplicate["adjacency"]["s1"].append("e11")
    duplicate["degree_decl"]["j1"] += 1
    duplicate["degree_decl"]["s1"] += 1

    degree = copy.deepcopy(base)
    degree["degree_decl"]["j1"] = 99
    return {"dangling": dangling, "missing_node": missing_node, "duplicate": duplicate, "degree": degree}


def check_invalid_graph_errors_and_exit_codes() -> dict[str, Any]:
    expected_codes = {
        "dangling": "E_DANGLING_ADJACENCY_EDGE",
        "missing_node": "E_DANGLING_EDGE_ENDPOINT",
        "duplicate": "E_DUPLICATE_EDGE",
        "degree": "E_DEGREE_MISMATCH",
    }
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
    with tempfile.TemporaryDirectory(prefix="skillrec-bad-") as tmp:
        for name, graph in _mutated_graphs().items():
            report = validate_graph(graph)
            assert not report.ok, name
            codes = {error["code"] for error in report.errors}
            assert expected_codes[name] in codes, (name, codes)
            target_error = next(error for error in report.errors if error["code"] == expected_codes[name])
            assert target_error.get("node_id") or target_error.get("edge_id") or target_error.get("edge_ids"), target_error

            path = Path(tmp) / f"{name}.json"
            path.write_text(json.dumps(graph), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "skillrec.cli", "validate", "--graph", str(path)],
                capture_output=True, text=True, cwd=str(REPO_ROOT), env=env,
            )
            assert proc.returncode == 2, (name, proc.returncode, proc.stderr)
            assert expected_codes[name] in proc.stderr, (name, proc.stderr)
    return {"mutations": list(expected_codes), "cli_exit_codes": {name: 2 for name in expected_codes}}


def check_generated_graph_integration() -> dict[str, Any]:
    graph = generate_graph(seed=20261202)
    report = validate_graph(graph)
    assert report.ok, report.errors[:5]
    assert max(int(degree) for degree in graph["degree_decl"].values()) >= 30
    assert any(degree == 1 for degree in graph["degree_decl"].values())

    config = normalize_config(None)
    full = run_pipeline(graph, config)
    coverage_codes = full["coverage"]["marker_counts"]
    assert coverage_codes.get("EMPTY_NEIGHBORHOOD", 0) >= 1
    assert coverage_codes.get("PREFERENCE_DEGRADED", 0) >= 2
    assert coverage_codes.get("BUDGET_SHORTFALL", 0) >= 3
    for target_result in full["results"].values():
        for block in target_result["contributions"]["candidates"]:
            assert block["explainable"] is True, block

    again = run_pipeline(graph, config)
    assert full["results"] == again["results"]

    shards = [run_pipeline(graph, config, shard=(index, 3)) for index in range(3)]
    merged = merge_bundles(shards)
    assert merged["results"] == full["results"]
    assert merged["coverage"] == full["coverage"]
    return {
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "max_degree": max(graph["degree_decl"].values()),
        "targets": full["manifest"]["targets"],
        "marker_counts": coverage_codes,
        "contribution_records": full["manifest"]["contribution_records"],
    }


def check_cli_repeat_and_shard_e2e() -> dict[str, Any]:
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
    with tempfile.TemporaryDirectory(prefix="skillrec-cli-") as tmp_name:
        tmp = Path(tmp_name)
        config_path = tmp / "config.json"
        config_path.write_text(json.dumps(cfg(10)), encoding="utf-8")
        targets = "j0,jz,j1,j2"
        candidates = "j0,j1,j2,j3,j4,jz"
        common = [
            sys.executable, "-m", "skillrec.cli", "run",
            "--graph", str(HAND_GRAPH_PATH), "--config", str(config_path),
            "--targets", targets, "--candidates", candidates,
        ]
        full_dir = tmp / "full"
        repeat_dir = tmp / "repeat"
        for out_dir in (full_dir, repeat_dir):
            proc = subprocess.run(common + ["--out", str(out_dir)], capture_output=True, text=True,
                                  cwd=str(REPO_ROOT), env=env)
            assert proc.returncode == 0, proc.stderr
        assert (full_dir / "result_bundle.json").read_bytes() == (repeat_dir / "result_bundle.json").read_bytes()

        shard_dirs = []
        for index in range(2):
            shard_dir = tmp / f"shard{index}"
            proc = subprocess.run(
                common + ["--out", str(shard_dir), "--shard-index", str(index), "--shard-count", "2"],
                capture_output=True, text=True, cwd=str(REPO_ROOT), env=env,
            )
            assert proc.returncode == 0, proc.stderr
            shard_dirs.append(shard_dir)
        merged_dir = tmp / "merged"
        proc = subprocess.run(
            [sys.executable, "-m", "skillrec.cli", "merge",
             "--inputs", *[str(path) for path in shard_dirs], "--out", str(merged_dir)],
            capture_output=True, text=True, cwd=str(REPO_ROOT), env=env,
        )
        assert proc.returncode == 0, proc.stderr
        diffs = compare_bundles(str(full_dir / "result_bundle.json"), str(merged_dir / "result_bundle.json"))
        assert not diffs, diffs
        proc = subprocess.run(
            [sys.executable, "-m", "skillrec.cli", "compare",
             "--a", str(full_dir / "result_bundle.json"), "--b", str(repeat_dir / "result_bundle.json")],
            capture_output=True, text=True, cwd=str(REPO_ROOT), env=env,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
    return {"repeat_byte_identical": True, "cli_shard_merge_consistent": True}


ALL_CHECKS: list[tuple[str, Callable[[], dict[str, Any]]]] = [
    ("hand_graph_validates", check_hand_graph_valid),
    ("hand_exact_neighbors_ranking_contributions", check_hand_exact_accounting),
    ("overbudget_quota_downweighting", check_overbudget_quota_downweighting),
    ("coverage_and_degradation_markers", check_coverage_and_degradation_markers),
    ("determinism_repeat_and_shard_merge", check_determinism_and_shards),
    ("invalid_graph_error_objects_and_exit_code", check_invalid_graph_errors_and_exit_codes),
    ("generated_graph_integration", check_generated_graph_integration),
    ("cli_repeat_and_shard_e2e", check_cli_repeat_and_shard_e2e),
]


def run_all(write_report: bool = True, report_path: Path | str = REPORT_PATH) -> dict[str, Any]:
    results = [_check(name, fn) for name, fn in ALL_CHECKS]
    report = {
        "task": "skill-adjacent job recommendation acceptance",
        "repo_root": str(REPO_ROOT),
        "checks_total": len(results),
        "checks_passed": sum(1 for result in results if result["ok"]),
        "all_passed": all(result["ok"] for result in results),
        "checks": results,
    }
    if write_report:
        report_path = Path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                               encoding="utf-8")
    return report


def main() -> int:
    report = run_all(write_report=True)
    for result in report["checks"]:
        status = "PASS" if result["ok"] else "FAIL"
        print(f"[{status}] {result['name']}")
        if not result["ok"]:
            print(f"       {result.get('error')}")
    print(f"\n{report['checks_passed']}/{report['checks_total']} checks passed; "
          f"report -> {REPORT_PATH}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
