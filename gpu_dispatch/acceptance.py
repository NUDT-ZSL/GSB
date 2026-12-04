"""End-to-end acceptance: anchored samples, invariants and resume parity."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .app import resume_with_sqlite, run_in_memory, run_with_sqlite
from .config import ACCEPTANCE_DIR, DATA_ROOT, DEFAULT_SEED, PACKAGE_ROOT
from .generator import materialize_dataset
from .normalization import load_bundle, load_json
from .report import compare_results, write_json, write_markdown_report


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


def _check_scenario(checks: list[dict[str, Any]], scenario_dir: Path) -> dict[str, Any]:
    name = scenario_dir.name
    bundle = load_bundle(scenario_dir)
    truth = load_json(scenario_dir / "truth.json")
    engine, result = run_in_memory(bundle)

    _check(
        checks,
        f"{name}: capacity and work conservation",
        result["conservation"]["ok"],
        json.dumps(result["conservation"]["resource_integrity"], ensure_ascii=False),
    )

    completions = {item["request_id"]: item["completion_time"] for item in result["completions"]}
    for request_id, expected in truth.get("expected_completions", {}).items():
        actual = completions.get(request_id)
        if expected is None:
            ok = request_id not in completions
            detail = f"expected no completion; actual={actual}"
        else:
            ok = actual == expected
            detail = f"expected={expected}, actual={actual}"
        _check(checks, f"{name}: completion {request_id}", ok, detail)

    no_fit = {item["request_id"]: item for item in result["no_fit"]}
    for expected_nf in truth.get("expected_no_fit", []):
        actual = no_fit.get(expected_nf["request_id"])
        ok = (
            actual is not None
            and actual["category"] == expected_nf["category"]
            and actual["evidence_code"] == expected_nf["evidence_code"]
            and actual["memory_required"] == expected_nf["required_memory"]
            and actual["largest_compatible_memory"] == expected_nf["largest_compatible_memory"]
        )
        _check(
            checks,
            f"{name}: E_NOFIT {expected_nf['request_id']}",
            ok,
            f"expected={expected_nf}, actual={actual}",
        )

    violations = {item["request_id"]: item for item in result["violations"]}
    for expected_v in truth.get("expected_violations", []):
        actual = violations.get(expected_v["request_id"])
        ok = actual is not None and actual["category"] == expected_v["category"]
        if ok and "overdue_amount" in expected_v:
            ok = actual["overdue_amount"] == expected_v["overdue_amount"]
        if ok and "evidence" in expected_v:
            for key, value in expected_v["evidence"].items():
                if key == "slack_at_recovery":
                    ok = ok and any(
                        rec["slack_at_recovery"] == value
                        for rec in result["recoveries"]
                        if rec["request_id"] == expected_v["request_id"]
                    )
                elif key == "recovery_round":
                    ok = ok and any(
                        rec["recovery_round"] == value
                        for rec in result["recoveries"]
                        if rec["request_id"] == expected_v["request_id"]
                    )
        _check(
            checks,
            f"{name}: attribution {expected_v['request_id']}",
            ok,
            f"expected={expected_v}, actual={actual}",
        )

    for expected_p in truth.get("expected_preemptions", []):
        matches = [
            event
            for event in result["preemptions"]
            if event["request_id"] == expected_p["request_id"]
            and event["preemptor_id"] == expected_p["preemptor_id"]
            and event["instance_id"] == expected_p["instance_id"]
            and event["at_round"] == expected_p["at_round"]
            and event["remaining_amount"] == expected_p["remaining_amount"]
        ]
        _check(
            checks,
            f"{name}: preemption {expected_p['request_id']} -> {expected_p['preemptor_id']}",
            bool(matches),
            f"expected={expected_p}; actual={result['preemptions']}",
        )

    for expected_r in truth.get("expected_recoveries", []):
        matches = [
            record
            for record in result["recoveries"]
            if record["request_id"] == expected_r["request_id"]
            and record["recovery_round"] == expected_r["recovery_round"]
            and record["instance_id"] == expected_r["instance_id"]
            and record["wait_before_recovery"] == expected_r["wait_before_recovery"]
            and record["slack_at_recovery"] == expected_r["slack_at_recovery"]
            and record["delay_candidate"] == expected_r["delay_candidate"]
        ]
        _check(
            checks,
            f"{name}: recovery {expected_r['request_id']} at {expected_r['recovery_round']}",
            bool(matches),
            f"expected={expected_r}; actual={result['recoveries']}",
        )

    for boundary in truth.get("boundary_checks", []):
        match = next(
            item for item in result["feasibility_matches"]
            if item["request_id"] == boundary["request_id"] and item["instance_id"] == "MEM-GPU-1"
        )
        _check(
            checks,
            f"{name}: memory boundary {boundary['request_id']}",
            bool(match["feasible"]) == bool(boundary["fits"]),
            f"boundary={boundary}, match={match}",
        )

    if truth.get("slack_order"):
        actual_order = [item["request_id"] for item in result["slack_order"]]
        _check(
            checks,
            f"{name}: stable slack order",
            actual_order == truth["slack_order"],
            f"expected={truth['slack_order']}, actual={actual_order}",
        )

    return result


def _run_cli_subprocess(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "gpu_dispatch.cli", *args],
        cwd=str(PACKAGE_ROOT),
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )


def run_acceptance(
    workdir: Path | str = ACCEPTANCE_DIR,
    seed: int = DEFAULT_SEED,
    *,
    regenerate: bool = True,
) -> dict[str, Any]:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    paths = materialize_dataset(DATA_ROOT, seed=seed) if regenerate else {
        "main": DATA_ROOT / "samples" / f"seed_{seed}",
        **{
            name: DATA_ROOT / "scenarios" / name
            for name in [
                "deadline_cluster",
                "memory_shortage",
                "preempt_no_recovery",
                "arbitration_tie",
            ]
        },
    }

    scenario_results: dict[str, dict[str, Any]] = {}
    for scenario_name in [
        "deadline_cluster",
        "memory_shortage",
        "preempt_no_recovery",
        "arbitration_tie",
    ]:
        scenario_results[scenario_name] = _check_scenario(checks, paths[scenario_name])

    main_dir = paths["main"]
    main_bundle = load_bundle(main_dir)
    main_bundle["seed"] = seed
    full_dir = workdir / "full"
    full_db = full_dir / "gpu_scheduler.db"
    full = run_with_sqlite(
        main_bundle,
        full_db,
        run_id="accept-full",
        out_dir=full_dir / "output",
    )
    full_result = full["result"]
    _check(
        checks,
        "main sample: sqlite tables populated",
        all(count > 0 for table, count in full["table_counts"].items() if table not in {"runs"}),
        json.dumps(full["table_counts"], ensure_ascii=False),
    )
    _check(
        checks,
        "main sample: conservation and capacity vectors",
        full_result["conservation"]["ok"],
        json.dumps(full_result["conservation"]["resource_integrity"], ensure_ascii=False),
    )
    _check(
        checks,
        "main sample: duplicate merge and E_REQ diagnostics",
        any(item["request_id"] == "MAIN-DUP-01" for item in full_result["slack_order"])
        and sum(item["code"] == "E_REQ" for item in full_result["diagnostics"]) >= 3,
        f"diagnostics={[item['request_id'] for item in full_result['diagnostics']]}",
    )
    _check(
        checks,
        "main sample: E_NOFIT categories",
        {item["request_id"]: item["category"] for item in full_result["no_fit"]}.get(
            "MAIN-NO-INSTANCE"
        )
        == "INSTANCE_SHORTAGE"
        and {item["request_id"]: item["category"] for item in full_result["no_fit"]}.get(
            "MAIN-MEM-TOO-BIG"
        )
        == "MEMORY_SHORTAGE",
        json.dumps(full_result["no_fit"], ensure_ascii=False),
    )

    # Clean staged stop after six committed rounds, then resume in-process.
    staged_dir = workdir / "staged"
    staged_db = staged_dir / "gpu_scheduler.db"
    staged_pause = run_with_sqlite(
        main_bundle,
        staged_db,
        run_id="accept-staged",
        max_rounds=6,
    )
    _check(
        checks,
        "resume: staged run commits exactly six rounds",
        staged_pause["result"]["meta"]["committed_rounds"] == 6
        and staged_pause["result"]["meta"]["all_completed"] is False,
        f"rounds={staged_pause['result']['meta']['committed_rounds']}",
    )
    resumed = resume_with_sqlite(staged_db, out_dir=staged_dir / "output")
    parity = compare_results(full_result, resumed["result"])
    _check(
        checks,
        "resume parity: six-round checkpoint continuation equals full run",
        parity["ok"],
        json.dumps(parity, ensure_ascii=False),
    )

    # Real SIGKILL immediately after a committed checkpoint, then resume.
    kill_dir = workdir / "kill"
    kill_db = kill_dir / "gpu_scheduler.db"
    kill_proc = _run_cli_subprocess(
        "run",
        "--input",
        str(main_dir),
        "--db",
        str(kill_db),
        "--run-id",
        "accept-kill",
        "--kill-after-round",
        "5",
    )
    _check(
        checks,
        "interruption: SIGKILL after committed round returns signal status",
        kill_proc.returncode in (-9, 137),
        f"returncode={kill_proc.returncode}; stderr={kill_proc.stderr[-500:]}",
    )
    killed_resume = resume_with_sqlite(kill_db, out_dir=kill_dir / "output")
    kill_parity = compare_results(full_result, killed_resume["result"])
    _check(
        checks,
        "resume parity: SIGKILL checkpoint continuation equals full run",
        kill_parity["ok"],
        json.dumps(kill_parity, ensure_ascii=False),
    )

    # Crash before committing a round; the previous checkpoint must replay it.
    crash_dir = workdir / "crash"
    crash_db = crash_dir / "gpu_scheduler.db"
    crash_proc = _run_cli_subprocess(
        "run",
        "--input",
        str(main_dir),
        "--db",
        str(crash_db),
        "--run-id",
        "accept-crash",
        "--crash-before-round",
        "3",
    )
    _check(
        checks,
        "interruption: pre-commit fault exits without finalizing",
        crash_proc.returncode == 137,
        f"returncode={crash_proc.returncode}; stderr={crash_proc.stderr[-500:]}",
    )
    crash_resume = resume_with_sqlite(crash_db, out_dir=crash_dir / "output")
    crash_parity = compare_results(full_result, crash_resume["result"])
    _check(
        checks,
        "resume parity: uncommitted round replay equals full run",
        crash_parity["ok"],
        json.dumps(crash_parity, ensure_ascii=False),
    )

    failed = [check for check in checks if not check["ok"]]
    report = {
        "ok": not failed,
        "seed": seed,
        "total_checks": len(checks),
        "passed_checks": len(checks) - len(failed),
        "failed_checks": failed,
        "checks": checks,
        "scenario_summaries": {
            name: {
                "completed": result["summary"]["completed_count"],
                "preemptions": result["summary"]["preemption_count"],
                "recoveries": result["summary"]["recovery_count"],
                "violations": result["summary"]["violation_count"],
                "categories": result["summary"]["violation_category_counts"],
                "conservation_ok": result["conservation"]["ok"],
            }
            for name, result in scenario_results.items()
        },
        "main_summary": full_result["summary"],
    }
    write_json(workdir / "acceptance_report.json", report)
    write_markdown_report(workdir / "main_schedule_report.md", full_result, checks)

    markdown = [
        "# 调度内核验收报告",
        "",
        f"- 种子：`{seed}`",
        f"- 检查：{report['passed_checks']}/{report['total_checks']} 通过",
        f"- 总体结果：`{'PASS' if report['ok'] else 'FAIL'}`",
        "",
        "## 场景摘要",
        "",
        "| 场景 | 完成 | 抢占 | 恢复 | 违约 | 归因 | 守恒 |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for name, summary in report["scenario_summaries"].items():
        markdown.append(
            f"| `{name}` | {summary['completed']} | {summary['preemptions']} | "
            f"{summary['recoveries']} | {summary['violations']} | "
            f"{summary['categories']} | `{summary['conservation_ok']}` |"
        )
    markdown.extend(["", "## 检查明细", ""])
    for check in checks:
        markdown.append(
            f"- `{'PASS' if check['ok'] else 'FAIL'}` {check['name']} — {check['detail']}"
        )
    (workdir / "acceptance_report.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    return report
