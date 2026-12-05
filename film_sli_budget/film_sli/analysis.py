"""End-to-end deterministic analysis orchestration."""

from __future__ import annotations

from typing import Any

from .allocation import build_allocation
from .budget import build_budget_ledger
from .decisions import evaluate_phases
from .model import WindowConfig
from .validation import LoadResult, load_events
from .windows import (
    build_windows,
    compute_window_metrics,
    coverage_conservation,
    split_batch_across_windows,
)


def analyze_dataset(dataset: dict[str, Any], run_id: str = "ANALYSIS") -> dict[str, Any]:
    config = WindowConfig.from_dict(dataset["config"])
    load_result: LoadResult = load_events(dataset)
    windows = build_windows(config)

    contributions: list[dict[str, Any]] = []
    for batch in load_result.batches:
        contributions.extend(split_batch_across_windows(batch, windows))
    for contribution in contributions:
        contribution["run_id"] = run_id

    window_rows = compute_window_metrics(windows, contributions)
    ledger, budget_summary = build_budget_ledger(window_rows, config)
    for entry in ledger:
        entry["run_id"] = run_id

    phase_decisions = evaluate_phases(
        load_result.phase_events,
        window_rows,
        ledger,
        contributions,
        config,
        config.horizon_time,
    )
    for decision in phase_decisions:
        decision["run_id"] = run_id

    coverage = coverage_conservation(window_rows, load_result.batches)
    allocation = build_allocation(
        dataset.get("future_batches", []),
        load_result.batches,
        int(budget_summary["total_consumed"]),
        int(config.quota_failed_frames),
    )

    return {
        "run_id": run_id,
        "config": config.to_dict(),
        "config_object": config,
        "load_result": load_result,
        "batches": load_result.batches,
        "phase_events": load_result.phase_events,
        "issues": [issue.to_dict() for issue in load_result.issues],
        "load_traces": load_result.load_traces,
        "phase_traces": load_result.phase_traces,
        "windows": window_rows,
        "contributions": contributions,
        "ledger": ledger,
        "budget_summary": budget_summary,
        "phase_decisions": phase_decisions,
        "coverage": coverage,
        "allocation": allocation,
    }
