#!/usr/bin/env python3
"""Deterministic end-to-end acceptance checks for the LDF/1 adjudicator."""

from __future__ import annotations

import argparse
import json
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts" / "corpus"
GOLDEN_OUTPUTS = ROOT / "artifacts" / "runs" / "acceptance-work" / "outputs"
GOLDEN_CHUNKS = ROOT / "artifacts" / "runs" / "acceptance-work" / "chunks"

DATASETS: dict[str, Path] = {
    "matrix": CORPUS / "matrix" / "stream.bin",
    "same_chunk_close_error": CORPUS / "edge" / "same_chunk_close_error.bin",
    "error_before_first_close": CORPUS / "edge" / "error_before_first_close.bin",
    "residual_only_after_error": CORPUS / "edge" / "residual_only_after_error.bin",
    "truncated_escape_tail": CORPUS / "edge" / "truncated_escape_tail.bin",
    "legal_clean": CORPUS / "perf" / "legal_clean.bin",
    "stress_mixed": CORPUS / "perf" / "stress_mixed.bin",
}
SMALL_DATASETS = [
    "matrix",
    "same_chunk_close_error",
    "error_before_first_close",
    "residual_only_after_error",
    "truncated_escape_tail",
]


class Reporter:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}", flush=True)
        return bool(ok)

    def fail(self, name: str, detail: str) -> None:
        self.check(name, False, detail)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_cli(cli: Path, out_dir: Path, args: list[str], timeout: int = 240) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    command = [str(cli), "process", "--out-dir", str(out_dir), *args]
    started = time.perf_counter()
    completed = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise RuntimeError(
            f"CLI failed ({completed.returncode}): {' '.join(command)}\n"
            f"stdout={completed.stdout[-4000:]}\nstderr={completed.stderr[-4000:]}"
        )
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    summary["_external_wall_s"] = elapsed
    return summary


def bundle(run_dir: Path) -> tuple[list[Any], list[Any], list[Any]]:
    calls = read_jsonl(run_dir / "ledger.jsonl")
    dispatch = read_jsonl(run_dir / "dispatch.jsonl")
    rejected = read_jsonl(run_dir / "rejected-fragments.jsonl")
    semantic_calls = [{k: v for k, v in call.items() if k not in {"first_chunk", "decision_chunk"}}
                      for call in calls]
    semantic_dispatch = [{k: v for k, v in row.items() if k != "decision_chunk"} for row in dispatch]
    semantic_rejected = [{k: v for k, v in row.items() if k != "chunk"} for row in rejected]
    return semantic_calls, semantic_dispatch, semantic_rejected


def first_jsonl_difference(old: list[Any], new: list[Any]) -> str:
    if len(old) != len(new):
        return f"length old={len(old)} new={len(new)}"
    for index, (left, right) in enumerate(zip(old, new)):
        if left == right:
            continue
        identifier = left.get("call_id") or left.get("command_id") or left.get("index", index)
        if isinstance(left, dict) and isinstance(right, dict):
            keys = sorted(set(left) | set(right))
            for key in keys:
                if left.get(key) != right.get(key):
                    return (f"row={index} id={identifier} key={key} "
                            f"old={json.dumps(left.get(key), ensure_ascii=False)[:500]} "
                            f"new={json.dumps(right.get(key), ensure_ascii=False)[:500]}")
        return f"row={index} old={left!r} new={right!r}"
    return ""


def compare_semantic(reporter: Reporter, name: str, reference: Path, candidate: Path) -> bool:
    try:
        expected = bundle(reference)
        actual = bundle(candidate)
    except Exception as error:  # noqa: BLE001 - report and fail the check
        return reporter.check(name, False, f"cannot read outputs: {error}")
    differences = []
    for label, old, new in zip(("ledger", "dispatch", "rejected"), expected, actual):
        diff = first_jsonl_difference(old, new)
        if diff:
            differences.append(f"{label}: {diff}")
    return reporter.check(name, not differences, "; ".join(differences) or "semantic fields identical")


