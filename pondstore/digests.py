"""Digest policy, parsing, and canonical manifest helpers."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .crc32c import crc32c_update

VIDEO_CATEGORIES = {
    "video",
    "video_recording",
    "recording",
    "recording_video",
    "record",
    "camera",
    "camera_recording",
    "录像",
    "录像文件",
    "摄像头录像",
}
LOG_CATEGORIES = {
    "log",
    "logs",
    "log_file",
    "monitoring",
    "monitoring_log",
    "monitor_log",
    "monitor",
    "日志",
    "日志文件",
    "监测",
    "监测日志",
}

_ALGORITHM_RE = re.compile(
    r"^\s*(crc-?32c|sha-?256)\s*[:=]\s*([A-Za-z0-9+/=_-]+)\s*$",
    re.IGNORECASE,
)
_HEX_RE = re.compile(r"^[0-9A-Fa-f]+$")


def normalize_category(value: Any, content_type: str = "") -> str:
    if value is not None:
        normalized = str(value).strip().lower()
        if normalized in VIDEO_CATEGORIES:
            return "video"
        if normalized in LOG_CATEGORIES:
            return "log"
        raise ValueError("category must identify video/recording or log/monitoring")

    media_type = content_type.lower()
    if media_type.startswith("video/"):
        return "video"
    if (
        media_type.startswith("text/")
        or media_type in {"application/json", "application/x-ndjson"}
        or "log" in media_type
    ):
        return "log"
    raise ValueError("category is required when it cannot be inferred from content_type")


def algorithm_for(category: str, part_number: int) -> str:
    """Return the policy-selected digest algorithm for one segment.

    Both category and part number participate:
      * video: odd parts -> crc32c, even parts -> sha256
      * log:   odd parts -> sha256, even parts -> crc32c
    """

    if category == "video":
        return "crc32c" if part_number % 2 == 1 else "sha256"
    if category == "log":
        return "sha256" if part_number % 2 == 1 else "crc32c"
    raise ValueError(f"unsupported category: {category}")


def digest_policy_description(category: str) -> dict[str, str]:
    if category == "video":
        return {
            "video": "odd part numbers use CRC32C; even part numbers use SHA-256",
            "algorithm_by_parity": "odd=crc32c,even=sha256",
        }
    return {
        "log": "odd part numbers use SHA-256; even part numbers use CRC32C",
        "algorithm_by_parity": "odd=sha256,even=crc32c",
    }


def algorithm_map(category: str, expected_parts: int) -> dict[str, str]:
    return {
        str(part): algorithm_for(category, part)
        for part in range(1, expected_parts + 1)
    }


@dataclass(frozen=True)
class StreamingDigests:
    """Hash one byte stream with SHA-256 plus optionally CRC32C."""

    need_crc32c: bool = True
    size: int = 0
    crc32c_value: int = 0
    sha256: Any = None

    def __post_init__(self) -> None:
        if self.sha256 is None:
            object.__setattr__(self, "sha256", hashlib.sha256())

    def update(self, chunk: bytes) -> None:
        if not chunk:
            return
        object.__setattr__(self, "size", self.size + len(chunk))
        self.sha256.update(chunk)
        if self.need_crc32c:
            object.__setattr__(
                self,
                "crc32c_value",
                crc32c_update(self.crc32c_value, chunk),
            )

    @property
    def crc32c_hex(self) -> str:
        return f"{self.crc32c_value:08x}"

    @property
    def sha256_hex(self) -> str:
        return self.sha256.hexdigest()

    def digest(self, algorithm: str) -> str:
        if algorithm == "crc32c":
            return f"crc32c:{self.crc32c_hex}"
        if algorithm == "sha256":
            return f"sha256:{self.sha256_hex}"
        raise ValueError(f"unsupported digest algorithm: {algorithm}")


def digest_bytes(data: bytes, algorithm: str) -> str:
    if algorithm == "crc32c":
        return f"crc32c:{crc32c_update(0, data):08x}"
    if algorithm == "sha256":
        return f"sha256:{hashlib.sha256(data).hexdigest()}"
    raise ValueError(f"unsupported digest algorithm: {algorithm}")


def sha256_prefixed(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def canonical_manifest(segments: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "part_number": int(segment["part_number"]),
            "algorithm": segment["algorithm"],
            "digest": segment["digest"],
            "size_bytes": int(segment["size_bytes"]),
        }
        for segment in sorted(segments, key=lambda item: int(item["part_number"]))
    ]


def manifest_bytes(segments: Iterable[dict[str, Any]]) -> bytes:
    return json.dumps(
        canonical_manifest(segments),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def manifest_digest(segments: Iterable[dict[str, Any]]) -> str:
    return sha256_prefixed(manifest_bytes(segments))


def _parse_payload(payload: str, algorithm: str) -> str:
    if _HEX_RE.fullmatch(payload):
        digest_hex = payload.lower()
        if algorithm == "crc32c":
            if len(digest_hex) != 8:
                raise ValueError("CRC32C digest must contain exactly 8 hex characters")
            return digest_hex
        if not 8 <= len(digest_hex) <= 64:
            raise ValueError("SHA-256 digest must contain 8 to 64 hex characters")
        return digest_hex

    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("digest payload is neither hex nor base64") from exc
    expected_length = 4 if algorithm == "crc32c" else 32
    if len(raw) != expected_length:
        raise ValueError(f"{algorithm} digest has the wrong decoded length")
    return raw.hex()


def verify_declared_digest(
    declared: str,
    expected_algorithm: str,
    actual_digest: str,
) -> tuple[bool, str | None]:
    """Compare a client digest with a policy-selected actual digest.

    Full hex, ``algorithm:hex``, ``algorithm=hex``, and base64 payloads are
    accepted. A SHA-256 hex prefix of at least 8 characters is also accepted,
    matching the "prefixed digest" interpretation used by the API.
    """

    if declared is None or str(declared).strip() == "":
        return False, None

    value = str(declared).strip()
    match = _ALGORITHM_RE.match(value)
    if match:
        algorithm = match.group(1).lower().replace("-", "")
        if algorithm == "crc32c":
            algorithm = "crc32c"
        else:
            algorithm = "sha256"
        payload = match.group(2)
    else:
        payload = value
        algorithm = expected_algorithm

    if algorithm != expected_algorithm:
        return False, None

    try:
        supplied_hex = _parse_payload(payload, algorithm)
    except ValueError:
        return False, None

    actual_hex = actual_digest.split(":", 1)[1]
    if algorithm == "crc32c":
        matches = hmac.compare_digest(supplied_hex, actual_hex)
    else:
        matches = hmac.compare_digest(supplied_hex, actual_hex[: len(supplied_hex)])
    return matches, f"{algorithm}:{supplied_hex}"


def normalize_sha256_digest(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    match = _ALGORITHM_RE.match(text)
    if match:
        algorithm = match.group(1).lower().replace("-", "")
        if algorithm != "sha256":
            raise ValueError("expected merge digest must use SHA-256")
        payload = match.group(2)
    else:
        payload = text
    if not _HEX_RE.fullmatch(payload):
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("expected merge digest must be hex or base64") from exc
        if len(raw) != 32:
            raise ValueError("expected merge digest must decode to 32 bytes")
        payload = raw.hex()
    if len(payload) != 64:
        raise ValueError("expected merge digest must contain 64 hex characters")
    return f"sha256:{payload.lower()}"

