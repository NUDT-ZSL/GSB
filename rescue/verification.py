"""Acceptance-style verification of SQLite restart continuation.

This runs the real command-line entry points as subprocesses against a
freshly generated fixed-seed trace inside a private work directory:

1. generate trace + truth;
2. run the main kernel up to a virtual-time cutoff (simulated link outage),
   leaving a persisted partial state;
3. restart the kernel on the same SQLite DB and run to completion;
4. run an uninterrupted fresh kernel on a second DB as the reference run;
5. additionally simulate a hard process kill (exit 77) after N events and
   resume;
6. run the independent reference reassembler;
7. compare resumed / crashed-resumed / fresh / reference reports and compare
   full SQLite snapshots (table-by-table) between resumed and fresh DBs.

Returns a structured result; the CLI maps ``ok`` to the process exit code.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .compare import compare_reports, cross_check_truth
from .config import DEFAULT_CONFIG, load_config, write_json
from .storage import snapshot_database

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORK_DIR = REPO_ROOT / "data" / "restart_check"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _snapshot_equal(left: dict[str, Any], right: dict[str, Any]) -> tuple[bool, list[str]]:
    diffs: list[str] = []
    for table in sorted(set(left) | set(right)):
        if left.get(table) != right.get(table):
            diffs.append(table)
    return not diffs, diffs


def run_restart_verification(
    config_path: str | Path | None = None,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    cfg = load_config(config_path if config_path is not None else DEFAULT_CONFIG)
    work = Path(work_dir) if work_dir is not None else DEFAULT_WORK_DIR
    if work.exists():
        shutil.rmtree(work)
    gen_dir = work / "gen"
    state_dir = work / "state"
    out_dir = work / "output"
    for directory in (gen_dir, state_dir, out_dir):
        directory.mkdir(parents=True, exist_ok=True)

    vcfg = dict(cfg)
    vcfg["paths"] = {
        "send_log": str(gen_dir / "send_records.jsonl"),
        "events": str(gen_dir / "network_events.jsonl"),
        "truth": str(gen_dir / "truth_summary.json"),
        "db": str(state_dir / "resume.db"),
        "main_report": str(out_dir / "resume_final.json"),
        "reference_report": str(out_dir / "reference.json"),
        "comparison": str(out_dir / "comparison.json"),
        "restart_report": str(out_dir / "restart_verification.json"),
    }
    vcfg_path = work / "verify_config.json"
    write_json(vcfg_path, vcfg)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    failures: list[str] = []
    checks: dict[str, dict[str, Any]] = {}

    def record(name: str, passed: bool, detail: str = "", **extra: Any) -> None:
        checks[name] = {"passed": bool(passed), "detail": detail, **extra}
        if not passed:
            failures.append(f"{name}: {detail}")

    def run_cli(*cli_args: str, expected_rc: int = 0) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, "-m", "rescue", *cli_args, "--config", str(vcfg_path)]
        proc = subprocess.run(
            cmd, cwd=str(REPO_ROOT), env=env, capture_output=True, text=True,
            timeout=120,
        )
        if proc.returncode != expected_rc:
            raise AssertionError(
                f"command failed rc={proc.returncode} (expected {expected_rc}): "
                f"{' '.join(cmd)}\nSTDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}"
            )
        return proc

    # 1. Generate the fixed-seed trace.
    gen_proc = run_cli("generate")
    record("generate", True, gen_proc.stdout.strip().splitlines()[0] if gen_proc.stdout else "ok")

    truth_path = Path(vcfg["paths"]["truth"])
    resume_db = state_dir / "resume.db"
    fresh_db = state_dir / "fresh.db"
    crash_db = state_dir / "crash.db"
    cutoff = int(cfg.get("restart_cutoff_ms", 1400))

    # 2. Partial run stopped at the cutoff (simulated link interruption).
    partial_report_path = out_dir / "partial.json"
    run_cli("run", "--until-time", str(cutoff), "--report", str(partial_report_path),
            "--label", "partial")
    partial_snapshot = snapshot_database(resume_db)
    partial_meta = {row["key"]: row["value"] for row in partial_snapshot["meta"]}
    record(
        "partial_state_persisted",
        int(partial_meta.get("event_cursor", "0")) > 0
        and int(partial_meta.get("expected_seq", 0)) >= int(cfg["start_seq"]),
        f"cursor={partial_meta.get('event_cursor')} "
        f"expected={partial_meta.get('expected_seq')} clock={partial_meta.get('clock_ms')} "
        f"holes={len(partial_snapshot['holes'])} requests={len(partial_snapshot['requests'])} "
        f"delivered={len(partial_snapshot['delivered'])} "
        f"unrecoverable={len(partial_snapshot['unrecoverable'])}",
    )
    record(
        "retrans_requests_persisted",
        len(partial_snapshot["requests"]) > 0 or len(partial_snapshot["timeout_log"]) > 0,
        f"request_rows={len(partial_snapshot['requests'])} "
        f"timeout_log_rows={len(partial_snapshot['timeout_log'])}",
    )
    record(
        "window_state_persisted",
        "expected_seq" in partial_meta and "clock_ms" in partial_meta,
        "meta expected_seq/clock_ms present",
    )

    # 3. Restart on the same DB and finish.
    resume_report_path = out_dir / "resume_final.json"
    run_cli("run", "--report", str(resume_report_path), "--label", "resume")
    resume_report = _load_json(resume_report_path)

    # 4. Uninterrupted fresh run on a separate DB.
    fresh_report_path = out_dir / "fresh_final.json"
    run_cli("run", "--db", str(fresh_db), "--fresh",
            "--report", str(fresh_report_path), "--label", "fresh")
    fresh_report = _load_json(fresh_report_path)

    # 5. Hard-crash scenario: exit 77 after 15 new events, then resume.
    crash_partial_path = out_dir / "crash_partial.json"
    crash_proc = run_cli(
        "run", "--db", str(crash_db), "--fresh", "--crash-after", "15",
        "--report", str(crash_partial_path), "--label", "crash",
        expected_rc=77,
    )
    crash_cursor = None
    crash_snapshot_partial = snapshot_database(crash_db)
    for row in crash_snapshot_partial["meta"]:
        if row["key"] == "event_cursor":
            crash_cursor = int(row["value"])
    record("crash_kill_exit_code", "crash-sim" in crash_proc.stdout,
           crash_proc.stdout.strip().splitlines()[-1] if crash_proc.stdout else "exit 77")
    record("crash_cursor_committed", crash_cursor == 15, f"cursor={crash_cursor}")
    crash_final_path = out_dir / "crash_final.json"
    run_cli("run", "--db", str(crash_db), "--report", str(crash_final_path),
            "--label", "crash-resume")
    crash_report = _load_json(crash_final_path)

    # 6. Independent reference.
    reference_path = out_dir / "reference.json"
    run_cli("reference", "--report", str(reference_path))
    reference_report = _load_json(reference_path)

    # 7. Report comparisons.
    cmp_resume_fresh = compare_reports(resume_report, fresh_report)
    cmp_crash_fresh = compare_reports(crash_report, fresh_report)
    cmp_resume_ref = compare_reports(resume_report, reference_report)
    write_json(out_dir / "comparison_resume_vs_fresh.json", cmp_resume_fresh)
    write_json(out_dir / "comparison_resume_vs_reference.json", cmp_resume_ref)
    write_json(out_dir / "comparison_crash_vs_fresh.json", cmp_crash_fresh)

    record("resume_matches_fresh", cmp_resume_fresh["match"],
           f"mismatches={cmp_resume_fresh['mismatch_count']}",
           mismatches=cmp_resume_fresh["mismatches"][:20])
    record("crash_resume_matches_fresh", cmp_crash_fresh["match"],
           f"mismatches={cmp_crash_fresh['mismatch_count']}",
           mismatches=cmp_crash_fresh["mismatches"][:20])
    record("resume_matches_reference", cmp_resume_ref["match"],
           f"mismatches={cmp_resume_ref['mismatch_count']}",
           mismatches=cmp_resume_ref["mismatches"][:20])

    # 8. Full SQLite snapshot equality between resumed and fresh databases.
    snap_resume = snapshot_database(resume_db)
    snap_fresh = snapshot_database(fresh_db)
    db_equal, db_diffs = _snapshot_equal(snap_resume, snap_fresh)
    record("sqlite_snapshot_identical", db_equal,
           "all business tables row-for-row equal" if db_equal
           else f"differing tables: {db_diffs}")

    snap_crash = snapshot_database(crash_db)
    crash_db_equal, crash_db_diffs = _snapshot_equal(snap_crash, snap_fresh)
    record("crash_db_snapshot_identical", crash_db_equal,
           "crash-resumed DB equals fresh DB" if crash_db_equal
           else f"differing tables: {crash_db_diffs}")

    # 9. Delivered sequence integrity and truth cross-check.
    delivered = resume_report["delivered_sorted"]
    record("delivered_sequence_unique", len(delivered) == len(set(delivered)),
           f"delivered={len(delivered)} unique={len(set(delivered))}")
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    truth_check = cross_check_truth(resume_report, truth)
    record("truth_cross_check", truth_check["all_passed"],
           json.dumps(truth_check["checks"], ensure_ascii=False),
           discrepancies=truth_check["discrepancies"])

    ok = all(check["passed"] for check in checks.values())
    result = {
        "ok": ok,
        "config": str(vcfg_path),
        "work_dir": str(work),
        "cutoff_ms": cutoff,
        "checks": checks,
        "failures": failures,
        "reports": {
            "resume_final": str(resume_report_path),
            "fresh_final": str(fresh_report_path),
            "crash_final": str(crash_final_path),
            "reference": str(reference_path),
        },
        "summary": {
            "delivered": resume_report["delivered_count"],
            "total_sent": resume_report["session_range"]["total_sent"],
            "completeness": resume_report["completeness"],
            "duplicates": resume_report["duplicate_count"],
            "ooo": resume_report["ooo_count"],
            "unrecoverable": resume_report["unrecoverable_count"],
            "retrans_requests": resume_report["retrans_request_total"],
        },
        "comparisons": {
            "resume_vs_fresh": {"match": cmp_resume_fresh["match"],
                                "mismatch_count": cmp_resume_fresh["mismatch_count"]},
            "crash_vs_fresh": {"match": cmp_crash_fresh["match"],
                               "mismatch_count": cmp_crash_fresh["mismatch_count"]},
            "resume_vs_reference": {"match": cmp_resume_ref["match"],
                                    "mismatch_count": cmp_resume_ref["mismatch_count"]},
            "sqlite_resume_vs_fresh": db_equal,
            "sqlite_crash_vs_fresh": crash_db_equal,
        },
        "truth_cross_check": truth_check,
    }
    write_json(out_dir / "restart_verification.json", result)
    return result
