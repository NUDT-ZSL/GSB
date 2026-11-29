"""End-to-end acceptance checks for the local archive kernel."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from typing import Any

from .common import (
    atomic_write_json,
    build_archive_plan,
    load_json,
    sha256_file,
)
from .generator import generate_dataset, read_inputs
from .kernel import ArchiveKernel


def _make_kernel(base: str, data_dir: str, name: str) -> ArchiveKernel:
    return ArchiveKernel(
        data_dir,
        os.path.join(base, name, "state"),
        os.path.join(base, name, "archive"),
        os.path.join(base, name, "reports"),
    )


def _check(
    checks: list[dict[str, Any]],
    name: str,
    condition: bool,
    detail: Any = None,
) -> None:
    checks.append(
        {
            "check": name,
            "ok": bool(condition),
            "detail": detail,
        }
    )


def _state_facts(kernel: ArchiveKernel) -> dict[str, Any]:
    conn = kernel.conn
    assert conn is not None
    moves = conn.execute(
        "SELECT batch_id, hop, source_page, target_page, page_kind "
        "FROM page_moves ORDER BY move_id"
    ).fetchall()
    replay = conn.execute(
        "SELECT seq, accepted FROM replay_results ORDER BY seq"
    ).fetchall()
    return {
        "page_moves": [dict(row) for row in moves],
        "replay_results": [dict(row) for row in replay],
        "unique_source_pages": len({int(row["source_page"]) for row in moves}) == len(moves),
        "unique_replay_seq": len({int(row["seq"]) for row in replay}) == len(replay),
        "accepted_replay_count": sum(1 for row in replay if int(row["accepted"])),
        "rejected_replay_count": sum(1 for row in replay if not int(row["accepted"])),
    }


def run_self_test(
    *,
    seed: int = 20261130,
    work_dir: str | None = None,
    report_path: str | None = None,
) -> dict[str, Any]:
    base = os.path.abspath(work_dir) if work_dir else tempfile.mkdtemp(prefix="order_archive_selftest_")
    os.makedirs(base, exist_ok=True)
    data_dir = os.path.join(base, "data")
    manifest = generate_dataset(data_dir, seed=seed, force=True)
    checks: list[dict[str, Any]] = []

    # Generator reproducibility: same seed must produce the same bytes and
    # therefore the same digest.
    data_repeat = os.path.join(base, "data_repeat")
    manifest_repeat = generate_dataset(data_repeat, seed=seed, force=True)
    _check(
        checks,
        "fixed_seed_reproducible_input",
        manifest["input_digest"] == manifest_repeat["input_digest"],
        {
            "first": manifest["input_digest"],
            "second": manifest_repeat["input_digest"],
        },
    )
    page_sample = load_json(os.path.join(data_dir, "page_samples.json"))
    plan = build_archive_plan(page_sample, cutoff_batch=int(manifest["cutoff_batch"]))
    _check(
        checks,
        "page_plan_covers_each_reclaimable_page_once",
        plan["reclaimable_pages"]
        == [
            page_no
            for batch in plan["batches"]
            for page_no in batch["page_numbers"]
        ]
        and len(plan["reclaimable_pages"]) == len(set(plan["reclaimable_pages"])),
        {"pages": len(plan["reclaimable_pages"]), "batches": plan["batch_count"]},
    )

    # Full from-zero run.
    full = _make_kernel(base, data_dir, "full")
    try:
        full_summary = full.run()
        full_verify = full_summary["verification"]
        full_facts = _state_facts(full)
        full_checkpoint = load_json(full.checkpoint_path)
    finally:
        full.close()
    _check(checks, "full_run_completed", full_summary["status"] == "completed", full_summary["status"])
    _check(checks, "full_run_verification", bool(full_verify and full_verify["ok"]))
    _check(
        checks,
        "full_relocation_reread_matches_expected",
        bool(full_verify)
        and full_verify["comparison"]["unexplained_difference_count"] == 0
        and full_verify["comparison"]["reread_matches_expected"],
        (
            full_verify["comparison"]["unexplained_difference_count"]
            if full_verify
            else None
        ),
    )
    _check(
        checks,
        "archive_findable_and_active_orders_excluded",
        bool(full_verify)
        and full_verify["archive"]["all_archived_findable"]
        and not full_verify["archive"]["active_order_in_archive"]
        and not full_verify["archive"]["archived_batch_violations"],
    )
    _check(
        checks,
        "batch_accounts_reconcile",
        bool(full_verify)
        and full_verify["accounting"]["batch_level_reconciled"]
        and full_verify["accounting"]["actual_reclaim_pages"]
        == plan["planned_reclaim_pages"],
    )
    _check(
        checks,
        "direct_and_redirected_layouts_match",
        bool(full_verify)
        and full_verify["replay"]["all_events_have_same_direct_and_redirected_layout"]
        and full_verify["replay"]["final_layouts_match"],
    )
    _check(
        checks,
        "no_page_moved_twice_and_no_replay_duplicate",
        full_facts["unique_source_pages"] and full_facts["unique_replay_seq"],
        {
            "page_moves": len(full_facts["page_moves"]),
            "replay_results": len(full_facts["replay_results"]),
        },
    )
    _check(
        checks,
        "commit_failure_did_not_mutate_page",
        full_facts["rejected_replay_count"]
        == manifest["counts"]["failed_write_events"],
        full_facts["rejected_replay_count"],
    )

    # Interrupted then resumed run.
    interrupted = _make_kernel(base, data_dir, "resumed")
    try:
        first = interrupted.run(stop_after_batch=5)
        _check(
            checks,
            "clean_interrupt_writes_checkpoint",
            first["status"] == "paused_after_batch"
            and first["checkpoint"]["last_completed_batch"] == 5
            and os.path.exists(interrupted.checkpoint_path),
            first["checkpoint"],
        )
        paused_checkpoint = load_json(interrupted.checkpoint_path)
    finally:
        interrupted.close()
    resumed = _make_kernel(base, data_dir, "resumed")
    try:
        second = resumed.run()
        resumed_verify = second["verification"]
        resumed_facts = _state_facts(resumed)
        resumed_checkpoint = load_json(resumed.checkpoint_path)
    finally:
        resumed.close()
    _check(checks, "resumed_run_completed", second["status"] == "completed", second["status"])
    _check(
        checks,
        "resume_preserved_paused_page_prefix",
        paused_checkpoint.get("moved_pages", [])
        == resumed_checkpoint.get("moved_pages", [])[: len(paused_checkpoint.get("moved_pages", []))]
        and paused_checkpoint.get("last_replayed_seq", 0)
        <= resumed_checkpoint.get("last_replayed_seq", 0),
    )
    _check(
        checks,
        "resume_total_moved_set_matches_from_scratch",
        resumed_checkpoint["moved_pages"] == full_checkpoint["moved_pages"],
        {
            "from_scratch": len(full_checkpoint["moved_pages"]),
            "resumed": len(resumed_checkpoint["moved_pages"]),
        },
    )
    _check(
        checks,
        "resume_final_layout_matches_from_scratch",
        resumed_verify["final_layout"]["layout_digest"]
        == full_verify["final_layout"]["layout_digest"],
        {
            "from_scratch": full_verify["final_layout"]["layout_digest"],
            "resumed": resumed_verify["final_layout"]["layout_digest"],
        },
    )
    _check(
        checks,
        "resume_archive_matches_from_scratch",
        resumed_verify["archive"]["archive_digest"]
        == full_verify["archive"]["archive_digest"],
    )
    _check(
        checks,
        "resume_event_count_not_duplicated",
        len(resumed_facts["replay_results"]) == len(full_facts["replay_results"])
        and resumed_facts["unique_replay_seq"]
        and resumed_facts["accepted_replay_count"]
        == full_facts["accepted_replay_count"]
        and resumed_facts["rejected_replay_count"]
        == full_facts["rejected_replay_count"],
        {
            "events": len(resumed_facts["replay_results"]),
            "accepted": resumed_facts["accepted_replay_count"],
            "rejected": resumed_facts["rejected_replay_count"],
        },
    )
    _check(
        checks,
        "resume_no_page_moved_twice",
        resumed_facts["unique_source_pages"],
        len(resumed_facts["page_moves"]),
    )
    _check(
        checks,
        "resumed_verification",
        bool(resumed_verify and resumed_verify["ok"]),
    )

    # Fault diagnostics. Each fault runs in an isolated state.
    for fault in ("bounds", "chain", "checkpoint"):
        faulted = _make_kernel(base, data_dir, f"fault_{fault}")
        try:
            result = faulted.run(fault_inject=fault, fault_batch=2)
            diag = load_json(os.path.join(faulted.reports_dir, "diagnostics.json"))
            inspected = faulted.inspect()
        finally:
            faulted.close()
        _check(
            checks,
            f"fault_{fault}_rejects_batch_with_located_diagnostic",
            result["status"] == "failed"
            and diag["diagnostic"]["batch_id"] == 2
            and diag["diagnostic"]["page_no"] is not None
            and diag["diagnostic"]["event_seq"] is not None
            and diag["committed_state_retained"] is True,
            diag["diagnostic"],
        )
        _check(
            checks,
            f"fault_{fault}_keeps_committed_pages_readable",
            inspected["readable"]
            and inspected["checkpoint"]["last_completed_batch"] == 1,
            {
                "last_completed_batch": inspected["checkpoint"]["last_completed_batch"],
                "rows": inspected["committed_row_count"],
            },
        )

    all_ok = all(check["ok"] for check in checks)
    report = {
        "ok": all_ok,
        "seed": seed,
        "work_dir": base,
        "checks": checks,
        "failed_checks": [check for check in checks if not check["ok"]],
        "summary": {
            "checks": len(checks),
            "passed": sum(1 for check in checks if check["ok"]),
            "failed": sum(1 for check in checks if not check["ok"]),
        },
        "artifacts": {
            "data": data_dir,
            "full_reports": os.path.join(base, "full", "reports"),
            "resumed_reports": os.path.join(base, "resumed", "reports"),
        },
    }
    destination = report_path or os.path.join(base, "selftest_report.json")
    atomic_write_json(destination, report)
    report["report_path"] = destination
    return report
