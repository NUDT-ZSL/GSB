from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from .generator import generate_project
from .models import Event
from .service import NetworkService


def _canonical_hash(rows: list[dict[str, Any]]) -> str:
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _snapshot(
    service: NetworkService,
    terminal_id: str | None = None,
    max_sequence: int | None = None,
) -> list[dict[str, Any]]:
    rows = service.storage.get_estimates(
        terminal_id=terminal_id,
        include_rejected=True,
    )
    if max_sequence is not None:
        rows = [row for row in rows if row["sequence_no"] <= max_sequence]
    return rows


def run_verification(
    project_dir: str | Path,
    split_sequence: int = 60,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="gsb-verify-") as temporary:
        root = Path(temporary)
        project_a = root / "project_a"
        project_b = root / "project_b"
        generate_project(project_a, seed=20261129, force=True)
        generate_project(project_b, seed=20261129, force=True)
        checksum_a = (project_a / "checksums.json").read_bytes()
        checksum_b = (project_b / "checksums.json").read_bytes()
        deterministic = checksum_a == checksum_b

        full = NetworkService(project_a, root / "full.sqlite3")
        full_hash = _canonical_hash(_snapshot(full))
        full_prefix = _snapshot(full, max_sequence=split_sequence)
        full_prefix_hash = _canonical_hash(full_prefix)
        full.close()

        split = NetworkService(
            project_a,
            root / "split.sqlite3",
            auto_process=False,
        )
        split.process_pending(
            batch_type="verification_split",
            limit_per_terminal=split_sequence,
        )
        split_prefix_hash = _canonical_hash(
            _snapshot(split, max_sequence=split_sequence)
        )
        split.close()

        resumed = NetworkService(project_a, root / "split.sqlite3")
        resumed_hash = _canonical_hash(_snapshot(resumed))
        resumed_prefix_hash = _canonical_hash(
            _snapshot(resumed, max_sequence=split_sequence)
        )
        resume_batch = resumed.storage.get_batches(1)
        last_resume = resumed.last_resume
        resumed.close()

        incremental_db = root / "incremental.sqlite3"
        incremental = NetworkService(project_a, incremental_db)
        event_result = incremental.add_event(
            event_type="handover",
            terminal_id="T06",
            time_us=1_800_000_106_000_000,
            from_access_point_id="AP3",
            to_access_point_id="AP4",
            affected_link_ids=["WL-T06-AP3", "WL-T06-AP4"],
            reason="verification_historical_handover",
            event_id="EVT-VERIFY-0001",
        )
        incremental_t06 = _snapshot(incremental, terminal_id="T06")
        incremental_hash = _canonical_hash(incremental_t06)
        incremental.close()

        fresh_db = root / "fresh-with-event.sqlite3"
        fresh = NetworkService(project_a, fresh_db, auto_process=False)
        fresh.storage.add_event(
            Event(
                event_id="EVT-VERIFY-0001",
                event_type="handover",
                terminal_id="T06",
                time_us=1_800_000_106_000_000,
                from_access_point_id="AP3",
                to_access_point_id="AP4",
                affected_link_ids=("WL-T06-AP3", "WL-T06-AP4"),
                reason="verification_historical_handover",
                source="verification",
            )
        )
        fresh.process_pending(batch_type="verification_fresh_with_event")
        fresh.recompute_anomalies()
        fresh_t06 = _snapshot(fresh, terminal_id="T06")
        fresh_hash = _canonical_hash(fresh_t06)
        fresh.close()

        result = {
            "passed": (
                deterministic
                and full_prefix_hash == split_prefix_hash
                and full_prefix_hash == resumed_prefix_hash
                and full_hash == resumed_hash
                and incremental_hash == fresh_hash
            ),
            "deterministic_generation": {
                "passed": deterministic,
                "seed": 20261129,
                "sha256": hashlib.sha256(checksum_a).hexdigest(),
            },
            "resume_bitwise_equal": {
                "passed": (
                    full_prefix_hash == split_prefix_hash
                    and full_prefix_hash == resumed_prefix_hash
                    and full_hash == resumed_hash
                ),
                "split_sequence": split_sequence,
                "full_prefix_sha256": full_prefix_hash,
                "saved_prefix_sha256": split_prefix_hash,
                "resumed_prefix_sha256": resumed_prefix_hash,
                "full_sha256": full_hash,
                "resumed_sha256": resumed_hash,
                "continuation_points": last_resume.get("continuation_points")
                if last_resume
                else {},
                "last_batch": resume_batch[0] if resume_batch else None,
            },
            "incremental_event_equivalence": {
                "passed": incremental_hash == fresh_hash,
                "event": event_result["event"],
                "recomputed_terminals": event_result["recomputed_terminals"],
                "incremental_sha256": incremental_hash,
                "fresh_full_run_sha256": fresh_hash,
                "difference_summary": event_result["differences"],
            },
        }
        return result
