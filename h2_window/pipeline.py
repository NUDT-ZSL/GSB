"""Reusable end-to-end artifact pipeline."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .core import ReplayResult, replay_events
from .diagnostics import diagnose
from .generator import encode_event_stream, generate_events
from .io_utils import write_json, write_jsonl
from .reference import verify_events


def write_replay_artifacts(result: ReplayResult, out_dir: str | Path) -> dict[str, str]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths = {
        "ledger": str(target / "ledger.jsonl"),
        "schedule": str(target / "schedule.jsonl"),
        "window_catalog": str(target / "window_catalog.json"),
        "blocking": str(target / "blocking.json"),
        "authorization": str(target / "authorization.json"),
        "summary": str(target / "summary.json"),
    }
    write_jsonl(paths["ledger"], result.event_records)
    schedule_rows = sorted(
        [*result.frame_records, *result.blocked_schedule_records],
        key=lambda row: (
            row["time"],
            row["source_event"],
            0 if row["record_type"] == "frame" else 1,
            row.get("frame_index", -1),
            row["stream_id"],
        ),
    )
    write_jsonl(
        paths["schedule"],
        schedule_rows,
    )
    write_json(paths["window_catalog"], result.window_catalog)
    write_json(paths["blocking"], result.blocking_report)
    write_json(paths["authorization"], result.authorization)
    write_json(paths["summary"], result.summary)
    return paths


def run_demo(
    seed: int,
    event_count: int,
    out_dir: str | Path,
) -> dict[str, Any]:
    from .events import load_events_from_text

    event_rows = generate_events(seed=seed, event_count=event_count)
    encoded = encode_event_stream(event_rows)
    events = load_events_from_text(encoded)
    result = replay_events(events)
    verification = verify_events(events, main_result=result)

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths = write_replay_artifacts(result, target)
    paths["events"] = str(target / "events.jsonl")
    paths["verification"] = str(target / "verification.json")
    paths["diagnostics"] = str(target / "diagnostics.json")
    write_jsonl(paths["events"], event_rows)
    write_json(paths["verification"], verification)

    stream_ids = [
        state["stream_id"] for state in result.window_catalog["streams"]
    ]
    diagnostic_views = {
        str(stream_id): diagnose(
            result.event_records,
            stream_id=stream_id,
            blocking_report=result.blocking_report,
        )
        for stream_id in stream_ids
    }
    write_json(
        paths["diagnostics"],
        {
            "seed": seed,
            "event_count": event_count,
            "event_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
            "views": diagnostic_views,
        },
    )

    return {
        "ok": verification["ok"],
        "seed": seed,
        "event_count": event_count,
        "event_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "summary": result.summary,
        "verification": {
            "ok": verification["ok"],
            "mismatch_count": verification["comparison"]["mismatch_count"],
            "authorization_ok": verification["authorization"]["ok"],
        },
        "paths": paths,
    }
