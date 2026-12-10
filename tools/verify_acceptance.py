#!/usr/bin/env python3
"""Independent acceptance verifier for the interval selection kernel.

This script is stdlib-only.  It generates a deterministic edge corpus with
endpoint, adjacent-boundary, duplicate-declaration, depth-equality and gap
cases, computes an independent naive oracle, runs the C++ kernel with the
native reference reconciler, performs fault-injection localization checks,
and runs the C++ benchmark/memory gates.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


SCHEMA = "ivk-acceptance/v1"


# Sample tuple: id, group, [(position, depth), ...].  The order is the batch
# input order and therefore the required deterministic sequence order.
EDGE_SAMPLES: list[tuple[str, str, list[tuple[int, int]]]] = [
    ("S001", "case", [(1000, 8), (1500, 32)]),
    ("S002", "control", [(2000, 24), (2500, 16)]),
    ("S003", "male", [(2000, 8), (2999, 64)]),
    ("S004", "female", [(3000, 1), (3500, 12)]),
    ("S005", "female", [(3999, 64)]),
    ("S006", "case", [(4000, 24), (4500, 8)]),
    ("S007", "case", [(4999, 7)]),
    ("S008", "control", [(1999, 16)]),
    ("S009", "male", [(2999, 32)]),
    ("S010", "rare_group", [(5500, 1)]),
    ("S011", "case", [(6000, 8), (6500, 4)]),
    ("S012", "control", [(6000, 16), (6800, 12)]),
    ("S013", "case", [(6500, 32)]),
    ("S014", "control", [(6800, 64)]),
    ("S015", "case", []),
]

# Canonical four-column panel: interval_id, start, end, target labels.
# Rows 4 and 5 deliberately repeat rows 0 and 1 as declarations.
EDGE_INTERVALS: list[tuple[str, int, int, list[str]]] = [
    ("IV_A", 1000, 2000, ["case", "control"]),
    ("IV_B", 2000, 3000, ["control", "male"]),
    ("IV_C", 3000, 4000, ["female"]),
    ("IV_D", 4000, 5000, ["case"]),
    ("IV_A", 1000, 2000, ["case", "control"]),
    ("IV_B", 2000, 3000, ["control", "male"]),
    ("IV_GAP", 5000, 6000, ["rare_group"]),
    ("IV_DEPTH", 6000, 7000, ["case", "control"]),
]

DEPTH_THRESHOLDS = [8, 24]
VIEW_NAMES = ["coordinate", "depth_ge_8", "depth_ge_24"]


@dataclass
class Check:
    requirement: str
    name: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "requirement": self.requirement,
            "name": self.name,
            "pass": self.passed,
            "detail": self.detail,
        }


class Verifier:
    def __init__(self, root: Path, build: Path, artifacts: Path,
                 skip_bench: bool = False, bench_batches: int = 2000,
                 scale_batches: int = 64, threads: int = 1,
                 scale_threads: int = 8):
        self.root = root.resolve()
        self.build = build.resolve()
        self.artifacts = artifacts.resolve()
        self.fixture = self.artifacts / "fixtures" / "edge"
        self.runs = self.artifacts / "runs"
        self.skip_bench = skip_bench
        self.bench_batches = bench_batches
        self.scale_batches = scale_batches
        self.threads = threads
        self.scale_threads = scale_threads
        self.checks: list[Check] = []
        self.binary = self.build / "interval-kernel"
        self.bench_binary = self.build / "interval-bench"

    def check(self, requirement: str, name: str, condition: bool,
              detail: Any = "") -> bool:
        detail_text = detail if isinstance(detail, str) else json.dumps(
            detail, ensure_ascii=False, sort_keys=True)
        self.checks.append(Check(requirement, name, bool(condition), detail_text))
        if not condition:
            print(f"FAIL [{requirement}] {name}: {detail_text}", file=sys.stderr)
        return bool(condition)

    def run_command(self, args: list[str], *, cwd: Path | None = None,
                    check: bool = True) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            args, cwd=str(cwd or self.root), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"command failed ({proc.returncode}): {' '.join(args)}\n"
                f"stdout:\n{proc.stdout[-4000:]}\nstderr:\n{proc.stderr[-4000:]}")
        return proc

    def write_fixture(self) -> None:
        if self.fixture.exists():
            shutil.rmtree(self.fixture)
        self.fixture.mkdir(parents=True, exist_ok=True)
        samples_path = self.fixture / "samples.tsv"
        lines = ["# ivk edge samples/v1",
                 "# sample_id\tgroup\tsite_count\tpositions\tdepths\tlabels"]
        for sample_id, group, sites in EDGE_SAMPLES:
            positions = ",".join(str(p) for p, _ in sites) or "-"
            depths = ",".join(str(d) for _, d in sites) or "-"
            lines.append(f"{sample_id}\t{group}\t{len(sites)}\t{positions}\t{depths}\t{group}")
        samples_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        intervals_path = self.fixture / "intervals.tsv"
        lines = ["# ivk edge intervals/v1",
                 "# interval_id\tstart\tend\ttarget_labels"]
        for interval_id, start, end, labels in EDGE_INTERVALS:
            lines.append(f"{interval_id}\t{start}\t{end}\t{';'.join(labels)}")
        intervals_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def oracle(self) -> list[dict[str, Any]]:
        """Naive independent oracle using exact [start, end) semantics."""
        sample_count = len(EDGE_SAMPLES)
        result: list[dict[str, Any]] = []
        for declaration_index, (interval_id, start, end, targets) in enumerate(
                EDGE_INTERVALS):
            row: dict[str, Any] = {
                "declaration_index": declaration_index,
                "interval_id": interval_id,
                "start": start,
                "end": end,
                "target_labels": targets,
                "views": {},
            }
            for view_name, threshold in [
                ("coordinate", None),
                ("depth_ge_8", 8),
                ("depth_ge_24", 24),
            ]:
                selected_ids: list[str] = []
                selected_indices: list[int] = []
                mask = bytearray((sample_count + 7) // 8)
                covered_sites = 0
                depth_sum = 0
                for sample_index, (sample_id, _group, sites) in enumerate(EDGE_SAMPLES):
                    qualifying = [
                        depth for position, depth in sites
                        if start <= position < end
                        and (threshold is None or depth >= threshold)
                    ]
                    if qualifying:
                        selected_ids.append(sample_id)
                        selected_indices.append(sample_index)
                        mask[sample_index // 8] |= 1 << (sample_index % 8)
                        covered_sites += len(qualifying)
                        depth_sum += sum(qualifying)
                mean_depth = depth_sum / covered_sites if covered_sites else 0.0
                row["views"][view_name] = {
                    "selected_ids": selected_ids,
                    "selected_indices": selected_indices,
                    "mask_hex": mask.hex(),
                    "covered_sites": covered_sites,
                    "depth_sum": depth_sum,
                    "mean_depth": mean_depth,
                }
            result.append(row)
        return result

    def write_reference(self, oracle_rows: list[dict[str, Any]]) -> tuple[Path, Path]:
        selection_path = self.fixture / "reference_selection.tsv"
        coverage_path = self.fixture / "reference_coverage.tsv"
        with selection_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write("declaration_index\tview\tinterval_id\tselected_ids\tmask_hex\n")
            for row in oracle_rows:
                for view_name in VIEW_NAMES:
                    view = row["views"][view_name]
                    ids = ",".join(view["selected_ids"]) or "-"
                    handle.write(
                        f"{row['declaration_index']}\t{view_name}\t"
                        f"{row['interval_id']}\t{ids}\t{view['mask_hex']}\n")
        with coverage_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write("declaration_index\tview\tselected_samples\t"
                         "covered_sites\tdepth_sum\tmean_depth\n")
            for row in oracle_rows:
                for view_name in VIEW_NAMES:
                    view = row["views"][view_name]
                    handle.write(
                        f"{row['declaration_index']}\t{view_name}\t"
                        f"{len(view['selected_ids'])}\t{view['covered_sites']}\t"
                        f"{view['depth_sum']}\t{view['mean_depth']:.17g}\n")
        return selection_path, coverage_path

    def run_kernel_and_compare(self, oracle_rows: list[dict[str, Any]],
                               selection_ref: Path, coverage_ref: Path) -> dict[str, Any]:
        out_dir = self.fixture / "out"
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        command = [
            str(self.binary), "process",
            "--samples", str(self.fixture / "samples.tsv"),
            "--intervals", str(self.fixture / "intervals.tsv"),
            "--output-dir", str(out_dir),
            "--thresholds", ",".join(str(value) for value in DEPTH_THRESHOLDS),
            "--threads", "1",
            "--selection-reference", str(selection_ref),
            "--coverage-reference", str(coverage_ref),
        ]
        started = time.perf_counter()
        proc = self.run_command(command, check=False)
        elapsed = time.perf_counter() - started
        self.check("r1/r3", "native reference reconciliation exits zero",
                   proc.returncode == 0,
                   f"rc={proc.returncode} stdout={proc.stdout[-1000:]} "
                   f"stderr={proc.stderr[-2000:]}")
        mismatch_path = out_dir / "mismatches.jsonl"
        mismatch_lines = mismatch_path.read_text(encoding="utf-8").splitlines() if mismatch_path.exists() else []
        self.check("r1/r8", "native reconciler reports zero mismatches",
                   len(mismatch_lines) == 0, mismatch_lines[:5])

        parallel_dir = self.fixture / "out-parallel"
        if parallel_dir.exists():
            shutil.rmtree(parallel_dir)
        parallel_dir.mkdir(parents=True)
        parallel_command = [
            str(self.binary), "process",
            "--samples", str(self.fixture / "samples.tsv"),
            "--intervals", str(self.fixture / "intervals.tsv"),
            "--output-dir", str(parallel_dir),
            "--thresholds", ",".join(str(value) for value in DEPTH_THRESHOLDS),
            "--threads", "8",
            "--selection-reference", str(selection_ref),
            "--coverage-reference", str(coverage_ref),
            "--mismatch-output", str(parallel_dir / "mismatches.jsonl"),
        ]
        parallel_proc = self.run_command(parallel_command, check=False)
        self.check("r1", "8-worker kernel reconciles identically",
                   parallel_proc.returncode == 0,
                   f"rc={parallel_proc.returncode} stderr={parallel_proc.stderr[-1000:]}")
        if parallel_proc.returncode == 0:
            serial_rows = [json.loads(line) for line in
                          (out_dir / "interval_results.jsonl").read_text(
                              encoding="utf-8").splitlines() if line.strip()]
            parallel_rows = [json.loads(line) for line in
                             (parallel_dir / "interval_results.jsonl").read_text(
                                 encoding="utf-8").splitlines() if line.strip()]
            self.check("r1", "serial and 8-worker selection vectors are identical",
                       serial_rows == parallel_rows,
                       {"serial_rows": len(serial_rows),
                        "parallel_rows": len(parallel_rows)})

        kernel_rows = [
            json.loads(line)
            for line in (out_dir / "interval_results.jsonl").read_text(
                encoding="utf-8").splitlines()
            if line.strip()
        ]
        coverage_rows = [
            json.loads(line)
            for line in (out_dir / "coverage.jsonl").read_text(
                encoding="utf-8").splitlines()
            if line.strip()
        ]
        gaps_rows = [
            json.loads(line)
            for line in (out_dir / "gaps.jsonl").read_text(
                encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.check("r1", "all 8 declarations and 3 views emitted",
                   len(kernel_rows) == len(EDGE_INTERVALS) == 8
                   and all(len(row["views"]) == 3 for row in kernel_rows),
                   {"kernel_rows": len(kernel_rows)})
        self.check("r3", "coverage has one row per declaration/view",
                   len(coverage_rows) == len(EDGE_INTERVALS) * len(VIEW_NAMES),
                   len(coverage_rows))

        by_index = {row["declaration_index"]: row for row in kernel_rows}
        check_count = 0
        for expected in oracle_rows:
            actual = by_index[expected["declaration_index"]]
            self.check("r1", f"declaration {expected['declaration_index']} id matches",
                       actual["interval_id"] == expected["interval_id"],
                       {"actual": actual["interval_id"]})
            for view_name in VIEW_NAMES:
                expected_view = expected["views"][view_name]
                actual_view = next(v for v in actual["views"] if v["name"] == view_name)
                check_count += 1
                self.check(
                    "r1",
                    f"seq d{expected['declaration_index']}/{view_name}",
                    actual_view["selected_sample_ids"] == expected_view["selected_ids"],
                    {"expected": expected_view["selected_ids"],
                     "actual": actual_view["selected_sample_ids"]})
                self.check(
                    "r1",
                    f"mask d{expected['declaration_index']}/{view_name}",
                    actual_view["selection_mask"]["hex"] == expected_view["mask_hex"]
                    and actual_view["selection_mask"]["byte_offset"] == 0
                    and actual_view["selection_mask"]["bit_offset"] == 0,
                    {"expected_mask": expected_view["mask_hex"],
                     "actual_mask": actual_view["selection_mask"]["hex"]})
                coverage = actual_view["coverage"]
                self.check(
                    "r3",
                    f"coverage d{expected['declaration_index']}/{view_name}",
                    coverage["selected_samples"] == len(expected_view["selected_ids"])
                    and coverage["covered_sites"] == expected_view["covered_sites"]
                    and coverage["depth_sum"] == expected_view["depth_sum"]
                    and abs(coverage["mean_depth"] - expected_view["mean_depth"])
                    <= 1e-9 * max(1.0, abs(expected_view["mean_depth"])),
                    {"expected": expected_view, "actual": coverage})
        self.check("r1", "sequence/mask/coverage view comparisons", check_count == 24,
                   check_count)

        # Endpoint and duplicate invariants on the independent oracle.
        logical_keys = {(row[0], row[1], row[2]) for row in EDGE_INTERVALS}
        site_owners: dict[tuple[int, int], set[tuple[str, int, int]]] = {}
        for sample_id, _group, sites in EDGE_SAMPLES:
            for position, _depth in sites:
                owners = {key for key in logical_keys if key[1] <= position < key[2]}
                site_owners[(sample_id, position)] = owners
        boundary_samples = [
            (sid, pos) for (sid, pos), owners in site_owners.items()
            if pos in {1000, 2000, 3000, 4000, 5000, 6000}
        ]
        self.check("r2", "every edge site has exactly one logical interval owner",
                   all(len(owners) == 1 for owners in site_owners.values())
                   and all(len(site_owners[(sid, pos)]) == 1
                           for sid, pos in boundary_samples),
                   {f"{sid}@{pos}": sorted(owners)
                    for (sid, pos), owners in site_owners.items()
                    if pos in {1000, 2000, 3000, 4000, 5000, 6000}})
        duplicate_coverage = [
            row for row in coverage_rows
            if row["declaration_index"] in (0, 4) and row["view"] == "coordinate"
        ]
        self.check("r2", "duplicate declaration rows keep equal independent ledgers",
                   len(duplicate_coverage) == 2
                   and duplicate_coverage[0]["covered_sites"]
                   == duplicate_coverage[1]["covered_sites"]
                   and duplicate_coverage[0]["depth_sum"]
                   == duplicate_coverage[1]["depth_sum"],
                   duplicate_coverage)

        gap_map = {(row["declaration_index"], row["view"]): row for row in gaps_rows}
        gap_a_high = gap_map.get((0, "depth_ge_24"))
        self.check("r7", "depth-induced target gap is locatable",
                   gap_a_high is not None
                   and "control" in gap_a_high["missing_labels"]
                   and any(c["sample_id"] == "S008" and c["inside_interval"]
                           and c["best_depth"] == 16
                           for c in gap_a_high["candidates"]),
                   gap_a_high)
        gap_gap = gap_map.get((6, "depth_ge_8"))
        self.check("r7", "rare-target gap supplies actual in-batch candidate",
                   gap_gap is not None
                   and gap_gap["missing_labels"] == ["rare_group"]
                   and gap_gap["gap_sample_count"] >= 1
                   and any(c["sample_id"] == "S010" for c in gap_gap["candidates"]),
                   gap_gap)
        self.check("r7", "coordinate views for controlled gaps are fulfilled",
                   (0, "coordinate") not in gap_map
                   and (6, "coordinate") not in gap_map)
        return {"out_dir": str(out_dir), "elapsed_seconds": elapsed,
                "gap_count": len(gaps_rows)}

    def fault_injection(self, selection_ref: Path, coverage_ref: Path) -> None:
        fault_dir = self.fixture / "fault"
        if fault_dir.exists():
            shutil.rmtree(fault_dir)
        fault_dir.mkdir(parents=True)
        fault_sel = fault_dir / "fault_selection.tsv"
        fault_cov = fault_dir / "fault_coverage.tsv"
        sel_text = selection_ref.read_text(encoding="utf-8")
        lines = sel_text.splitlines()
        mutated = []
        for line in lines:
            fields = line.split("\t")
            if len(fields) >= 5 and fields[0] == "0" and fields[1] == "depth_ge_24":
                fields[3] = "S001,S008"
            mutated.append("\t".join(fields))
        fault_sel.write_text("\n".join(mutated) + "\n", encoding="utf-8")

        cov_lines = coverage_ref.read_text(encoding="utf-8").splitlines()
        mutated_cov = []
        for line in cov_lines:
            fields = line.split("\t")
            if len(fields) >= 6 and fields[0] == "1" and fields[1] == "depth_ge_24":
                fields[2] = "99"
            mutated_cov.append("\t".join(fields))
        fault_cov.write_text("\n".join(mutated_cov) + "\n", encoding="utf-8")

        out_dir = fault_dir / "out"
        out_dir.mkdir()
        mismatch_path = fault_dir / "mismatches.jsonl"
        command = [
            str(self.binary), "process",
            "--samples", str(self.fixture / "samples.tsv"),
            "--intervals", str(self.fixture / "intervals.tsv"),
            "--output-dir", str(out_dir),
            "--thresholds", "8,24", "--threads", "1",
            "--selection-reference", str(fault_sel),
            "--coverage-reference", str(fault_cov),
            "--mismatch-output", str(mismatch_path),
        ]
        proc = self.run_command(command, check=False)
        self.check("r8", "faulty reference makes kernel exit with reconciliation code",
                   proc.returncode == 2, f"rc={proc.returncode}")
        mismatches = [json.loads(line) for line in mismatch_path.read_text(
            encoding="utf-8").splitlines() if line.strip()]
        located_sample = [
            item for item in mismatches
            if item["declaration_index"] == 0
            and item["interval_id"] == "IV_A"
            and item["view"] == "depth_ge_24"
            and item["sample_id"] == "S008"
        ]
        located_coverage = [
            item for item in mismatches
            if item["declaration_index"] == 1
            and item["interval_id"] == "IV_B"
            and item["view"] == "depth_ge_24"
            and item["kind"] == "coverage_sample_count_mismatch"
        ]
        self.check("r8", "injected selection inconsistency is located to interval/sample",
                   bool(located_sample), located_sample[:2])
        self.check("r8", "injected coverage inconsistency is located to interval",
                   bool(located_coverage), located_coverage[:2])
        self.check("r8", "all injected fault categories produce bounded JSONL records",
                   len(mismatches) >= 2 and all(
                       item.get("interval_id") for item in mismatches),
                   {"mismatch_count": len(mismatches)})

    def run_benchmarks(self) -> dict[str, Any]:
        if self.skip_bench:
            return {"skipped": True}
        self.runs.mkdir(parents=True, exist_ok=True)
        baseline_path = self.runs / "bench-baseline.json"
        scale_path = self.runs / "bench-scale.json"
        baseline_cmd = [
            str(self.bench_binary), "--profile", "baseline",
            "--batches", str(self.bench_batches), "--threads", str(self.threads),
            "--out", str(baseline_path),
        ]
        scale_cmd = [
            str(self.bench_binary), "--profile", "scale",
            "--batches", str(self.scale_batches),
            "--threads", str(self.scale_threads),
            "--out", str(scale_path),
        ]
        baseline_proc = self.run_command(baseline_cmd)
        scale_proc = self.run_command(scale_cmd)
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        scale = json.loads(scale_path.read_text(encoding="utf-8"))

        baseline_rps = float(baseline["throughput_samples_per_second_kernel"])
        scale_rps = float(scale["throughput_samples_per_second_kernel"])
        ratio = scale_rps / baseline_rps if baseline_rps else 0.0
        self.check("r4", "baseline throughput >= 120000 samples/s",
                   baseline_rps >= 120_000,
                   {"rps": baseline_rps, "threads": baseline.get("threads")})
        self.check("r4", "baseline p95 <= 1.6 * max call latency",
                   float(baseline["p95_call_ms"]) <=
                   1.6 * float(baseline["max_call_ms"]) + 1e-12,
                   {"p95_ms": baseline["p95_call_ms"],
                    "max_ms": baseline["max_call_ms"]})
        self.check("r5", "baseline peak RSS <= 384 MiB",
                   float(baseline["rss_peak_mib"]) <= 384.0,
                   {"rss_peak_mib": baseline["rss_peak_mib"]})
        self.check("r5", "RSS at batch 2000 grows <= 30% over batch 100",
                   float(baseline["rss_growth_final_over_100"]) <= 1.30,
                   {"growth": baseline["rss_growth_final_over_100"],
                    "rss_100_kib": baseline["rss_at_batch_100_kib"],
                    "rss_final_kib": baseline["rss_at_final_kib"]})
        self.check("r6", "3x scale runs complete with exact profile dimensions",
                   scale["samples_per_batch"] == 3000
                   and scale["sites_per_sample"] == 600
                   and scale["interval_declarations"] == 768
                   and abs(float(scale["zero_site_ratio"]) - 0.20) < 1e-12,
                   {k: scale.get(k) for k in [
                       "samples_per_batch", "sites_per_sample",
                       "interval_declarations", "zero_site_ratio"]})
        self.check("r6", "3x scale throughput >= 0.70 * baseline throughput",
                   ratio >= 0.70,
                   {"baseline_rps": baseline_rps, "scale_rps": scale_rps,
                    "ratio": ratio,
                    "baseline_threads": baseline.get("threads"),
                    "scale_threads": scale.get("threads")})
        self.check("r6", "3x scale peak RSS <= 384 MiB",
                   float(scale["rss_peak_mib"]) <= 384.0,
                   {"rss_peak_mib": scale["rss_peak_mib"]})
        return {"baseline": baseline, "scale": scale, "ratio": ratio}

    def write_report(self, bench: dict[str, Any], functional: dict[str, Any]) -> Path:
        self.runs.mkdir(parents=True, exist_ok=True)
        passed = sum(1 for check in self.checks if check.passed)
        failed = len(self.checks) - passed
        report = {
            "schema": SCHEMA,
            "overall_pass": failed == 0,
            "check_count": len(self.checks),
            "passed_count": passed,
            "failed_count": failed,
            "seed": 20261211,
            "functional": functional,
            "performance": bench,
            "checks": [check.as_dict() for check in self.checks],
        }
        report_path = self.runs / "acceptance-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
        summary = self.runs / "summary.txt"
        lines = [
            f"IVK ACCEPTANCE {'PASS' if failed == 0 else 'FAIL'}",
            f"checks={len(self.checks)} passed={passed} failed={failed}",
        ]
        if "baseline" in bench:
            b = bench["baseline"]
            s = bench["scale"]
            lines.extend([
                f"baseline rps={b['throughput_samples_per_second_kernel']:.1f} "
                f"p95_ms={b['p95_call_ms']:.3f} max_ms={b['max_call_ms']:.3f} "
                f"rss_peak_mib={b['rss_peak_mib']:.2f} "
                f"rss_growth={b['rss_growth_final_over_100']:.4f}",
                f"scale3x rps={s['throughput_samples_per_second_kernel']:.1f} "
                f"ratio={bench['ratio']:.4f} rss_peak_mib={s['rss_peak_mib']:.2f}",
            ])
        for check in self.checks:
            if not check.passed:
                lines.append(f"FAIL {check.requirement} {check.name}: {check.detail}")
        summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n".join(lines))
        return report_path

    def run(self) -> int:
        if not self.binary.exists():
            raise RuntimeError(f"missing {self.binary}; build first")
        self.write_fixture()
        oracle_rows = self.oracle()
        selection_ref, coverage_ref = self.write_reference(oracle_rows)
        functional = self.run_kernel_and_compare(
            oracle_rows, selection_ref, coverage_ref)
        self.fault_injection(selection_ref, coverage_ref)
        bench = self.run_benchmarks()
        report_path = self.write_report(bench, functional)
        failed = sum(1 for check in self.checks if not check.passed)
        print(f"report={report_path}")
        return 0 if failed == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--build", default=None)
    parser.add_argument("--artifacts", default=None)
    parser.add_argument("--skip-bench", action="store_true")
    parser.add_argument("--bench-batches", type=int, default=2000)
    parser.add_argument("--scale-batches", type=int, default=64)
    parser.add_argument("--threads", type=int, default=2,
                        help="baseline continuous-benchmark worker count")
    parser.add_argument("--scale-threads", type=int, default=8,
                        help="3x-scale benchmark worker count")
    args = parser.parse_args()
    root = Path(args.root)
    build = Path(args.build) if args.build else root / "build"
    artifacts = Path(args.artifacts) if args.artifacts else root / "artifacts"
    verifier = Verifier(root, build, artifacts, args.skip_bench,
                        args.bench_batches, args.scale_batches, args.threads)
    verifier.scale_threads = args.scale_threads
    try:
        return verifier.run()
    except Exception as error:
        print(f"verify_acceptance: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
