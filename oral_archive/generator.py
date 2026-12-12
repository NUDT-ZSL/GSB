"""Deterministic synthetic oral-history shard-upload workload generator."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .discovery import write_json

SHANGHAI = timezone(timedelta(hours=8))
SWEEP_SECONDS = 1_797_040_800  # 2026-12-12T10:00:00+08:00
IDLE_TIMEOUT_SECONDS = 1_800

PRESETS: dict[str, dict[str, int]] = {
    "smoke": {"sessions": 120, "events": 6_000, "seed": 20261212},
    "small": {"sessions": 3_000, "events": 80_000, "seed": 20261212},
    "bench": {"sessions": 6_000, "events": 150_000, "seed": 20261212},
    "large": {"sessions": 12_000, "events": 300_000, "seed": 20261212},
}

TERMINALS = [f"T-{index:04d}" for index in range(1, 65)]


def _kind_for_index(index: int) -> str:
    bucket = index % 100
    if bucket < 40:
        return "merged_clean"
    if bucket < 56:
        return "merged_duplicate"
    if bucket < 66:
        return "merged_out_of_range"
    if bucket < 72:
        return "merged_duplicate_out_of_range"
    if bucket < 77:
        return "tie_merge_first"
    if bucket < 80:
        return "tie_abort_first"
    if bucket < 88:
        return "aborted_before_merge"
    if bucket < 96:
        return "reclaimed_old"
    return "active_slow"


def _sha(seed: int, *parts: Any) -> str:
    payload = f"{seed}|" + "|".join(str(part) for part in parts)
    digest = hashlib.sha256(payload.encode("utf-8"))
    return digest.hexdigest()


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
            handle.write("\n")


def generate_dataset(
    out_dir: str | Path,
    *,
    sessions: int | None = None,
    events: int | None = None,
    seed: int | None = None,
    preset: str | None = None,
) -> dict[str, Any]:
    if preset is not None:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
        preset_values = PRESETS[preset]
        sessions = sessions or preset_values["sessions"]
        events = events or preset_values["events"]
        seed = seed if seed is not None else preset_values["seed"]
    if not sessions or not events:
        raise ValueError("sessions and events are required unless a preset is supplied")
    seed = seed if seed is not None else 20261212
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    session_rows: list[dict[str, Any]] = []
    request_rows: list[dict[str, Any]] = []
    all_events: list[dict[str, Any]] = []
    events_by_session: dict[str, list[dict[str, Any]]] = {}
    kinds: dict[str, str] = {}
    part_sizes_by_session: dict[str, list[int]] = {}
    decisive_request: dict[str, str] = {}

    event_sequence = 0
    request_sequence = 0

    def add_event(
        sid: str,
        shard_no: int,
        arrived_at: int,
        size_bytes: int,
        variant: str,
    ) -> dict[str, Any]:
        nonlocal event_sequence
        event_sequence += 1
        event_id = f"{sid}-EVT-{event_sequence:07d}"
        record = {
            "event_id": event_id,
            "session_id": sid,
            "shard_no": shard_no,
            "size_bytes": int(size_bytes),
            "arrived_at": int(arrived_at),
            "sequence": event_sequence,
            "content_hash": _sha(seed, event_id, sid, shard_no, arrived_at, size_bytes, variant),
        }
        all_events.append(record)
        events_by_session[sid].append(record)
        return record

    def add_request(sid: str, kind: str, requested_at: int, request_id: str | None = None) -> dict[str, Any]:
        nonlocal request_sequence
        request_sequence += 1
        normalized_kind = "merge_commit" if kind == "merge" else "abort_request"
        record = {
            "request_id": request_id or f"{sid}-REQ-{kind.upper()}-{request_sequence:05d}",
            "session_id": sid,
            "request_type": normalized_kind,
            "requested_at": int(requested_at),
            "sequence": request_sequence,
        }
        request_rows.append(record)
        return record

    mean_shards = max(6, int(events / sessions / 1.55))

    for index in range(1, sessions + 1):
        sid = f"S{index:06d}"
        kind = _kind_for_index(index - 1)
        boundary_indices = {100}
        if sessions >= 500:
            boundary_indices.add(500)
        if sessions >= 1000:
            boundary_indices.add(1000)
        if index in boundary_indices:
            kind = "reclaimed_boundary"
        kinds[sid] = kind
        terminal = TERMINALS[(index * 37) % len(TERMINALS)]
        shard_count = rng.randint(max(6, mean_shards - 5), mean_shards + 5)
        part_sizes = [rng.randint(180_000, 900_000) for _ in range(shard_count)]
        part_sizes_by_session[sid] = part_sizes
        declared_bytes = sum(part_sizes)
        events_by_session[sid] = []

        if kind == "active_slow":
            end_t = SWEEP_SECONDS - rng.randint(20, 900)
            created = end_t - rng.randint(120, 1_200)
            received_count = rng.randint(1, max(1, shard_count // 3))
        elif kind in ("reclaimed_old", "reclaimed_boundary"):
            exact_boundary = kind == "reclaimed_boundary"
            end_t = SWEEP_SECONDS - IDLE_TIMEOUT_SECONDS - (0 if exact_boundary else rng.randint(300, 7_200))
            created = end_t - rng.randint(1_800, 20_000)
            received_count = shard_count
        elif kind in ("aborted_before_merge", "tie_abort_first"):
            created = SWEEP_SECONDS - rng.randint(7_200, 86_400)
            end_t = created + rng.randint(900, 5_200)
            received_count = shard_count
        else:
            created = SWEEP_SECONDS - rng.randint(10_800, 86_400)
            end_t = created + rng.randint(700, 4_800)
            received_count = shard_count

        session_rows.append({
            "session_id": sid,
            "object_key": f"archive://oral-history/{seed}/interviews/{sid}.mxf",
            "terminal_id": terminal,
            "created_at": created,
            "declared_shard_count": shard_count,
            "declared_target_bytes": declared_bytes,
            "shard_start": 1,
            "batch_id": f"ORAL-{seed}",
        })

        span = max(1, end_t - created)
        event_times: dict[int, int] = {}
        for shard_no in range(1, received_count + 1):
            base_t = created + int(span * shard_no / max(1, received_count)) + rng.randint(-25, 25)
            event_t = max(created + 1, min(end_t, base_t))
            event_times[shard_no] = event_t
            size = part_sizes[shard_no - 1]

            duplicate_everything = kind == "merged_duplicate" and kind != "merged_duplicate_out_of_range"
            duplicate_half = kind == "merged_duplicate_out_of_range" and shard_no % 2 == 0
            inject_old_duplicate = kind == "reclaimed_old" and shard_no % 3 == 0
            inject_active_duplicate = kind == "active_slow" and shard_no == 1 and rng.random() < 0.5

            if duplicate_everything or duplicate_half or inject_old_duplicate:
                old_size = max(1, size + rng.randint(-80_000, 80_000))
                add_event(sid, shard_no, max(created, event_t - rng.randint(20, 260)), old_size, "earlier-different-content")
                winner_t = min(end_t, event_t + rng.randint(1, 180))
                add_event(sid, shard_no, winner_t, size, "last-arrival-correct")
            elif inject_active_duplicate:
                add_event(sid, shard_no, event_t, size, "first")
                add_event(sid, shard_no, min(end_t + 300, event_t + rng.randint(1, 120)), size + rng.randint(-1000, 1000), "later-different")
            else:
                add_event(sid, shard_no, event_t, size, "canonical")

        def add_out_of_range(count: int) -> None:
            for _ in range(count):
                choice = rng.randrange(4)
                if choice == 0:
                    shard_no = shard_count + rng.randint(1, 8)
                elif choice == 1:
                    shard_no = 0
                elif choice == 2:
                    shard_no = -rng.randint(1, 5)
                else:
                    shard_no = 900_000 + rng.randint(0, 9_999)
                if kind in ("reclaimed_old", "reclaimed_boundary"):
                    event_t = max(created, end_t - rng.randint(1, 1_200))
                elif kind == "active_slow":
                    event_t = max(created, end_t - rng.randint(1, 600))
                else:
                    event_t = max(created, min(end_t + rng.randint(-300, 300), SWEEP_SECONDS + 3600))
                add_event(sid, shard_no, event_t, rng.randint(12_000, 2_400_000), "out-of-range")

        if kind == "merged_out_of_range":
            add_out_of_range(rng.randint(2, 5))
        elif kind == "merged_duplicate_out_of_range":
            add_out_of_range(rng.randint(2, 4))
        elif kind in ("reclaimed_old", "reclaimed_boundary"):
            add_out_of_range(rng.randint(2, 5))
        elif kind == "active_slow":
            add_out_of_range(rng.randint(1, 3))
        elif kind == "aborted_before_merge":
            if rng.random() < 0.6:
                add_out_of_range(rng.randint(1, 3))

        if kind in ("merged_clean", "merged_duplicate", "merged_out_of_range", "merged_duplicate_out_of_range"):
            merge_t = end_t + rng.randint(10, 120)
            merge_request = add_request(sid, "merge", merge_t)
            decisive_request[sid] = merge_request["request_id"]
            if rng.random() < 0.8:
                add_request(sid, "merge", merge_t, merge_request["request_id"])
            if rng.random() < 0.5:
                add_request(sid, "merge", merge_t + rng.randint(300, 1_800))

        elif kind == "tie_merge_first":
            tie_t = end_t
            merge_request = add_request(sid, "merge", tie_t)
            add_request(sid, "merge", tie_t, merge_request["request_id"])
            add_request(sid, "abort", tie_t)
            decisive_request[sid] = merge_request["request_id"]

        elif kind == "tie_abort_first":
            tie_t = end_t
            abort_request = add_request(sid, "abort", tie_t)
            add_request(sid, "abort", tie_t, abort_request["request_id"])
            add_request(sid, "merge", tie_t)
            decisive_request[sid] = abort_request["request_id"]

        elif kind == "aborted_before_merge":
            abort_t = created + max(120, int(span * rng.uniform(0.25, 0.65)))
            abort_request = add_request(sid, "abort", abort_t)
            if rng.random() < 0.8:
                add_request(sid, "abort", abort_t, abort_request["request_id"])
            late_merge_t = max(end_t, abort_t) + rng.randint(60, 420)
            add_request(sid, "merge", late_merge_t)
            decisive_request[sid] = abort_request["request_id"]

        elif kind in ("reclaimed_old", "reclaimed_boundary") and index % 3 == 0 and kind != "reclaimed_boundary":
            early_merge_t = created + rng.randint(60, 220)
            add_request(sid, "merge", early_merge_t)

    # Fill the requested event volume with deterministic loser/out-of-range writes.
    session_ids = [row["session_id"] for row in session_rows]
    filler_index = 0
    while len(all_events) < events:
        sid = session_ids[filler_index % len(session_ids)]
        filler_index += 1
        current_max_t = max(event["arrived_at"] for event in events_by_session[sid])
        if rng.random() < 0.65:
            shard_count = next(row["declared_shard_count"] for row in session_rows if row["session_id"] == sid)
            shard_no = rng.randint(1, shard_count)
            winner_like = [
                event for event in events_by_session[sid]
                if event["shard_no"] == shard_no and 1 <= shard_no <= shard_count
            ]
            reference_t = max((event["arrived_at"] for event in winner_like), default=current_max_t)
            size = part_sizes_by_session[sid][shard_no - 1]
            add_event(sid, shard_no, max(0, reference_t - rng.randint(1, 5_000)), size, "volume-filler-loser")
        else:
            shard_no = 900_000 + filler_index
            add_event(sid, shard_no, current_max_t - rng.randint(1, 3_600), rng.randint(8_000, 1_800_000), "volume-filler-oor")

    rng.shuffle(all_events)
    _write_jsonl(out / "sessions.jsonl", session_rows)
    _write_jsonl(out / "shard_events.jsonl", all_events)
    _write_jsonl(out / "requests.jsonl", request_rows)

    config = {
        "schema": "oral-archive-expiry-config/v1",
        "rule_version": "oral-adjudication-v1",
        "time_unit": "seconds",
        "idle_timeout_seconds": IDLE_TIMEOUT_SECONDS,
        "sweep_time": "2026-12-12T10:00:00+08:00",
        "cutoff_time": SWEEP_SECONDS,
        "boundary": "gte",
        "shard_start": 1,
        "same_config_for_all_scale_tiers": True,
    }
    write_json(out / "expiry_config.json", config)

    existing_objects = []
    for index in range(1, 41):
        existing_objects.append({
            "object_key": f"archive://oral-history/previous/finished/{index:04d}.mxf",
            "session_id": f"OLD-S{index:05d}",
            "bytes": rng.randint(20_000_000, 180_000_000),
            "status": "finished",
        })
    _write_jsonl(out / "existing_objects.jsonl", existing_objects)

    truth_sessions: dict[str, dict[str, Any]] = {}
    session_by_id = {row["session_id"]: row for row in session_rows}
    bytes_by_session: dict[str, int] = {}
    for sid, records in events_by_session.items():
        bytes_by_session[sid] = sum(event["size_bytes"] for event in records)
        session = session_by_id[sid]
        start = int(session["shard_start"])
        count = int(session["declared_shard_count"])
        valid = [event for event in records if start <= event["shard_no"] < start + count]
        valid.sort(key=lambda event: (event["arrived_at"], event["sequence"]))
        winners: dict[int, dict[str, Any]] = {}
        for event in valid:
            winners[event["shard_no"]] = event
        expected_status = {
            "merged_clean": "merged",
            "merged_duplicate": "merged",
            "merged_out_of_range": "merged",
            "merged_duplicate_out_of_range": "merged",
            "tie_merge_first": "merged",
            "tie_abort_first": "aborted",
            "aborted_before_merge": "aborted",
            "reclaimed_old": "reclaimed",
            "reclaimed_boundary": "reclaimed",
            "active_slow": "in_progress",
        }[kinds[sid]]
        disposition_ids = [
            event["event_id"] for event in records
            if not (start <= event["shard_no"] < start + count)
            or event["event_id"] not in {winner["event_id"] for winner in winners.values()}
        ]
        truth_sessions[sid] = {
            "kind": kinds[sid],
            "expected_status": expected_status,
            "expected_decisive_request_id": decisive_request.get(sid),
            "expected_winner_event_ids": {str(shard): event["event_id"] for shard, event in winners.items()},
            "expected_disposition_event_ids": disposition_ids,
            "expected_reclaim_event_ids": [event["event_id"] for event in records] if expected_status == "reclaimed" else [],
            "expected_input_bytes": bytes_by_session[sid],
        }

    query_fixtures = _build_query_fixtures(session_rows, truth_sessions, bytes_by_session)
    truth = {
        "schema": "oral-archive-truth/v1",
        "seed": seed,
        "preset": preset,
        "sweep_seconds": SWEEP_SECONDS,
        "idle_timeout_seconds": IDLE_TIMEOUT_SECONDS,
        "session_count": len(session_rows),
        "event_count": len(all_events),
        "request_count": len(request_rows),
        "status_counts": {
            status: sum(1 for item in truth_sessions.values() if item["expected_status"] == status)
            for status in ("merged", "aborted", "reclaimed", "in_progress")
        },
        "sessions": truth_sessions,
        "query_fixtures": query_fixtures,
    }
    write_json(out / "truth.json", truth)
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "out_dir": str(out),
        "seed": seed,
        "preset": preset,
        "files": {
            "sessions": "sessions.jsonl",
            "shard_events": "shard_events.jsonl",
            "requests": "requests.jsonl",
            "config": "expiry_config.json",
            "existing_objects": "existing_objects.jsonl",
            "truth": "truth.json",
        },
        "session_count": len(session_rows),
        "event_count": len(all_events),
        "request_count": len(request_rows),
        "status_counts": truth["status_counts"],
    }
    write_json(out / "generator_manifest.json", manifest)
    return manifest


def _iso(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, SHANGHAI).isoformat()


def _build_query_fixtures(
    session_rows: list[dict[str, Any]],
    truth_sessions: dict[str, dict[str, Any]],
    bytes_by_session: dict[str, int],
) -> list[dict[str, Any]]:
    fixtures: list[dict[str, Any]] = []
    by_terminal: dict[str, list[dict[str, Any]]] = {}
    for session in session_rows:
        by_terminal.setdefault(session["terminal_id"], []).append(session)

    for terminal_id, name in (("T-0001", "balanced-terminal-broad"), ("T-0002", "balanced-terminal-broad-2"), ("T-0003", "balanced-terminal-broad-3")):
        rows = by_terminal.get(terminal_id, [])
        if not rows:
            continue
        starts = [int(row["created_at"]) for row in rows]
        start = min(starts) - 1
        end = max(starts) + 1
        expected = _query_expected(rows, truth_sessions, bytes_by_session, "created_at", start, end)
        fixtures.append({
            "name": name,
            "terminal_id": terminal_id,
            "start": _iso(start),
            "end": _iso(end),
            "time_field": "created_at",
            "expected": expected,
        })

    first_terminal = "T-0001"
    fixtures.append({
        "name": "known-terminal-empty-interval",
        "terminal_id": first_terminal,
        "start": "2026-12-11T00:00:00+08:00",
        "end": "2026-12-11T00:01:00+08:00",
        "time_field": "created_at",
        "expected": {
            "terminal_known": True,
            "empty_interval": True,
            "reclaimed_session_count": 0,
            "reclaimed_bytes": 0,
            "in_progress_session_count": 0,
            "in_progress_received_bytes": 0,
        },
    })
    fixtures.append({
        "name": "unknown-terminal-distinct-from-empty",
        "terminal_id": "T-NO-SUCH-TERMINAL",
        "start": _iso(SWEEP_SECONDS - 86_400),
        "end": _iso(SWEEP_SECONDS),
        "time_field": "created_at",
        "expected": {
            "terminal_known": False,
            "empty_interval": False,
            "reclaimed_session_count": 0,
            "reclaimed_bytes": 0,
            "in_progress_session_count": 0,
            "in_progress_received_bytes": 0,
        },
    })

    terminal_id = "T-0004"
    rows = by_terminal.get(terminal_id, [])
    if rows:
        last_times: list[int] = []
        for row in rows:
            sid = row["session_id"]
            # Truth does not store latest time; derive from generated byte map is
            # insufficient, so use session creation broad window for this fixture.
            last_times.append(int(row["created_at"]))
        start = min(last_times) - 1
        end = max(last_times) + 1
        expected = _query_expected(rows, truth_sessions, bytes_by_session, "created_at", start, end)
        fixtures.append({
            "name": "fourth-terminal-created-window",
            "terminal_id": terminal_id,
            "start": _iso(start),
            "end": _iso(end),
            "time_field": "created_at",
            "expected": expected,
        })
    return fixtures


def _query_expected(
    rows: list[dict[str, Any]],
    truth_sessions: dict[str, dict[str, Any]],
    bytes_by_session: dict[str, int],
    time_field: str,
    start: int,
    end: int,
) -> dict[str, Any]:
    selected = []
    for row in rows:
        value = int(row["created_at"]) if time_field == "created_at" else int(row["created_at"])
        if start <= value <= end:
            selected.append(row)
    reclaimed = [row for row in selected if truth_sessions[row["session_id"]]["expected_status"] == "reclaimed"]
    active = [row for row in selected if truth_sessions[row["session_id"]]["expected_status"] == "in_progress"]
    return {
        "terminal_known": True,
        "empty_interval": not selected,
        "reclaimed_session_count": len(reclaimed),
        "reclaimed_bytes": sum(bytes_by_session[row["session_id"]] for row in reclaimed),
        "in_progress_session_count": len(active),
        "in_progress_received_bytes": sum(bytes_by_session[row["session_id"]] for row in active),
    }
