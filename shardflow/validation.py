from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .solver import (
    COMPLETION_MIN,
    PEAK_COMPLETION_MIN,
    PEAK_WAIT_P95_MAX,
    WAIT_MAX_MAX,
    WAIT_P95_MAX,
)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def validate_outputs(out_dir: Path) -> dict[str, Any]:
    out_dir = Path(out_dir)
    result = _read_json(out_dir / "result.json")
    plan_record = _read_json(out_dir / "plan_record.json")
    core_rows = _read_csv(out_dir / "core_summary.csv")
    gap_rows = _read_csv(out_dir / "deadline_gaps.csv")
    bucket_rows = _read_csv(out_dir / "buckets.csv")
    queues = _read_json(out_dir / "queue_peak.json")

    checks: dict[str, Any] = {}
    failures: list[str] = []

    def check(name: str, condition: bool, detail: Any = None) -> None:
        checks[name] = {"ok": bool(condition), "detail": detail}
        if not condition:
            failures.append(name)

    scenarios = result["scenarios"]
    baseline = scenarios["baseline_plan"]
    peak = scenarios["peak_1_5x_plan"]
    check("baseline_completion", baseline["completion_ratio"] >= COMPLETION_MIN, baseline["completion_ratio"])
    check("baseline_wait_p95", baseline["wait_p95_s"] <= WAIT_P95_MAX, baseline["wait_p95_s"])
    check("baseline_wait_max", baseline["wait_max_s"] <= WAIT_MAX_MAX, baseline["wait_max_s"])
    check("peak_completion", peak["completion_ratio"] >= PEAK_COMPLETION_MIN, peak["completion_ratio"])
    check("peak_wait_p95", peak["wait_p95_s"] <= PEAK_WAIT_P95_MAX, peak["wait_p95_s"])
    check("quota_1_5x_baseline_completion", scenarios["baseline_quota_1_5x"]["completion_ratio"] >= COMPLETION_MIN)
    check("quota_1_5x_baseline_wait", scenarios["baseline_quota_1_5x"]["wait_p95_s"] <= WAIT_P95_MAX)
    check("quota_1_5x_peak_completion", scenarios["peak_1_5x_quota_1_5x"]["completion_ratio"] >= COMPLETION_MIN)
    check("quota_1_5x_peak_wait", scenarios["peak_1_5x_quota_1_5x"]["wait_p95_s"] <= WAIT_P95_MAX)
    check(
        "service_increase",
        result["recommendation"]["mean_service_increase_pct"] <= 25.0 + 1e-9,
        result["recommendation"]["mean_service_increase_pct"],
    )
    check(
        "declared_concurrency",
        int(result["recommendation"]["concurrency_1_5x"])
        <= int(result["recommendation"].get("declared_max_concurrency", 10**9)),
        (
            result["recommendation"]["concurrency_1_5x"],
            result["recommendation"].get("declared_max_concurrency"),
        ),
    )
    for name, item in scenarios.items():
        check(f"{name}_overflow_zero", item["overflow_buckets"] == 0, item["overflow_buckets"])
        check(f"{name}_accounting_zero", item["accounting_error"] == 0, item["accounting_error"])
        check(f"{name}_concurrency_bound", item["max_concurrency"] <= item["concurrency"], (item["max_concurrency"], item["concurrency"]))
        check(
            f"{name}_recheck_deviation",
            float(item.get("max_recheck_deviation_pct", 0.0)) <= 10.0 + 1e-9
            and int(item.get("buckets_over_10pct_deviation", 0)) == 0,
            item.get("max_recheck_deviation_pct"),
        )

    shard_total = result["dataset"]["unique_shards"]
    core_total = sum(int(row["arrival_shards"]) for row in core_rows)
    check("core_summary_total", core_total == shard_total, (core_total, shard_total))
    gap_count = int(result["deadline_gaps"]["count"])
    check("gap_list_count", len(gap_rows) == gap_count, (len(gap_rows), gap_count))
    check(
        "core_gap_total",
        sum(int(row["missed_shards"]) for row in core_rows) == gap_count,
        sum(int(row["missed_shards"]) for row in core_rows),
    )
    check(
        "gap_is_late",
        all(float(row["lateness_s"]) > 0 for row in gap_rows),
        sum(float(row["lateness_s"]) <= 0 for row in gap_rows),
    )
    check(
        "bucket_accounting",
        all(row["accounting_ok"] == "True" for row in bucket_rows),
        sum(row["accounting_ok"] != "True" for row in bucket_rows),
    )
    # buckets.csv has no scenario column; it is the baseline plan.
    c0 = int(result["recommendation"]["concurrency"])
    check(
        "bucket_concurrency_bound",
        all(int(row["max_concurrency"]) <= c0 for row in bucket_rows),
        max((int(row["max_concurrency"]) for row in bucket_rows), default=0),
    )
    max_backlog_bucket = max((int(row["max_backlog_exact"]) for row in bucket_rows), default=0)
    check(
        "queue_peak_matches_bucket",
        int(queues.get("baseline_plan", {}).get("max_backlog", -1)) == max_backlog_bucket,
        (queues.get("baseline_plan", {}).get("max_backlog"), max_backlog_bucket),
    )
    check(
        "plan_record_recommendation",
        plan_record["recommendation"]["concurrency"] == result["recommendation"]["concurrency"]
        and plan_record["recommendation"]["admission_rate_per_s"] == result["recommendation"]["admission_rate_per_s"],
        None,
    )
    check(
        "result_acceptance",
        bool(result.get("acceptance", {}).get("all_scenarios_ok")),
        result.get("acceptance"),
    )
    check(
        "resource_limits",
        bool(result.get("resources", {}).get("within_limits")),
        result.get("resources"),
    )
    check(
        "acceptance_ok",
        bool(
            result.get("acceptance", {}).get("all_scenarios_ok")
            and result.get("resources", {}).get("within_limits")
        ),
        result.get("acceptance"),
    )

    return {
        "schema_version": "shardflow.validation/1.0",
        "ok": all(item["ok"] for item in checks.values()),
        "checks": checks,
        "failures": failures,
    }


def write_validation(out_dir: Path) -> dict[str, Any]:
    out_dir = Path(out_dir)
    validation = validate_outputs(out_dir)
    (out_dir / "validation.json").write_text(
        json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    result_path = out_dir / "result.json"
    result = _read_json(result_path)
    result["validation"] = validation
    result["acceptance"]["validation_ok"] = validation["ok"]
    result["acceptance"]["ok"] = bool(
        result["acceptance"].get("all_scenarios_ok")
        and result["acceptance"].get("resource_ok")
        and validation["ok"]
    )
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return validation
