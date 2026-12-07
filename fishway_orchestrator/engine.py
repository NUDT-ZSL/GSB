from __future__ import annotations

import os
from typing import Any, Dict, Optional

from .diagnostics import build_diagnostic_report
from .ledger import load_ledger, save_ledger
from .lineage import build_lineage
from .notifications import compute_notifications
from .reconcile import build_reconciliation
from .subscriptions import derive_subscriptions
from .tombstones import apply_ledger, build_tombstone_report
from .verify import verify_against_truth


def run_pipeline(
    sample: Dict[str, Any],
    truth: Optional[Dict[str, Any]] = None,
    state_path: Optional[str] = "state/tombstone_ledger.json",
    now: Optional[int] = None,
    reset_state: bool = False,
    persist_state: bool = True,
) -> Dict[str, Any]:
    cutoff = int(now if now is not None else sample.get("evaluation_logical_time", 180))
    if reset_state and state_path and os.path.exists(state_path):
        os.unlink(state_path)

    ledger_existed = bool(state_path and os.path.exists(state_path))
    ledger = load_ledger(state_path) if state_path else None
    if ledger is None:
        from .ledger import empty_ledger
        ledger = empty_ledger()

    lineage_report = build_lineage(sample, cutoff)
    subscriptions = derive_subscriptions(sample, cutoff)
    notification_report = compute_notifications(sample, lineage_report, subscriptions)
    tombstone_report = build_tombstone_report(sample, lineage_report, subscriptions)
    apply_ledger(ledger, tombstone_report, reused_existing_ledger=ledger_existed)
    reconciliation = build_reconciliation(
        sample, lineage_report, notification_report, subscriptions
    )
    diagnostic_report = build_diagnostic_report(
        sample, lineage_report, notification_report, tombstone_report,
        reconciliation, subscriptions,
    )

    verification = None
    if truth is not None:
        verification = verify_against_truth(
            sample, truth, lineage_report, notification_report,
            tombstone_report, reconciliation, ledger,
        )

    if persist_state and state_path:
        save_ledger(state_path, ledger)

    return {
        "sample": sample,
        "truth": truth,
        "ledger": ledger,
        "lineage": lineage_report,
        "subscriptions": subscriptions,
        "notifications": notification_report,
        "tombstones": tombstone_report,
        "reconciliation": reconciliation,
        "diagnostic": diagnostic_report,
        "verification": verification,
        "evaluation_logical_time": cutoff,
    }


def pipeline_summary(bundle: Dict[str, Any]) -> Dict[str, Any]:
    notification_summary = bundle["notifications"]["summary"]
    tombstone_summary = bundle["tombstones"]["summary"]
    reconciliation = bundle["reconciliation"]
    verification = bundle.get("verification")
    return {
        "evaluation_logical_time": bundle["evaluation_logical_time"],
        "lineage": bundle["lineage"]["summary"],
        "notifications": notification_summary,
        "tombstones": tombstone_summary,
        "reconciliation": {
            "active_items": reconciliation.get("consistent_count", 0) + reconciliation.get("inconsistent_count", 0),
            "consistent_count": reconciliation.get("consistent_count"),
            "inconsistent_count": reconciliation.get("inconsistent_count"),
            "attribution_counts": reconciliation.get("attribution_counts"),
            "inactive_check_count": reconciliation.get("inactive_check_count"),
        },
        "verification": None if verification is None else {
            "passed": verification["passed"],
            "check_total": verification["check_total"],
            "check_passed": verification["check_passed"],
            "check_failed": verification["check_failed"],
        },
    }
