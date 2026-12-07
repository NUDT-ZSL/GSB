from __future__ import annotations

import json
import sqlite3

from rank_workbench.generator import generate_dataset
from rank_workbench.ingest import matched_document_records, prepare_dataset
from rank_workbench.pipeline import run_workbench
from rank_workbench.propensity import estimate_propensities, propensity_report
from rank_workbench.verify import verify_dataset


def test_generation_is_deterministic(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_dataset(first, seed=17, families=2, sessions_per_family=8)
    generate_dataset(second, seed=17, families=2, sessions_per_family=8)
    for name in (
        "documents.jsonl",
        "sessions.jsonl",
        "random_exposures.jsonl",
        "ground_truth.json",
    ):
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_grouping_truth_and_missing_click_are_retained(tmp_path):
    root = tmp_path / "dataset"
    generate_dataset(root, seed=23, families=2, sessions_per_family=12)
    dataset = prepare_dataset(
        root / "sessions.jsonl",
        root / "documents.jsonl",
        root / "random_exposures.jsonl",
    )
    assert len(dataset.families) == 2
    assert all(row.true_relevance is not None for row in dataset.exposures)
    assert all(row.true_propensity is not None for row in dataset.exposures)

    missing = [row for row in dataset.exposures if row.click_missing]
    assert missing
    assert all(row.clicked is None for row in missing)

    matched = matched_document_records(dataset)
    assert all(row["matched_document"] for row in matched)
    assert all(
        row["click_status"] == "missing_click_field"
        for row in matched
        if row["click_missing"]
    )


def test_propensity_uses_only_random_exposures(tmp_path):
    root = tmp_path / "dataset"
    generate_dataset(root, seed=31, families=2, sessions_per_family=16)
    dataset = prepare_dataset(
        root / "sessions.jsonl",
        root / "documents.jsonl",
        root / "random_exposures.jsonl",
    )
    buckets = estimate_propensities(dataset, min_samples=5)
    report = propensity_report(
        buckets, dataset, (2, 5, 10), confidence=0.95, min_samples=5
    )
    assert report["full_log_used_for_estimation"] is False
    assert report["estimation_source"] == "random exposure subset only"
    assert sum(row["random_exposures"] for row in report["buckets"]) == len(
        dataset.random_exposures
    )
    assert sum(
        row["click_observations"] + row["missing_click_records"]
        for row in report["buckets"]
    ) == len(dataset.random_exposures)
    assert len(report["buckets"]) == 4
    assert all("confidence_interval" in row for row in report["buckets"])
    assert all("stability" in row for row in report["buckets"])


def test_run_persists_all_core_tables_and_reloads_exactly(tmp_path):
    root = tmp_path / "dataset"
    run_dir = tmp_path / "run"
    reload_dir = tmp_path / "reload"
    db_path = tmp_path / "workbench.sqlite3"
    generate_dataset(root, seed=20261208)
    result = run_workbench(
        root / "sessions.jsonl",
        root / "documents.jsonl",
        db_path,
        run_dir,
        random_exposures_path=root / "random_exposures.jsonl",
        seed=20261208,
    )

    connection = sqlite3.connect(db_path)
    try:
        tables = {
            name: connection.execute(
                f"SELECT COUNT(*) FROM {name}"
            ).fetchone()[0]
            for name in (
                "propensity_buckets",
                "relevance_scores",
                "score_contributions",
                "rerank_items",
                "evaluation_layers",
                "review_queue",
            )
        }
    finally:
        connection.close()
    assert all(count > 0 for count in tables.values())

    from rank_workbench.db import export_run_artifacts

    export_run_artifacts(db_path, result["run_id"], reload_dir)
    for name in result["summary"]["output_files"]:
        initial_path = run_dir / name
        reloaded_path = reload_dir / name
        if name.endswith(".jsonl"):
            initial = [
                json.loads(line)
                for line in initial_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            reloaded = [
                json.loads(line)
                for line in reloaded_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        else:
            initial = json.loads(initial_path.read_text(encoding="utf-8"))
            reloaded = json.loads(reloaded_path.read_text(encoding="utf-8"))
        assert initial == reloaded, name


def test_generated_acceptance_all_checks_pass(tmp_path):
    root = tmp_path / "dataset"
    generate_dataset(root, seed=20261208)
    result = verify_dataset(
        root,
        tmp_path / "workbench.sqlite3",
        tmp_path / "run",
        seed=20261208,
    )
    assert result["passed"] is True
    checks = result["checks"]
    assert checks["propensity_ci_coverage"]["all_relative_ci_cover_truth"]
    assert checks["propensity_ci_coverage"]["all_absolute_ci_cover_truth"]
    assert checks["stratified_gap_narrowing"]["all_layers_narrowed"]
    assert checks["same_document_swap_convergence"]["passed"]
    assert checks["sqlite_reload_field_equality"]["passed"]