def compare_exact_golden(reporter: Reporter, name: str, candidate: Path, golden: Path | None) -> bool:
    if golden is None or not golden.exists():
        return True
    differences = []
    for filename in ("ledger.jsonl", "dispatch.jsonl", "rejected-fragments.jsonl"):
        old = read_jsonl(golden / filename)
        new = read_jsonl(candidate / filename)
        diff = first_jsonl_difference(old, new)
        if diff:
            differences.append(f"{filename}: {diff}")
    return reporter.check(name, not differences, "; ".join(differences) or "golden JSONL identical")


def write_chunk_plan(chunk_dir: Path, data: bytes, cuts: list[int]) -> None:
    chunk_dir.mkdir(parents=True, exist_ok=True)
    for old in chunk_dir.glob("chunk_*.bin"):
        old.unlink()
    boundaries = sorted({0, len(data), *[cut for cut in cuts if 0 < cut < len(data)]})
    plan = []
    for index, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        chunk_path = chunk_dir / f"chunk_{index:06d}.bin"
        chunk_path.write_bytes(data[start:end])
        plan.append({"index": index, "start": start, "end": end, "bytes": end - start})
    (chunk_dir / "plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")


def generate_fresh_chunks(work: Path, dataset: str, data: bytes, whole_summary: dict[str, Any]) -> None:
    base = work / "generated-chunks" / dataset
    rng = random.Random(0x4C444631 ^ len(data))
    if dataset in SMALL_DATASETS:
        cuts: list[int] = []
        offset = 0
        while offset < len(data):
            offset += rng.randint(1, 89)
            cuts.append(offset)
    else:
        cuts = []
        offset = 0
        while offset < len(data):
            offset += rng.randint(4096, 262144)
            cuts.append(offset)
    write_chunk_plan(base / "random-cut", data, cuts)

    critical: set[int] = set()
    error = whole_summary.get("error")
    tail = whole_summary.get("tail") or {}
    if error:
        critical.update([error["offset"], error["end"], error["offset"] + 1, error["end"] - 1])
    if tail.get("present"):
        critical.update([tail["offset"], tail["end"], tail["offset"] + 1, tail["end"] - 1])
    for marker in (b"\n", b"ERR\t", b"CALL\tEND", b'\\u'):
        start = 0
        while True:
            pos = data.find(marker, start)
            if pos < 0:
                break
            critical.update([pos, pos + 1, pos + len(marker)])
            start = pos + 1
    write_chunk_plan(base / "critical-cut", data, list(critical))


def existing_chunk_runs(cli: Path, work: Path, reporter: Reporter) -> list[tuple[str, Path, Path | None]]:
    runs: list[tuple[str, Path, Path | None]] = []
    if not GOLDEN_CHUNKS.exists():
        return runs
    for chunk_dir in sorted(path for path in GOLDEN_CHUNKS.rglob("*") if path.is_dir() and list(path.glob("chunk_*.bin"))):
        rel = chunk_dir.relative_to(GOLDEN_CHUNKS).parts
        if rel[0] == "matrix":
            dataset, mode = "matrix", rel[1]
            golden = GOLDEN_OUTPUTS / "matrix" / f"replay-{mode}"
        elif rel[0] == "edge" and len(rel) >= 3:
            dataset, scenario, mode = "edge-" + rel[1], rel[1], rel[2]
            dataset = scenario
            golden = GOLDEN_OUTPUTS / "edge" / scenario / f"replay-{mode}"
            if not golden.exists():
                golden = GOLDEN_OUTPUTS / "edge" / scenario / mode
        else:
            continue
        out_dir = work / "runs" / f"{dataset}-replay-{mode}"
        run_cli(cli, out_dir, ["--chunk-mode", "chunk-dir", "--chunks-dir", str(chunk_dir)])
        name = f"equivalence:{dataset}/replay-{mode}"
        compare_semantic(reporter, name, work / "runs" / f"{dataset}-whole", out_dir)
        compare_exact_golden(reporter, f"golden:{dataset}/replay-{mode}", out_dir, golden)
        runs.append((name, out_dir, golden))
    return runs


