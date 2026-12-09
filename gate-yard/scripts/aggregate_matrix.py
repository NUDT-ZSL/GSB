#!/usr/bin/env python3
import argparse
import json
import os


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def row_for_case(root, name):
    path = os.path.join(root, name, "campaign-result.json")
    result = load(path)
    if result is None:
        return {"case": name, "available": False, "path": path}
    comparison = result.get("comparison") or {}
    return {
        "case": name,
        "available": True,
        "pass": result.get("comparison_pass"),
        "client_return_code": result.get("client_return_code"),
        "evaluator_return_code": result.get("evaluator_return_code"),
        "baseline_qps": result["baseline"]["qps"],
        "baseline_p99_ms": result["baseline"]["p99_ms"],
        "baseline_max_ms": result["baseline"]["max_ms"],
        "baseline_cpu_pct": (result["baseline"].get("cpu") or {}).get("machine_cpu_pct_avg"),
        "fixed_qps": result["fixed"]["qps"],
        "fixed_p99_ms": result["fixed"]["p99_ms"],
        "fixed_max_ms": result["fixed"]["max_ms"],
        "fixed_cpu_pct": (result["fixed"].get("cpu") or {}).get("machine_cpu_pct_avg"),
        "qps_ratio": (comparison.get("ratios") or {}).get("query_qps_fixed_over_baseline"),
        "cpu_ratio": (comparison.get("ratios") or {}).get("machine_cpu_fixed_over_baseline"),
        "reset_count": result["counters"]["reset_count"],
        "interrupt_count": result["counters"]["interrupt_count"],
        "mismatch_count": result["counters"]["mismatch_count"],
        "overlap_requests": result["continuity"].get("overlapping_requests"),
        "overlap_verified": result["continuity"].get("all_verified"),
        "result_path": path,
    }


def markdown(rows):
    headers = [
        ("case", "Case"), ("pass", "Pass"), ("baseline_p99_ms", "Base p99 ms"),
        ("fixed_p99_ms", "Fix p99 ms"), ("fixed_max_ms", "Fix max ms"),
        ("baseline_qps", "Base QPS"), ("fixed_qps", "Fix QPS"),
        ("qps_ratio", "QPS ratio"), ("baseline_cpu_pct", "Base CPU %"),
        ("fixed_cpu_pct", "Fix CPU %"), ("cpu_ratio", "CPU ratio"),
        ("reset_count", "Reset"), ("interrupt_count", "Interrupt"),
        ("mismatch_count", "Mismatch"),
    ]
    lines = ["# Matrix Summary", "", "| " + " | ".join(label for _, label in headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        values = []
        for key, _ in headers:
            value = row.get(key)
            if isinstance(value, float):
                value = round(value, 4)
            values.append(str(value))
        lines.append("| " + " | ".join(values) + " |")
    lines.append("")
    lines.append("Limits: fixed query p99 <= 200 ms; max <= 800 ms; fixed QPS >= 90% baseline; "
                 "machine CPU <= 130% baseline; reset/interrupt/mismatch = 0.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--output")
    parser.add_argument("--markdown")
    parser.add_argument("--cases", nargs="*", default=[
        "S0-default-c32-r05",
        "S1-duration300-c16-r02",
        "S2-duration240-c64-r10",
        "S3-duration360-c48-r20",
    ])
    args = parser.parse_args()
    rows = [row_for_case(args.root, name) for name in args.cases]
    summary = {"cases": rows, "all_pass": all(row.get("pass") is True for row in rows)}
    text = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as handle:
            handle.write(markdown(rows))
    print(text)


if __name__ == "__main__":
    main()
