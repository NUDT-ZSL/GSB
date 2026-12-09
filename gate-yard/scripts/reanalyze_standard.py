#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ANALYZER = os.path.join(ROOT, "scripts", "analyze_results.py")
EVALUATOR = os.path.join(ROOT, "scripts", "evaluate_comparison.py")


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def reanalyze_case(case_dir, warmup_seconds=20.0, window_seconds=100.0):
    case_dir = os.path.abspath(case_dir)
    repair_path = os.path.join(case_dir, "repair-event.json")
    baseline_path = os.path.join(case_dir, "baseline-metrics.json")
    csv_path = os.path.join(case_dir, "client-requests.csv")
    summary_path = os.path.join(case_dir, "client-summary.json")
    cpu_path = os.path.join(case_dir, "cpu.csv")
    fixed_path = os.path.join(case_dir, "fixed-standard-metrics.json")
    comparison_path = os.path.join(case_dir, "comparison-standard.json")
    continuity_path = os.path.join(case_dir, "repair-continuity.json")

    event = load(repair_path)
    repair_ns = int(event["repair_effective_mono_ns"])
    start_ns = repair_ns + int(warmup_seconds * 1_000_000_000)
    end_ns = start_ns + int(window_seconds * 1_000_000_000)

    command = [
        sys.executable, ANALYZER, "--csv", csv_path, "--summary", summary_path,
        "--cpu-csv", cpu_path, "--output", fixed_path,
        "--label", os.path.basename(case_dir) + "-fixed-standard-window",
        "--window-start-mono-ns", str(start_ns), "--window-end-mono-ns", str(end_ns),
    ]
    analyzed = subprocess.run(command, text=True, capture_output=True, check=False)
    if analyzed.returncode != 0:
        print(analyzed.stdout)
        print(analyzed.stderr, file=sys.stderr)
        raise RuntimeError(f"analyze failed for {case_dir}")

    evaluation = subprocess.run([
        sys.executable, EVALUATOR, "--baseline", baseline_path,
        "--fixed", fixed_path, "--continuity", continuity_path,
        "--output", comparison_path,
    ], text=True, capture_output=True, check=False)
    if evaluation.stdout:
        print(evaluation.stdout)
    if evaluation.returncode != 0 and evaluation.stderr:
        print(evaluation.stderr, file=sys.stderr)
    comparison = load(comparison_path)
    result = {
        "case_dir": case_dir,
        "comparison_pass": comparison["pass"],
        "fixed_standard_window": {"start_mono_ns": start_ns, "end_mono_ns": end_ns},
        "ratios": comparison["ratios"],
        "baseline": comparison["baseline"],
        "fixed": comparison["fixed"],
        "comparison": comparison_path,
    }
    output_result = os.path.join(case_dir, "standard-result.json")
    with open(output_result, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "case": os.path.basename(case_dir),
        "pass": comparison["pass"],
        "qps_ratio": comparison["ratios"]["query_qps_fixed_over_baseline"],
        "cpu_ratio": comparison["ratios"]["machine_cpu_fixed_over_baseline"],
        "fixed_p99_ms": comparison["fixed"]["p99_ms"],
        "fixed_max_ms": comparison["fixed"]["max_ms"],
        "result": output_result,
    }, ensure_ascii=False, indent=2))
    return comparison["pass"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case_dirs", nargs="*")
    parser.add_argument("--root")
    parser.add_argument("--warmup-seconds", type=float, default=20.0)
    parser.add_argument("--window-seconds", type=float, default=100.0)
    args = parser.parse_args()
    case_dirs = list(args.case_dirs)
    if args.root:
        for name in os.listdir(args.root):
            path = os.path.join(args.root, name)
            if os.path.isdir(path) and os.path.exists(os.path.join(path, "repair-event.json")):
                case_dirs.append(path)
    all_pass = True
    for case_dir in case_dirs:
        all_pass = reanalyze_case(case_dir, args.warmup_seconds, args.window_seconds) and all_pass
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
