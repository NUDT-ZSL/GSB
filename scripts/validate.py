"""End-to-end acceptance checks for the tide batching platform."""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tide_platform.constants import (  # noqa: E402
    STATUS_NORMAL,
    STATUS_REJECTED,
    STATUS_VOID,
)
from tide_platform.engine import EngineConfig, TideEngine  # noqa: E402
from tide_platform.model import TideModel  # noqa: E402
from tide_platform.output import write_results  # noqa: E402
from tide_platform.parsing import load_observations  # noqa: E402
from tide_platform.reconcile import reconcile_result  # noqa: E402
from tide_platform.web import create_app  # noqa: E402


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def relative_deviation(actual: float, expected: float) -> float:
    return abs(actual - expected) / max(abs(expected), 1e-12)


def parse_engine() -> TideEngine:
    return TideEngine(
        TideModel(ROOT / "artifacts" / "model_spec.json", ROOT / "artifacts" / "model_weights.npz")
    )


def load_pipeline(input_path: Path, output_path: Path, oracle_path: Path | None) -> Any:
    engine = parse_engine()
    observations = load_observations(input_path)
    result = engine.run(observations)
    if oracle_path is not None:
        result.reconciliation = reconcile_result(result, oracle_path)
        result.summary["reconciliation"] = result.reconciliation
    write_results(result, output_path)
    return result


