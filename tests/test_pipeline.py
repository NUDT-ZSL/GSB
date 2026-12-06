"""端到端与确定性测试（可直接 ``python3 -m pytest tests/ -q`` 运行）。"""

from __future__ import annotations

import csv

import pytest

from soil_pipeline.acceptance import (
    _independent_gp_recompute,
    check_anomaly_scenarios,
    check_cluster_purity,
)
from soil_pipeline.config import load_config, resolve_path
from soil_pipeline.generator import write_dataset
from soil_pipeline.ledger_loader import load_ledger
from soil_pipeline.pipeline import run_pipeline
from soil_pipeline.storage import query_sample

CFG, ROOT = load_config()
LEDGER_DIR = resolve_path(CFG, ROOT, "ledger_dir")
TRUTH_DIR = resolve_path(CFG, ROOT, "truth_dir")


def test_generator_is_byte_deterministic(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    write_dataset(CFG, ROOT, ledger_dir=first / "ledger", truth_dir=first / "truth")
    write_dataset(CFG, ROOT, ledger_dir=second / "ledger", truth_dir=second / "truth")
    for name in ["coordinates.csv", "horizons.csv", "measurements.csv", "adjacency.csv"]:
        assert (first / "ledger" / name).read_bytes() == \
               (second / "ledger" / name).read_bytes()
    assert (first / "truth" / "truth.csv").read_bytes() == \
           (second / "truth" / "truth.csv").read_bytes()


def test_ledger_validation_reports_field_paths():
    result = load_ledger(CFG, LEDGER_DIR)
    assert len(result.samples) == 40
    error_codes = {issue.code for issue in result.errors}
    assert {
        "COORD_OUT_OF_RANGE",
        "EMPTY_HORIZON_DESCRIPTION",
        "ENDPOINT_NOT_REGISTERED",
        "MISSING_ENDPOINT",
        "MISSING_TABLE_ROW",
    } <= error_codes
    for issue in result.issues:
        assert issue.table and issue.source_file and issue.field_path and issue.message


def test_end_to_end_pipeline_satisfies_acceptance_checks(tmp_path):
    out_dir = tmp_path / "output"
    db_path = out_dir / "soil_pipeline.sqlite"
    run_pipeline(CFG, ROOT, output_dir=out_dir, db_path=db_path)

    purity = check_cluster_purity(CFG, ROOT, out_dir, TRUTH_DIR)
    assert purity["passed"], purity["detail"]
    assert purity["metrics"]["purity"] >= CFG["acceptance"]["min_cluster_purity"]

    anomalies = check_anomaly_scenarios(CFG, out_dir)
    assert anomalies["passed"], anomalies["detail"]

    gp_check = _independent_gp_recompute(CFG, out_dir)
    assert gp_check["passed"], gp_check["detail"]

    query_chain = query_sample(db_path, CFG["generator"]["om_decimal_error_sample"])
    assert query_chain["found"]
    assert len(query_chain["gp_predictions"]) == 5
    assert any(a["anomaly_type"] == "spatial_mismatch"
               for a in query_chain["anomalies"])

    query_iso = query_sample(db_path, CFG["generator"]["isolated_sample"])
    assert query_iso["found"]
    assert any(a["anomaly_type"] == "uncertainty_high"
               for a in query_iso["anomalies"])


def test_fixed_seed_rerun_is_identical(tmp_path):
    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    run_pipeline(CFG, ROOT, output_dir=out_a, db_path=out_a / "db.sqlite")
    run_pipeline(CFG, ROOT, output_dir=out_b, db_path=out_b / "db.sqlite")
    assert (out_a / "clustering_results.csv").read_bytes() == \
           (out_b / "clustering_results.csv").read_bytes()
    with (out_a / "gp_predictions.csv").open(encoding="utf-8", newline="") as handle:
        gp_a = list(csv.DictReader(handle))
    with (out_b / "gp_predictions.csv").open(encoding="utf-8", newline="") as handle:
        gp_b = list(csv.DictReader(handle))
    assert gp_a == gp_b


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
