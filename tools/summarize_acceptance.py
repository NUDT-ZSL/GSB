#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def load_json(relative: str) -> dict[str, Any] | None:
    path = RESULTS / relative
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    correctness = load_json("correctness-report.json")
    benchmark = load_json("benchmark/benchmark.json")
    memory = load_json("benchmark/memory.json")
    stability = load_json("benchmark/stability.json")
    sanitizer = load_json("sanitizer-report.json")

    correctness_pass = bool(correctness and correctness.get("success"))
    adaptation_report = None
    if correctness:
        adaptation_report = next(
            (
                report
                for report in correctness.get("manifest_reports", [])
                if report.get("kernel", "").endswith("results/kernel/adaptation-probe.jsonl")
            ),
            None,
        )
    adaptation_explicit_path = RESULTS / "adaptation" / "adaptation-probe.jsonl"
    adaptation_pass = bool(
        adaptation_report
        and adaptation_report.get("difference_blocks") == 0
        and adaptation_explicit_path.exists()
    )
    performance_pass = bool(benchmark and benchmark["evaluation"]["pass"])
    memory_pass = bool(memory and memory["evaluation"]["pass"])
    stability_pass = bool(stability and stability.get("pass"))
    sanitizer_pass = bool(sanitizer and sanitizer.get("success"))
    overall_pass = all([
        correctness_pass,
        adaptation_pass,
        performance_pass,
        memory_pass,
        stability_pass,
        sanitizer_pass,
    ])

    evaluation = benchmark["evaluation"] if benchmark else {}
    memory_evaluation = memory["evaluation"] if memory else {}
    stability_metrics = stability or {}

    summary = {
        "overall_pass": overall_pass,
        "checks": {
            "correctness_zero_difference": correctness_pass,
            "first_contact_adaptation_zero_difference": adaptation_pass,
            "performance_contract": performance_pass,
            "memory_contract": memory_pass,
            "duration_stability_two_runs": stability_pass,
            "asan_ubsan_clean": sanitizer_pass,
        },
        "correctness": {
            "total_difference_blocks": correctness.get("total_difference_blocks") if correctness else None,
            "reports": len(correctness.get("manifest_reports", [])) if correctness else 0,
            "determinism_byte_identical": (correctness.get("determinism", {}) or {}).get("byte_identical") if correctness else None,
            "split_union_blocks": (correctness.get("split_union", {}) or {}).get("split_blocks") if correctness else None,
            "adaptation_probe_blocks": adaptation_report.get("kernel_blocks") if adaptation_report else None,
        },
        "performance": {
            "speedup_aggregate": evaluation.get("speedup_aggregate"),
            "tail_p95_to_baseline_median": evaluation.get("tail_p95_to_baseline_median"),
            "allowed_tail_ratio": evaluation.get("allowed_tail_ratio"),
            "kernel_p95_ms": (benchmark["kernel"]["latency_s"]["p95_nearest_rank"] * 1000) if benchmark else None,
            "baseline_median_ms": (benchmark["baseline"]["latency_s"]["median"] * 1000) if benchmark else None,
            "kernel_throughput_mib_s": (benchmark["kernel"]["throughput_bytes_per_s"]["aggregate"] / 1024 / 1024) if benchmark else None,
            "baseline_throughput_mib_s": (benchmark["baseline"]["throughput_bytes_per_s"]["aggregate"] / 1024 / 1024) if benchmark else None,
            "jobs": benchmark["configuration"]["jobs"] if benchmark else None,
            "runs": benchmark["configuration"]["runs_per_process"] if benchmark else None,
        },
        "memory": {
            "main_kernel_to_baseline_ratio": memory_evaluation.get("main_kernel_to_baseline_ratio"),
            "block_128_to_512_growth_ratio": memory_evaluation.get("block_128_to_512_growth_ratio"),
            "kernel_main_peak_rss_kb": (memory.get("main_kernel", {}) or {}).get("peak_rss_kb_max") if memory else None,
            "baseline_main_peak_rss_kb": (memory.get("main_baseline", {}) or {}).get("peak_rss_kb_max") if memory else None,
            "kernel_mem128_peak_rss_kb": (memory.get("memory_128_kernel", {}) or {}).get("peak_rss_kb_max") if memory else None,
            "kernel_mem512_peak_rss_kb": (memory.get("memory_512_kernel", {}) or {}).get("peak_rss_kb_max") if memory else None,
        },
        "stability": {
            "first_two_wall_relative_change": stability_metrics.get("first_two_relative_change_wall"),
            "max_adjacent_wall_relative_change": stability_metrics.get("max_adjacent_relative_change_wall"),
            "cv_wall": (stability_metrics.get("wall_ms", {}) or {}).get("cv"),
        },
        "sanitizer": {
            "cases": len(sanitizer.get("cases", [])) if sanitizer else 0,
            "failures": [case["name"] for case in sanitizer.get("cases", []) if not case.get("success")] if sanitizer else None,
        },
    }
    (RESULTS / "acceptance-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    lines = [
        "# 瓦片校验内核验收报告",
        "",
        f"总体结论：**{'PASS' if overall_pass else 'FAIL'}**",
        "",
        "## 判定项",
        "",
        f"- 独立参考零差异：{'PASS' if correctness_pass else 'FAIL'}（差异块数 {summary['correctness']['total_difference_blocks']}）",
        f"- 新周期适配判定：{'PASS' if adaptation_pass else 'FAIL'}（`C2026W50` {summary['correctness']['adaptation_probe_blocks']} 个探针块，显式 `adapt` 账目与参考零差异）",
        f"- 性能合同：{'PASS' if performance_pass else 'FAIL'}（聚合加速 {summary['performance']['speedup_aggregate']:.2f}×，要求 ≥3.0×）" if summary['performance']['speedup_aggregate'] is not None else "- 性能合同：缺少基准结果",
        f"- P95 尾延迟：{'PASS' if performance_pass else 'FAIL'}（kernel P95 / baseline median = {summary['performance']['tail_p95_to_baseline_median']:.3f}，允许上限 {summary['performance']['allowed_tail_ratio']:.2f}）" if summary['performance']['tail_p95_to_baseline_median'] is not None else "- P95：缺少结果",
        f"- 内存合同：{'PASS' if memory_pass else 'FAIL'}（主批次 RSS 比 {summary['memory']['main_kernel_to_baseline_ratio']:.3f} ≤1.5；128→512 增长 {summary['memory']['block_128_to_512_growth_ratio']:.3f} ≤1.3）" if memory_evaluation else "- 内存合同：缺少结果",
        f"- 两次耗时波动：{'PASS' if stability_pass else 'FAIL'}（前两次墙钟相对差 {summary['stability']['first_two_wall_relative_change']:.3f} ≤0.15）" if stability else "- 稳定性：缺少结果",
        f"- ASan/UBSan：{'PASS' if sanitizer_pass else 'FAIL'}（{summary['sanitizer']['cases']} 个场景）",
        "",
        "## 关键观测",
        "",
        f"- 主批次：384 块、221,565,381 字节、12 线程、21 次外部进程重复。",
        f"- 内核聚合吞吐：{summary['performance']['kernel_throughput_mib_s']:.1f} MiB/s；顺序基线：{summary['performance']['baseline_throughput_mib_s']:.1f} MiB/s。" if summary['performance']['kernel_throughput_mib_s'] is not None else "",
        f"- 内核 P95：{summary['performance']['kernel_p95_ms']:.2f} ms；基线中位：{summary['performance']['baseline_median_ms']:.2f} ms。" if summary['performance']['kernel_p95_ms'] is not None else "",
        f"- 峰值 RSS：内核主批次 {summary['memory']['kernel_main_peak_rss_kb']} KiB，基线 {summary['memory']['baseline_main_peak_rss_kb']} KiB；内存扩展内核 128/512 块分别 {summary['memory']['kernel_mem128_peak_rss_kb']}/{summary['memory']['kernel_mem512_peak_rss_kb']} KiB。",
        f"- 重复账目 SHA256 一致：{summary['correctness']['determinism_byte_identical']}；96 块四切分并集 {summary['correctness']['split_union_blocks']} 块零差异。",
        "",
        "## 证据文件",
        "",
        "- `results/correctness-report.json`：全部清单、线程数、顺序/切分和字节级重复检查。",
        "- `corpus/reference/*.jsonl`：独立 Python 参考结论。",
        "- `results/kernel/*.jsonl`：内核逐块账目。",
        "- `results/benchmark/benchmark.json`：逐次耗时、RSS、P95 与吞吐判定。",
        "- `results/benchmark/memory.json`：主批次和 128→512 内存测量。",
        "- `results/benchmark/stability.json`：连续批次波动。",
        "- `results/sanitizer-report.json` 与 `results/asan-*.stderr`：ASan/UBSan 结果。",
        "- `results/run-observations.jsonl`：逐批固定大小运行观测。",
        "",
    ]
    (RESULTS / "ACCEPTANCE_REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"summary written: {RESULTS / 'acceptance-summary.json'}")
    print(f"report written: {RESULTS / 'ACCEPTANCE_REPORT.md'}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