def validate_correctness(
    result: Any, input_path: Path, output_path: Path
) -> dict[str, Any]:
    observations = load_observations(input_path)
    rows = read_tsv(output_path / "records.tsv")
    by_identity = {observation.identity: observation for observation in observations}
    row_by_identity = {
        (
            row["sample_id"],
            row["station_id"],
            row["depth_band"],
        ): row
        for row in rows
    }

    padding_rows = 0
    padding_max_relative = 0.0
    for identity, observation in by_identity.items():
        key = (observation.sample_id, observation.station_id, observation.depth_band)
        row = row_by_identity[key]
        if row["status"] != STATUS_NORMAL or observation.padding_ratio < 0.5:
            continue
        padding_rows += 1
        reported = float(row["valid_weight_sum"])
        independent = observation.sample_weight * observation.valid_count
        padding_max_relative = max(
            padding_max_relative, relative_deviation(reported, independent)
        )

    model = parse_engine().model
    padded = next(
        (
            observation
            for observation in observations
            if observation.padding_ratio >= 0.5 and observation.valid_count > 0
        ),
        None,
    )
    padded_probability_equal = True
    if padded is not None:
        altered = copy.deepcopy(padded)
        length = altered.values.size
        tail_start = length - altered.tail_padding
        if tail_start < length:
            altered.values[tail_start:] = np.iinfo(altered.values.dtype).max
        original_probability = model.predict_probabilities([padded])[0]
        altered_probability = model.predict_probabilities([altered])[0]
        padded_probability_equal = bool(
            np.array_equal(original_probability, altered_probability)
        )

    rejected = [item for item in result.predictions if item.status == STATUS_REJECTED]
    void = [item for item in result.predictions if item.status == STATUS_VOID]
    normal = [item for item in result.predictions if item.status == STATUS_NORMAL]
    single = [item for item in normal if item.valid_positions == 1]
    station_depth = {}
    for observation in observations:
        station_depth.setdefault(observation.station_id, set()).add(observation.depth_band)

    station_counts = sum(station.record_count for station in result.stations)
    station_share_sums = [
        float(station.shares.sum()) for station in result.stations if not station.empty
    ]
    reconciliation = result.reconciliation
    station_oracle_ok = bool(
        reconciliation.get("available")
        and reconciliation.get("stations", {}).get("passed")
    )
    probability_oracle_ok = bool(
        reconciliation.get("available")
        and reconciliation.get("probabilities", {}).get("passed")
    )
    category_oracle_ok = bool(
        reconciliation.get("available")
        and reconciliation.get("categories", {}).get("passed")
    )

    checks = {
        "batch_category_mismatch_zero": result.batch_consistency[
            "category_mismatch_count"
        ]
        == 0,
        "batch_probability_violation_zero": result.batch_consistency[
            "probability_violation_count"
        ]
        == 0,
        "batch_max_relative_deviation_within_1e-6": result.batch_consistency[
            "max_relative_deviation"
        ]
        <= 1e-6,
        "class_value_set_equal": set(result.class_labels)
        == set(result.batch_consistency["class_value_set"]),
        "status_coverage_unique": result.audit["coverage_complete_unique"],
        "status_coverage_raw": result.audit["coverage_complete_raw"],
        "window_duplicate_zero": result.audit["duplicate_window_assignments"] == 0,
        "window_missing_zero": result.audit["missing_window_assignments"] == 0,
        "window_unknown_zero": result.audit["unknown_window_assignments"] == 0,
        "identity_preserved": result.audit["identity_preserved"],
        "station_record_count_matches": result.audit["station_record_count_matches"],
        "station_count_equals_normal": station_counts == len(normal),
        "station_shares_sum_to_one": all(
            abs(value - 1.0) <= 1e-9 for value in station_share_sums
        ),
        "rejected_not_in_window": all(
            not item.window_id and item.effective_weight == 0 for item in rejected
        ),
        "void_not_in_window": all(
            not item.window_id and item.effective_weight == 0 for item in void
        ),
        "single_valid_normal": len(single) > 0
        and all(item.category is not None for item in single),
        "high_padding_weight_zero_contribution": padding_rows > 0
        and padding_max_relative <= 1e-6,
        "padding_values_do_not_change_probability": padded_probability_equal,
        "duplicate_retransmission_present": max(
            item.copy_count for item in result.predictions
        )
        >= 2,
        "multi_depth_station_present": any(
            len(depths) >= 3 for depths in station_depth.values()
        ),
        "empty_station_present": any(station.empty for station in result.stations),
        "small_sample_station_present": any(
            station.small_sample for station in result.stations
        ),
        "station_oracle_within_1e-3": station_oracle_ok,
        "record_probability_oracle_within_1e-6": probability_oracle_ok,
        "record_category_oracle_equal": category_oracle_ok,
        "reconciliation_passed": bool(reconciliation.get("passed")),
    }

    app = create_app(output_path)
    client = app.test_client()
    query_checks = {}
    if normal:
        response = client.get(f"/api/samples/{normal[0].sample_id}")
        data = response.get_json()
        query_checks["normal_sample"] = bool(
            response.status_code == 200
            and data["record"]["window_id"]
            and data["record"]["valid_positions"] > 0
            and data["record"]["probabilities"]
        )
    if rejected:
        response = client.get(f"/api/samples/{rejected[0].sample_id}")
        data = response.get_json()
        query_checks["rejected_sample_searchable"] = bool(
            response.status_code == 200
            and data["record"]["status"] == STATUS_REJECTED
            and data["record"]["status_reason"]
        )
    if void:
        response = client.get(f"/api/samples/{void[0].sample_id}")
        data = response.get_json()
        query_checks["void_sample_searchable"] = bool(
            response.status_code == 200
            and data["record"]["status"] == STATUS_VOID
            and data["record"]["status_reason"]
        )
    station = next((item for item in result.stations if not item.empty), None)
    if station is not None:
        response = client.get(f"/api/stations/{station.station_id}")
        data = response.get_json()
        query_checks["station_query"] = bool(
            response.status_code == 200
            and data["record_count"] == station.record_count
            and abs(sum(data["shares"].values()) - 1.0) <= 1e-9
        )

    return {
        "checks": checks,
        "passed": all(checks.values()) and all(query_checks.values()),
        "query_checks": query_checks,
        "padding": {
            "records_with_padding_ratio_ge_0_5": padding_rows,
            "max_relative_weight_deviation": padding_max_relative,
        },
        "status_counts": result.status_counts,
        "normal_count": len(normal),
        "rejected_count": len(rejected),
        "void_count": len(void),
        "station_count": len(result.stations),
        "max_probability_relative_deviation": result.batch_consistency[
            "max_relative_deviation"
        ],
        "station_oracle_max_share_deviation": reconciliation.get(
            "stations", {}
        ).get("max_share_deviation"),
    }


def reorder_check(
    original_output: Path, reordered_input: Path, output_dir: Path
) -> dict[str, Any]:
    if not reordered_input.exists():
        return {"passed": False, "reason": "reordered corpus is missing"}
    engine = parse_engine()
    result = engine.run_path(reordered_input)
    write_results(result, output_dir)

    original_records = {
        (row["sample_id"], row["station_id"], row["depth_band"]): row
        for row in read_tsv(original_output / "records.tsv")
    }
    reordered_records = {
        (row["sample_id"], row["station_id"], row["depth_band"]): row
        for row in read_tsv(output_dir / "records.tsv")
    }
    fields = ["window_id", "category", "effective_weight", "valid_weight_sum"]
    diffs = []
    for key in original_records:
        if key not in reordered_records:
            diffs.append((key, "missing", "", ""))
            continue
        for field in fields:
            if field not in original_records[key]:
                continue
            if original_records[key][field] != reordered_records[key][field]:
                diffs.append(
                    (
                        key,
                        field,
                        original_records[key][field],
                        reordered_records[key][field],
                    )
                )
    return {
        "passed": len(diffs) == 0,
        "field_differences": len(diffs),
        "examples": diffs[:10],
    }


