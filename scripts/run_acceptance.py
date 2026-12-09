#!/usr/bin/env python3
"""Local acceptance suite for the wetland acoustic stratified diagnostic kernel.

The script builds nothing by itself unless --build is passed.  It generates
deterministic CSV corpora, runs the C++ diagnostic and independent full-order
baseline, and checks the business thresholds from the task statement.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
BIN = BUILD
WORK = BUILD / "acceptance"
REPORT_PATH = ROOT / "artifacts" / "acceptance_report.json"


class AcceptanceFailure(RuntimeError):
    pass


def run_command(command: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def require_ok(completed: subprocess.CompletedProcess[str], label: str) -> None:
    if completed.returncode != 0:
        raise AcceptanceFailure(
            f"{label} failed ({completed.returncode})\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
        )


def generate_fixture(directory: Path, *args: str, edge: bool = False) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    command = [str(BIN / "acoustic_gen"), "--out-dir", str(directory)]
    if edge:
        command.append("--edge")
    command.extend(args)
    require_ok(run_command(command), f"generator {directory}")


def diagnose(directory: Path, output_name: str = "result.json",
             schemes_name: str = "schemes.csv", extra_args: list[str] | None = None
             , measure_peak: bool = False) -> tuple[dict[str, Any], float, Path, int | None]:
    output = directory / output_name
    command = [
        str(BIN / "acoustic_diagnose"),
        "--reports", str(directory / "reports.csv"),
        "--schemes", str(directory / schemes_name),
        "--catalog", str(directory / "catalog.csv"),
        "--weights", str(directory / "weights.csv"),
        "--out", str(output),
    ]
    if extra_args:
        command.extend(extra_args)
    use_external_time = bool(measure_peak and shutil.which("/usr/bin/time"))
    if use_external_time:
        command = ["/usr/bin/time", "-v"] + command
    started = time.perf_counter()
    completed = run_command(command)
    elapsed = time.perf_counter() - started
    require_ok(completed, f"diagnose {directory}")
    with output.open("r", encoding="utf-8") as handle:
        result = json.load(handle)
    peak_rss_kb = None
    if use_external_time:
        match = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", completed.stderr)
        if not match:
            raise AcceptanceFailure(f"cannot parse /usr/bin/time RSS for {directory}: {completed.stderr}")
        peak_rss_kb = int(match.group(1))
    return result, elapsed, output, peak_rss_kb


def baseline(directory: Path, output_name: str = "baseline.json") -> tuple[dict[str, Any], float]:
    output = directory / output_name
    command = [
        str(BIN / "acoustic_baseline"),
        "--full-sequence", str(directory / "full_sequence.csv"),
        "--out", str(output),
    ]
    started = time.perf_counter()
    completed = run_command(command)
    elapsed = time.perf_counter() - started
    require_ok(completed, f"baseline {directory}")
    with output.open("r", encoding="utf-8") as handle:
        return json.load(handle), elapsed


def read_csv_dicts(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def finite_json_text(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for token in ("NaN", "Infinity", "-Infinity"):
        if token in text:
            raise AcceptanceFailure(f"non-finite JSON token {token} in {path}")


def round_map(result: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    mapping: dict[tuple[str, int], dict[str, Any]] = {}
    for series in result["site_series"]:
        site = series["site_type"]
        for estimate in series["rounds"]:
            mapping[(site, int(estimate["round"]))] = estimate
    return mapping


def evaluate_accuracy(result: dict[str, Any], truth_rows: list[dict[str, str]],
                     scheme_limit: float) -> dict[str, Any]:
    mapping = round_map(result)
    errors_pp: list[float] = []
    scheme_relative: list[float] = []
    weak_scheme_values: dict[str, list[float]] = {}
    failures: list[str] = []
    stable_total = 0
    stable_accepted = 0

    for row in truth_rows:
        site = row["site_type"]
        round_number = int(row["round"])
        truth_ratio = float(row["true_ratio"])
        estimate = mapping.get((site, round_number))
        if estimate is None:
            failures.append(f"missing estimate {site} R{round_number}")
            continue
        value = float(estimate["estimate"])
        error_pp = abs(value - truth_ratio) * 100.0
        errors_pp.append(error_pp)
        if error_pp > 1.5 + 1e-9:
            failures.append(
                f"bias {site} R{round_number}: {error_pp:.4f} pp > 1.5 "
                f"(est={value:.6f}, truth={truth_ratio:.6f})"
            )

        scheme_values = [float(item["corrected_ratio"]) for item in estimate["scheme_estimates"]]
        if truth_ratio > 1e-12 and scheme_values:
            spread = max(scheme_values) - min(scheme_values)
            relative = spread / truth_ratio
            scheme_relative.append(relative)
            if relative > scheme_limit + 1e-12:
                failures.append(
                    f"scheme spread {site} R{round_number}: {relative:.4%} > {scheme_limit:.0%}"
                )
        if site == "rare_mudflat":
            weak_scheme_values.setdefault(f"{round_number}", scheme_values)
            if len(scheme_values) != len(result["schemes"]):
                failures.append(f"weak site missing schemes at R{round_number}")
            if any(not math.isfinite(v) for v in scheme_values):
                failures.append(f"weak site non-finite scheme value at R{round_number}")

        if row.get("drift_active", "false").lower() != "true":
            stable_total += 1
            if bool(estimate["acceptable"]):
                stable_accepted += 1

    if not errors_pp:
        raise AcceptanceFailure("no truth/estimate pairs evaluated")
    median_error = statistics.median(errors_pp)
    if median_error > 0.5 + 1e-9:
        failures.append(f"median bias {median_error:.4f} pp > 0.5")
    coverage = stable_accepted / stable_total if stable_total else 1.0
    if coverage < 0.90 - 1e-9:
        failures.append(f"stable-round coverage {coverage:.2%} < 90%")

    weak_all_present = bool(weak_scheme_values) and all(
        len(values) == len(result["schemes"]) and all(math.isfinite(v) for v in values)
        for values in weak_scheme_values.values()
    )
    if "rare_mudflat" in result["site_types"] and not weak_all_present:
        failures.append("weak signal site was omitted by at least one scheme")

    return {
        "pairs": len(errors_pp),
        "max_abs_bias_pp": max(errors_pp),
        "median_abs_bias_pp": median_error,
        "max_scheme_relative_to_truth": max(scheme_relative, default=0.0),
        "stable_round_coverage": coverage,
        "stable_accepted": stable_accepted,
        "stable_total": stable_total,
        "weak_site_all_schemes_present": weak_all_present,
        "failures": failures,
    }


def injection_rows(directory: Path) -> list[dict[str, str]]:
    return read_csv_dicts(directory / "injections.csv")


def drift_truth_slices(directory: Path, site: str) -> set[str]:
    slices: set[str] = set()
    for row in read_csv_dicts(directory / "truth_slice_round.csv"):
        if row["site_type"] == site:
            slices.add(f"{row['site_type']}|{row['time_band']}")
    return slices


def slice_agreement(predicted: set[str], actual: set[str]) -> dict[str, float | bool]:
    intersection = predicted & actual
    union = predicted | actual
    precision = len(intersection) / len(predicted) if predicted else 0.0
    recall = len(intersection) / len(actual) if actual else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    jaccard = len(intersection) / len(union) if union else 1.0
    return {"exact": predicted == actual, "f1": f1, "jaccard": jaccard,
            "precision": precision, "recall": recall}


def check_control_suite(report: dict[str, Any]) -> None:
    print("Running no-injection control suite ...", flush=True)
    results = []
    for seed in range(12):
        directory = WORK / "control" / str(seed)
        generate_fixture(
            directory,
            "--seed", str(2000 + seed), "--rounds", "32", "--stations", "12",
            "--delay-count", "0", "--no-drift", "--change-round", "17",
            "--drift-delta", "0.05",
        )
        result, elapsed, output, _peak_rss = diagnose(directory)
        baseline(directory)
        truth = read_csv_dicts(directory / "truth_site_round.csv")
        metrics = evaluate_accuracy(result, truth, 0.05)
        event_count = len(result["drift_events"])
        case = {"seed": seed, "elapsed_s": elapsed, "events": event_count,
                "rss_kb": result["runtime"]["peak_rss_kb"], **metrics}
        case["pass"] = event_count == 0 and not metrics["failures"]
        results.append(case)
        if event_count:
            raise AcceptanceFailure(
                f"control seed {seed} produced false drift events: "
                f"{[e['drift_id'] for e in result['drift_events']]}"
            )
        if metrics["failures"]:
            raise AcceptanceFailure(f"control seed {seed} metric failures: {metrics['failures']}")
    report["suites"]["control"] = {
        "cases": len(results), "all_pass": all(item["pass"] for item in results),
        "pass": all(item["pass"] for item in results),
        "false_drift_events": 0,
        "max_bias_pp": max(item["max_abs_bias_pp"] for item in results),
        "max_median_bias_pp": max(item["median_abs_bias_pp"] for item in results),
        "max_scheme_relative": max(item["max_scheme_relative_to_truth"] for item in results),
        "max_rss_kb": max(item["rss_kb"] for item in results),
        "cases_detail": results,
    }
    print(f"  control: 12/12 clean; max bias {report['suites']['control']['max_bias_pp']:.3f} pp", flush=True)


def run_drift_case(seed: int, weak: bool = False, degraded: bool = False) -> dict[str, Any]:
    label = "degraded" if degraded else ("weak_injected" if weak else "injected")
    directory = WORK / label / str(seed)
    change_round = [14, 17, 20][seed % 3]
    common = ["--seed", str(3000 + seed + (100 if weak else 0)), "--rounds", "32"]
    if degraded:
        common = [
            "--seed", str(5000 + seed), "--rounds", "24", "--stations", "8",
            "--call-scale", "0.75", "--report-fraction", "0.95",
            "--delay-slices",
            "core_marsh|dawn,core_marsh|dusk,core_marsh|night,"
            "riparian_forest|dawn,riparian_forest|dusk,riparian_forest|night",
            "--delay-ms", "300000", "--delay-impact", "8", "--delay-min-recovery", "0.50",
            "--drift-site", "rare_mudflat", "--change-round", "13", "--drift-delta", "0.018",
        ]
        scheme_limit = 0.07
    elif weak:
        common.extend([
            "--stations", "12", "--delay-slices", "core_marsh|night",
            "--delay-ms", "120000", "--delay-impact", "10", "--delay-min-recovery", "0.55",
            "--drift-site", "rare_mudflat", "--change-round", str(change_round),
            "--drift-delta", "0.018",
        ])
        scheme_limit = 0.05
    else:
        delay_slice = ["agri_buffer|night", "riparian_forest|dawn", "rare_mudflat|dusk"][seed % 3]
        common.extend([
            "--stations", "12", "--delay-slices", delay_slice,
            "--delay-ms", "120000", "--delay-impact", "10", "--delay-min-recovery", "0.55",
            "--drift-site", "core_marsh", "--change-round", str(change_round),
            "--drift-delta", "0.05",
        ])
        scheme_limit = 0.05
    generate_fixture(directory, *common)
    result, elapsed, output, _peak_rss = diagnose(directory)
    baseline(directory)
    truth = read_csv_dicts(directory / "truth_site_round.csv")
    metrics = evaluate_accuracy(result, truth, scheme_limit)
    injections = injection_rows(directory)
    drift_injection = next(row for row in injections if row["kind"] == "drift")
    true_site = drift_injection["target_type"]
    true_round = int(drift_injection["change_round"])
    actual_slices = drift_truth_slices(directory, true_site)
    matching = [event for event in result["drift_events"] if event["site_type"] == true_site]
    hit = bool(matching) and min(abs(event["first_round"] - true_round) for event in matching) <= 1
    predicted_slices = set(matching[0]["responsible_slices"]) if matching else set()
    agreement = slice_agreement(predicted_slices, actual_slices)
    delay_actual = {f"{row['target_type']}|{row['target_band']}"
                    for row in injections if row["kind"] == "delay"}
    delay_predicted = {item["slice_id"] for item in result["delay_attributions"]}
    delay_match = delay_actual.issubset(delay_predicted)
    case = {
        "seed": seed, "label": label, "true_round": true_round,
        "detected_round": matching[0]["first_round"] if matching else None,
        "hit": hit, "true_site": true_site, "actual_slices": sorted(actual_slices),
        "predicted_slices": sorted(predicted_slices), **agreement,
        "delay_actual": sorted(delay_actual), "delay_predicted": sorted(delay_predicted),
        "delay_match": delay_match, "events": [e["drift_id"] for e in result["drift_events"]],
        "rss_kb": result["runtime"]["peak_rss_kb"], "elapsed_s": elapsed,
        "scheme_limit": scheme_limit, **metrics,
    }
    case["pass"] = (hit and agreement["exact"] and delay_match and not metrics["failures"]
                    and case["rss_kb"] <= 122880)
    return case


def run_drift_suite(report: dict[str, Any]) -> None:
    print("Running injected regular/weak drift suite ...", flush=True)
    cases = [run_drift_case(seed, weak=False) for seed in range(16)]
    cases += [run_drift_case(seed, weak=True) for seed in range(4)]
    hits = sum(case["hit"] for case in cases)
    exact_slices = sum(bool(case["exact"]) for case in cases)
    mean_f1 = statistics.mean(case["f1"] for case in cases)
    all_case_pass = all(bool(case["pass"]) for case in cases)
    suite = {
        "cases": len(cases), "hit_rate": hits / len(cases),
        "slice_exact_rate": exact_slices / len(cases),
        "slice_mean_f1": mean_f1,
        "delay_attribution_match_rate": sum(case["delay_match"] for case in cases) / len(cases),
        "max_bias_pp": max(case["max_abs_bias_pp"] for case in cases),
        "max_median_bias_pp": max(case["median_abs_bias_pp"] for case in cases),
        "max_scheme_relative": max(case["max_scheme_relative_to_truth"] for case in cases),
        "max_rss_kb": max(case["rss_kb"] for case in cases),
        "cases_detail": cases,
    }
    suite["pass"] = (suite["hit_rate"] >= 0.80 and suite["slice_exact_rate"] >= 0.85 and
                     suite["slice_mean_f1"] >= 0.85 and suite["delay_attribution_match_rate"] >= 0.95 and
                     suite["max_bias_pp"] <= 1.5 and suite["max_median_bias_pp"] <= 0.5 and
                     suite["max_scheme_relative"] <= 0.05 and suite["max_rss_kb"] <= 122880 and
                     all_case_pass)
    report["suites"]["injected"] = suite
    print(f"  injected: hit {suite['hit_rate']:.0%}, slice exact {suite['slice_exact_rate']:.0%}, "
          f"F1 {suite['slice_mean_f1']:.3f}, max bias {suite['max_bias_pp']:.3f} pp", flush=True)
    if not suite["pass"]:
        raise AcceptanceFailure(f"injected suite thresholds failed: {suite}")


def run_degraded_suite(report: dict[str, Any]) -> None:
    print("Running degraded max-delay/min-sample suite ...", flush=True)
    cases = [run_drift_case(seed, degraded=True) for seed in range(12)]
    hits = sum(case["hit"] for case in cases)
    all_case_pass = all(bool(case["pass"]) for case in cases)
    suite = {
        "cases": len(cases), "hit_rate": hits / len(cases),
        "slice_exact_rate": sum(bool(case["exact"]) for case in cases) / len(cases),
        "slice_mean_f1": statistics.mean(case["f1"] for case in cases),
        "max_scheme_relative": max(case["max_scheme_relative_to_truth"] for case in cases),
        "max_bias_pp": max(case["max_abs_bias_pp"] for case in cases),
        "max_median_bias_pp": max(case["median_abs_bias_pp"] for case in cases),
        "max_rss_kb": max(case["rss_kb"] for case in cases),
        "cases_detail": cases,
    }
    suite["pass"] = (suite["hit_rate"] >= 0.70 and suite["max_scheme_relative"] <= 0.07 and
                     suite["max_rss_kb"] <= 122880 and suite["max_bias_pp"] <= 1.5 and
                     suite["max_median_bias_pp"] <= 0.5 and all_case_pass)
    report["suites"]["degraded"] = suite
    print(f"  degraded: hit {suite['hit_rate']:.0%}, scheme rel {suite['max_scheme_relative']:.2%}, "
          f"max bias {suite['max_bias_pp']:.3f} pp, RSS {suite['max_rss_kb']} KiB", flush=True)
    if not suite["pass"]:
        raise AcceptanceFailure(f"degraded suite thresholds failed: {suite}")


def run_edge_suite(report: dict[str, Any]) -> None:
    print("Running boundary/edge suite ...", flush=True)
    directory = WORK / "edge"
    generate_fixture(directory, "--seed", "777", edge=True)
    result, elapsed, output, _peak_rss = diagnose(directory, "edge_result.json")
    baseline(directory, "edge_baseline.json")
    finite_json_text(output)
    truth = read_csv_dicts(directory / "truth_site_round.csv")
    metrics = evaluate_accuracy(result, truth, 0.07)
    edge = result["edge_diagnosis"]
    required_notes = any("Hyndman" in note for note in edge["notes"])
    passed = (result["returncode"] if "returncode" in result else 0) == 0 and edge["completed"] and required_notes
    passed = passed and edge["zero_season_sites"] >= 1 and edge["zero_total_rounds"] >= 1
    passed = passed and edge["single_observation_slices"] >= 1 and not metrics["failures"]
    suite = {"result": edge, "elapsed_s": elapsed, "rss_kb": result["runtime"]["peak_rss_kb"],
             "metrics": metrics, "pass": passed}
    report["suites"]["edge"] = suite
    print(f"  edge: zero sites={edge['zero_season_sites']}, zero rounds={edge['zero_total_rounds']}, "
          f"single slices={edge['single_observation_slices']}, max bias {metrics['max_abs_bias_pp']:.3f} pp", flush=True)
    if not passed:
        raise AcceptanceFailure(f"edge suite failed: {edge} / {metrics['failures']}")


def canonical_core(result: dict[str, Any]) -> dict[str, Any]:
    sites = []
    for series in result["site_series"]:
        rounds = []
        for estimate in series["rounds"]:
            rounds.append({
                "round": estimate["round"],
                "estimate": estimate["estimate"],
                "corrected_ratio": estimate["corrected_ratio"],
                "raw_ratio": estimate["raw_ratio"],
                "stability_coefficient": estimate["stability_coefficient"],
                "robust_z": estimate["robust_z"],
                "acceptable": estimate["acceptable"],
                "acceptance_status": estimate["acceptance_status"],
                "imputed": estimate["imputed"],
                "scheme_values_sorted": sorted(
                    (item["scheme_id"], item["corrected_ratio"])
                    for item in estimate["scheme_estimates"]
                ),
            })
        sites.append({"site_type": series["site_type"], "rounds": rounds,
                      "quantiles": series["estimate_quantiles"]})
    events = sorted(
        (event["site_type"], event["first_round"], event["direction"],
         event["effect_pp"], event["likelihood_gain"], tuple(event["responsible_slices"]),
         event["basis"])
        for event in result["drift_events"]
    )
    intervals = sorted((item["site_type"], item["start_round"], item["end_round"],
                        item["round_count"], item["status"])
                       for item in result["acceptable_intervals"])
    recollect = sorted(
        (item["site_type"], item["priority"], tuple(item["slices"]), tuple(item["rounds"]),
         tuple(item["reasons"]), item["action"])
        for item in result["recollect_list"]
    )
    accounts = sorted(
        (account["round"], account["site_type"], account["round_status"], account["drift_id"],
         account["site_corrected_ratio"], account["stability_coefficient"],
         tuple((s["slice_id"], s["corrected_ratio"], s["responsibility_score"])
               for s in account["slice_contributions"]))
        for account in result["round_accounts"]
    )
    return {"sites": sites, "events": events, "intervals": intervals,
            "recollect": recollect, "accounts": accounts}


def run_determinism_suite(report: dict[str, Any]) -> None:
    print("Running repeatability and enumeration-order suite ...", flush=True)
    directory = WORK / "determinism"
    generate_fixture(
        directory, "--seed", "909", "--rounds", "32", "--stations", "12",
        "--delay-slices", "riparian_forest|dusk", "--delay-impact", "8",
        "--drift-site", "core_marsh", "--change-round", "17", "--drift-delta", "0.05",
    )
    runs = []
    for index in range(3):
        result, elapsed, output, _peak_rss = diagnose(directory, f"repeat_{index}.json")
        runs.append((result, elapsed, output))
    canonical = [canonical_core(result) for result, _, _ in runs]
    repeat_equal = canonical[0] == canonical[1] == canonical[2]
    timing_internal = [result["runtime"]["wall_seconds"] for result, _, _ in runs]

    schemes_path = directory / "schemes.csv"
    rows = read_csv_dicts(schemes_path)
    headers = list(rows[0].keys()) if rows else ["scheme_id", "stratification", "round_order",
                                                 "weight_mode", "description"]
    reversed_path = directory / "schemes_reversed.csv"
    with reversed_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        for row in reversed(rows):
            writer.writerow(row)
    reversed_result, reversed_elapsed, _, _peak_rss = diagnose(
        directory, "repeat_reversed_order.json", schemes_name="schemes_reversed.csv"
    )
    order_equal = canonical_core(reversed_result) == canonical[0]

    timing_dir = WORK / "timing"
    generate_fixture(timing_dir, "--seed", "919", "--rounds", "192", "--stations", "32",
                     "--batches", "8", "--delay-count", "0", "--no-drift")
    external_times = []
    internal_times = []
    peak_rss_values = []
    for index in range(5):
        result, elapsed, _, peak_rss = diagnose(
            timing_dir, f"timing_{index}.json", measure_peak=True
        )
        external_times.append(elapsed)
        internal_times.append(result["runtime"]["wall_seconds"])
        if peak_rss is not None:
            peak_rss_values.append(peak_rss)
    median_time = statistics.median(external_times)
    timing_spread_ratio = (max(external_times) - min(external_times)) / median_time
    timing_max_deviation_ratio = max(abs(value - median_time) for value in external_times) / median_time
    timing_cv = statistics.pstdev(external_times) / median_time
    timing_pass = timing_max_deviation_ratio <= 0.15
    timing_peak_rss_kb = max(peak_rss_values, default=int(result["runtime"]["peak_rss_kb"]))
    memory_limit_pass = timing_peak_rss_kb <= 122880
    suite = {
        "three_repeat_core_equal": repeat_equal,
        "reversed_enumeration_core_equal": order_equal,
        "repeat_internal_wall_seconds": timing_internal,
        "timing_external_seconds": external_times,
        "timing_median_seconds": median_time,
        "timing_spread_ratio": timing_spread_ratio,
        "timing_max_deviation_ratio": timing_max_deviation_ratio,
        "timing_population_cv": timing_cv,
        "timing_spread_pass": timing_pass,
        "timing_peak_rss_kb": timing_peak_rss_kb,
        "memory_limit_pass": memory_limit_pass,
        "pass": repeat_equal and order_equal and timing_pass and memory_limit_pass,
    }
    report["suites"]["determinism"] = suite
    print(f"  determinism: repeats={repeat_equal}, reversed-order={order_equal}, "
          f"timing max deviation={timing_max_deviation_ratio:.1%}, "
          f"range/median={timing_spread_ratio:.1%}, CV={timing_cv:.1%}", flush=True)
    if not suite["pass"]:
        raise AcceptanceFailure(f"determinism suite failed: {suite}")


def run_resource_suite(report: dict[str, Any]) -> None:
    print("Running runtime/baseline/memory scaling suite ...", flush=True)
    perf_dir = WORK / "performance"
    generate_fixture(perf_dir, "--seed", "707", "--rounds", "64", "--stations", "24",
                     "--batches", "4", "--delay-count", "0", "--no-drift")
    diag_times = []
    base_times = []
    diag_result = None
    for index in range(3):
        diag_result, elapsed, _, _peak_rss = diagnose(perf_dir, f"perf_result_{index}.json")
        diag_times.append(elapsed)
        baseline_result, base_elapsed = baseline(perf_dir, f"perf_baseline_{index}.json")
        base_times.append(base_elapsed)
    diag_median = statistics.median(diag_times)
    base_median = statistics.median(base_times)
    runtime_ratio = diag_median / base_median
    perf_rss_kb = int(diag_result["runtime"]["peak_rss_kb"])

    memory_base_dir = WORK / "memory_base_r24"
    generate_fixture(
        memory_base_dir, "--seed", "707", "--rounds", "24", "--stations", "12",
        "--batches", "1", "--delay-slices", "agri_buffer|night", "--delay-ms", "180000",
        "--delay-impact", "8", "--drift-site", "core_marsh", "--change-round", "13",
        "--drift-delta", "0.05",
    )
    _, _, _, rss_base_external = diagnose(
        memory_base_dir, "memory_base_result.json", measure_peak=True
    )
    memory_double_dir = WORK / "memory_double_r48"
    generate_fixture(
        memory_double_dir, "--seed", "707", "--rounds", "48", "--stations", "12",
        "--batches", "1", "--delay-slices", "agri_buffer|night", "--delay-ms", "180000",
        "--delay-impact", "8", "--drift-site", "core_marsh", "--change-round", "25",
        "--drift-delta", "0.05",
    )
    _, _, _, rss_double_external = diagnose(
        memory_double_dir, "memory_double_result.json", measure_peak=True
    )
    rss_base = int(rss_base_external or perf_rss_kb)
    rss_double = int(rss_double_external or perf_rss_kb)
    memory_growth_ratio = rss_double / max(rss_base, 1)
    timing_peak_rss_kb = report["suites"].get("determinism", {}).get("timing_peak_rss_kb", 0)
    memory_limit_pass = (rss_base <= 122880 and rss_double <= 122880 and
                         timing_peak_rss_kb <= 122880)
    growth_pass = memory_growth_ratio <= 1.2
    ratio_pass = runtime_ratio <= 3.0
    suite = {
        "diagnostic_median_external_s": diag_median,
        "baseline_median_external_s": base_median,
        "runtime_ratio_to_baseline": runtime_ratio,
        "runtime_ratio_pass": ratio_pass,
        "performance_internal_rss_kb": perf_rss_kb,
        "rss_base_kb": rss_base,
        "rss_double_rounds_kb": rss_double,
        "timing_large_corpus_peak_rss_kb": timing_peak_rss_kb,
        "memory_growth_ratio": memory_growth_ratio,
        "memory_limit_pass": memory_limit_pass,
        "memory_growth_pass": growth_pass,
        "pass": ratio_pass and memory_limit_pass and growth_pass,
    }
    report["suites"]["resources"] = suite
    print(f"  resources: diag/base={runtime_ratio:.2f}x, RSS {rss_base}->{rss_double} KiB "
          f"(growth {memory_growth_ratio:.2f}), limit={memory_limit_pass}", flush=True)
    if not suite["pass"]:
        raise AcceptanceFailure(f"resource suite failed: {suite}")


def emit_demo_and_report(report: dict[str, Any]) -> None:
    demo_dir = ROOT / "examples" / "quarterly_wetland_demo"
    if demo_dir.exists():
        shutil.rmtree(demo_dir)
    generate_fixture(
        demo_dir, "--seed", "20261210", "--rounds", "24", "--stations", "10",
        "--delay-slices", "riparian_forest|night", "--delay-ms", "180000",
        "--delay-impact", "8", "--delay-min-recovery", "0.58",
        "--drift-site", "core_marsh", "--change-round", "13", "--drift-delta", "0.05",
    )
    result, _, output, _peak_rss = diagnose(demo_dir, "quarterly_diagnostic.json")
    baseline(demo_dir, "full_order_baseline.json")
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report["demo_result"] = {
        "directory": str(demo_dir.relative_to(ROOT)),
        "output": str(output.relative_to(ROOT)),
        "events": result["drift_events"],
        "recollect": result["recollect_list"],
        "runtime": result["runtime"],
    }
    report["passed"] = all(
        suite.get("pass", False) for suite in report["suites"].values()
    )
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                           encoding="utf-8")
    print(f"Acceptance report: {REPORT_PATH}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true", help="run scripts/build.sh before acceptance")
    parser.add_argument("--skip-resource-timing", action="store_true", help="not used by default")
    args = parser.parse_args()

    required_binaries = [BIN / "acoustic_diagnose", BIN / "acoustic_baseline",
                         BIN / "acoustic_gen", BIN / "acoustic_tests"]
    missing = [str(path) for path in required_binaries if not path.exists()]
    if args.build or missing:
        build_script = ROOT / "scripts" / "build.sh"
        completed = run_command(["bash", str(build_script)], timeout=600)
        require_ok(completed, "build")
        missing = [str(path) for path in required_binaries if not path.exists()]
    if missing:
        print("Build outputs still missing after build: " + ", ".join(missing), file=sys.stderr)
        return 2

    WORK.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": "wetland-acoustic-acceptance-v1",
        "root": str(ROOT),
        "thresholds": {
            "regular_scheme_relative": 0.05,
            "degraded_scheme_relative": 0.07,
            "max_abs_bias_pp": 1.5,
            "median_abs_bias_pp": 0.5,
            "drift_hit_rate": 0.80,
            "control_false_drift": 0,
            "slice_agreement": 0.85,
            "stable_coverage": 0.90,
            "runtime_ratio_to_baseline": 3.0,
            "rss_limit_kb": 122880,
            "memory_growth_ratio": 1.2,
            "timing_spread_ratio": 0.15,
            "degraded_drift_hit_rate": 0.70,
        },
        "suites": {},
    }
    try:
        test_completed = run_command([str(BIN / "acoustic_tests")], timeout=120)
        require_ok(test_completed, "GoogleTest")
        report["gtest"] = {"returncode": 0, "output_tail": test_completed.stdout[-2000:]}

        check_control_suite(report)
        run_drift_suite(report)
        run_degraded_suite(report)
        run_edge_suite(report)
        run_determinism_suite(report)
        run_resource_suite(report)
        emit_demo_and_report(report)
    except AcceptanceFailure as error:
        report["passed"] = False
        report["error"] = str(error)
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                               encoding="utf-8")
        print(f"ACCEPTANCE FAILED: {error}", file=sys.stderr)
        return 1

    print("ACCEPTANCE PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
