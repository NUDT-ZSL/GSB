"""Command-line entry point for generation, correctness, boundary and benchmark."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .boundary import run_boundary_suite
from .generator import DEFAULT_SEED, generate_corpus, write_benchmark_corpus
from .ledger import (
    write_document_account_markdown,
    write_parameter_index_csv,
    write_anchor_records,
    write_cross_scheme_csv,
    write_event_csv,
    write_json,
    write_jsonl,
)
from .parser import StreamParser
from .reference import compare_events, reference_corpus
from .schemes import SCHEME_NAMES, iter_scheme_chunks
from .verify import verify_event_coordinates, verify_scheme_stability

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run_scheme(data: bytes, scheme: str, seed: int) -> dict[str, Any]:
    parser = StreamParser(coalesce_bytes=1, collect_events=True, collect_documents=True)
    for chunk in iter_scheme_chunks(data, scheme, seed):
        parser.feed(chunk)
    summary = parser.close()
    return {
        "summary": summary,
        "events": parser.events,
        "documents": parser.documents,
    }


def _write_scheme_ledger(
    ledger_dir: Path,
    scheme: str,
    data: bytes,
    result: dict[str, Any],
) -> dict[str, int]:
    events = result["events"]
    documents = result["documents"]
    counts = {
        "events": write_jsonl(ledger_dir / f"events_{scheme}.jsonl", events),
        "documents": write_jsonl(ledger_dir / f"docs_{scheme}.jsonl", documents),
        "anchors": write_anchor_records(ledger_dir / f"anchors_{scheme}.jsonl", data, events),
        "csv_events": write_event_csv(ledger_dir / f"events_{scheme}.csv", events),
    }
    return counts


def run_correctness(
    docs: int = 500,
    seed: int = DEFAULT_SEED,
    ledger_dir: str | Path = "artifacts/ledger/acceptance",
    fault_rate: float = 0.08,
) -> dict[str, Any]:
    ledger_path = Path(ledger_dir)
    ledger_path.mkdir(parents=True, exist_ok=True)
    corpus = generate_corpus(docs=docs, seed=seed, fault_rate=fault_rate)
    raw_path = ledger_path / "fabric_corpus.bin"
    raw_path.write_bytes(corpus.data)
    write_json(ledger_path / "corpus_manifest.json", corpus.summary())
    write_jsonl(ledger_path / "corpus_documents.jsonl", corpus.documents)

    reference = reference_corpus(corpus)
    reference_events = reference["events"]

    scheme_results: dict[str, dict[str, Any]] = {}
    scheme_differences: dict[str, list[dict[str, Any]]] = {}
    scheme_identical: dict[str, bool] = {}

    whole_result = _run_scheme(corpus.data, "whole", seed)
    scheme_results["whole"] = whole_result
    whole_differences = compare_events(whole_result["events"], reference_events)
    scheme_differences["whole"] = whole_differences
    scheme_identical["whole"] = not whole_differences

    for scheme in SCHEME_NAMES:
        result = _run_scheme(corpus.data, scheme, seed)
        scheme_results[scheme] = result
        differences = compare_events(result["events"], reference_events)
        scheme_differences[scheme] = differences
        scheme_identical[scheme] = not differences

    reference_coordinate_check = verify_event_coordinates(corpus.data, reference_events)
    stability_check = verify_scheme_stability(
        corpus.data,
        {scheme: result["events"] for scheme, result in scheme_results.items()},
        reference_events,
    )

    write_jsonl(ledger_path / "events_whole.jsonl", reference_events)
    write_jsonl(ledger_path / "docs_whole.jsonl", reference["documents"])
    write_anchor_records(ledger_path / "anchors_whole.jsonl", corpus.data, reference_events)
    write_event_csv(ledger_path / "events_whole.csv", reference_events)

    for scheme in SCHEME_NAMES:
        _write_scheme_ledger(ledger_path, scheme, corpus.data, scheme_results[scheme])

    write_cross_scheme_csv(
        ledger_path / "cross_scheme_compare.csv",
        reference_events,
        {scheme: scheme_results[scheme]["events"] for scheme in SCHEME_NAMES},
        SCHEME_NAMES,
    )
    write_document_account_markdown(
        ledger_path / "DOCUMENT_ACCOUNT.md",
        corpus.documents,
        reference["documents"],
    )
    parameter_index_count = write_parameter_index_csv(
        ledger_path / "parameter_index.csv", reference_events
    )

    errors = [event for event in reference_events if event.get("error_code") is not None]
    unanchored = [event for event in errors if int(event.get("byte_start", -1)) < 0]
    violations: list[dict[str, Any]] = []
    for scheme, differences in scheme_differences.items():
        if differences:
            violations.append({"scheme": scheme, "difference_count": len(differences), "sample": differences[:3]})
    if reference_coordinate_check["mapping_error_count"]:
        violations.append({"scheme": "coordinates", "violations": reference_coordinate_check["mapping_violations"][:10]})
    if not stability_check["ok"]:
        violations.append({"scheme": "stability", "violations": stability_check["violations"][:10]})
    if len(unanchored) / max(1, len(errors)) > 0.02:
        violations.append({"scheme": "errors", "reason": "unanchored ratio above 2%"})

    report = {
        "tool": "fabric-stream-platform",
        "version": __version__,
        "seed": seed,
        "docs": docs,
        "total_bytes": len(corpus.data),
        "sha256": corpus.sha256,
        "total_events": len(reference_events),
        "total_documents": len(reference["documents"]),
        "total_errors": len(errors),
        "unanchored_errors": len(unanchored),
        "unanchored_error_ratio": len(unanchored) / len(errors) if errors else 0.0,
        "scheme_identical": scheme_identical,
        "scheme_event_counts": {
            scheme: result["summary"]["event_count"] for scheme, result in scheme_results.items()
        },
        "scheme_difference_counts": {
            scheme: len(differences) for scheme, differences in scheme_differences.items()
        },
        "reference_coordinate_check": reference_coordinate_check,
        "stability_check": stability_check,
        "ledger_dir": str(ledger_path),
        "parameter_index_rows": parameter_index_count,
        "violations": violations,
        "all_correctness_pass": not violations,
    }
    write_json(ledger_path / "correctness_report.json", report)
    return report


def run_boundary_command(out: str | Path = "artifacts/reports/boundary_report.json") -> dict[str, Any]:
    report = run_boundary_suite()
    out_path = Path(out)
    write_json(out_path, report)
    markdown = _boundary_markdown(report)
    md_path = out_path.with_suffix(".md")
    md_path.write_text(markdown, encoding="utf-8")
    return report


def _boundary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 四类边界输入裁决记录",
        "",
        f"固定种子：`{report['seed']}`；总判定：{'通过' if report['all_pass'] else '失败'}",
        "",
        "| 用例 | 字节数 | 整块裁决 | 逐字节裁决 | 裁决一致 | 事件一致 | 重复运行一致 |",
        "|---|---:|---|---|---|---|---|",
    ]
    labels = {
        "whitespace_only_gap": "文档间隔仅空白",
        "truncated_mid_doc": "文档中间截断",
        "single_doc": "单个文档",
        "zero_doc": "零文档/仅空白",
    }
    for name, case in report["cases"].items():
        lines.append(
            f"| {labels.get(name, name)} | {case['bytes']} | `{case['whole_verdict']}` | "
            f"`{case['strict_verdict']}` | {case['verdicts_match']} | "
            f"{case['events_identical']} | {case['deterministic_rerun']} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_generate_benchmark(
    out_dir: str | Path = "artifacts/bench/generated",
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    out_path = Path(out_dir)
    manifests = {}
    for name, target_bytes, min_docs in (
        ("small_1mb", 1_100_000, 1_000),
        ("medium_10mb", 10_500_000, 10_000),
        ("large_100mb", 104_857_600, 5_000),
    ):
        manifests[name] = write_benchmark_corpus(
            out_path / f"fabric_stream_{name}.bin",
            target_bytes=target_bytes,
            min_docs=min_docs,
            seed=seed,
        )
    write_json(out_path / "benchmark_corpus_manifest.json", manifests)
    return manifests


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m fabric_stream.cli")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    correctness = sub.add_parser("correctness", help="Run five-scheme correctness and export ledgers")
    correctness.add_argument("--docs", type=int, default=500)
    correctness.add_argument("--seed", type=int, default=DEFAULT_SEED)
    correctness.add_argument("--ledger-dir", default="artifacts/ledger/acceptance")
    correctness.add_argument("--fault-rate", type=float, default=0.08)

    boundary = sub.add_parser("boundary", help="Run four boundary cases")
    boundary.add_argument("--out", default="artifacts/reports/boundary_report.json")

    generate_bench = sub.add_parser("generate-bench", help="Generate multi-scale benchmark corpora")
    generate_bench.add_argument("--out-dir", default="artifacts/bench/generated")
    generate_bench.add_argument("--seed", type=int, default=DEFAULT_SEED)

    benchmark = sub.add_parser("benchmark", help="Run isolated throughput/RSS matrix")
    benchmark.add_argument("--json-out", default="artifacts/bench/performance_report.json")
    benchmark.add_argument("--md-out", default="artifacts/bench/performance_report.md")
    benchmark.add_argument("--quick", action="store_true", help="Run only large key rows")

    acceptance = sub.add_parser("acceptance", help="Run correctness 500 docs and boundary suite")
    acceptance.add_argument("--ledger-dir", default="artifacts/ledger/acceptance")
    acceptance.add_argument("--seed", type=int, default=DEFAULT_SEED)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "correctness":
        report = run_correctness(
            docs=args.docs,
            seed=args.seed,
            ledger_dir=args.ledger_dir,
            fault_rate=args.fault_rate,
        )
        print(json.dumps({k: report[k] for k in (
            "seed", "docs", "total_bytes", "total_events", "total_errors",
            "scheme_identical", "scheme_difference_counts", "all_correctness_pass",
            "ledger_dir",
        )}, ensure_ascii=False, indent=2))
        return 0 if report["all_correctness_pass"] else 1

    if args.command == "boundary":
        report = run_boundary_command(args.out)
        print(json.dumps({"all_pass": report["all_pass"], "cases": {
            name: {"verdict": case["strict_verdict"], "pass": case["pass"]}
            for name, case in report["cases"].items()
        }}, ensure_ascii=False, indent=2))
        return 0 if report["all_pass"] else 1

    if args.command == "generate-bench":
        manifests = run_generate_benchmark(args.out_dir, args.seed)
        print(json.dumps(manifests, ensure_ascii=False, indent=2))
        return 0

    if args.command == "benchmark":
        from .benchmark import default_matrix, evaluate_performance, run_isolated_row

        matrix = default_matrix(include_strict=not args.quick)
        if args.quick:
            matrix = [
                spec for spec in matrix
                if spec["batch"] == "large_100mb"
                and spec["label"] in {
                    "whole_64k_blocks",
                    "byte_calls_coalesced_64k",
                    "byte_iterable_coalesced_64k",
                }
            ]
        rows = []
        for index, spec in enumerate(matrix, 1):
            print(f"[{index}/{len(matrix)}] {spec['batch']} {spec['label']}", file=sys.stderr, flush=True)
            rows.append(run_isolated_row(spec))
        evaluation = evaluate_performance(rows)
        report = {
            "seed": DEFAULT_SEED,
            "generated_by": "fabric_stream.cli.benchmark",
            "measurement": "Each row runs in a fresh subprocess; RSS is Linux ru_maxrss/VmHWM in MB.",
            "rows": rows,
            "evaluation": evaluation,
        }
        json_out = Path(args.json_out)
        md_out = Path(args.md_out)
        write_json(json_out, report)
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(_benchmark_markdown(report), encoding="utf-8")
        print(json.dumps(evaluation, ensure_ascii=False, indent=2))
        return 0 if evaluation["all_pass"] else 1

    if args.command == "acceptance":
        correctness = run_correctness(ledger_dir=args.ledger_dir, seed=args.seed)
        boundary = run_boundary_command(PROJECT_ROOT / "artifacts/reports/boundary_report.json")
        acceptance_report = {
            "seed": args.seed,
            "correctness_pass": correctness["all_correctness_pass"],
            "boundary_pass": boundary["all_pass"],
            "correctness_summary": {
                "docs": correctness["docs"],
                "total_bytes": correctness["total_bytes"],
                "total_events": correctness["total_events"],
                "total_errors": correctness["total_errors"],
                "scheme_identical": correctness["scheme_identical"],
                "unanchored_error_ratio": correctness["unanchored_error_ratio"],
            },
            "boundary_cases": {
                name: {
                    "whole_verdict": case["whole_verdict"],
                    "strict_verdict": case["strict_verdict"],
                    "events_identical": case["events_identical"],
                    "deterministic_rerun": case["deterministic_rerun"],
                    "pass": case["pass"],
                }
                for name, case in boundary["cases"].items()
            },
            "all_pass": correctness["all_correctness_pass"] and boundary["all_pass"],
            # Requirement-oriented top-level fields for direct acceptance checks.
            "docs": correctness["docs"],
            "total_bytes": correctness["total_bytes"],
            "total_events": correctness["total_events"],
            "total_errors": correctness["total_errors"],
            "requirement_1_five_schemes_identical": all(
                correctness["scheme_identical"][scheme] for scheme in SCHEME_NAMES
            ),
            "scheme_identical": {
                scheme: correctness["scheme_identical"][scheme] for scheme in SCHEME_NAMES
            },
            "requirement_2_byte_char_mapping_ok": (
                correctness["reference_coordinate_check"]["mapping_error_count"] == 0
                and correctness["stability_check"]["ok"]
            ),
            "requirement_3_unanchored_error_ratio": correctness["unanchored_error_ratio"],
            "requirement_3_unanchored_le_2pct": correctness["unanchored_error_ratio"] <= 0.02,
            "requirement_5_boundary_all_match": boundary["all_pass"],
            "boundary_cases_compact": {
                name: {
                    "whole_verdict": case["whole_verdict"],
                    "strict_verdict": case["strict_verdict"],
                    "events_identical": case["events_identical"],
                    "deterministic_rerun": case["deterministic_rerun"],
                }
                for name, case in boundary["cases"].items()
            },
            "violations": correctness["violations"]
            + [{"boundary_case": name} for name, case in boundary["cases"].items() if not case["pass"]],
        }
        write_json(PROJECT_ROOT / "artifacts/reports/acceptance.json", acceptance_report)
        print(json.dumps(acceptance_report, ensure_ascii=False, indent=2))
        return 0 if acceptance_report["all_pass"] else 1

    return 1


def _benchmark_markdown(report: dict[str, Any]) -> str:
    evaluation = report["evaluation"]
    lines = [
        "# 吞吐与峰值常驻内存观测记录",
        "",
        "所有配置在独立子进程运行；峰值 RSS 取 Linux `ru_maxrss` 与 `/proc/self/status` `VmHWM` 的较大值（MB）。",
        "`byte_calls` 表示外部逐字节调用 `feed_byte`，内部按 `coalesce_bytes` 聚合；`byte_iterable` 是等价字节源快路径。",
        "验收口径为 100 MB 批次上 `byte_calls_coalesced_64k` / `whole_64k_blocks` ≥ 0.70，且逐字节路径峰值 RSS ≤ 128 MB。",
        "",
        "| 批次 | 模式 | 内部窗口 | 外部块 | 字节数 | 文档数 | 事件数 | 耗时(s) | 吞吐(MB/s) | 吞吐比 | 峰值RSS(MB) | 裁决 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    whole_tp = {
        row["batch"]: row["throughput_mbps"]
        for row in report["rows"]
        if row["label"] == "whole_64k_blocks"
    }
    for row in report["rows"]:
        baseline = whole_tp.get(row["batch"])
        ratio = f"{row['throughput_mbps'] / baseline:.3f}" if baseline else "1.000"
        lines.append(
            f"| {row['batch']} | {row['label']} | {row['coalesce_bytes']} | {row['external_chunk']} | "
            f"{row['total_bytes']} | {row['docs']} | {row['events']} | {row['elapsed_s']} | "
            f"{row['throughput_mbps']} | {ratio} | {row['peak_rss_mb']} | {row['verdict']} |"
        )
    lines.extend(
        [
            "",
            "## 验收判定",
            "",
            f"- 100 MB 字节数：{evaluation['large_batch_bytes']}（≥100,000,000：{evaluation['bytes_at_least_100mb']}）",
            f"- 文档数：{evaluation['large_batch_docs']}（≥5,000：{evaluation['docs_at_least_5000']}）",
            f"- 严格逐字节调用吞吐比：{evaluation['acceptance_byte_calls_ratio']}（阈值 0.70：{evaluation['throughput_pass']}）",
            f"- 字节源快路径吞吐比：{evaluation['optimized_byte_iterable_ratio']}",
            f"- 相对单块一次性投喂基准的严格逐字节吞吐比：{evaluation.get('acceptance_byte_calls_vs_whole_once_ratio', '未测量')}",
            f"- 逐字节路径峰值 RSS：{evaluation['peak_byte_rss_mb']} MB（上限 128 MB：{evaluation['memory_pass']}）",
            f"- 总判定：{'通过' if evaluation['all_pass'] else '未通过'}",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