def run_performance(cli: Path, work: Path, reporter: Reporter, reps: int) -> dict[str, Any]:
    perf_root = work / "perf"
    legal_times: list[float] = []
    stress_times: list[float] = []
    max_rss = 0
    stress_account = 0
    for index in range(reps):
        legal_dir = perf_root / "legal" / f"rep-{index}"
        stress_dir = perf_root / "stress" / f"rep-{index}"
        legal_summary = run_cli(
            cli, legal_dir,
            ["--input", str(DATASETS["legal_clean"]), "--label", f"perf-legal-{index}",
             "--chunk-mode", "fixed", "--chunk-size", "1048576"],
            timeout=300,
        )
        stress_summary = run_cli(
            cli, stress_dir,
            ["--input", str(DATASETS["stress_mixed"]), "--label", f"perf-stress-{index}",
             "--chunk-mode", "fixed", "--chunk-size", "1048576"],
            timeout=300,
        )
        legal_times.append(float(legal_summary["_external_wall_s"]))
        stress_times.append(float(stress_summary["_external_wall_s"]))
        max_rss = max(max_rss, int(legal_summary.get("peak_rss_kib") or 0),
                      int(stress_summary.get("peak_rss_kib") or 0))
        stress_account = max(stress_account, int(stress_summary.get("account_bytes") or 0))

    ratios = [stress / legal for stress, legal in zip(stress_times, legal_times) if legal > 0]
    median_ratio = statistics.median(ratios) if ratios else 0.0
    result = {
        "reps": reps,
        "legal_times_s": legal_times,
        "stress_times_s": stress_times,
        "pair_ratios": ratios,
        "median_ratio": median_ratio,
        "max_rss_kib": max_rss,
        "stress_account_bytes": stress_account,
        "tier96_rss_ok": max_rss <= 96 * 1024,
        "tier96_ratio_ok": median_ratio <= 2.6,
        "tier64_rss_ok": max_rss <= 64 * 1024,
        "tier64_ratio_ok": median_ratio <= 3.6,
        "ratio_lower_bound_ok": median_ratio >= 1.0,
        "account_limit_24mib_ok": stress_account <= 24 * 1024 * 1024,
    }
    reporter.check(
        "performance/account-limit-24MiB", result["account_limit_24mib_ok"],
        f"max_account={stress_account} bytes",
    )
    reporter.check(
        "performance/tier-96MiB-2.6x",
        result["tier96_rss_ok"] and result["tier96_ratio_ok"],
        f"rss={max_rss}KiB, paired_median_ratio={median_ratio:.3f}",
    )
    reporter.check(
        "performance/tier-64MiB-3.6x",
        result["tier64_rss_ok"] and result["tier64_ratio_ok"],
        f"rss={max_rss}KiB, paired_median_ratio={median_ratio:.3f}",
    )
    reporter.check("performance/ratio-not-below-baseline", result["ratio_lower_bound_ok"],
                   f"paired_median_ratio={median_ratio:.3f}, pair_ratios={[round(x, 3) for x in ratios]}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", default=str(ROOT / "build" / "ldf_cli"))
    parser.add_argument("--work", default=str(ROOT / "artifacts" / "runs" / "our-acceptance-work"))
    parser.add_argument("--report", default=str(ROOT / "artifacts" / "runs" / "our-acceptance-report.json"))
    parser.add_argument("--perf-reps", type=int, default=7)
    parser.add_argument("--skip-perf", action="store_true")
    args = parser.parse_args()

    cli = Path(args.cli)
    work = Path(args.work)
    report_path = Path(args.report)
    work.mkdir(parents=True, exist_ok=True)
    reporter = Reporter()

    if not cli.exists():
        reporter.fail("cli-exists", f"missing {cli}; build first")
        report = {"ok": False, "checks": reporter.checks}
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1

    whole_summaries: dict[str, dict[str, Any]] = {}
    for dataset, input_path in DATASETS.items():
        if not input_path.exists():
            reporter.fail(f"input:{dataset}", f"missing {input_path}")
            continue
        whole_dir = work / "runs" / f"{dataset}-whole"
        summary = run_cli(cli, whole_dir, [
            "--input", str(input_path), "--label", f"{dataset}-whole", "--chunk-mode", "whole",
        ])
        whole_summaries[dataset] = summary
        golden_whole = None
        if dataset == "matrix":
            golden_whole = GOLDEN_OUTPUTS / "matrix" / "whole"
        elif dataset in SMALL_DATASETS and dataset != "matrix":
            golden_whole = GOLDEN_OUTPUTS / "edge" / dataset / "whole"
        compare_exact_golden(reporter, f"golden:{dataset}/whole", whole_dir, golden_whole)

    for dataset in SMALL_DATASETS:
        if dataset not in whole_summaries:
            continue
        input_path = DATASETS[dataset]
        whole_dir = work / "runs" / f"{dataset}-whole"
        byte_dir = work / "runs" / f"{dataset}-byte"
        run_cli(cli, byte_dir, [
            "--input", str(input_path), "--label", f"{dataset}-byte", "--chunk-mode", "byte",
        ])
        compare_semantic(reporter, f"equivalence:{dataset}/byte", whole_dir, byte_dir)
        golden_byte = None
        if dataset == "matrix":
            golden_byte = GOLDEN_OUTPUTS / "matrix" / "byte"
        else:
            golden_byte = GOLDEN_OUTPUTS / "edge" / dataset / "byte"
        compare_exact_golden(reporter, f"golden:{dataset}/byte", byte_dir, golden_byte)

        if dataset == "matrix":
            for size in (7, 64, 4096):
                mode_dir = work / "runs" / f"matrix-fixed-{size}"
                run_cli(cli, mode_dir, [
                    "--input", str(input_path), "--label", f"matrix-fixed-{size}",
                    "--chunk-mode", "fixed", "--chunk-size", str(size),
                ])
                compare_semantic(reporter, f"equivalence:matrix/fixed-{size}", whole_dir, mode_dir)
                compare_exact_golden(
                    reporter, f"golden:matrix/fixed-{size}", mode_dir,
                    GOLDEN_OUTPUTS / "matrix" / f"fixed-{size}",
                )

    for dataset in DATASETS:
        if dataset not in whole_summaries:
            continue
        burst_dir = work / "runs" / f"{dataset}-burst"
        run_cli(cli, burst_dir, [
            "--input", str(DATASETS[dataset]), "--label", f"{dataset}-burst", "--chunk-mode", "burst",
        ])
        compare_semantic(reporter, f"equivalence:{dataset}/burst",
                         work / "runs" / f"{dataset}-whole", burst_dir)

    existing_chunk_runs(cli, work, reporter)

    for dataset, summary in whole_summaries.items():
        data = DATASETS[dataset].read_bytes()
        generate_fresh_chunks(work, dataset, data, summary)
        for strategy in ("random-cut", "critical-cut"):
            chunk_dir = work / "generated-chunks" / dataset / strategy
            candidate = work / "runs" / f"{dataset}-generated-{strategy}"
            run_cli(cli, candidate, ["--chunk-mode", "chunk-dir", "--chunks-dir", str(chunk_dir)])
            compare_semantic(
                reporter, f"equivalence:{dataset}/generated-{strategy}",
                work / "runs" / f"{dataset}-whole", candidate,
            )

    performance: dict[str, Any] | None = None
    if not args.skip_perf and "legal_clean" in whole_summaries and "stress_mixed" in whole_summaries:
        performance = run_performance(cli, work, reporter, args.perf_reps)

    ok = all(check["ok"] for check in reporter.checks)
    report = {
        "ok": ok,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "cli": str(cli),
        "checks": reporter.checks,
        "performance": performance,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nreport written: {report_path}", flush=True)
    print(f"checks={len(reporter.checks)} ok={sum(c['ok'] for c in reporter.checks)} failed={sum(not c['ok'] for c in reporter.checks)}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
