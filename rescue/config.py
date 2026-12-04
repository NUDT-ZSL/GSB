"""Configuration loading and small JSONL/IO helpers.

Only the Python standard library is used.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "configs" / "default.json"

# Keys that must exist in every configuration.
REQUIRED_KEYS = (
    "seed",
    "num_packets",
    "start_seq",
    "window_w",
    "timeout_ms",
    "max_timeouts",
)

DEFAULT_PATHS = {
    "send_log": "data/generated/send_records.jsonl",
    "events": "data/generated/network_events.jsonl",
    "truth": "data/generated/truth_summary.json",
    "db": "data/state/rescue.db",
    "main_report": "data/output/main_report.json",
    "reference_report": "data/output/reference_report.json",
    "comparison": "data/output/comparison.json",
    "restart_report": "data/output/restart_verification.json",
}


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load a JSON config. Relative ``paths`` are resolved against *root*
    supplied later via :func:`resolve_paths` (default: current working dir).
    """
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    with cfg_path.open("r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    missing = [key for key in REQUIRED_KEYS if key not in cfg]
    if missing:
        raise ValueError(f"config {cfg_path} missing keys: {', '.join(missing)}")
    paths = dict(DEFAULT_PATHS)
    paths.update(cfg.get("paths", {}))
    cfg["paths"] = paths
    return cfg


def resolve_paths(cfg: dict[str, Any], root: str | Path | None = None) -> dict[str, Path]:
    """Resolve every configured path to an absolute :class:`Path`."""
    base = Path(root) if root else Path.cwd()
    resolved: dict[str, Path] = {}
    for key, raw in cfg.get("paths", {}).items():
        candidate = Path(raw)
        resolved[key] = candidate if candidate.is_absolute() else (base / candidate)
    return resolved


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Read a JSON Lines file into a list of dictionaries."""
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number} invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} expected a JSON object")
            rows.append(row)
    return rows


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return target


def file_sha256(path: str | Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_send_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate terminal send records.

    The terminal allocates sequence numbers monotonically in send order and a
    session uses one contiguous sequence range. Returns diagnostic records
    (empty for a well-formed generated trace).
    """
    diagnostics: list[dict[str, Any]] = []
    if not records:
        diagnostics.append(
            {"level": "error", "code": "empty_send_log", "seq": None,
             "message": "send record list is empty"}
        )
        return diagnostics

    seen: set[int] = set()
    previous_send_ts: int | None = None
    expected_seq = int(records[0]["seq"])
    for index, row in enumerate(records):
        seq = row.get("seq")
        if not isinstance(seq, int):
            diagnostics.append(
                {"level": "error", "code": "bad_seq", "seq": None,
                 "message": f"row {index} has non-integer seq: {seq!r}"}
            )
            continue
        if seq in seen:
            diagnostics.append(
                {"level": "error", "code": "send_seq_duplicate", "seq": seq,
                 "message": f"duplicate send record for seq {seq} at row {index}"}
            )
        seen.add(seq)
        if seq != expected_seq:
            if seq > expected_seq:
                missing = list(range(expected_seq, seq))
                diagnostics.append(
                    {"level": "error", "code": "send_seq_gap", "seq": seq,
                     "message": f"session sequence gap before seq {seq}; "
                                f"missing {missing}"}
                )
            else:
                diagnostics.append(
                    {"level": "error", "code": "send_seq_disorder", "seq": seq,
                     "message": f"send records not monotonic at row {index}: "
                                f"expected {expected_seq}, got {seq}"}
                )
        expected_seq = max(expected_seq, seq) + 1

        send_ts = row.get("send_ts_ms")
        if isinstance(send_ts, int) and previous_send_ts is not None and send_ts < previous_send_ts:
            diagnostics.append(
                {"level": "warning", "code": "send_time_regression", "seq": seq,
                 "message": f"send_ts decreases at seq {seq}"}
            )
        if isinstance(send_ts, int):
            previous_send_ts = send_ts

        payload_hex = row.get("payload_hex")
        if not isinstance(payload_hex, str):
            diagnostics.append(
                {"level": "error", "code": "bad_payload", "seq": seq,
                 "message": f"seq {seq} missing hex payload bytes"}
            )
        else:
            try:
                bytes.fromhex(payload_hex)
            except ValueError:
                diagnostics.append(
                    {"level": "error", "code": "bad_payload_hex", "seq": seq,
                     "message": f"seq {seq} payload is not valid hex"}
                )
    return diagnostics
