"""Deterministic request normalization and HMAC helpers.

The signed string deliberately consists of exactly six newline-separated
components:

    METHOD
    RAW_PATH
    CANONICAL_QUERY
    BODY_SHA256
    TIMESTAMP
    NONCE

Query names and values are decoded as form components, sorted by the decoded
name and then decoded value for deterministic handling of duplicate names,
and encoded again with RFC 3986 unreserved characters only. The request path
is never decoded or path-normalized.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import re
from typing import Any, Iterable, Mapping
from urllib.parse import quote, unquote_plus


SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
SIGNATURE_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
TIMESTAMP_RE = re.compile(r"^(?:0|[1-9][0-9]{0,15})$")
METHOD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
QUERY_UNRESERVED = "-._~"


class RequestValidationError(ValueError):
    """A request field cannot safely participate in canonicalization."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CanonicalRequest:
    method: str
    path: str
    raw_query: str
    canonical_query: str
    body_sha256: str
    timestamp_raw: str
    timestamp: int | None
    nonce: str
    key_id: str
    signature: str
    canonical_string: str


def _as_text(value: Any, field_name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise RequestValidationError(
            "INVALID_REQUEST", f"{field_name} must be a string"
        )
    if not allow_empty and not value:
        raise RequestValidationError(
            "INVALID_REQUEST", f"{field_name} must not be empty"
        )
    return value


def _reject_control_characters(value: str, field_name: str) -> None:
    if "\n" in value or "\r" in value or "\x00" in value:
        raise RequestValidationError(
            "INVALID_REQUEST", f"{field_name} contains a forbidden control character"
        )


def _pairs_from_query(query: str) -> list[tuple[str, str]]:
    _reject_control_characters(query, "query")
    if query == "":
        return []
    pairs: list[tuple[str, str]] = []
    for component in query.split("&"):
        if component == "":
            # An empty component has no meaningful name/value pair. Keeping it
            # would create an ambiguous "=" entry across parsers.
            continue
        name_raw, separator, value_raw = component.partition("=")
        name = unquote_plus(name_raw)
        value = unquote_plus(value_raw) if separator else ""
        pairs.append((name, value))
    return pairs


def _pairs_from_parameters(parameters: Any) -> list[tuple[str, str]]:
    if isinstance(parameters, Mapping):
        source: Iterable[Any] = [
            (key, value) for key, value in parameters.items()
        ]
    elif isinstance(parameters, list):
        source = parameters
    else:
        raise RequestValidationError(
            "INVALID_REQUEST", "query_params must be an object or array"
        )

    pairs: list[tuple[str, str]] = []
    for item in source:
        if isinstance(item, Mapping):
            if "name" not in item or "value" not in item:
                raise RequestValidationError(
                    "INVALID_REQUEST",
                    "query_params entries must contain name and value",
                )
            name, value = item["name"], item["value"]
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            name, value = item
        else:
            raise RequestValidationError(
                "INVALID_REQUEST", "query_params entries must be name/value pairs"
            )
        if not isinstance(name, str) or not isinstance(value, str):
            raise RequestValidationError(
                "INVALID_REQUEST", "query parameter names and values must be strings"
            )
        _reject_control_characters(name, "query parameter name")
        _reject_control_characters(value, "query parameter value")
        pairs.append((name, value))
    return pairs


def canonicalize_query(
    query: str | None = None, query_params: Any = None
) -> tuple[str, list[tuple[str, str]]]:
    """Return (canonical_query, decoded_pairs).

    ``query`` is the raw query component. ``query_params`` is a convenience
    input for callers that already have decoded name/value pairs. Supplying
    both is rejected because the authoritative representation would be
    ambiguous.
    """

    if query is not None and query_params is not None:
        raise RequestValidationError(
            "INVALID_REQUEST", "provide either query or query_params, not both"
        )
    if query_params is not None:
        pairs = _pairs_from_parameters(query_params)
        raw_query = "&".join(
            f"{quote(name, safe=QUERY_UNRESERVED)}="
            f"{quote(value, safe=QUERY_UNRESERVED)}"
            for name, value in pairs
        )
    else:
        raw_query = "" if query is None else _as_text(
            query, "query", allow_empty=True
        )
        pairs = _pairs_from_query(raw_query)

    # Sorting the value as a secondary key makes duplicate parameter names
    # order-independent as well.
    pairs = sorted(pairs, key=lambda pair: (pair[0], pair[1]))
    canonical_parts = [
        f"{quote(name, safe=QUERY_UNRESERVED)}="
        f"{quote(value, safe=QUERY_UNRESERVED)}"
        for name, value in pairs
    ]
    return "&".join(canonical_parts), pairs


def _normalise_timestamp(value: Any) -> tuple[str, int | None]:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise RequestValidationError(
            "INVALID_TIMESTAMP", "timestamp must be an integer epoch-second string"
        )
    if isinstance(value, int):
        raw = str(value)
    else:
        raw = value
    _reject_control_characters(raw, "timestamp")
    if not TIMESTAMP_RE.fullmatch(raw):
        return raw, None
    return raw, int(raw)


def _normalise_body_sha256(payload: Mapping[str, Any]) -> str:
    supplied = payload.get("body_sha256")
    if supplied is None:
        supplied = payload.get("body_digest")
    body = payload.get("body")

    if supplied is None and body is None:
        raise RequestValidationError(
            "INVALID_BODY_DIGEST", "body_sha256 is required"
        )
    if body is not None:
        if not isinstance(body, str):
            raise RequestValidationError(
                "INVALID_BODY_DIGEST", "body must be a UTF-8 string"
            )
        computed = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if supplied is not None:
            normalised = _as_text(supplied, "body_sha256").lower()
            if normalised != computed:
                raise RequestValidationError(
                    "INVALID_BODY_DIGEST",
                    "body_sha256 does not match the supplied body",
                )
        supplied = computed

    digest = _as_text(supplied, "body_sha256")
    if not SHA256_HEX_RE.fullmatch(digest):
        raise RequestValidationError(
            "INVALID_BODY_DIGEST",
            "body_sha256 must be a lowercase 32-byte SHA-256 hex digest",
        )
    return digest


def build_canonical_string(
    method: str,
    path: str,
    raw_query: str,
    body_sha256: str,
    timestamp_raw: str,
    nonce: str,
) -> tuple[str, str]:
    """Build the canonical string from already validated primitive fields."""

    normalised_method = _as_text(method, "method").upper()
    if not METHOD_RE.fullmatch(normalised_method):
        raise RequestValidationError("INVALID_REQUEST", "method is not a valid token")

    raw_path = _as_text(path, "path")
    _reject_control_characters(raw_path, "path")
    if not raw_path.startswith("/") or "?" in raw_path or "#" in raw_path:
        raise RequestValidationError(
            "INVALID_REQUEST",
            "path must be the raw path component and start with '/'",
        )

    canonical_query, _ = canonicalize_query(query=raw_query)
    if not SHA256_HEX_RE.fullmatch(body_sha256):
        raise RequestValidationError(
            "INVALID_BODY_DIGEST", "body_sha256 is not a lowercase SHA-256 digest"
        )
    _reject_control_characters(timestamp_raw, "timestamp")
    if not TIMESTAMP_RE.fullmatch(timestamp_raw):
        raise RequestValidationError(
            "INVALID_TIMESTAMP", "timestamp must be a non-negative epoch second"
        )
    _reject_control_characters(nonce, "nonce")
    if not 1 <= len(nonce) <= 256:
        raise RequestValidationError(
            "INVALID_REQUEST", "nonce must contain between 1 and 256 characters"
        )

    canonical = "\n".join(
        [
            normalised_method,
            raw_path,
            canonical_query,
            body_sha256,
            timestamp_raw,
            nonce,
        ]
    )
    return canonical, canonical_query


def canonicalize_request(
    payload: Mapping[str, Any], *, require_signature: bool = True
) -> CanonicalRequest:
    """Validate an envelope and return its canonical representation."""

    if not isinstance(payload, Mapping):
        raise RequestValidationError("INVALID_REQUEST", "request must be an object")

    method_raw = _as_text(payload.get("method"), "method")
    method = method_raw.upper()
    if not METHOD_RE.fullmatch(method):
        raise RequestValidationError("INVALID_REQUEST", "method is not a valid token")

    raw_path = _as_text(payload.get("path"), "path")
    _reject_control_characters(raw_path, "path")
    if not raw_path.startswith("/") or "?" in raw_path or "#" in raw_path:
        raise RequestValidationError(
            "INVALID_REQUEST",
            "path must be the raw path component and start with '/'",
        )

    has_query_params = payload.get("query_params") is not None
    if has_query_params:
        canonical_query, decoded_pairs = canonicalize_query(
            query_params=payload.get("query_params")
        )
        # There is no raw query string when the caller supplied decoded pairs.
        # Keep a deterministic, already encoded representation for audit.
        raw_query = "&".join(
            f"{quote(name, safe=QUERY_UNRESERVED)}="
            f"{quote(value, safe=QUERY_UNRESERVED)}"
            for name, value in decoded_pairs
        )
    else:
        raw_query = "" if payload.get("query") is None else _as_text(
            payload.get("query"), "query", allow_empty=True
        )
        _reject_control_characters(raw_query, "query")
        canonical_query, _ = canonicalize_query(query=raw_query)
    body_digest = _normalise_body_sha256(payload)

    timestamp_raw, timestamp = _normalise_timestamp(payload.get("timestamp"))
    nonce = _as_text(payload.get("nonce"), "nonce")
    _reject_control_characters(nonce, "nonce")
    if len(nonce) > 256:
        raise RequestValidationError(
            "INVALID_REQUEST", "nonce must not exceed 256 characters"
        )

    key_id = _as_text(payload.get("key_id"), "key_id")
    _reject_control_characters(key_id, "key_id")
    if len(key_id) > 128:
        raise RequestValidationError(
            "INVALID_REQUEST", "key_id must not exceed 128 characters"
        )

    if require_signature:
        signature = _as_text(payload.get("signature"), "signature")
        if not SIGNATURE_HEX_RE.fullmatch(signature):
            raise RequestValidationError(
                "INVALID_REQUEST", "signature must be a 32-byte HMAC hex digest"
            )
    else:
        signature_value = payload.get("signature", "")
        if not isinstance(signature_value, str):
            raise RequestValidationError(
                "INVALID_REQUEST", "signature must be a string"
            )
        signature = signature_value

    canonical = "\n".join(
        [
            method,
            raw_path,
            canonical_query,
            body_digest,
            timestamp_raw,
            nonce,
        ]
    )
    return CanonicalRequest(
        method=method,
        path=raw_path,
        raw_query=raw_query,
        canonical_query=canonical_query,
        body_sha256=body_digest,
        timestamp_raw=timestamp_raw,
        timestamp=timestamp,
        nonce=nonce,
        key_id=key_id,
        signature=signature,
        canonical_string=canonical,
    )


def compute_hmac_sha256(secret: str | bytes, canonical_string: str) -> str:
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    return hmac.new(
        key, canonical_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def sign_request(payload: Mapping[str, Any], secret: str | bytes) -> dict[str, Any]:
    """Return a copy of an envelope with a valid HMAC-SHA256 signature."""

    data = dict(payload)
    request = canonicalize_request(data, require_signature=False)
    data["signature"] = compute_hmac_sha256(secret, request.canonical_string)
    return data


def verify_hmac_sha256(
    secret: str | bytes, canonical_string: str, supplied_signature: str
) -> bool:
    expected = compute_hmac_sha256(secret, canonical_string)
    return hmac.compare_digest(expected, supplied_signature.lower())


def hmac_sha256_hex(key: str | bytes, message: str | bytes) -> str:
    """Plain HMAC-SHA256 helper used by standard-vector tests."""

    key_bytes = key.encode("utf-8") if isinstance(key, str) else key
    message_bytes = (
        message.encode("utf-8") if isinstance(message, str) else message
    )
    return hmac.new(key_bytes, message_bytes, hashlib.sha256).hexdigest()
