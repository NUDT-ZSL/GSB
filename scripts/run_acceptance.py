#!/usr/bin/env python3
"""Run all deterministic oral-archive acceptance tiers and resource gates."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = ROOT / "artifacts" / "oral_history"
DATA_ROOT = ROOT / "data" / "oral_history"

TIERS: dict[str, dict[str, Any]] = {
    "small": {
        "preset": "small",
        "sessions": 3_000,
        "events": 80_000,
        "time_limit_seconds": 40,
        "fast_rss_limit_mib": 300,
        "low_memory_rss_limit_mib": 180,
        "low_memory_time_limit_seconds": 75,
    },
    "bench": {
        "preset": "bench",
        "sessions": 6_000,
        "events": 150_000,
        "time_limit_seconds": 40,
        "fast_rss_limit_mib": 300,
        "low_memory_rss_limit_mib": 180,
        "low_memory_time_limit_seconds": 75,
    },
    "large": {
        "preset": "large",
        "sessions": 12_000,
        "events": 300_000,
        "time_limit_seconds": 150,
        "fast_rss_limit_mib": 600,
        "low_memory_rss_limit_mib": 360,
        "low_memory_time_limit_seconds": 150,
    },
}


def run_command(command: list[str], *, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def output_size_bytes(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def run_tier(name: str, config: dict[str, Any], *, generate: bool, run_queries: bool) -> dict[str, Any]:
    data_dir = DATA_ROOT / name
    out_dir = OUT_ROOT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"tier": name, "config": config}

    if generate or not (data_dir / "truth.json").exists():
        started = time.perf_counter()
        gen = run_command([
            sys.executable, str(ROOT / "main.py"), "generate",
            "--preset", config["preset"], "--out", str(data_dir),
        ], timeout=300)
        result["generate_returncode"] = gen.returncode
        result["generate_wall_seconds"] = round(time.perf_counter() - started, 3)
        if gen.returncode != 0:
            result["ok"] = False
            result["generate_stderr"] = gen.stderr[-4000:]
            return result

    started = time.perf_counter()
    pipeline = run_command([
        sys.executable, str(ROOT / "main.py"), "run",
        "--input-dir", str(data_dir), "--output-dir", str(out_dir),
    ], timeout=600)
    result["pipeline_wall_seconds_subprocess"] = round(time.perf_counter() - started, 3)
    result["pipeline_returncode"] = pipeline.returncode
    if pipeline.returncode != 0:
        result["ok"] = False
        result["pipeline_stdout_tail"] = pipeline.stdout[-4000:]
        result["pipeline_stderr_tail"] = pipeline.stderr[-8000:]
        return result

    metrics = load_json(out_dir / "run_metrics.json")
    result["metrics"] = metrics

    verify = run_command([
        sys.executable, str(ROOT / "main.py"), "verify",
        "--output-dir", str(out_dir),
    ], timeout=600)
    result["verify_returncode"] = verify.returncode
    verification = load_json(out_dir / "verification_report.json")
    result["verification_ok"] = verification["ok"]
    result["failed_check_count"] = verification["failed_count"]
    result["failed_checks"] = verification["failed_checks"][:20]

    query_files: list[str] = []
    query_failures: list[dict[str, Any]] = []
    if run_queries:
        truth = load_json(data_dir / "truth.json")
        views_dir = out_dir / "views"
        views_dir.mkdir(exist_ok=True)
        for fixture in truth.get("query_fixtures", []):
            view_path = views_dir / f"{fixture['name']}.json"
            command = [
                sys.executable, str(ROOT / "main.py"), "query",
                "--output-dir", str(out_dir),
                "--terminal", str(fixture["terminal_id"]),
                "--time-field", str(fixture.get("time_field", "created_at")),
                "--output", str(view_path),
            ]
            if fixture.get("start") is not None:
                command.extend(["--start", str(fixture["start"])])
            if fixture.get("end") is not None:
                command.extend(["--end", str(fixture["end"])])
            query = run_command(command, timeout=120)
            if query.returncode != 0 or not view_path.exists():
                query_failures.append({"fixture": fixture["name"], "stderr": query.stderr[-1000:]})
                continue
            actual = load_json(view_path)
            expected = fixture["expected"]
            mismatches = {
                key: {"actual": actual.get(key), "expected": value}
                for key, value in expected.items() if actual.get(key) != value
            }
            if mismatches:
                query_failures.append({"fixture": fixture["name"], "mismatches": mismatches})
            query_files.append(str(view_path.relative_to(ROOT)))

    result["query_files"] = query_files
    result["query_failures"] = query_failures
    result["output_bytes"] = output_size_bytes(out_dir)

    elapsed = float(metrics["elapsed_seconds"])
    rss_mib = float(metrics["peak_rss_mib"])
    if name == "large":
        time_ok = elapsed <= config["time_limit_seconds"]
        # Stricter extension gate: twice the demonstrated <=180 MiB small-tier envelope.
        memory_ok = rss_mib <= config["low_memory_rss_limit_mib"]
        fast_memory_ok = rss_mib <= config["fast_rss_limit_mib"]
        resource_ok = time_ok and memory_ok
        resource_details = {
            "time_limit_seconds": config["time_limit_seconds"],
            "elapsed_seconds": elapsed,
            "time_ok": time_ok,
            "stricter_memory_limit_mib": config["low_memory_rss_limit_mib"],
            "peak_rss_mib": rss_mib,
            "memory_ok_strict_twice_180": memory_ok,
            "reported_2x_300_limit_mib": config["fast_rss_limit_mib"],
            "memory_ok_2x_300": fast_memory_ok,
        }
    else:
        fast_combo = elapsed <= config["time_limit_seconds"] and rss_mib <= config["fast_rss_limit_mib"]
        low_memory_combo = elapsed <= config["low_memory_time_limit_seconds"] and rss_mib <= config["low_memory_rss_limit_mib"]
        resource_ok = fast_combo or low_memory_combo
        resource_details = {
            "elapsed_seconds": elapsed,
            "peak_rss_mib": rss_mib,
            "fast_combo_limit": {"seconds": config["time_limit_seconds"], "mib": config["fast_rss_limit_mib"]},
            "fast_combo_ok": fast_combo,
            "low_memory_combo_limit": {"seconds": config["low_memory_time_limit_seconds"], "mib": config["low_memory_rss_limit_mib"]},
            "low_memory_combo_ok": low_memory_combo,
        }

    result["resource"] = resource_details
    result["correctness_ok"] = bool(result.get("verification_ok") and not query_failures)
    result["resource_ok"] = resource_ok
    result["ok"] = result["correctness_ok"] and resource_ok and result["pipeline_returncode"] == 0
    return result


def write_markdown(report: dict[str, Any], path: Path) -> None:
    lines = [
        "# Oral Archive Acceptance Report",
        "",
        f"Overall: **{'PASS' if report['ok'] else 'FAIL'}**",
        "",
        "| Tier | Sessions | Events | Elapsed s | Peak RSS MiB | Correctness | Resource | Output MiB |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- | ---: |",
    ]
    for tier in report["tiers"]:
        metrics = tier.get("metrics", {})
        lines.append(
            f"| {tier['tier']} | {tier['config']['sessions']} | {tier['config']['events']} | "
            f"{metrics.get('elapsed_seconds', '—')} | {metrics.get('peak_rss_mib', '—')} | "
            f"{'PASS' if tier.get('correctness_ok') else 'FAIL'} | "
            f"{'PASS' if tier.get('resource_ok') else 'FAIL'} | "
            f"{round(tier.get('output_bytes', 0) / 1024 / 1024, 1)} |"
        )
    lines.extend(["", "## Checks", ""])
    for tier in report["tiers"]:
        lines.append(f"- `{tier['tier']}`: verification failed={tier.get('failed_check_count', '—')}, query failures={len(tier.get('query_failures', []))}")
        if tier.get("failed_checks"):
            for check in tier["failed_checks"][:10]:
                lines.append(f"  - FAIL `{check.get('name')}`: {str(check.get('actual'))[:300]}")
        if tier.get("query_failures"):
            for failure in tier["query_failures"][:10]:
                lines.append(f"  - QUERY FAIL `{failure.get('fixture')}`: {str(failure)[:500]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run oral-archive acceptance tiers")
    parser.add_argument("--tiers", nargs="+", choices=sorted(TIERS), default=["small", "bench", "large"])
    parser.add_argument("--generate", action="store_true", help="Regenerate datasets before running")
    parser.add_argument("--no-queries", action="store_true", help="Skip CLI query fixture files")
    parser.add_argument("--report", default=str(OUT_ROOT / "acceptance_report.json"))
    args = parser.parse_args(argv)

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    tiers = []
    for name in args.tiers:
        print(f"== {name} ==", flush=True)
        tier_result = run_tier(name, TIERS[name], generate=args.generate, run_queries=not args.no_queries)
        tiers.append(tier_result)
        print(json.dumps({
            "tier": name,
            "ok": tier_result.get("ok"),
            "correctness_ok": tier_result.get("correctness_ok"),
            "resource_ok": tier_result.get("resource_ok"),
            "metrics": tier_result.get("metrics"),
            "query_failures": tier_result.get("query_failures"),
            "failed_checks": tier_result.get("failed_checks"),
        }, ensure_ascii=False, indent=2), flush=True)

    report = {"ok": all(tier.get("ok") for tier in tiers), "tiers": tiers}
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    markdown_path = report_path.with_suffix(".md")
    write_markdown(report, markdown_path)
    print(f"ACCEPTANCE_{'OK' if report['ok'] else 'FAILED'}")
    print(f"report: {report_path}")
    print(f"markdown: {markdown_path}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
