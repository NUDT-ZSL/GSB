"""Shared helpers for the rescue kernel test-suite."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rescue.config import write_json  # noqa: E402
from rescue.generator import generate_dataset  # noqa: E402
from rescue.kernel import ReassemblyKernel  # noqa: E402
from rescue.reference import run_reference  # noqa: E402
from rescue.storage import StateStore  # noqa: E402


def make_config(tmp: Path, **overrides: Any) -> dict[str, Any]:
    """Build a small deterministic config rooted at *tmp*."""
    cfg: dict[str, Any] = {
        "schema": "rescue-config/v1",
        "session_id": "TEST-SESSION",
        "seed": 1234,
        "num_packets": 24,
        "start_seq": 1001,
        "send_interval_ms": 40,
        "base_delay_ms": 10,
        "jitter_ms": 4,
        "loss_rate": 0.15,
        "reorder_depth": 3,
        "dup_rate": 0.10,
        "dup_delay_ms": 50,
        "window_w": 8,
        "timeout_ms": 120,
        "max_timeouts": 3,
        "restart_cutoff_ms": 900,
        "paths": {
            "send_log": str(tmp / "send_records.jsonl"),
            "events": str(tmp / "network_events.jsonl"),
            "truth": str(tmp / "truth_summary.json"),
            "db": str(tmp / "rescue.db"),
            "main_report": str(tmp / "main.json"),
            "reference_report": str(tmp / "ref.json"),
            "comparison": str(tmp / "cmp.json"),
            "restart_report": str(tmp / "restart.json"),
        },
    }
    cfg.update(overrides)
    return cfg


def generate_in(tmp: Path, **overrides: Any) -> tuple[dict[str, Any], list[dict], list[dict], dict]:
    cfg = make_config(tmp, **overrides)
    truth = generate_dataset(
        cfg, cfg["paths"]["send_log"], cfg["paths"]["events"], cfg["paths"]["truth"]
    )
    from rescue.config import read_jsonl

    records = read_jsonl(cfg["paths"]["send_log"])
    events = read_jsonl(cfg["paths"]["events"])
    return cfg, records, events, truth


def run_main_full(cfg: dict[str, Any], records: list[dict], events: list[dict],
                  db_path: Path | str | None = None) -> dict[str, Any]:
    """Run the main kernel to completion on a fresh database."""
    db = Path(db_path) if db_path else Path(cfg["paths"]["db"])
    store = StateStore(db)
    kernel = ReassemblyKernel(store, cfg, records)
    for index, event in enumerate(events):
        kernel.handle_arrival(event, cursor_index=index)
    kernel.drain_timeouts()
    report = kernel.build_report()
    store.close()
    return report


def run_ref_full(cfg: dict[str, Any], records: list[dict], events: list[dict]) -> dict[str, Any]:
    return run_reference(cfg, records, events)


def make_records_and_events(seqs: list[int] | range,
                            events: list[dict[str, Any]],
                            send_ts: dict[int, int] | None = None,
                            payload: str = "aabb") -> tuple[list[dict], list[dict]]:
    """Build send records for the given seqs and return them with events.

    Event dicts are supplied by the caller (they already reference seq and
    payload_hex). Missing send timestamps default to 0 so hand-written timer
    math starts all initial holes at t=0.
    """
    records = []
    for index, seq in enumerate(seqs):
        records.append({
            "schema": "rescue-trace/v1",
            "session_id": "HAND",
            "seq": seq,
            "index": index,
            "payload_hex": payload,
            "payload_len": len(payload) // 2,
            "send_ts_ms": (send_ts or {}).get(seq, 0),
            "message_family": "test",
        })
    normalized_events = []
    for index, event in enumerate(events):
        row = dict(event)
        row.setdefault("payload_hex", payload)
        row.setdefault("event_id", index + 1)
        normalized_events.append(row)
    return records, normalized_events


def write_config_file(tmp: Path, cfg: dict[str, Any]) -> Path:
    path = tmp / "config.json"
    write_json(path, cfg)
    return path


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="rescue-test-"))
