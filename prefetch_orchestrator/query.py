"""Small locator API for reading a persisted orchestration ledger."""

from __future__ import annotations

from typing import Any


def _step_entry(ledger: dict[str, Any], step: int) -> dict[str, Any]:
    entry = ledger.get("index", {}).get("by_step", {}).get(str(step))
    if entry is None:
        raise KeyError(f"step {step} is not present in ledger")
    return entry


def query_step(
    ledger: dict[str, Any],
    step: int,
    depth: int | None = None,
) -> dict[str, Any]:
    entry = _step_entry(ledger, step)
    depth_key = str(depth) if depth is not None else None
    if depth_key is not None and depth_key not in entry["by_depth"]:
        raise KeyError(f"depth {depth} is not present for step {step}")

    depth_records = {
        key: value
        for key, value in entry["by_depth"].items()
        if depth_key is None or key == depth_key
    }
    explanations = {}
    for key, record in depth_records.items():
        reasons = []
        for deferred in record["why_not_inserted"]:
            reasons.append(
                {
                    "batch_id": deferred["batch_id"],
                    "status": deferred["status"],
                    "reason": deferred["reason"],
                    "constraints": deferred["constraints"],
                }
            )
        for idle in record["overlap"]["idle_segments"]:
            reasons.append(
                {
                    "batch_id": idle["batch_id"],
                    "status": "idle",
                    "reason": idle["reason"],
                    "constraints": idle["constraints"],
                    "idle_start": idle["start"],
                    "idle_end": idle["end"],
                }
            )
        explanations[key] = reasons

    return {
        "query": "step",
        "step": step,
        "batch_id": entry["batch_id"],
        "recommended_depth": ledger["index"]["recommended_depth"],
        "depth_records": depth_records,
        "why_not_inserted_or_idle": explanations,
        "locator_hints": ledger["index"]["locator_hints"],
    }


def query_batch(
    ledger: dict[str, Any],
    batch_id: str,
    depth: int | None = None,
) -> dict[str, Any]:
    normalized = batch_id.upper()
    entry = ledger.get("index", {}).get("by_batch", {}).get(normalized)
    if entry is None:
        raise KeyError(f"batch {normalized} is not present in ledger")
    depth_key = str(depth) if depth is not None else None
    if depth_key is not None and depth_key not in entry["by_depth"]:
        raise KeyError(f"depth {depth} is not present for batch {normalized}")
    depth_records = {
        key: value
        for key, value in entry["by_depth"].items()
        if depth_key is None or key == depth_key
    }
    return {
        "query": "batch",
        "batch_id": normalized,
        "step": entry["step"],
        "readiness": entry["readiness"],
        "sample_count": entry["sample_count"],
        "source_terminal_ids": entry["source_terminal_ids"],
        "samples": entry["samples"],
        "depth_records": depth_records,
        "locator_hints": ledger["index"]["locator_hints"],
    }
