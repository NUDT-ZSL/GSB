#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data" / "generation_audit"
OUT_ROOT = ROOT / "artifacts" / "generation_audit"

TIERS: dict[str, dict[str, Any]] = {
    "smoke": {"time_limit_seconds": 60, "rss_limit_mib": 384, "reference_sample": 100},
    "small": {"time_limit_seconds": 180, "rss_limit_mib": 384, "reference_sample": 500},
    "bench": {"time_limit_seconds": 180, "rss_limit_mib": 384, "reference_sample": 500},
    "full": {"time_limit_seconds": 180, "rss_limit_mib": 384, "reference_sample": 1000},
}


def run_command(command: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, check=False, capture_output=True, text=True, timeout=timeout)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_tier(name: str, config: dict[str, Any], *, generate: bool, workers: int) -> dict[str, Any]:
    data_dir = DATA_ROOT / name
    out_dir = OUT_ROOT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"tier": name, "config": config}

    if generate or not (data_dir / "查询请求清单.jsonl").exists():
        started = time.perf_counter()
        generated = run_command([sys.executable, str(ROOT / "main.py"), "generate", "--preset", name, "--out", str(data_dir)], timeout=600)
        result["generate_returncode"] = generated.returncode
        result["generate_seconds"] = round(time.perf_counter() - started, 3)
        if generated.returncode != 0:
            result["ok"] = False
            result["generate_stderr_tail"] = generated.stderr[-4000:]
            return result

    started = time.perf_counter()
    pipeline = run_command(
        [
            sys.executable,
            str(ROOT / "main.py"),
            "run",
            "--input-dir",
            str(data_dir),
            "--output-dir",
            str(out_dir),
            "--verify",
            "--reference-sample",
            str(config["reference_sample"]),
            "--workers",
            str(workers),
        ],
        timeout=900,
    )
    result["pipeline_returncode"] = pipeline.returncode
    result["pipeline_wall_seconds"] = round(time.perf_counter() - started, 3)
    if pipeline.returncode != 0:
        result["ok"] = False
        result["pipeline_stdout_tail"] = pipeline.stdout[-4000:]
        result["pipeline_stderr_tail"] = pipeline.stderr[-8000:]
        return result

    metrics = load_json(out_dir / "run_metrics.json")
    verification = load_json(out_dir / "verification_report.json")
    combinations = metrics.get("resource_combinations", {})
    elapsed = float(metrics["elapsed_seconds"])
    rss = float(metrics["peak_rss_mib"])
    baseline_ok = elapsed <= float(config["time_limit_seconds"]) and rss <= float(config["rss_limit_mib"])
    result["metrics"] = {
        "elapsed_seconds": elapsed,
        "peak_rss_mib": rss,
        "stage_seconds": metrics.get("stage_seconds"),
        "counts": metrics.get("counts"),
        "fact_counts": metrics.get("fact_counts"),
        "resource_combinations": combinations,
        "all_three_resource_combinations_ok": metrics.get("all_three_resource_combinations_ok"),
    }
    result["verification_ok"] = bool(verification.get("ok"))
    result["failed_check_count"] = int(verification.get("failed_count", 1))
    result["failed_checks"] = verification.get("failed_checks", [])[:20]
    result["resource_baseline_ok"] = baseline_ok
    result["ok"] = bool(result["verification_ok"] and baseline_ok and pipeline.returncode == 0)
    return result


def write_markdown(report: dict[str, Any], path: Path) -> None:
    lines = [
        "# Generation Audit Acceptance Report",
        "",
        f"Overall: **{'PASS' if report['ok'] else 'FAIL'}**",
        "",
        "| Tier | Elapsed s | RSS MiB | Correctness | Baseline Resource | All Three Combos |",
        "| --- | ---: | ---: | --- | --- | --- |",
    ]
    for tier in report["tiers"]:
        metrics = tier.get("metrics", {})
        lines.append(
            f"| {tier['tier']} | {metrics.get('elapsed_seconds', '—')} | {metrics.get('peak_rss_mib', '—')} | "
            f"{'PASS' if tier.get('verification_ok') else 'FAIL'} | {'PASS' if tier.get('resource_baseline_ok') else 'FAIL'} | "
            f"{'PASS' if metrics.get('all_three_resource_combinations_ok') else 'FAIL'} |"
        )
    lines.extend(["", "## Failed Checks", ""])
    for tier in report["tiers"]:
        for check in tier.get("failed_checks", [])[:10]:
            lines.append(f"- `{tier['tier']}` `{check.get('name')}`: {json.dumps(check, ensure_ascii=False)[:1000]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tiers", nargs="+", choices=sorted(TIERS), default=["smoke"])
    parser.add_argument("--generate", action="store_true", help="Regenerate datasets before running")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--report", default=str(OUT_ROOT / "acceptance_report.json"))
    args = parser.parse_args(argv)

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    tiers = [evaluate_tier(name, TIERS[name], generate=args.generate, workers=args.workers) for name in args.tiers]
    report = {"ok": all(tier.get("ok") for tier in tiers), "tiers": tiers}
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_markdown(report, report_path.with_suffix(".md"))
    print(f"ACCEPTANCE_{'OK' if report['ok'] else 'FAILED'}")
    print(f"report: {report_path}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
