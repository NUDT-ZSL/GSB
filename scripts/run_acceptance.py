#!/usr/bin/env python3
"""Run the reproducible acceptance suite and write a machine-readable report."""

from __future__ import annotations

import argparse
import json
import resource
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from groundwater_audit.archive import conclusion_digest
from groundwater_audit.cli import _configure_logging
from groundwater_audit.io import load_ledger
from groundwater_audit.kernel import _decision, estimate_ledger
from groundwater_audit.validation import validate_estimate
from groundwater_audit.archive import archive_result

def _complete_run(path: Path, archive_dir: Path, simulations: int, seed: int) -> tuple[dict, object]:
    ledger = load_ledger(path)
    result = estimate_ledger(
        ledger,
        input_path=path,
        validation_simulations=simulations,
        validation_seed=seed,
    )
    result.pop("_ledger", None)
    validate_estimate(result, ledger, simulations=simulations, seed=seed)
    result["recommendation"] = _decision(
        result["validation"],
        result["drift"]["any_detected"],
        result["attribution"],
        result["overall"],
        result["strata"],
    )
    result["conclusion_digest"] = conclusion_digest(result)
    result["archive"] = archive_result(result, archive_dir)
    return result, ledger


def _drift_check(result: dict, ledger, truth: dict) -> dict:
    quarter_order = ledger.quarter_order
    failures = []
    checked = []
    changes = truth.get("strata")
    if not isinstance(changes, dict):
        changes = {
            key: value
            for key, value in truth.items()
            if isinstance(value, dict) and "true_change_quarter" in value
        }
    for stratum, info in changes.items():
        true_change = info.get("true_change_quarter")
        if not true_change:
            continue
        row = next(
            (item for item in result["strata"] if item["stratum"] == stratum),
            None,
        )
        drift = row.get("drift", {}) if row else {}
        if not drift.get("detected"):
            failures.append(
                {"stratum": stratum, "reason": "change_not_detected", "true": true_change}
            )
            continue
        true_index = quarter_order.index(true_change)
        start = drift.get("interval_start")
        end = drift.get("interval_end")
        start_error = abs(int(start) - true_index) if start is not None else None
        end_error = abs(int(end) - true_index) if end is not None else None
        passed = (
            start_error is not None
            and end_error is not None
            and start_error <= 1
            and end_error <= 1
        )
        checked.append(
            {
                "stratum": stratum,
                "true_change_quarter": true_change,
                "reported_start": drift.get("start_quarter"),
                "reported_end": drift.get("end_quarter"),
                "start_error_quarters": start_error,
                "end_error_quarters": end_error,
                "pass": passed,
            }
        )
        if not passed:
            failures.append(
                {
                    "stratum": stratum,
                    "reason": "endpoint_outside_one_quarter",
                    "true": true_change,
                    "reported": [drift.get("start_quarter"), drift.get("end_quarter")],
                }
            )
    false_positive = result["drift"].get("false_positive_check", {})
    return {
        "checked_changed_layers": checked,
        "failures": failures,
        "false_positive_check": false_positive,
        "pass": bool(
            not failures and false_positive.get("pass", False)
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(ROOT / "data" / "layered_ledger.csv.gz"))
    parser.add_argument("--truth", default=str(ROOT / "data" / "fixture_truth.json"))
    parser.add_argument("--edge-input", default=str(ROOT / "data" / "edge_cases.csv.gz"))
    parser.add_argument("--report", default=str(ROOT / "artifacts" / "acceptance_report.json"))
    parser.add_argument("--simulations", type=int, default=6000)
    parser.add_argument("--seed", type=int, default=20261209)
    args = parser.parse_args()

    _configure_logging(None)
    started = time.perf_counter()
    single_run_seconds: float | None = None
    with tempfile.TemporaryDirectory() as temporary:
        archive_dir = Path(temporary) / "archive"
        result, ledger = _complete_run(
            Path(args.input), archive_dir, args.simulations, args.seed
        )
        single_run_seconds = time.perf_counter() - started
        first_archive = dict(result["archive"])
        repeated, _ = _complete_run(
            Path(args.input), archive_dir, args.simulations, args.seed
        )
        repeat_archive = dict(repeated["archive"])

    elapsed = time.perf_counter() - started
    peak_rss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    peak_rss_mib = peak_rss_kb / 1024.0
    truth = json.loads(Path(args.truth).read_text(encoding="utf-8"))

    validation = result["validation"]
    per_stratum = validation["per_stratum"]
    overall_validation = validation["overall"]
    point_bias_pass = bool(
        validation.get("all_gates_pass")
        and abs(overall_validation.get("design_bias_pp", 999.0)) <= 0.30
        and all(abs(item.get("design_bias_pp", 999.0)) <= 0.30 for item in per_stratum)
    )
    coverage_pass = bool(
        all(item.get("coverage_gate", False) for item in per_stratum)
        and overall_validation.get("coverage_gate", False)
    )
    width_pass = bool(
        all(item.get("width_gate", False) for item in per_stratum)
        and overall_validation.get("width_gate", False)
    )
    extreme_pass = True
    for item in per_stratum:
        if item.get("extreme_layer"):
            extreme_pass = (
                extreme_pass
                and item.get("coverage_95", 0.0) >= 0.85
                and item.get("average_width", 0.0) > 0.0
                and item.get("width_ratio_to_true_proportion", 999.0) <= 2.5
            )

    drift = _drift_check(result, ledger, truth)
    edge_started = time.perf_counter()
    with tempfile.TemporaryDirectory() as temporary:
        edge_result, _ = _complete_run(
            Path(args.edge_input),
            Path(temporary) / "edge_archive",
            max(1000, args.simulations // 2),
            args.seed,
        )
    edge_seconds = time.perf_counter() - edge_started
    edge_pass = bool(edge_result["validation"].get("all_gates_pass"))
    edge_non_degenerate = all(
        row["interval_95"]["width"] > 0.0
        and not (
            row["interval_95"]["low"] == 0.0
            and row["interval_95"]["width"] == 0.0
        )
        for row in edge_result["strata"]
    )

    repeat_consistent = bool(
        first_archive.get("prior_run_found") is False
        and repeat_archive.get("prior_run_found") is True
        and repeat_archive.get("conclusion_consistent_with_prior") is True
        and conclusion_digest(result) == conclusion_digest(repeated)
    )
    performance_pass = (
        single_run_seconds is not None
        and single_run_seconds <= 20.0
        and peak_rss_mib <= 512.0
    )

    conditions = {
        "point_bias_within_0_3pp": point_bias_pass,
        "coverage_92_to_98_or_extreme_floor": coverage_pass,
        "width_ratio_within_2_5": width_pass,
        "extreme_layer_non_degenerate": bool(extreme_pass and edge_non_degenerate),
        "drift_endpoints_and_false_positives": drift["pass"],
        "runtime_within_20s": bool(
            single_run_seconds is not None and single_run_seconds <= 20.0
        ),
        "peak_rss_within_512mib": peak_rss_mib <= 512.0,
        "edge_case_round_stable_and_valid": bool(edge_pass and edge_non_degenerate),
        "archive_repeat_consistency": repeat_consistent,
    }
    report = {
        "acceptance": "PASS" if all(conditions.values()) else "FAIL",
        "conditions": conditions,
        "overall": result["overall"],
        "validation": validation,
        "drift": drift,
        "attribution": result["attribution"],
        "recommendation": result["recommendation"],
        "performance": {
            "single_full_run_wall_seconds": round(single_run_seconds or 0.0, 6),
            "acceptance_suite_wall_seconds": round(elapsed, 6),
            "peak_rss_kb": peak_rss_kb,
            "peak_rss_mib": round(peak_rss_mib, 4),
            "limits": {"wall_seconds": 20.0, "peak_rss_mib": 512.0},
            "edge_run_wall_seconds": round(edge_seconds, 6),
        },
        "archive": {
            "first_run": first_archive,
            "repeat_run": repeat_archive,
            "repeat_conclusion_digest_match": conclusion_digest(result)
            == conclusion_digest(repeated),
        },
        "edge_cases": {
            "validation": edge_result["validation"],
            "strata": [
                {
                    "stratum": row["stratum"],
                    "point_estimate": row["point_estimate"],
                    "interval_95": row["interval_95"],
                    "evidence_categories": row["evidence_categories"],
                }
                for row in edge_result["strata"]
            ],
        },
        "conclusion_digest": conclusion_digest(result),
    }
    destination = Path(args.report)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps({"acceptance": report["acceptance"], "conditions": conditions}, indent=2))
    return 0 if report["acceptance"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
