"""End-to-end acceptance orchestration for the local kernel."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, generate_sample
from .loader import KNOWN_INPUT_FILES
from .model import canonical_fingerprint, read_json, write_json


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _run_cli(root: Path, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "retail_backfill.cli", *args]
    return subprocess.run(
        command,
        cwd=str(root),
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _load_diagnosis(workdir: Path) -> dict[str, Any]:
    return read_json(workdir / "reports" / "diagnosis.json")


def run_acceptance() -> dict[str, Any]:
    root = _root()
    sample = root / "samples" / "generated"
    if not (sample / "manifest.json").is_file():
        generate_sample(sample, DEFAULT_SEED)

    acceptance_root = root / "runtime" / "acceptance"
    shutil.rmtree(acceptance_root, ignore_errors=True)
    acceptance_root.mkdir(parents=True, exist_ok=True)

    checks: list[dict[str, Any]] = []
    sample_fingerprint_before = canonical_fingerprint(sample, KNOWN_INPUT_FILES)

    def check(name: str, passed: bool, details: dict[str, Any] | None = None) -> None:
        record = {"name": name, "passed": bool(passed), "details": details or {}}
        checks.append(record)
        if not passed:
            raise AssertionError(f"验收失败: {name}: {details}")

    # 1) Full deterministic run.
    main_work = acceptance_root / "main"
    proc = _run_cli(root, ["run", "--input", str(sample), "--workdir", str(main_work), "--restart"])
    check("full_run_exit_zero", proc.returncode == 0, {"returncode": proc.returncode, "stderr": proc.stderr[-4000:], "stdout": proc.stdout[-4000:]})
    main_report = _load_diagnosis(main_work)
    check(
        "main_gate_open",
        main_report["gate"]["can_open"] is True,
        {"gate": main_report["gate"], "risks": main_report["residual_risks"]},
    )
    check("main_all_terminals_cleared", all(item["lag_cleared"] for item in main_report["terminal_diagnostics"] if item["lag_shard_count"]), {
        "terminals": [{"id": t["terminal_id"], "cleared": t["lag_cleared"], "digest": t["digest_consistent"]} for t in main_report["terminal_diagnostics"]]
    })
    check("main_bandwidth_respected", main_report["acceptance_checks"]["batch_bandwidth_respected"], {"batches": len(main_report["batches"])})
    check("main_budget_within_cap", main_report["acceptance_checks"]["budget_ledger_within_cap"], {"ledger": main_report["ledger"]["totals"]})
    check("main_mismatch_not_repaired", main_report["acceptance_checks"]["mismatch_never_marked_repaired"])
    check("main_has_dynamic_events", len(main_report["events"]) == 4 and all(event["status"] == "APPLIED" for event in main_report["events"]), {"events": main_report["events"]})
    check("main_has_retry_recovery", any(risk["code"] == "R_RETRY_HISTORY_RECOVERED" for risk in main_report["residual_risks"]), {"risks": [r["code"] for r in main_report["residual_risks"]]})

    validate_proc = _run_cli(root, ["diagnose", "--workdir", str(main_work), "--validate"])
    check("diagnose_validate_exit_zero", validate_proc.returncode == 0, {"stderr": validate_proc.stderr[-2000:], "stdout": validate_proc.stdout[-2000:]})

    # 2) Fault injection stable codes.
    fault_work = acceptance_root / "fault_check"
    fault_proc = _run_cli(root, ["fault-check", "--workdir", str(fault_work)])
    fault_report = read_json(fault_work / "fault_check_report.json")
    check("fault_check_all_codes", fault_proc.returncode == 0 and fault_report["all_passed"], {"returncode": fault_proc.returncode, "report": fault_report})

    # 3) SIGINT injection and resume from last complete SQLite/checkpoint point.
    interrupt_work = acceptance_root / "interrupt"
    command = [
        sys.executable,
        "-m",
        "retail_backfill.cli",
        "run",
        "--input",
        str(sample),
        "--workdir",
        str(interrupt_work),
        "--restart",
        "--shard-delay",
        "0.08",
    ]
    process = subprocess.Popen(
        command,
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    checkpoint_path = interrupt_work / "checkpoints" / "checkpoint.json"
    observed_seq = 0
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if checkpoint_path.is_file():
            try:
                checkpoint_data = read_json(checkpoint_path)
                observed_seq = int(checkpoint_data.get("last_committed_batch_seq", 0))
                if observed_seq >= 1:
                    break
            except Exception:
                pass
        if process.poll() is not None:
            break
        time.sleep(0.05)
    check("interrupt_reached_complete_batch", observed_seq >= 1 and process.poll() is None, {"observed_seq": observed_seq, "poll": process.poll()})
    process.send_signal(signal.SIGINT)
    try:
        interrupt_rc = process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    interrupt_stdout, interrupt_stderr = process.communicate(timeout=5)
    recovery_path = interrupt_work / "reports" / "recovery_summary.json"
    check(
        "sigint_graceful_exit_130",
        interrupt_rc == 130 and recovery_path.is_file(),
        {"returncode": interrupt_rc, "stdout": interrupt_stdout[-2000:], "stderr": interrupt_stderr[-4000:]},
    )
    recovery = read_json(recovery_path)
    check("recovery_summary_points_to_complete_batch", recovery["last_complete_batch_seq"] == observed_seq and recovery["last_complete_batch_seq"] >= 1, recovery)

    resume_proc = _run_cli(root, ["run", "--input", str(sample), "--workdir", str(interrupt_work)], timeout=180)
    check("resume_after_sigint_exit_zero", resume_proc.returncode == 0, {"returncode": resume_proc.returncode, "stderr": resume_proc.stderr[-4000:], "stdout": resume_proc.stdout[-4000:]})
    resumed_report = _load_diagnosis(interrupt_work)
    check("resume_gate_open", resumed_report["gate"]["can_open"] is True, {"gate": resumed_report["gate"], "risks": resumed_report["residual_risks"]})
    check("resume_all_cleared", all(item["lag_cleared"] for item in resumed_report["terminal_diagnostics"] if item["lag_shard_count"]))
    resumed_checkpoint = read_json(checkpoint_path)
    check("resume_checkpoint_completed", resumed_checkpoint.get("completed") is True and resumed_checkpoint["last_committed_batch_seq"] == len(resumed_report["batches"]), {
        "checkpoint_seq": resumed_checkpoint.get("last_committed_batch_seq"),
        "batch_count": len(resumed_report["batches"]),
    })

    # 4) Version-mismatch snapshot forces full recomputation, not reuse.
    mismatch_work = acceptance_root / "version_mismatch"
    shutil.copytree(main_work, mismatch_work)
    mismatch_checkpoint = mismatch_work / "checkpoints" / "checkpoint.json"
    old_checkpoint = read_json(mismatch_checkpoint)
    old_checkpoint["checkpoint_version"] = "rb-checkpoint/old"
    old_checkpoint["schema_version"] = 0
    write_json(mismatch_checkpoint, old_checkpoint)
    mismatch_proc = _run_cli(root, ["run", "--input", str(sample), "--workdir", str(mismatch_work)])
    check("version_mismatch_recompute_exit_zero", mismatch_proc.returncode == 0, {"returncode": mismatch_proc.returncode, "stderr": mismatch_proc.stderr[-4000:]})
    mismatch_report = _load_diagnosis(mismatch_work)
    notice = mismatch_report.get("runtime_notice", {})
    check(
        "version_mismatch_notice_and_open",
        notice.get("mode") == "recomputed_after_version_mismatch" and mismatch_report["gate"]["can_open"] is True,
        {"notice": notice, "gate": mismatch_report["gate"]},
    )
    archive_dirs = list((mismatch_work / "archive").glob("version-mismatch-*"))
    check("version_mismatch_old_state_archived", len(archive_dirs) >= 1, {"archive": [str(path) for path in (mismatch_work / "archive").glob("*")]})

    # 5) Original generated sample bytes remain unchanged.
    sample_fingerprint_after = canonical_fingerprint(sample, KNOWN_INPUT_FILES)
    check("original_sample_fingerprint_unchanged", sample_fingerprint_before == sample_fingerprint_after, {
        "before": sample_fingerprint_before,
        "after": sample_fingerprint_after,
    })

    report = {
        "report": "acceptance_summary",
        "ok": all(check["passed"] for check in checks),
        "check_count": len(checks),
        "checks": checks,
        "main_gate": main_report["gate"],
        "resumed_gate": resumed_report["gate"],
        "fault_report": fault_report,
        "sample_fingerprint": sample_fingerprint_after,
        "workdir": str(acceptance_root),
    }
    write_json(acceptance_root / "acceptance_report.json", report)
    if not report["ok"]:
        raise AssertionError("存在未通过的验收项")
    print(f"ACCEPTANCE_OK: {len(checks)} checks passed; artifacts under {acceptance_root}")
    return report


if __name__ == "__main__":
    result = run_acceptance()
    raise SystemExit(0 if result["ok"] else 1)
