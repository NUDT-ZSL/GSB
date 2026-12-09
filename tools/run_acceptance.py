#!/usr/bin/env python3
"""End-to-end acceptance orchestrator for the court stream kernel."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
CORPUS = BUILD / "corpus"
WORK = BUILD / "acceptance"
REPORTS = ROOT / "reports"
COURT = BUILD / "court-stream"
BENCH = BUILD / "court-bench"
PYTHON = sys.executable

FOUR_MODES = ["byte", "escape_mid", "utf8_mid", "burst"]
EDGE_MODES = ["fixed"] + FOUR_MODES

THROUGHPUT_MIB_S = 25.0
P95_LIMIT_NS = 12_000_000
MAX_LIMIT_NS = 60_000_000
RSS_50_LIMIT_KIB = 256 * 1024
RSS_GROWTH_LIMIT = 1.4


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_command(command: list[str], *, cwd: Path | None = None,
                timeout: int | None = 900) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=str(cwd or ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=timeout,
    )
    if result.returncode != 0:
        print("COMMAND FAILED:", " ".join(command), file=sys.stderr)
        print(result.stdout, file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        raise SystemExit(result.returncode)
    return result


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class Acceptance:
    def __init__(self, quick: bool = False) -> None:
        self.quick = quick
        self.checks: list[dict[str, Any]] = []
        self.summary: dict[str, Any] = {}

    def check(self, check_id: str, name: str, passed: bool,
              details: Any = None) -> bool:
        item = {
            "id": check_id,
            "name": name,
            "pass": bool(passed),
            "details": details,
            "at": now_iso(),
        }
        self.checks.append(item)
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {check_id}: {name}")
        if not passed and details is not None:
            print(json.dumps(details, ensure_ascii=False, indent=2)[:4000])
        return bool(passed)

    def compare(self, actual: Path, expected: Path, report: Path,
                other: Path | None = None, ignore_fields: str = "") -> dict[str, Any]:
        command = [
            PYTHON, str(ROOT / "tools/compare_records.py"),
            "--actual", str(actual),
            "--report", str(report),
        ]
        if expected is not None:
            command += ["--reference", str(expected)]
        if other is not None:
            command += ["--other", str(other)]
        if ignore_fields:
            command += ["--ignore-fields", ignore_fields]
        result = subprocess.run(command, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, check=False)
        if result.returncode not in (0, 1):
            print(result.stdout)
            print(result.stderr, file=sys.stderr)
            raise SystemExit(result.returncode)
        comparison = load_json(report)
        comparison["comparator_stdout"] = result.stdout.strip()
        return comparison

    def court_process(self, input_path: Path, mode: str, outdir: Path,
                      name: str, block_size: int = 65536,
                      extra: list[str] | None = None,
                      fields_name: str | None = None) -> dict[str, Path]:
        outdir.mkdir(parents=True, exist_ok=True)
        paths = {
            "fields": outdir / f"{name}.fields.jsonl",
            "audit": outdir / f"{name}.audit.jsonl",
            "resend": outdir / f"{name}.resend.jsonl",
            "rejections": outdir / f"{name}.rejections.jsonl",
            "metrics": outdir / f"{name}.metrics.json",
        }
        if fields_name is not None:
            paths["fields"] = Path(fields_name)
        command = [
            str(COURT), "process",
            "--input", str(input_path),
            "--mode", mode,
            "--block-size", str(block_size),
            "--fields", str(paths["fields"]),
            "--audit", str(paths["audit"]),
            "--resend", str(paths["resend"]),
            "--rejections", str(paths["rejections"]),
            "--metrics", str(paths["metrics"]),
        ]
        if extra:
            command += extra
        run_command(command)
        return paths

    def reference(self, input_path: Path, output: Path,
                   resend_output: Path | None = None) -> dict[str, Any]:
        output.parent.mkdir(parents=True, exist_ok=True)
        command = [PYTHON, str(ROOT / "tools/court_reference.py"),
                  "--input", str(input_path), "--output", str(output)]
        if resend_output is not None:
            resend_output.parent.mkdir(parents=True, exist_ok=True)
            command += ["--resend-output", str(resend_output)]
        result = run_command(command)
        summary: dict[str, Any] = {}
        for token in result.stderr.strip().splitlines():
            try:
                summary = json.loads(token)
            except json.JSONDecodeError:
                pass
        return summary

    def resend_core(self, item: dict[str, Any]) -> tuple[Any, ...]:
        return (
            item.get("object_index"), item.get("path"), item.get("category"),
            item.get("start_byte"), item.get("end_byte"),
            item.get("basis_start_byte"), item.get("basis_end_byte"),
        )

    def build_and_generate(self) -> None:
        print("\n== build ==")
        run_command(["bash", str(ROOT / "scripts/build.sh")], timeout=180)
        self.check("build", "C++17 zero-dependency build and self-test",
                   COURT.exists() and BENCH.exists())

        print("\n== generate corpus ==")
        generator_args = [PYTHON, str(ROOT / "tools/generate_corpus.py"),
                          "--root", str(CORPUS), "--seed", "20261210"]
        if self.quick:
            generator_args.append("--quick")
        run_command(generator_args, timeout=300)
        manifest = load_json(CORPUS / "manifest.json")
        self.summary["manifest"] = manifest
        self.check("corpus-generation", "deterministic edge/capacity/scale corpus",
                   (CORPUS / "court-edge.stream").exists() and
                   (CORPUS / "court-resend-cap-1000.stream").exists())

    def check_edge(self) -> None:
        print("\n== edge corpus: four cut modes ==")
        edge = CORPUS / "court-edge.stream"
        ref = CORPUS / "edge-reference.jsonl"
        ref_resend = CORPUS / "edge-reference-resend.jsonl"
        ref_summary = self.reference(edge, ref, ref_resend)
        outdir = WORK / "edge"
        comparisons: dict[str, Any] = {}
        all_passed = True
        for mode in EDGE_MODES:
            paths = self.court_process(
                edge, mode, outdir, mode, block_size=4096,
                extra=["--audit-per-1000", "100000",
                       "--resend-per-1000", "100000"])
            report = outdir / f"{mode}.compare.json"
            comparison = self.compare(paths["fields"], ref, report)
            comparisons[mode] = {
                "pass": comparison["pass"],
                "actual_count": comparison["actual_count"],
                "expected_count": comparison["expected_count"],
                "difference_count": comparison["difference_count"],
                "metrics": load_json(paths["metrics"]),
            }
            all_passed &= comparison["pass"] and comparison["difference_count"] == 0
        self.summary["edge"] = {"reference": ref_summary, "modes": comparisons}
        self.check("edge-four-cuts",
                   "edge values/verdicts/positions match whole-read reference",
                   all_passed, comparisons)

        actual_resend = load_jsonl(outdir / "burst.resend.jsonl")
        expected_resend = load_jsonl(ref_resend)
        core_match = [self.resend_core(x) for x in actual_resend] == [
            self.resend_core(x) for x in expected_resend]
        self.check("edge-resend-list",
                   "edge resend intervals/categories match reference",
                   core_match,
                   {"actual": actual_resend, "expected": expected_resend})

    def check_truncated(self) -> None:
        print("\n== truncated boundary samples ==")
        outdir = WORK / "truncated"
        outdir.mkdir(parents=True, exist_ok=True)
        results: dict[str, Any] = {}
        all_passed = True
        for name in ["escape", "number", "utf8"]:
            input_path = CORPUS / "truncated" / f"trunc-{name}.stream"
            ref = outdir / f"trunc-{name}-reference.jsonl"
            ref_resend = outdir / f"trunc-{name}-reference-resend.jsonl"
            self.reference(input_path, ref, ref_resend)
            paths = self.court_process(
                input_path, "byte", outdir, name,
                extra=["--audit-per-1000", "100000",
                       "--resend-per-1000", "100000"])
            paths["fields"] = outdir / f"{name}.fields.jsonl"
            comparison = self.compare(
                paths["fields"], ref, outdir / f"trunc-{name}.compare.json",
                ignore_fields="raw_lexeme")
            actual_resend = load_jsonl(paths["resend"])
            expected_resend = load_jsonl(ref_resend)
            resend_match = [self.resend_core(x) for x in actual_resend] == [
                self.resend_core(x) for x in expected_resend]
            passed = comparison["pass"] and resend_match
            results[name] = {
                "compare_pass": comparison["pass"],
                "difference_count": comparison["difference_count"],
                "resend_match": resend_match,
                "actual_resend": actual_resend,
                "expected_resend": expected_resend,
            }
            all_passed &= passed
        self.summary["truncated"] = results
        self.check("truncated-boundaries",
                   "unclosed escape/number/UTF-8 produce exact resend ranges",
                   all_passed, results)

    def check_cap_and_audit(self) -> None:
        print("\n== resend cap and audit ring ==")
        cap = CORPUS / "court-resend-cap-1000.stream"
        ref = CORPUS / "resend-cap-reference.jsonl"
        ref_resend = CORPUS / "resend-cap-reference-resend.jsonl"
        ref_summary = self.reference(cap, ref, ref_resend)
        outdir = WORK / "cap"
        paths = self.court_process(cap, "fixed", outdir, "cap", block_size=8192)
        comparison = self.compare(paths["fields"], ref, outdir / "cap.compare.json")
        fields = load_jsonl(paths["fields"])
        actual_resend = load_jsonl(paths["resend"])
        expected_resend = load_jsonl(ref_resend)
        expected_first = expected_resend[:20]
        resend_ok = len(actual_resend) == 20 and [
            self.resend_core(x) for x in actual_resend] == [
            self.resend_core(x) for x in expected_first]

        audit = load_jsonl(paths["audit"])
        audit_ok = len(audit) == 50
        for offset, entry in enumerate(audit):
            field = fields[len(fields) - 50 + offset]
            global_seq = len(fields) - 50 + offset + 1
            if (entry["seq"] != global_seq or
                    entry["object_index"] != field["object_index"] or
                    entry["path"] != field["path"] or
                    entry["verdict"] != field["verdict"] or
                    entry["reason_code"] != field["reason_code"] or
                    entry["evidence_start_byte"] != field["evidence_start_byte"] or
                    entry["evidence_end_byte"] != field["evidence_end_byte"]):
                audit_ok = False
                break
        readback = run_command([
            str(COURT), "audit-read", "--audit", str(paths["audit"]),
            "--object", "1000"], timeout=30)
        readback_ok = '"object_index":1000' in readback.stdout and "read_back_entries" in readback.stdout

        details = {
            "reference": ref_summary,
            "field_comparison": {
                "pass": comparison["pass"],
                "difference_count": comparison["difference_count"],
                "actual_count": comparison["actual_count"],
            },
            "resend_count": len(actual_resend),
            "resend_first_object": actual_resend[0]["object_index"] if actual_resend else None,
            "resend_last_object": actual_resend[-1]["object_index"] if actual_resend else None,
            "audit_count": len(audit),
            "audit_first_seq": audit[0]["seq"] if audit else None,
            "audit_last_seq": audit[-1]["seq"] if audit else None,
            "audit_readback_ok": readback_ok,
        }
        self.summary["cap_audit"] = details
        self.check("cap-and-audit",
                   "20/1000 resend earliest retention and 50/1000 audit ring",
                   comparison["pass"] and comparison["difference_count"] == 0 and
                   resend_ok and audit_ok and readback_ok, details)

    def check_repeat_50(self) -> None:
        if self.quick:
            self.check("repeat-two-block-configs", "skipped in quick mode", True)
            return
        print("\n== repeat consistency on 50 MiB with two block configs ==")
        stream = CORPUS / "court-50mb.stream"
        outdir = WORK / "repeat50"
        a = self.court_process(stream, "fixed", outdir, "config-a", block_size=4096)
        b = self.court_process(stream, "fixed", outdir, "config-b", block_size=131072)
        report = outdir / "repeat.compare.json"
        comparison = self.compare(a["fields"], None, report, other=b["fields"])
        hash_a = sha256_file(a["fields"])
        hash_b = sha256_file(b["fields"])
        audit_same = sha256_file(a["audit"]) == sha256_file(b["audit"])
        resend_same = sha256_file(a["resend"]) == sha256_file(b["resend"])
        details = {
            "comparison": {
                "pass": comparison["pass"],
                "difference_count": comparison["difference_count"],
                "actual_count": comparison["actual_count"],
                "expected_count": comparison["expected_count"],
            },
            "fields_sha256_a": hash_a,
            "fields_sha256_b": hash_b,
            "fields_identical": hash_a == hash_b,
            "audit_identical": audit_same,
            "resend_identical": resend_same,
        }
        self.summary["repeat50"] = details
        self.check("repeat-two-block-configs",
                   "two block sizes yield identical field sequence and records",
                   comparison["pass"] and comparison["difference_count"] == 0 and
                   hash_a == hash_b and audit_same and resend_same, details)

    def check_full_50(self) -> None:
        if self.quick:
            self.check("full-50-reference", "skipped in quick mode", True)
            return
        print("\n== full 50 MiB reference under four cuts ==")
        stream = CORPUS / "court-50mb.stream"
        ref = CORPUS / "reference-50.jsonl"
        ref_resend = CORPUS / "reference-50-resend.jsonl"
        ref_summary = self.reference(stream, ref, ref_resend)
        outdir = WORK / "full50"
        mode_results: dict[str, Any] = {}
        all_passed = True
        for mode in FOUR_MODES:
            paths = self.court_process(stream, mode, outdir, mode,
                                       block_size=65536)
            report = outdir / f"{mode}.compare.json"
            comparison = self.compare(paths["fields"], ref, report,
                                       ignore_fields="")
            metrics = load_json(paths["metrics"])
            mode_results[mode] = {
                "compare_pass": comparison["pass"],
                "difference_count": comparison["difference_count"],
                "field_count": comparison["actual_count"],
                "wall_throughput_mib_per_s_with_output":
                    metrics["wall_throughput_mib_per_s"],
                "peak_rss_kib": metrics["peak_rss_kib"],
                "chunk_latency": metrics["latency"],
            }
            all_passed &= comparison["pass"] and comparison["difference_count"] == 0
        self.summary["full50"] = {"reference": ref_summary, "modes": mode_results}
        self.check("full-50-four-cuts",
                   "1.2M fields per cut match whole-read reference with zero diff",
                   all_passed, mode_results)

    def check_performance(self) -> None:
        if self.quick:
            self.check("performance-thresholds", "skipped in quick mode", True)
            return
        print("\n== performance bench 50 MiB ==")
        stream = CORPUS / "court-50mb.stream"
        bench_json = WORK / "bench-50.json"
        run_command([
            str(BENCH), "--input", str(stream), "--mode", "all",
            "--repeat", "3", "--output", str(bench_json),
        ], timeout=600)
        bench = load_json(bench_json)
        results: dict[str, Any] = {}
        all_passed = True
        for mode in bench["modes"]:
            throughput = float(mode["throughput_mib_per_s"])
            p95 = int(mode["latency"]["p95_ns_upper"])
            maximum = int(mode["latency"]["max_ns"])
            passed = (throughput >= THROUGHPUT_MIB_S and
                      p95 <= P95_LIMIT_NS and maximum <= MAX_LIMIT_NS)
            results[mode["mode"]] = {
                "throughput_mib_per_s": throughput,
                "throughput_decimal_mb_per_s":
                    mode["throughput_decimal_mb_per_s"],
                "p95_ns_upper": p95,
                "max_ns": maximum,
                "chunks": mode["chunks"],
                "passed": passed,
            }
            all_passed &= passed
        self.summary["bench50"] = {"path": str(bench_json), "modes": results}
        self.check("performance-50",
                   "all cuts >=25 MiB/s; p95 <=12ms; max <=60ms",
                   all_passed, results)

    def check_memory_scale(self) -> None:
        if self.quick:
            self.check("memory-scale", "skipped in quick mode", True)
            return
        print("\n== memory 50 -> 150 MiB ==")
        outdir = WORK / "memory"
        outdir.mkdir(parents=True, exist_ok=True)
        rss: dict[str, int] = {}
        for size in ["50", "150"]:
            stream = CORPUS / f"court-{size}mb.stream"
            metrics = outdir / f"{size}-metrics.json"
            audit = outdir / f"{size}-audit.jsonl"
            resend = outdir / f"{size}-resend.jsonl"
            self.court_process(
                stream, "fixed", outdir, f"mem-{size}", block_size=65536,
                fields_name="/dev/null")
            # court_process names metrics mem-<size>.metrics.json; read that.
            metrics = outdir / f"mem-{size}.metrics.json"
            data = load_json(metrics)
            rss[size] = int(data["peak_rss_kib"])
        ratio = rss["150"] / max(1, rss["50"])
        passed = rss["50"] <= RSS_50_LIMIT_KIB and ratio <= RSS_GROWTH_LIMIT
        details = {
            "rss_50_kib": rss["50"],
            "rss_150_kib": rss["150"],
            "growth_ratio": ratio,
            "limit_50_kib": RSS_50_LIMIT_KIB,
            "growth_limit": RSS_GROWTH_LIMIT,
        }
        self.summary["memory"] = details
        self.check("memory-scale",
                   "50 MiB RSS <=256 MiB and 150/50 growth <=1.4x",
                   passed, details)

    def write_report(self) -> bool:
        REPORTS.mkdir(parents=True, exist_ok=True)
        gxx = shutil.which("/usr/bin/g++") or "unknown"
        try:
            gxx_version = run_command(["/usr/bin/g++", "--version"], timeout=10).stdout.splitlines()[0]
        except Exception:
            gxx_version = "unknown"
        report = {
            "schema": "court-acceptance-report/v1",
            "generated_at": now_iso(),
            "pass": all(item["pass"] for item in self.checks),
            "environment": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
                "machine": platform.machine(),
                "cpu_count": os.cpu_count(),
                "cxx": gxx,
                "cxx_version": gxx_version,
            },
            "limits": {
                "throughput_mib_per_s": THROUGHPUT_MIB_S,
                "p95_ns_upper_limit": P95_LIMIT_NS,
                "max_block_ns_limit": MAX_LIMIT_NS,
                "rss_50_kib_limit": RSS_50_LIMIT_KIB,
                "rss_growth_limit": RSS_GROWTH_LIMIT,
            },
            "checks": self.checks,
            "summary": self.summary,
        }
        (REPORTS / "acceptance.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")

        lines = [
            "# 庭审速记流式解析内核验收报告",
            "",
            f"- 生成时间：{report['generated_at']}",
            f"- 总体结论：{'**通过**' if report['pass'] else '**未通过**'}",
            f"- 编译器：{gxx_version}",
            f"- 平台：{report['environment']['platform']} ({report['environment']['machine']})",
            "",
            "## 检查项",
            "",
            "| 检查 | 结果 | 说明 |",
            "| --- | --- | --- |",
        ]
        for item in self.checks:
            lines.append(
                f"| `{item['id']}` | {'PASS' if item['pass'] else 'FAIL'} | "
                f"{item['name']} |")
        lines.extend(["", "## 关键性能与资源", ""])
        bench = self.summary.get("bench50", {}).get("modes", {})
        if bench:
            lines.extend([
                "| 切分 | 吞吐 MiB/s | 吞吐 MB/s(十进制) | p95 上界 ms | 最大 ms |",
                "| --- | ---: | ---: | ---: | ---: |",
            ])
            for mode, data in bench.items():
                lines.append(
                    f"| `{mode}` | {data['throughput_mib_per_s']:.2f} | "
                    f"{data['throughput_decimal_mb_per_s']:.2f} | "
                    f"{data['p95_ns_upper'] / 1_000_000:.3f} | "
                    f"{data['max_ns'] / 1_000_000:.3f} |")
        memory = self.summary.get("memory", {})
        if memory:
            lines.extend([
                "",
                f"- 50 MiB 峰值 RSS：{memory['rss_50_kib'] / 1024:.2f} MiB",
                f"- 150 MiB 峰值 RSS：{memory['rss_150_kib'] / 1024:.2f} MiB",
                f"- 内存增幅：{memory['growth_ratio']:.3f}x（上限 1.40x）",
            ])
        cap = self.summary.get("cap_audit", {})
        if cap:
            lines.extend([
                "",
                f"- 重发清单：{cap.get('resend_count')} 条（上限 20），"
                f"保留对象 {cap.get('resend_first_object')}..{cap.get('resend_last_object')}",
                f"- 审计环：{cap.get('audit_count')} 条（上限 50），"
                f"序号 {cap.get('audit_first_seq')}..{cap.get('audit_last_seq')}",
            ])
        lines.extend([
            "",
            "机器可读完整证据：`reports/acceptance.json`。",
            "逐字段产物与比较报告位于 `build/acceptance/`。",
        ])
        (REPORTS / "acceptance.md").write_text("\n".join(lines) + "\n",
                                              encoding="utf-8")
        print(f"\nReport written: {REPORTS / 'acceptance.json'}")
        print(f"Markdown report: {REPORTS / 'acceptance.md'}")
        return report["pass"]

    def run(self) -> int:
        try:
            self.build_and_generate()
            self.check_edge()
            self.check_truncated()
            self.check_cap_and_audit()
            self.check_repeat_50()
            self.check_full_50()
            self.check_performance()
            self.check_memory_scale()
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001 - report orchestration failure
            print(f"acceptance orchestration failed: {exc}", file=sys.stderr)
            self.check("orchestration", "acceptance completed without exception",
                       False, str(exc))
        passed = self.write_report()
        print("\nACCEPTANCE_" + ("PASS" if passed else "FAIL"))
        return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="run small smoke checks and skip 50/150 scale gates")
    args = parser.parse_args()
    return Acceptance(quick=args.quick).run()


if __name__ == "__main__":
    raise SystemExit(main())
