#!/usr/bin/env python3
from __future__ import annotations

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "reports" / "bench"
VALIDATION = ROOT / "reports" / "validation"
OUT_JSON = ROOT / "reports" / "acceptance.json"
OUT_MD = ROOT / "reports" / "acceptance.md"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_timings(name: str) -> list[dict]:
    path = BENCH / name
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = ratio * (len(ordered) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def timing_stats(rows: list[dict]) -> dict:
    if not rows:
        return {}
    latencies_ns = [float(row["elapsed_ns"]) for row in rows]
    median_ns = statistics.median(latencies_ns)
    p95_ns = percentile(latencies_ns, 0.95)
    max_ns = max(latencies_ns)
    throughput_per_batch = [
        int(row.get("events", 0)) / (float(row["elapsed_ns"]) / 1e9)
        for row in rows if float(row["elapsed_ns"]) > 0
    ]
    total_events = sum(int(row.get("events", 0)) for row in rows)
    total_ns = sum(latencies_ns)
    return {
        "batches": len(rows),
        "total_events": total_events,
        "median_latency_ms": median_ns / 1e6,
        "p95_latency_ms": p95_ns / 1e6,
        "max_latency_ms": max_ns / 1e6,
        "p95_over_median": p95_ns / median_ns if median_ns else None,
        "max_over_median": max_ns / median_ns if median_ns else None,
        "median_batch_throughput_events_per_s": statistics.median(throughput_per_batch),
        "aggregate_throughput_events_per_s": total_events / (total_ns / 1e9) if total_ns else 0,
    }


def summary_json(name: str) -> dict:
    path = BENCH / name
    if not path.exists():
        return {}
    return load_json(path)


def gate(name: str, passed: bool, detail: str, value=None, limit=None) -> dict:
    return {"requirement": name, "passed": bool(passed), "detail": detail,
            "value": value, "limit": limit}


def main() -> int:
    correctness_path = VALIDATION / "correctness-report.json"
    correctness = load_json(correctness_path) if correctness_path.exists() else {}

    fast_rows = load_timings("timings-fast.jsonl")
    naive_rows = load_timings("timings-naive.jsonl")
    fast = timing_stats(fast_rows)
    naive = timing_stats(naive_rows)
    fast_summary = summary_json("run-fast.json")
    naive_summary = summary_json("run-naive.json")
    repeat = summary_json("repeat.json")
    rev40 = timing_stats(load_timings("timings-rev40.jsonl"))
    maxrun = timing_stats(load_timings("timings-maxrun.jsonl"))
    mem_base_summary = summary_json("mem-base.json")
    mem_4x_summary = summary_json("mem-4x.json")
    mem_large_summary = summary_json("mem-large.json")

    ratio = (fast.get("median_batch_throughput_events_per_s", 0) /
             naive.get("median_batch_throughput_events_per_s", 1)) if naive else 0
    mem_base_kib = int(mem_base_summary.get("max_rss_kib", 0))
    mem_4x_kib = int(mem_4x_summary.get("max_rss_kib", 0))
    mem_large_kib = int(mem_large_summary.get("max_rss_kib", 0))
    memory_growth = mem_4x_kib / mem_base_kib if mem_base_kib else 0

    baseline_throughput = fast.get("median_batch_throughput_events_per_s", 0)
    rev40_drop = 1 - rev40.get("median_batch_throughput_events_per_s", 0) / baseline_throughput if baseline_throughput and rev40 else None
    maxrun_drop = 1 - maxrun.get("median_batch_throughput_events_per_s", 0) / baseline_throughput if baseline_throughput and maxrun else None

    gates = [
        gate("r1/r2 zero fragment and special-sample differences",
             correctness.get("fragment_difference_count") == 0 and
             correctness.get("special_order_errors") == 0 and
             correctness.get("special_attribution_errors") == 0 and
             not correctness.get("failed_batches"),
             f"fragment_diff={correctness.get('fragment_difference_count')}, "
             f"special_order={correctness.get('special_order_errors')}, "
             f"special_attribution={correctness.get('special_attribution_errors')}, "
             f"batches={correctness.get('batches')}",
             correctness.get("fragment_difference_count"), 0),
        gate("r3 throughput >= 2.0x naive median batch throughput",
             len(fast_rows) >= 3000 and len(naive_rows) >= 3000 and ratio >= 2.0,
             f"fast={fast.get('median_batch_throughput_events_per_s', 0):.1f} ev/s, "
             f"naive={naive.get('median_batch_throughput_events_per_s', 0):.1f} ev/s",
             round(ratio, 4), ">= 2.0"),
        gate("r4 p95 <= 2.0x median and max <= 5.0x median",
             fast.get("p95_over_median", 999) <= 2.0 and
             fast.get("max_over_median", 999) <= 5.0,
             f"p95/med={fast.get('p95_over_median'):.3f}, max/med={fast.get('max_over_median'):.3f}",
             {"p95_ratio": fast.get("p95_over_median"), "max_ratio": fast.get("max_over_median")},
             "p95<=2.0, max<=5.0"),
        gate("r5 peak RSS <= 192 MiB",
             max(mem_4x_kib, mem_large_kib) > 0 and max(mem_4x_kib, mem_large_kib) <= 196608,
             f"12k-call RSS={mem_4x_kib} KiB; single 4x batch RSS={mem_large_kib} KiB "
             f"({max(mem_4x_kib, mem_large_kib) / 1024:.1f} MiB)",
             max(mem_4x_kib, mem_large_kib), 196608),
        gate("r5 4x scale RSS growth <= 1.8x",
             mem_base_kib > 0 and memory_growth <= 1.8,
             f"3000 calls={mem_base_kib} KiB, 12000 calls={mem_4x_kib} KiB, "
             f"growth={memory_growth:.3f}x; single 4x batch={mem_large_kib} KiB",
             round(memory_growth, 4), "<= 1.8"),
        gate("r6 repeated fixed batch byte/field consistency and 3000-call probe",
             repeat.get("mismatches") == 0 and
             correctness.get("repeat", {}).get("json_identical") is True and
             correctness.get("ledger", {}).get("readback_mismatches") == 0,
             f"repeat3000_mismatches={repeat.get('mismatches')}, "
             f"deterministic={correctness.get('repeat', {}).get('json_identical')}, "
             f"ledger_readback_mismatches={correctness.get('ledger', {}).get('readback_mismatches')}",
             repeat.get("mismatches"), 0),
        gate("r7 rev40 correctness and throughput drop <= 45%",
             correctness.get("fragment_difference_count") == 0 and
             rev40_drop is not None and rev40_drop <= 0.45 and
             rev40.get("batches", 0) >= 300,
             f"rev40 throughput drop={rev40_drop:.1%}, batches={rev40.get('batches')}",
             round(rev40_drop, 4) if rev40_drop is not None else None, "<= 0.45"),
        gate("r7 maxrun64 correctness and throughput drop <= 45%",
             correctness.get("fragment_difference_count") == 0 and
             maxrun_drop is not None and maxrun_drop <= 0.45 and
             maxrun.get("batches", 0) >= 300,
             f"maxrun throughput drop={maxrun_drop:.1%}, batches={maxrun.get('batches')}",
             round(maxrun_drop, 4) if maxrun_drop is not None else None, "<= 0.45"),
    ]

    report = {
        "overall_passed": all(item["passed"] for item in gates),
        "gates": gates,
        "correctness": correctness,
        "performance": {"fast": fast, "naive": naive, "throughput_ratio": ratio},
        "repeat_3000": repeat,
        "extreme": {"rev40": rev40, "rev40_throughput_drop": rev40_drop,
                    "maxrun64": maxrun, "maxrun_throughput_drop": maxrun_drop},
        "memory": {"base_rss_kib": mem_base_kib, "scale4_rss_kib": mem_4x_kib,
                   "growth_ratio": memory_growth,
                   "single_large_batch_rss_kib": mem_large_kib,
                   "fast_bench_max_rss_kib": fast_summary.get("max_rss_kib"),
                   "naive_bench_max_rss_kib": naive_summary.get("max_rss_kib")},
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = ["# 验收实测报告", "", f"总体结论：{'通过' if report['overall_passed'] else '未通过'}", "",
             "## 门槛", ""]
    for gate_item in gates:
        lines.append(f"- {'PASS' if gate_item['passed'] else 'FAIL'} {gate_item['requirement']} — {gate_item['detail']}")
    lines.extend(["", "## 性能中位值", "",
                   f"- Fast median latency: {fast.get('median_latency_ms', 0):.4f} ms",
                   f"- Naive median latency: {naive.get('median_latency_ms', 0):.4f} ms",
                   f"- Throughput ratio: {ratio:.3f}x",
                   f"- Fast p95/median: {fast.get('p95_over_median', 0):.3f}; max/median: {fast.get('max_over_median', 0):.3f}",
                   f"- Rev40 throughput drop: {rev40_drop if rev40_drop is None else f'{rev40_drop:.2%}'}",
                   f"- MaxRun64 throughput drop: {maxrun_drop if maxrun_drop is None else f'{maxrun_drop:.2%}'}",
                   "", "## 内存", "",
                   f"- 3000-call baseline RSS: {mem_base_kib} KiB",
                   f"- 12000-call 4x total-scale RSS: {mem_4x_kib} KiB ({mem_4x_kib / 1024:.1f} MiB)",
                   f"- Continuous-call growth: {memory_growth:.3f}x",
                   f"- Single 4x event batch RSS: {mem_large_kib} KiB", ""])
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")

    print(json.dumps({"overall_passed": report["overall_passed"],
                      "gates": [{"name": g["requirement"], "passed": g["passed"], "detail": g["detail"]}
                                for g in gates]}, ensure_ascii=False, indent=2))
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
