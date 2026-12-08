"""Local JSON/JSONL persistence for lifecycle ledgers and capacity curves."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .events import event_to_dict
from .kernel import StreamingRenderKernel
from .reference import build_reference
from .generator import Scenario


def ensure_directory(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return target


def write_jsonl(path: str | Path, rows: list[dict[str, Any]] | list[Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            if hasattr(row, "__dataclass_fields__"):
                payload = _dataclass_row(row)
            else:
                payload = row
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            handle.write("\n")
    return target


def _dataclass_row(value: Any) -> dict[str, Any]:
    from dataclasses import asdict

    return asdict(value)


def account_to_dict(account: Any) -> dict[str, Any]:
    return {
        "call_id": account.call_id,
        "arrival_event_seq": account.arrival_event_seq,
        "arrival_fragment_seq": account.arrival_fragment_seq,
        "state": account.state,
        "slot": account.slot,
        "queue_position": account.queue_position,
        "was_queued": account.was_queued,
        "admission_seq": account.admission_seq,
        "admitted_event_seq": account.admitted_event_seq,
        "admitted_fragment_seq": account.admitted_fragment_seq,
        "rendered_fragment_count": account.rendered_fragment_count,
        "rendered_bytes": account.rendered_bytes,
        "render_steps": [
            [
                step.fragment_seq,
                step.call_fragment_index,
                step.stage,
                step.bytes,
                step.processed_event_seq,
            ]
            for step in account.render_steps
        ],
        "depth": account.depth,
        "depth_path": account.depth_path,
        "last_stage": account.last_stage,
        "last_fragment_seq": account.last_fragment_seq,
        "last_event_seq": account.last_event_seq,
        "last_call_fragment_index": account.last_call_fragment_index,
        "finish_event_seq": account.finish_event_seq,
        "completed_event_seq": account.completed_event_seq,
        "cancel_event_seq": account.cancel_event_seq,
        "cancel_seq": account.cancel_seq,
        "release_seq": account.release_seq,
        "suppressed_fragments": account.suppressed_fragments,
    }


def write_run_records(
    out_dir: str | Path,
    scenario: Scenario,
    kernel: StreamingRenderKernel,
    extra_summary: dict[str, Any] | None = None,
) -> dict[str, Path]:
    directory = ensure_directory(out_dir)
    paths: dict[str, Path] = {}

    paths["events"] = write_jsonl(
        directory / "events.jsonl", [event_to_dict(event) for event in scenario.events]
    )
    paths["call_accounts"] = write_jsonl(
        directory / "call_accounts.jsonl",
        [account_to_dict(account) for account in kernel.accounts.values()],
    )
    paths["admissions"] = write_jsonl(directory / "admissions.jsonl", kernel.admissions)
    paths["releases"] = write_jsonl(directory / "releases.jsonl", kernel.releases)
    paths["cancel_classifications"] = write_jsonl(
        directory / "cancel_classifications.jsonl", kernel.cancellations
    )
    paths["capacity_curve"] = write_jsonl(directory / "capacity_curve.jsonl", kernel.curve)

    reference_source = getattr(scenario, "reference_events", None) or scenario.events
    reference = build_reference(reference_source)
    paths["reference_render"] = write_json(directory / "reference_render.json", reference)

    category_counts: dict[str, int] = {}
    for record in kernel.cancellations:
        category_counts[record.category] = category_counts.get(record.category, 0) + 1

    summary = {
        "seed": scenario.seed,
        "generator_parameters": scenario.parameters,
        "event_count": len(scenario.events),
        "fragment_event_count": sum(
            1 for event in scenario.events if event.__class__.__name__ == "FragmentEvent"
        ),
        "call_count": len(kernel.accounts),
        "admission_count": len(kernel.admissions),
        "release_count": len(kernel.releases),
        "cancel_count": len(kernel.cancellations),
        "category_counts": category_counts,
        "capacity_curve_points": len(kernel.curve),
        "final_used_slots": kernel.used_slots(),
        "final_live_buffer_bytes": kernel.live_buffer_bytes,
        "suppressed_total": kernel.suppressed_total,
        "closed": kernel.closed,
    }
    if extra_summary:
        summary.update(extra_summary)
    paths["summary"] = write_json(directory / "run_summary.json", summary)
    return paths


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    rows: list[dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
