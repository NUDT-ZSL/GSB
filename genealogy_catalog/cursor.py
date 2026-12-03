"""Signed opaque cursors bound to a snapshot, scope and page size."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from .errors import CursorError


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data.encode("ascii") + padding.encode("ascii"))


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    body = _b64encode(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    signature = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"gc1.{body}.{signature}"


def decode_token(token: str, secret: str) -> dict[str, Any]:
    if not isinstance(token, str):
        raise CursorError("cursor must be a string")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "gc1":
        raise CursorError("cursor format is invalid")
    _, body, signature = parts
    expected = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise CursorError("cursor signature verification failed")
    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CursorError("cursor payload is invalid") from exc
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise CursorError("cursor payload version is invalid")
    required = {"sid", "cid", "sess", "p", "k", "ps", "sc"}
    if not required.issubset(payload):
        raise CursorError("cursor payload is incomplete", {"missing": sorted(required - set(payload))})
    return payload


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
