from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
from typing import Any

from gateway.canonical import sign_request
from gateway.core import AdjudicationCore


EMPTY_BODY_SHA256 = hashlib.sha256(b"").hexdigest()


class GatewayHarness:
    def __init__(
        self,
        *,
        window: int = 30,
        secret: str = "test-shared-secret",
        key_id: str = "key-01",
        now: int = 1_700_000_000,
        retry_seconds: float = 1.0,
    ) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="gateway-tests-")
        self.root = Path(self.temporary.name)
        self.config_path = self.root / "gateway.json"
        self.db_path = self.root / "gateway.sqlite3"
        self.secret = secret
        self.key_id = key_id
        self.now = now
        self.write_config(window=window)
        self.core = AdjudicationCore(
            self.config_path,
            self.db_path,
            clock=lambda: self.now,
            retry_seconds=retry_seconds,
            busy_timeout_seconds=0.05,
        )

    def write_config(
        self,
        *,
        window: int = 30,
        keys: dict[str, Any] | None = None,
        raw_text: str | None = None,
    ) -> None:
        if raw_text is not None:
            self.config_path.write_text(raw_text, encoding="utf-8")
            return
        self.config_path.write_text(
            json.dumps(
                {
                    "time_window_seconds": window,
                    "clock_offset_seconds": 0,
                    "keys": {self.key_id: self.secret}
                    if keys is None
                    else keys,
                }
            ),
            encoding="utf-8",
        )

    def envelope(
        self,
        nonce: str,
        *,
        timestamp: int | None = None,
        query: str = "ward_id=W-03&record_id=MR-1001",
        body_sha256: str = EMPTY_BODY_SHA256,
        key_id: str | None = None,
        secret: str | None = None,
        method: str = "POST",
        path: str = "/v1/cross-hospital/records/query",
    ) -> dict[str, Any]:
        return sign_request(
            {
                "method": method,
                "path": path,
                "query": query,
                "body_sha256": body_sha256,
                "timestamp": str(
                    self.now if timestamp is None else timestamp
                ),
                "nonce": nonce,
                "key_id": self.key_id if key_id is None else key_id,
            },
            self.secret if secret is None else secret,
        )

    def close(self) -> None:
        self.temporary.cleanup()
