#!/usr/bin/env python3
"""Exercise deterministic fault scenarios against the adjudication core."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.canonical import sign_request
from gateway.core import AdjudicationCore


SECRET = "anomaly-fixture-secret"
KEY_ID = "anomaly-key"
EMPTY_BODY = hashlib.sha256(b"").hexdigest()


def request_for(
    timestamp: int,
    nonce: str,
    *,
    key_id: str = KEY_ID,
    secret: str = SECRET,
    query: str = "a=1&b=2",
) -> dict[str, Any]:
    return sign_request(
        {
            "method": "POST",
            "path": "/v1/anomaly/records",
            "query": query,
            "body_sha256": EMPTY_BODY,
            "timestamp": str(timestamp),
            "nonce": nonce,
            "key_id": key_id,
        },
        secret,
    )


def write_config(path: Path, *, window: int = 30, keys: dict[str, Any] | None = None) -> None:
    path.write_text(
        json.dumps(
            {
                "time_window_seconds": window,
                "keys": {KEY_ID: SECRET} if keys is None else keys,
            }
        ),
        encoding="utf-8",
    )


def main() -> int:
    scenarios: dict[str, Any] = {}
    passed = True
    with tempfile.TemporaryDirectory(prefix="gateway-anomaly-") as temp:
        root = Path(temp)
        config_path = root / "gateway.json"
        db_path = root / "gateway.sqlite3"
        write_config(config_path)
        fixed_now = 1_700_000_000
        mutable_now = [fixed_now]
        core = AdjudicationCore(
            config_path,
            db_path,
            clock=lambda: mutable_now[0],
        )

        baseline = core.adjudicate(
            request_for(fixed_now, "baseline-nonce")
        )
        scenarios["baseline"] = {
            "decision": baseline["decision"],
            "reason_code": baseline["reason_code"],
        }
        passed &= baseline["decision"] == "ALLOW"

        offset_core = AdjudicationCore(
            config_path,
            root / "clock-offset.sqlite3",
            clock=lambda: fixed_now,
            clock_offset_override=3600,
        )
        clock_result = offset_core.adjudicate(
            request_for(fixed_now, "clock-offset-nonce")
        )
        scenarios["clock_offset"] = {
            "decision": clock_result["decision"],
            "reason_code": clock_result["reason_code"],
            "window_reason": clock_result["checks"]["window_reason"],
        }
        passed &= (
            clock_result["decision"] == "REJECT"
            and clock_result["reason_code"] == "TIMESTAMP_OUT_OF_WINDOW"
        )

        missing_key = core.adjudicate(
            request_for(fixed_now, "missing-key-nonce", key_id="missing-key")
        )
        scenarios["missing_key"] = {
            "decision": missing_key["decision"],
            "reason_code": missing_key["reason_code"],
        }
        passed &= missing_key["reason_code"] == "UNKNOWN_KEY_ID"

        config_path.write_text('{"time_window_seconds": "broken"', encoding="utf-8")
        recovered = core.adjudicate(
            request_for(fixed_now, "recovered-window-nonce")
        )
        scenarios["broken_window_recovery"] = {
            "decision": recovered["decision"],
            "config_status": recovered["checks"]["config_status"],
            "config_error": recovered["checks"]["config_error"],
        }
        passed &= (
            recovered["decision"] == "ALLOW"
            and recovered["checks"]["config_status"]
            == "RECOVERED_LAST_KNOWN_GOOD"
        )

        fresh_bad_config = root / "bad-config.json"
        fresh_bad_config.write_text('{"time_window_seconds": 0}', encoding="utf-8")
        bad_core = AdjudicationCore(
            fresh_bad_config,
            root / "bad-config.sqlite3",
            clock=lambda: fixed_now,
        )
        bad_result = bad_core.adjudicate(
            request_for(fixed_now, "bad-config-nonce")
        )
        scenarios["initial_bad_config"] = {
            "decision": bad_result["decision"],
            "reason_code": bad_result["reason_code"],
        }
        passed &= (
            bad_result["decision"] == "REJECT"
            and bad_result["reason_code"] == "CONFIG_INVALID"
        )

        empty_keys_config = root / "empty-keys.json"
        write_config(empty_keys_config, keys={})
        empty_keys_core = AdjudicationCore(
            empty_keys_config,
            root / "empty-keys.sqlite3",
            clock=lambda: fixed_now,
        )
        empty_keys = empty_keys_core.adjudicate(
            request_for(fixed_now, "empty-keys-nonce")
        )
        scenarios["empty_key_config"] = {
            "decision": empty_keys["decision"],
            "reason_code": empty_keys["reason_code"],
        }
        passed &= empty_keys["reason_code"] == "UNKNOWN_KEY_ID"

        contention_config = root / "contention.json"
        write_config(contention_config)
        contention_core = AdjudicationCore(
            contention_config,
            root / "contention.sqlite3",
            clock=lambda: fixed_now,
            busy_timeout_seconds=0.01,
            retry_seconds=0.05,
        )
        lock_connection = sqlite3.connect(
            str(root / "contention.sqlite3"), timeout=0
        )
        lock_connection.execute("BEGIN EXCLUSIVE")
        try:
            busy = contention_core.adjudicate(
                request_for(fixed_now, "contention-nonce")
            )
        finally:
            lock_connection.execute("ROLLBACK")
            lock_connection.close()
        scenarios["sqlite_contention"] = {
            "decision": busy["decision"],
            "reason_code": busy["reason_code"],
            "audit_pending": busy["audit_pending"],
        }
        passed &= (
            busy["decision"] == "REJECT"
            and busy["reason_code"] == "STORAGE_BUSY"
            and busy["audit_pending"] is True
        )

        recovered_after_lock = contention_core.adjudicate(
            request_for(fixed_now, "post-contention-nonce")
        )
        ledger = contention_core.verify_ledger()
        scenarios["sqlite_recovery"] = {
            "decision": recovered_after_lock["decision"],
            "ledger_status": ledger["status"],
            "ledger_records": ledger.get("record_count"),
        }
        passed &= (
            recovered_after_lock["decision"] == "ALLOW"
            and ledger["consistent"] is True
        )

    scenarios["passed"] = bool(passed)
    print(json.dumps(scenarios, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