def _snapshot_tree(root_pid: int) -> tuple[int, int]:
    processes: dict[int, tuple[int, int]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            lines = Path(f"/proc/{pid}/status").read_text().splitlines()
        except OSError:
            continue
        ppid = None
        rss = None
        for line in lines:
            if line.startswith("PPid:"):
                ppid = int(line.split(":", 1)[1])
            elif line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
        if ppid is not None and rss is not None:
            processes[pid] = (ppid, rss)
    descendants = []
    stack = [root_pid]
    while stack:
        current = stack.pop()
        for pid, (ppid, _) in processes.items():
            if ppid == current and pid not in descendants:
                descendants.append(pid)
                stack.append(pid)
    parent_rss = processes.get(root_pid, (0, 0))[1]
    children_rss = sum(processes[pid][1] for pid in descendants)
    return parent_rss, children_rss


def monitored_cli(
    input_path: Path,
    output_path: Path,
    oracle_path: Path | None,
) -> dict[str, Any]:
    command = [
        sys.executable,
        "-m",
        "tide_platform.cli",
        "run",
        "--input",
        str(input_path),
        "--output",
        str(output_path),
        "--windows",
        "8",
    ]
    if oracle_path is not None:
        command.extend(["--oracle", str(oracle_path)])
    started = time.perf_counter()
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    peak_parent = 0
    peak_tree = 0
    while process.poll() is None:
        try:
            parent_rss, children_rss = _snapshot_tree(process.pid)
            peak_parent = max(peak_parent, parent_rss)
            peak_tree = max(peak_tree, parent_rss + children_rss)
        except (OSError, ValueError):
            pass
        time.sleep(0.005)
    output = process.communicate()[0]
    wall_seconds = time.perf_counter() - started
    return {
        "returncode": process.returncode,
        "wall_seconds": wall_seconds,
        "peak_parent_mib": peak_parent / (1024 * 1024),
        "peak_tree_mib": peak_tree / (1024 * 1024),
        "stdout": output.strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=str(ROOT / "data" / "base_observations.tsv"))
    parser.add_argument("--base-oracle", default=str(ROOT / "data" / "base_oracle"))
    parser.add_argument("--growth", default=str(ROOT / "data" / "growth_observations.tsv"))
    parser.add_argument("--growth-oracle", default=str(ROOT / "data" / "growth_oracle"))
    parser.add_argument("--reordered", default=str(ROOT / "data" / "base_observations_reordered.tsv"))
    parser.add_argument("--output", default=str(ROOT / "validation"))
    parser.add_argument("--skip-benchmark", action="store_true")
    args = parser.parse_args()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    base_path = Path(args.base)
    growth_path = Path(args.growth)
    base_oracle = Path(args.base_oracle) if args.base_oracle else None
    growth_oracle = Path(args.growth_oracle) if args.growth_oracle else None

    base_result = load_pipeline(base_path, output / "base_results", base_oracle)
    base_validation = validate_correctness(
        base_result, base_path, output / "base_results"
    )
    reorder = reorder_check(
        output / "base_results",
        Path(args.reordered),
        output / "reordered_results",
    )

    growth_validation = None
    if growth_path.exists():
        growth_result = load_pipeline(
            growth_path, output / "growth_results", growth_oracle
        )
        growth_validation = validate_correctness(
            growth_result, growth_path, output / "growth_results"
        )

    benchmarks = {}
    if not args.skip_benchmark:
        benchmarks["base"] = monitored_cli(
            base_path, output / "bench_base", base_oracle
        )
        if growth_path.exists():
            benchmarks["growth"] = monitored_cli(
                growth_path, output / "bench_growth", growth_oracle
            )
        base_bench = benchmarks["base"]
        base_time = base_bench["wall_seconds"]
        base_memory = base_bench["peak_tree_mib"]
        base_bench["performance_passed"] = (
            base_time <= 60.0 and base_memory <= 192.0
        ) or (base_time <= 120.0 and base_memory <= 320.0)
        if "growth" in benchmarks:
            growth_bench = benchmarks["growth"]
            growth_bench["time_ratio"] = (
                growth_bench["wall_seconds"] / base_time if base_time else float("inf")
            )
            growth_bench["growth_passed"] = bool(
                growth_bench["time_ratio"] <= 1.80
                and growth_bench["peak_tree_mib"] <= 640.0
                and growth_bench["wall_seconds"] <= 120.0
            )

    report = {
        "base": base_validation,
        "growth": growth_validation,
        "reorder_invariance": reorder,
        "benchmarks": benchmarks,
        "passed": bool(
            base_validation["passed"]
            and (growth_validation is None or growth_validation["passed"])
            and reorder["passed"]
            and all(
                item.get("performance_passed", item.get("growth_passed", True))
                for item in benchmarks.values()
            )
        ),
    }
    report_path = output / "validation_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
